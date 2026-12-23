"""Month attendance calendar + admin roster built on the pure `calendar_math` classifier."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import attendance as A
from app.domain.calendar_math import build_month, month_bounds


async def resolve_schedule(s: AsyncSession, user: dict) -> dict:
    """Personal override → group policy → org 'default' policy → built-in defaults."""
    pol = (await s.execute(text("SELECT * FROM attendance_policies WHERE org_id=:o AND group_key=:g"), {"o": user["org_id"], "g": user["attendance_group_key"]})).mappings().first() \
        or (await s.execute(text("SELECT * FROM attendance_policies WHERE org_id=:o AND group_key='default'"), {"o": user["org_id"]})).mappings().first()
    pol = dict(pol) if pol else {}
    out = {
        "timezone": pol.get("timezone") or user["timezone"] or "UTC",
        "workday_cutoff": pol.get("workday_cutoff") or time(0, 0),
        "workdays": list(pol.get("workdays") or [1, 2, 3, 4, 5]),
        "target_seconds": int(pol.get("target_seconds") or A.DEFAULT_TARGET_SECONDS),
        "work_start_time": pol.get("work_start_time") or time(10, 0),
        "work_end_time": pol.get("work_end_time") or time(18, 0),
        "long_break_seconds": pol.get("long_break_seconds"),
        "personal": False,
    }
    sc = (await s.execute(text("SELECT work_start_time, work_end_time, target_seconds, workdays FROM user_attendance_schedules WHERE user_id=:u"), {"u": user["id"]})).mappings().first()
    if sc:
        out.update(work_start_time=sc["work_start_time"], work_end_time=sc["work_end_time"], target_seconds=int(sc["target_seconds"]), workdays=list(sc["workdays"]), personal=True)
    return out


def schedule_view(sch: dict) -> dict:
    return {"work_start_time": sch["work_start_time"].strftime("%H:%M"), "work_end_time": sch["work_end_time"].strftime("%H:%M"),
            "target_seconds": sch["target_seconds"], "workdays": sch["workdays"], "personal": sch["personal"]}


def today_for(sch: dict, now: datetime | None = None) -> date:
    return A.workday_for(now or datetime.now(timezone.utc), sch["timezone"], sch["workday_cutoff"])


async def _month_inputs(s: AsyncSession, org_id: str, user_ids: list[str], first: date, last: date):
    cal = {r["day"]: (r["kind"], float(r["expected_fraction"] or 0)) for r in
           (await s.execute(text("SELECT day, kind, expected_fraction FROM calendar_days WHERE org_id=:o AND day BETWEEN :a AND :b"), {"o": org_id, "a": first, "b": last})).mappings().all()}
    leave: dict[str, dict[date, bool]] = {u: {} for u in user_ids}
    for r in (await s.execute(text("""SELECT user_id, start_day, end_day, half_day FROM leave_intervals
            WHERE user_id = ANY(CAST(:u AS uuid[])) AND status='approved' AND end_day >= :a AND start_day <= :b"""), {"u": user_ids, "a": first, "b": last})).mappings().all():
        d = max(r["start_day"], first)
        while d <= min(r["end_day"], last):
            leave[str(r["user_id"])][d] = bool(r["half_day"])
            d += timedelta(days=1)
    act: dict[str, dict[date, dict]] = {u: {} for u in user_ids}
    for r in (await s.execute(text("""SELECT ad.user_id, ad.workday, ad.net_seconds, ad.break_seconds,
              EXISTS (SELECT 1 FROM attendance_segments sg WHERE sg.user_id=ad.user_id AND sg.workday=ad.workday AND sg.kind='work') AS worked,
              EXISTS (SELECT 1 FROM attendance_segments sg WHERE sg.user_id=ad.user_id AND sg.workday=ad.workday AND sg.ended_at IS NULL) AS is_open
            FROM attendance_days ad WHERE ad.user_id = ANY(CAST(:u AS uuid[])) AND ad.workday BETWEEN :a AND :b"""), {"u": user_ids, "a": first, "b": last})).mappings().all():
        act[str(r["user_id"])][r["workday"]] = {"worked": bool(r["worked"]) or int(r["net_seconds"] or 0) > 0, "open": bool(r["is_open"]),
                                                "net_seconds": int(r["net_seconds"] or 0), "break_seconds": int(r["break_seconds"] or 0)}
    return cal, leave, act


async def _active_bounds(s: AsyncSession, schedules: dict[str, dict]) -> dict[str, tuple]:
    """uid -> (first counted day, last counted day). Days before someone joined are not 'absent'."""
    from zoneinfo import ZoneInfo
    if not schedules:
        return {}
    rows = (await s.execute(text("SELECT id, start_date, end_date, created_at FROM users WHERE id::text = ANY(CAST(:i AS text[]))"), {"i": list(schedules)})).mappings().all()
    out = {}
    for r in rows:
        try:
            tz = ZoneInfo(schedules[str(r["id"])].get("timezone") or "UTC")
        except Exception:
            tz = ZoneInfo("UTC")
        out[str(r["id"])] = (r["start_date"] or r["created_at"].astimezone(tz).date(), r["end_date"])
    return out


async def user_calendar(s: AsyncSession, user: dict, month: str, *, detail: bool = True) -> dict:
    """`user` needs id, org_id, timezone, attendance_group_key. Call inside an open transaction."""
    first, last = month_bounds(month)
    sch = await resolve_schedule(s, user)
    today = today_for(sch)
    uid = str(user["id"])
    cal, leave, act = await _month_inputs(s, str(user["org_id"]), [uid], first, last)
    af, at = (await _active_bounds(s, {uid: sch})).get(uid, (None, None))
    days, totals = build_month(first, last, today, sch["workdays"], cal, leave[uid], act[uid], sch["target_seconds"], af, at)
    if detail:
        segs: dict[str, list] = {}
        for r in (await s.execute(text("""SELECT workday, kind, break_type, start_reason, started_at, ended_at FROM attendance_segments
                WHERE user_id=:u AND workday BETWEEN :a AND :b ORDER BY started_at"""), {"u": uid, "a": first, "b": last})).mappings().all():
            segs.setdefault(r["workday"].isoformat(), []).append({
                "kind": r["kind"], "break_type": r["break_type"], "reason": r["start_reason"],
                "started_at": r["started_at"].isoformat(), "ended_at": r["ended_at"].isoformat() if r["ended_at"] else None,
                "duration_seconds": max(0, int(((r["ended_at"] or datetime.now(timezone.utc)) - r["started_at"]).total_seconds()))})
        corr: dict[str, list] = {}
        for r in (await s.execute(text("""SELECT c.id, c.workday, c.proposed_delta_work_seconds, c.reason, c.status, c.requested_at, c.decision_reason
                FROM attendance_corrections c WHERE c.user_id=:u AND c.workday BETWEEN :a AND :b ORDER BY c.requested_at"""), {"u": uid, "a": first, "b": last})).mappings().all():
            corr.setdefault(r["workday"].isoformat(), []).append({
                "id": str(r["id"]), "delta_work_seconds": r["proposed_delta_work_seconds"], "reason": r["reason"], "status": r["status"],
                "requested_at": r["requested_at"].isoformat(), "decision_reason": r["decision_reason"]})
        for d in days:
            d["segments"] = segs.get(d["date"], [])
            d["corrections"] = corr.get(d["date"], [])
            work = [x for x in d["segments"] if x["kind"] == "work"]
            d["check_in"] = work[0]["started_at"] if work else None
            last_seg = d["segments"][-1] if d["segments"] else None
            d["check_out"] = last_seg["ended_at"] if last_seg and last_seg["ended_at"] and last_seg["kind"] == "work" else None
    return {"month": month, "user_id": uid, "timezone": sch["timezone"], "today": today.isoformat(),
            "schedule": schedule_view(sch), "days": days, "totals": totals}


async def roster_month_stats(s: AsyncSession, users: list[dict], month: str) -> dict[str, dict]:
    """Per-user month totals for many users with 4 queries total."""
    if not users:
        return {}
    first, last = month_bounds(month)
    ids = [str(u["id"]) for u in users]
    cal, leave, act = await _month_inputs(s, str(users[0]["org_id"]), ids, first, last)
    out = {}
    bounds = await _active_bounds(s, {str(u["id"]): u["_schedule"] for u in users})
    for u in users:
        sch = u["_schedule"]
        af, at = bounds.get(str(u["id"]), (None, None))
        _, totals = build_month(first, last, today_for(sch), sch["workdays"], cal, leave[str(u["id"])], act[str(u["id"])], sch["target_seconds"], af, at)
        out[str(u["id"])] = totals
    return out
