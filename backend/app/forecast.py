"""Deterministic KPI Health Forecast Engine.

Pure domain calculations (no LLM, no I/O) plus async PostgreSQL orchestration.
Reuses attainment math and capping from app.domain.scoring without duplicating formulas.
Forecasts are derived projections for active/published cycles; closed cycles are never mutated.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum
from typing import Any, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.attendance import is_scheduled_workday
from app.domain.scoring import Direction, KpiSpec, Status as KpiCalcStatus, compute_kpi, q

FORECAST_CALC_VERSION = "forecast/1.0"
D = Decimal
HUNDRED = D(100)
_Q2 = D("0.01")


class ForecastStatus(str, Enum):
    ON_TRACK = "on_track"
    AT_RISK = "at_risk"
    OFF_TRACK = "off_track"
    NOT_ENOUGH_DATA = "not_enough_data"


class Confidence(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class PhasingCurve(str, Enum):
    LINEAR = "linear"
    BACK_LOADED = "back_loaded"
    FRONT_LOADED = "front_loaded"


@dataclass(frozen=True)
class ForecastSettings:
    green_threshold: Decimal = D(95)
    amber_threshold: Decimal = D(75)
    min_elapsed_fraction: Decimal = D("0.15")
    min_data_points: int = 2
    stale_update_days: int = 3
    red_escalation_days: int = 3


@dataclass(frozen=True)
class ElapsedResult:
    elapsed_fraction: Decimal
    working_days_elapsed: Decimal
    working_days_total: Decimal
    working_days_remaining: Decimal
    cycle_started: bool


@dataclass(frozen=True)
class ProjectionResult:
    projected_actual: Optional[Decimal]
    projected_denominator: Optional[Decimal]
    phased_elapsed: Decimal
    note: str


@dataclass(frozen=True)
class ForecastOutput:
    elapsed: ElapsedResult
    actual_to_date: Optional[Decimal]
    denominator_to_date: Optional[Decimal]
    projected_actual: Optional[Decimal]
    raw_projected_attainment: Optional[Decimal]
    projected_attainment: Optional[Decimal]
    status: ForecastStatus
    confidence: Confidence
    phasing_curve: str
    calc_version: str
    explanation: dict[str, Any]


def _q2(x: Decimal) -> Decimal:
    return x.quantize(_Q2, rounding=ROUND_HALF_UP)


def apply_phasing(elapsed_fraction: Decimal, phasing_curve: str = "linear") -> Decimal:
    """Map linear elapsed fraction [0, 1] onto the configured phasing curve."""
    e = min(D(1), max(D(0), elapsed_fraction))
    if phasing_curve == PhasingCurve.BACK_LOADED.value:
        # Slower start, steeper finish: e^1.5
        val = D(str(float(e) ** 1.5))
        return q(val)
    if phasing_curve == PhasingCurve.FRONT_LOADED.value:
        # Faster start, tapering finish: 1 - (1 - e)^1.5
        val = D(str(1.0 - ((1.0 - float(e)) ** 1.5)))
        return q(val)
    return q(e)


def _to_date(val: Any, tz_name: str = "UTC") -> date:
    if isinstance(val, datetime):
        if val.tzinfo is None:
            val = val.replace(tzinfo=timezone.utc)
        return val.astimezone(ZoneInfo(tz_name)).date()
    if isinstance(val, date):
        return val
    return date.fromisoformat(str(val))


def compute_elapsed_fraction(
    cycle: Mapping[str, Any],
    user: Mapping[str, Any],
    calendar: Sequence[Mapping[str, Any]] | Mapping[date, tuple[str, Decimal]] | None,
    leaves: Sequence[Mapping[str, Any]] | None,
    as_of: datetime | date,
) -> ElapsedResult:
    """Compute elapsed working-day fraction using org workdays, calendar overrides, holidays, and approved leaves."""
    tz_name = str(user.get("timezone") or "UTC")
    workdays = list(user.get("workdays") or [1, 2, 3, 4, 5])
    c_start = _to_date(cycle["start_date"], tz_name)
    c_end = _to_date(cycle["end_date"], tz_name)
    as_of_day = _to_date(as_of, tz_name)

    u_start = _to_date(user["start_date"], tz_name) if user.get("start_date") else None
    u_end = _to_date(user["end_date"], tz_name) if user.get("end_date") else None

    cal_map: dict[date, tuple[str, Decimal]] = {}
    if isinstance(calendar, Mapping):
        for k, v in calendar.items():
            d_k = _to_date(k, tz_name)
            cal_map[d_k] = (str(v[0]), D(str(v[1])))
    elif calendar:
        for row in calendar:
            d_k = _to_date(row["day"], tz_name)
            cal_map[d_k] = (str(row["kind"]), D(str(row.get("expected_fraction", 0))))

    approved_leaves = [lv for lv in (leaves or []) if lv.get("status", "approved") == "approved"]

    def day_weight(day: date) -> Decimal:
        if u_start and day < u_start:
            return D(0)
        if u_end and day > u_end:
            return D(0)

        full_leave = False
        half_leave = False
        for lv in approved_leaves:
            ls = _to_date(lv["start_day"], tz_name)
            le = _to_date(lv["end_day"], tz_name)
            if ls <= day <= le:
                if lv.get("half_day"):
                    half_leave = True
                else:
                    full_leave = True
                    break

        cal_entry = cal_map.get(day)
        cal_kind = cal_entry[0] if cal_entry else None
        if not is_scheduled_workday(day, workdays, cal_kind, on_approved_leave=full_leave):
            return D(0)

        weight = D(1)
        if cal_entry is not None:
            if cal_kind == "half_day":
                weight = cal_entry[1] if cal_entry[1] > 0 else D("0.5")
            elif cal_kind == "working_override":
                weight = cal_entry[1] if cal_entry[1] > 0 else D(1)
        if half_leave:
            weight = min(weight, D("0.5"))
        return max(D(0), min(D(1), weight))

    total = D(0)
    elapsed = D(0)
    cycle_started = as_of_day >= c_start

    cur = c_start
    while cur <= c_end:
        w = day_weight(cur)
        total += w
        if cycle_started and cur <= as_of_day:
            elapsed += w
        cur += timedelta(days=1)

    if total <= 0:
        frac = D(0)
    elif as_of_day < c_start:
        frac = D(0)
    elif as_of_day >= c_end:
        frac = D(1)
    else:
        frac = q(elapsed / total)

    remaining = max(D(0), total - elapsed)
    return ElapsedResult(
        elapsed_fraction=frac,
        working_days_elapsed=_q2(elapsed),
        working_days_total=_q2(total),
        working_days_remaining=_q2(remaining),
        cycle_started=cycle_started,
    )


def project_actual(
    *,
    direction: Direction,
    aggregation: str,
    actual_to_date: Optional[Decimal],
    denominator_to_date: Optional[Decimal] = None,
    elapsed_fraction: Decimal,
    phasing_curve: str = "linear",
) -> ProjectionResult:
    """Project end-of-cycle actual according to KPI direction and aggregation method."""
    phased = apply_phasing(elapsed_fraction, phasing_curve)
    if actual_to_date is None:
        return ProjectionResult(None, None, phased, "No approved actuals recorded yet.")

    if direction is Direction.BINARY:
        return ProjectionResult(q(actual_to_date), None, phased, "Milestone state evaluated against cycle progress.")

    if direction is Direction.WITHIN_RANGE:
        return ProjectionResult(q(actual_to_date), None, phased, "Current level metric carried against target range.")

    if direction is Direction.RATIO:
        if denominator_to_date is None or denominator_to_date <= 0:
            return ProjectionResult(None, None, phased, "Ratio denominator is missing or zero.")
        if aggregation in ("sum", "count"):
            if phased <= 0:
                return ProjectionResult(None, None, phased, "Zero phased elapsed time; cannot extrapolate run rate.")
            proj_num = q(actual_to_date / phased)
            proj_den = q(denominator_to_date / phased)
            return ProjectionResult(proj_num, proj_den, phased, "Numerator and denominator projected at current run rate.")
        return ProjectionResult(q(actual_to_date), q(denominator_to_date), phased, "Current ratio carried forward.")

    # higher_is_better or lower_is_better
    if aggregation in ("sum", "count"):
        if phased <= 0:
            return ProjectionResult(None, None, phased, "Zero phased elapsed time; cannot extrapolate run rate.")
        return ProjectionResult(q(actual_to_date / phased), None, phased, f"Projected end-of-cycle {aggregation} = actual / phased elapsed ({phased}).")

    # average / latest
    return ProjectionResult(q(actual_to_date), None, phased, f"Current {aggregation} value carried forward.")


def classify_status(
    *,
    projected_attainment: Optional[Decimal],
    elapsed_fraction: Decimal,
    data_points: int,
    cycle_started: bool,
    settings: ForecastSettings,
) -> tuple[ForecastStatus, Confidence]:
    """Classify KPI health status with confidence guard. Missing or early data never returns Red/off_track."""
    if (
        not cycle_started
        or projected_attainment is None
        or elapsed_fraction < settings.min_elapsed_fraction
        or data_points < settings.min_data_points
    ):
        return ForecastStatus.NOT_ENOUGH_DATA, Confidence.LOW

    if elapsed_fraction >= D("0.50") and data_points >= max(settings.min_data_points, 3):
        confidence = Confidence.HIGH
    elif elapsed_fraction >= D("0.25") and data_points >= settings.min_data_points:
        confidence = Confidence.MEDIUM
    else:
        confidence = Confidence.LOW

    if projected_attainment >= settings.green_threshold:
        return ForecastStatus.ON_TRACK, confidence
    if projected_attainment >= settings.amber_threshold:
        return ForecastStatus.AT_RISK, confidence
    return ForecastStatus.OFF_TRACK, confidence


def evaluate_forecast(
    *,
    kpi_id: str,
    direction: Direction,
    aggregation: str,
    weight: Decimal,
    target: Optional[Decimal],
    range_low: Optional[Decimal] = None,
    range_high: Optional[Decimal] = None,
    range_tolerance: Optional[Decimal] = None,
    cap_pct: Decimal = D(120),
    zero_if_missing: bool = False,
    phasing_curve: str = "linear",
    actual_to_date: Optional[Decimal],
    denominator_to_date: Optional[Decimal],
    data_points: int,
    elapsed: ElapsedResult,
    settings: ForecastSettings,
) -> ForecastOutput:
    """Pure end-to-end deterministic forecast computation reusing scoring.compute_kpi."""
    proj = project_actual(
        direction=direction,
        aggregation=aggregation,
        actual_to_date=actual_to_date,
        denominator_to_date=denominator_to_date,
        elapsed_fraction=elapsed.elapsed_fraction,
        phasing_curve=phasing_curve,
    )

    raw_att: Optional[Decimal] = None
    capped_att: Optional[Decimal] = None
    calc_note = proj.note

    if proj.projected_actual is not None:
        spec = KpiSpec(
            kpi_id=kpi_id,
            direction=direction,
            weight=weight,
            target=target if direction not in (Direction.BINARY, Direction.WITHIN_RANGE) else None,
            range_low=range_low,
            range_high=range_high,
            range_tolerance=range_tolerance,
            cap=cap_pct,
            zero_if_missing=zero_if_missing,
        )
        try:
            res = compute_kpi(spec, proj.projected_actual, proj.projected_denominator)
            if res.status is KpiCalcStatus.COMPUTED:
                raw_att = res.raw_attainment
                capped_att = res.capped_attainment
                if res.note:
                    calc_note = f"{calc_note} ({res.note})"
        except ValueError as exc:
            calc_note = f"Projection skipped: {exc}"

    status, confidence = classify_status(
        projected_attainment=capped_att,
        elapsed_fraction=elapsed.elapsed_fraction,
        data_points=data_points,
        cycle_started=elapsed.cycle_started,
        settings=settings,
    )

    if direction is Direction.RATIO and actual_to_date is not None and denominator_to_date:
        display_actual: Optional[Decimal] = q(actual_to_date / denominator_to_date * HUNDRED)
        display_proj: Optional[Decimal] = q(proj.projected_actual / proj.projected_denominator * HUNDRED) if (proj.projected_actual is not None and proj.projected_denominator) else None
    else:
        display_actual = q(actual_to_date) if actual_to_date is not None else None
        display_proj = proj.projected_actual

    formula_desc = (
        f"Direction: {direction.value} | Aggregation: {aggregation} | Phasing: {phasing_curve} | "
        f"Cap: {cap_pct}% | Thresholds: On track >= {settings.green_threshold}%, At risk >= {settings.amber_threshold}%"
    )
    explanation = {
        "disclaimer": "Projection, not a rating",
        "formula": formula_desc,
        "note": calc_note,
        "inputs": {
            "target": float(target) if target is not None else None,
            "range_low": float(range_low) if range_low is not None else None,
            "range_high": float(range_high) if range_high is not None else None,
            "actual_to_date": float(display_actual) if display_actual is not None else None,
            "denominator_to_date": float(denominator_to_date) if denominator_to_date is not None else None,
            "data_points": data_points,
            "phased_elapsed": float(proj.phased_elapsed),
            "phasing_curve": phasing_curve,
        },
        "working_days": {
            "elapsed": float(elapsed.working_days_elapsed),
            "total": float(elapsed.working_days_total),
            "remaining": float(elapsed.working_days_remaining),
            "elapsed_fraction": float(elapsed.elapsed_fraction),
        },
        "thresholds": {
            "green_threshold": float(settings.green_threshold),
            "amber_threshold": float(settings.amber_threshold),
            "min_elapsed_fraction": float(settings.min_elapsed_fraction),
            "min_data_points": settings.min_data_points,
            "cap_pct": float(cap_pct),
        },
    }

    return ForecastOutput(
        elapsed=elapsed,
        actual_to_date=display_actual,
        denominator_to_date=denominator_to_date,
        projected_actual=display_proj,
        raw_projected_attainment=raw_att,
        projected_attainment=capped_att,
        status=status,
        confidence=confidence,
        phasing_curve=phasing_curve,
        calc_version=FORECAST_CALC_VERSION,
        explanation=explanation,
    )


async def compute_forecast(
    session: AsyncSession,
    kpi_assignment_id: str,
    as_of: Optional[datetime] = None,
    *,
    persist: bool = True,
) -> dict[str, Any] | None:
    """Load assignment, cycle, calendar, leaves, and approved actuals from PostgreSQL, compute forecast, and optionally upsert kpi_forecasts."""
    now = as_of or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    ass = (
        await session.execute(
            text("""
                SELECT a.id, a.cycle_id, a.user_id, a.kpi_id, a.target, a.kpi_snapshot,
                       c.org_id, c.start_date, c.end_date, c.status AS cycle_status, c.cap_pct,
                       c.green_threshold, c.amber_threshold, c.min_elapsed_fraction, c.min_data_points,
                       c.stale_update_days, c.red_escalation_days,
                       u.timezone AS user_timezone, u.attendance_group_key, u.start_date AS user_start_date, u.end_date AS user_end_date,
                       COALESCE(k.phasing_curve, 'linear') AS kpi_phasing_curve,
                       k.direction AS kpi_direction, k.aggregation AS kpi_aggregation, k.weight AS kpi_weight
                FROM cycle_kpi_assignments a
                JOIN goal_cycles c ON c.id = a.cycle_id
                JOIN users u ON u.id = a.user_id
                LEFT JOIN kpis k ON k.id = a.kpi_id
                WHERE a.id = :aid
            """),
            {"aid": kpi_assignment_id},
        )
    ).mappings().first()
    if not ass:
        return None

    # Closed / archived cycles: return final frozen result, skip projection
    if ass["cycle_status"] in ("closed", "archived"):
        frozen = (
            await session.execute(
                text("""
                    SELECT status, raw_actual, raw_attainment, capped_attainment, completeness, calc_version, computed_at
                    FROM cycle_results
                    WHERE cycle_id=:c AND user_id=:u AND level='kpi' AND ref_id=:k
                    ORDER BY revision DESC LIMIT 1
                """),
                {"c": ass["cycle_id"], "u": ass["user_id"], "k": ass["kpi_id"]},
            )
        ).mappings().first()
        return {
            "kpi_assignment_id": str(ass["id"]),
            "cycle_id": str(ass["cycle_id"]),
            "is_closed_final": True,
            "status": "on_track" if (frozen and frozen["capped_attainment"] is not None and Decimal(frozen["capped_attainment"]) >= Decimal(ass["green_threshold"])) else (
                "at_risk" if (frozen and frozen["capped_attainment"] is not None and Decimal(frozen["capped_attainment"]) >= Decimal(ass["amber_threshold"])) else (
                    "off_track" if (frozen and frozen["capped_attainment"] is not None) else "not_enough_data"
                )
            ),
            "actual_to_date": float(frozen["raw_actual"]) if frozen and frozen["raw_actual"] is not None else None,
            "projected_actual": float(frozen["raw_actual"]) if frozen and frozen["raw_actual"] is not None else None,
            "raw_projected_attainment": float(frozen["raw_attainment"]) if frozen and frozen["raw_attainment"] is not None else None,
            "projected_attainment": float(frozen["capped_attainment"]) if frozen and frozen["capped_attainment"] is not None else None,
            "confidence": "high",
            "calc_version": frozen["calc_version"] if frozen else FORECAST_CALC_VERSION,
            "computed_at": frozen["computed_at"].isoformat() if frozen and frozen["computed_at"] else now.isoformat(),
            "explanation": {
                "disclaimer": "Final closed-cycle result (projection skipped)",
                "formula": "Frozen cycle_results snapshot",
                "inputs": {},
                "working_days": {},
                "thresholds": {
                    "green_threshold": float(ass["green_threshold"]),
                    "amber_threshold": float(ass["amber_threshold"]),
                },
            },
        }

    # Resolve workdays from attendance policy
    pol = (
        await session.execute(
            text("""
                SELECT COALESCE(g.workdays, d.workdays, '{1,2,3,4,5}') AS workdays,
                       COALESCE(g.timezone, d.timezone) AS pol_tz
                FROM (SELECT 1) x
                LEFT JOIN attendance_policies g ON g.org_id=:o AND g.group_key=:gk
                LEFT JOIN attendance_policies d ON d.org_id=:o AND d.group_key='default'
            """),
            {"o": ass["org_id"], "gk": ass["attendance_group_key"] or "default"},
        )
    ).mappings().first()

    cal_rows = (
        await session.execute(
            text("SELECT day, kind, expected_fraction FROM calendar_days WHERE org_id=:o AND day BETWEEN :sd AND :ed"),
            {"o": ass["org_id"], "sd": ass["start_date"], "ed": ass["end_date"]},
        )
    ).mappings().all()

    leave_rows = (
        await session.execute(
            text("SELECT start_day, end_day, half_day, status FROM leave_intervals WHERE user_id=:u AND status='approved' AND end_day >= :sd AND start_day <= :ed"),
            {"u": ass["user_id"], "sd": ass["start_date"], "ed": ass["end_date"]},
        )
    ).mappings().all()

    # Approved actuals across revisions of this (cycle, user, kpi)
    actual_rows = (
        await session.execute(
            text("""
                SELECT x.value, x.denominator, x.entered_at
                FROM cycle_kpi_assignments old
                JOIN kpi_actuals x ON x.assignment_id = old.id
                JOIN kpi_actual_reviews rv ON rv.actual_id = x.id AND rv.decision = 'approved'
                WHERE old.cycle_id = :c AND old.user_id = :u AND old.kpi_id = :k
                ORDER BY x.entered_at DESC
            """),
            {"c": ass["cycle_id"], "u": ass["user_id"], "k": ass["kpi_id"]},
        )
    ).mappings().all()

    latest_actual = actual_rows[0] if actual_rows else None
    data_points = len(actual_rows)

    snap = dict(ass["kpi_snapshot"] or {})
    direction = Direction(snap.get("direction") or ass.get("kpi_direction") or "higher_is_better")
    aggregation = str(snap.get("aggregation") or ass.get("kpi_aggregation") or "sum")
    weight = D(str(snap.get("kw") or snap.get("weight") or ass.get("kpi_weight") or 1))
    target_val = D(str(ass["target"])) if ass["target"] is not None else (D(str(snap["target"])) if snap.get("target") is not None else None)
    cap_pct = D(str(snap.get("cap_pct") or ass["cap_pct"] or 120))
    phasing_curve = str(snap.get("phasing_curve") or ass["kpi_phasing_curve"] or "linear")

    user_tz = ass["user_timezone"] or (pol["pol_tz"] if pol and pol["pol_tz"] else "UTC")
    elapsed = compute_elapsed_fraction(
        cycle={"start_date": ass["start_date"], "end_date": ass["end_date"]},
        user={
            "timezone": user_tz,
            "workdays": list(pol["workdays"]) if pol else [1, 2, 3, 4, 5],
            "start_date": ass["user_start_date"],
            "end_date": ass["user_end_date"],
        },
        calendar=cal_rows,
        leaves=leave_rows,
        as_of=now,
    )

    settings = ForecastSettings(
        green_threshold=D(str(ass["green_threshold"])),
        amber_threshold=D(str(ass["amber_threshold"])),
        min_elapsed_fraction=D(str(ass["min_elapsed_fraction"])),
        min_data_points=int(ass["min_data_points"]),
        stale_update_days=int(ass["stale_update_days"]),
        red_escalation_days=int(ass["red_escalation_days"]),
    )

    out = evaluate_forecast(
        kpi_id=str(ass["kpi_id"]),
        direction=direction,
        aggregation=aggregation,
        weight=weight,
        target=target_val,
        range_low=D(str(snap["range_low"])) if snap.get("range_low") is not None else None,
        range_high=D(str(snap["range_high"])) if snap.get("range_high") is not None else None,
        range_tolerance=D(str(snap["range_tolerance"])) if snap.get("range_tolerance") is not None else None,
        cap_pct=cap_pct,
        zero_if_missing=bool(snap.get("zero_if_missing")),
        phasing_curve=phasing_curve,
        actual_to_date=D(str(latest_actual["value"])) if (latest_actual and latest_actual["value"] is not None) else None,
        denominator_to_date=D(str(latest_actual["denominator"])) if (latest_actual and latest_actual["denominator"] is not None) else None,
        data_points=data_points,
        elapsed=elapsed,
        settings=settings,
    )

    as_of_day = _to_date(now, user_tz)
    previous_status: Optional[str] = None
    off_track_since: Optional[date] = None

    if persist:
        prev = (
            await session.execute(
                text("SELECT status, off_track_since FROM kpi_forecasts WHERE kpi_assignment_id=:a AND calc_version=:v FOR UPDATE"),
                {"a": kpi_assignment_id, "v": FORECAST_CALC_VERSION},
            )
        ).mappings().first()
        if prev:
            previous_status = prev["status"]
        if out.status is ForecastStatus.OFF_TRACK:
            off_track_since = prev["off_track_since"] if (prev and prev["off_track_since"]) else as_of_day
        else:
            off_track_since = None

        import json

        await session.execute(
            text("""
                INSERT INTO kpi_forecasts(
                  kpi_assignment_id, cycle_id, computed_at, elapsed_fraction,
                  working_days_elapsed, working_days_total, actual_to_date, projected_actual,
                  raw_projected_attainment, projected_attainment, status, confidence,
                  phasing_curve, calc_version, off_track_since, explanation
                ) VALUES (
                  :aid, :cid, :now, :ef,
                  :wde, :wdt, :act, :pact,
                  :raw, :cap, :st, :conf,
                  :ph, :ver, :ots, CAST(:exp AS jsonb)
                )
                ON CONFLICT (kpi_assignment_id, calc_version) DO UPDATE SET
                  computed_at = EXCLUDED.computed_at,
                  elapsed_fraction = EXCLUDED.elapsed_fraction,
                  working_days_elapsed = EXCLUDED.working_days_elapsed,
                  working_days_total = EXCLUDED.working_days_total,
                  actual_to_date = EXCLUDED.actual_to_date,
                  projected_actual = EXCLUDED.projected_actual,
                  raw_projected_attainment = EXCLUDED.raw_projected_attainment,
                  projected_attainment = EXCLUDED.projected_attainment,
                  status = EXCLUDED.status,
                  confidence = EXCLUDED.confidence,
                  phasing_curve = EXCLUDED.phasing_curve,
                  off_track_since = EXCLUDED.off_track_since,
                  explanation = EXCLUDED.explanation
            """),
            {
                "aid": kpi_assignment_id,
                "cid": str(ass["cycle_id"]),
                "now": now,
                "ef": out.elapsed.elapsed_fraction,
                "wde": out.elapsed.working_days_elapsed,
                "wdt": out.elapsed.working_days_total,
                "act": out.actual_to_date,
                "pact": out.projected_actual,
                "raw": out.raw_projected_attainment,
                "cap": out.projected_attainment,
                "st": out.status.value,
                "conf": out.confidence.value,
                "ph": out.phasing_curve,
                "ver": out.calc_version,
                "ots": off_track_since,
                "exp": json.dumps(out.explanation),
            },
        )

    return {
        "kpi_assignment_id": str(ass["id"]),
        "cycle_id": str(ass["cycle_id"]),
        "is_closed_final": False,
        "computed_at": now.isoformat(),
        "elapsed_fraction": float(out.elapsed.elapsed_fraction),
        "working_days_elapsed": float(out.elapsed.working_days_elapsed),
        "working_days_total": float(out.elapsed.working_days_total),
        "working_days_remaining": float(out.elapsed.working_days_remaining),
        "actual_to_date": float(out.actual_to_date) if out.actual_to_date is not None else None,
        "projected_actual": float(out.projected_actual) if out.projected_actual is not None else None,
        "raw_projected_attainment": float(out.raw_projected_attainment) if out.raw_projected_attainment is not None else None,
        "projected_attainment": float(out.projected_attainment) if out.projected_attainment is not None else None,
        "status": out.status.value,
        "previous_status": previous_status,
        "off_track_since": off_track_since.isoformat() if off_track_since else None,
        "confidence": out.confidence.value,
        "phasing_curve": out.phasing_curve,
        "calc_version": out.calc_version,
        "explanation": out.explanation,
    }
