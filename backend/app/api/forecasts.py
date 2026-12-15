"""KPI Health Forecast, Team/KRA Health Roll-ups, and Cycle Forecast Settings endpoints."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_principal, get_session, require_perm
from app.api.tasks import _userctx
from app.domain.rbac import Principal, UserCtx, allows, scopes_for
from app.forecast import FORECAST_CALC_VERSION, ForecastStatus, compute_forecast

router = APIRouter(tags=["forecasts"])

RISK_RANK = {
    "off_track": 0,
    "at_risk": 1,
    "on_track": 2,
    "not_enough_data": 3,
}


class ForecastSettingsPatchBody(BaseModel):
    green_threshold: Decimal | None = Field(None, ge=1, le=200)
    amber_threshold: Decimal | None = Field(None, ge=0, le=199)
    min_elapsed_fraction: Decimal | None = Field(None, ge=0, le=1)
    min_data_points: int | None = Field(None, ge=0, le=100)
    stale_update_days: int | None = Field(None, ge=1, le=90)
    red_escalation_days: int | None = Field(None, ge=1, le=90)


def _valid_uuid(val: str, label: str = "id") -> str:
    try:
        return str(uuid.UUID(str(val)))
    except ValueError:
        raise HTTPException(404, f"{label} not found")


async def enqueue_forecast_job(
    session: AsyncSession,
    *,
    cycle_id: str,
    kpi_assignment_id: str | None = None,
) -> str | None:
    """Persist an idempotent queued forecast job inside the caller transaction."""
    existing = (
        await session.execute(
            text("""
                SELECT id FROM forecast_jobs
                WHERE cycle_id = :c
                  AND (CAST(:a AS uuid) IS NULL AND kpi_assignment_id IS NULL OR kpi_assignment_id = CAST(:a AS uuid))
                  AND status IN ('queued', 'running')
                LIMIT 1
            """),
            {"c": cycle_id, "a": kpi_assignment_id},
        )
    ).scalar()
    if existing:
        return str(existing)
    row = (
        await session.execute(
            text(
                "INSERT INTO forecast_jobs(cycle_id, kpi_assignment_id, status) VALUES (:c, CAST(:a AS uuid), 'queued') RETURNING id"
            ),
            {"c": cycle_id, "a": kpi_assignment_id},
        )
    ).scalar_one()
    return str(row)


async def notify_forecast_worker(job_ids: list[str] | None = None) -> None:
    """Best-effort Redis push to wake the forecast worker immediately."""
    try:
        r = aioredis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"))
        async with r:
            for jid in (job_ids or ["wakeup"]):
                await r.rpush("qevn:forecast-jobs", str(jid))
    except Exception:
        pass


def _gap_to_close(
    *,
    direction: str,
    target: float | None,
    actual: float | None,
    range_low: float | None,
    range_high: float | None,
) -> float | None:
    if direction == "within_range" and range_low is not None and range_high is not None:
        if actual is None:
            return None
        if actual < range_low:
            return round(range_low - actual, 2)
        if actual > range_high:
            return round(actual - range_high, 2)
        return 0.0
    if direction == "binary_milestone":
        return 0.0 if (actual is not None and actual >= 1.0) else 1.0
    if target is None:
        return None
    if actual is None:
        return round(abs(target), 2)
    if direction == "lower_is_better":
        return round(max(actual - target, 0.0), 2)
    return round(max(target - actual, 0.0), 2)


def _format_forecast_response(
    *,
    meta: dict[str, Any],
    fc: dict[str, Any],
    linked_tasks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    snap = dict(meta.get("kpi_snapshot") or {})
    direction = str(snap.get("direction") or "higher_is_better")
    target_val = (
        float(meta["target"])
        if meta.get("target") is not None
        else (float(snap["target"]) if snap.get("target") is not None else None)
    )
    range_low = float(snap["range_low"]) if snap.get("range_low") is not None else None
    range_high = float(snap["range_high"]) if snap.get("range_high") is not None else None
    actual_val = float(fc["actual_to_date"]) if fc.get("actual_to_date") is not None else None
    wd_elapsed = float(fc.get("working_days_elapsed") or 0)
    wd_total = float(fc.get("working_days_total") or 0)
    wd_rem = float(fc["working_days_remaining"]) if fc.get("working_days_remaining") is not None else max(wd_total - wd_elapsed, 0.0)
    run_rate = round(actual_val / wd_elapsed, 4) if (actual_val is not None and wd_elapsed > 0) else None
    gap = _gap_to_close(
        direction=direction,
        target=target_val,
        actual=actual_val,
        range_low=range_low,
        range_high=range_high,
    )
    return {
        "disclaimer": "Final closed-cycle result (projection skipped)" if fc.get("is_closed_final") else "Projection, not a rating",
        "kpi_assignment_id": str(meta["id"]),
        "cycle_id": str(meta["cycle_id"]),
        "cycle_name": meta.get("cycle_name"),
        "cycle_status": meta.get("cycle_status"),
        "user_id": str(meta["user_id"]),
        "owner_name": meta.get("owner_name"),
        "kpi_id": str(meta["kpi_id"]),
        "kpi_name": snap.get("kpi_name") or snap.get("name") or "KPI",
        "kra_id": str(snap.get("kra_id") or meta.get("fallback_kra_id") or "default"),
        "kra_name": snap.get("kra_name") or "KRA",
        "unit": snap.get("unit") or "",
        "direction": direction,
        "aggregation": str(snap.get("aggregation") or "sum"),
        "target": target_val,
        "phasing_curve": fc.get("phasing_curve") or meta.get("kpi_phasing_curve") or snap.get("phasing_curve") or "linear",
        "status": fc["status"],
        "confidence": fc["confidence"],
        "is_closed_final": bool(fc.get("is_closed_final")),
        "actual_to_date": actual_val,
        "projected_actual": float(fc["projected_actual"]) if fc.get("projected_actual") is not None else None,
        "raw_projected_attainment": float(fc["raw_projected_attainment"]) if fc.get("raw_projected_attainment") is not None else None,
        "projected_attainment": float(fc["projected_attainment"]) if fc.get("projected_attainment") is not None else None,
        "gap_to_close": gap,
        "run_rate_per_day": run_rate,
        "elapsed_fraction": float(fc.get("elapsed_fraction") or 0),
        "working_days_elapsed": wd_elapsed,
        "working_days_total": wd_total,
        "working_days_remaining": wd_rem,
        "computed_at": fc["computed_at"].isoformat() if hasattr(fc.get("computed_at"), "isoformat") else fc.get("computed_at"),
        "calc_version": fc.get("calc_version") or FORECAST_CALC_VERSION,
        "explanation": fc.get("explanation") or {},
        "linked_tasks": linked_tasks or [],
    }


async def _load_linked_tasks_map(
    session: AsyncSession,
    org_id: str,
    pairs: list[tuple[str, str]],
    now: datetime,
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    if not pairs:
        return {}
    user_ids = list({u for u, _ in pairs})
    kpi_ids = list({k for _, k in pairs})
    rows = (
        await session.execute(
            text("""
                SELECT t.id, t.title, t.status, t.priority, t.due_at, t.primary_owner_id, l.kpi_id
                FROM task_kpi_links l
                JOIN tasks t ON t.id = l.task_id
                WHERE t.org_id = :o
                  AND t.archived_at IS NULL
                  AND t.status NOT IN ('accepted_completed', 'cancelled')
                  AND t.primary_owner_id = ANY(CAST(:uids AS uuid[]))
                  AND l.kpi_id = ANY(CAST(:kids AS uuid[]))
                ORDER BY t.due_at ASC NULLS LAST, t.created_at DESC
            """),
            {"o": org_id, "uids": user_ids, "kids": kpi_ids},
        )
    ).mappings().all()

    out: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        key = (str(r["primary_owner_id"]), str(r["kpi_id"]))
        due_at = r["due_at"]
        is_overdue = bool(due_at and due_at < now)
        due_soon = bool(due_at and not is_overdue and (due_at - now).total_seconds() <= 72 * 3600)
        out.setdefault(key, []).append({
            "id": str(r["id"]),
            "title": r["title"],
            "status": r["status"],
            "priority": r["priority"],
            "due_at": due_at.isoformat() if due_at else None,
            "is_overdue": is_overdue,
            "due_soon": due_soon,
        })
    return out


def _can_view_assignment(p: Principal, target: UserCtx) -> bool:
    if p.user.user_id == target.user_id:
        return allows(p, "goals", "view", target) or allows(p, "reports", "view", target)
    if target.manager_id == p.user.user_id:
        return allows(p, "goals", "view", target) or allows(p, "reports", "view", target) or allows(p, "goals", "approve", target)
    return allows(p, "reports", "view", target) or allows(p, "goals", "view", target)


@router.get("/kpi-assignments/{assignment_id}/forecast")
async def get_assignment_forecast(
    assignment_id: str,
    refresh: bool = Query(False),
    p: Principal = Depends(get_principal),
    s: AsyncSession = Depends(get_session),
):
    """Return latest KPI health forecast plus formula/working-days/thresholds explanation."""
    aid = _valid_uuid(assignment_id, "KPI assignment")
    now = datetime.now(timezone.utc)
    async with s.begin():
        meta = (
            await s.execute(
                text("""
                    SELECT a.id, a.cycle_id, a.user_id, a.kpi_id, a.target, a.kpi_snapshot,
                           c.org_id, c.name AS cycle_name, c.status AS cycle_status,
                           c.green_threshold, c.amber_threshold,
                           u.name AS owner_name,
                           k.kra_id AS fallback_kra_id,
                           COALESCE(k.phasing_curve, 'linear') AS kpi_phasing_curve
                    FROM cycle_kpi_assignments a
                    JOIN goal_cycles c ON c.id = a.cycle_id
                    JOIN users u ON u.id = a.user_id
                    LEFT JOIN kpis k ON k.id = a.kpi_id
                    WHERE a.id = :aid AND c.org_id = :o
                """),
                {"aid": aid, "o": p.user.org_id},
            )
        ).mappings().first()
        if not meta:
            raise HTTPException(404, "KPI assignment not found")

        ctx = await _userctx(s, str(meta["user_id"]))
        if not ctx or not _can_view_assignment(p, ctx):
            raise HTTPException(403, "Out of scope for this KPI forecast")

        fc: dict[str, Any] | None = None
        if meta["cycle_status"] in ("closed", "archived"):
            fc = await compute_forecast(s, aid, as_of=now, persist=False)
        else:
            cached = None
            if not refresh:
                cached = (
                    await s.execute(
                        text("""
                            SELECT kpi_assignment_id, cycle_id, computed_at, elapsed_fraction,
                                   working_days_elapsed, working_days_total, actual_to_date, projected_actual,
                                   raw_projected_attainment, projected_attainment, status, confidence,
                                   phasing_curve, calc_version, off_track_since, explanation
                            FROM kpi_forecasts
                            WHERE kpi_assignment_id = :aid AND calc_version = :ver
                            LIMIT 1
                        """),
                        {"aid": aid, "ver": FORECAST_CALC_VERSION},
                    )
                ).mappings().first()
            if cached:
                fc = dict(cached)
                fc["is_closed_final"] = False
            else:
                fc = await compute_forecast(s, aid, as_of=now, persist=True)

        if not fc:
            raise HTTPException(404, "Forecast unavailable")

        linked_map = await _load_linked_tasks_map(
            s, p.user.org_id, [(str(meta["user_id"]), str(meta["kpi_id"]))], now
        )
        linked = linked_map.get((str(meta["user_id"]), str(meta["kpi_id"])), [])

    return _format_forecast_response(meta=dict(meta), fc=fc, linked_tasks=linked)


@router.get("/reports/health")
async def health_rollup_report(
    cycle_id: str | None = Query(None),
    team_id: str | None = Query(None),
    department_id: str | None = Query(None),
    status: str | None = Query(None),
    sort: str = Query("risk"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    p: Principal = Depends(get_principal),
    s: AsyncSession = Depends(get_session),
):
    """Scoped KPI health forecast roll-up per person and per KRA sorted by risk."""
    view_scopes = scopes_for(p, "reports", "view") | scopes_for(p, "goals", "view")
    if not view_scopes:
        raise HTTPException(403, "Missing reports:view or goals:view permission")

    if status and status not in RISK_RANK:
        raise HTTPException(422, "Invalid status filter")

    cid = _valid_uuid(cycle_id, "Cycle") if cycle_id else None
    tid = _valid_uuid(team_id, "Team") if team_id else None
    did = _valid_uuid(department_id, "Department") if department_id else None
    now = datetime.now(timezone.utc)

    async with s.begin():
        # Validate explicit team / department scope up front so out-of-scope IDs fail with 403
        if did:
            dept = (
                await s.execute(
                    text("SELECT id FROM departments WHERE id = :d AND org_id = :o"),
                    {"d": did, "o": p.user.org_id},
                )
            ).mappings().first()
            if not dept:
                raise HTTPException(404, "Department not found")
            allowed_depts = p.managed_department_ids | ({p.user.department_id} - {None})
            if "org_wide" not in view_scopes and not ("department" in view_scopes and did in allowed_depts):
                raise HTTPException(403, "Department is outside your permission scope")

        if tid:
            team = (
                await s.execute(
                    text("SELECT id, department_id FROM teams WHERE id = :t AND org_id = :o"),
                    {"t": tid, "o": p.user.org_id},
                )
            ).mappings().first()
            if not team:
                raise HTTPException(404, "Team not found")
            allowed_depts = p.managed_department_ids | ({p.user.department_id} - {None})
            allowed_teams = p.managed_team_ids | ({p.user.team_id} - {None})
            team_allowed = (
                "org_wide" in view_scopes
                or ("department" in view_scopes and str(team["department_id"]) in allowed_depts)
                or ("team" in view_scopes and tid in allowed_teams)
            )
            if not team_allowed and ("team" in view_scopes or "direct_reports" in view_scopes):
                manages_in_team = (
                    await s.execute(
                        text("SELECT 1 FROM users WHERE org_id = :o AND team_id = :t AND manager_id = :m AND status = 'active' LIMIT 1"),
                        {"o": p.user.org_id, "t": tid, "m": p.user.user_id},
                    )
                ).scalar()
                team_allowed = bool(manages_in_team)
            if not team_allowed:
                raise HTTPException(403, "Team is outside your permission scope")

        if cid:
            cycle = (
                await s.execute(
                    text("SELECT * FROM goal_cycles WHERE id = :c AND org_id = :o"),
                    {"c": cid, "o": p.user.org_id},
                )
            ).mappings().first()
            if not cycle:
                raise HTTPException(404, "Cycle not found")
        else:
            cycle = (
                await s.execute(
                    text("""
                        SELECT * FROM goal_cycles
                        WHERE org_id = :o AND status IN ('active', 'under_review', 'published')
                        ORDER BY (status = 'active') DESC, start_date DESC
                        LIMIT 1
                    """),
                    {"o": p.user.org_id},
                )
            ).mappings().first()
            if not cycle:
                return {
                    "disclaimer": "Projection, not a rating",
                    "cycle": None,
                    "status_counts": {"on_track": 0, "at_risk": 0, "off_track": 0, "not_enough_data": 0, "total": 0},
                    "persons": [],
                    "kras": [],
                    "weakest_kpis": [],
                    "pagination": {"total": 0, "limit": limit, "offset": offset},
                }

        rows = (
            await s.execute(
                text("""
                    SELECT a.id, a.cycle_id, a.user_id, a.kpi_id, a.target, a.kpi_snapshot,
                           u.org_id, u.name AS owner_name, u.email AS owner_email, u.role_title,
                           u.department_id, d.name AS department_name,
                           u.team_id, tm.name AS team_name, u.manager_id,
                           k.kra_id AS fallback_kra_id,
                           COALESCE(k.phasing_curve, 'linear') AS kpi_phasing_curve,
                           f.computed_at AS f_computed_at, f.elapsed_fraction AS f_elapsed_fraction,
                           f.working_days_elapsed AS f_wd_elapsed, f.working_days_total AS f_wd_total,
                           f.actual_to_date AS f_actual_to_date, f.projected_actual AS f_projected_actual,
                           f.raw_projected_attainment AS f_raw_att, f.projected_attainment AS f_cap_att,
                           f.status AS f_status, f.confidence AS f_confidence,
                           f.phasing_curve AS f_phasing_curve, f.calc_version AS f_calc_version,
                           f.explanation AS f_explanation
                    FROM (
                      SELECT DISTINCT ON (cycle_id, user_id, kpi_id) *
                      FROM cycle_kpi_assignments
                      WHERE cycle_id = :c AND effective_from <= :end_d
                      ORDER BY cycle_id, user_id, kpi_id, revision DESC
                    ) a
                    JOIN users u ON u.id = a.user_id AND u.status = 'active'
                    LEFT JOIN departments d ON d.id = u.department_id
                    LEFT JOIN teams tm ON tm.id = u.team_id
                    LEFT JOIN kpis k ON k.id = a.kpi_id
                    LEFT JOIN kpi_forecasts f ON f.kpi_assignment_id = a.id AND f.calc_version = :ver
                    WHERE u.org_id = :o
                      AND (CAST(:tid AS uuid) IS NULL OR u.team_id = CAST(:tid AS uuid))
                      AND (CAST(:did AS uuid) IS NULL OR u.department_id = CAST(:did AS uuid))
                    ORDER BY u.name, a.kpi_id
                """),
                {
                    "c": str(cycle["id"]),
                    "end_d": cycle["end_date"],
                    "o": p.user.org_id,
                    "ver": FORECAST_CALC_VERSION,
                    "tid": tid,
                    "did": did,
                },
            )
        ).mappings().all()

        scoped_rows = []
        for r in rows:
            ctx = UserCtx(
                str(r["user_id"]),
                str(r["org_id"]),
                str(r["department_id"]) if r["department_id"] else None,
                str(r["team_id"]) if r["team_id"] else None,
                str(r["manager_id"]) if r["manager_id"] else None,
            )
            if allows(p, "reports", "view", ctx) or allows(p, "goals", "view", ctx):
                scoped_rows.append(dict(r))

        linked_map = await _load_linked_tasks_map(
            s,
            p.user.org_id,
            [(str(r["user_id"]), str(r["kpi_id"])) for r in scoped_rows],
            now,
        )

        is_closed = cycle["status"] in ("closed", "archived")
        enriched: list[dict[str, Any]] = []
        for r in scoped_rows:
            if not is_closed and r["f_status"] is not None:
                fc = {
                    "is_closed_final": False,
                    "computed_at": r["f_computed_at"],
                    "elapsed_fraction": r["f_elapsed_fraction"],
                    "working_days_elapsed": r["f_wd_elapsed"],
                    "working_days_total": r["f_wd_total"],
                    "actual_to_date": r["f_actual_to_date"],
                    "projected_actual": r["f_projected_actual"],
                    "raw_projected_attainment": r["f_raw_att"],
                    "projected_attainment": r["f_cap_att"],
                    "status": r["f_status"],
                    "confidence": r["f_confidence"] or "low",
                    "phasing_curve": r["f_phasing_curve"] or r["kpi_phasing_curve"],
                    "calc_version": r["f_calc_version"] or FORECAST_CALC_VERSION,
                    "explanation": r["f_explanation"] or {},
                }
            else:
                fc = await compute_forecast(s, str(r["id"]), as_of=now, persist=False)
                if not fc:
                    continue

            if status and fc["status"] != status:
                continue

            meta = {
                **r,
                "cycle_name": cycle["name"],
                "cycle_status": cycle["status"],
            }
            item = _format_forecast_response(
                meta=meta,
                fc=fc,
                linked_tasks=linked_map.get((str(r["user_id"]), str(r["kpi_id"])), []),
            )
            enriched.append(item)

    overall_counts = {"on_track": 0, "at_risk": 0, "off_track": 0, "not_enough_data": 0, "total": len(enriched)}
    persons_map: dict[str, dict[str, Any]] = {}
    kras_map: dict[str, dict[str, Any]] = {}

    for item in enriched:
        st = item["status"]
        overall_counts[st] = overall_counts.get(st, 0) + 1

        uid = item["user_id"]
        pr = persons_map.setdefault(
            uid,
            {
                "user_id": uid,
                "name": item["owner_name"],
                "email": None,
                "role_title": None,
                "department_id": None,
                "department_name": None,
                "team_id": None,
                "team_name": None,
                "status_counts": {"on_track": 0, "at_risk": 0, "off_track": 0, "not_enough_data": 0, "total": 0},
                "kpis": [],
            },
        )
        # Fill org metadata from scoped_rows if available
        src_row = next((sr for sr in scoped_rows if str(sr["user_id"]) == uid), None)
        if src_row:
            pr["email"] = src_row["owner_email"]
            pr["role_title"] = src_row["role_title"]
            pr["department_id"] = str(src_row["department_id"]) if src_row["department_id"] else None
            pr["department_name"] = src_row["department_name"]
            pr["team_id"] = str(src_row["team_id"]) if src_row["team_id"] else None
            pr["team_name"] = src_row["team_name"]
        pr["status_counts"][st] += 1
        pr["status_counts"]["total"] += 1
        pr["kpis"].append(item)

        kid = item["kra_id"]
        kr = kras_map.setdefault(
            kid,
            {
                "kra_id": kid,
                "kra_name": item["kra_name"],
                "status_counts": {"on_track": 0, "at_risk": 0, "off_track": 0, "not_enough_data": 0, "total": 0},
                "attainment_values": [],
                "assignment_count": 0,
            },
        )
        kr["status_counts"][st] += 1
        kr["status_counts"]["total"] += 1
        kr["assignment_count"] += 1
        if item["projected_attainment"] is not None:
            kr["attainment_values"].append(item["projected_attainment"])

    persons_list = []
    for pr in persons_map.values():
        atts = [k["projected_attainment"] for k in pr["kpis"] if k["projected_attainment"] is not None]
        worst = min((k["status"] for k in pr["kpis"]), key=lambda s_val: RISK_RANK.get(s_val, 9))
        pr["worst_status"] = worst
        pr["lowest_projected_attainment"] = min(atts) if atts else None
        pr["avg_projected_attainment"] = round(sum(atts) / len(atts), 2) if atts else None
        pr["kpis"].sort(key=lambda k: (RISK_RANK.get(k["status"], 9), k["projected_attainment"] if k["projected_attainment"] is not None else 9999.0, k["kpi_name"]))
        persons_list.append(pr)

    kras_list = []
    for kr in kras_map.values():
        vals = kr.pop("attainment_values")
        sc = kr["status_counts"]
        worst = "off_track" if sc["off_track"] else ("at_risk" if sc["at_risk"] else ("on_track" if sc["on_track"] else "not_enough_data"))
        kr["worst_status"] = worst
        kr["avg_projected_attainment"] = round(sum(vals) / len(vals), 2) if vals else None
        kras_list.append(kr)

    if sort == "name":
        persons_list.sort(key=lambda x: (x["name"] or "").lower())
        kras_list.sort(key=lambda x: (x["kra_name"] or "").lower())
    elif sort == "attainment":
        persons_list.sort(key=lambda x: (x["avg_projected_attainment"] if x["avg_projected_attainment"] is not None else 9999.0, x["name"] or ""))
        kras_list.sort(key=lambda x: (x["avg_projected_attainment"] if x["avg_projected_attainment"] is not None else 9999.0, x["kra_name"] or ""))
    else:
        persons_list.sort(
            key=lambda x: (
                -x["status_counts"]["off_track"],
                -x["status_counts"]["at_risk"],
                RISK_RANK.get(x["worst_status"], 9),
                x["lowest_projected_attainment"] if x["lowest_projected_attainment"] is not None else 9999.0,
                (x["name"] or "").lower(),
            )
        )
        kras_list.sort(
            key=lambda x: (
                -x["status_counts"]["off_track"],
                -x["status_counts"]["at_risk"],
                RISK_RANK.get(x["worst_status"], 9),
                x["avg_projected_attainment"] if x["avg_projected_attainment"] is not None else 9999.0,
                (x["kra_name"] or "").lower(),
            )
        )

    weakest = sorted(
        [k for k in enriched if k["status"] in ("off_track", "at_risk")] or enriched,
        key=lambda k: (
            RISK_RANK.get(k["status"], 9),
            k["projected_attainment"] if k["projected_attainment"] is not None else 9999.0,
            k["kpi_name"],
        ),
    )[:10]

    total_persons = len(persons_list)
    paged_persons = persons_list[offset : offset + limit]

    return {
        "disclaimer": "Projection, not a rating",
        "cycle": {
            "id": str(cycle["id"]),
            "name": cycle["name"],
            "status": cycle["status"],
            "start_date": cycle["start_date"].isoformat(),
            "end_date": cycle["end_date"].isoformat(),
            "green_threshold": float(cycle["green_threshold"]),
            "amber_threshold": float(cycle["amber_threshold"]),
            "min_elapsed_fraction": float(cycle["min_elapsed_fraction"]),
            "min_data_points": int(cycle["min_data_points"]),
            "stale_update_days": int(cycle["stale_update_days"]),
            "red_escalation_days": int(cycle["red_escalation_days"]),
        },
        "status_counts": overall_counts,
        "persons": paged_persons,
        "kras": kras_list,
        "weakest_kpis": weakest,
        "pagination": {"total": total_persons, "limit": limit, "offset": offset},
    }


@router.patch("/cycles/{cycle_id}/forecast-settings")
async def update_cycle_forecast_settings(
    cycle_id: str,
    b: ForecastSettingsPatchBody,
    p: Principal = Depends(require_perm("cycles", "edit")),
    s: AsyncSession = Depends(get_session),
):
    """Update per-cycle forecast thresholds & cadence rules (audit-logged before/after, enqueues recompute)."""
    cid = _valid_uuid(cycle_id, "Cycle")
    scopes = scopes_for(p, "cycles", "edit")
    job_id: str | None = None

    async with s.begin():
        cycle = (
            await s.execute(
                text("SELECT * FROM goal_cycles WHERE id = :c AND org_id = :o FOR UPDATE"),
                {"c": cid, "o": p.user.org_id},
            )
        ).mappings().first()
        if not cycle:
            raise HTTPException(404, "Cycle not found")

        is_authorized = ("org_wide" in scopes) or (cycle["review_owner_id"] is not None and str(cycle["review_owner_id"]) == p.user.user_id)
        if not is_authorized:
            raise HTTPException(403, "Only organization admins or the cycle review owner may edit forecast settings")

        if cycle["status"] in ("closed", "archived"):
            raise HTTPException(409, "Cannot modify forecast settings on a closed or archived cycle")

        before = {
            "green_threshold": float(cycle["green_threshold"]),
            "amber_threshold": float(cycle["amber_threshold"]),
            "min_elapsed_fraction": float(cycle["min_elapsed_fraction"]),
            "min_data_points": int(cycle["min_data_points"]),
            "stale_update_days": int(cycle["stale_update_days"]),
            "red_escalation_days": int(cycle["red_escalation_days"]),
        }

        green = b.green_threshold if b.green_threshold is not None else Decimal(str(cycle["green_threshold"]))
        amber = b.amber_threshold if b.amber_threshold is not None else Decimal(str(cycle["amber_threshold"]))
        min_ef = b.min_elapsed_fraction if b.min_elapsed_fraction is not None else Decimal(str(cycle["min_elapsed_fraction"]))
        min_dp = b.min_data_points if b.min_data_points is not None else int(cycle["min_data_points"])
        stale_days = b.stale_update_days if b.stale_update_days is not None else int(cycle["stale_update_days"])
        red_days = b.red_escalation_days if b.red_escalation_days is not None else int(cycle["red_escalation_days"])

        if amber >= green:
            raise HTTPException(422, "amber_threshold must be strictly less than green_threshold")

        updated = (
            await s.execute(
                text("""
                    UPDATE goal_cycles
                    SET green_threshold = :g,
                        amber_threshold = :a,
                        min_elapsed_fraction = :ef,
                        min_data_points = :dp,
                        stale_update_days = :sd,
                        red_escalation_days = :rd
                    WHERE id = :c
                    RETURNING id, green_threshold, amber_threshold, min_elapsed_fraction,
                              min_data_points, stale_update_days, red_escalation_days
                """),
                {
                    "c": cid,
                    "g": green,
                    "a": amber,
                    "ef": min_ef,
                    "dp": min_dp,
                    "sd": stale_days,
                    "rd": red_days,
                },
            )
        ).mappings().one()

        after = {
            "green_threshold": float(updated["green_threshold"]),
            "amber_threshold": float(updated["amber_threshold"]),
            "min_elapsed_fraction": float(updated["min_elapsed_fraction"]),
            "min_data_points": int(updated["min_data_points"]),
            "stale_update_days": int(updated["stale_update_days"]),
            "red_escalation_days": int(updated["red_escalation_days"]),
        }

        await s.execute(
            text("""
                INSERT INTO audit_logs(org_id, actor_id, action, entity_type, entity_id, before, after)
                VALUES (:o, :u, 'cycle.forecast_settings_updated', 'goal_cycle', :c, CAST(:bf AS jsonb), CAST(:af AS jsonb))
            """),
            {
                "o": p.user.org_id,
                "u": p.user.user_id,
                "c": cid,
                "bf": json.dumps(before),
                "af": json.dumps(after),
            },
        )
        if cycle["status"] in ("active", "under_review"):
            job_id = await enqueue_forecast_job(s, cycle_id=cid, kpi_assignment_id=None)

    if job_id:
        await notify_forecast_worker([job_id])

    return {"id": cid, **after}
