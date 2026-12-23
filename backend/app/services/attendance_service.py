"""Transactional attendance engine (ATT-01..10, NFR-04, NFR-13).
Concurrency model: every mutation takes `SELECT … FOR UPDATE` on the user's row, so one person's transitions are serialised;
the exclusion constraint + one-open-segment unique index are the DB-level backstop. Time = clock_timestamp() read AFTER the lock."""
from __future__ import annotations
import hashlib, json, uuid
from dataclasses import dataclass
from datetime import datetime, time, timezone
from typing import Any, Optional
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.domain import attendance as A
from app.realtime import publish_org_event


class AttendanceError(Exception):
    def __init__(self, code: str, status: int = 409, detail: str = ""):
        super().__init__(detail or code)
        self.code, self.status, self.detail = code, status, detail or code


async def _one(s: AsyncSession, sql: str, **p) -> Optional[dict]:
    r = (await s.execute(text(sql), p)).mappings().first()
    return dict(r) if r else None


async def _all(s: AsyncSession, sql: str, **p) -> list[dict]:
    return [dict(r) for r in (await s.execute(text(sql), p)).mappings().all()]


async def audit(s, *, org_id, actor_id, action, entity_type, entity_id, before=None, after=None, reason=None, source="api"):
    await s.execute(text("""INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,before,after,reason,source)
        VALUES (:o,:a,:ac,:et,:ei,CAST(:b AS jsonb),CAST(:af AS jsonb),:r,:src)"""),
        dict(o=org_id, a=actor_id, ac=action, et=entity_type, ei=str(entity_id), b=json.dumps(before, default=str),
             af=json.dumps(after, default=str), r=reason, src=source))


async def _event(s, user_id, workday, type_, at, device, **payload):
    await s.execute(text("""INSERT INTO attendance_events(user_id,workday,type,occurred_at,device_id,payload)
        VALUES (:u,:d,:t,:at,:dev,CAST(:p AS jsonb))"""), dict(u=user_id, d=workday, t=type_, at=at, dev=device, p=json.dumps(payload, default=str)))


async def _close(s, seg, at, reason):
    await s.execute(text("UPDATE attendance_segments SET ended_at=:t, end_reason=:r WHERE id=:i AND ended_at IS NULL"), dict(t=at, r=reason, i=seg["id"]))
    await _event(s, seg["user_id"], seg["workday"], f"{seg['kind']}_end", at, seg["device_id"], reason=reason)


async def _open(s, user_id, workday, kind, at, device, break_type=None, start_reason=None):
    await s.execute(text("""INSERT INTO attendance_segments(user_id,workday,kind,break_type,start_reason,started_at,device_id)
        VALUES (:u,:d,:k,:bt,:sr,:t,:dev)"""), dict(u=user_id, d=workday, k=kind, bt=break_type, sr=start_reason, t=at, dev=device))
    await _event(s, user_id, workday, f"{kind}_start", at, device, break_type=break_type, reason=start_reason)


async def _flag(s, user_id, workday, flag):
    await s.execute(text("""INSERT INTO attendance_days(user_id,workday,timezone,target_seconds,exception_flags)
        SELECT :u,:d,'UTC',21600,CAST(:f AS jsonb) ON CONFLICT (user_id,workday) DO UPDATE
        SET exception_flags = CASE WHEN attendance_days.exception_flags @> CAST(:f AS jsonb) THEN attendance_days.exception_flags
                                   ELSE attendance_days.exception_flags || CAST(:f AS jsonb) END"""),
        dict(u=user_id, d=workday, f=json.dumps([flag])))


