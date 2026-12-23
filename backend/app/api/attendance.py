from __future__ import annotations
from datetime import date, datetime, time, timedelta, timezone
import json, re, uuid
from typing import Optional
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field,model_validator
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_principal, get_session, idempotency_key, load_user_ctx, require_admin, require_perm
from app.domain.rbac import Forbidden, Principal, require
from app.domain.rbac import UserCtx,allows
from app.services import attendance_service as svc
from app.services import attendance_calendar as cal_svc

router = APIRouter(prefix="/attendance", tags=["attendance"])


class DeviceBody(BaseModel):
    device_id: str = Field(min_length=1, max_length=128)
    transfer: bool = False


class BreakBody(BaseModel):
    device_id: str = Field(min_length=1, max_length=128)
    break_type: Optional[str] = None
    reason: str = Field(min_length=2, max_length=500)


class CorrectionBody(BaseModel):
    workday: date
    delta_work_seconds: int = Field(ge=-57600, le=57600)
    reason: str = Field(min_length=3, max_length=2000)
    proposed_start: Optional[datetime] = None
    proposed_end: Optional[datetime] = None

    @model_validator(mode='after')
    def validate_proposed_window(self):
        if self.workday > datetime.now(timezone.utc).date() + timedelta(days=1):
            raise ValueError("workday cannot be in the future")
        if self.delta_work_seconds == 0:
            raise ValueError("delta_work_seconds must be non-zero")
        if (self.proposed_start is None)!=(self.proposed_end is None): raise ValueError("proposed_start and proposed_end must be supplied together")
        if self.proposed_start is not None:
            if self.proposed_start.tzinfo is None or self.proposed_end.tzinfo is None: raise ValueError("proposed times must include a timezone")
            if self.proposed_end<=self.proposed_start: raise ValueError("proposed_end must be after proposed_start")
        return self


class DecisionBody(BaseModel):
    approve: bool
    reason: str = Field(min_length=3, max_length=2000)


async def _run(session, p: Principal, action: str, key: str, device: str, **kw):
    try:
        return await svc.perform(session, user_id=p.user.user_id, action=action, device_id=device, idem_key=key, **kw)
    except svc.AttendanceError as e:
        raise HTTPException(e.status, {"code": e.code, "message": e.detail})


@router.get("/today")
async def today(device_id: str = Header("web", alias="X-Device-Id"), p: Principal = Depends(require_perm("attendance", "view")), s: AsyncSession = Depends(get_session)):
    return await _run(s, p, "today", "-", device_id)

@router.post("/work/start")
async def start(b: DeviceBody, key: str = Depends(idempotency_key), p: Principal = Depends(require_perm("attendance", "create")), s: AsyncSession = Depends(get_session)):
    return await _run(s, p, "start", key, b.device_id, transfer=b.transfer)

@router.post("/break/start")
async def break_start(b: BreakBody, key: str = Depends(idempotency_key), p: Principal = Depends(require_perm("attendance", "create")), s: AsyncSession = Depends(get_session)):
    if len(b.reason.strip()) < 2:
        raise HTTPException(422, {"code": "REASON_REQUIRED", "message": "Break reason cannot be blank."})
    return await _run(s, p, "break_start", key, b.device_id, break_type=b.break_type, break_reason=b.reason)

@router.post("/break/end")
async def break_end(b: DeviceBody, key: str = Depends(idempotency_key), p: Principal = Depends(require_perm("attendance", "create")), s: AsyncSession = Depends(get_session)):
    return await _run(s, p, "break_end", key, b.device_id)

@router.post("/work/end")
async def end(b: DeviceBody, key: str = Depends(idempotency_key), p: Principal = Depends(require_perm("attendance", "create")), s: AsyncSession = Depends(get_session)):
    return await _run(s, p, "end", key, b.device_id)

@router.post("/heartbeat")
async def heartbeat(b: DeviceBody, p: Principal = Depends(require_perm("attendance", "create")), s: AsyncSession = Depends(get_session)):
    import uuid
    return await _run(s, p, "heartbeat", str(uuid.uuid4()), b.device_id)

