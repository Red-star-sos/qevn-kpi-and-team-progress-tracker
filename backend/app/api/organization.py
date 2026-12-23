"""Organization, custom role, role template studio, calendar/leave, and exception administration endpoints."""
from __future__ import annotations
import json
import uuid
from datetime import date
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_principal, get_session, require_orgwide, require_perm
from app.domain.rbac import ACTIONS, SCOPES, Forbidden, UserCtx, allows, require
from app.domain.scoring import validate_weights
from app.services import billing as bl

router = APIRouter(prefix="/admin", tags=["organization"])

MODULES = ("org", "roles", "cycles", "goals", "tasks", "attendance", "reports", "audit")


async def _audit(s, p, action, entity_type, entity_id, after, before=None, reason=None):
    await s.execute(
        text(
            "INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,before,after,reason) "
            "VALUES (:o,:u,:a,:e,:i,CAST(:b AS jsonb),CAST(:n AS jsonb),:r)"
        ),
        {
            "o": p.user.org_id,
            "u": p.user.user_id,
            "a": action,
            "e": entity_type,
            "i": str(entity_id),
            "b": json.dumps(before, default=str) if before is not None else None,
            "n": json.dumps(after, default=str) if after is not None else None,
            "r": reason,
        },
    )


class DepartmentBody(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    parent_id: str | None = None
    manager_id: str | None = None


class DepartmentEditBody(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=160)
    parent_id: str | None = None
    manager_id: str | None = None
    status: str | None = None


class TeamBody(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    department_id: str
    manager_id: str | None = None


class TeamEditBody(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=160)
    department_id: str | None = None
    manager_id: str | None = None
    status: str | None = None


class RoleBody(BaseModel):
    key: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    description: str | None = None


class RoleEditBody(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    description: str | None = None


class PermissionBody(BaseModel):
    module: str
    action: str
    scope: str


class TemplateBody(BaseModel):
    key: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=160)
    purpose: str | None = None
    responsibilities: list = []
    competencies: list = []
    weighting_mode: str = "sum_100"


class TemplateEditBody(BaseModel):
    name: str | None = None
    purpose: str | None = None
    responsibilities: list | None = None
    competencies: list | None = None
    weighting_mode: str | None = None
    effective_from: date | None = None


class PersonBody(BaseModel):
    auth_subject: str = Field(min_length=1, max_length=160)
    email: str = Field(min_length=3, max_length=200)
    name: str = Field(min_length=1, max_length=160)
    employment_type: str = "employee"
    role_title: str | None = None
    department_id: str | None = None
    team_id: str | None = None
    manager_id: str | None = None
    timezone: str = "Asia/Kolkata"
    attendance_group_key: str = "default"
    start_date: date | None = None
    employee_code: str | None = None


class PersonEditBody(BaseModel):
    name: str | None = None
    email: str | None = None
    employment_type: str | None = None
    role_title: str | None = None
    department_id: str | None = None
    team_id: str | None = None
    manager_id: str | None = None
    timezone: str | None = None
    attendance_group_key: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    employee_code: str | None = None


class AssignRoleBody(BaseModel):
    user_id: str
    role_id: str


class AssignTemplateBody(BaseModel):
    user_ids: list[str] = []
    team_id: str | None = None
    template_version_id: str
    effective_from: date


class ReviewerBody(BaseModel):
    reviewer_id: str
    kind: str


import datetime as _dt


class PolicyBody(BaseModel):
    group_key: str = "default"
    target_seconds: int = 21600
    workdays: list[int] = [1, 2, 3, 4, 5]
    timezone: str | None = None
    auto_start: bool = True
    overtime_enabled: bool = False
    overnight_enabled: bool = False
    stale_after_seconds: int = 300
    long_break_seconds: int | None = None
    break_types: list[str] = ["meal", "personal", "short", "other"]
    work_start_time: _dt.time = _dt.time(10, 0)
    work_end_time: _dt.time = _dt.time(18, 0)
    notify_admin_on_break: bool = True


class CalendarDayBody(BaseModel):
    day: date
    kind: str
    expected_fraction: Decimal = Decimal(0)


class LeaveBody(BaseModel):
    user_id: str | None = None
    start_day: date
    end_day: date
    half_day: bool = False


class LeaveDecisionBody(BaseModel):
    approve: bool


class KraBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    weight: Decimal
    position: int = 0


class KraEditBody(BaseModel):
    name: str | None = None
    description: str | None = None
    weight: Decimal | None = None
    position: int | None = None


class KpiBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    metric_type: str = "number"
    direction: str
    unit: str | None = None
    target: Decimal | None = None
    baseline: Decimal | None = None
    threshold_min: Decimal | None = None
    stretch: Decimal | None = None
    range_low: Decimal | None = None
    range_high: Decimal | None = None
    range_tolerance: Decimal | None = None
    cadence: str = "quarterly"
    aggregation: str = "sum"
    weight: Decimal
    cap_pct: Decimal = Decimal(120)
    zero_if_missing: bool = False
    phasing_curve: str = "linear"
    evidence_rule: dict = {"required": False}


class KpiEditBody(BaseModel):
    name: str | None = None
    description: str | None = None
    metric_type: str | None = None
    direction: str | None = None
    unit: str | None = None
    target: Decimal | None = None
    baseline: Decimal | None = None
    threshold_min: Decimal | None = None
    stretch: Decimal | None = None
    range_low: Decimal | None = None
    range_high: Decimal | None = None
    range_tolerance: Decimal | None = None
    cadence: str | None = None
    aggregation: str | None = None
    weight: Decimal | None = None
    cap_pct: Decimal | None = None
    zero_if_missing: bool | None = None
    phasing_curve: str | None = None
    evidence_rule: dict | None = None


class TaskTemplateBody(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    description: str | None = None
    kra_id: str | None = None
    kpi_id: str | None = None
    recurrence: dict | None = None


@router.get("/permissions")
async def permission_catalog(p=Depends(require_perm("roles", "view"))):
    return {"modules": list(MODULES), "actions": list(ACTIONS), "scopes": list(SCOPES)}


@router.get("/organization")
async def organization(p=Depends(require_perm("org", "view")), s: AsyncSession = Depends(get_session)):
    scopes = p.grants.get(("org", "view"), frozenset())
    if not scopes & {"org_wide", "department", "team"}:
        raise HTTPException(403, "Organization directory requires org, department or team scope")
    async with s.begin():
        org = (await s.execute(text("SELECT id,name,timezone,status FROM organizations WHERE id=:o"), {"o": p.user.org_id})).mappings().first()
        depts = (
            await s.execute(
                text("""
                    SELECT d.id, d.name, d.parent_id, d.manager_id, u.name AS manager_name, d.status
                    FROM departments d
                    LEFT JOIN users u ON u.id = d.manager_id
                    WHERE d.org_id = :o
                    ORDER BY d.name
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()
        teams = (
            await s.execute(
                text("""
                    SELECT t.id, t.name, t.department_id, d.name AS department_name, t.manager_id, u.name AS manager_name, t.status
                    FROM teams t
                    JOIN departments d ON d.id = t.department_id
                    LEFT JOIN users u ON u.id = t.manager_id
                    WHERE t.org_id = :o
                    ORDER BY t.name
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()
        people = (
            await s.execute(
                text("""
                    SELECT u.id, u.name, u.email, u.auth_subject, u.employee_code, u.employment_type,
                           u.role_title, u.department_id, d.name AS department_name,
                           u.team_id, tm.name AS team_name, u.manager_id, mgr.name AS manager_name,
                           u.status, u.timezone, u.attendance_group_key, u.start_date, u.end_date,
                           coalesce(
                             jsonb_agg(
                               jsonb_build_object('assignment_id', ur.id, 'role_id', r.id, 'key', r.key, 'name', r.name, 'is_super_admin', r.is_super_admin)
                             ) FILTER (WHERE ur.id IS NOT NULL),
                             '[]'::jsonb
                           ) AS roles
                    FROM users u
                    LEFT JOIN departments d ON d.id = u.department_id
                    LEFT JOIN teams tm ON tm.id = u.team_id
                    LEFT JOIN users mgr ON mgr.id = u.manager_id
                    LEFT JOIN user_roles ur ON ur.user_id = u.id AND ur.revoked_at IS NULL
                      AND ur.effective_from <= now() AND (ur.effective_to IS NULL OR ur.effective_to > now())
                    LEFT JOIN roles r ON r.id = ur.role_id AND r.status = 'active'
                    WHERE u.org_id = :o AND u.status <> 'archived'
                    GROUP BY u.id, d.name, tm.name, mgr.name
                    ORDER BY u.name
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()
    visible = []
    for x in people:
        ctx = UserCtx(
            str(x["id"]),
            p.user.org_id,
            str(x["department_id"]) if x["department_id"] else None,
            str(x["team_id"]) if x["team_id"] else None,
            str(x["manager_id"]) if x["manager_id"] else None,
        )
        if allows(p, "org", "view", ctx):
            visible.append(dict(x))
    org_wide = "org_wide" in scopes
    visible_depts = [
        dict(x) for x in depts
        if org_wide or str(x["id"]) in p.managed_department_ids
    ]
    visible_teams = [
        dict(x) for x in teams
        if org_wide or str(x["id"]) in p.managed_team_ids or str(x["department_id"]) in p.managed_department_ids
    ]
    can_roles = allows(p, "roles", "view")
    for v in visible:
        if not can_roles:
            v.pop("roles", None)
            v.pop("auth_subject", None)
    return {
        "organization": dict(org) if org and "org_wide" in scopes else None,
        "departments": visible_depts,
        "teams": visible_teams,
        "people": visible,
    }


@router.get("/people/{user_id}")
async def person_detail(user_id: str, p=Depends(require_perm("org", "view")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        u = (
            await s.execute(
                text("""
                    SELECT u.*, d.name AS department_name, tm.name AS team_name, mgr.name AS manager_name
                    FROM users u
                    LEFT JOIN departments d ON d.id = u.department_id
                    LEFT JOIN teams tm ON tm.id = u.team_id
                    LEFT JOIN users mgr ON mgr.id = u.manager_id
                    WHERE u.id = :u AND u.org_id = :o
                """),
                {"u": user_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not u:
            raise HTTPException(404)
        ctx = UserCtx(
            str(u["id"]),
            p.user.org_id,
            str(u["department_id"]) if u["department_id"] else None,
            str(u["team_id"]) if u["team_id"] else None,
            str(u["manager_id"]) if u["manager_id"] else None,
        )
        try:
            require(p, "org", "view", ctx)
        except Forbidden:
            raise HTTPException(404)
        roles_rows = (
            await s.execute(
                text("""
                    SELECT ur.id AS assignment_id, r.id AS role_id, r.key, r.name, r.version, r.is_super_admin, ur.effective_from
                    FROM user_roles ur
                    JOIN roles r ON r.id = ur.role_id
                    WHERE ur.user_id = :u AND ur.revoked_at IS NULL AND r.status = 'active'
                    ORDER BY r.name
                """),
                {"u": user_id},
            )
        ).mappings().all()
        reviewers = (
            await s.execute(
                text("""
                    SELECT ur.reviewer_id, u.name AS reviewer_name, u.email AS reviewer_email, ur.kind
                    FROM user_reviewers ur
                    JOIN users u ON u.id = ur.reviewer_id
                    WHERE ur.user_id = :u
                    ORDER BY ur.kind, u.name
                """),
                {"u": user_id},
            )
        ).mappings().all()
        tpls = (
            await s.execute(
                text("""
                    SELECT ra.id, ra.template_version_id, rt.name AS template_name, rtv.version, rtv.status, ra.effective_from, ra.effective_to
                    FROM role_assignments ra
                    JOIN role_template_versions rtv ON rtv.id = ra.template_version_id
                    JOIN role_templates rt ON rt.id = rtv.template_id
                    WHERE ra.user_id = :u
                    ORDER BY ra.effective_from DESC, ra.created_at DESC
                """),
                {"u": user_id},
            )
        ).mappings().all()
        reports = (
            await s.execute(
                text("SELECT id, name, email, role_title, status FROM users WHERE manager_id = :u AND status <> 'archived' ORDER BY name"),
                {"u": user_id},
            )
        ).mappings().all()
    person_dict = {k: v for k, v in dict(u).items() if k != "preferences"}
    return {
        "person": person_dict,
        "roles": [dict(x) for x in roles_rows],
        "reviewers": [dict(x) for x in reviewers],
        "template_assignments": [dict(x) for x in tpls],
        "direct_reports": [dict(x) for x in reports],
    }


@router.post("/departments", status_code=201)
async def create_department(b: DepartmentBody, p=Depends(require_perm("org", "create")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "org", "create")
    async with s.begin():
        if b.parent_id and not (await s.execute(text("SELECT 1 FROM departments WHERE id=:d AND org_id=:o"), {"d": b.parent_id, "o": p.user.org_id})).scalar():
            raise HTTPException(404, "parent department not found")
        if b.manager_id and not (await s.execute(text("SELECT 1 FROM users WHERE id=:u AND org_id=:o AND status='active'"), {"u": b.manager_id, "o": p.user.org_id})).scalar():
            raise HTTPException(404, "manager not found")
        try:
            r = (
                await s.execute(
                    text("INSERT INTO departments(org_id,name,parent_id,manager_id) VALUES (:o,:n,:p,:m) RETURNING id,name,parent_id,manager_id,status"),
                    {"o": p.user.org_id, "n": b.name.strip(), "p": b.parent_id, "m": b.manager_id},
                )
            ).mappings().one()
        except IntegrityError:
            raise HTTPException(409, "Department name already exists")
        await _audit(s, p, "department.created", "department", r["id"], dict(r))
    return dict(r)


@router.patch("/departments/{dept_id}")
async def update_department(dept_id: str, b: DepartmentEditBody, p=Depends(require_perm("org", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "org", "edit")
    fields = b.model_fields_set
    if not fields:
        raise HTTPException(422, "no changes supplied")
    async with s.begin():
        old = (await s.execute(text("SELECT * FROM departments WHERE id=:d AND org_id=:o FOR UPDATE"), {"d": dept_id, "o": p.user.org_id})).mappings().first()
        if not old:
            raise HTTPException(404, "department not found")
        if b.parent_id == dept_id:
            raise HTTPException(422, "department cannot be its own parent")
        if b.parent_id and not (await s.execute(text("SELECT 1 FROM departments WHERE id=:d AND org_id=:o"), {"d": b.parent_id, "o": p.user.org_id})).scalar():
            raise HTTPException(404, "parent department not found")
        if b.manager_id and not (await s.execute(text("SELECT 1 FROM users WHERE id=:u AND org_id=:o AND status='active'"), {"u": b.manager_id, "o": p.user.org_id})).scalar():
            raise HTTPException(404, "manager not found")
        if b.status is not None and b.status not in ("active", "inactive"):
            raise HTTPException(422, "invalid department status")
        new_name = b.name.strip() if b.name is not None else old["name"]
        new_parent = b.parent_id if "parent_id" in fields else old["parent_id"]
        new_mgr = b.manager_id if "manager_id" in fields else old["manager_id"]
        new_status = b.status if b.status is not None else old["status"]
        try:
            r = (
                await s.execute(
                    text("UPDATE departments SET name=:n,parent_id=:p,manager_id=:m,status=:st WHERE id=:d RETURNING id,name,parent_id,manager_id,status"),
                    {"n": new_name, "p": new_parent, "m": new_mgr, "st": new_status, "d": dept_id},
                )
            ).mappings().one()
        except IntegrityError:
            raise HTTPException(409, "Department name already exists")
        await _audit(s, p, "department.updated", "department", dept_id, dict(r), before=dict(old))
    return dict(r)


@router.post("/teams", status_code=201)
async def create_team(b: TeamBody, p=Depends(require_perm("org", "create")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "org", "create")
    async with s.begin():
        dept = (await s.execute(text("SELECT id FROM departments WHERE id=:d AND org_id=:o AND status='active'"), {"d": b.department_id, "o": p.user.org_id})).scalar()
        if not dept:
            raise HTTPException(404, "department not found")
        if b.manager_id and not (await s.execute(text("SELECT 1 FROM users WHERE id=:u AND org_id=:o AND status='active'"), {"u": b.manager_id, "o": p.user.org_id})).scalar():
            raise HTTPException(404, "manager not found")
        try:
            r = (
                await s.execute(
                    text("INSERT INTO teams(org_id,department_id,name,manager_id) VALUES (:o,:d,:n,:m) RETURNING id,name,department_id,manager_id,status"),
                    {"o": p.user.org_id, "d": b.department_id, "n": b.name.strip(), "m": b.manager_id},
                )
            ).mappings().one()
        except IntegrityError:
            raise HTTPException(409, "Team name already exists in this department")
        await _audit(s, p, "team.created", "team", r["id"], dict(r))
    return dict(r)


@router.patch("/teams/{team_id}")
async def update_team(team_id: str, b: TeamEditBody, p=Depends(require_perm("org", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "org", "edit")
    fields = b.model_fields_set
    if not fields:
        raise HTTPException(422, "no changes supplied")
    async with s.begin():
        old = (await s.execute(text("SELECT * FROM teams WHERE id=:t AND org_id=:o FOR UPDATE"), {"t": team_id, "o": p.user.org_id})).mappings().first()
        if not old:
            raise HTTPException(404, "team not found")
        new_dept = b.department_id if b.department_id is not None else old["department_id"]
        if not (await s.execute(text("SELECT 1 FROM departments WHERE id=:d AND org_id=:o"), {"d": new_dept, "o": p.user.org_id})).scalar():
            raise HTTPException(404, "department not found")
        if b.manager_id and not (await s.execute(text("SELECT 1 FROM users WHERE id=:u AND org_id=:o AND status='active'"), {"u": b.manager_id, "o": p.user.org_id})).scalar():
            raise HTTPException(404, "manager not found")
        if b.status is not None and b.status not in ("active", "inactive"):
            raise HTTPException(422, "invalid team status")
        new_name = b.name.strip() if b.name is not None else old["name"]
        new_mgr = b.manager_id if "manager_id" in fields else old["manager_id"]
        new_status = b.status if b.status is not None else old["status"]
        try:
            r = (
                await s.execute(
                    text("UPDATE teams SET name=:n,department_id=:d,manager_id=:m,status=:st WHERE id=:t RETURNING id,name,department_id,manager_id,status"),
                    {"n": new_name, "d": new_dept, "m": new_mgr, "st": new_status, "t": team_id},
                )
            ).mappings().one()
        except IntegrityError:
            raise HTTPException(409, "Team name already exists in this department")
        await _audit(s, p, "team.updated", "team", team_id, dict(r), before=dict(old))
    return dict(r)


@router.post("/people", status_code=201)
async def invite_person(b: PersonBody, p=Depends(require_perm("org", "create")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "org", "create")
    if b.employment_type not in ("intern", "employee", "contractor", "consultant", "other"):
        raise HTTPException(422, "invalid employment_type")
    async with s.begin():
        await bl.enforce_seats(s, p.user.org_id, 1)
        if b.department_id and not (await s.execute(text("SELECT 1 FROM departments WHERE id=:d AND org_id=:o"), {"d": b.department_id, "o": p.user.org_id})).scalar():
            raise HTTPException(404, "department not found")
        if b.team_id and not (await s.execute(text("SELECT 1 FROM teams WHERE id=:t AND org_id=:o AND (CAST(:d AS uuid) IS NULL OR department_id=CAST(:d AS uuid))"), {"t": b.team_id, "o": p.user.org_id, "d": b.department_id})).scalar():
            raise HTTPException(404, "team not found")
        if b.manager_id and not (await s.execute(text("SELECT 1 FROM users WHERE id=:m AND org_id=:o AND status='active'"), {"m": b.manager_id, "o": p.user.org_id})).scalar():
            raise HTTPException(404, "manager not found")
        try:
            r = (
                await s.execute(
                    text(
                        "INSERT INTO users(org_id,auth_subject,email,name,employment_type,role_title,department_id,team_id,manager_id,timezone,attendance_group_key,start_date,employee_code,status) "
                        "VALUES (:o,:sub,:e,:n,:et,:rt,:d,:t,:m,:tz,:ag,:sd,:ec,'invited') RETURNING id,status"
                    ),
                    {
                        "o": p.user.org_id,
                        "sub": b.auth_subject.strip(),
                        "e": b.email.strip(),
                        "n": b.name.strip(),
                        "et": b.employment_type,
                        "rt": b.role_title,
                        "d": b.department_id,
                        "t": b.team_id,
                        "m": b.manager_id,
                        "tz": b.timezone,
                        "ag": b.attendance_group_key,
                        "sd": b.start_date,
                        "ec": b.employee_code or None,
                    },
                )
            ).mappings().one()
        except IntegrityError:
            raise HTTPException(409, "A person with this email, auth_subject, or employee_code already exists.")
        await _audit(s, p, "user.invited", "user", r["id"], {"email": b.email, "name": b.name, "employment_type": b.employment_type})
    return {"id": str(r["id"]), "status": r["status"]}


@router.patch("/people/{user_id}")
async def update_person(user_id: str, b: PersonEditBody, p=Depends(require_perm("org", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "org", "edit")
    fields = b.model_fields_set
    if not fields:
        raise HTTPException(422, "no changes supplied")
    if b.employment_type is not None and b.employment_type not in ("intern", "employee", "contractor", "consultant", "other"):
        raise HTTPException(422, "invalid employment_type")
    async with s.begin():
        old = (await s.execute(text("SELECT * FROM users WHERE id=:u AND org_id=:o FOR UPDATE"), {"u": user_id, "o": p.user.org_id})).mappings().first()
        if not old:
            raise HTTPException(404, "person not found")
        new_dept = b.department_id if "department_id" in fields else old["department_id"]
        new_team = b.team_id if "team_id" in fields else old["team_id"]
        new_mgr = b.manager_id if "manager_id" in fields else old["manager_id"]
        if new_dept and not (await s.execute(text("SELECT 1 FROM departments WHERE id=:d AND org_id=:o"), {"d": new_dept, "o": p.user.org_id})).scalar():
            raise HTTPException(404, "department not found")
        if new_team and not (await s.execute(text("SELECT 1 FROM teams WHERE id=:t AND org_id=:o AND (CAST(:d AS uuid) IS NULL OR department_id=CAST(:d AS uuid))"), {"t": new_team, "o": p.user.org_id, "d": new_dept})).scalar():
            raise HTTPException(404, "team not found in selected department")
        if new_mgr:
            if str(new_mgr) == str(user_id):
                raise HTTPException(422, "person cannot be their own manager")
            if not (await s.execute(text("SELECT 1 FROM users WHERE id=:m AND org_id=:o AND status='active'"), {"m": new_mgr, "o": p.user.org_id})).scalar():
                raise HTTPException(404, "manager not found")
            # Detect manager hierarchy cycle
            curr = str(new_mgr)
            seen = {str(user_id)}
            while curr:
                if curr in seen:
                    raise HTTPException(422, "Manager hierarchy cycle detected")
                seen.add(curr)
                nxt = (await s.execute(text("SELECT manager_id FROM users WHERE id=:u"), {"u": curr})).scalar()
                curr = str(nxt) if nxt else ""
        try:
            r = (
                await s.execute(
                    text("""
                        UPDATE users SET
                          name = COALESCE(:name, name),
                          email = COALESCE(:email, email),
                          employment_type = COALESCE(:et, employment_type),
                          role_title = CASE WHEN :rt_set THEN :rt ELSE role_title END,
                          department_id = :dept,
                          team_id = :team,
                          manager_id = :mgr,
                          timezone = COALESCE(:tz, timezone),
                          attendance_group_key = COALESCE(:ag, attendance_group_key),
                          start_date = CASE WHEN :sd_set THEN :sd ELSE start_date END,
                          end_date = CASE WHEN :ed_set THEN :ed ELSE end_date END,
                          employee_code = CASE WHEN :ec_set THEN :ec ELSE employee_code END
                        WHERE id = :u
                        RETURNING id, name, email, employment_type, role_title, department_id, team_id, manager_id, timezone, attendance_group_key, status
                    """),
                    {
                        "u": user_id,
                        "name": b.name.strip() if b.name is not None else None,
                        "email": b.email.strip() if b.email is not None else None,
                        "et": b.employment_type,
                        "rt_set": "role_title" in fields,
                        "rt": b.role_title,
                        "dept": new_dept,
                        "team": new_team,
                        "mgr": new_mgr,
                        "tz": b.timezone,
                        "ag": b.attendance_group_key,
                        "sd_set": "start_date" in fields,
                        "sd": b.start_date,
                        "ed_set": "end_date" in fields,
                        "ed": b.end_date,
                        "ec_set": "employee_code" in fields,
                        "ec": b.employee_code or None,
                    },
                )
            ).mappings().one()
        except IntegrityError:
            raise HTTPException(409, "Email or employee code already in use")
        await _audit(s, p, "user.updated", "user", user_id, dict(r), before={k: old[k] for k in ("name", "email", "employment_type", "role_title", "department_id", "team_id", "manager_id", "timezone")})
    return dict(r)


@router.post("/people/{user_id}/activate")
async def activate_user(user_id: str, p=Depends(require_perm("org", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "org", "edit")
    async with s.begin():
        r = (await s.execute(text("UPDATE users SET status='active' WHERE id=:u AND org_id=:o AND status IN ('invited','deactivated') RETURNING id,status"), {"u": user_id, "o": p.user.org_id})).mappings().first()
        if r:
            await _audit(s, p, "user.activated", "user", r["id"], dict(r))
            await s.execute(
                text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:u,'user.activated',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                {"u": user_id, "k": f"user:{user_id}:activated", "p": json.dumps({"title": "QEVN account activated"})},
            )
    if not r:
        raise HTTPException(404, "invited or deactivated user not found")
    return dict(r)


@router.post("/people/{user_id}/deactivate")
async def deactivate_user(user_id: str, p=Depends(require_perm("org", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "org", "edit")
    async with s.begin():
        try:
            r = (await s.execute(text("UPDATE users SET status='deactivated',end_date=COALESCE(end_date,current_date) WHERE id=:u AND org_id=:o AND status='active' RETURNING id,status"), {"u": user_id, "o": p.user.org_id})).mappings().first()
        except DBAPIError as e:
            if "LAST_SUPER_ADMIN" in str(e):
                raise HTTPException(409, "Cannot deactivate the last active Super Admin.")
            raise
        if r:
            await _audit(s, p, "user.deactivated", "user", r["id"], dict(r))
    if not r:
        raise HTTPException(404, "active user not found")
    return dict(r)


@router.post("/people/{user_id}/archive")
async def archive_user(user_id: str, p=Depends(require_perm("org", "delete")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "org", "delete")
    async with s.begin():
        r = (await s.execute(text("UPDATE users SET status='archived',archived_at=clock_timestamp() WHERE id=:u AND org_id=:o AND status='deactivated' RETURNING id,status"), {"u": user_id, "o": p.user.org_id})).mappings().first()
        if r:
            await _audit(s, p, "user.archived", "user", r["id"], dict(r))
    if not r:
        raise HTTPException(409, "deactivate user before archiving")
    return dict(r)


@router.post("/people/{user_id}/reviewers", status_code=201)
async def add_reviewer(user_id: str, b: ReviewerBody, p=Depends(require_perm("org", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "org", "edit")
    if b.kind not in ("secondary_reviewer", "project_lead"):
        raise HTTPException(422, "invalid reviewer kind")
    if user_id == b.reviewer_id:
        raise HTTPException(422, "a person cannot be their own reviewer")
    async with s.begin():
        valid = (await s.execute(text("SELECT count(*) FROM users WHERE id=ANY(CAST(:ids AS uuid[])) AND org_id=:o AND status='active'"), {"ids": [user_id, b.reviewer_id], "o": p.user.org_id})).scalar_one()
        if valid != 2:
            raise HTTPException(404, "user or reviewer not found")
        await s.execute(text("INSERT INTO user_reviewers(user_id,reviewer_id,kind) VALUES (:u,:r,:k) ON CONFLICT DO NOTHING"), {"u": user_id, "r": b.reviewer_id, "k": b.kind})
        await _audit(s, p, "user.reviewer_added", "user", user_id, b.model_dump())
    return {"user_id": user_id, "reviewer_id": b.reviewer_id, "kind": b.kind}


@router.delete("/people/{user_id}/reviewers/{reviewer_id}/{kind}", status_code=204)
async def remove_reviewer(user_id: str, reviewer_id: str, kind: str, p=Depends(require_perm("org", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "org", "edit")
    async with s.begin():
        deleted = (await s.execute(text("DELETE FROM user_reviewers ur USING users u WHERE ur.user_id=:u AND ur.reviewer_id=:r AND ur.kind=:k AND u.id=ur.user_id AND u.org_id=:o RETURNING ur.user_id"), {"u": user_id, "r": reviewer_id, "k": kind, "o": p.user.org_id})).scalar()
        if not deleted:
            raise HTTPException(404)
        await _audit(s, p, "user.reviewer_removed", "user", user_id, {"reviewer_id": reviewer_id, "kind": kind})


@router.post("/users/roles", status_code=201)
async def assign_user_role(b: AssignRoleBody, p=Depends(require_perm("roles", "assign")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "assign")
    if b.user_id == p.user.user_id:
        raise HTTPException(403, "You cannot change your own roles.")
    async with s.begin():
        target = (await s.execute(text("SELECT org_id FROM users WHERE id=:u"), {"u": b.user_id})).scalar()
        role = (await s.execute(text("SELECT org_id FROM roles WHERE id=:r AND status='active'"), {"r": b.role_id})).scalar()
        if not target or not role or str(target) != p.user.org_id or str(role) != p.user.org_id:
            raise HTTPException(404)
        try:
            row = (await s.execute(text("INSERT INTO user_roles(user_id,role_id,assigned_by) VALUES (:u,:r,:a) RETURNING id"), {"u": b.user_id, "r": b.role_id, "a": p.user.user_id})).scalar_one()
        except IntegrityError:
            raise HTTPException(409, "Role is already assigned to this user")
        await _audit(s, p, "role.assigned", "user_role", row, b.model_dump())
    return {"id": str(row)}


@router.delete("/users/roles/{assignment_id}", status_code=204)
async def revoke_user_role(assignment_id: str, p=Depends(require_perm("roles", "delete")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "delete")
    async with s.begin():
        own = (await s.execute(text("SELECT user_id FROM user_roles WHERE id=:id"), {"id": assignment_id})).scalar()
        if own is not None and str(own) == p.user.user_id:
            raise HTTPException(403, "You cannot change your own roles.")
        try:
            row = (
                await s.execute(
                    text("UPDATE user_roles ur SET revoked_at=clock_timestamp(),revoked_by=:a FROM roles r WHERE ur.id=:id AND ur.role_id=r.id AND r.org_id=:o AND ur.revoked_at IS NULL RETURNING ur.id,ur.user_id,ur.role_id"),
                    {"a": p.user.user_id, "id": assignment_id, "o": p.user.org_id},
                )
            ).mappings().first()
        except DBAPIError as e:
            if "LAST_SUPER_ADMIN" in str(e):
                raise HTTPException(409, "Cannot remove the last active Super Admin role.")
            raise
        if row:
            await _audit(s, p, "role.revoked", "user_role", row["id"], dict(row))
    if not row:
        raise HTTPException(404)


@router.get("/role-assignments")
async def list_template_assignments(p=Depends(require_perm("roles", "view")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "view")
    async with s.begin():
        rows = (
            await s.execute(
                text("""
                    SELECT ra.id, ra.user_id, u.name AS user_name, u.email AS user_email,
                           ra.template_version_id, rt.id AS template_id, rt.name AS template_name,
                           rtv.version, rtv.status AS version_status, ra.effective_from, ra.effective_to
                    FROM role_assignments ra
                    JOIN users u ON u.id = ra.user_id
                    JOIN role_template_versions rtv ON rtv.id = ra.template_version_id
                    JOIN role_templates rt ON rt.id = rtv.template_id
                    WHERE rt.org_id = :o AND u.status <> 'archived'
                    ORDER BY ra.effective_from DESC, u.name
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()
    return [dict(x) for x in rows]


@router.post("/role-assignments", status_code=201)
async def assign_template(b: AssignTemplateBody, p=Depends(require_perm("roles", "assign")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "assign")
    async with s.begin():
        v = (await s.execute(text("SELECT v.id FROM role_template_versions v JOIN role_templates t ON t.id=v.template_id WHERE v.id=:v AND v.status='published' AND t.org_id=:o"), {"v": b.template_version_id, "o": p.user.org_id})).scalar()
        if not v:
            raise HTTPException(404, "published template version not found")
        ids = set(b.user_ids)
        if b.team_id:
            ids.update(str(x) for x in (await s.execute(text("SELECT u.id FROM users u JOIN teams t ON t.id=u.team_id WHERE t.id=:t AND t.org_id=:o AND u.org_id=:o AND u.status='active'"), {"t": b.team_id, "o": p.user.org_id})).scalars().all())
        if not ids:
            raise HTTPException(422, "select people or a team")
        assigned = 0
        for uid in ids:
            exists = (await s.execute(text("SELECT id FROM role_assignments WHERE user_id=:u AND template_version_id=:v AND effective_from=:d AND effective_to IS NULL"), {"u": uid, "v": v, "d": b.effective_from})).scalar()
            if exists:
                continue
            added = (await s.execute(text("INSERT INTO role_assignments(user_id,template_version_id,effective_from,assigned_by) SELECT id,:v,:d,:a FROM users WHERE id=:u AND org_id=:o AND status='active' RETURNING id"), {"v": v, "d": b.effective_from, "a": p.user.user_id, "u": uid, "o": p.user.org_id})).scalar()
            if not added:
                raise HTTPException(404, "one or more selected people are outside this organization or inactive")
            assigned += 1
            await _audit(s, p, "role_template.assigned", "role_assignment", added, {"user_id": uid, "template_version_id": str(v), "effective_from": str(b.effective_from)})
            await s.execute(
                text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:u,'role_template.assigned',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                {"u": uid, "k": f"role_assign:{added}", "p": json.dumps({"template_version_id": str(v), "effective_from": str(b.effective_from)})},
            )
    return {"assigned": assigned, "total_selected": len(ids), "template_version_id": str(v)}


@router.post("/role-assignments/preview")
async def preview_template_assignment(b: AssignTemplateBody, p=Depends(require_perm("roles", "assign")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "assign")
    async with s.begin():
        if b.team_id:
            rows = (await s.execute(text("SELECT u.id,u.name,u.email,u.employment_type,u.role_title FROM users u JOIN teams t ON t.id=u.team_id WHERE t.id=:t AND t.org_id=:o AND u.org_id=:o AND u.status='active' ORDER BY u.name"), {"t": b.team_id, "o": p.user.org_id})).mappings().all()
        else:
            rows = (await s.execute(text("SELECT id,name,email,employment_type,role_title FROM users WHERE id=ANY(CAST(:ids AS uuid[])) AND org_id=:o AND status='active' ORDER BY name"), {"ids": b.user_ids, "o": p.user.org_id})).mappings().all()
    return {"template_version_id": b.template_version_id, "effective_from": str(b.effective_from), "people": [dict(x) for x in rows], "count": len(rows)}


@router.get("/attendance-policies")
async def list_attendance_policies(p=Depends(require_perm("attendance", "view")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "attendance", "view")
    async with s.begin():
        rows = (await s.execute(text("SELECT id,group_key,target_seconds,workdays,timezone,workday_cutoff,auto_start,overtime_enabled,overnight_enabled,stale_after_seconds,long_break_seconds,break_types,work_start_time,work_end_time,notify_admin_on_break FROM attendance_policies WHERE org_id=:o ORDER BY (group_key='default') DESC, group_key"), {"o": p.user.org_id})).mappings().all()
    return [dict(r) for r in rows]


@router.get("/attendance-policy")
async def attendance_policy(group_key: str = "default", p=Depends(require_perm("attendance", "view")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "attendance", "view")
    async with s.begin():
        r = (await s.execute(text("SELECT group_key,target_seconds,workdays,timezone,workday_cutoff,auto_start,overtime_enabled,overnight_enabled,stale_after_seconds,long_break_seconds,break_types,work_start_time,work_end_time,notify_admin_on_break FROM attendance_policies WHERE org_id=:o ORDER BY (group_key=:g) DESC, (group_key='default') DESC LIMIT 1"), {"o": p.user.org_id, "g": group_key})).mappings().first()
    return dict(r) if r else {"group_key": "default", "target_seconds": 21600, "workdays": [1, 2, 3, 4, 5], "timezone": "UTC", "auto_start": True, "overtime_enabled": False, "overnight_enabled": False, "stale_after_seconds": 300, "long_break_seconds": None, "break_types": ["meal", "personal", "short", "other"], "work_start_time": "10:00:00", "work_end_time": "18:00:00", "notify_admin_on_break": True}


@router.put("/attendance-policy")
async def update_attendance_policy(b: PolicyBody, p=Depends(require_perm("attendance", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "attendance", "edit")
    if b.target_seconds < 1 or any(x not in range(1, 8) for x in b.workdays):
        raise HTTPException(422, "invalid target or ISO workday")
    if b.work_end_time <= b.work_start_time:
        raise HTTPException(422, "work_end_time must be after work_start_time")
    async with s.begin():
        r = (
            await s.execute(
                text(
                    "INSERT INTO attendance_policies(org_id,group_key,target_seconds,workdays,timezone,auto_start,overtime_enabled,overnight_enabled,stale_after_seconds,long_break_seconds,break_types,work_start_time,work_end_time,notify_admin_on_break) "
                    "VALUES (:o,:g,:t,:w,:z,:a,:ot,:on,:st,:lb,:bt,:ws,:we,:nb) "
                    "ON CONFLICT(org_id,group_key) DO UPDATE SET target_seconds=:t,workdays=:w,timezone=:z,auto_start=:a,overtime_enabled=:ot,overnight_enabled=:on,stale_after_seconds=:st,long_break_seconds=:lb,break_types=:bt,work_start_time=:ws,work_end_time=:we,notify_admin_on_break=:nb "
                    "RETURNING group_key,target_seconds,workdays,timezone,auto_start,overtime_enabled,overnight_enabled,stale_after_seconds,long_break_seconds,break_types,work_start_time,work_end_time,notify_admin_on_break"
                ),
                {
                    "o": p.user.org_id,
                    "g": b.group_key,
                    "t": b.target_seconds,
                    "w": b.workdays,
                    "z": b.timezone,
                    "a": b.auto_start,
                    "ot": b.overtime_enabled,
                    "on": b.overnight_enabled,
                    "st": b.stale_after_seconds,
                    "lb": b.long_break_seconds,
                    "bt": b.break_types,
                    "ws": b.work_start_time,
                    "we": b.work_end_time,
                    "nb": b.notify_admin_on_break,
                },
            )
        ).mappings().one()
        await _audit(s, p, "attendance.policy_changed", "attendance_policy", b.group_key, b.model_dump(mode="json"))
    return dict(r)


@router.get("/calendar-days")
async def list_calendar_days(p=Depends(require_perm("org", "view")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        rows = (await s.execute(text("SELECT day,kind,expected_fraction FROM calendar_days WHERE org_id=:o ORDER BY day DESC LIMIT 200"), {"o": p.user.org_id})).mappings().all()
    return [dict(r) for r in rows]


@router.post("/calendar-days", status_code=201)
async def set_calendar_day(
    day: str | None = None,
    kind: str | None = None,
    expected_fraction: Decimal = Decimal(0),
    body: CalendarDayBody | None = None,
    p=Depends(require_perm("org", "edit")),
    s: AsyncSession = Depends(get_session),
):
    require_orgwide(p, "org", "edit")
    d_val = body.day if body else (date.fromisoformat(day) if day else None)
    k_val = body.kind if body else kind
    f_val = body.expected_fraction if body else expected_fraction
    if not d_val or k_val not in ("holiday", "weekly_off", "half_day", "working_override") or not (0 <= f_val <= 1):
        raise HTTPException(422, "invalid calendar day")
    async with s.begin():
        await s.execute(text("INSERT INTO calendar_days(org_id,day,kind,expected_fraction) VALUES (:o,:d,:k,:f) ON CONFLICT(org_id,day) DO UPDATE SET kind=:k,expected_fraction=:f"), {"o": p.user.org_id, "d": d_val, "k": k_val, "f": f_val})
        await _audit(s, p, "calendar.day_set", "calendar_day", str(d_val), {"kind": k_val, "expected_fraction": str(f_val)})
    return {"day": str(d_val), "kind": k_val, "expected_fraction": str(f_val)}


@router.delete("/calendar-days/{day}", status_code=204)
async def delete_calendar_day(day: date, p=Depends(require_perm("org", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "org", "edit")
    async with s.begin():
        deleted = (await s.execute(text("DELETE FROM calendar_days WHERE org_id=:o AND day=:d RETURNING day"), {"o": p.user.org_id, "d": day})).scalar()
        if not deleted:
            raise HTTPException(404)
        await _audit(s, p, "calendar.day_removed", "calendar_day", str(day), {"removed": True})


@router.get("/leaves")
async def list_leaves(p=Depends(require_perm("attendance", "view")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        rows = (
            await s.execute(
                text("""
                    SELECT l.id, l.user_id, u.name AS user_name, u.org_id, u.department_id, u.team_id, u.manager_id,
                           l.start_day, l.end_day, l.half_day, l.status, l.approved_by, ap.name AS approver_name
                    FROM leave_intervals l
                    JOIN users u ON u.id = l.user_id
                    LEFT JOIN users ap ON ap.id = l.approved_by
                    WHERE u.org_id = :o
                    ORDER BY l.start_day DESC LIMIT 200
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()
    out = []
    for r in rows:
        ctx = UserCtx(str(r["user_id"]), str(r["org_id"]), str(r["department_id"]) if r["department_id"] else None, str(r["team_id"]) if r["team_id"] else None, str(r["manager_id"]) if r["manager_id"] else None)
        if allows(p, "attendance", "view", ctx):
            out.append({k: v for k, v in dict(r).items() if k not in ("org_id", "department_id", "team_id", "manager_id")})
    return out


@router.post("/leaves", status_code=201)
async def create_leave(b: LeaveBody, p=Depends(require_perm("attendance", "create")), s: AsyncSession = Depends(get_session)):
    if b.end_day < b.start_day:
        raise HTTPException(422, "end_day must be on or after start_day")
    target_uid = b.user_id or p.user.user_id
    async with s.begin():
        u = (await s.execute(text("SELECT id,org_id,department_id,team_id,manager_id FROM users WHERE id=:u AND org_id=:o AND status='active'"), {"u": target_uid, "o": p.user.org_id})).mappings().first()
        if not u:
            raise HTTPException(404)
        if target_uid != p.user.user_id:
            ctx = UserCtx(str(u["id"]), str(u["org_id"]), str(u["department_id"]) if u["department_id"] else None, str(u["team_id"]) if u["team_id"] else None, str(u["manager_id"]) if u["manager_id"] else None)
            try:
                require(p, "attendance", "edit", ctx)
            except Forbidden:
                raise HTTPException(404)
        row = (
            await s.execute(
                text("INSERT INTO leave_intervals(user_id,start_day,end_day,half_day,status) VALUES (:u,:sd,:ed,:hd,'pending') RETURNING id,status"),
                {"u": target_uid, "sd": b.start_day, "ed": b.end_day, "hd": b.half_day},
            )
        ).mappings().one()
        await _audit(s, p, "leave.requested", "leave_interval", row["id"], {"user_id": target_uid, "start_day": str(b.start_day), "end_day": str(b.end_day), "half_day": b.half_day})
    return {"id": str(row["id"]), "status": row["status"]}


@router.post("/leaves/{leave_id}/decision")
async def decide_leave(leave_id: str, b: LeaveDecisionBody, p=Depends(require_perm("attendance", "approve")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        lv = (
            await s.execute(
                text("SELECT l.*, u.org_id, u.department_id, u.team_id, u.manager_id FROM leave_intervals l JOIN users u ON u.id=l.user_id WHERE l.id=:id AND u.org_id=:o FOR UPDATE OF l"),
                {"id": leave_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not lv or lv["status"] != "pending":
            raise HTTPException(404, "pending leave request not found")
        if str(lv["user_id"]) == p.user.user_id:
            raise HTTPException(403, "self approval is not allowed")
        ctx = UserCtx(str(lv["user_id"]), str(lv["org_id"]), str(lv["department_id"]) if lv["department_id"] else None, str(lv["team_id"]) if lv["team_id"] else None, str(lv["manager_id"]) if lv["manager_id"] else None)
        try:
            require(p, "attendance", "approve", ctx)
        except Forbidden:
            raise HTTPException(404)
        st = "approved" if b.approve else "rejected"
        await s.execute(text("UPDATE leave_intervals SET status=:s, approved_by=:a WHERE id=:id"), {"s": st, "a": p.user.user_id, "id": leave_id})
        await _audit(s, p, f"leave.{st}", "leave_interval", leave_id, {"status": st})
    return {"id": leave_id, "status": st}


@router.get("/roles")
async def roles(p=Depends(require_perm("roles", "view")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "view")
    async with s.begin():
        rows = (
            await s.execute(
                text("""
                    SELECT r.id, r.key, r.name, r.description, r.version, r.status, r.is_system, r.is_super_admin,
                           count(DISTINCT ur.user_id) FILTER (WHERE ur.revoked_at IS NULL) AS assigned_users,
                           coalesce(jsonb_agg(DISTINCT jsonb_build_object('module',rp.module,'action',rp.action,'scope',rp.scope)) FILTER(WHERE rp.role_id IS NOT NULL),'[]') permissions
                    FROM roles r
                    LEFT JOIN role_permissions rp ON rp.role_id=r.id
                    LEFT JOIN user_roles ur ON ur.role_id=r.id AND ur.revoked_at IS NULL
                    WHERE r.org_id=:o
                    GROUP BY r.id
                    ORDER BY r.is_super_admin DESC, r.name, r.version DESC
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()
    return [dict(r) for r in rows]


@router.post("/roles", status_code=201)
async def create_role(b: RoleBody, p=Depends(require_perm("roles", "create")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "create")
    async with s.begin():
        await bl.enforce_feature(s, p.user.org_id, "custom_roles_enabled")
        try:
            r = (await s.execute(text("INSERT INTO roles(org_id,key,name,description) VALUES (:o,:k,:n,:d) RETURNING id,key,name,description,version,status"), {"o": p.user.org_id, "k": b.key.strip().lower(), "n": b.name.strip(), "d": b.description})).mappings().one()
        except IntegrityError:
            raise HTTPException(409, "Role key already exists")
        await _audit(s, p, "role.created", "role", r["id"], dict(r))
    return dict(r)


@router.patch("/roles/{role_id}")
async def update_role(role_id: str, b: RoleEditBody, p=Depends(require_perm("roles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "edit")
    async with s.begin():
        old = (await s.execute(text("SELECT * FROM roles WHERE id=:r AND org_id=:o FOR UPDATE"), {"r": role_id, "o": p.user.org_id})).mappings().first()
        if not old:
            raise HTTPException(404)
        r = (await s.execute(text("UPDATE roles SET name=COALESCE(:n,name), description=COALESCE(:d,description) WHERE id=:r RETURNING id,key,name,description,version,status"), {"n": b.name, "d": b.description, "r": role_id})).mappings().one()
        await _audit(s, p, "role.updated", "role", role_id, dict(r), before=dict(old))
    return dict(r)


@router.post("/roles/{role_id}/duplicate", status_code=201)
async def duplicate_role(role_id: str, p=Depends(require_perm("roles", "create")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "create")
    async with s.begin():
        old = (await s.execute(text("SELECT * FROM roles WHERE id=:r AND org_id=:o"), {"r": role_id, "o": p.user.org_id})).mappings().first()
        if not old:
            raise HTTPException(404)
        if old["is_super_admin"]:
            raise HTTPException(403, "the Super Admin role cannot be duplicated")
        r = (await s.execute(text("INSERT INTO roles(org_id,key,name,description) VALUES (:o,:k,:n,:d) RETURNING id"), {"o": p.user.org_id, "k": f"{old['key']}-copy-{uuid.uuid4().hex[:6]}", "n": old["name"] + " copy", "d": old["description"]})).scalar_one()
        await s.execute(text("INSERT INTO role_permissions(role_id,module,action,scope) SELECT :n,module,action,scope FROM role_permissions WHERE role_id=:o"), {"n": r, "o": role_id})
        await _audit(s, p, "role.duplicated", "role", r, {"source_role_id": role_id, "name": old["name"] + " copy"})
    return {"id": str(r), "name": old["name"] + " copy"}


@router.post("/roles/{role_id}/versions", status_code=201)
async def version_role(role_id: str, p=Depends(require_perm("roles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "edit")
    async with s.begin():
        old = (await s.execute(text("SELECT * FROM roles WHERE id=:r AND org_id=:o AND status='active' FOR UPDATE"), {"r": role_id, "o": p.user.org_id})).mappings().first()
        if not old:
            raise HTTPException(404)
        max_ver = (await s.execute(text("SELECT COALESCE(MAX(version), 0) FROM roles WHERE org_id=:o AND key=:k"), {"o": p.user.org_id, "k": old["key"]})).scalar_one()
        role = (await s.execute(text("INSERT INTO roles(org_id,key,version,name,description,is_system,is_super_admin) VALUES (:o,:k,:v,:n,:d,false,false) RETURNING id,version,status"), {"o": p.user.org_id, "k": old["key"], "v": int(max_ver) + 1, "n": old["name"], "d": old["description"]})).mappings().one()
        await s.execute(text("INSERT INTO role_permissions(role_id,module,action,scope) SELECT :n,module,action,scope FROM role_permissions WHERE role_id=:old"), {"n": role["id"], "old": role_id})
        await _audit(s, p, "role.version_created", "role", role["id"], {"version": role["version"], "source_role_id": role_id})
    return {"id": str(role["id"]), "version": role["version"], "status": role["status"]}


@router.post("/roles/{role_id}/deactivate")
async def deactivate_role(role_id: str, p=Depends(require_perm("roles", "delete")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "delete")
    async with s.begin():
        r = (await s.execute(text("UPDATE roles SET status='inactive' WHERE id=:r AND org_id=:o AND status='active' AND is_super_admin=false RETURNING id,status"), {"r": role_id, "o": p.user.org_id})).mappings().first()
        if r:
            await _audit(s, p, "role.deactivated", "role", r["id"], dict(r))
    if not r:
        raise HTTPException(409, "role not found or protected Super Admin role")
    return dict(r)


@router.get("/roles/{role_id}/preview")
async def preview_role(role_id: str, p=Depends(require_perm("roles", "view")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "view")
    async with s.begin():
        role = (await s.execute(text("SELECT id,key,name,description,version,status,is_super_admin FROM roles WHERE id=:r AND org_id=:o"), {"r": role_id, "o": p.user.org_id})).mappings().first()
        if not role:
            raise HTTPException(404)
        rows = (await s.execute(text("SELECT module,action,scope FROM role_permissions WHERE role_id=:r ORDER BY module,action,scope"), {"r": role_id})).mappings().all()
    return {"role": dict(role), "role_id": role_id, "permissions": [dict(x) for x in rows]}


@router.put("/roles/{role_id}/permissions")
async def set_permissions(role_id: str, body: list[PermissionBody], p=Depends(require_perm("roles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "edit")
    for perm in body:
        if perm.module not in MODULES or perm.action not in ACTIONS or perm.scope not in SCOPES:
            raise HTTPException(422, f"Invalid permission triple: {perm.module}.{perm.action}:{perm.scope}")
    async with s.begin():
        role = (await s.execute(text("SELECT id, is_super_admin FROM roles WHERE id=:r AND org_id=:o AND status='active' FOR UPDATE"), {"r": role_id, "o": p.user.org_id})).mappings().first()
        if not role:
            raise HTTPException(404, "role not found")
        if role["is_super_admin"]:
            raise HTTPException(403, "Super Admin permissions cannot be restricted")
        await s.execute(text("DELETE FROM role_permissions WHERE role_id=:r"), {"r": role_id})
        for perm in body:
            await s.execute(text("INSERT INTO role_permissions(role_id,module,action,scope) VALUES (:r,:m,:a,:s) ON CONFLICT DO NOTHING"), {"r": role_id, "m": perm.module, "a": perm.action, "s": perm.scope})
        await _audit(s, p, "role.permissions_changed", "role", role_id, [x.model_dump() for x in body])
    return {"ok": True, "permissions": body}


@router.get("/role-templates")
async def templates(p=Depends(require_perm("roles", "view")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "view")
    async with s.begin():
        rows = (
            await s.execute(
                text("""
                    SELECT t.id, t.key, t.name, v.id AS version_id, v.version, v.status, v.purpose,
                           v.weighting_mode, v.effective_from, v.published_at,
                           count(DISTINCT k.id) AS kra_count,
                           count(DISTINCT kp.id) AS kpi_count,
                           count(DISTINCT ra.user_id) FILTER (WHERE ra.effective_to IS NULL) AS assigned_count
                    FROM role_templates t
                    JOIN role_template_versions v ON v.template_id = t.id
                    LEFT JOIN kras k ON k.template_version_id = v.id
                    LEFT JOIN kpis kp ON kp.kra_id = k.id
                    LEFT JOIN role_assignments ra ON ra.template_version_id = v.id
                    WHERE t.org_id = :o
                    GROUP BY t.id, v.id
                    ORDER BY t.name, v.version DESC
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()
    return [dict(x) for x in rows]


@router.get("/role-templates/{version_id}")
async def get_template_version(version_id: str, p=Depends(require_perm("roles", "view")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "view")
    async with s.begin():
        v = (
            await s.execute(
                text("""
                    SELECT t.id AS template_id, t.key, t.name, v.id AS version_id, v.version, v.status,
                           v.purpose, v.responsibilities, v.competencies, v.weighting_mode, v.effective_from, v.published_at
                    FROM role_template_versions v
                    JOIN role_templates t ON t.id = v.template_id
                    WHERE v.id = :v AND t.org_id = :o
                """),
                {"v": version_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not v:
            raise HTTPException(404, "role template version not found")
        kras = (await s.execute(text("SELECT * FROM kras WHERE template_version_id = :v ORDER BY position, name"), {"v": version_id})).mappings().all()
        kra_list = []
        kra_weights = {}
        kpi_weights = {}
        for kr in kras:
            kpis = (await s.execute(text("SELECT * FROM kpis WHERE kra_id = :k ORDER BY name"), {"k": kr["id"]})).mappings().all()
            kra_dict = dict(kr)
            kra_dict["kpis"] = [dict(pi) for pi in kpis]
            kra_list.append(kra_dict)
            kra_weights[str(kr["id"])] = Decimal(kr["weight"])
            kpi_weights[str(kr["id"])] = {str(pi["id"]): Decimal(pi["weight"]) for pi in kpis}
        task_tpls = (await s.execute(text("SELECT * FROM task_templates WHERE template_version_id = :v ORDER BY title"), {"v": version_id})).mappings().all()
        assignments = (
            await s.execute(
                text("""
                    SELECT ra.id, ra.user_id, u.name AS user_name, u.email AS user_email, ra.effective_from, ra.effective_to
                    FROM role_assignments ra
                    JOIN users u ON u.id = ra.user_id
                    WHERE ra.template_version_id = :v
                    ORDER BY u.name
                """),
                {"v": version_id},
            )
        ).mappings().all()
    weight_errors = validate_weights(kra_weights, kpi_weights, mode=v["weighting_mode"]) if kra_list else ["Add at least one KRA and KPI"]
    return {
        "template": dict(v),
        "kras": kra_list,
        "task_templates": [dict(tt) for tt in task_tpls],
        "assignments": [dict(a) for a in assignments],
        "weight_errors": weight_errors,
    }


@router.post("/role-templates", status_code=201)
async def create_template(b: TemplateBody, p=Depends(require_perm("roles", "create")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "create")
    if b.weighting_mode not in ("sum_100", "custom"):
        raise HTTPException(422, "weighting_mode must be sum_100 or custom")
    async with s.begin():
        try:
            t = (await s.execute(text("INSERT INTO role_templates(org_id,key,name) VALUES (:o,:k,:n) RETURNING id"), {"o": p.user.org_id, "k": b.key.strip().lower(), "n": b.name.strip()})).scalar_one()
        except IntegrityError:
            raise HTTPException(409, "Role template key already exists")
        v = (
            await s.execute(
                text("INSERT INTO role_template_versions(template_id,version,purpose,responsibilities,competencies,weighting_mode,created_by) VALUES (:t,1,:p,CAST(:r AS jsonb),CAST(:c AS jsonb),:w,:u) RETURNING id,version,status"),
                {"t": t, "p": b.purpose, "r": json.dumps(b.responsibilities), "c": json.dumps(b.competencies), "w": b.weighting_mode, "u": p.user.user_id},
            )
        ).mappings().one()
        await _audit(s, p, "role_template.created", "role_template_version", v["id"], {"key": b.key, "name": b.name})
    return {"template_id": str(t), "version_id": str(v["id"]), **dict(v)}


@router.patch("/role-templates/{version_id}")
async def update_template_version(version_id: str, b: TemplateEditBody, p=Depends(require_perm("roles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "edit")
    if b.weighting_mode is not None and b.weighting_mode not in ("sum_100", "custom"):
        raise HTTPException(422, "invalid weighting_mode")
    async with s.begin():
        v = (
            await s.execute(
                text("SELECT v.*, t.id AS tpl_id, t.name AS tpl_name FROM role_template_versions v JOIN role_templates t ON t.id=v.template_id WHERE v.id=:v AND t.org_id=:o FOR UPDATE OF v"),
                {"v": version_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not v:
            raise HTTPException(404)
        if v["status"] != "draft":
            raise HTTPException(409, "Published template versions are immutable; create a new version to edit.")
        if b.name is not None:
            await s.execute(text("UPDATE role_templates SET name=:n WHERE id=:t"), {"n": b.name.strip(), "t": v["tpl_id"]})
        fields = b.model_fields_set
        await s.execute(
            text("""
                UPDATE role_template_versions SET
                  purpose = CASE WHEN :p_set THEN :p ELSE purpose END,
                  responsibilities = CASE WHEN :r_set THEN CAST(:r AS jsonb) ELSE responsibilities END,
                  competencies = CASE WHEN :c_set THEN CAST(:c AS jsonb) ELSE competencies END,
                  weighting_mode = COALESCE(:w, weighting_mode),
                  effective_from = CASE WHEN :ef_set THEN :ef ELSE effective_from END
                WHERE id = :v
            """),
            {
                "v": version_id,
                "p_set": "purpose" in fields,
                "p": b.purpose,
                "r_set": "responsibilities" in fields,
                "r": json.dumps(b.responsibilities or []),
                "c_set": "competencies" in fields,
                "c": json.dumps(b.competencies or []),
                "w": b.weighting_mode,
                "ef_set": "effective_from" in fields,
                "ef": b.effective_from,
            },
        )
    return {"id": version_id, "updated": True}


@router.post("/role-templates/{version_id}/kras", status_code=201)
async def add_kra(version_id: str, b: KraBody, p=Depends(require_perm("roles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "edit")
    async with s.begin():
        v = (await s.execute(text("SELECT v.id FROM role_template_versions v JOIN role_templates t ON t.id=v.template_id WHERE v.id=:v AND t.org_id=:o AND v.status='draft'"), {"v": version_id, "o": p.user.org_id})).scalar()
        if not v:
            raise HTTPException(404, "draft template version not found")
        r = (await s.execute(text("INSERT INTO kras(template_version_id,name,description,weight,position) VALUES (:v,:n,:d,:w,:p) RETURNING id,name,description,weight,position"), {"v": v, "n": b.name, "d": b.description, "w": b.weight, "p": b.position})).mappings().one()
    return dict(r)


@router.patch("/kras/{kra_id}")
async def edit_kra(kra_id: str, b: KraEditBody, p=Depends(require_perm("roles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "edit")
    async with s.begin():
        k = (await s.execute(text("SELECT k.id FROM kras k JOIN role_template_versions v ON v.id=k.template_version_id JOIN role_templates t ON t.id=v.template_id WHERE k.id=:k AND t.org_id=:o AND v.status='draft'"), {"k": kra_id, "o": p.user.org_id})).scalar()
        if not k:
            raise HTTPException(404, "draft KRA not found")
        r = (await s.execute(text("UPDATE kras SET name=COALESCE(:n,name),description=COALESCE(:d,description),weight=COALESCE(:w,weight),position=COALESCE(:p,position) WHERE id=:k RETURNING id,name,description,weight,position"), {"n": b.name, "d": b.description, "w": b.weight, "p": b.position, "k": kra_id})).mappings().one()
    return dict(r)


@router.delete("/kras/{kra_id}", status_code=204)
async def delete_kra(kra_id: str, p=Depends(require_perm("roles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "edit")
    async with s.begin():
        k = (await s.execute(text("SELECT k.id FROM kras k JOIN role_template_versions v ON v.id=k.template_version_id JOIN role_templates t ON t.id=v.template_id WHERE k.id=:k AND t.org_id=:o AND v.status='draft'"), {"k": kra_id, "o": p.user.org_id})).scalar()
        if not k:
            raise HTTPException(404, "draft KRA not found")
        await s.execute(text("DELETE FROM task_templates WHERE kra_id=:k"), {"k": kra_id})
        await s.execute(text("DELETE FROM kpis WHERE kra_id=:k"), {"k": kra_id})
        await s.execute(text("DELETE FROM kras WHERE id=:k"), {"k": kra_id})


@router.post("/role-templates/{version_id}/task-templates", status_code=201)
async def add_task_template(version_id: str, b: TaskTemplateBody, p=Depends(require_perm("roles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "edit")
    async with s.begin():
        version = (await s.execute(text("SELECT v.id FROM role_template_versions v JOIN role_templates t ON t.id=v.template_id WHERE v.id=:v AND v.status='draft' AND t.org_id=:o"), {"v": version_id, "o": p.user.org_id})).scalar()
        if not version:
            raise HTTPException(404)
        if b.kra_id and not (await s.execute(text("SELECT 1 FROM kras WHERE id=:k AND template_version_id=:v"), {"k": b.kra_id, "v": version_id})).scalar():
            raise HTTPException(404, "KRA must be from this version")
        if b.kpi_id and not (await s.execute(text("SELECT 1 FROM kpis k JOIN kras r ON r.id=k.kra_id WHERE k.id=:k AND r.template_version_id=:v"), {"k": b.kpi_id, "v": version_id})).scalar():
            raise HTTPException(404, "KPI must be from this version")
        r = (await s.execute(text("INSERT INTO task_templates(template_version_id,kra_id,kpi_id,title,description,recurrence) VALUES (:v,:k,:p,:t,:d,CAST(:r AS jsonb)) RETURNING id,title,description"), {"v": version_id, "k": b.kra_id, "p": b.kpi_id, "t": b.title, "d": b.description, "r": json.dumps(b.recurrence) if b.recurrence is not None else None})).mappings().one()
    return dict(r)


@router.delete("/task-templates/{tt_id}", status_code=204)
async def delete_task_template(tt_id: str, p=Depends(require_perm("roles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "edit")
    async with s.begin():
        found = (await s.execute(text("SELECT tt.id FROM task_templates tt JOIN role_template_versions v ON v.id=tt.template_version_id JOIN role_templates t ON t.id=v.template_id WHERE tt.id=:i AND t.org_id=:o AND v.status='draft'"), {"i": tt_id, "o": p.user.org_id})).scalar()
        if not found:
            raise HTTPException(404, "draft task template not found")
        await s.execute(text("DELETE FROM task_templates WHERE id=:i"), {"i": tt_id})


@router.post("/kras/{kra_id}/kpis", status_code=201)
async def add_kpi(kra_id: str, b: KpiBody, p=Depends(require_perm("roles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "edit")
    if b.phasing_curve not in ("linear", "back_loaded", "front_loaded"):
        raise HTTPException(422, "phasing_curve must be linear, back_loaded, or front_loaded")
    async with s.begin():
        v = (await s.execute(text("SELECT v.id FROM kras k JOIN role_template_versions v ON v.id=k.template_version_id JOIN role_templates t ON t.id=v.template_id WHERE k.id=:k AND t.org_id=:o AND v.status='draft'"), {"k": kra_id, "o": p.user.org_id})).scalar()
        if not v:
            raise HTTPException(404, "draft KRA not found")
        r = (
            await s.execute(
                text(
                    "INSERT INTO kpis(kra_id,name,description,metric_type,direction,unit,target,baseline,threshold_min,stretch,range_low,range_high,range_tolerance,cadence,aggregation,weight,cap_pct,zero_if_missing,phasing_curve,evidence_rule) "
                    "VALUES (:k,:n,:d,:mt,:di,:u,:tg,:ba,:th,:st,:lo,:hi,:tol,:ca,:ag,:w,:cap,:zero,:ph,CAST(:ev AS jsonb)) "
                    "RETURNING id,name,direction,metric_type,unit,target,weight,cadence,aggregation,phasing_curve"
                ),
                {
                    "k": kra_id,
                    "n": b.name,
                    "d": b.description,
                    "mt": b.metric_type,
                    "di": b.direction,
                    "u": b.unit,
                    "tg": b.target,
                    "ba": b.baseline,
                    "th": b.threshold_min,
                    "st": b.stretch,
                    "lo": b.range_low,
                    "hi": b.range_high,
                    "tol": b.range_tolerance,
                    "ca": b.cadence,
                    "ag": b.aggregation,
                    "w": b.weight,
                    "cap": b.cap_pct,
                    "zero": b.zero_if_missing,
                    "ph": b.phasing_curve,
                    "ev": json.dumps(b.evidence_rule),
                },
            )
        ).mappings().one()
    return dict(r)


@router.patch("/kpis/{kpi_id}")
async def edit_kpi(kpi_id: str, b: KpiEditBody, p=Depends(require_perm("roles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "edit")
    if b.phasing_curve is not None and b.phasing_curve not in ("linear", "back_loaded", "front_loaded"):
        raise HTTPException(422, "phasing_curve must be linear, back_loaded, or front_loaded")
    fields = b.model_fields_set
    async with s.begin():
        found = (await s.execute(text("SELECT k.id FROM kpis k JOIN kras kr ON kr.id=k.kra_id JOIN role_template_versions v ON v.id=kr.template_version_id JOIN role_templates t ON t.id=v.template_id WHERE k.id=:k AND t.org_id=:o AND v.status='draft'"), {"k": kpi_id, "o": p.user.org_id})).scalar()
        if not found:
            raise HTTPException(404, "draft KPI not found")
        r = (
            await s.execute(
                text("""
                    UPDATE kpis SET
                      name=COALESCE(:n,name),
                      description=CASE WHEN :d_set THEN :d ELSE description END,
                      metric_type=COALESCE(:mt,metric_type),
                      direction=COALESCE(:di,direction),
                      unit=CASE WHEN :u_set THEN :u ELSE unit END,
                      target=CASE WHEN :tg_set THEN :tg ELSE target END,
                      baseline=CASE WHEN :ba_set THEN :ba ELSE baseline END,
                      threshold_min=CASE WHEN :th_set THEN :th ELSE threshold_min END,
                      stretch=CASE WHEN :st_set THEN :st ELSE stretch END,
                      range_low=CASE WHEN :lo_set THEN :lo ELSE range_low END,
                      range_high=CASE WHEN :hi_set THEN :hi ELSE range_high END,
                      range_tolerance=CASE WHEN :tol_set THEN :tol ELSE range_tolerance END,
                      cadence=COALESCE(:ca,cadence),
                      aggregation=COALESCE(:ag,aggregation),
                      weight=COALESCE(:w,weight),
                      cap_pct=COALESCE(:cap,cap_pct),
                      zero_if_missing=COALESCE(:zero,zero_if_missing),
                      phasing_curve=COALESCE(:ph,phasing_curve),
                      evidence_rule=CASE WHEN :ev_set THEN CAST(:ev AS jsonb) ELSE evidence_rule END
                    WHERE id=:k
                    RETURNING id,name,direction,target,weight,phasing_curve
                """),
                {
                    "k": kpi_id,
                    "n": b.name,
                    "d_set": "description" in fields,
                    "d": b.description,
                    "mt": b.metric_type,
                    "di": b.direction,
                    "u_set": "unit" in fields,
                    "u": b.unit,
                    "tg_set": "target" in fields,
                    "tg": b.target,
                    "ba_set": "baseline" in fields,
                    "ba": b.baseline,
                    "th_set": "threshold_min" in fields,
                    "th": b.threshold_min,
                    "st_set": "stretch" in fields,
                    "st": b.stretch,
                    "lo_set": "range_low" in fields,
                    "lo": b.range_low,
                    "hi_set": "range_high" in fields,
                    "hi": b.range_high,
                    "tol_set": "range_tolerance" in fields,
                    "tol": b.range_tolerance,
                    "ca": b.cadence,
                    "ag": b.aggregation,
                    "w": b.weight,
                    "cap": b.cap_pct,
                    "zero": b.zero_if_missing,
                    "ph": b.phasing_curve,
                    "ev_set": "evidence_rule" in fields,
                    "ev": json.dumps(b.evidence_rule or {"required": False}),
                },
            )
        ).mappings().one()
    return dict(r)


@router.delete("/kpis/{kpi_id}", status_code=204)
async def delete_kpi(kpi_id: str, p=Depends(require_perm("roles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "edit")
    async with s.begin():
        found = (await s.execute(text("SELECT k.id FROM kpis k JOIN kras kr ON kr.id=k.kra_id JOIN role_template_versions v ON v.id=kr.template_version_id JOIN role_templates t ON t.id=v.template_id WHERE k.id=:k AND t.org_id=:o AND v.status='draft'"), {"k": kpi_id, "o": p.user.org_id})).scalar()
        if not found:
            raise HTTPException(404, "draft KPI not found")
        await s.execute(text("DELETE FROM task_templates WHERE kpi_id=:k"), {"k": kpi_id})
        await s.execute(text("DELETE FROM kpis WHERE id=:k"), {"k": kpi_id})


@router.post("/role-templates/{template_id}/versions", status_code=201)
async def new_template_version(template_id: str, p=Depends(require_perm("roles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "edit")
    async with s.begin():
        base = (await s.execute(text("SELECT v.* FROM role_template_versions v JOIN role_templates t ON t.id=v.template_id WHERE t.id=:t AND t.org_id=:o ORDER BY v.version DESC LIMIT 1 FOR UPDATE"), {"t": template_id, "o": p.user.org_id})).mappings().first()
        if not base:
            raise HTTPException(404)
        ver = int(base["version"]) + 1
        new = (
            await s.execute(
                text("INSERT INTO role_template_versions(template_id,version,purpose,responsibilities,competencies,weighting_mode,created_by) VALUES (:t,:v,:p,CAST(:r AS jsonb),CAST(:c AS jsonb),:w,:u) RETURNING id"),
                {"t": template_id, "v": ver, "p": base["purpose"], "r": json.dumps(base["responsibilities"]), "c": json.dumps(base["competencies"]), "w": base["weighting_mode"], "u": p.user.user_id},
            )
        ).scalar_one()
        kras = (await s.execute(text("SELECT * FROM kras WHERE template_version_id=:v"), {"v": base["id"]})).mappings().all()
        kra_map = {}
        kpi_map = {}
        for k in kras:
            kid = (await s.execute(text("INSERT INTO kras(template_version_id,name,description,weight,position) VALUES (:v,:n,:d,:w,:p) RETURNING id"), {"v": new, "n": k["name"], "d": k["description"], "w": k["weight"], "p": k["position"]})).scalar_one()
            kra_map[k["id"]] = kid
            for pi in (await s.execute(text("SELECT * FROM kpis WHERE kra_id=:k"), {"k": k["id"]})).mappings().all():
                cols = "metric_type,direction,unit,target,baseline,threshold_min,stretch,range_low,range_high,range_tolerance,cadence,aggregation,weight,cap_pct,zero_if_missing,phasing_curve,evidence_rule,owner_id"
                vals = [pi[c] for c in cols.split(",")]
                new_kpi = (
                    await s.execute(
                        text("INSERT INTO kpis(kra_id,name,description," + cols + ") VALUES (:k,:n,:d,:mt,:di,:u,:tg,:ba,:th,:st,:lo,:hi,:tol,:ca,:ag,:w,:cap,:zero,:ph,CAST(:ev AS jsonb),:owner) RETURNING id"),
                        dict(k=kid, n=pi["name"], d=pi["description"], mt=vals[0], di=vals[1], u=vals[2], tg=vals[3], ba=vals[4], th=vals[5], st=vals[6], lo=vals[7], hi=vals[8], tol=vals[9], ca=vals[10], ag=vals[11], w=vals[12], cap=vals[13], zero=vals[14], ph=vals[15] or "linear", ev=json.dumps(vals[16]), owner=vals[17]),
                    )
                ).scalar_one()
                kpi_map[pi["id"]] = new_kpi
        for tt in (await s.execute(text("SELECT * FROM task_templates WHERE template_version_id=:v"), {"v": base["id"]})).mappings().all():
            await s.execute(
                text("INSERT INTO task_templates(template_version_id,kra_id,kpi_id,title,description,recurrence) VALUES (:v,:kr,:kp,:t,:d,CAST(:r AS jsonb))"),
                {"v": new, "kr": kra_map.get(tt["kra_id"]), "kp": kpi_map.get(tt["kpi_id"]), "t": tt["title"], "d": tt["description"], "r": json.dumps(tt["recurrence"]) if tt["recurrence"] is not None else None},
            )
        await _audit(s, p, "role_template.version_created", "role_template_version", new, {"template_id": template_id, "version": ver})
    return {"id": str(new), "version_id": str(new), "version": ver, "status": "draft"}


@router.post("/role-templates/{template_id}/duplicate", status_code=201)
async def duplicate_template(template_id: str, p=Depends(require_perm("roles", "create")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "create")
    async with s.begin():
        src = (await s.execute(text("SELECT t.id,t.key,t.name,v.* FROM role_templates t JOIN role_template_versions v ON v.template_id=t.id WHERE t.id=:t AND t.org_id=:o ORDER BY v.version DESC LIMIT 1"), {"t": template_id, "o": p.user.org_id})).mappings().first()
        if not src:
            raise HTTPException(404)
        new_key = f"{src['key']}-copy-{uuid.uuid4().hex[:5]}"
        new_name = f"{src['name']} (Copy)"
        t = (await s.execute(text("INSERT INTO role_templates(org_id,key,name) VALUES (:o,:k,:n) RETURNING id"), {"o": p.user.org_id, "k": new_key, "n": new_name})).scalar_one()
        v = (await s.execute(text("INSERT INTO role_template_versions(template_id,version,purpose,responsibilities,competencies,weighting_mode,created_by) VALUES (:t,1,:p,CAST(:r AS jsonb),CAST(:c AS jsonb),:w,:u) RETURNING id"), {"t": t, "p": src["purpose"], "r": json.dumps(src["responsibilities"]), "c": json.dumps(src["competencies"]), "w": src["weighting_mode"], "u": p.user.user_id})).scalar_one()
        for k in (await s.execute(text("SELECT * FROM kras WHERE template_version_id=:v"), {"v": src["id"]})).mappings().all():
            kid = (await s.execute(text("INSERT INTO kras(template_version_id,name,description,weight,position) VALUES (:v,:n,:d,:w,:p) RETURNING id"), {"v": v, "n": k["name"], "d": k["description"], "w": k["weight"], "p": k["position"]})).scalar_one()
            for pi in (await s.execute(text("SELECT * FROM kpis WHERE kra_id=:k"), {"k": k["id"]})).mappings().all():
                cols = "metric_type,direction,unit,target,baseline,threshold_min,stretch,range_low,range_high,range_tolerance,cadence,aggregation,weight,cap_pct,zero_if_missing,phasing_curve,evidence_rule,owner_id"
                vals = [pi[c] for c in cols.split(",")]
                await s.execute(
                    text("INSERT INTO kpis(kra_id,name,description," + cols + ") VALUES (:k,:n,:d,:mt,:di,:u,:tg,:ba,:th,:st,:lo,:hi,:tol,:ca,:ag,:w,:cap,:zero,:ph,CAST(:ev AS jsonb),:owner)"),
                    dict(k=kid, n=pi["name"], d=pi["description"], mt=vals[0], di=vals[1], u=vals[2], tg=vals[3], ba=vals[4], th=vals[5], st=vals[6], lo=vals[7], hi=vals[8], tol=vals[9], ca=vals[10], ag=vals[11], w=vals[12], cap=vals[13], zero=vals[14], ph=vals[15] or "linear", ev=json.dumps(vals[16]), owner=vals[17]),
                )
        await _audit(s, p, "role_template.duplicated", "role_template", t, {"source_template_id": template_id, "name": new_name})
    return {"template_id": str(t), "version_id": str(v), "name": new_name}


@router.post("/role-templates/{version_id}/publish")
async def publish_template(version_id: str, p=Depends(require_perm("roles", "approve")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "roles", "approve")
    async with s.begin():
        ver = (await s.execute(text("SELECT v.id, v.template_id, v.weighting_mode, v.status FROM role_template_versions v JOIN role_templates t ON t.id=v.template_id WHERE v.id=:v AND t.org_id=:o FOR UPDATE OF v"), {"v": version_id, "o": p.user.org_id})).mappings().first()
        if not ver:
            raise HTTPException(404, "template version not found")
        if ver["status"] != "draft":
            raise HTTPException(409, "version is not a draft")
        rows = (await s.execute(text("SELECT k.id kra_id,k.weight,pi.id kpi_id,pi.weight kpi_weight FROM kras k LEFT JOIN kpis pi ON pi.kra_id=k.id WHERE k.template_version_id=:v"), {"v": version_id})).mappings().all()
        if not rows:
            raise HTTPException(422, "template requires at least one KRA and KPI")
        kra = {}
        kpis = {}
        for x in rows:
            kra[str(x["kra_id"])] = Decimal(x["weight"])
            kpis.setdefault(str(x["kra_id"]), {})
        for x in rows:
            if x["kpi_id"]:
                kpis[str(x["kra_id"])][str(x["kpi_id"])] = Decimal(x["kpi_weight"])
        errors = validate_weights(kra, kpis, mode=ver["weighting_mode"])
        if errors:
            raise HTTPException(422, errors)
        await s.execute(text("UPDATE role_template_versions SET status='superseded' WHERE template_id=:t AND status='published' AND id<>:v"), {"t": ver["template_id"], "v": version_id})
        r = (await s.execute(text("UPDATE role_template_versions SET status='published',published_by=:u,published_at=clock_timestamp(),effective_from=COALESCE(effective_from,current_date) WHERE id=:v AND status='draft' RETURNING id,version,status,effective_from"), {"u": p.user.user_id, "v": version_id})).mappings().one()
        await _audit(s, p, "role_template.published", "role_template_version", version_id, dict(r))
    return dict(r)


@router.get("/exceptions")
async def exception_center(p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    """Scoped admin/manager exception center aggregating stale sessions, corrections, overdue/unreviewed tasks, escalations, and unassigned active people."""
    async with s.begin():
        people = (await s.execute(text("SELECT id,name,email,role_title,org_id,department_id,team_id,manager_id FROM users WHERE org_id=:o AND status='active'"), {"o": p.user.org_id})).mappings().all()
        allowed_att_ids = []
        allowed_task_ids = []
        allowed_org_ids = []
        for u in people:
            ctx = UserCtx(str(u["id"]), str(u["org_id"]), str(u["department_id"]) if u["department_id"] else None, str(u["team_id"]) if u["team_id"] else None, str(u["manager_id"]) if u["manager_id"] else None)
            if allows(p, "attendance", "view", ctx):
                allowed_att_ids.append(str(u["id"]))
            if allows(p, "tasks", "view", ctx):
                allowed_task_ids.append(str(u["id"]))
            if allows(p, "org", "view", ctx):
                allowed_org_ids.append(str(u["id"]))

        stale_attendance = []
        if allowed_att_ids:
            stale_attendance = [
                dict(r)
                for r in (
                    await s.execute(
                        text("""
                            SELECT ad.user_id, u.name AS user_name, ad.workday, ad.status, ad.net_seconds, ad.exception_flags
                            FROM attendance_days ad
                            JOIN users u ON u.id = ad.user_id
                            WHERE ad.user_id = ANY(CAST(:ids AS uuid[]))
                              AND (ad.status = 'needs_review' OR ad.exception_flags <> '[]'::jsonb)
                            ORDER BY ad.workday DESC LIMIT 50
                        """),
                        {"ids": allowed_att_ids},
                    )
                ).mappings().all()
            ]

        pending_corrections = []
        if allows(p, "attendance", "approve"):
            corr_rows = (
                await s.execute(
                    text("""
                        SELECT c.id, c.user_id, u.name AS user_name, c.workday, c.proposed_delta_work_seconds, c.reason, c.requested_at,
                               u.org_id, u.department_id, u.team_id, u.manager_id
                        FROM attendance_corrections c
                        JOIN users u ON u.id = c.user_id
                        WHERE u.org_id = :o AND c.status = 'pending'
                        ORDER BY c.requested_at ASC LIMIT 50
                    """),
                    {"o": p.user.org_id},
                )
            ).mappings().all()
            for r in corr_rows:
                ctx = UserCtx(str(r["user_id"]), str(r["org_id"]), str(r["department_id"]) if r["department_id"] else None, str(r["team_id"]) if r["team_id"] else None, str(r["manager_id"]) if r["manager_id"] else None)
                if allows(p, "attendance", "approve", ctx):
                    pending_corrections.append({k: v for k, v in dict(r).items() if k not in ("org_id", "department_id", "team_id", "manager_id")})

        overdue_tasks = []
        unreviewed_tasks = []
        if allowed_task_ids:
            overdue_tasks = [
                dict(r)
                for r in (
                    await s.execute(
                        text("""
                            SELECT t.id, t.title, t.priority, t.due_at, t.status, u.name AS owner_name
                            FROM tasks t
                            LEFT JOIN users u ON u.id = t.primary_owner_id
                            WHERE t.org_id = :o AND t.archived_at IS NULL
                              AND t.primary_owner_id = ANY(CAST(:ids AS uuid[]))
                              AND t.due_at < clock_timestamp()
                              AND t.status NOT IN ('accepted_completed','cancelled')
                            ORDER BY t.due_at ASC LIMIT 50
                        """),
                        {"o": p.user.org_id, "ids": allowed_task_ids},
                    )
                ).mappings().all()
            ]
            unreviewed_tasks = [
                dict(r)
                for r in (
                    await s.execute(
                        text("""
                            SELECT t.id, t.title, t.due_at, u.name AS owner_name, rev.name AS reviewer_name
                            FROM tasks t
                            LEFT JOIN users u ON u.id = t.primary_owner_id
                            LEFT JOIN users rev ON rev.id = t.reviewer_id
                            WHERE t.org_id = :o AND t.archived_at IS NULL
                              AND t.status = 'submitted_for_review'
                              AND (t.primary_owner_id = ANY(CAST(:ids AS uuid[])) OR t.reviewer_id = :me)
                            ORDER BY t.created_at ASC LIMIT 50
                        """),
                        {"o": p.user.org_id, "ids": allowed_task_ids, "me": p.user.user_id},
                    )
                ).mappings().all()
            ]

        escalations = []
        if allowed_task_ids:
            escalations = [
                dict(r)
                for r in (
                    await s.execute(
                        text("""
                            SELECT be.id, be.task_id, t.title AS task_title, be.category, be.description,
                                   rb.name AS raised_by_name, dep.name AS dependency_owner_name, be.created_at
                            FROM blocker_escalations be
                            LEFT JOIN tasks t ON t.id = be.task_id
                            JOIN users rb ON rb.id = be.raised_by
                            LEFT JOIN users dep ON dep.id = be.dependency_owner_id
                            WHERE rb.org_id = :o AND be.resolved_at IS NULL
                              AND (be.raised_by = ANY(CAST(:ids AS uuid[])) OR be.dependency_owner_id = :me)
                            ORDER BY be.created_at DESC LIMIT 50
                        """),
                        {"o": p.user.org_id, "ids": allowed_task_ids, "me": p.user.user_id},
                    )
                ).mappings().all()
            ]

        unassigned_people = []
        if "org_wide" in p.grants.get(("org", "view"), frozenset()):
            unassigned_people = [
                dict(r)
                for r in (
                    await s.execute(
                        text("""
                            SELECT u.id, u.name, u.email, u.role_title,
                                   (u.manager_id IS NULL) AS missing_manager,
                                   NOT EXISTS (SELECT 1 FROM role_assignments ra WHERE ra.user_id = u.id AND ra.effective_to IS NULL) AS missing_role_template,
                                   NOT EXISTS (SELECT 1 FROM user_roles ur WHERE ur.user_id = u.id AND ur.revoked_at IS NULL) AS missing_access_role
                            FROM users u
                            WHERE u.org_id = :o AND u.status = 'active'
                              AND (
                                NOT EXISTS (SELECT 1 FROM role_assignments ra WHERE ra.user_id = u.id AND ra.effective_to IS NULL)
                                OR NOT EXISTS (SELECT 1 FROM user_roles ur WHERE ur.user_id = u.id AND ur.revoked_at IS NULL)
                              )
                            ORDER BY u.name
                        """),
                        {"o": p.user.org_id},
                    )
                ).mappings().all()
            ]

    return {
        "stale_attendance": stale_attendance,
        "pending_corrections": pending_corrections,
        "overdue_tasks": overdue_tasks,
        "unreviewed_tasks": unreviewed_tasks,
        "escalations": escalations,
        "unassigned_people": unassigned_people,
    }