async def _recompute(s, user, pol, workday, now, *, scheduled: bool = True, day_kind: str | None = None) -> dict:
    tz = pol["timezone"] or user["timezone"]
    ws, we = A.workday_window(workday, tz, pol["workday_cutoff"])
    rows = await _all(s, "SELECT id, kind, break_type, start_reason, started_at, ended_at FROM attendance_segments WHERE user_id=:u AND workday=:d ORDER BY started_at ASC", u=user["id"], d=workday)
    adj = (await _one(s, "SELECT COALESCE(SUM(delta_work_seconds),0) AS x FROM attendance_adjustments WHERE user_id=:u AND workday=:d", u=user["id"], d=workday))["x"]
    hb = await _one(s, "SELECT device_id, last_heartbeat_at FROM user_active_device WHERE user_id=:u", u=user["id"])
    segs = [A.Seg(r["kind"], r["started_at"], r["ended_at"]) for r in rows]
    t = A.compute_totals(segs, now=now, window_start=ws, window_end=we, target=pol["target_seconds"], overtime_enabled=pol["overtime_enabled"],
                         last_heartbeat=hb["last_heartbeat_at"] if hb else None, stale_after=pol["stale_after_seconds"], adjustment_seconds=int(adj))
    day = await _one(s, "SELECT exception_flags, target_met_at FROM attendance_days WHERE user_id=:u AND workday=:d", u=user["id"], d=workday) or {}
    flags = list(day.get("exception_flags") or [])
    met_at = day.get("target_met_at")
    if pol["target_seconds"] > 0 and t.net >= pol["target_seconds"] and met_at is None:           # "target met" recorded exactly once
        met_at = now
        await _event(s, user["id"], workday, "target_met", now, None, net=t.net)
    open_seg = next((r for r in rows if r["ended_at"] is None), None)
    state = A.derive_state(open_kind=open_seg["kind"] if open_seg else None, has_segments=bool(rows), target_met=met_at is not None, flags=flags)
    await s.execute(text("""INSERT INTO attendance_days(user_id,workday,timezone,target_seconds,net_seconds,break_seconds,gap_seconds,overtime_seconds,
          adjustment_seconds,status,exception_flags,target_met_at,updated_at)
        VALUES (:u,:d,:tz,:tg,:n,:b,:g,:o,:adj,:st,CAST(:f AS jsonb),:m,now())
        ON CONFLICT (user_id,workday) DO UPDATE SET timezone=:tz,target_seconds=:tg,net_seconds=:n,break_seconds=:b,gap_seconds=:g,
          overtime_seconds=:o,adjustment_seconds=:adj,status=:st,target_met_at=:m,updated_at=now()"""),
        dict(u=user["id"], d=workday, tz=tz, tg=pol["target_seconds"], n=t.net, b=t.brk, g=t.gap, o=t.overtime, adj=int(adj),
             st=state.value, f=json.dumps(flags), m=met_at))
    serialized_segs = [
        {
            "id": str(r["id"]),
            "kind": r["kind"],
            "break_type": r["break_type"],
            "start_reason": r.get("start_reason"),
            "started_at": r["started_at"].isoformat(),
            "ended_at": r["ended_at"].isoformat() if r["ended_at"] else None,
            "duration_seconds": max(0, int(((r["ended_at"] or now) - r["started_at"]).total_seconds())),
        }
        for r in rows
    ]
    return dict(workday=str(workday), timezone=tz, state=state.value, net_seconds=t.net, target_seconds=pol["target_seconds"],
                remaining_seconds=max(0, pol["target_seconds"] - t.net), break_seconds=t.brk, gap_seconds=t.gap, overtime_seconds=t.overtime,
                adjustment_seconds=int(adj), uncertain_seconds=t.uncertain, flags=flags,
                target_met_at=met_at.isoformat() if met_at else None,
                current_segment_started_at=open_seg["started_at"].isoformat() if open_seg else None,
                current_segment_kind=open_seg["kind"] if open_seg else None,
                current_break_type=open_seg["break_type"] if open_seg else None,
                current_break_reason=open_seg.get("start_reason") if open_seg else None,
                active_device_id=hb["device_id"] if hb else None,
                last_heartbeat_at=hb["last_heartbeat_at"].isoformat() if hb and hb["last_heartbeat_at"] else None,
                scheduled=scheduled, day_kind=day_kind,
                workday_window_start=ws.isoformat(),
                workday_window_end=we.isoformat(),
                segments=serialized_segs,
                policy=dict(
                    group_key=pol.get("group_key", "default"),
                    auto_start=bool(pol.get("auto_start", True)),
                    overtime_enabled=bool(pol.get("overtime_enabled", False)),
                    overnight_enabled=bool(pol.get("overnight_enabled", False)),
                    stale_after_seconds=int(pol.get("stale_after_seconds", 300)),
                    break_types=list(pol.get("break_types") or ["meal", "personal", "short", "other"]),
                    work_start_time=(pol.get("work_start_time") or time(10, 0)).strftime("%H:%M"),
                    work_end_time=(pol.get("work_end_time") or time(18, 0)).strftime("%H:%M"),
                    long_break_seconds=pol.get("long_break_seconds"),
                ),
                server_time=now.isoformat())