@router.post("/corrections", status_code=201)
async def correction(b: CorrectionBody,key:str=Depends(idempotency_key),p: Principal = Depends(require_perm("attendance", "create")), s: AsyncSession = Depends(get_session)):
    try:
        return {"id": await svc.request_correction(s, user_id=p.user.user_id, workday=b.workday, delta_work_seconds=b.delta_work_seconds, reason=b.reason,proposed_start=b.proposed_start,proposed_end=b.proposed_end,idem_key=key)}
    except svc.AttendanceError as e:
        raise HTTPException(e.status, {"code": e.code, "message": e.detail})

@router.get("/corrections/pending")
async def pending_corrections(p:Principal=Depends(require_perm("attendance","approve")),s:AsyncSession=Depends(get_session)):
    from sqlalchemy import text
    async with s.begin(): rows=(await s.execute(text("SELECT c.id,c.user_id,u.name user_name,u.email user_email,u.avatar_url user_avatar_url,u.role_title user_role_title,d.name department_name,t.name team_name,c.workday,c.proposed_delta_work_seconds,c.proposed_start,c.proposed_end,c.reason,c.status,c.requested_at,u.org_id,u.department_id,u.team_id,u.manager_id FROM attendance_corrections c JOIN users u ON u.id=c.user_id LEFT JOIN departments d ON d.id=u.department_id LEFT JOIN teams t ON t.id=u.team_id WHERE u.org_id=:o AND c.status='pending' ORDER BY c.requested_at"),{"o":p.user.org_id})).mappings().all()
    result=[]
    for r in rows:
        target=UserCtx(str(r['user_id']),str(r['org_id']),str(r['department_id']) if r['department_id'] else None,str(r['team_id']) if r['team_id'] else None,str(r['manager_id']) if r['manager_id'] else None)
        if allows(p,'attendance','approve',target): result.append({k:v for k,v in dict(r).items() if k not in ('org_id','department_id','team_id','manager_id')})
    return result

@router.get("/corrections/mine")
async def my_corrections(limit: int = 100, p: Principal = Depends(require_perm("attendance", "view")), s: AsyncSession = Depends(get_session)):
    """Self-service: the caller's own correction requests with status, approver and decision reason (no approve permission needed)."""
    from sqlalchemy import text
    async with s.begin():
        rows = (await s.execute(text("""SELECT c.id, c.workday, c.proposed_delta_work_seconds, c.proposed_start, c.proposed_end, c.reason, c.status,
                   c.requested_at, c.approver_id, ap.name AS approver_name, c.decided_at, c.decision_reason
                   FROM attendance_corrections c LEFT JOIN users ap ON ap.id = c.approver_id
                   WHERE c.user_id = :u ORDER BY c.requested_at DESC LIMIT :l"""), {"u": p.user.user_id, "l": max(1, min(limit, 500))})).mappings().all()
    return [{k: (str(v) if k in ("id", "approver_id") and v else (v.isoformat() if hasattr(v, "isoformat") else v)) for k, v in dict(r).items()} for r in rows]

@router.get("/corrections/history")
async def corrections_history(p:Principal=Depends(require_perm("attendance","approve")),s:AsyncSession=Depends(get_session)):
    from sqlalchemy import text
    async with s.begin(): rows=(await s.execute(text("SELECT c.id,c.user_id,u.name user_name,u.email user_email,c.workday,c.proposed_delta_work_seconds,c.proposed_start,c.proposed_end,c.reason,c.status,c.requested_at,c.approver_id,ap.name approver_name,c.decided_at,c.decision_reason,u.org_id,u.department_id,u.team_id,u.manager_id FROM attendance_corrections c JOIN users u ON u.id=c.user_id LEFT JOIN users ap ON ap.id=c.approver_id WHERE u.org_id=:o AND c.status<>'pending' ORDER BY c.decided_at DESC LIMIT 200"),{"o":p.user.org_id})).mappings().all()
    result=[]
    for r in rows:
        target=UserCtx(str(r['user_id']),str(r['org_id']),str(r['department_id']) if r['department_id'] else None,str(r['team_id']) if r['team_id'] else None,str(r['manager_id']) if r['manager_id'] else None)
        if allows(p,'attendance','approve',target): result.append({k:v for k,v in dict(r).items() if k not in ('org_id','department_id','team_id','manager_id')})
    return result

