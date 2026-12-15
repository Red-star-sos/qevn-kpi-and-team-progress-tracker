"""Deterministic KPI nudge evaluator and batched forecast recomputation.

Evaluates 5 supportive nudge rules inside the same DB transaction using
forecast_nudge_log unique constraints for strict idempotency under retries
and concurrent worker execution.
"""
from __future__ import annotations
import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.forecast import ForecastStatus, _to_date, compute_forecast

logger = logging.getLogger("qevn.forecast")

_SEVERITY = {
    ForecastStatus.NOT_ENOUGH_DATA.value: 0,
    ForecastStatus.ON_TRACK.value: 1,
    ForecastStatus.AT_RISK.value: 2,
    ForecastStatus.OFF_TRACK.value: 3,
}


def _worsened(prev_status: Optional[str], new_status: str) -> bool:
    if new_status not in (ForecastStatus.AT_RISK.value, ForecastStatus.OFF_TRACK.value):
        return False
    if prev_status is None:
        return True
    if prev_status == ForecastStatus.NOT_ENOUGH_DATA.value:
        return True
    return _SEVERITY.get(new_status, 0) > _SEVERITY.get(prev_status, 0)


async def _emit_nudge(
    session: AsyncSession,
    *,
    kpi_assignment_id: str,
    nudge_type: str,
    state_key: str,
    recipient_id: str,
    event: str,
    payload: dict[str, Any],
    respect_goal_pref: bool = True,
) -> bool:
    """Atomically record dedupe row and insert in-app notification if preferences allow."""
    if respect_goal_pref:
        prefs = (await session.execute(text("SELECT preferences FROM users WHERE id=:u AND status='active'"), {"u": recipient_id})).scalar()
        if prefs is None:
            return False
        if isinstance(prefs, dict) and prefs.get("goal_alerts") is False:
            return False

    logged = (
        await session.execute(
            text("""
                INSERT INTO forecast_nudge_log (kpi_assignment_id, nudge_type, state_key, recipient_id)
                VALUES (:aid, :nt, :sk, :rec)
                ON CONFLICT (kpi_assignment_id, nudge_type, state_key) DO NOTHING
                RETURNING id
            """),
            {"aid": kpi_assignment_id, "nt": nudge_type, "sk": state_key, "rec": recipient_id},
        )
    ).scalar()
    if not logged:
        return False

    notif_dedupe = f"nudge:{kpi_assignment_id}:{nudge_type}:{state_key}:{recipient_id}"
    nid = (
        await session.execute(
            text("""
                INSERT INTO notifications (recipient_id, event, dedupe_key, payload)
                VALUES (:rec, :ev, :dk, CAST(:pl AS jsonb))
                ON CONFLICT (recipient_id, dedupe_key) DO NOTHING
                RETURNING id
            """),
            {"rec": recipient_id, "ev": event, "dk": notif_dedupe, "pl": json.dumps(payload)},
        )
    ).scalar()

    if nid:
        await session.execute(
            text("UPDATE forecast_nudge_log SET notification_id = :nid WHERE id = :lid"),
            {"nid": nid, "lid": logged},
        )
    return True