async def _settle(s, user, pol, now) -> Optional[dict]:
    """Lazily apply time-driven rules before any action: workday boundary, stale heartbeat, target reached."""
    seg = await _one(s, "SELECT * FROM attendance_segments WHERE user_id=:u AND ended_at IS NULL", u=user["id"])
    if not seg:
        return None
    tz = pol["timezone"] or user["timezone"]
    _, boundary = A.workday_window(seg["workday"], tz, pol["workday_cutoff"])
    hbrow = await _one(s, "SELECT last_heartbeat_at FROM user_active_device WHERE user_id=:u", u=user["id"])
    hb = max(hbrow["last_heartbeat_at"], seg["started_at"]) if hbrow else seg["started_at"]
    if now >= boundary and not pol["overnight_enabled"]:
        await _close(s, seg, max(boundary, seg["started_at"]), "workday_boundary"); await _flag(s, user["id"], seg["workday"], "crossed_midnight_boundary"); return None
    if seg["kind"] == "work" and (now - hb).total_seconds() > pol["stale_after_seconds"]:
        await _close(s, seg, hb, "stale_heartbeat"); await _flag(s, user["id"], seg["workday"], "stale_session"); return None
    if seg["kind"] == "work" and not pol["overtime_enabled"]:
        closed = (await _one(s, """SELECT COALESCE(SUM(FLOOR(EXTRACT(EPOCH FROM ended_at-started_at))),0)::int AS x FROM attendance_segments
                 WHERE user_id=:u AND workday=:d AND kind='work' AND ended_at IS NOT NULL""", u=user["id"], d=seg["workday"]))["x"]
        reach = A.target_reached_at(closed, seg["started_at"], pol["target_seconds"])
        if now >= reach:
            await _close(s, seg, reach, "target_reached"); return None
    return seg


async def _break_recipients(session, user, user_id) -> set[str]:
    """Workspace admins (super-admin or org-wide attendance approvers) plus the user's manager."""
    rows = await _all(
        session,
        """SELECT DISTINCT u.id FROM users u
           JOIN user_roles ur ON ur.user_id = u.id AND ur.revoked_at IS NULL
             AND ur.effective_from <= now() AND (ur.effective_to IS NULL OR ur.effective_to > now())
           JOIN roles r ON r.id = ur.role_id AND r.status = 'active' AND r.org_id = u.org_id
           LEFT JOIN role_permissions rp ON rp.role_id = r.id
           WHERE u.org_id = :o AND u.status = 'active' AND u.id <> :u
             AND (r.is_super_admin = true OR (rp.module = 'attendance' AND rp.action = 'approve' AND rp.scope = 'org_wide'))""",
        o=user["org_id"], u=user_id,
    )
    out = {str(r["id"]) for r in rows}
    if user.get("manager_id") and str(user["manager_id"]) != str(user_id):
        out.add(str(user["manager_id"]))
    return out