@router.get("/team")
async def team_attendance(day: date | None = None, p: Principal = Depends(require_perm("attendance", "view")), s: AsyncSession = Depends(get_session)):
    from sqlalchemy import text
    async with s.begin():
        rows = (await s.execute(text("""
            SELECT u.id, u.name, u.email, u.role_title, u.employment_type, u.avatar_url, u.org_id, u.department_id, u.team_id, u.manager_id,
                   d.name department_name, t.name team_name,
                   ad.workday, ad.status, ad.net_seconds, ad.target_seconds, ad.break_seconds, ad.gap_seconds,
                   ad.overtime_seconds, ad.adjustment_seconds, ad.exception_flags, ad.updated_at,
                   osg.kind AS open_kind, osg.break_type AS open_break_type, osg.start_reason AS open_break_reason, osg.started_at AS open_started_at
            FROM users u
            LEFT JOIN departments d ON d.id = u.department_id
            LEFT JOIN teams t ON t.id = u.team_id
            LEFT JOIN attendance_policies ap ON ap.org_id = u.org_id AND ap.group_key = 'default'
            LEFT JOIN attendance_days ad ON ad.user_id = u.id AND ad.workday = COALESCE(CAST(:day AS date), (now() AT TIME ZONE COALESCE(ap.timezone, u.timezone, 'UTC'))::date)
            LEFT JOIN attendance_segments osg ON osg.user_id = u.id AND osg.ended_at IS NULL
            WHERE u.org_id = :o AND u.status = 'active'
            ORDER BY u.name
        """), {"o": p.user.org_id, "day": day})).mappings().all()
    visible = []
    for r in rows:
        target = UserCtx(str(r["id"]), str(r["org_id"]), str(r["department_id"]) if r["department_id"] else None, str(r["team_id"]) if r["team_id"] else None, str(r["manager_id"]) if r["manager_id"] else None)
        if allows(p, "attendance", "view", target):
            visible.append({
                "user_id": str(r["id"]),
                "name": r["name"],
                "email": r["email"],
                "role_title": r["role_title"],
                "employment_type": r["employment_type"],
                "avatar_url": r["avatar_url"],
                "department_name": r["department_name"],
                "team_name": r["team_name"],
                "workday": str(r["workday"]) if r["workday"] else None,
                "status": ("working" if r["open_kind"] == "work" else "on_break" if r["open_kind"] == "break" else (r["status"] or "not_started")),
                "net_seconds": r["net_seconds"] or 0,
                "target_seconds": r["target_seconds"] or 21600,
                "break_seconds": r["break_seconds"] or 0,
                "gap_seconds": r["gap_seconds"] or 0,
                "overtime_seconds": r["overtime_seconds"] or 0,
                "adjustment_seconds": r["adjustment_seconds"] or 0,
                "exception_flags": r["exception_flags"] or [],
                "open_break_type": r["open_break_type"],
                "open_break_reason": r["open_break_reason"],
                "open_started_at": r["open_started_at"].isoformat() if r["open_started_at"] else None,
                "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None,
            })
    return visible

@router.post("/corrections/{cid}/decision")
async def decide(cid: str, b: DecisionBody,key:str=Depends(idempotency_key),p: Principal = Depends(require_perm("attendance", "approve")), s: AsyncSession = Depends(get_session)):
    from sqlalchemy import text
    async with s.begin():
        owner = (await s.execute(text("SELECT user_id FROM attendance_corrections WHERE id=:i"), {"i": cid})).scalar()
    if owner is None:
        raise HTTPException(404)
    target = await load_user_ctx(s, str(owner))

    def authorize(_uid: str):
        require(p, "attendance", "approve", target)        # record-level scope check (AC-11): out-of-scope => 404, no existence leak

    try:
        await svc.decide_correction(s, correction_id=cid, approver_id=p.user.user_id, approve=b.approve, decision_reason=b.reason, authorize=authorize,idem_key=key)
    except Forbidden:
        raise HTTPException(404)
    except svc.AttendanceError as e:
        raise HTTPException(e.status, {"code": e.code, "message": e.detail})
    return {"ok": True}


# ───────────────────────── Monthly calendar & admin attendance management ─────────────────────────
_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_USER_COLS = "id, org_id, name, email, timezone, attendance_group_key, status"


def _month_or_current(month: str | None) -> str:
    if month is None:
        return datetime.now(timezone.utc).strftime("%Y-%m")
    if not _MONTH_RE.match(month):
        raise HTTPException(422, "month must be YYYY-MM")
    return month


