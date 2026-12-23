"""Team Collaboration Hub API: Projects, Real-time Chat (with Admin identity), Milestones & Planning, Shared Files, and Idea Lab."""
from __future__ import annotations

import json
import re
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from app.services.audit import audit
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_principal, get_session
from app.api.files import BLOCKED_EXTENSIONS, MAX_UPLOAD_BYTES, s3_internal_client
from app.domain.rbac import Principal
from app.realtime import publish_org_event
from app.services import billing as bl
from app.storage import get_bytes, put_bytes
from app.services.projects import seed_project_starter
from app.services.github_sync import parse_github_repo as _parse_github_repo, sync_project_github as _sync_project_github

router = APIRouter(prefix="/collab", tags=["collaboration"])


class ProjectCreateBody(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    description: str | None = Field(None, max_length=3000)
    status: str = Field("active", pattern="^(planning|active|at_risk|completed|archived)$")
    cycle_id: str | None = None
    team_id: str | None = None
    lead_id: str | None = None
    due_date: date | None = None
    github_repo_url: str | None = Field(None, max_length=400)
    process_status: str = Field("working", pattern="^(working|paused|stopped)$")


class ProjectPatchBody(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=180)
    description: str | None = Field(None, max_length=3000)
    status: str | None = Field(None, pattern="^(planning|active|at_risk|completed|archived)$")
    progress_pct: int | None = Field(None, ge=0, le=100)
    due_date: date | None = None
    github_repo_url: str | None = Field(None, max_length=400)
    process_status: str | None = Field(None, pattern="^(working|paused|stopped)$")


class GitRecordBody(BaseModel):
    event_type: str = Field(..., pattern="^(commit|push|pull_request)$")
    title: str = Field(min_length=2, max_length=300)
    branch: str = Field("main", max_length=120)
    sha: str | None = Field(None, max_length=64)
    html_url: str | None = Field(None, max_length=400)
    state: str | None = Field(None, max_length=40)
    commits_count: int = Field(1, ge=1, le=200)
    additions: int = Field(0, ge=0, le=100000)
    deletions: int = Field(0, ge=0, le=100000)


class MessageBody(BaseModel):
    channel: str = Field("general", pattern="^(general|planning|decisions|files)$")
    body: str = Field(min_length=1, max_length=6000)
    attachments: list[dict[str, Any]] = []
    reply_to_id: str | None = None
    is_pinned: bool = False


class MilestoneCreateBody(BaseModel):
    title: str = Field(min_length=2, max_length=220)
    description: str | None = Field(None, max_length=2000)
    phase: str = Field("plan", pattern="^(plan|build|review|launch)$")
    status: str = Field("todo", pattern="^(todo|in_progress|done|blocked)$")
    owner_id: str | None = None
    due_date: date | None = None


class MilestonePatchBody(BaseModel):
    title: str | None = Field(None, min_length=2, max_length=220)
    description: str | None = Field(None, max_length=2000)
    phase: str | None = Field(None, pattern="^(plan|build|review|launch)$")
    status: str | None = Field(None, pattern="^(todo|in_progress|done|blocked)$")
    owner_id: str | None = None
    due_date: date | None = None


class IdeaCreateBody(BaseModel):
    title: str = Field(min_length=2, max_length=220)
    description: str | None = Field(None, max_length=3000)
    category: str = Field("feature", pattern="^(feature|workflow|design|optimization)$")


class IdeaPatchBody(BaseModel):
    status: str = Field(..., pattern="^(proposed|discussing|approved|in_build|parked)$")


async def _recompute_project_progress(s: AsyncSession, project_id: str) -> int:
    ms = (
        await s.execute(
            text("SELECT count(*) AS total, count(*) FILTER (WHERE status='done') AS done_cnt FROM collab_milestones WHERE project_id=:p"),
            {"p": project_id},
        )
    ).mappings().one()
    tk = (
        await s.execute(
            text("""SELECT count(*) AS total, count(*) FILTER (WHERE t.status='accepted_completed') AS done_cnt
                    FROM collab_project_tasks pt JOIN tasks t ON t.id = pt.task_id
                    WHERE pt.project_id=:p AND t.archived_at IS NULL"""),
            {"p": project_id},
        )
    ).mappings().one()
    total_units = int(ms["total"] or 0) + int(tk["total"] or 0)
    done_units = int(ms["done_cnt"] or 0) + int(tk["done_cnt"] or 0)
    if total_units > 0:
        pct = round((done_units / total_units) * 100)
        await s.execute(
            text("UPDATE collab_projects SET progress_pct=:pct, updated_at=clock_timestamp() WHERE id=:p"),
            {"pct": pct, "p": project_id},
        )
        return pct
    cur = (await s.execute(text("SELECT progress_pct FROM collab_projects WHERE id=:p"), {"p": project_id})).scalar()
    return int(cur or 0)


async def _ensure_project(s: AsyncSession, org_id: str, project_id: str) -> dict[str, Any]:
    row = (
        await s.execute(
            text("SELECT * FROM collab_projects WHERE id=:p AND org_id=:o"),
            {"p": project_id, "o": org_id},
        )
    ).mappings().first()
    if not row:
        raise HTTPException(404, "Collaboration project not found.")
    return dict(row)


async def _seed_default_project_if_empty(s: AsyncSession, p: Principal) -> None:
    from app.config import is_production
    if is_production():          # never auto-create demo content for real customer workspaces
        return
    cnt = (await s.execute(text("SELECT count(*) FROM collab_projects WHERE org_id=:o AND status <> 'archived'"), {"o": p.user.org_id})).scalar_one()
    if cnt > 0:
        return
    admin_uid = (
        await s.execute(
            text("""SELECT u.id FROM users u
                    LEFT JOIN user_roles ur ON ur.user_id = u.id AND ur.revoked_at IS NULL
                    LEFT JOIN roles r ON r.id = ur.role_id AND r.is_super_admin = true
                    WHERE u.org_id=:o AND u.status='active'
                    ORDER BY (r.id IS NOT NULL) DESC, u.created_at ASC LIMIT 1"""),
            {"o": p.user.org_id},
        )
    ).scalar() or p.user.user_id

    proj = (
        await s.execute(
            text("""INSERT INTO collab_projects(org_id, name, description, status, progress_pct, lead_id, created_by)
                    VALUES (:o, 'QEVN Delivery & Ops Workspace', 'Shared live room for admins, developers, and interns to align on sprint plans, share specs, track tasks, and discuss new product ideas.', 'active', 33, :lead, :cb)
                    RETURNING id"""),
            {"o": p.user.org_id, "lead": admin_uid, "cb": admin_uid},
        )
    ).scalar_one()

    for idx, (title, desc, phase, status) in enumerate([
        ("Sprint Planning & Architecture Alignment", "Confirm core API contracts, review timelines, and clarify acceptance criteria.", "plan", "done"),
        ("Core Module Execution & Evidence Reviews", "Deliver assigned tasks with verifiable links, checklists, and QA feedback.", "build", "in_progress"),
        ("Release Readiness & Team Retrospective", "Review deliverables, close sprint KPIs, and capture follow-up ideas.", "launch", "todo"),
    ]):
        await s.execute(
            text("""INSERT INTO collab_milestones(project_id, org_id, title, description, phase, status, owner_id, position, created_by)
                    VALUES (:p, :o, :t, :d, :ph, :st, :ow, :pos, :cb)"""),
            {"p": proj, "o": p.user.org_id, "t": title, "d": desc, "ph": phase, "st": status, "ow": admin_uid, "pos": idx, "cb": admin_uid},
        )

    await s.execute(
        text("""INSERT INTO collab_messages(project_id, org_id, author_id, channel, body, is_pinned)
                VALUES (:p, :o, :a, 'general', 'Welcome to the live Team Collaboration Hub. Use Chat to coordinate updates, Plan to track milestones, Files to share deliverables, and Idea Lab to pitch improvements.', true)"""),
        {"p": proj, "o": p.user.org_id, "a": admin_uid},
    )
    await s.execute(
        text("""INSERT INTO collab_ideas(project_id, org_id, author_id, title, description, category, status)
                VALUES (:p, :o, :a, 'Automate weekly sprint demo summary', 'Generate a clean Friday recap linking shipped tasks, milestone status, and key KPIs.', 'workflow', 'discussing')"""),
        {"p": proj, "o": p.user.org_id, "a": admin_uid},
    )


_MESSAGE_SELECT = """
    SELECT cm.*, u.name AS author_name, u.email AS author_email,
           u.employment_type AS author_employment_type, u.role_title AS author_role_title,
           u.avatar_url AS author_avatar_url,
           EXISTS (
             SELECT 1 FROM user_roles ur JOIN roles r ON r.id = ur.role_id
             WHERE ur.user_id = u.id AND ur.revoked_at IS NULL AND r.status = 'active' AND r.is_super_admin = true
           ) AS author_is_admin,
           left(rp.body, 160) AS reply_body, rpu.name AS reply_author_name
    FROM collab_messages cm
    JOIN users u ON u.id = cm.author_id
    LEFT JOIN collab_messages rp ON rp.id = cm.reply_to_id
    LEFT JOIN users rpu ON rpu.id = rp.author_id
"""

_MENTION_RE = re.compile(r"@\[[^\]]{0,120}\]\(([0-9a-fA-F-]{36})\)")
_TASK_RE = re.compile(r"#\[[^\]]{0,200}\]\(([0-9a-fA-F-]{36})\)")
_INLINE_SIGS = {
    "image/png": lambda d: d[:8] == b"\x89PNG\r\n\x1a\n",
    "image/jpeg": lambda d: d[:3] == b"\xff\xd8\xff",
    "image/gif": lambda d: d[:4] == b"GIF8",
    "image/webp": lambda d: d[:4] == b"RIFF" and d[8:12] == b"WEBP",
    "application/pdf": lambda d: d.lstrip()[:5] == b"%PDF-",
}


def _inline_ok(ctype: str, data: bytes) -> bool:
    """Inline only allow-listed types whose bytes really match the declared type (the declared type is client-supplied)."""
    check = _INLINE_SIGS.get((ctype or "").split(";")[0].strip().lower())
    return bool(check and check(data))


def _parse_mentions(body: str) -> tuple[set[str], set[str]]:
    return {m.lower() for m in _MENTION_RE.findall(body)}, {m.lower() for m in _TASK_RE.findall(body)}


@router.get("/projects")
async def list_projects(p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        await _seed_default_project_if_empty(s, p)
        rows = (
            await s.execute(
                text("""
                    SELECT cp.*,
                           lead.name AS lead_name,
                           tm.name AS team_name,
                           gc.name AS cycle_name,
                           (SELECT count(*) FROM collab_milestones m WHERE m.project_id = cp.id) AS milestone_total,
                           (SELECT count(*) FROM collab_milestones m WHERE m.project_id = cp.id AND m.status = 'done') AS milestone_done,
                           (SELECT count(*) FROM collab_messages cm WHERE cm.project_id = cp.id) AS message_count,
                           (SELECT count(*) FROM collab_files cf WHERE cf.project_id = cp.id) AS file_count,
                           (SELECT count(*) FROM collab_ideas ci WHERE ci.project_id = cp.id) AS idea_count,
                           (SELECT count(*) FROM collab_project_tasks pt JOIN tasks tk ON tk.id = pt.task_id WHERE pt.project_id = cp.id AND tk.archived_at IS NULL) AS task_total,
                           (SELECT count(*) FROM collab_project_tasks pt JOIN tasks tk ON tk.id = pt.task_id WHERE pt.project_id = cp.id AND tk.archived_at IS NULL AND tk.status = 'accepted_completed') AS task_done,
                           (SELECT count(*) FROM project_git_activities ga WHERE ga.project_id = cp.id AND ga.event_type = 'commit') AS commit_count,
                           (SELECT count(*) FROM project_git_activities ga WHERE ga.project_id = cp.id AND ga.event_type = 'push') AS push_count,
                           (SELECT count(*) FROM project_git_activities ga WHERE ga.project_id = cp.id AND ga.event_type = 'pull_request') AS pr_count
                    FROM collab_projects cp
                    LEFT JOIN users lead ON lead.id = cp.lead_id
                    LEFT JOIN teams tm ON tm.id = cp.team_id
                    LEFT JOIN goal_cycles gc ON gc.id = cp.cycle_id
                    WHERE cp.org_id = :o AND cp.status <> 'archived'
                    ORDER BY cp.updated_at DESC, cp.created_at DESC
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()
    return [dict(r) for r in rows]


@router.post("/projects", status_code=201)
async def create_project(b: ProjectCreateBody, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    gh_owner, gh_repo, gh_url = _parse_github_repo(b.github_repo_url)
    sync_out = None
    async with s.begin():
        row = (
            await s.execute(
                text("""INSERT INTO collab_projects(
                            org_id, name, description, status, cycle_id, team_id, lead_id, due_date,
                            github_repo_url, github_owner, github_repo, process_status, created_by
                        )
                        VALUES (:o, :n, :d, :st, :cid, :tid, :lid, :dd, :gurl, :gown, :grepo, :pst, :cb)
                        RETURNING *"""),
                {
                    "o": p.user.org_id,
                    "n": b.name.strip(),
                    "d": b.description.strip() if b.description else None,
                    "st": b.status,
                    "cid": b.cycle_id or None,
                    "tid": b.team_id or None,
                    "lid": b.lead_id or p.user.user_id,
                    "dd": b.due_date,
                    "gurl": gh_url,
                    "gown": gh_owner,
                    "grepo": gh_repo,
                    "pst": b.process_status,
                    "cb": p.user.user_id,
                },
            )
        ).mappings().one()
        await seed_project_starter(s, p.user.org_id, str(row["id"]), p.user.user_id)
        if gh_owner and gh_repo:
            await bl.enforce_repos(s, p.user.org_id, 1)
            sync_out = await _sync_project_github(s, p.user.org_id, str(row["id"]), gh_owner, gh_repo, user_id=p.user.user_id)
            row = (await s.execute(text("SELECT * FROM collab_projects WHERE id=:id"), {"id": row["id"]})).mappings().one()
    await publish_org_event(p.user.org_id, "collab.project", {"project_id": str(row["id"]), "name": row["name"]})
    return {**dict(row), "sync": sync_out}


@router.patch("/projects/{project_id}")
async def update_project(project_id: str, b: ProjectPatchBody, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    fields = b.model_fields_set
    gh_owner, gh_repo, gh_url = _parse_github_repo(b.github_repo_url) if "github_repo_url" in fields else (None, None, None)
    sync_out = None
    async with s.begin():
        existing = await _ensure_project(s, p.user.org_id, project_id)
        if gh_owner and gh_repo and not (existing.get("github_owner") and existing.get("github_repo")):
            await bl.enforce_repos(s, p.user.org_id, 1)
        row = (
            await s.execute(
                text("""UPDATE collab_projects
                           SET name = COALESCE(:n, name),
                               description = COALESCE(:d, description),
                               status = COALESCE(:st, status),
                               progress_pct = COALESCE(:pct, progress_pct),
                               due_date = COALESCE(:dd, due_date),
                               process_status = COALESCE(:pst, process_status),
                               github_repo_url = CASE WHEN :gh_set THEN :gurl ELSE github_repo_url END,
                               github_owner = CASE WHEN :gh_set THEN :gown ELSE github_owner END,
                               github_repo = CASE WHEN :gh_set THEN :grepo ELSE github_repo END,
                               updated_at = clock_timestamp()
                         WHERE id = :p AND org_id = :o
                         RETURNING *"""),
                {
                    "p": project_id,
                    "o": p.user.org_id,
                    "n": b.name.strip() if b.name else None,
                    "d": b.description.strip() if b.description is not None else None,
                    "st": b.status,
                    "pct": b.progress_pct,
                    "dd": b.due_date,
                    "pst": b.process_status,
                    "gh_set": "github_repo_url" in fields,
                    "gurl": gh_url,
                    "gown": gh_owner,
                    "grepo": gh_repo,
                },
            )
        ).mappings().one()
        if gh_owner and gh_repo:
            sync_out = await _sync_project_github(s, p.user.org_id, project_id, gh_owner, gh_repo, user_id=p.user.user_id)
            row = (await s.execute(text("SELECT * FROM collab_projects WHERE id=:id"), {"id": project_id})).mappings().one()
    await publish_org_event(p.user.org_id, "collab.project", {"project_id": project_id, "process_status": row["process_status"]})
    return {**dict(row), "sync": sync_out}


@router.post("/projects/{project_id}/github/sync")
async def sync_project_github_endpoint(project_id: str, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        proj = await _ensure_project(s, p.user.org_id, project_id)
        if not proj.get("github_owner") or not proj.get("github_repo"):
            raise HTTPException(422, "Attach a public GitHub repository URL to this project first.")
        out = await _sync_project_github(s, p.user.org_id, project_id, proj["github_owner"], proj["github_repo"], user_id=p.user.user_id)
    await publish_org_event(p.user.org_id, "collab.git", {"project_id": project_id, "synced": out.get("synced", 0)})
    return out


@router.post("/projects/{project_id}/github/record", status_code=201)
async def record_project_git_activity(project_id: str, b: GitRecordBody, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        proj = await _ensure_project(s, p.user.org_id, project_id)
        actor = (await s.execute(text("SELECT name, github_username FROM users WHERE id=:u"), {"u": p.user.user_id})).mappings().one()
        ext_id = f"manual-{uuid.uuid4().hex[:12]}"
        sha = (b.sha or uuid.uuid4().hex[:7]).strip()
        default_url = f"{proj['github_repo_url']}/commit/{sha}" if proj.get("github_repo_url") and b.event_type == "commit" else proj.get("github_repo_url")
        row = (
            await s.execute(
                text("""INSERT INTO project_git_activities(
                            project_id, org_id, event_type, external_id, sha, title, author_login, author_name,
                            user_id, branch, html_url, state, commits_count, additions, deletions, occurred_at
                        )
                        VALUES (:p, :o, :et, :eid, :sha, :ttl, :al, :an, :u, :br, :url, :st, :cnt, :addn, :deln, clock_timestamp())
                        RETURNING *"""),
                {
                    "p": project_id,
                    "o": p.user.org_id,
                    "et": b.event_type,
                    "eid": ext_id,
                    "sha": sha,
                    "ttl": b.title.strip(),
                    "al": actor["github_username"] or actor["name"],
                    "an": actor["name"],
                    "u": p.user.user_id,
                    "br": b.branch.strip() or "main",
                    "url": b.html_url or default_url,
                    "st": b.state or ("pushed" if b.event_type == "push" else "open" if b.event_type == "pull_request" else "committed"),
                    "cnt": b.commits_count,
                    "addn": b.additions,
                    "deln": b.deletions,
                },
            )
        ).mappings().one()
        await s.execute(text("UPDATE collab_projects SET updated_at = clock_timestamp() WHERE id = :p"), {"p": project_id})
    await publish_org_event(p.user.org_id, "collab.git", {"project_id": project_id, "event_type": b.event_type, "title": b.title.strip()})
    return dict(row)


@router.get("/projects/{project_id}/workspace")
async def project_workspace(project_id: str, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        proj = (
            await s.execute(
                text("""
                    SELECT cp.*, lead.name AS lead_name, tm.name AS team_name, gc.name AS cycle_name
                    FROM collab_projects cp
                    LEFT JOIN users lead ON lead.id = cp.lead_id
                    LEFT JOIN teams tm ON tm.id = cp.team_id
                    LEFT JOIN goal_cycles gc ON gc.id = cp.cycle_id
                    WHERE cp.id = :p AND cp.org_id = :o
                """),
                {"p": project_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not proj:
            raise HTTPException(404, "Collaboration project not found.")

        members = (
            await s.execute(
                text("""
                    SELECT u.id, u.name, u.email, u.employment_type, u.role_title, u.avatar_url,
                           u.last_login_at,
                           coalesce(bool_or(r.is_super_admin), false) AS is_admin,
                           coalesce(array_agg(DISTINCT r.name) FILTER (WHERE r.id IS NOT NULL), '{}') AS roles,
                           osg.kind AS open_kind, osg.break_type AS open_break_type, osg.start_reason AS open_break_reason,
                           ad.status AS day_status, ad.net_seconds
                    FROM users u
                    LEFT JOIN user_roles ur ON ur.user_id = u.id AND ur.revoked_at IS NULL
                      AND ur.effective_from <= now() AND (ur.effective_to IS NULL OR ur.effective_to > now())
                    LEFT JOIN roles r ON r.id = ur.role_id AND r.status = 'active'
                    LEFT JOIN attendance_segments osg ON osg.user_id = u.id AND osg.ended_at IS NULL
                    LEFT JOIN attendance_days ad ON ad.user_id = u.id AND ad.workday = (now() AT TIME ZONE COALESCE((SELECT ap_.timezone FROM attendance_policies ap_ WHERE ap_.org_id = u.org_id AND ap_.group_key = 'default'), u.timezone, 'UTC'))::date
                    WHERE u.org_id = :o AND u.status = 'active'
                    GROUP BY u.id, osg.kind, osg.break_type, osg.start_reason, ad.status, ad.net_seconds
                    ORDER BY is_admin DESC, u.name ASC
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()

        messages = list(reversed((await s.execute(text(_MESSAGE_SELECT + " WHERE cm.project_id = :p AND cm.org_id = :o ORDER BY cm.created_at DESC LIMIT 250"),
                                  {"p": project_id, "o": p.user.org_id})).mappings().all()))

        milestones = (
            await s.execute(
                text("""
                    SELECT m.*, ow.name AS owner_name, ow.employment_type AS owner_employment_type,
                           cb.name AS created_by_name
                    FROM collab_milestones m
                    LEFT JOIN users ow ON ow.id = m.owner_id
                    LEFT JOIN users cb ON cb.id = m.created_by
                    WHERE m.project_id = :p AND m.org_id = :o
                    ORDER BY m.position ASC, m.created_at ASC
                """),
                {"p": project_id, "o": p.user.org_id},
            )
        ).mappings().all()

        linked_tasks = (
            await s.execute(
                text("""
                    SELECT t.id, t.title, t.status, t.priority, t.due_at, t.primary_owner_id,
                           po.name AS owner_name, po.employment_type AS owner_employment_type,
                           (t.due_at < clock_timestamp() AND t.status NOT IN ('accepted_completed','cancelled')) AS overdue
                    FROM collab_project_tasks pt
                    JOIN tasks t ON t.id = pt.task_id
                    LEFT JOIN users po ON po.id = t.primary_owner_id
                    WHERE pt.project_id = :p AND t.org_id = :o AND t.archived_at IS NULL
                    ORDER BY t.created_at DESC
                """),
                {"p": project_id, "o": p.user.org_id},
            )
        ).mappings().all()

        available_tasks = (
            await s.execute(
                text("""
                    SELECT t.id, t.title, t.status, t.priority, po.name AS owner_name
                    FROM tasks t
                    LEFT JOIN users po ON po.id = t.primary_owner_id
                    WHERE t.org_id = :o AND t.archived_at IS NULL
                      AND NOT EXISTS (SELECT 1 FROM collab_project_tasks pt WHERE pt.project_id = :p AND pt.task_id = t.id)
                    ORDER BY t.created_at DESC
                    LIMIT 60
                """),
                {"p": project_id, "o": p.user.org_id},
            )
        ).mappings().all()

        files = (
            await s.execute(
                text("""
                    SELECT cf.*, u.name AS uploader_name, u.employment_type AS uploader_employment_type
                    FROM collab_files cf
                    JOIN users u ON u.id = cf.uploader_id
                    WHERE cf.project_id = :p AND cf.org_id = :o
                    ORDER BY cf.created_at DESC
                """),
                {"p": project_id, "o": p.user.org_id},
            )
        ).mappings().all()

        ideas = (
            await s.execute(
                text("""
                    SELECT ci.*, u.name AS author_name, u.employment_type AS author_employment_type,
                           EXISTS (
                             SELECT 1 FROM user_roles ur JOIN roles r ON r.id = ur.role_id
                             WHERE ur.user_id = u.id AND ur.revoked_at IS NULL AND r.status = 'active' AND r.is_super_admin = true
                           ) AS author_is_admin,
                           (SELECT count(*) FROM collab_idea_votes v WHERE v.idea_id = ci.id) AS vote_count,
                           EXISTS (SELECT 1 FROM collab_idea_votes v WHERE v.idea_id = ci.id AND v.user_id = :u) AS voted_by_me
                    FROM collab_ideas ci
                    JOIN users u ON u.id = ci.author_id
                    WHERE ci.project_id = :p AND ci.org_id = :o
                    ORDER BY vote_count DESC, ci.created_at DESC
                """),
                {"p": project_id, "o": p.user.org_id, "u": p.user.user_id},
            )
        ).mappings().all()

        git_rows = (
            await s.execute(
                text("""
                    SELECT ga.*, u.name AS linked_user_name
                    FROM project_git_activities ga
                    LEFT JOIN users u ON u.id = ga.user_id
                    WHERE ga.project_id = :p AND ga.org_id = :o
                    ORDER BY ga.occurred_at DESC
                    LIMIT 80
                """),
                {"p": project_id, "o": p.user.org_id},
            )
        ).mappings().all()

    # Build 7-day analytical series + contributor distribution for GitHub activity chart
    today_utc = datetime.now(timezone.utc).date()
    series_map = {}
    for offset in range(6, -1, -1):
        d = today_utc - timedelta(days=offset)
        series_map[d] = {"day": d.isoformat(), "label": "Today" if offset == 0 else d.strftime("%a"), "commits": 0, "pushes": 0, "pulls": 0, "total": 0}
    contrib_counts: dict[str, dict[str, Any]] = {}
    for ga in git_rows:
        occ_d = ga["occurred_at"].astimezone(timezone.utc).date() if ga["occurred_at"] else today_utc
        if occ_d in series_map:
            et = ga["event_type"]
            cnt = int(ga["commits_count"] or 1) if et == "push" else 1
            if et == "commit":
                series_map[occ_d]["commits"] += 1
            elif et == "push":
                series_map[occ_d]["pushes"] += cnt
            elif et == "pull_request":
                series_map[occ_d]["pulls"] += 1
            series_map[occ_d]["total"] += 1
        cname = ga.get("linked_user_name") or ga.get("author_name") or ga.get("author_login") or "Contributor"
        c_entry = contrib_counts.setdefault(cname, {"name": cname, "commits": 0, "pushes": 0, "pulls": 0, "total": 0})
        if ga["event_type"] == "commit":
            c_entry["commits"] += 1
        elif ga["event_type"] == "push":
            c_entry["pushes"] += 1
        elif ga["event_type"] == "pull_request":
            c_entry["pulls"] += 1
        c_entry["total"] += 1

    git_analytics = {
        "counts": {
            "commits": sum(1 for r in git_rows if r["event_type"] == "commit"),
            "pushes": sum(1 for r in git_rows if r["event_type"] == "push"),
            "pulls": sum(1 for r in git_rows if r["event_type"] == "pull_request"),
            "total": len(git_rows),
        },
        "series": list(series_map.values()),
        "contributors": sorted(contrib_counts.values(), key=lambda x: x["total"], reverse=True)[:6],
    }

    return {
        "project": dict(proj),
        "members": [
            {
                **dict(m),
                "roles": list(m["roles"] or []),
                "attendance_status": (
                    "working"
                    if m["open_kind"] == "work"
                    else "on_break"
                    if m["open_kind"] == "break"
                    else (m["day_status"] or "not_started")
                ),
            }
            for m in members
        ],
        "messages": [dict(m) for m in messages],
        "milestones": [dict(m) for m in milestones],
        "linked_tasks": [dict(t) for t in linked_tasks],
        "available_tasks": [dict(t) for t in available_tasks],
        "files": [dict(f) for f in files],
        "ideas": [dict(i) for i in ideas],
        "git_activities": [dict(g) for g in git_rows],
        "git_analytics": git_analytics,
    }


@router.get("/projects/{project_id}/messages")
async def list_messages(project_id: str, channel: str | None = Query(None, pattern="^(general|planning|decisions|files)$"), q: str | None = Query(None, max_length=200),
                        before: datetime | None = None, after: datetime | None = None, limit: int = Query(50, ge=1, le=200),
                        p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    """Search / load-older / poll-newer. Returns chronological (oldest→newest) rows plus `has_more` for older pages."""
    like = f"%{q.strip().replace(chr(92), chr(92) * 2).replace('%', chr(92) + '%').replace('_', chr(92) + '_')}%" if q and q.strip() else None
    async with s.begin():
        await _ensure_project(s, p.user.org_id, project_id)
        rows = (await s.execute(text(_MESSAGE_SELECT + """
            WHERE cm.project_id = :p AND cm.org_id = :o
              AND (CAST(:ch AS text) IS NULL OR cm.channel = CAST(:ch AS text))
              AND (CAST(:q AS text) IS NULL OR cm.body ILIKE CAST(:q AS text) OR u.name ILIKE CAST(:q AS text))
              AND (CAST(:bf AS timestamptz) IS NULL OR cm.created_at < CAST(:bf AS timestamptz))
              AND (CAST(:af AS timestamptz) IS NULL OR cm.created_at > CAST(:af AS timestamptz))
            ORDER BY cm.created_at """ + ("ASC" if after else "DESC") + " LIMIT :lim"),
            {"p": project_id, "o": p.user.org_id, "ch": channel, "q": like, "bf": before, "af": after, "lim": limit + 1})).mappings().all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    if not after:
        rows = list(reversed(rows))
    return {"items": [dict(r) for r in rows], "has_more": has_more and not after}


@router.post("/projects/{project_id}/messages", status_code=201)
async def send_message(project_id: str, b: MessageBody, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        proj = await _ensure_project(s, p.user.org_id, project_id)
        row = (
            await s.execute(
                text("""INSERT INTO collab_messages(project_id, org_id, author_id, channel, body, attachments, reply_to_id, is_pinned)
                        VALUES (:p, :o, :a, :ch, :bd, CAST(:att AS jsonb), :rep, :pin)
                        RETURNING *"""),
                {
                    "p": project_id,
                    "o": p.user.org_id,
                    "a": p.user.user_id,
                    "ch": b.channel,
                    "bd": b.body.strip(),
                    "att": json.dumps(b.attachments or []),
                    "rep": b.reply_to_id or None,
                    "pin": b.is_pinned,
                },
            )
        ).mappings().one()
        await s.execute(text("UPDATE collab_projects SET updated_at = clock_timestamp() WHERE id = :p"), {"p": project_id})
        await audit(s, p.user.org_id, p.user.user_id, "collab.message_posted", "collab_message", row["id"], {"project_id": project_id, "channel": b.channel, "pinned": bool(b.is_pinned), "length": len(b.body)})
        author_name = (await s.execute(text("SELECT name FROM users WHERE id = :u"), {"u": p.user.user_id})).scalar() or "Teammate"
        if b.channel in ("decisions", "general") and ("@all" in b.body.lower() or b.is_pinned):
            teammates = (await s.execute(text("SELECT id FROM users WHERE org_id=:o AND status='active' AND id<>:u"), {"o": p.user.org_id, "u": p.user.user_id})).scalars().all()
            payload = json.dumps({
                "project_id": project_id,
                "project_name": proj["name"],
                "title": f"{author_name} in {proj['name']}",
                "message": b.body.strip()[:160],
            })
            for tid in teammates:
                await s.execute(
                    text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:r,'collab.announcement',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                    {"r": tid, "k": f"collab:msg:{row['id']}:{tid}", "p": payload},
                )
        mentioned_ids, task_ids = _parse_mentions(b.body)
        mentioned: list[dict[str, Any]] = []
        if mentioned_ids:
            mentioned = [dict(x) for x in (await s.execute(text("SELECT id::text AS id, name FROM users WHERE org_id=:o AND status='active' AND id::text = ANY(CAST(:ids AS text[]))"),
                                                           {"o": p.user.org_id, "ids": list(mentioned_ids)})).mappings().all()]
            note = json.dumps({"project_id": project_id, "project_name": proj["name"], "channel": b.channel, "message_id": str(row["id"]),
                               "title": f"{author_name} mentioned you in {proj['name']}", "message": b.body.strip()[:160]})
            for m in mentioned:
                if m["id"] == p.user.user_id:
                    continue
                await s.execute(text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:r,'collab.mention',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                                {"r": m["id"], "k": f"collab:mention:{row['id']}:{m['id']}", "p": note})
        tasks_ref = [dict(x) for x in (await s.execute(text("SELECT id::text AS id, title FROM tasks WHERE org_id=:o AND id::text = ANY(CAST(:ids AS text[]))"), {"o": p.user.org_id, "ids": list(task_ids)})).mappings().all()] if task_ids else []
        projects_ref = [dict(x) for x in (await s.execute(text("SELECT id::text AS id, name FROM collab_projects WHERE org_id=:o AND id::text = ANY(CAST(:ids AS text[]))"), {"o": p.user.org_id, "ids": list(task_ids)})).mappings().all()] if task_ids else []
    await publish_org_event(
        p.user.org_id,
        "collab.message",
        {"project_id": project_id, "message_id": str(row["id"]), "channel": b.channel, "author_name": author_name},
    )
    for m in mentioned:
        if m["id"] != p.user.user_id:
            await publish_org_event(p.user.org_id, "notification.created", {"event": "collab.mention", "user_id": m["id"], "project_id": project_id, "author_name": author_name})
    result = dict(row)
    result["mentions"] = {"users": mentioned, "tasks": tasks_ref, "projects": projects_ref}
    if "@qevn" in b.body.lower():
        # The bot's answer is RBAC-scoped to the asker, so it is returned only to them (and saved to their private thread) —
        # never broadcast into the shared channel where other members could read data they are not entitled to.
        from app.api.assistant import ask_and_store
        result["assistant"] = await ask_and_store(s, p, b.body.strip(), project_id)
    return result


@router.patch("/messages/{message_id}/pin")
async def toggle_pin_message(message_id: str, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        row = (
            await s.execute(
                text("UPDATE collab_messages SET is_pinned = NOT is_pinned WHERE id=:m AND org_id=:o RETURNING *"),
                {"m": message_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not row:
            raise HTTPException(404, "Message not found.")
        await audit(s, p.user.org_id, p.user.user_id, "collab.message_pin_toggled", "collab_message", message_id, {"pinned": row["is_pinned"]})
    await publish_org_event(p.user.org_id, "collab.message", {"project_id": str(row["project_id"]), "message_id": message_id})
    return dict(row)


@router.post("/projects/{project_id}/milestones", status_code=201)
async def add_milestone(project_id: str, b: MilestoneCreateBody, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        await _ensure_project(s, p.user.org_id, project_id)
        pos = (await s.execute(text("SELECT coalesce(max(position), -1) + 1 FROM collab_milestones WHERE project_id=:p"), {"p": project_id})).scalar_one()
        row = (
            await s.execute(
                text("""INSERT INTO collab_milestones(project_id, org_id, title, description, phase, status, owner_id, due_date, position, created_by)
                        VALUES (:p, :o, :t, :d, :ph, :st, :ow, :dd, :pos, :cb)
                        RETURNING *"""),
                {
                    "p": project_id,
                    "o": p.user.org_id,
                    "t": b.title.strip(),
                    "d": b.description.strip() if b.description else None,
                    "ph": b.phase,
                    "st": b.status,
                    "ow": b.owner_id or None,
                    "dd": b.due_date,
                    "pos": pos,
                    "cb": p.user.user_id,
                },
            )
        ).mappings().one()
        pct = await _recompute_project_progress(s, project_id)
    await publish_org_event(p.user.org_id, "collab.milestone", {"project_id": project_id, "progress_pct": pct})
    return {**dict(row), "project_progress_pct": pct}


@router.patch("/milestones/{milestone_id}")
async def update_milestone(milestone_id: str, b: MilestonePatchBody, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        cur = (await s.execute(text("SELECT * FROM collab_milestones WHERE id=:m AND org_id=:o"), {"m": milestone_id, "o": p.user.org_id})).mappings().first()
        if not cur:
            raise HTTPException(404, "Milestone not found.")
        row = (
            await s.execute(
                text("""UPDATE collab_milestones
                           SET title = COALESCE(:t, title),
                               description = COALESCE(:d, description),
                               phase = COALESCE(:ph, phase),
                               status = COALESCE(:st, status),
                               owner_id = COALESCE(:ow, owner_id),
                               due_date = COALESCE(:dd, due_date),
                               updated_at = clock_timestamp()
                         WHERE id = :m AND org_id = :o
                         RETURNING *"""),
                {
                    "m": milestone_id,
                    "o": p.user.org_id,
                    "t": b.title.strip() if b.title else None,
                    "d": b.description.strip() if b.description is not None else None,
                    "ph": b.phase,
                    "st": b.status,
                    "ow": b.owner_id or None,
                    "dd": b.due_date,
                },
            )
        ).mappings().one()
        pct = await _recompute_project_progress(s, str(cur["project_id"]))
    await publish_org_event(p.user.org_id, "collab.milestone", {"project_id": str(cur["project_id"]), "progress_pct": pct})
    return {**dict(row), "project_progress_pct": pct}


@router.post("/projects/{project_id}/tasks/{task_id}", status_code=201)
async def link_task_to_project(project_id: str, task_id: str, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        await _ensure_project(s, p.user.org_id, project_id)
        t = (await s.execute(text("SELECT id FROM tasks WHERE id=:t AND org_id=:o AND archived_at IS NULL"), {"t": task_id, "o": p.user.org_id})).scalar()
        if not t:
            raise HTTPException(404, "Task not found.")
        await s.execute(
            text("INSERT INTO collab_project_tasks(project_id, task_id, added_by) VALUES (:p, :t, :u) ON CONFLICT DO NOTHING"),
            {"p": project_id, "t": task_id, "u": p.user.user_id},
        )
        pct = await _recompute_project_progress(s, project_id)
    await publish_org_event(p.user.org_id, "collab.project", {"project_id": project_id, "progress_pct": pct})
    return {"ok": True, "progress_pct": pct}


@router.delete("/projects/{project_id}/tasks/{task_id}", status_code=204)
async def unlink_task_from_project(project_id: str, task_id: str, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        await _ensure_project(s, p.user.org_id, project_id)
        await s.execute(text("DELETE FROM collab_project_tasks WHERE project_id=:p AND task_id=:t"), {"p": project_id, "t": task_id})
        pct = await _recompute_project_progress(s, project_id)
    await publish_org_event(p.user.org_id, "collab.project", {"project_id": project_id, "progress_pct": pct})


@router.post("/projects/{project_id}/ideas", status_code=201)
async def create_idea(project_id: str, b: IdeaCreateBody, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        await _ensure_project(s, p.user.org_id, project_id)
        row = (
            await s.execute(
                text("""INSERT INTO collab_ideas(project_id, org_id, author_id, title, description, category)
                        VALUES (:p, :o, :a, :t, :d, :c) RETURNING *"""),
                {
                    "p": project_id,
                    "o": p.user.org_id,
                    "a": p.user.user_id,
                    "t": b.title.strip(),
                    "d": b.description.strip() if b.description else None,
                    "c": b.category,
                },
            )
        ).mappings().one()
        await s.execute(
            text("INSERT INTO collab_idea_votes(idea_id, user_id) VALUES (:i, :u) ON CONFLICT DO NOTHING"),
            {"i": row["id"], "u": p.user.user_id},
        )
    await publish_org_event(p.user.org_id, "collab.idea", {"project_id": project_id, "idea_id": str(row["id"])})
    return dict(row)


@router.patch("/ideas/{idea_id}")
async def update_idea_status(idea_id: str, b: IdeaPatchBody, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        row = (
            await s.execute(
                text("UPDATE collab_ideas SET status=:st, updated_at=clock_timestamp() WHERE id=:i AND org_id=:o RETURNING *"),
                {"i": idea_id, "o": p.user.org_id, "st": b.status},
            )
        ).mappings().first()
        if not row:
            raise HTTPException(404, "Idea not found.")
    await publish_org_event(p.user.org_id, "collab.idea", {"project_id": str(row["project_id"]), "idea_id": idea_id})
    return dict(row)


@router.post("/ideas/{idea_id}/vote")
async def toggle_idea_vote(idea_id: str, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        idea = (await s.execute(text("SELECT id, project_id FROM collab_ideas WHERE id=:i AND org_id=:o"), {"i": idea_id, "o": p.user.org_id})).mappings().first()
        if not idea:
            raise HTTPException(404, "Idea not found.")
        deleted = (await s.execute(text("DELETE FROM collab_idea_votes WHERE idea_id=:i AND user_id=:u RETURNING idea_id"), {"i": idea_id, "u": p.user.user_id})).scalar()
        voted = False
        if not deleted:
            await s.execute(text("INSERT INTO collab_idea_votes(idea_id, user_id) VALUES (:i, :u)"), {"i": idea_id, "u": p.user.user_id})
            voted = True
        votes = (await s.execute(text("SELECT count(*) FROM collab_idea_votes WHERE idea_id=:i"), {"i": idea_id})).scalar_one()
    await publish_org_event(p.user.org_id, "collab.idea", {"project_id": str(idea["project_id"]), "idea_id": idea_id, "vote_count": int(votes)})
    return {"voted_by_me": voted, "vote_count": int(votes)}


@router.post("/ideas/{idea_id}/promote")
async def promote_idea_to_milestone(idea_id: str, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        idea = (await s.execute(text("SELECT * FROM collab_ideas WHERE id=:i AND org_id=:o"), {"i": idea_id, "o": p.user.org_id})).mappings().first()
        if not idea:
            raise HTTPException(404, "Idea not found.")
        pos = (await s.execute(text("SELECT coalesce(max(position), -1) + 1 FROM collab_milestones WHERE project_id=:p"), {"p": idea["project_id"]})).scalar_one()
        ms = (
            await s.execute(
                text("""INSERT INTO collab_milestones(project_id, org_id, title, description, phase, status, owner_id, position, created_by)
                        VALUES (:p, :o, :t, :d, 'plan', 'todo', :ow, :pos, :cb) RETURNING *"""),
                {
                    "p": idea["project_id"],
                    "o": p.user.org_id,
                    "t": idea["title"],
                    "d": idea["description"],
                    "ow": idea["author_id"],
                    "pos": pos,
                    "cb": p.user.user_id,
                },
            )
        ).mappings().one()
        await s.execute(text("UPDATE collab_ideas SET status='in_build', updated_at=clock_timestamp() WHERE id=:i"), {"i": idea_id})
        pct = await _recompute_project_progress(s, str(idea["project_id"]))
    await publish_org_event(p.user.org_id, "collab.milestone", {"project_id": str(idea["project_id"]), "progress_pct": pct})
    await publish_org_event(p.user.org_id, "collab.idea", {"project_id": str(idea["project_id"]), "idea_id": idea_id})
    return {"milestone": dict(ms), "project_progress_pct": pct}


@router.post("/projects/{project_id}/files/upload", status_code=201)
async def upload_project_file(
    project_id: str,
    file: UploadFile = File(...),
    note: str | None = Form(None),
    share_in_chat: bool = Form(True),
    channel: str = Form("general"),
    p: Principal = Depends(get_principal),
    s: AsyncSession = Depends(get_session),
):
    filename = (file.filename or "attachment").replace("/", "_").replace("\\", "_").strip()
    lower = filename.lower()
    if any(lower.endswith(ext) for ext in BLOCKED_EXTENSIONS):
        raise HTTPException(422, "Executable file types cannot be uploaded.")
    raw = await file.read()
    if not raw:
        raise HTTPException(422, "File is empty.")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File exceeds the 25 MB limit.")
    ctype = file.content_type or "application/octet-stream"
    safe_channel = channel if channel in ("general", "planning", "decisions", "files") else "general"

    async with s.begin():                       # plan quota is checked BEFORE bytes reach object storage
        await _ensure_project(s, p.user.org_id, project_id)
        await bl.enforce_storage(s, p.user.org_id, len(raw))
    storage_key = f"collab/{p.user.org_id}/{project_id}/{uuid.uuid4()}-{filename}"
    try:
        put_bytes(storage_key, raw, ctype)
    except Exception as exc:
        raise HTTPException(503, "Object storage is temporarily unavailable.") from exc

    async with s.begin():
        await _ensure_project(s, p.user.org_id, project_id)
        f_row = (
            await s.execute(
                text("""INSERT INTO collab_files(project_id, org_id, uploader_id, filename, content_type, size_bytes, storage_key, note)
                        VALUES (:p, :o, :u, :fn, :ct, :sz, :sk, :nt) RETURNING *"""),
                {
                    "p": project_id,
                    "o": p.user.org_id,
                    "u": p.user.user_id,
                    "fn": filename,
                    "ct": ctype,
                    "sz": len(raw),
                    "sk": storage_key,
                    "nt": note.strip() if note and note.strip() else None,
                },
            )
        ).mappings().one()
        if share_in_chat:
            att = [{"file_id": str(f_row["id"]), "filename": filename, "content_type": ctype, "size_bytes": len(raw)}]
            msg_body = note.strip() if note and note.strip() else f"Shared file: {filename}"
            await s.execute(
                text("""INSERT INTO collab_messages(project_id, org_id, author_id, channel, body, attachments)
                        VALUES (:p, :o, :u, :ch, :bd, CAST(:att AS jsonb))"""),
                {"p": project_id, "o": p.user.org_id, "u": p.user.user_id, "ch": safe_channel, "bd": msg_body, "att": json.dumps(att)},
            )
        await s.execute(text("UPDATE collab_projects SET updated_at = clock_timestamp() WHERE id = :p"), {"p": project_id})
        await audit(s, p.user.org_id, p.user.user_id, "collab.file_uploaded", "collab_file", f_row["id"], {"project_id": project_id, "filename": filename, "size_bytes": len(raw), "content_type": ctype})

    await publish_org_event(p.user.org_id, "collab.file", {"project_id": project_id, "file_id": str(f_row["id"]), "filename": filename})
    if share_in_chat:
        await publish_org_event(p.user.org_id, "collab.message", {"project_id": project_id, "channel": safe_channel})
    return dict(f_row)


@router.get("/files/{file_id}/download")
async def download_project_file(file_id: str, inline: int = Query(0, ge=0, le=1), p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    """Org-scoped file stream (S3 or STORAGE_DIR). `?inline=1` renders allow-listed image/PDF types whose bytes match their declared type."""
    async with s.begin():
        f_row = (
            await s.execute(
                text("SELECT cf.*, cp.status AS project_status FROM collab_files cf JOIN collab_projects cp ON cp.id = cf.project_id AND cp.org_id = cf.org_id WHERE cf.id=:i AND cf.org_id=:o"),
                {"i": file_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not f_row:
            raise HTTPException(404, "Shared file not found.")
        await audit(s, p.user.org_id, p.user.user_id, "collab.file_downloaded", "collab_file", file_id, {"filename": f_row["filename"], "inline": bool(inline)})
    try:
        data = get_bytes(f_row["storage_key"])
    except Exception as exc:
        raise HTTPException(503, "Unable to retrieve file from storage.") from exc
    ctype = (f_row["content_type"] or "application/octet-stream").split(";")[0].strip().lower()
    safe_name = str(f_row["filename"]).replace('"', "").replace("\r", "").replace("\n", "")
    can_inline = bool(inline) and _inline_ok(ctype, data)
    headers = {"Content-Disposition": f'{"inline" if can_inline else "attachment"}; filename="{safe_name}"', "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"}
    return Response(content=data, media_type=ctype if can_inline else "application/octet-stream" if ctype in ("text/html", "image/svg+xml") else (f_row["content_type"] or "application/octet-stream"), headers=headers)