async def perform(session: AsyncSession, *, user_id: str, action: str, device_id: str, idem_key: str,
                  break_type: Optional[str] = None, break_reason: Optional[str] = None, transfer: bool = False,
                  acting_admin_id: Optional[str] = None) -> dict[str, Any]:
    """action ∈ start | break_start | break_end | end | heartbeat | today.
    `acting_admin_id` marks an admin-console override: device checks are bypassed for the target's open segment and the audit actor is the admin."""
    clean_reason = break_reason.strip() if break_reason and break_reason.strip() else None
    h = hashlib.sha256(json.dumps([action, device_id, break_type, clean_reason, transfer]).encode()).hexdigest()
    org_id_broadcast: str | None = None
    break_notified = False
    resume_notified = False
    break_duration = 0
    long_break = False
    break_chat_project_id: str | None = None
    actor_name = ""
    actor_emp_type = "employee"
    async with session.begin():
        user = await _one(session, "SELECT id, org_id, name, email, employment_type, manager_id, timezone, status, attendance_group_key, start_date, end_date FROM users WHERE id=:u FOR UPDATE", u=user_id)   # per-user serialisation
        if not user or user["status"] != "active":
            raise AttendanceError("USER_INACTIVE", 403)
        org_id_broadcast = str(user["org_id"])
        actor_name = str(user.get("name") or user.get("email") or "Team member")
        actor_emp_type = str(user.get("employment_type") or "employee")
        if action not in ("today","heartbeat"):
            prior = await _one(session, "SELECT request_hash, status_code, response FROM idempotency_keys WHERE user_id=:u AND key=:k", u=user_id, k=idem_key)
            if prior:
                if prior["request_hash"] != h:
                    raise AttendanceError("IDEMPOTENCY_KEY_REUSED", 422)
                return prior["response"]
        now = (await _one(session, "SELECT clock_timestamp() AS n"))["n"]                       # server UTC, post-lock
        pol = await _one(session, """SELECT * FROM attendance_policies WHERE org_id=:o AND group_key=:g""", o=user["org_id"], g=user['attendance_group_key']) or await _one(session, """SELECT * FROM attendance_policies WHERE org_id=:o AND group_key='default'""", o=user["org_id"]) \
            or dict(target_seconds=A.DEFAULT_TARGET_SECONDS, workdays=[1, 2, 3, 4, 5], timezone=None, workday_cutoff=time(0, 0), auto_start=True,
                    overtime_enabled=False, overnight_enabled=False, stale_after_seconds=300, break_types=["meal", "personal", "short", "other"])
        sched = await _one(session, "SELECT work_start_time, work_end_time, target_seconds, workdays FROM user_attendance_schedules WHERE user_id=:u", u=user_id)
        if sched:
            pol = dict(pol)
            pol.update(target_seconds=int(sched["target_seconds"]), workdays=list(sched["workdays"]),
                       work_start_time=sched["work_start_time"], work_end_time=sched["work_end_time"])
        tz = pol["timezone"] or user["timezone"]
        workday = A.workday_for(now, tz, pol["workday_cutoff"])
        cal = await _one(session, "SELECT kind,expected_fraction FROM calendar_days WHERE org_id=:o AND day=:d", o=user["org_id"], d=workday)
        leave = await _one(session, "SELECT bool_or(half_day) AS half_day,bool_or(NOT half_day) AS full_day FROM leave_intervals WHERE user_id=:u AND status='approved' AND :d BETWEEN start_day AND end_day", u=user_id, d=workday)
        on_leave = bool(leave and leave.get('full_day'))
        if (user['start_date'] and workday < user['start_date']) or (user['end_date'] and workday > user['end_date']): on_leave = True
        scheduled = A.is_scheduled_workday(workday, pol["workdays"], cal["kind"] if cal else None, on_leave)
        fraction = 1.0
        if cal and cal['kind']=='half_day': fraction=min(fraction,float(cal['expected_fraction'] or 0.5))
        if leave and leave.get('half_day'): fraction=min(fraction,0.5)
        if not scheduled: fraction=0.0
        pol = dict(pol); pol['target_seconds']=int(pol['target_seconds']*fraction)
        open_seg = await _settle(session, user, pol, now)

        if action == "start":
            day = await _one(session, "SELECT target_met_at FROM attendance_days WHERE user_id=:u AND workday=:d", u=user_id, d=workday) or {}
            if not scheduled:
                raise AttendanceError("NOT_A_SCHEDULED_WORKDAY", 422)
            if day.get("target_met_at") and not pol["overtime_enabled"]:
                raise AttendanceError("TARGET_ALREADY_MET", 409)
            if open_seg:
                if open_seg["device_id"] != device_id:
                    if not transfer:
                        raise AttendanceError("ACTIVE_ON_OTHER_DEVICE", 409, "Another device holds the active timer; retry with transfer=true")
                    await _close(session, open_seg, now, "transferred"); open_seg = None
                else:
                    raise AttendanceError("ALREADY_ACTIVE", 409)
            await _open(session, user_id, workday, "work", now, device_id)
        elif action in ("break_start", "break_end", "end", "heartbeat"):
            if not open_seg:
                if action == "heartbeat":
                    pass
                else:
                    raise AttendanceError("NO_ACTIVE_SEGMENT", 409)
            elif acting_admin_id and action != "heartbeat":
                device_id = open_seg["device_id"]
            elif open_seg["device_id"] != device_id:
                raise AttendanceError("ACTIVE_ON_OTHER_DEVICE", 409)
            if action == "break_start":
                if not clean_reason or len(clean_reason) < 2:
                    raise AttendanceError("REASON_REQUIRED", 422, "A break reason is required.")
                if open_seg["kind"] != "work": raise AttendanceError("NOT_WORKING", 409)
                if break_type and break_type not in pol["break_types"]: raise AttendanceError("INVALID_BREAK_TYPE", 422)
                bt = break_type or "other"
                await _close(session, open_seg, now, "break")
                await _open(session, user_id, workday, "break", now, device_id, bt, clean_reason)
                recipients = await _break_recipients(session, user, user_id) if pol.get('notify_admin_on_break', True) else set()
                if recipients:
                    msg_txt = f"{actor_name} ({actor_emp_type}) started a {bt} break" + (f": {clean_reason}" if clean_reason else ".")
                    notif_payload = json.dumps({
                        "user_id": str(user_id),
                        "user_name": actor_name,
                        "user_email": user.get("email"),
                        "employment_type": actor_emp_type,
                        "break_type": bt,
                        "reason": clean_reason,
                        "workday": str(workday),
                        "title": f"{actor_name} started a {bt} break",
                        "message": msg_txt,
                    })
                    dedupe = f"att:break:{user_id}:{now.isoformat()}"
                    for rec_id in recipients:
                        await session.execute(
                            text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:r,'attendance.break_started',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                            dict(r=rec_id, k=dedupe, p=notif_payload),
                        )
                    break_notified = True
                # Also post break notice into active Team Collaboration chat so Admins & teammates see it immediately
                proj_id = (
                    await session.execute(
                        text("SELECT id FROM collab_projects WHERE org_id=:o AND status <> 'archived' ORDER BY updated_at DESC LIMIT 1"),
                        {"o": user["org_id"]},
                    )
                ).scalar()
                if not proj_id:
                    proj_id = (
                        await session.execute(
                            text("INSERT INTO collab_projects(org_id, name, description, status, created_by) VALUES (:o, 'QEVN Delivery & Ops Workspace', 'Shared team workspace', 'active', :u) RETURNING id"),
                            {"o": user["org_id"], "u": user_id},
                        )
                    ).scalar_one()
                chat_msg = f"☕ Break Notice — {actor_name} ({actor_emp_type}) started a {bt} break" + (f" — Reason: {clean_reason}" if clean_reason else ".")
                await session.execute(
                    text("INSERT INTO collab_messages(project_id, org_id, author_id, channel, body) VALUES (:p, :o, :u, 'general', :bd)"),
                    {"p": proj_id, "o": user["org_id"], "u": user_id, "bd": chat_msg},
                )
                break_chat_project_id = str(proj_id)
            elif action == "break_end":
                if open_seg["kind"] != "break": raise AttendanceError("NOT_ON_BREAK", 409)
                break_duration = max(0, int((now - open_seg["started_at"]).total_seconds()))
                await _close(session, open_seg, now, "resume"); await _open(session, user_id, workday, "work", now, device_id)
                lb = pol.get("long_break_seconds")
                long_break = bool(lb and break_duration > int(lb))
                if long_break:
                    await _flag(session, user_id, workday, "long_break")
                recipients = await _break_recipients(session, user, user_id) if pol.get("notify_admin_on_break", True) else set()
                if recipients:
                    ev = "attendance.long_break" if long_break else "attendance.break_ended"
                    mins = break_duration // 60
                    txt = f"{actor_name} resumed work after a {mins} min break" + (" — longer than the allowed break." if long_break else ".")
                    pl = json.dumps({"user_id": str(user_id), "user_name": actor_name, "employment_type": actor_emp_type, "workday": str(workday),
                                     "break_duration_seconds": break_duration, "break_ended_at": now.isoformat(), "status": "working",
                                     "long_break": long_break, "title": f"{actor_name} resumed work", "message": txt})
                    for rec_id in recipients:
                        await session.execute(text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:r,:e,:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                                              dict(r=rec_id, e="attendance.break_ended", k=f"att:break_end:{user_id}:{now.isoformat()}", p=pl))
                        if long_break:
                            await session.execute(text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:r,:e,:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                                                  dict(r=rec_id, e="attendance.long_break", k=f"att:long_break:{user_id}:{now.isoformat()}", p=pl))
                    resume_notified = True
                    proj = (await session.execute(text("SELECT id FROM collab_projects WHERE org_id=:o AND status <> 'archived' ORDER BY updated_at DESC LIMIT 1"), {"o": user["org_id"]})).scalar()
                    if proj:
                        await session.execute(text("INSERT INTO collab_messages(project_id, org_id, author_id, channel, body) VALUES (:p,:o,:u,'general',:bd)"),
                                              {"p": proj, "o": user["org_id"], "u": user_id, "bd": f"▶️ Back at work — {actor_name} resumed after a {mins} min break."})
                        break_chat_project_id = str(proj)
            elif action == "end":
                await _close(session, open_seg, now, "logout")
        if action != "today":
            if action != "heartbeat" or open_seg:
                await session.execute(text("""INSERT INTO user_active_device(user_id,device_id,last_heartbeat_at) VALUES (:u,:d,:n)
                    ON CONFLICT (user_id) DO UPDATE SET device_id=:d, last_heartbeat_at=:n"""), dict(u=user_id, d=device_id, n=now))
        day_kind = "leave" if on_leave else ("half_day_leave" if (leave and leave.get("half_day")) else (cal["kind"] if cal else ("scheduled" if scheduled else "weekly_off")))
        result = await _recompute(session, user, pol, workday, now, scheduled=scheduled, day_kind=day_kind)
        if action not in ("today", "heartbeat"):
            await audit(session, org_id=user["org_id"], actor_id=acting_admin_id or user_id, action=f"attendance.{action}", entity_type="attendance_day",
                        entity_id=f"{user_id}:{workday}",
                        after={"state": result["state"], "net_seconds": result["net_seconds"], "break_type": break_type, "break_reason": clean_reason} if action == "break_start" else {"state": result["state"], "net_seconds": result["net_seconds"]},
                        reason=clean_reason if action == "break_start" else None,
                        source=("admin_override" if acting_admin_id else f"device:{device_id}"))
            if acting_admin_id:
                await session.execute(text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:r,'attendance.admin_action',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                                      dict(r=user_id, k=f"att:admin:{user_id}:{now.isoformat()}", p=json.dumps({"action": action, "by": acting_admin_id, "title": "An administrator updated your timer", "message": f"Your timer was changed by an administrator ({action.replace('_', ' ')})."})))
        if action not in ("today","heartbeat"):
            await session.execute(text("INSERT INTO idempotency_keys(user_id,key,request_hash,status_code,response) VALUES (:u,:k,:h,200,CAST(:r AS jsonb))"),
                                  dict(u=user_id, k=idem_key, h=h, r=json.dumps(result)))
    if action not in ("today", "heartbeat") and org_id_broadcast:
        await publish_org_event(
            org_id_broadcast,
            "attendance.changed",
            {
                "user_id": str(user_id),
                "user_name": actor_name,
                "action": action,
                "state": result.get("state"),
                "break_type": break_type,
                "break_reason": clean_reason,
            },
        )
        if break_notified:
            await publish_org_event(
                org_id_broadcast,
                "attendance.break_started",
                {
                    "user_id": str(user_id),
                    "user_name": actor_name,
                    "employment_type": actor_emp_type,
                    "break_type": break_type or "other",
                    "reason": clean_reason,
                    "project_id": break_chat_project_id,
                },
            )
            await publish_org_event(org_id_broadcast, "notification.created", {"event": "attendance.break_started", "user_name": actor_name, "reason": clean_reason})
        if resume_notified:
            await publish_org_event(org_id_broadcast, "attendance.break_ended", {"user_id": str(user_id), "user_name": actor_name, "break_duration_seconds": break_duration, "long_break": long_break})
            await publish_org_event(org_id_broadcast, "notification.created", {"event": "attendance.break_ended", "user_name": actor_name})
        if acting_admin_id:
            await publish_org_event(org_id_broadcast, "notification.created", {"event": "attendance.admin_action", "user_name": actor_name})
        if break_chat_project_id:
            await publish_org_event(
                org_id_broadcast,
                "collab.message",
                {"project_id": break_chat_project_id, "channel": "general", "author_name": actor_name, "break_notice": True},
            )
    return result


