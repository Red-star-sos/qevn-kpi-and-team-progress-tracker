"""Daily workflow endpoints: EOD updates, check-ins, shared feedback, private manager notes, blocker escalations, and saved views."""
from __future__ import annotations
import hashlib
import json
from datetime import date, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from app.services.audit import audit
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_principal, get_session
from app.api.tasks import _userctx
from app.domain.rbac import Forbidden, UserCtx, allows, require
from app.realtime import publish_org_event

router = APIRouter(prefix="/daily", tags=["daily-workflow"])


class EodBody(BaseModel):
    workday: date
    currently_working_on: str | None = Field(None, max_length=500)
    completed_today: list[str] = []
    accomplishments: list[str] = []
    task_id: str | None = None
    project_id: str | None = None
    progress_pct: int | None = Field(None, ge=0, le=100)
    outcome_links: list[str] = []
    blockers: list[str] = []
    pending_tasks: list[str] = []
    next_priorities: list[str] = []
    comments: str | None = Field(None, max_length=5000)
    summary: str | None = Field(None, max_length=5000)


class CheckInBody(BaseModel):
    subject_user_id: str
    cadence: str = "weekly"
    scheduled_for: date
    notes: str = Field(min_length=1, max_length=5000)
    action_items: list[str] = []
    visibility: str = "shared"


class FeedbackBody(BaseModel):
    subject_user_id: str
    body: str = Field(min_length=1, max_length=5000)
    cycle_id: str | None = None


class ManagerNoteBody(BaseModel):
    subject_user_id: str
    body: str = Field(min_length=1, max_length=5000)


class EscalationBody(BaseModel):
    task_id: str | None = None
    category: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=3, max_length=3000)
    dependency_owner_id: str | None = None


class SavedViewBody(BaseModel):
    kind: str
    name: str = Field(min_length=1, max_length=120)
    filters: dict = {}