async def _user_row(s: AsyncSession, org_id: str, user_id: str) -> dict:
    from sqlalchemy import text
    r = (await s.execute(text(f"SELECT {_USER_COLS} FROM users WHERE id=:u AND org_id=:o"), {"u": user_id, "o": org_id})).mappings().first()
    if not r:
        raise HTTPException(404)
    return dict(r)


@router.get("/calendar")
async def attendance_calendar(month: str | None = None, user_id: str | None = None, p: Principal = Depends(require_perm("attendance", "view")), s: AsyncSession = Depends(get_session)):
    month = _month_or_current(month)
    target = user_id or p.user.user_id
    if target != p.user.user_id:
        try:
            ctx = await load_user_ctx(s, target)
            if ctx is None:
                raise HTTPException(404)
            require(p, "attendance", "view", ctx)
        except Forbidden:
            raise HTTPException(404)
    async with s.begin():
        user = await _user_row(s, p.user.org_id, target)
        return await cal_svc.user_calendar(s, user, month)


@router.get("/admin/overview")
async def admin_overview(month: str | None = None, search: str = "", role: str = "", status: str = "", p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    from sqlalchemy import text
    from zoneinfo import ZoneInfo
    from app.services.passcodes import primary_role_from
    month = _month_or_current(month)
    now = datetime.now(timezone.utc)
    async with s.begin():
        rows = (await s.execute(text("""
            SELECT u.id, u.org_id, u.name, u.email, u.avatar_url, u.role_title, u.timezone, u.attendance_group_key,
                   d.name AS department_name, t.name AS team_name,
                   coalesce(bool_or(r.is_super_admin), false) AS is_super_admin,
                   coalesce(array_agg(DISTINCT r.key) FILTER (WHERE r.id IS NOT NULL), '{}') AS role_keys
            FROM users u
            LEFT JOIN departments d ON d.id = u.department_id
            LEFT JOIN teams t ON t.id = u.team_id
            LEFT JOIN user_roles ur ON ur.user_id = u.id AND ur.revoked_at IS NULL AND ur.effective_from <= now() AND (ur.effective_to IS NULL OR ur.effective_to > now())
            LEFT JOIN roles r ON r.id = ur.role_id AND r.status = 'active'
            WHERE u.org_id = :o AND u.status = 'active'
            GROUP BY u.id, d.name, t.name ORDER BY u.name"""), {"o": p.user.org_id})).mappings().all()
        users = []
        for r in rows:
            pr = primary_role_from(bool(r["is_super_admin"]), list(r["role_keys"]))
            if pr == "admin":
                continue                       # roster = staff the admins manage
            u = dict(r); u["primary_role"] = pr
            u["_schedule"] = await cal_svc.resolve_schedule(s, u)
            users.append(u)
        ids = [str(u["id"]) for u in users]
        opens = {str(r["user_id"]): r for r in (await s.execute(text("""SELECT user_id, kind, break_type, start_reason, started_at FROM attendance_segments
                 WHERE ended_at IS NULL AND user_id = ANY(CAST(:u AS uuid[]))"""), {"u": ids})).mappings().all()}
        today_days: dict[tuple[str, date], dict] = {}
        for r in (await s.execute(text("""SELECT user_id, workday, status, net_seconds, break_seconds FROM attendance_days
                 WHERE user_id = ANY(CAST(:u AS uuid[])) AND workday >= current_date - 2 AND workday <= current_date + 1"""), {"u": ids})).mappings().all():
            today_days[(str(r["user_id"]), r["workday"])] = dict(r)
        stats = await cal_svc.roster_month_stats(s, users, month)
        leave_today = set()
        for r in (await s.execute(text("""SELECT user_id, start_day, end_day FROM leave_intervals WHERE status='approved' AND half_day=false
                 AND user_id = ANY(CAST(:u AS uuid[])) AND start_day <= current_date + 1 AND end_day >= current_date - 1"""), {"u": ids})).mappings().all():
            leave_today.add((str(r["user_id"]), r["start_day"], r["end_day"]))
        cal_today = {r["day"]: r["kind"] for r in (await s.execute(text("SELECT day, kind FROM calendar_days WHERE org_id=:o AND day >= current_date - 2 AND day <= current_date + 1"), {"o": p.user.org_id})).mappings().all()}

    out = []
    for u in users:
        uid = str(u["id"]); sch = u["_schedule"]
        wd = cal_svc.today_for(sch, now)
        day = today_days.get((uid, wd))
        op = opens.get(uid)
        on_leave = any(a == uid and sd <= wd <= ed for a, sd, ed in leave_today)
        k = cal_today.get(wd)
        scheduled_today = (k not in ("holiday", "weekly_off")) and (k == "working_override" or wd.isoweekday() in sch["workdays"])
        local_t = now.astimezone(ZoneInfo(sch["timezone"])).time()
        worked = bool(day and (day["net_seconds"] or 0) > 0) or bool(op and op["kind"] in ("work", "break"))
        if op:
            live = "working" if op["kind"] == "work" else "on_break"
        elif on_leave:
            live = "on_leave"
        elif day and day["status"] in ("logged_out_ended", "target_met", "needs_review") or worked:
            live = "checked_out"
        elif scheduled_today and local_t > sch["work_end_time"]:
            live = "absent"
        else:
            live = "not_checked_in"
        m = stats[uid]
        out.append({
            "id": uid, "name": u["name"], "email": u["email"], "avatar_url": u["avatar_url"], "primary_role": u["primary_role"],
            "role_title": u["role_title"], "department_name": u["department_name"], "team_name": u["team_name"],
            "is_present_today": worked, "live_state": live,
            "open_break_type": op["break_type"] if op and op["kind"] == "break" else None,
            "open_break_reason": op["start_reason"] if op and op["kind"] == "break" else None,
            "open_break_started_at": op["started_at"].isoformat() if op and op["kind"] == "break" else None,
            "today_net_seconds": int(day["net_seconds"]) if day else 0, "today_break_seconds": int(day["break_seconds"]) if day else 0,
            "monthly_present_days": m["present_days"], "monthly_absent_days": m["absent_days"], "monthly_working_days": m["working_days"],
            "monthly_attendance_pct": m["attendance_percentage"],
            "schedule": {"work_start_time": sch["work_start_time"].strftime("%H:%M"), "work_end_time": sch["work_end_time"].strftime("%H:%M"), "target_seconds": sch["target_seconds"]},
        })
    needle = search.strip().lower()
    summary_src = out
    if needle:
        out = [e for e in out if needle in e["name"].lower() or needle in (e["email"] or "").lower()]
    if role in ("developer", "intern"):
        out = [e for e in out if e["primary_role"] == role]
    if status:
        match = {"present": lambda e: e["is_present_today"], "absent": lambda e: e["live_state"] == "absent", "working": lambda e: e["live_state"] == "working",
                 "on_break": lambda e: e["live_state"] == "on_break", "not_checked_in": lambda e: e["live_state"] == "not_checked_in"}.get(status)
        if match:
            out = [e for e in out if match(e)]
    cnt = lambda st: sum(1 for e in summary_src if e["live_state"] == st)
    pcts = [e["monthly_attendance_pct"] for e in summary_src]
    return {
        "month": month, "server_time": now.isoformat(),
        "summary": {"total_employees": len(summary_src), "present_count": sum(1 for e in summary_src if e["is_present_today"]), "absent_count": cnt("absent"),
                    "currently_working_count": cnt("working"), "on_break_count": cnt("on_break"), "not_checked_in_count": cnt("not_checked_in"),
                    "checked_out_count": cnt("checked_out"), "on_leave_count": cnt("on_leave"),
                    "avg_attendance_percentage": round(sum(pcts) / len(pcts), 1) if pcts else 0.0},
        "employees": out,
    }


@router.get("/admin/users/{user_id}")
async def admin_user_detail(user_id: str, month: str | None = None, p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    from sqlalchemy import text
    month = _month_or_current(month)
    async with s.begin():
        user = await _user_row(s, p.user.org_id, user_id)
        prof = (await s.execute(text("""SELECT u.name, u.email, u.avatar_url, u.role_title, u.employment_type, d.name AS department_name, t.name AS team_name
                FROM users u LEFT JOIN departments d ON d.id=u.department_id LEFT JOIN teams t ON t.id=u.team_id WHERE u.id=:u"""), {"u": user_id})).mappings().one()
        calendar = await cal_svc.user_calendar(s, user, month)
        adj = (await s.execute(text("""SELECT a.workday, a.delta_work_seconds, a.created_at, c.reason, ap.name AS approver_name
                FROM attendance_adjustments a JOIN attendance_corrections c ON c.id = a.correction_id LEFT JOIN users ap ON ap.id = c.approver_id
                WHERE a.user_id=:u ORDER BY a.created_at DESC LIMIT 50"""), {"u": user_id})).mappings().all()
    return {"profile": dict(prof), "month": month, "monthly_attendance_pct": calendar["totals"]["attendance_percentage"], "calendar": calendar,
            "schedule": calendar["schedule"],
            "adjustments": [{**dict(a), "workday": str(a["workday"]), "created_at": a["created_at"].isoformat()} for a in adj]}


class AdminActionBody(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)
    break_type: Optional[str] = None


@router.post("/admin/users/{user_id}/{action}")
async def admin_user_action(user_id: str, action: str, b: AdminActionBody, p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    mapping = {"work-start": "start", "break-start": "break_start", "break-end": "break_end", "work-end": "end"}
    if action not in mapping:
        raise HTTPException(404)
    if user_id == p.user.user_id:
        raise HTTPException(403, "Use your own timer for your own attendance.")
    async with s.begin():
        await _user_row(s, p.user.org_id, user_id)
    kw = {}
    if action == "break-start":
        if not b.reason or len(b.reason.strip()) < 2:
            raise HTTPException(422, {"code": "REASON_REQUIRED", "message": "A break reason is required."})
        kw = {"break_type": b.break_type, "break_reason": b.reason}
    try:
        return await svc.perform(s, user_id=user_id, action=mapping[action], device_id="admin-console", idem_key=f"admin:{uuid.uuid4()}", acting_admin_id=p.user.user_id, **kw)
    except svc.AttendanceError as e:
        raise HTTPException(e.status, {"code": e.code, "message": e.detail})


class ScheduleBody(BaseModel):
    work_start_time: time
    work_end_time: time
    target_seconds: int = Field(ge=1800, le=57600)
    workdays: list[int] = Field(min_length=1, max_length=7)

    @model_validator(mode="after")
    def _check(self):
        if self.work_end_time <= self.work_start_time:
            raise ValueError("work_end_time must be after work_start_time")
        if any(d < 1 or d > 7 for d in self.workdays):
            raise ValueError("workdays are ISO weekdays 1-7")
        return self


@router.put("/admin/users/{user_id}/schedule")
async def admin_set_schedule(user_id: str, b: ScheduleBody, p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    from sqlalchemy import text
    async with s.begin():
        await _user_row(s, p.user.org_id, user_id)
        before = (await s.execute(text("SELECT work_start_time::text, work_end_time::text, target_seconds, workdays FROM user_attendance_schedules WHERE user_id=:u"), {"u": user_id})).mappings().first()
        await s.execute(text("""INSERT INTO user_attendance_schedules(user_id, org_id, work_start_time, work_end_time, target_seconds, workdays, updated_by, updated_at)
                VALUES (:u,:o,:ws,:we,:t,:w,:a,now()) ON CONFLICT (user_id) DO UPDATE
                SET work_start_time=:ws, work_end_time=:we, target_seconds=:t, workdays=:w, updated_by=:a, updated_at=now()"""),
                {"u": user_id, "o": p.user.org_id, "ws": b.work_start_time, "we": b.work_end_time, "t": b.target_seconds, "w": sorted(set(b.workdays)), "a": p.user.user_id})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,before,after) VALUES (:o,:a,'attendance.schedule_updated','user',:u,CAST(:b AS jsonb),CAST(:af AS jsonb))"),
                {"o": p.user.org_id, "a": p.user.user_id, "u": user_id, "b": json.dumps(dict(before) if before else None, default=str),
                 "af": json.dumps({"work_start_time": str(b.work_start_time), "work_end_time": str(b.work_end_time), "target_seconds": b.target_seconds, "workdays": sorted(set(b.workdays))})})
    return {"user_id": user_id, "work_start_time": b.work_start_time.strftime("%H:%M"), "work_end_time": b.work_end_time.strftime("%H:%M"),
            "target_seconds": b.target_seconds, "workdays": sorted(set(b.workdays))}
