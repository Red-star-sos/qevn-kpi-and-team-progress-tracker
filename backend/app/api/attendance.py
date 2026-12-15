from __future__ import annotations
from datetime import date,datetime
from typing import Optional
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field,model_validator
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_principal, get_session, idempotency_key, load_user_ctx, require_perm
from app.domain.rbac import Forbidden, Principal, require
from app.domain.rbac import UserCtx,allows
from app.services import attendance_service as svc

router = APIRouter(prefix="/attendance", tags=["attendance"])


class DeviceBody(BaseModel):
    device_id: str = Field(min_length=1, max_length=128)
    transfer: bool = False


class BreakBody(BaseModel):
    device_id: str = Field(min_length=1, max_length=128)
    break_type: Optional[str] = None
    reason: Optional[str] = Field(None, max_length=500)


class CorrectionBody(BaseModel):
    workday: date
    delta_work_seconds: int = Field(ge=-86400, le=86400)
    reason: str = Field(min_length=3, max_length=2000)
    proposed_start: Optional[datetime] = None
    proposed_end: Optional[datetime] = None

    @model_validator(mode='after')
    def validate_proposed_window(self):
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
    if b.reason is not None and not b.reason.strip():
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
    async with s.begin(): rows=(await s.execute(text("SELECT c.id,c.user_id,u.name user_name,u.email user_email,d.name department_name,t.name team_name,c.workday,c.proposed_delta_work_seconds,c.proposed_start,c.proposed_end,c.reason,c.status,c.requested_at,u.org_id,u.department_id,u.team_id,u.manager_id FROM attendance_corrections c JOIN users u ON u.id=c.user_id LEFT JOIN departments d ON d.id=u.department_id LEFT JOIN teams t ON t.id=u.team_id WHERE u.org_id=:o AND c.status='pending' ORDER BY c.requested_at"),{"o":p.user.org_id})).mappings().all()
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
            LEFT JOIN attendance_days ad ON ad.user_id = u.id AND ad.workday = COALESCE(CAST(:day AS date), current_date)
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
