"""Task lifecycle API. Database row locks + version checks serialize transitions, bulk assignment, and reviews."""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import uuid
import json
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from app.services.audit import audit
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_principal, get_session, idempotency_key, require_perm
from app.domain.rbac import Forbidden, UserCtx, allows, require
from app.domain.taskflow import TRANSITIONS, submission_errors, validate_task_fields
from app.realtime import publish_org_event

router = APIRouter(prefix="/tasks", tags=["tasks"])


async def _notify_users(
    s: AsyncSession,
    *,
    recipients: list[tuple[str, str]],
    event: str,
    dedupe_prefix: str,
    title: str,
    task_id: str,
    actor_id: str,
    actor_name: str,
    priority: str | None = None,
    due_at: datetime | str | None = None,
) -> list[str]:
    """Persist deduplicated task notifications with human-readable assignment context."""
    sent_to: list[str] = []
    seen: set[str] = set()
    for uid, role_label in recipients:
        if not uid or uid in seen:
            continue
        seen.add(uid)
        role_msg = {
            "owner": f"{actor_name} assigned you task \"{title}\"",
            "contributor": f"{actor_name} added you as a contributor on \"{title}\"",
            "reviewer": f"{actor_name} selected you as reviewer for \"{title}\"",
            "team_member": f"{actor_name} assigned \"{title}\" to your team queue",
            "reassigned": f"{actor_name} reassigned \"{title}\" to you",
        }.get(role_label, f"{actor_name} assigned task \"{title}\"")
        if priority:
            role_msg += f" ({priority} priority)"
        payload = json.dumps({
            "task_id": str(task_id),
            "title": title,
            "priority": priority,
            "due_at": due_at,
            "assigned_by_id": str(actor_id),
            "assigned_by_name": actor_name,
            "assignee_role": role_label,
            "message": role_msg,
        }, default=str)
        await s.execute(
            text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:r,:ev,:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
            {"r": uid, "ev": event, "k": f"{dedupe_prefix}:{uid}:{role_label}", "p": payload},
        )
        sent_to.append(uid)
    return sent_to


def _parse_due_at(v: object) -> datetime | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return v  # type: ignore[return-value]


def _blank_to_none(v: object) -> object:
    if isinstance(v, str):
        s = v.strip()
        return s or None
    return v