async def ensure_login_auto_start(session: AsyncSession, *, user_id: str, device_id: str = "qevn-web") -> dict[str, Any] | None:
    """Start the user's attendance work segment automatically on login when auto_start is enabled."""
    async with session.begin():
        pol = await _one(
            session,
            """SELECT coalesce(g.auto_start, d.auto_start, true) AS auto_start
               FROM users u
               LEFT JOIN attendance_policies g ON g.org_id = u.org_id AND g.group_key = u.attendance_group_key
               LEFT JOIN attendance_policies d ON d.org_id = u.org_id AND d.group_key = 'default'
               WHERE u.id = :u""",
            u=user_id,
        )
    if pol is not None and not pol["auto_start"]:
        return None
    try:
        return await perform(
            session,
            user_id=user_id,
            action="start",
            device_id=device_id,
            idem_key=f"login-auto:{uuid.uuid4()}",
        )
    except AttendanceError as e:
        if e.code in ("ALREADY_ACTIVE", "ACTIVE_ON_OTHER_DEVICE", "NOT_A_SCHEDULED_WORKDAY", "TARGET_ALREADY_MET", "USER_INACTIVE"):
            return None
        return None


# ── Corrections (ATT-10, AC-10): never edits original events; approval appends an adjustment ──
async def request_correction(session: AsyncSession, *, user_id: str, workday, delta_work_seconds: int, reason: str, proposed_start=None, proposed_end=None, idem_key: str | None=None) -> str:
    if not reason.strip():
        raise AttendanceError("REASON_REQUIRED", 422)
    async with session.begin():
        request_hash=hashlib.sha256(json.dumps(["correction",str(workday),delta_work_seconds,reason,proposed_start,proposed_end],default=str).encode()).hexdigest()
        if idem_key:
            prior=await _one(session,"SELECT request_hash,response FROM idempotency_keys WHERE user_id=:u AND key=:k",u=user_id,k=idem_key)
            if prior:
                if prior['request_hash']!=request_hash: raise AttendanceError("IDEMPOTENCY_KEY_REUSED",422)
                return str(prior['response']['id'])
        u = await _one(session, "SELECT org_id,manager_id FROM users WHERE id=:u", u=user_id)
        row = await _one(session, """INSERT INTO attendance_corrections(user_id,workday,proposed_delta_work_seconds,proposed_start,proposed_end,reason)
            VALUES (:u,:d,:x,:ps,:pe,:r) RETURNING id""", u=user_id, d=workday, x=delta_work_seconds, ps=proposed_start, pe=proposed_end, r=reason)
        await audit(session, org_id=u["org_id"], actor_id=user_id, action="attendance.correction_requested", entity_type="attendance_correction",
                    entity_id=row["id"], after={"delta": delta_work_seconds, "workday": str(workday)}, reason=reason)
        if u['manager_id']:
            await session.execute(text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:m,'attendance.correction_requested',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),dict(m=u['manager_id'],k=f"attendance:correction:{row['id']}:requested",p=json.dumps({"correction_id":str(row['id']),"user_id":user_id,"workday":str(workday)})))
        await _flag(session, user_id, workday, "correction_pending")
        if idem_key: await session.execute(text("INSERT INTO idempotency_keys(user_id,key,request_hash,status_code,response) VALUES (:u,:k,:h,201,CAST(:r AS jsonb))"),dict(u=user_id,k=idem_key,h=request_hash,r=json.dumps({"id":str(row["id"])})))
        return str(row["id"])