async def recompute_assignment_and_nudge(
    session: AsyncSession,
    kpi_assignment_id: str,
    as_of: Optional[datetime] = None,
) -> dict[str, Any] | None:
    """Recompute one KPI assignment forecast (serialized by row lock) and evaluate all 5 nudge rules."""
    now = as_of or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    # Lock assignment row to prevent concurrent workers double-firing status transitions
    ctx_row = (
        await session.execute(
            text("""
                SELECT a.id, a.cycle_id, a.user_id, a.kpi_id, a.kpi_snapshot,
                       u.name AS owner_name, u.manager_id, u.timezone AS user_timezone,
                       c.name AS cycle_name, c.start_date, c.end_date, c.published_at, c.status AS cycle_status,
                       c.stale_update_days, c.red_escalation_days
                FROM cycle_kpi_assignments a
                JOIN users u ON u.id = a.user_id
                JOIN goal_cycles c ON c.id = a.cycle_id
                WHERE a.id = :aid AND u.status = 'active'
                FOR UPDATE OF a
            """),
            {"aid": kpi_assignment_id},
        )
    ).mappings().first()

    if not ctx_row:
        return None

    forecast = await compute_forecast(session, kpi_assignment_id, as_of=now, persist=True)
    if not forecast or forecast.get("is_closed_final"):
        return forecast

    kpi_name = (ctx_row["kpi_snapshot"] or {}).get("kpi_name") or (ctx_row["kpi_snapshot"] or {}).get("name") or "KPI"
    owner_id = str(ctx_row["user_id"])
    manager_id = str(ctx_row["manager_id"]) if ctx_row["manager_id"] else None
    as_of_day = _to_date(now, ctx_row["user_timezone"] or "UTC")
    new_status = forecast["status"]
    prev_status = forecast.get("previous_status")
    nudges_created = 0

    # (a) Status worsens -> notify owner
    if _worsened(prev_status, new_status):
        pct_str = f"{forecast['projected_attainment']:.0f}%" if forecast.get("projected_attainment") is not None else "below target"
        label = "At risk" if new_status == ForecastStatus.AT_RISK.value else "Off track"
        emitted = await _emit_nudge(
            session,
            kpi_assignment_id=kpi_assignment_id,
            nudge_type="status_worsened",
            state_key=f"{prev_status or 'none'}->{new_status}:{as_of_day.isoformat()}",
            recipient_id=owner_id,
            event="kpi.forecast_worsened",
            payload={
                "kpi_assignment_id": kpi_assignment_id,
                "kpi_name": kpi_name,
                "status": new_status,
                "projected_attainment": forecast.get("projected_attainment"),
                "title": f"KPI forecast update: {kpi_name}",
                "message": f"Heads up on '{kpi_name}': current pace projects {pct_str} ({label}) by cycle end. Sharing a quick progress update or flagging blockers can help get it back on track.",
            },
        )
        if emitted:
            nudges_created += 1

    # (b) Off track for red_escalation_days in a row -> notify manager
    if new_status == ForecastStatus.OFF_TRACK.value and forecast.get("off_track_since") and manager_id:
        ots = date.fromisoformat(forecast["off_track_since"])
        streak = (as_of_day - ots).days
        if streak >= int(ctx_row["red_escalation_days"]):
            emitted = await _emit_nudge(
                session,
                kpi_assignment_id=kpi_assignment_id,
                nudge_type="red_escalation",
                state_key=f"streak:{ots.isoformat()}",
                recipient_id=manager_id,
                event="kpi.forecast_escalation",
                payload={
                    "kpi_assignment_id": kpi_assignment_id,
                    "owner_id": owner_id,
                    "owner_name": ctx_row["owner_name"],
                    "kpi_name": kpi_name,
                    "streak_days": streak,
                    "title": f"Support check-in suggested: {ctx_row['owner_name']} ({kpi_name})",
                    "message": f"{ctx_row['owner_name']}'s KPI '{kpi_name}' has projected Off track for {streak} days. A brief alignment check-in may help clear blockers.",
                },
            )
            if emitted:
                nudges_created += 1

    # (c) No KPI update for stale_update_days -> notify owner
    last_entry = (
        await session.execute(
            text("""
                SELECT max(x.entered_at) AS last_at
                FROM cycle_kpi_assignments old
                JOIN kpi_actuals x ON x.assignment_id = old.id
                WHERE old.cycle_id = :c AND old.user_id = :u AND old.kpi_id = :k
            """),
            {"c": ctx_row["cycle_id"], "u": ctx_row["user_id"], "k": ctx_row["kpi_id"]},
        )
    ).scalar()
    baseline_ts = last_entry or ctx_row["published_at"] or ctx_row["start_date"]
    baseline_day = _to_date(baseline_ts, ctx_row["user_timezone"] or "UTC")
    stale_days = (as_of_day - baseline_day).days
    if as_of_day >= ctx_row["start_date"] and stale_days >= int(ctx_row["stale_update_days"]):
        emitted = await _emit_nudge(
            session,
            kpi_assignment_id=kpi_assignment_id,
            nudge_type="stale_update",
            state_key=f"since:{baseline_day.isoformat()}",
            recipient_id=owner_id,
            event="kpi.stale_update",
            payload={
                "kpi_assignment_id": kpi_assignment_id,
                "kpi_name": kpi_name,
                "stale_days": stale_days,
                "title": f"Progress check-in: {kpi_name}",
                "message": f"Gentle reminder: '{kpi_name}' hasn't received an update in {stale_days} days. Log your latest progress or note any blockers when ready.",
            },
        )
        if emitted:
            nudges_created += 1

    # (d) Task linked to an at_risk/off_track KPI due within 24h -> notify owner
    if new_status in (ForecastStatus.AT_RISK.value, ForecastStatus.OFF_TRACK.value):
        due_tasks = (
            await session.execute(
                text("""
                    SELECT DISTINCT t.id, t.title, t.due_at
                    FROM tasks t
                    JOIN task_kpi_links l ON l.task_id = t.id
                    WHERE t.primary_owner_id = :u
                      AND l.kpi_id = :k
                      AND t.archived_at IS NULL
                      AND t.status NOT IN ('accepted_completed','cancelled')
                      AND t.due_at IS NOT NULL
                      AND t.due_at <= :horizon
                """),
                {"u": ctx_row["user_id"], "k": ctx_row["kpi_id"], "horizon": now + timedelta(hours=24)},
            )
        ).mappings().all()
        for dt in due_tasks:
            emitted = await _emit_nudge(
                session,
                kpi_assignment_id=kpi_assignment_id,
                nudge_type="linked_task_due",
                state_key=f"task:{dt['id']}",
                recipient_id=owner_id,
                event="kpi.linked_task_due",
                payload={
                    "kpi_assignment_id": kpi_assignment_id,
                    "task_id": str(dt["id"]),
                    "kpi_name": kpi_name,
                    "title": f"Upcoming deliverable for {kpi_name}",
                    "message": f"Task '{dt['title']}' is due within 24 hours and supports '{kpi_name}' (currently {new_status.replace('_', ' ')}).",
                },
            )
            if emitted:
                nudges_created += 1

    # (e) Cycle ends in <= 3 days with missing approved actual -> notify owner and manager
    days_left = (ctx_row["end_date"] - as_of_day).days
    if 0 <= days_left <= 3 and forecast.get("actual_to_date") is None:
        msg = f"'{ctx_row['cycle_name']}' wraps up in {days_left} day(s) and '{kpi_name}' doesn't have an approved actual yet. Please submit your result or request a close exception if needed."
        emitted_o = await _emit_nudge(
            session,
            kpi_assignment_id=kpi_assignment_id,
            nudge_type="cycle_ending_missing",
            state_key=f"end:{ctx_row['end_date'].isoformat()}:owner",
            recipient_id=owner_id,
            event="kpi.cycle_ending_missing",
            payload={
                "kpi_assignment_id": kpi_assignment_id,
                "kpi_name": kpi_name,
                "days_left": days_left,
                "title": f"Cycle closing soon: {kpi_name}",
                "message": msg,
            },
        )
        if emitted_o:
            nudges_created += 1
        if manager_id:
            emitted_m = await _emit_nudge(
                session,
                kpi_assignment_id=kpi_assignment_id,
                nudge_type="cycle_ending_missing",
                state_key=f"end:{ctx_row['end_date'].isoformat()}:manager",
                recipient_id=manager_id,
                event="kpi.cycle_ending_missing",
                payload={
                    "kpi_assignment_id": kpi_assignment_id,
                    "owner_name": ctx_row["owner_name"],
                    "kpi_name": kpi_name,
                    "days_left": days_left,
                    "title": f"Cycle closing soon: {ctx_row['owner_name']} — {kpi_name}",
                    "message": f"'{ctx_row['cycle_name']}' ends in {days_left} day(s) and {ctx_row['owner_name']}'s KPI '{kpi_name}' still needs an approved actual.",
                },
            )
            if emitted_m:
                nudges_created += 1

    forecast["nudges_created"] = nudges_created
    return forecast