class TaskBody(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    description: str = Field(min_length=1)
    owner_id: str | None = None
    team_id: str | None = None
    contributor_ids: list[str] = []
    kra_ids: list[str] = []
    kpi_ids: list[str] = []
    due_at: datetime | None = None
    no_deadline_reason: str | None = None
    reviewer_id: str | None = None
    cycle_id: str | None = None
    priority: str = "medium"
    category: str | None = None
    tags: list[str] = []
    evidence_rule: dict = {"required": False}
    acceptance_items: list[str] = []
    as_draft: bool = False
    parent_task_id: str | None = None
    recurrence: dict | None = None
    rating_required: bool = False

    _norm_due = field_validator("due_at", mode="before")(_parse_due_at)
    _norm_ids = field_validator("owner_id", "team_id", "reviewer_id", "cycle_id", "parent_task_id", mode="before")(_blank_to_none)


class BulkTaskBody(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    description: str = Field(min_length=1)
    user_ids: list[str] = []
    team_id: str | None = None
    due_at: datetime | None = None
    no_deadline_reason: str | None = None
    reviewer_id: str | None = None
    cycle_id: str | None = None
    priority: str = "medium"
    category: str | None = None
    tags: list[str] = []
    evidence_rule: dict = {"required": False}
    acceptance_items: list[str] = []
    kra_ids: list[str] = []
    kpi_ids: list[str] = []

    _norm_due = field_validator("due_at", mode="before")(_parse_due_at)
    _norm_ids = field_validator("team_id", "reviewer_id", "cycle_id", mode="before")(_blank_to_none)


class ActionBody(BaseModel):
    action: str
    row_version: int
    reason: str | None = None
    comment: str | None = None
    evidence: list = []
    blocker_owner_id: str | None = None
    rating: int | None = Field(None, ge=1, le=5)


class EvidenceBody(BaseModel):
    kind: str
    note: str | None = None
    url: str | None = None
    storage_key: str | None = None
    metric: dict | None = None


class ReassignBody(BaseModel):
    owner_id: str
    due_at: datetime | None = None
    reason: str = Field(min_length=3)

    _norm_due = field_validator("due_at", mode="before")(_parse_due_at)


class ChecklistBody(BaseModel):
    is_met: bool


class ChecklistAddBody(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class DependencyBody(BaseModel):
    depends_on_id: str


class CommentBody(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


class TaskEditBody(BaseModel):
    row_version: int
    title: str | None = None
    description: str | None = None
    due_at: datetime | None = None
    no_deadline_reason: str | None = None
    priority: str | None = None
    category: str | None = None
    tags: list[str] | None = None
    acceptance_items: list[str] | None = None
    evidence_rule: dict | None = None
    reviewer_id: str | None = None
    cycle_id: str | None = None
    rating_required: bool | None = None

    _norm_due = field_validator("due_at", mode="before")(_parse_due_at)
    _norm_ids = field_validator("reviewer_id", "cycle_id", mode="before")(_blank_to_none)


async def _userctx(s, uid):
    async def read():
        r = (await s.execute(text("SELECT id,org_id,department_id,team_id,manager_id,status FROM users WHERE id=:u"), {"u": uid})).mappings().first()
        return (
            UserCtx(
                str(r["id"]),
                str(r["org_id"]),
                str(r["department_id"]) if r["department_id"] else None,
                str(r["team_id"]) if r["team_id"] else None,
                str(r["manager_id"]) if r["manager_id"] else None,
            )
            if r and r["status"] == "active"
            else None
        )

    if s.in_transaction():
        return await read()
    async with s.begin():
        return await read()


def _require_task_scope(p, module, action, t, target):
    assignees = [str(t[k]) for k in ("primary_owner_id", "reviewer_id", "created_by") if t[k]] + list(t.get("_contributors", []))
    if target is not None:
        require(p, module, action, target, assignees=assignees)
        return
    scopes = p.grants.get((module, action), frozenset())
    team = str(t["team_queue_id"]) if t["team_queue_id"] else None
    team_ok = team is not None and team in (p.managed_team_ids | ({p.user.team_id} if p.user.team_id else set()))
    if not scopes or not ("org_wide" in scopes or ("team" in scopes and team_ok) or ("assigned" in scopes and p.user.user_id in assignees)):
        raise Forbidden(f"{module}.{action} denied")


@router.get("/assignees")
async def list_task_assignees(p=Depends(require_perm("tasks", "view")), s: AsyncSession = Depends(get_session)):
    """Return active organization members (with role/intern/dev metadata), teams, and cycles for task assignment."""
    async with s.begin():
        user_rows = (
            await s.execute(
                text("""
                    SELECT u.id, u.name, u.email, u.employment_type, u.role_title,
                           u.department_id, d.name AS department_name,
                           u.team_id, tm.name AS team_name, u.manager_id, u.avatar_url,
                           coalesce(array_agg(DISTINCT r.name) FILTER (WHERE r.id IS NOT NULL), '{}') AS roles
                    FROM users u
                    LEFT JOIN departments d ON d.id = u.department_id
                    LEFT JOIN teams tm ON tm.id = u.team_id
                    LEFT JOIN user_roles ur ON ur.user_id = u.id AND ur.revoked_at IS NULL
                      AND ur.effective_from <= now() AND (ur.effective_to IS NULL OR ur.effective_to > now())
                    LEFT JOIN roles r ON r.id = ur.role_id AND r.status = 'active'
                    WHERE u.org_id = :o AND u.status = 'active'
                    GROUP BY u.id, d.name, tm.name
                    ORDER BY u.name
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()
        team_rows = (
            await s.execute(
                text("SELECT id, name, department_id, manager_id FROM teams WHERE org_id = :o AND status = 'active' ORDER BY name"),
                {"o": p.user.org_id},
            )
        ).mappings().all()
        cycle_rows = (
            await s.execute(
                text("SELECT id, name, status, start_date, end_date FROM goal_cycles WHERE org_id = :o AND status <> 'archived' ORDER BY (status = 'active') DESC, start_date DESC"),
                {"o": p.user.org_id},
            )
        ).mappings().all()

    can_assign = allows(p, "tasks", "assign")
    people = []
    for r in user_rows:
        ctx = UserCtx(
            str(r["id"]),
            p.user.org_id,
            str(r["department_id"]) if r["department_id"] else None,
            str(r["team_id"]) if r["team_id"] else None,
            str(r["manager_id"]) if r["manager_id"] else None,
        )
        assignable = allows(p, "tasks", "assign", ctx) if can_assign else (str(r["id"]) == p.user.user_id)
        if assignable or str(r["id"]) == p.user.user_id:
            people.append({
                "id": str(r["id"]),
                "name": r["name"],
                "email": r["email"],
                "employment_type": r["employment_type"],
                "role_title": r["role_title"],
                "department_id": str(r["department_id"]) if r["department_id"] else None,
                "department_name": r["department_name"],
                "team_id": str(r["team_id"]) if r["team_id"] else None,
                "team_name": r["team_name"],
                "avatar_url": r["avatar_url"],
                "roles": list(r["roles"] or []),
                "assignable": assignable,
            })
    return {
        "people": people,
        "teams": [{"id": str(t["id"]), "name": t["name"]} for t in team_rows],
        "cycles": [{"id": str(c["id"]), "name": c["name"], "status": c["status"], "start_date": str(c["start_date"]), "end_date": str(c["end_date"])} for c in cycle_rows],
    }


@router.get("")
async def list_tasks(
    status: str | None = None,
    scope: str = Query("mine"),
    cycle_id: str | None = None,
    priority: str | None = None,
    owner_id: str | None = None,
    overdue_only: bool = False,
    q: str | None = None,
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    p=Depends(require_perm("tasks", "view")),
    s: AsyncSession = Depends(get_session),
):
    args: dict = {
        "o": p.user.org_id,
        "u": p.user.user_id,
        "st": status,
        "cid": cycle_id,
        "prio": priority,
        "oid": owner_id,
        "q": f"%{q.strip()}%" if q and q.strip() else None,
        "lim": limit,
        "off": offset,
    }
    where = (
        "t.org_id=:o AND t.archived_at IS NULL "
        "AND (CAST(:st AS text) IS NULL OR t.status=CAST(:st AS text)) "
        "AND (CAST(:cid AS uuid) IS NULL OR t.cycle_id=CAST(:cid AS uuid)) "
        "AND (CAST(:prio AS text) IS NULL OR t.priority=CAST(:prio AS text)) "
        "AND (CAST(:oid AS uuid) IS NULL OR t.primary_owner_id=CAST(:oid AS uuid)) "
        "AND (CAST(:q AS text) IS NULL OR t.title ILIKE CAST(:q AS text) OR t.description ILIKE CAST(:q AS text))"
    )
    if overdue_only:
        where += " AND t.due_at < clock_timestamp() AND t.status NOT IN ('accepted_completed','cancelled')"
    if scope == "mine":
        where += " AND (t.primary_owner_id=:u OR EXISTS (SELECT 1 FROM task_contributors c WHERE c.task_id=t.id AND c.user_id=:u) OR (t.primary_owner_id IS NULL AND t.team_queue_id=(SELECT team_id FROM users WHERE id=:u)))"
    elif "org_wide" not in p.grants.get(("tasks", "view"), frozenset()):
        where += " AND (t.primary_owner_id=:u OR t.created_by=:u OR t.reviewer_id=:u OR t.team_queue_id=ANY(CAST(:teams AS uuid[])))"
        args["teams"] = list(p.managed_team_ids | ({p.user.team_id} if p.user.team_id else set()))

    async with s.begin():
        rows = (
            await s.execute(
                text(f"""
                    SELECT t.id, t.title, t.description, t.status, t.priority, t.category, t.tags,
                           t.primary_owner_id, po.name AS owner_name, po.avatar_url AS owner_avatar_url, (SELECT max(ev.occurred_at) FROM task_events ev WHERE ev.task_id = t.id AND ev.to_status = 'submitted_for_review') AS submitted_at, po.employment_type AS owner_employment_type, po.role_title AS owner_role_title,
                           t.original_assignee_id, oa.name AS original_assignee_name,
                           t.team_queue_id, tm.name AS team_name,
                           t.due_at, t.no_deadline_reason, t.start_at,
                           t.reviewer_id, rev.name AS reviewer_name,
                           t.cycle_id, gc.name AS cycle_name,
                           cb.name AS created_by_name,
                           t.evidence_rule, t.blocker_reason, t.cancel_reason, t.rating_required,
                           t.parent_task_id, t.row_version, t.created_at, t.accepted_at,
                           (t.due_at < clock_timestamp() AND t.status NOT IN ('accepted_completed','cancelled')) AS overdue,
                           (SELECT count(*) FROM task_acceptance_items ai WHERE ai.task_id=t.id AND ai.is_active=true) AS checklist_total,
                           (SELECT count(*) FROM task_acceptance_items ai WHERE ai.task_id=t.id AND ai.is_active=true AND ai.is_met=true) AS checklist_met,
                           (SELECT count(*) FROM task_evidence ev WHERE ev.task_id=t.id AND ev.archived_at IS NULL) AS evidence_count,
                           (SELECT count(*) FROM tasks sub WHERE sub.parent_task_id=t.id AND sub.archived_at IS NULL) AS subtask_count
                    FROM tasks t
                    LEFT JOIN users po ON po.id = t.primary_owner_id
                    LEFT JOIN users oa ON oa.id = t.original_assignee_id
                    LEFT JOIN users rev ON rev.id = t.reviewer_id
                    LEFT JOIN users cb ON cb.id = t.created_by
                    LEFT JOIN teams tm ON tm.id = t.team_queue_id
                    LEFT JOIN goal_cycles gc ON gc.id = t.cycle_id
                    WHERE {where}
                    ORDER BY overdue DESC, t.due_at NULLS LAST, t.created_at DESC
                    LIMIT :lim OFFSET :off
                """),
                args,
            )
        ).mappings().all()
    return [dict(r) for r in rows]


@router.post("", status_code=201)
async def create_task(b: TaskBody, key: str = Depends(idempotency_key), p=Depends(require_perm("tasks", "create")), s: AsyncSession = Depends(get_session)):
    if b.priority not in ("low", "medium", "high", "urgent"):
        raise HTTPException(422, "invalid priority")
    if not b.as_draft:
        field_errors = validate_task_fields(owner_id=b.owner_id, team_id=b.team_id, due_at=b.due_at, no_deadline_reason=b.no_deadline_reason, acceptance_items=b.acceptance_items)
        if field_errors:
            raise HTTPException(422, field_errors)
    elif b.due_at is None and not (b.no_deadline_reason or "").strip():
        raise HTTPException(422, ["deadline_or_reason_required"])

    if b.owner_id:
        target = await _userctx(s, b.owner_id)
        if not target:
            raise HTTPException(404, "owner not found")
        try:
            require(p, "tasks", "assign", target)
        except Forbidden:
            raise HTTPException(404)
    if b.team_id:
        async with s.begin():
            team_ok = (await s.execute(text("SELECT 1 FROM teams WHERE id=:t AND org_id=:o AND status='active'"), {"t": b.team_id, "o": p.user.org_id})).scalar()
        if not team_ok:
            raise HTTPException(404, "team not found")
        if "org_wide" not in p.grants.get(("tasks", "assign"), frozenset()) and b.team_id not in (p.managed_team_ids | ({p.user.team_id} if p.user.team_id else set())):
            raise HTTPException(404)
    if b.reviewer_id:
        async with s.begin():
            reviewer_ok = (await s.execute(text("SELECT 1 FROM users WHERE id=:u AND org_id=:o AND status='active'"), {"u": b.reviewer_id, "o": p.user.org_id})).scalar()
        if not reviewer_ok:
            raise HTTPException(404, "reviewer not found")
        if b.owner_id == b.reviewer_id:
            raise HTTPException(422, "task owner cannot be their own reviewer")
        reviewer_ctx = await _userctx(s, b.reviewer_id)
        if reviewer_ctx is None:
            raise HTTPException(404, "reviewer not found")
        try:
            require(p, "tasks", "assign", reviewer_ctx)
        except Forbidden:
            raise HTTPException(404)
    if b.cycle_id:
        async with s.begin():
            cycle_ok = (await s.execute(text("SELECT 1 FROM goal_cycles WHERE id=:c AND org_id=:o"), {"c": b.cycle_id, "o": p.user.org_id})).scalar()
        if not cycle_ok:
            raise HTTPException(404, "cycle not found")
    if b.parent_task_id:
        async with s.begin():
            parent_ok = (await s.execute(text("SELECT 1 FROM tasks WHERE id=:p AND org_id=:o AND archived_at IS NULL"), {"p": b.parent_task_id, "o": p.user.org_id})).scalar()
        if not parent_ok:
            raise HTTPException(404, "parent task not found")

    initial_status = "draft" if b.as_draft else "assigned"
    async with s.begin():
        digest = hashlib.sha256(b.model_dump_json().encode()).hexdigest()
        prior = (await s.execute(text("SELECT request_hash,response FROM idempotency_keys WHERE user_id=:u AND key=:k"), {"u": p.user.user_id, "k": key})).mappings().first()
        if prior:
            if prior["request_hash"] != digest:
                raise HTTPException(422, "idempotency key reused with a different body")
            return prior["response"]
        r = (
            await s.execute(
                text(
                    "INSERT INTO tasks(org_id,title,description,status,priority,category,tags,primary_owner_id,original_assignee_id,team_queue_id,due_at,no_deadline_reason,reviewer_id,cycle_id,evidence_rule,parent_task_id,recurrence,rating_required,created_by) "
                    "VALUES (:o,:t,:d,:st,:priority,:category,:tags,:u,:u,:team,:due,:reason,:rev,:cycle,CAST(:ev AS jsonb),:parent,CAST(:rec AS jsonb),:rr,:actor) "
                    "RETURNING id,row_version,status"
                ),
                {
                    "o": p.user.org_id,
                    "t": b.title,
                    "d": b.description,
                    "st": initial_status,
                    "priority": b.priority,
                    "category": b.category,
                    "tags": b.tags,
                    "u": b.owner_id,
                    "team": b.team_id,
                    "due": b.due_at,
                    "reason": b.no_deadline_reason,
                    "rev": b.reviewer_id,
                    "cycle": b.cycle_id,
                    "ev": json.dumps(b.evidence_rule),
                    "parent": b.parent_task_id,
                    "rec": json.dumps(b.recurrence) if b.recurrence is not None else None,
                    "rr": b.rating_required,
                    "actor": p.user.user_id,
                },
            )
        ).mappings().one()
        for item in b.acceptance_items:
            if item.strip():
                await s.execute(text("INSERT INTO task_acceptance_items(task_id,text) VALUES (:id,:t)"), {"id": r["id"], "t": item.strip()})
        contributors = set(b.contributor_ids)
        if b.owner_id:
            contributors.discard(b.owner_id)
        for contributor in contributors:
            exists = (await s.execute(text("SELECT id FROM users WHERE id=:u AND org_id=:o AND status='active'"), {"u": contributor, "o": p.user.org_id})).scalar()
            if not exists:
                raise HTTPException(404, "contributor not found")
            await s.execute(text("INSERT INTO task_contributors(task_id,user_id) VALUES (:t,:u)"), {"t": r["id"], "u": contributor})
        for kid in set(b.kra_ids):
            exists = (await s.execute(text("SELECT k.id FROM kras k JOIN role_template_versions v ON v.id=k.template_version_id JOIN role_templates rt ON rt.id=v.template_id WHERE k.id=:k AND rt.org_id=:o"), {"k": kid, "o": p.user.org_id})).scalar()
            if not exists:
                raise HTTPException(404, "KRA not found")
            await s.execute(text("INSERT INTO task_kpi_links(task_id,kra_id) VALUES (:t,:k)"), {"t": r["id"], "k": kid})
        for kid in set(b.kpi_ids):
            link = (await s.execute(text("SELECT k.id,kra_id FROM kpis k JOIN kras kr ON kr.id=k.kra_id JOIN role_template_versions v ON v.id=kr.template_version_id JOIN role_templates rt ON rt.id=v.template_id WHERE k.id=:k AND rt.org_id=:o"), {"k": kid, "o": p.user.org_id})).mappings().first()
            if not link:
                raise HTTPException(404, "KPI not found")
            await s.execute(text("INSERT INTO task_kpi_links(task_id,kra_id,kpi_id) VALUES (:t,:kr,:kp)"), {"t": r["id"], "kr": link["kra_id"], "kp": kid})
        await s.execute(text("INSERT INTO task_events(task_id,actor_id,type,to_status,payload) VALUES (:id,:u,'created',:st,CAST(:p AS jsonb))"), {"id": r["id"], "u": p.user.user_id, "st": initial_status, "p": json.dumps({"owner": b.owner_id, "due_at": b.due_at}, default=str)})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'task.created','task',:id,CAST(:p AS jsonb))"), {"o": p.user.org_id, "u": p.user.user_id, "id": str(r["id"]), "p": json.dumps(b.model_dump(), default=str)})
        notified_ids: list[str] = []
        if not b.as_draft:
            actor_name = (await s.execute(text("SELECT name FROM users WHERE id=:u"), {"u": p.user.user_id})).scalar() or "Manager"
            rec_pairs: list[tuple[str, str]] = []
            if b.owner_id:
                rec_pairs.append((str(b.owner_id), "owner"))
            for cid in contributors:
                rec_pairs.append((str(cid), "contributor"))
            if b.reviewer_id:
                rec_pairs.append((str(b.reviewer_id), "reviewer"))
            if b.team_id and not b.owner_id:
                tm_users = (await s.execute(text("SELECT id FROM users WHERE org_id=:o AND team_id=:t AND status='active'"), {"o": p.user.org_id, "t": b.team_id})).scalars().all()
                for uid in tm_users:
                    rec_pairs.append((str(uid), "team_member"))
            notified_ids = await _notify_users(
                s,
                recipients=rec_pairs,
                event="task.assigned",
                dedupe_prefix=f"task:{r['id']}:assigned",
                title=b.title,
                task_id=str(r["id"]),
                actor_id=p.user.user_id,
                actor_name=str(actor_name),
                priority=b.priority,
                due_at=b.due_at,
            )
        result = {"id": str(r["id"]), "status": r["status"], "row_version": r["row_version"], "notified_count": len(notified_ids)}
        await s.execute(text("INSERT INTO idempotency_keys(user_id,key,request_hash,status_code,response) VALUES (:u,:k,:h,201,CAST(:r AS jsonb))"), {"u": p.user.user_id, "k": key, "h": digest, "r": json.dumps(result)})
    await publish_org_event(p.user.org_id, "task.assigned", {"task_id": result["id"], "title": b.title, "notified": notified_ids})
    if notified_ids:
        await publish_org_event(p.user.org_id, "notification.created", {"event": "task.assigned", "title": b.title, "recipients": notified_ids})
    return result


@router.post("/bulk-assign/preview")
async def bulk_assign_preview(b: BulkTaskBody, p=Depends(require_perm("tasks", "assign")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        if b.team_id:
            rows = (await s.execute(text("SELECT id,name,email,role_title,department_id,team_id,manager_id FROM users WHERE org_id=:o AND team_id=:t AND status='active' ORDER BY name"), {"o": p.user.org_id, "t": b.team_id})).mappings().all()
        else:
            rows = (await s.execute(text("SELECT id,name,email,role_title,department_id,team_id,manager_id FROM users WHERE org_id=:o AND id=ANY(CAST(:ids AS uuid[])) AND status='active' ORDER BY name"), {"o": p.user.org_id, "ids": b.user_ids})).mappings().all()
    permitted = []
    for r in rows:
        ctx = UserCtx(str(r["id"]), p.user.org_id, str(r["department_id"]) if r["department_id"] else None, str(r["team_id"]) if r["team_id"] else None, str(r["manager_id"]) if r["manager_id"] else None)
        if allows(p, "tasks", "assign", ctx):
            permitted.append({"id": str(r["id"]), "name": r["name"], "email": r["email"], "role_title": r["role_title"]})
    return {"title": b.title, "people": permitted, "count": len(permitted)}


@router.post("/bulk-assign", status_code=201)
async def bulk_assign(b: BulkTaskBody, key: str = Depends(idempotency_key), p=Depends(require_perm("tasks", "assign")), s: AsyncSession = Depends(get_session)):
    if b.priority not in ("low", "medium", "high", "urgent"):
        raise HTTPException(422, "invalid priority")
    if b.due_at is None and not (b.no_deadline_reason or "").strip():
        raise HTTPException(422, ["deadline_or_reason_required"])
    if not any((x or "").strip() for x in b.acceptance_items):
        raise HTTPException(422, ["acceptance_criteria_required"])
    digest = hashlib.sha256(b.model_dump_json().encode()).hexdigest()
    async with s.begin():
        prior = (await s.execute(text("SELECT request_hash,response FROM idempotency_keys WHERE user_id=:u AND key=:k"), {"u": p.user.user_id, "k": key})).mappings().first()
        if prior:
            if prior["request_hash"] != digest:
                raise HTTPException(422, "idempotency key reused with a different body")
            return prior["response"]
        if b.team_id:
            rows = (await s.execute(text("SELECT id,department_id,team_id,manager_id FROM users WHERE org_id=:o AND team_id=:t AND status='active' ORDER BY name"), {"o": p.user.org_id, "t": b.team_id})).mappings().all()
        else:
            rows = (await s.execute(text("SELECT id,department_id,team_id,manager_id FROM users WHERE org_id=:o AND id=ANY(CAST(:ids AS uuid[])) AND status='active' ORDER BY name"), {"o": p.user.org_id, "ids": b.user_ids})).mappings().all()
        targets = []
        for r in rows:
            ctx = UserCtx(str(r["id"]), p.user.org_id, str(r["department_id"]) if r["department_id"] else None, str(r["team_id"]) if r["team_id"] else None, str(r["manager_id"]) if r["manager_id"] else None)
            if allows(p, "tasks", "assign", ctx):
                targets.append(str(r["id"]))
        if not targets:
            raise HTTPException(422, "no permitted active recipients selected")
        created_ids = []
        actor_name = (await s.execute(text("SELECT name FROM users WHERE id=:u"), {"u": p.user.user_id})).scalar() or "Manager"
        for uid in targets:
            rev = None if b.reviewer_id == uid else b.reviewer_id
            tr = (
                await s.execute(
                    text("INSERT INTO tasks(org_id,title,description,status,priority,category,tags,primary_owner_id,original_assignee_id,team_queue_id,due_at,no_deadline_reason,reviewer_id,cycle_id,evidence_rule,created_by) VALUES (:o,:t,:d,'assigned',:pr,:cat,:tags,:u,:u,:tm,:due,:rsn,:rev,:cyc,CAST(:ev AS jsonb),:actor) RETURNING id"),
                    {"o": p.user.org_id, "t": b.title, "d": b.description, "pr": b.priority, "cat": b.category, "tags": b.tags, "u": uid, "tm": b.team_id, "due": b.due_at, "rsn": b.no_deadline_reason, "rev": rev, "cyc": b.cycle_id, "ev": json.dumps(b.evidence_rule), "actor": p.user.user_id},
                )
            ).scalar_one()
            for item in b.acceptance_items:
                if item.strip():
                    await s.execute(text("INSERT INTO task_acceptance_items(task_id,text) VALUES (:id,:t)"), {"id": tr, "t": item.strip()})
            await s.execute(text("INSERT INTO task_events(task_id,actor_id,type,to_status,payload) VALUES (:id,:u,'created','assigned',CAST(:p AS jsonb))"), {"id": tr, "u": p.user.user_id, "p": json.dumps({"owner": uid, "bulk": True})})
            rec_pairs = [(uid, "owner")]
            if rev:
                rec_pairs.append((str(rev), "reviewer"))
            await _notify_users(
                s,
                recipients=rec_pairs,
                event="task.assigned",
                dedupe_prefix=f"task:{tr}:assigned",
                title=b.title,
                task_id=str(tr),
                actor_id=p.user.user_id,
                actor_name=str(actor_name),
                priority=b.priority,
                due_at=b.due_at,
            )
            created_ids.append(str(tr))
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'task.bulk_assigned','task',:id,CAST(:p AS jsonb))"), {"o": p.user.org_id, "u": p.user.user_id, "id": created_ids[0], "p": json.dumps({"count": len(created_ids), "task_ids": created_ids})})
        result = {"created": len(created_ids), "task_ids": created_ids, "notified_count": len(targets)}
        await s.execute(text("INSERT INTO idempotency_keys(user_id,key,request_hash,status_code,response) VALUES (:u,:k,:h,201,CAST(:r AS jsonb))"), {"u": p.user.user_id, "k": key, "h": digest, "r": json.dumps(result)})
    await publish_org_event(p.user.org_id, "task.assigned", {"bulk": True, "count": len(created_ids), "title": b.title, "recipients": targets})
    await publish_org_event(p.user.org_id, "notification.created", {"event": "task.assigned", "title": b.title, "recipients": targets})
    return result


@router.post("/{task_id}/duplicate", status_code=201)
async def duplicate_task(task_id: str, p=Depends(require_perm("tasks", "create")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        src = (await s.execute(text("SELECT * FROM tasks WHERE id=:i AND org_id=:o AND archived_at IS NULL"), {"i": task_id, "o": p.user.org_id})).mappings().first()
        if not src:
            raise HTTPException(404)
        src_dict = dict(src)
        src_dict["_contributors"] = [str(x) for x in (await s.execute(text("SELECT user_id FROM task_contributors WHERE task_id=:t"), {"t": task_id})).scalars().all()]
        target = await _userctx(s, str(src["primary_owner_id"])) if src["primary_owner_id"] else None
        try:
            _require_task_scope(p, "tasks", "view", src_dict, target)
        except Forbidden:
            raise HTTPException(404)
        new_t = (
            await s.execute(
                text(
                    "INSERT INTO tasks(org_id,title,description,status,priority,category,tags,primary_owner_id,original_assignee_id,team_queue_id,due_at,no_deadline_reason,reviewer_id,cycle_id,evidence_rule,rating_required,created_by) "
                    "VALUES (:o,:t,:d,'assigned',:pr,:cat,:tags,:po,:po,:tq,:due,:ndr,:rev,:cyc,CAST(:ev AS jsonb),:rr,:actor) RETURNING id,status,row_version"
                ),
                {
                    "o": p.user.org_id,
                    "t": f"{src['title']} (Copy)"[:240],
                    "d": src["description"],
                    "pr": src["priority"],
                    "cat": src["category"],
                    "tags": src["tags"],
                    "po": src["primary_owner_id"] or p.user.user_id,
                    "tq": src["team_queue_id"],
                    "due": src["due_at"],
                    "ndr": src["no_deadline_reason"],
                    "rev": src["reviewer_id"],
                    "cyc": src["cycle_id"],
                    "ev": json.dumps(src["evidence_rule"]),
                    "rr": src["rating_required"],
                    "actor": p.user.user_id,
                },
            )
        ).mappings().one()
        items = (await s.execute(text("SELECT text FROM task_acceptance_items WHERE task_id=:i AND is_active=true"), {"i": task_id})).scalars().all()
        for item in items:
            await s.execute(text("INSERT INTO task_acceptance_items(task_id,text) VALUES (:i,:t)"), {"i": new_t["id"], "t": item})
        await s.execute(text("INSERT INTO task_events(task_id,actor_id,type,to_status,payload) VALUES (:i,:u,'duplicated','assigned',CAST(:p AS jsonb))"), {"i": new_t["id"], "u": p.user.user_id, "p": json.dumps({"source_task_id": task_id})})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'task.duplicated','task',:i,CAST(:p AS jsonb))"), {"o": p.user.org_id, "u": p.user.user_id, "i": str(new_t["id"]), "p": json.dumps({"source_task_id": task_id})})
    return {"id": str(new_t["id"]), "status": new_t["status"], "row_version": new_t["row_version"]}


@router.patch("/{task_id}")
async def edit_task(task_id: str, b: TaskEditBody, key: str = Depends(idempotency_key), p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    fields = b.model_fields_set - {"row_version"}
    if not fields:
        raise HTTPException(422, "no task changes supplied")
    if b.priority is not None and b.priority not in ("low", "medium", "high", "urgent"):
        raise HTTPException(422, "invalid priority")
    if b.acceptance_items is not None and not any(x.strip() for x in b.acceptance_items):
        raise HTTPException(422, "at least one acceptance criterion is required")
    digest = hashlib.sha256((task_id + b.model_dump_json()).encode()).hexdigest()
    async with s.begin():
        prior = (await s.execute(text("SELECT request_hash,response FROM idempotency_keys WHERE user_id=:u AND key=:k"), {"u": p.user.user_id, "k": key})).mappings().first()
        if prior:
            if prior["request_hash"] != digest:
                raise HTTPException(422, "idempotency key reused with a different body")
            return prior["response"]
        t = (await s.execute(text("SELECT * FROM tasks WHERE id=:i AND org_id=:o AND archived_at IS NULL FOR UPDATE"), {"i": task_id, "o": p.user.org_id})).mappings().first()
        if not t:
            raise HTTPException(404)
        t = dict(t)
        t["_contributors"] = [str(x) for x in (await s.execute(text("SELECT user_id FROM task_contributors WHERE task_id=:t"), {"t": task_id})).scalars().all()]
        target = await _userctx(s, str(t["primary_owner_id"])) if t["primary_owner_id"] else None
        try:
            _require_task_scope(p, "tasks", "edit", t, target)
        except Forbidden:
            raise HTTPException(404)
        if t["status"] in ("accepted_completed", "cancelled"):
            raise HTTPException(409, "terminal tasks cannot be edited")
        if int(t["row_version"]) != b.row_version:
            raise HTTPException(409, "stale task version")
        new_due = b.due_at if "due_at" in fields else t["due_at"]
        new_reason = b.no_deadline_reason if "no_deadline_reason" in fields else t["no_deadline_reason"]
        if new_due is None and not (new_reason or "").strip():
            raise HTTPException(422, "due date or no-deadline reason required")
        if new_due is not None:
            new_reason = None
        new_rev = b.reviewer_id if "reviewer_id" in fields else t["reviewer_id"]
        if new_rev and t["primary_owner_id"] and str(new_rev) == str(t["primary_owner_id"]):
            raise HTTPException(422, "task owner cannot be their own reviewer")
        before = {k: t[k] for k in ("title", "description", "due_at", "no_deadline_reason", "priority", "category", "tags", "reviewer_id", "cycle_id")}
        await s.execute(
            text("""
                UPDATE tasks SET
                  title=COALESCE(:title,title),
                  description=COALESCE(:description,description),
                  priority=COALESCE(:priority,priority),
                  category=CASE WHEN :category_set THEN :category ELSE category END,
                  tags=COALESCE(:tags,tags),
                  due_at=:due,
                  no_deadline_reason=:reason,
                  evidence_rule=CASE WHEN :ev_set THEN CAST(:ev AS jsonb) ELSE evidence_rule END,
                  reviewer_id=CASE WHEN :rev_set THEN :rev ELSE reviewer_id END,
                  cycle_id=CASE WHEN :cyc_set THEN :cyc ELSE cycle_id END,
                  rating_required=COALESCE(:rr,rating_required),
                  row_version=row_version+1
                WHERE id=:i
            """),
            {
                "title": b.title,
                "description": b.description,
                "priority": b.priority,
                "category_set": "category" in fields,
                "category": b.category,
                "tags": b.tags,
                "due": new_due,
                "reason": new_reason,
                "ev_set": "evidence_rule" in fields,
                "ev": json.dumps(b.evidence_rule or {"required": False}),
                "rev_set": "reviewer_id" in fields,
                "rev": b.reviewer_id,
                "cyc_set": "cycle_id" in fields,
                "cyc": b.cycle_id,
                "rr": b.rating_required,
                "i": task_id,
            },
        )
        if b.acceptance_items is not None:
            await s.execute(text("UPDATE task_acceptance_items SET is_active=false WHERE task_id=:i AND is_active=true"), {"i": task_id})
            for item in b.acceptance_items:
                if item.strip():
                    await s.execute(text("INSERT INTO task_acceptance_items(task_id,text) VALUES (:i,:t)"), {"i": task_id, "t": item.strip()})
        after = {
            "title": b.title if b.title is not None else t["title"],
            "description": b.description if b.description is not None else t["description"],
            "due_at": new_due,
            "no_deadline_reason": new_reason,
            "priority": b.priority if b.priority is not None else t["priority"],
            "category": b.category if "category" in fields else t["category"],
            "tags": b.tags if b.tags is not None else t["tags"],
        }
        if b.acceptance_items is not None:
            after["acceptance_items"] = b.acceptance_items
        await s.execute(text("INSERT INTO task_events(task_id,actor_id,type,payload) VALUES (:i,:u,'edited',CAST(:p AS jsonb))"), {"i": task_id, "u": p.user.user_id, "p": json.dumps({"before": before, "after": after}, default=str)})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,before,after) VALUES (:o,:u,'task.edited','task',:i,CAST(:b AS jsonb),CAST(:a AS jsonb))"), {"o": p.user.org_id, "u": p.user.user_id, "i": task_id, "b": json.dumps(before, default=str), "a": json.dumps(after, default=str)})
        result = {"id": task_id, "row_version": b.row_version + 1, "updated": list(fields)}
        await s.execute(text("INSERT INTO idempotency_keys(user_id,key,request_hash,status_code,response) VALUES (:u,:k,:h,200,CAST(:r AS jsonb))"), {"u": p.user.user_id, "k": key, "h": digest, "r": json.dumps(result)})
    return result


@router.get("/{task_id}")
async def task_detail(task_id: uuid.UUID, p=Depends(require_perm("tasks", "view")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        t = (
            await s.execute(
                text("""
                    SELECT t.*, po.name AS owner_name, oa.name AS original_assignee_name,
                           rev.name AS reviewer_name, tm.name AS team_name, gc.name AS cycle_name,
                           cb.name AS created_by_name, bo.name AS blocker_owner_name,
                           (t.due_at < clock_timestamp() AND t.status NOT IN ('accepted_completed','cancelled')) AS overdue
                    FROM tasks t
                    LEFT JOIN users po ON po.id = t.primary_owner_id
                    LEFT JOIN users oa ON oa.id = t.original_assignee_id
                    LEFT JOIN users rev ON rev.id = t.reviewer_id
                    LEFT JOIN teams tm ON tm.id = t.team_queue_id
                    LEFT JOIN goal_cycles gc ON gc.id = t.cycle_id
                    LEFT JOIN users cb ON cb.id = t.created_by
                    LEFT JOIN users bo ON bo.id = t.blocker_owner_id
                    WHERE t.id=:i AND t.org_id=:o AND t.archived_at IS NULL
                """),
                {"i": task_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not t:
            raise HTTPException(404)
        t = dict(t)
        contrib_rows = (await s.execute(text("SELECT u.id, u.name, u.email FROM task_contributors c JOIN users u ON u.id=c.user_id WHERE c.task_id=:t ORDER BY u.name"), {"t": task_id})).mappings().all()
        t["_contributors"] = [str(x["id"]) for x in contrib_rows]
        target = await _userctx(s, str(t["primary_owner_id"])) if t["primary_owner_id"] else None
        try:
            _require_task_scope(p, "tasks", "view", t, target)
        except Forbidden:
            raise HTTPException(404)
        ev = (await s.execute(text("SELECT e.id,e.kind,e.note,e.url,e.storage_key,e.metric,e.added_by,u.name AS added_by_name,e.added_at FROM task_evidence e JOIN users u ON u.id=e.added_by WHERE e.task_id=:i AND e.archived_at IS NULL ORDER BY e.added_at DESC"), {"i": task_id})).mappings().all()
        events = (await s.execute(text("SELECT e.id,e.type,e.from_status,e.to_status,e.payload,e.actor_id,u.name AS actor_name,e.occurred_at FROM task_events e JOIN users u ON u.id=e.actor_id WHERE e.task_id=:i ORDER BY e.occurred_at DESC"), {"i": task_id})).mappings().all()
        items = (await s.execute(text("SELECT id,text,is_met FROM task_acceptance_items WHERE task_id=:i AND is_active=true ORDER BY id"), {"i": task_id})).mappings().all()
        reviews = (await s.execute(text("SELECT tr.id,tr.reviewer_id,u.name AS reviewer_name,tr.decision,tr.rating,tr.comment,tr.decided_at FROM task_reviews tr JOIN users u ON u.id=tr.reviewer_id WHERE tr.task_id=:i ORDER BY tr.decided_at DESC"), {"i": task_id})).mappings().all()
        deps = (await s.execute(text("SELECT td.depends_on_id, tk.title, tk.status FROM task_dependencies td JOIN tasks tk ON tk.id=td.depends_on_id WHERE td.task_id=:i"), {"i": task_id})).mappings().all()
        subtasks = (await s.execute(text("SELECT id, title, status, priority, due_at, primary_owner_id FROM tasks WHERE parent_task_id=:i AND archived_at IS NULL ORDER BY created_at"), {"i": task_id})).mappings().all()
        kpi_links = (await s.execute(text("SELECT l.kra_id, kr.name AS kra_name, l.kpi_id, kp.name AS kpi_name FROM task_kpi_links l LEFT JOIN kras kr ON kr.id=l.kra_id LEFT JOIN kpis kp ON kp.id=l.kpi_id WHERE l.task_id=:i"), {"i": task_id})).mappings().all()
        escalations = (await s.execute(text("SELECT be.*, rb.name AS raised_by_name, dep.name AS dependency_owner_name FROM blocker_escalations be JOIN users rb ON rb.id=be.raised_by LEFT JOIN users dep ON dep.id=be.dependency_owner_id WHERE be.task_id=:i ORDER BY be.created_at DESC"), {"i": task_id})).mappings().all()
    return {
        "task": {k: v for k, v in t.items() if not k.startswith("_")},
        "contributors": t["_contributors"],
        "contributor_details": [dict(x) for x in contrib_rows],
        "kpi_links": [dict(x) for x in kpi_links],
        "evidence": [dict(x) for x in ev],
        "events": [dict(x) for x in events],
        "acceptance_items": [dict(x) for x in items],
        "reviews": [dict(x) for x in reviews],
        "dependencies": [dict(x) for x in deps],
        "subtasks": [dict(x) for x in subtasks],
        "escalations": [dict(x) for x in escalations],
    }


@router.post("/{task_id}/evidence", status_code=201)
async def evidence(task_id: str, b: EvidenceBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    if b.kind not in ("file", "link", "note", "metric"):
        raise HTTPException(422, "invalid evidence kind")
    async with s.begin():
        task = (await s.execute(text("SELECT * FROM tasks WHERE id=:i AND org_id=:o AND archived_at IS NULL"), {"i": task_id, "o": p.user.org_id})).mappings().first()
        if not task:
            raise HTTPException(404)
        task = dict(task)
        task["_contributors"] = [str(x) for x in (await s.execute(text("SELECT user_id FROM task_contributors WHERE task_id=:t"), {"t": task_id})).scalars().all()]
        target = await _userctx(s, str(task["primary_owner_id"])) if task["primary_owner_id"] else None
        try:
            _require_task_scope(p, "tasks", "edit", task, target)
        except Forbidden:
            raise HTTPException(404)
        if b.storage_key and not b.storage_key.startswith(f"evidence/{p.user.org_id}/{task_id}/"):
            raise HTTPException(422, "storage key is not scoped to this task")
        r = (await s.execute(text("INSERT INTO task_evidence(task_id,kind,note,url,storage_key,metric,added_by) VALUES (:i,:k,:n,:url,:sk,CAST(:m AS jsonb),:u) RETURNING id"), {"i": task_id, "k": b.kind, "n": b.note, "url": b.url, "sk": b.storage_key, "m": json.dumps(b.metric) if b.metric is not None else None, "u": p.user.user_id})).scalar_one()
        await s.execute(text("INSERT INTO task_events(task_id,actor_id,type,payload) VALUES (:t,:u,'evidence_added',CAST(:p AS jsonb))"), {"t": task_id, "u": p.user.user_id, "p": json.dumps({"evidence_id": str(r), "kind": b.kind})})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'task.evidence_added','task',:t,CAST(:p AS jsonb))"), {"o": p.user.org_id, "u": p.user.user_id, "t": task_id, "p": json.dumps({"evidence_id": str(r), "kind": b.kind})})
    return {"id": str(r)}


@router.post("/{task_id}/acceptance", status_code=201)
async def add_acceptance_item(task_id: str, b: ChecklistAddBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        t = (await s.execute(text("SELECT * FROM tasks WHERE id=:t AND org_id=:o AND archived_at IS NULL FOR UPDATE"), {"t": task_id, "o": p.user.org_id})).mappings().first()
        if not t:
            raise HTTPException(404)
        t = dict(t)
        t["_contributors"] = [str(x) for x in (await s.execute(text("SELECT user_id FROM task_contributors WHERE task_id=:t"), {"t": task_id})).scalars().all()]
        target = await _userctx(s, str(t["primary_owner_id"])) if t["primary_owner_id"] else None
        try:
            _require_task_scope(p, "tasks", "edit", t, target)
        except Forbidden:
            raise HTTPException(404)
        r = (await s.execute(text("INSERT INTO task_acceptance_items(task_id,text) VALUES (:t,:txt) RETURNING id,text,is_met"), {"t": task_id, "txt": b.text.strip()})).mappings().one()
        await s.execute(text("INSERT INTO task_events(task_id,actor_id,type,payload) VALUES (:t,:u,'acceptance_added',CAST(:p AS jsonb))"), {"t": task_id, "u": p.user.user_id, "p": json.dumps({"text": b.text.strip()})})
    return dict(r)


@router.patch("/{task_id}/acceptance/{item_id}")
async def acceptance_item(task_id: str, item_id: str, b: ChecklistBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        t = (await s.execute(text("SELECT * FROM tasks WHERE id=:t AND org_id=:o AND archived_at IS NULL FOR UPDATE"), {"t": task_id, "o": p.user.org_id})).mappings().first()
        if not t:
            raise HTTPException(404)
        t = dict(t)
        t["_contributors"] = [str(x) for x in (await s.execute(text("SELECT user_id FROM task_contributors WHERE task_id=:t"), {"t": task_id})).scalars().all()]
        target = await _userctx(s, str(t["primary_owner_id"])) if t["primary_owner_id"] else None
        try:
            _require_task_scope(p, "tasks", "edit", t, target)
        except Forbidden:
            raise HTTPException(404)
        if t["status"] not in ("in_progress", "changes_requested", "assigned"):
            raise HTTPException(409, "checklist cannot be changed in this task state")
        r = (await s.execute(text("UPDATE task_acceptance_items SET is_met=:m WHERE id=:x AND task_id=:t AND is_active=true RETURNING id,is_met"), {"m": b.is_met, "x": item_id, "t": task_id})).mappings().first()
        if not r:
            raise HTTPException(404)
        await s.execute(text("INSERT INTO task_events(task_id,actor_id,type,payload) VALUES (:t,:u,'acceptance_updated',CAST(:p AS jsonb))"), {"t": task_id, "u": p.user.user_id, "p": json.dumps({"item_id": item_id, "is_met": b.is_met})})
    return dict(r)


@router.post("/{task_id}/dependencies", status_code=201)
async def add_dependency(task_id: str, b: DependencyBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    if task_id == b.depends_on_id:
        raise HTTPException(422, "a task cannot depend on itself")
    async with s.begin():
        t = (await s.execute(text("SELECT * FROM tasks WHERE id=:t AND org_id=:o AND archived_at IS NULL"), {"t": task_id, "o": p.user.org_id})).mappings().first()
        dep = (await s.execute(text("SELECT id FROM tasks WHERE id=:d AND org_id=:o AND archived_at IS NULL"), {"d": b.depends_on_id, "o": p.user.org_id})).scalar()
        if not t or not dep:
            raise HTTPException(404)
        t = dict(t)
        t["_contributors"] = [str(x) for x in (await s.execute(text("SELECT user_id FROM task_contributors WHERE task_id=:t"), {"t": task_id})).scalars().all()]
        target = await _userctx(s, str(t["primary_owner_id"])) if t["primary_owner_id"] else None
        try:
            _require_task_scope(p, "tasks", "edit", t, target)
        except Forbidden:
            raise HTTPException(404)
        await s.execute(text("INSERT INTO task_dependencies(task_id,depends_on_id) VALUES (:t,:d) ON CONFLICT DO NOTHING"), {"t": task_id, "d": b.depends_on_id})
    return {"task_id": task_id, "depends_on_id": b.depends_on_id}


@router.delete("/{task_id}/dependencies/{depends_on_id}", status_code=204)
async def remove_dependency(task_id: str, depends_on_id: str, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        t = (await s.execute(text("SELECT * FROM tasks WHERE id=:t AND org_id=:o AND archived_at IS NULL"), {"t": task_id, "o": p.user.org_id})).mappings().first()
        if not t:
            raise HTTPException(404)
        t = dict(t)
        t["_contributors"] = [str(x) for x in (await s.execute(text("SELECT user_id FROM task_contributors WHERE task_id=:t"), {"t": task_id})).scalars().all()]
        target = await _userctx(s, str(t["primary_owner_id"])) if t["primary_owner_id"] else None
        try:
            _require_task_scope(p, "tasks", "edit", t, target)
        except Forbidden:
            raise HTTPException(404)
        await s.execute(text("DELETE FROM task_dependencies WHERE task_id=:t AND depends_on_id=:d"), {"t": task_id, "d": depends_on_id})


@router.post("/{task_id}/comments", status_code=201)
async def task_comment(task_id: str, b: CommentBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        t = (await s.execute(text("SELECT * FROM tasks WHERE id=:t AND org_id=:o AND archived_at IS NULL"), {"t": task_id, "o": p.user.org_id})).mappings().first()
        if not t:
            raise HTTPException(404)
        t = dict(t)
        t["_contributors"] = [str(x) for x in (await s.execute(text("SELECT user_id FROM task_contributors WHERE task_id=:t"), {"t": task_id})).scalars().all()]
        target = await _userctx(s, str(t["primary_owner_id"])) if t["primary_owner_id"] else None
        try:
            action = "tasks.approve" if str(t["reviewer_id"]) == p.user.user_id else "tasks.edit"
            _require_task_scope(p, "tasks", action.split(".")[1], t, target)
        except Forbidden:
            raise HTTPException(404)
        r = (await s.execute(text("INSERT INTO task_events(task_id,actor_id,type,payload) VALUES (:t,:u,'comment',CAST(:p AS jsonb)) RETURNING id,occurred_at"), {"t": task_id, "u": p.user.user_id, "p": json.dumps({"body": b.body})})).mappings().one()
        await audit(s, p.user.org_id, p.user.user_id, "task.commented", "task", task_id, {"event_id": r["id"], "length": len(b.body)})
    return {"id": r["id"], "occurred_at": r["occurred_at"]}


@router.post("/{task_id}/reassign")
async def reassign_task(task_id: str, b: ReassignBody, key: str = Depends(idempotency_key), p=Depends(require_perm("tasks", "assign")), s: AsyncSession = Depends(get_session)):
    target = await _userctx(s, b.owner_id)
    if target is None:
        raise HTTPException(404, "active owner not found")
    try:
        require(p, "tasks", "assign", target)
    except Forbidden:
        raise HTTPException(404)
    async with s.begin():
        digest = hashlib.sha256((task_id + b.model_dump_json()).encode()).hexdigest()
        prior = (await s.execute(text("SELECT request_hash,response FROM idempotency_keys WHERE user_id=:u AND key=:k"), {"u": p.user.user_id, "k": key})).mappings().first()
        if prior:
            if prior["request_hash"] != digest:
                raise HTTPException(422, "idempotency key reused with a different body")
            return prior["response"]
        t = (await s.execute(text("SELECT * FROM tasks WHERE id=:t AND org_id=:o AND archived_at IS NULL FOR UPDATE"), {"t": task_id, "o": p.user.org_id})).mappings().first()
        if not t:
            raise HTTPException(404)
        current = await _userctx(s, str(t["primary_owner_id"])) if t["primary_owner_id"] else None
        if current:
            try:
                require(p, "tasks", "assign", current, assignees=[str(t["primary_owner_id"])])
            except Forbidden:
                raise HTTPException(404)
        elif str(t["team_queue_id"]) not in p.managed_team_ids and str(t["created_by"]) != p.user.user_id and "org_wide" not in p.grants.get(("tasks", "assign"), frozenset()):
            raise HTTPException(404)
        old = t["primary_owner_id"]
        new_due = b.due_at if b.due_at is not None else t["due_at"]
        await s.execute(text("UPDATE tasks SET primary_owner_id=:u,due_at=CAST(:d AS timestamptz),no_deadline_reason=CASE WHEN CAST(:d AS timestamptz) IS NULL THEN no_deadline_reason ELSE NULL END,row_version=row_version+1 WHERE id=:t"), {"u": b.owner_id, "d": new_due, "t": task_id})
        await s.execute(text("INSERT INTO task_events(task_id,actor_id,type,payload) VALUES (:t,:a,'reassigned',CAST(:p AS jsonb))"), {"t": task_id, "a": p.user.user_id, "p": json.dumps({"from_owner": str(old) if old else None, "to_owner": b.owner_id, "due_at": new_due, "reason": b.reason}, default=str)})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,before,after,reason) VALUES (:o,:a,'task.reassigned','task',:t,CAST(:b AS jsonb),CAST(:n AS jsonb),:r)"), {"o": p.user.org_id, "a": p.user.user_id, "t": task_id, "b": json.dumps({"owner": str(old) if old else None, "due_at": t["due_at"]}, default=str), "n": json.dumps({"owner": b.owner_id, "due_at": new_due}, default=str), "r": b.reason})
        actor_name = (await s.execute(text("SELECT name FROM users WHERE id=:u"), {"u": p.user.user_id})).scalar() or "Manager"
        await _notify_users(
            s,
            recipients=[(b.owner_id, "reassigned")],
            event="task.reassigned",
            dedupe_prefix=f"task:{task_id}:reassigned:{t['row_version']+1}",
            title=t["title"],
            task_id=task_id,
            actor_id=p.user.user_id,
            actor_name=str(actor_name),
            priority=t.get("priority"),
            due_at=str(new_due) if new_due else None,
        )
        result = {"id": task_id, "owner_id": b.owner_id, "row_version": t["row_version"] + 1}
        await s.execute(text("INSERT INTO idempotency_keys(user_id,key,request_hash,status_code,response) VALUES (:u,:k,:h,200,CAST(:r AS jsonb))"), {"u": p.user.user_id, "k": key, "h": digest, "r": json.dumps(result)})
    await publish_org_event(p.user.org_id, "task.assigned", {"task_id": task_id, "owner_id": b.owner_id, "title": t["title"]})
    await publish_org_event(p.user.org_id, "notification.created", {"event": "task.reassigned", "title": t["title"], "recipients": [b.owner_id]})
    return result


@router.post("/{task_id}/actions")
async def task_action(task_id: str, b: ActionBody, key: str = Depends(idempotency_key), p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        digest = hashlib.sha256((task_id + b.model_dump_json()).encode()).hexdigest()
        prior = (await s.execute(text("SELECT request_hash,response FROM idempotency_keys WHERE user_id=:u AND key=:k"), {"u": p.user.user_id, "k": key})).mappings().first()
        if prior:
            if prior["request_hash"] != digest:
                raise HTTPException(422, "idempotency key reused with a different body")
            return prior["response"]
        t = (await s.execute(text("SELECT * FROM tasks WHERE id=:i AND org_id=:o FOR UPDATE"), {"i": task_id, "o": p.user.org_id})).mappings().first()
        if not t:
            raise HTTPException(404)
        t = dict(t)
        t["_contributors"] = [str(x) for x in (await s.execute(text("SELECT user_id FROM task_contributors WHERE task_id=:t"), {"t": task_id})).scalars().all()]
        target = await _userctx(s, str(t["primary_owner_id"])) if t["primary_owner_id"] else None
        if b.action in ("accept", "request_changes"):
            if t["primary_owner_id"] and str(t["primary_owner_id"]) == p.user.user_id:
                raise HTTPException(403, "task owners cannot review their own work")
            try:
                _require_task_scope(p, "tasks", "approve", t, target)
            except Forbidden:
                raise HTTPException(404)
        else:
            try:
                _require_task_scope(p, "tasks", "edit", t, target)
            except Forbidden:
                raise HTTPException(404)
        if b.row_version != t["row_version"]:
            raise HTTPException(409, "stale task version")
        new = TRANSITIONS.get(t["status"], {}).get(b.action)
        if not new:
            raise HTTPException(409, "action is not valid for current state")
        if b.action == "assign" and not t["primary_owner_id"] and not t["team_queue_id"]:
            raise HTTPException(422, "primary owner or team queue required before publishing draft")
        if b.action == "block" and (not b.reason or not b.blocker_owner_id):
            raise HTTPException(422, "blocker reason and owner are required")
        if b.action == "block":
            blocker = (await s.execute(text("SELECT 1 FROM users WHERE id=:u AND org_id=:o AND status='active'"), {"u": b.blocker_owner_id, "o": p.user.org_id})).scalar()
            if not blocker:
                raise HTTPException(404, "blocker owner not found")
        if b.action == "cancel" and not b.reason:
            raise HTTPException(422, "cancel reason required")
        if b.action == "request_changes" and not b.comment:
            raise HTTPException(422, "review feedback required")
        if b.action == "accept" and t.get("rating_required") and b.rating is None:
            raise HTTPException(422, "quality rating (1-5) is required for this task")
        if b.action == "accept" and b.rating is not None and b.rating in (1, 2, 5) and not (b.comment or "").strip():
            raise HTTPException(422, "written rationale is required for low (1-2) or top (5) quality ratings")
        if b.action == "submit":
            rule = t["evidence_rule"] or {}
            ev = (await s.execute(text("SELECT count(*) FROM task_evidence WHERE task_id=:i AND archived_at IS NULL"), {"i": task_id})).scalar_one()
            total = (await s.execute(text("SELECT count(*) FROM task_acceptance_items WHERE task_id=:i AND is_active=true"), {"i": task_id})).scalar_one()
            missing = (await s.execute(text("SELECT count(*) FROM task_acceptance_items WHERE task_id=:i AND is_active=true AND is_met=false"), {"i": task_id})).scalar_one()
            errors = submission_errors(evidence_required=bool(rule.get("required")), evidence_count=int(ev), checklist_total=int(total), checklist_met=int(total) - int(missing))
            if errors:
                raise HTTPException(422, errors)
        if b.action == "accept":
            await s.execute(text("UPDATE tasks SET accepted_at=clock_timestamp(),accepted_by=:u WHERE id=:i"), {"u": p.user.user_id, "i": task_id})
            await s.execute(text("INSERT INTO task_reviews(task_id,reviewer_id,decision,rating,comment) VALUES (:i,:u,'accepted',:rt,:c)"), {"i": task_id, "u": p.user.user_id, "rt": b.rating, "c": b.comment})
        elif b.action == "request_changes":
            await s.execute(text("INSERT INTO task_reviews(task_id,reviewer_id,decision,rating,comment) VALUES (:i,:u,'changes_requested',:rt,:c)"), {"i": task_id, "u": p.user.user_id, "rt": b.rating, "c": b.comment})
        await s.execute(text("UPDATE tasks SET status=:s,row_version=row_version+1,blocker_reason=:br,blocker_owner_id=:bo,cancel_reason=:cr WHERE id=:i"), {"s": new, "br": b.reason if new == "blocked" else None, "bo": b.blocker_owner_id if new == "blocked" else None, "cr": b.reason if new == "cancelled" else None, "i": task_id})
        await s.execute(text("INSERT INTO task_events(task_id,actor_id,type,from_status,to_status,payload) VALUES (:i,:u,:a,:f,:t,CAST(:p AS jsonb))"), {"i": task_id, "u": p.user.user_id, "a": b.action, "f": t["status"], "t": new, "p": json.dumps(b.model_dump(exclude={"row_version"}))})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,reason,after) VALUES (:o,:u,:a,'task',:i,:r,CAST(:p AS jsonb))"), {"o": p.user.org_id, "u": p.user.user_id, "a": f"task.{b.action}", "i": task_id, "r": b.reason or b.comment, "p": json.dumps({"from": t["status"], "to": new, "rating": b.rating})})
        recipient = None
        if b.action == "submit":
            recipient = t["reviewer_id"] or (await s.execute(text("SELECT manager_id FROM users WHERE id=:u"), {"u": t["primary_owner_id"]})).scalar()
        elif b.action in ("request_changes", "accept"):
            recipient = t["primary_owner_id"]
        elif b.action == "block":
            recipient = (await s.execute(text("SELECT manager_id FROM users WHERE id=:u"), {"u": t["primary_owner_id"]})).scalar()
        if recipient:
            await s.execute(text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:r,:e,:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"), {"r": recipient, "e": f"task.{b.action}", "k": f"task:{task_id}:{b.action}:{b.row_version+1}", "p": json.dumps({"task_id": task_id, "title": t["title"]})})
        result = {"id": task_id, "status": new, "row_version": b.row_version + 1}
        await s.execute(text("INSERT INTO idempotency_keys(user_id,key,request_hash,status_code,response) VALUES (:u,:k,:h,200,CAST(:r AS jsonb))"), {"u": p.user.user_id, "k": key, "h": digest, "r": json.dumps(result)})
    await publish_org_event(p.user.org_id, "task.updated", {"task_id": task_id, "status": new, "action": b.action, "title": t["title"]})
    if recipient:
        await publish_org_event(p.user.org_id, "notification.created", {"event": f"task.{b.action}", "title": t["title"], "recipients": [str(recipient)]})
    return result


@router.post("/{task_id}/archive")
async def archive_task(task_id: str, p=Depends(require_perm("tasks", "delete")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        t = (await s.execute(text("SELECT * FROM tasks WHERE id=:i AND org_id=:o FOR UPDATE"), {"i": task_id, "o": p.user.org_id})).mappings().first()
        if not t:
            raise HTTPException(404)
        t = dict(t)
        t["_contributors"] = [str(x) for x in (await s.execute(text("SELECT user_id FROM task_contributors WHERE task_id=:t"), {"t": task_id})).scalars().all()]
        target = await _userctx(s, str(t["primary_owner_id"])) if t["primary_owner_id"] else None
        try:
            _require_task_scope(p, "tasks", "delete", t, target)
        except Forbidden:
            raise HTTPException(404)
        r = (await s.execute(text("UPDATE tasks SET archived_at=clock_timestamp(),row_version=row_version+1 WHERE id=:i AND org_id=:o AND status IN ('accepted_completed','cancelled') RETURNING id"), {"i": task_id, "o": p.user.org_id})).scalar()
        if r:
            await audit(s, p.user.org_id, p.user.user_id, "task.archived", "task", task_id, {"status": t["status"]})
    if not r:
        raise HTTPException(409, "only completed or cancelled tasks can be archived")
    return {"ok": True}
