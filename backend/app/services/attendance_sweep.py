"""Proactive attendance sweeps run by the worker (ATT-08): forgotten logouts and breaks that run too long.

Segments stay append-only: a sweep only *closes* an open segment through the same `_settle` rules the lazy path uses
(workday boundary / stale heartbeat), so no hours are invented — the day is flagged `missing_logout` for review instead.
"""
from __future__ import annotations

import json
from datetime import datetime, time
from typing import Any

from sqlalchemy import text

from app.domain import attendance as A
from app.realtime import publish_org_event
from app.services import attendance_service as svc


async def _policy(session, user) -> dict:
    org, grp = user["org_id"], user["attendance_group_key"]
    return (await svc._one(session, "SELECT * FROM attendance_policies WHERE org_id=:o AND group_key=:g", o=org, g=grp)) \
        or (await svc._one(session, "SELECT * FROM attendance_policies WHERE org_id=:o AND group_key='default'", o=org)) \
        or dict(target_seconds=A.DEFAULT_TARGET_SECONDS, workdays=[1, 2, 3, 4, 5], timezone=None, workday_cutoff=time(0, 0), auto_start=True,
                overtime_enabled=False, overnight_enabled=False, stale_after_seconds=300, break_types=["meal", "personal", "short", "other"])


async def _notify(session, user, recipients: set[str], event: str, dedupe: str, title: str, message: str, extra: dict[str, Any]) -> None:
    pl = json.dumps({"user_id": str(user["id"]), "user_name": user["name"], "title": title, "message": message, **extra}, default=str)
    for rec in recipients:
        await session.execute(text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:r,:e,:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                              dict(r=rec, e=event, k=f"{dedupe}:{rec}", p=pl))


async def sweep_open_segments(SessionLocal) -> dict[str, int]:
    stats = {"checked": 0, "missing_logout": 0, "long_break_alerts": 0, "errors": 0}
    async with SessionLocal() as s:
        async with s.begin():
            ids = [str(r[0]) for r in (await s.execute(text(
                "SELECT s.user_id FROM attendance_segments s JOIN users u ON u.id = s.user_id WHERE s.ended_at IS NULL AND u.status='active'"))).all()]
    for uid in ids:
        stats["checked"] += 1
        events: list[tuple[str, str, dict]] = []
        try:
            async with SessionLocal() as s:
                async with s.begin():
                    user = await svc._one(s, "SELECT id, org_id, name, email, employment_type, manager_id, timezone, status, attendance_group_key FROM users WHERE id=:u FOR UPDATE", u=uid)
                    seg = await svc._one(s, "SELECT * FROM attendance_segments WHERE user_id=:u AND ended_at IS NULL", u=uid)
                    if not user or not seg:
                        continue
                    pol = await _policy(s, user)
                    now = (await svc._one(s, "SELECT clock_timestamp() AS n"))["n"]
                    still_open = await svc._settle(s, user, pol, now)
                    if still_open is None:
                        closed = await svc._one(s, "SELECT end_reason, ended_at FROM attendance_segments WHERE id=:i", i=seg["id"])
                        if closed and closed["end_reason"] in ("workday_boundary", "stale_heartbeat"):
                            await svc._flag(s, uid, seg["workday"], "missing_logout")
                            await svc.audit(s, org_id=user["org_id"], actor_id=None, action="attendance.missing_logout", entity_type="attendance_segment",
                                            entity_id=seg["id"], after={"end_reason": closed["end_reason"], "closed_at": closed["ended_at"], "workday": str(seg["workday"])}, source="worker")
                            rec = await svc._break_recipients(s, user, uid)
                            await _notify(s, user, rec, "attendance.missing_logout", f"att:missing_logout:{seg['id']}", f"{user['name']} did not log out",
                                          f"{user['name']}'s session was closed automatically ({closed['end_reason'].replace('_', ' ')}). Review the day before it feeds reports.",
                                          {"workday": str(seg["workday"]), "end_reason": closed["end_reason"]})
                            stats["missing_logout"] += 1
                            events.append((str(user["org_id"]), "attendance.missing_logout", {"user_id": str(uid)}))
                    elif still_open["kind"] == "break":
                        lb = pol.get("long_break_seconds")
                        elapsed = int((now - still_open["started_at"]).total_seconds())
                        if lb and elapsed > int(lb) and pol.get("notify_admin_on_break", True):
                            rec = await svc._break_recipients(s, user, uid)
                            await _notify(s, user, rec, "attendance.long_break_ongoing", f"att:long_break_ongoing:{still_open['id']}", f"{user['name']} is on a long break",
                                          f"{user['name']} has been on break for {elapsed // 60} min (limit {int(lb) // 60} min).",
                                          {"break_seconds": elapsed, "limit_seconds": int(lb), "break_reason": still_open.get("start_reason")})
                            await svc._flag(s, uid, still_open["workday"], "long_break")
                            stats["long_break_alerts"] += 1
                            events.append((str(user["org_id"]), "attendance.long_break", {"user_id": str(uid)}))
            for org_id, ev, payload in events:
                await publish_org_event(org_id, ev, payload)
                await publish_org_event(org_id, "notification.created", {"event": ev, **payload})
        except Exception as exc:                                    # one bad row must not stop the sweep
            stats["errors"] += 1
            print(json.dumps({"event": "attendance_sweep_user_failed", "user_id": uid, "error": str(exc)[:200]}), flush=True)
    return stats