async def decide_correction(session: AsyncSession, *, correction_id: str, approver_id: str, approve: bool, decision_reason: str, authorize, idem_key: str | None=None) -> None:
    """`authorize(requester_user_id)` must raise Forbidden unless approver has attendance.approve scope over the requester."""
    async with session.begin():
        request_hash=hashlib.sha256(json.dumps(["correction_decision",correction_id,approver_id,approve,decision_reason]).encode()).hexdigest()
        if idem_key:
            prior=await _one(session,"SELECT request_hash FROM idempotency_keys WHERE user_id=:u AND key=:k",u=approver_id,k=idem_key)
            if prior:
                if prior['request_hash']!=request_hash: raise AttendanceError("IDEMPOTENCY_KEY_REUSED",422)
                return
        c = await _one(session, "SELECT * FROM attendance_corrections WHERE id=:i FOR UPDATE", i=correction_id)
        if not c or c["status"] != "pending":
            raise AttendanceError("NOT_PENDING", 409)
        if str(c["user_id"]) == str(approver_id):
            raise AttendanceError("SELF_APPROVAL_FORBIDDEN", 403)
        authorize(str(c["user_id"]))
        org = (await _one(session, "SELECT org_id FROM users WHERE id=:u", u=c["user_id"]))["org_id"]
        await session.execute(text("UPDATE attendance_corrections SET status=:s, approver_id=:a, decided_at=now(), decision_reason=:r WHERE id=:i"),
                              dict(s="approved" if approve else "rejected", a=approver_id, r=decision_reason, i=correction_id))
        if approve:
            await session.execute(text("INSERT INTO attendance_adjustments(correction_id,user_id,workday,delta_work_seconds) VALUES (:c,:u,:d,:x)"),
                                  dict(c=correction_id, u=c["user_id"], d=c["workday"], x=c["proposed_delta_work_seconds"]))
        await audit(session, org_id=org, actor_id=approver_id, action=f"attendance.correction_{'approved' if approve else 'rejected'}",
                    entity_type="attendance_correction", entity_id=correction_id, before={"status": "pending"},
                    after={"status": "approved" if approve else "rejected", "delta": c["proposed_delta_work_seconds"]}, reason=decision_reason)
        await session.execute(text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:u,:e,:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),dict(u=c['user_id'],e=f"attendance.correction_{'approved' if approve else 'rejected'}",k=f"attendance:correction:{correction_id}:decided",p=json.dumps({"correction_id":correction_id,"approved":approve})))
        if idem_key: await session.execute(text("INSERT INTO idempotency_keys(user_id,key,request_hash,status_code,response) VALUES (:u,:k,:h,200,CAST(:r AS jsonb))"),dict(u=approver_id,k=idem_key,h=request_hash,r=json.dumps({"ok":True})))