async def recompute_active_cycle_forecasts(
    session: AsyncSession,
    *,
    cycle_id: Optional[str] = None,
    as_of: Optional[datetime] = None,
    batch_size: int = 100,
) -> dict[str, int]:
    """Nightly / backfill batched recompute across all latest active-cycle KPI assignments."""
    rows = (
        await session.execute(
            text("""
                SELECT DISTINCT ON (a.cycle_id, a.user_id, a.kpi_id) a.id
                FROM cycle_kpi_assignments a
                JOIN goal_cycles c ON c.id = a.cycle_id
                JOIN users u ON u.id = a.user_id
                WHERE c.status IN ('published','active','under_review')
                  AND u.status = 'active'
                  AND (CAST(:cid AS uuid) IS NULL OR a.cycle_id = CAST(:cid AS uuid))
                ORDER BY a.cycle_id, a.user_id, a.kpi_id, a.revision DESC
            """),
            {"cid": cycle_id},
        )
    ).scalars().all()

    processed = 0
    failed = 0
    nudges = 0
    for i in range(0, len(rows), batch_size):
        batch = rows[i : i + batch_size]
        for aid in batch:
            try:
                async with session.begin_nested():
                    res = await recompute_assignment_and_nudge(session, str(aid), as_of=as_of)
                    processed += 1
                    if res:
                        nudges += int(res.get("nudges_created", 0))
            except Exception as exc:
                failed += 1
                logger.warning(json.dumps({"event": "forecast_recompute_failed", "kpi_assignment_id": str(aid), "error": str(exc)}))
    return {"processed": processed, "failed": failed, "nudges": nudges}