@router.get("/eod")
async def list_eod(user_id: str | None = None, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    target_uid = user_id or p.user.user_id
    async with s.begin():
        if target_uid != p.user.user_id:
            ctx = await _userctx(s, target_uid)
            if not ctx or not allows(p, "tasks", "view", ctx):
                raise HTTPException(404)
        rows = (
            await s.execute(
                text("SELECT e.id, e.user_id, u.name AS user_name, e.workday, e.body, e.created_at FROM eod_updates e JOIN users u ON u.id=e.user_id WHERE e.user_id=:u ORDER BY e.workday DESC LIMIT 60"),
                {"u": target_uid},
            )
        ).mappings().all()
    return [dict(r) for r in rows]


@router.post("/eod", status_code=201)
async def upsert_eod(b: EodBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    from app.services.attendance_service import _break_recipients
    if b.workday > date.today() + timedelta(days=1):
        raise HTTPException(422, "workday cannot be in the future")
    blockers = [x.strip() for x in b.blockers if x and x.strip()]
    payload = {
        "currently_working_on": b.currently_working_on,
        "accomplishments": [x.strip() for x in (b.completed_today + b.accomplishments) if x and x.strip()],
        "task_id": b.task_id or None,
        "project_id": b.project_id or None,
        "progress_pct": b.progress_pct,
        "outcome_links": b.outcome_links,
        "blockers": blockers,
        "pending_tasks": b.pending_tasks,
        "next_priorities": b.next_priorities,
        "summary": b.comments if b.comments is not None else b.summary,
    }
    me = {"id": p.user.user_id, "org_id": p.user.org_id, "manager_id": p.user.manager_id}
    async with s.begin():
        if b.task_id:
            ok = (await s.execute(text("SELECT 1 FROM tasks WHERE id=:t AND org_id=:o"), {"t": b.task_id, "o": p.user.org_id})).scalar()
            if not ok:
                raise HTTPException(422, "task_id does not belong to your organization")
        if b.project_id:
            ok = (await s.execute(text("SELECT 1 FROM collab_projects WHERE id=:t AND org_id=:o"), {"t": b.project_id, "o": p.user.org_id})).scalar()
            if not ok:
                raise HTTPException(422, "project_id does not belong to your organization")
        r = (
            await s.execute(
                text("INSERT INTO eod_updates(user_id,workday,body) VALUES (:u,:d,CAST(:b AS jsonb)) ON CONFLICT (user_id,workday) DO UPDATE SET body=CAST(:b AS jsonb) RETURNING id,workday,body,created_at"),
                {"u": p.user.user_id, "d": b.workday, "b": json.dumps(payload)},
            )
        ).mappings().one()
        await s.execute(
            text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'eod.submitted','eod_update',:id,CAST(:b AS jsonb))"),
            {"o": p.user.org_id, "u": p.user.user_id, "id": str(r["id"]), "b": json.dumps({"workday": str(b.workday), "task_id": b.task_id, "project_id": b.project_id, "has_blockers": bool(blockers)})},
        )
        name = (await s.execute(text("SELECT name FROM users WHERE id=:u"), {"u": p.user.user_id})).scalar()
        recipients: set[str] = set()
        if blockers:
            recipients = await _break_recipients(s, me, p.user.user_id)
            note = json.dumps({"user_id": p.user.user_id, "user_name": name, "eod_id": str(r["id"]), "workday": str(b.workday), "blockers": blockers[:5],
                               "title": f"{name} reported a blocker", "message": f"{name} reported: {blockers[0][:140]}"})
            for rec in recipients:
                await s.execute(text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:r,'eod.blocker_reported',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                                {"r": rec, "k": f"eod:blocker:{r['id']}:{len(blockers)}:{hashlib.md5(json.dumps(blockers).encode()).hexdigest()[:10]}", "p": note})
    await publish_org_event(p.user.org_id, "daily.eod_submitted", {"user_id": p.user.user_id, "user_name": name, "has_blockers": bool(blockers), "workday": str(b.workday)})
    if recipients:
        await publish_org_event(p.user.org_id, "notification.created", {"event": "eod.blocker_reported", "user_name": name})
    return dict(r)


@router.get("/eod/feed")
async def eod_feed(user_id: str | None = None, project_id: str | None = None, has_blockers: bool | None = None,
                   from_day: date | None = None, to_day: date | None = None, limit: int = Query(50, ge=1, le=200),
                   p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    """Scope-checked activity feed (own updates + anyone the caller may view tasks for)."""
    async with s.begin():
        rows = (await s.execute(text("""
            SELECT e.id, e.user_id, e.workday, e.body, e.created_at, u.name, u.avatar_url, u.department_id, u.team_id, u.manager_id,
                   coalesce((SELECT bool_or(r.is_super_admin) FROM user_roles ur JOIN roles r ON r.id=ur.role_id AND r.status='active'
                             WHERE ur.user_id=u.id AND ur.revoked_at IS NULL), false) AS is_admin,
                   (SELECT array_agg(r.key) FROM user_roles ur JOIN roles r ON r.id=ur.role_id AND r.status='active'
                     WHERE ur.user_id=u.id AND ur.revoked_at IS NULL) AS role_keys,
                   t.title AS task_title, cp.name AS project_name
            FROM eod_updates e JOIN users u ON u.id = e.user_id
            LEFT JOIN tasks t ON t.id = NULLIF(e.body->>'task_id','')::uuid
            LEFT JOIN collab_projects cp ON cp.id = NULLIF(e.body->>'project_id','')::uuid
            WHERE u.org_id = :o
              AND (CAST(:uid AS uuid) IS NULL OR e.user_id = CAST(:uid AS uuid))
              AND (CAST(:pid AS text) IS NULL OR e.body->>'project_id' = CAST(:pid AS text))
              AND (CAST(:fd AS date) IS NULL OR e.workday >= CAST(:fd AS date))
              AND (CAST(:td AS date) IS NULL OR e.workday <= CAST(:td AS date))
              AND (CAST(:hb AS boolean) IS NULL OR (jsonb_array_length(coalesce(e.body->'blockers','[]'::jsonb)) > 0) = CAST(:hb AS boolean))
            ORDER BY e.workday DESC, e.created_at DESC LIMIT :lim"""),
            {"o": p.user.org_id, "uid": user_id, "pid": project_id, "fd": from_day, "td": to_day, "hb": has_blockers, "lim": limit * 3})).mappings().all()
    from app.services.passcodes import primary_role_from
    out = []
    for r in rows:
        uid = str(r["user_id"])
        ctx = UserCtx(uid, p.user.org_id, str(r["department_id"]) if r["department_id"] else None, str(r["team_id"]) if r["team_id"] else None, str(r["manager_id"]) if r["manager_id"] else None)
        if uid != p.user.user_id and not allows(p, "tasks", "view", ctx):
            continue
        b = r["body"] or {}
        out.append({
            "id": str(r["id"]), "user_id": uid, "name": r["name"], "avatar_url": r["avatar_url"],
            "primary_role": primary_role_from(bool(r["is_admin"]), list(r["role_keys"] or [])),
            "workday": str(r["workday"]), "created_at": r["created_at"].isoformat(),
            "task_id": b.get("task_id"), "task_title": r["task_title"], "project_id": b.get("project_id"), "project_name": r["project_name"],
            "progress_pct": b.get("progress_pct"), "currently_working_on": b.get("currently_working_on"),
            "accomplishments": b.get("accomplishments", []), "blockers": b.get("blockers", []), "comments": b.get("summary"),
            "next_priorities": b.get("next_priorities", []),
        })
        if len(out) >= limit:
            break
    return out


@router.get("/reviews/feed")
async def reviews_feed(limit: int = Query(40, ge=1, le=100), p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    """Employee Reviews & EOD Feedback: shared feedback and task review decisions about people in the caller's scope, with names/avatars/dates."""
    async with s.begin():
        fb = (await s.execute(text("""
            SELECT sf.id, 'feedback' AS kind, sf.body AS content, sf.created_at AS at, NULL::smallint AS rating, NULL::text AS decision, NULL::text AS task_title,
                   su.id AS subject_id, su.name AS subject_name, su.avatar_url AS subject_avatar, su.role_title AS subject_role,
                   su.department_id, su.team_id, su.manager_id, au.name AS author_name
              FROM shared_feedback sf JOIN users su ON su.id = sf.subject_user_id JOIN users au ON au.id = sf.author_id
             WHERE su.org_id = :o ORDER BY sf.created_at DESC LIMIT :n"""), {"o": p.user.org_id, "n": limit * 2})).mappings().all()
        tr = (await s.execute(text("""
            SELECT r.id, 'task_review' AS kind, r.comment AS content, r.decided_at AS at, r.rating, r.decision, t.title AS task_title,
                   su.id AS subject_id, su.name AS subject_name, su.avatar_url AS subject_avatar, su.role_title AS subject_role,
                   su.department_id, su.team_id, su.manager_id, au.name AS author_name
              FROM task_reviews r JOIN tasks t ON t.id = r.task_id JOIN users su ON su.id = t.primary_owner_id JOIN users au ON au.id = r.reviewer_id
             WHERE t.org_id = :o ORDER BY r.decided_at DESC LIMIT :n"""), {"o": p.user.org_id, "n": limit * 2})).mappings().all()
    out = []
    for r in sorted([*fb, *tr], key=lambda x: x["at"], reverse=True):
        uid = str(r["subject_id"])
        ctx = UserCtx(uid, p.user.org_id, str(r["department_id"]) if r["department_id"] else None, str(r["team_id"]) if r["team_id"] else None, str(r["manager_id"]) if r["manager_id"] else None)
        if uid != p.user.user_id and not (allows(p, "reports", "view", ctx) or allows(p, "goals", "view", ctx)):
            continue
        d = {k: v for k, v in dict(r).items() if k not in ("department_id", "team_id", "manager_id")}
        d["id"] = str(d["id"]); d["subject_id"] = uid; d["at"] = d["at"].isoformat()
        out.append(d)
        if len(out) >= limit:
            break
    return out


@router.get("/check-ins")
async def list_check_ins(subject_user_id: str | None = None, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        rows = (
            await s.execute(
                text("""
                    SELECT c.*, su.name AS subject_name, su.department_id, su.team_id, su.manager_id, mg.name AS manager_name
                    FROM check_ins c
                    JOIN users su ON su.id = c.subject_user_id
                    JOIN users mg ON mg.id = c.manager_id
                    WHERE c.org_id = :o AND (CAST(:su AS uuid) IS NULL OR c.subject_user_id = CAST(:su AS uuid))
                    ORDER BY c.scheduled_for DESC, c.created_at DESC LIMIT 100
                """),
                {"o": p.user.org_id, "su": subject_user_id},
            )
        ).mappings().all()
    out = []
    for r in rows:
        is_subject = str(r["subject_user_id"]) == p.user.user_id
        is_author = str(r["manager_id"]) == p.user.user_id
        if r["visibility"] == "private" and is_subject and not is_author:
            continue
        ctx = UserCtx(str(r["subject_user_id"]), p.user.org_id, str(r["department_id"]) if r["department_id"] else None, str(r["team_id"]) if r["team_id"] else None, str(r["manager_id"]) if r["manager_id"] else None)
        if is_subject or is_author or allows(p, "reports", "view", ctx) or allows(p, "goals", "view", ctx):
            out.append({k: v for k, v in dict(r).items() if k not in ("department_id", "team_id", "manager_id")})
    return out


@router.post("/check-ins", status_code=201)
async def create_check_in(b: CheckInBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    if b.cadence not in ("daily", "weekly", "monthly", "adhoc"):
        raise HTTPException(422, "invalid cadence")
    if b.visibility not in ("shared", "private"):
        raise HTTPException(422, "visibility must be shared or private")
    async with s.begin():
        ctx = await _userctx(s, b.subject_user_id)
        if not ctx or ctx.org_id != p.user.org_id:
            raise HTTPException(404)
        if not (allows(p, "tasks", "approve", ctx) or allows(p, "goals", "approve", ctx) or allows(p, "reports", "view", ctx)):
            raise HTTPException(403, "manager or reviewer scope required to record check-ins")
        r = (
            await s.execute(
                text("INSERT INTO check_ins(org_id,subject_user_id,manager_id,cadence,scheduled_for,notes,action_items,visibility) VALUES (:o,:su,:mg,:cad,:sf,:nt,CAST(:ai AS jsonb),:vis) RETURNING id,created_at"),
                {"o": p.user.org_id, "su": b.subject_user_id, "mg": p.user.user_id, "cad": b.cadence, "sf": b.scheduled_for, "nt": b.notes, "ai": json.dumps(b.action_items), "vis": b.visibility},
            )
        ).mappings().one()
        await audit(s, p.user.org_id, p.user.user_id, "checkin.created", "check_in", r["id"], {"subject_user_id": b.subject_user_id, "cadence": b.cadence, "visibility": b.visibility})
    return {"id": str(r["id"]), "created_at": r["created_at"]}


@router.get("/feedback")
async def list_shared_feedback(subject_user_id: str | None = None, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    target_uid = subject_user_id or p.user.user_id
    async with s.begin():
        if target_uid != p.user.user_id:
            ctx = await _userctx(s, target_uid)
            if not ctx or not allows(p, "reports", "view", ctx):
                raise HTTPException(404)
        rows = (
            await s.execute(
                text("SELECT sf.*, au.name AS author_name, gc.name AS cycle_name FROM shared_feedback sf JOIN users au ON au.id=sf.author_id LEFT JOIN goal_cycles gc ON gc.id=sf.cycle_id WHERE sf.subject_user_id=:su ORDER BY sf.created_at DESC LIMIT 100"),
                {"su": target_uid},
            )
        ).mappings().all()
    return [dict(r) for r in rows]


@router.post("/feedback", status_code=201)
async def create_shared_feedback(b: FeedbackBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        ctx = await _userctx(s, b.subject_user_id)
        if not ctx or ctx.org_id != p.user.org_id:
            raise HTTPException(404)
        if not (allows(p, "goals", "approve", ctx) or allows(p, "tasks", "approve", ctx)):
            raise HTTPException(403, "reviewer or manager scope required")
        r = (
            await s.execute(
                text("INSERT INTO shared_feedback(subject_user_id,author_id,body,cycle_id) VALUES (:su,:au,:bd,:cy) RETURNING id,created_at"),
                {"su": b.subject_user_id, "au": p.user.user_id, "bd": b.body, "cy": b.cycle_id},
            )
        ).mappings().one()
        await s.execute(
            text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:u,'feedback.shared',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
            {"u": b.subject_user_id, "k": f"feedback:{r['id']}", "p": json.dumps({"feedback_id": str(r["id"])})},
        )
        await audit(s, p.user.org_id, p.user.user_id, "feedback.shared", "shared_feedback", r["id"], {"subject_user_id": b.subject_user_id})
    return dict(r)


@router.get("/manager-notes")
async def list_manager_notes(subject_user_id: str | None = None, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    """PRD §14.1: Private manager notes are NEVER returned to the subject employee.
    Without `subject_user_id` a manager gets the most recent notes about people in their scope; everyone else gets []."""
    if subject_user_id and subject_user_id == p.user.user_id:
        return []
    async with s.begin():
        if subject_user_id:
            ctx = await _userctx(s, subject_user_id)
            if not ctx or ctx.org_id != p.user.org_id or not allows(p, "reports", "view", ctx):
                raise HTTPException(404)
            rows = (await s.execute(text("SELECT mn.*, au.name AS author_name, sj.name AS subject_name FROM manager_notes mn JOIN users au ON au.id=mn.author_id JOIN users sj ON sj.id=mn.subject_user_id WHERE mn.subject_user_id=:su ORDER BY mn.created_at DESC LIMIT 100"), {"su": subject_user_id})).mappings().all()
            return [dict(r) for r in rows]
        rows = (await s.execute(text("""SELECT mn.*, au.name AS author_name, sj.name AS subject_name, sj.org_id, sj.department_id, sj.team_id, sj.manager_id
                   FROM manager_notes mn JOIN users au ON au.id=mn.author_id JOIN users sj ON sj.id=mn.subject_user_id
                   WHERE sj.org_id=:o AND mn.subject_user_id<>:me ORDER BY mn.created_at DESC LIMIT 400"""), {"o": p.user.org_id, "me": p.user.user_id})).mappings().all()
    out = []
    for r in rows:
        target = UserCtx(str(r["subject_user_id"]), str(r["org_id"]), str(r["department_id"]) if r["department_id"] else None, str(r["team_id"]) if r["team_id"] else None, str(r["manager_id"]) if r["manager_id"] else None)
        if allows(p, "reports", "view", target):
            out.append({k: v for k, v in dict(r).items() if k not in ("org_id", "department_id", "team_id", "manager_id")})
        if len(out) >= 100:
            break
    return out


@router.post("/manager-notes", status_code=201)
async def create_manager_note(b: ManagerNoteBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    if b.subject_user_id == p.user.user_id:
        raise HTTPException(422, "cannot write a private manager note about yourself")
    async with s.begin():
        ctx = await _userctx(s, b.subject_user_id)
        if not ctx or ctx.org_id != p.user.org_id or not allows(p, "reports", "view", ctx):
            raise HTTPException(404)
        r = (
            await s.execute(
                text("INSERT INTO manager_notes(subject_user_id,author_id,body) VALUES (:su,:au,:bd) RETURNING id,created_at"),
                {"su": b.subject_user_id, "au": p.user.user_id, "bd": b.body},
            )
        ).mappings().one()
        await audit(s, p.user.org_id, p.user.user_id, "manager_note.created", "manager_note", r["id"], {"subject_user_id": b.subject_user_id})
    return dict(r)


@router.get("/escalations")
async def list_escalations(open_only: bool = True, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        rows = (
            await s.execute(
                text("""
                    SELECT be.*, t.title AS task_title, rb.name AS raised_by_name, rb.department_id, rb.team_id, rb.manager_id,
                           dep.name AS dependency_owner_name
                    FROM blocker_escalations be
                    LEFT JOIN tasks t ON t.id = be.task_id
                    JOIN users rb ON rb.id = be.raised_by
                    LEFT JOIN users dep ON dep.id = be.dependency_owner_id
                    WHERE rb.org_id = :o AND (:open_only = false OR be.resolved_at IS NULL)
                    ORDER BY be.created_at DESC LIMIT 100
                """),
                {"o": p.user.org_id, "open_only": open_only},
            )
        ).mappings().all()
    out = []
    for r in rows:
        ctx = UserCtx(str(r["raised_by"]), p.user.org_id, str(r["department_id"]) if r["department_id"] else None, str(r["team_id"]) if r["team_id"] else None, str(r["manager_id"]) if r["manager_id"] else None)
        if str(r["raised_by"]) == p.user.user_id or str(r["dependency_owner_id"]) == p.user.user_id or allows(p, "tasks", "view", ctx):
            out.append({k: v for k, v in dict(r).items() if k not in ("department_id", "team_id", "manager_id")})
    return out


@router.post("/escalations", status_code=201)
async def create_escalation(b: EscalationBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        if b.task_id:
            t = (await s.execute(text("SELECT id FROM tasks WHERE id=:t AND org_id=:o AND archived_at IS NULL"), {"t": b.task_id, "o": p.user.org_id})).scalar()
            if not t:
                raise HTTPException(404, "task not found")
        if b.dependency_owner_id:
            d = (await s.execute(text("SELECT id FROM users WHERE id=:u AND org_id=:o AND status='active'"), {"u": b.dependency_owner_id, "o": p.user.org_id})).scalar()
            if not d:
                raise HTTPException(404, "dependency owner not found")
        r = (
            await s.execute(
                text("INSERT INTO blocker_escalations(task_id,raised_by,category,description,dependency_owner_id) VALUES (:t,:rb,:cat,:desc,:dep) RETURNING id,created_at"),
                {"t": b.task_id, "rb": p.user.user_id, "cat": b.category, "desc": b.description, "dep": b.dependency_owner_id},
            )
        ).mappings().one()
        mgr = (await s.execute(text("SELECT manager_id FROM users WHERE id=:u"), {"u": p.user.user_id})).scalar()
        for recip in {str(x) for x in (mgr, b.dependency_owner_id) if x and str(x) != p.user.user_id}:
            await s.execute(
                text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:r,'blocker.escalated',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                {"r": recip, "k": f"esc:{r['id']}:{recip}", "p": json.dumps({"escalation_id": str(r["id"]), "category": b.category, "task_id": b.task_id})},
            )
        await audit(s, p.user.org_id, p.user.user_id, "escalation.raised", "blocker_escalation", r["id"], {"category": b.category, "task_id": b.task_id})
    return {"id": str(r["id"]), "created_at": r["created_at"]}


@router.post("/escalations/{esc_id}/resolve")
async def resolve_escalation(esc_id: str, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        row = (
            await s.execute(
                text("SELECT be.id, be.raised_by, be.dependency_owner_id, rb.org_id, rb.department_id, rb.team_id, rb.manager_id FROM blocker_escalations be JOIN users rb ON rb.id=be.raised_by WHERE be.id=:i AND rb.org_id=:o"),
                {"i": esc_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not row:
            raise HTTPException(404)
        ctx = UserCtx(str(row["raised_by"]), p.user.org_id, str(row["department_id"]) if row["department_id"] else None, str(row["team_id"]) if row["team_id"] else None, str(row["manager_id"]) if row["manager_id"] else None)
        if str(row["raised_by"]) != p.user.user_id and str(row["dependency_owner_id"]) != p.user.user_id and not allows(p, "tasks", "approve", ctx):
            raise HTTPException(404)
        await s.execute(text("UPDATE blocker_escalations SET resolved_at=clock_timestamp() WHERE id=:i AND resolved_at IS NULL"), {"i": esc_id})
        await audit(s, p.user.org_id, p.user.user_id, "escalation.resolved", "blocker_escalation", esc_id)
    return {"id": esc_id, "resolved": True}


@router.get("/saved-views")
async def list_saved_views(kind: str | None = None, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        rows = (await s.execute(text("SELECT id,kind,name,filters,created_at FROM saved_views WHERE user_id=:u AND (CAST(:k AS text) IS NULL OR kind=CAST(:k AS text)) ORDER BY created_at DESC"), {"u": p.user.user_id, "k": kind})).mappings().all()
    return [dict(r) for r in rows]


@router.post("/saved-views", status_code=201)
async def create_saved_view(b: SavedViewBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    if b.kind not in ("tasks", "reports"):
        raise HTTPException(422, "kind must be tasks or reports")
    async with s.begin():
        r = (await s.execute(text("INSERT INTO saved_views(user_id,kind,name,filters) VALUES (:u,:k,:n,CAST(:f AS jsonb)) RETURNING id,kind,name,filters"), {"u": p.user.user_id, "k": b.kind, "n": b.name.strip(), "f": json.dumps(b.filters)})).mappings().one()
    return dict(r)


@router.delete("/saved-views/{view_id}", status_code=204)
async def delete_saved_view(view_id: str, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        d = (await s.execute(text("DELETE FROM saved_views WHERE id=:i AND user_id=:u RETURNING id"), {"i": view_id, "u": p.user.user_id})).scalar()
        if not d:
            raise HTTPException(404)
