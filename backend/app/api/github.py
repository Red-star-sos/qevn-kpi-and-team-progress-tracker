"""Dedicated GitHub repository connection, real-time webhook ingestion, live sync, and role-scoped analytics."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_principal, get_session, require_admin
from app.config import app_base_url
from app.domain.rbac import Principal
from app.realtime import publish_org_event
from app.services import billing as bl
from app.services.projects import seed_project_starter
from app.services.github_sync import (
    fetch_github_sync_sync,
    is_admin_principal,
    parse_github_repo,
    record_webhook_payload,
    register_repo_webhook,
    resolve_github_token,
    sync_project_github,
    verify_webhook_signature,
)

router = APIRouter(prefix="/github", tags=["github"])


class ConnectRepoBody(BaseModel):
    github_repo_url: str = Field(..., min_length=3, max_length=400)
    project_id: str | None = None
    name: str | None = Field(None, min_length=2, max_length=180)
    description: str | None = Field(None, max_length=3000)
    process_status: str = Field("working", pattern="^(working|paused|stopped)$")
    webhook_secret: str | None = Field(None, max_length=200)


def _day_buckets(days: int) -> list[Any]:
    today = datetime.now(timezone.utc).date()
    return [today - timedelta(days=offset) for offset in range(days - 1, -1, -1)]


def _build_series(rows: list[dict[str, Any]], days: int) -> list[dict[str, Any]]:
    dates = _day_buckets(days)
    today = dates[-1]
    series_map = {
        d: {
            "day": d.isoformat(),
            "label": "Today" if d == today else d.strftime("%b %d" if days > 7 else "%a"),
            "commits": 0,
            "pushes": 0,
            "pulls": 0,
            "intern_events": 0,
            "additions": 0,
            "deletions": 0,
            "total": 0,
        }
        for d in dates
    }
    for r in rows:
        occ = r.get("occurred_at")
        occ_d = occ.astimezone(timezone.utc).date() if occ else today
        bucket = series_map.get(occ_d)
        if not bucket:
            continue
        et = r["event_type"]
        if et == "commit":
            bucket["commits"] += 1
        elif et == "push":
            bucket["pushes"] += 1
        elif et == "pull_request":
            bucket["pulls"] += 1
        if r.get("employment_type") == "intern":
            bucket["intern_events"] += 1
        bucket["additions"] += int(r.get("additions") or 0)
        bucket["deletions"] += int(r.get("deletions") or 0)
        bucket["total"] += 1
    return list(series_map.values())



class PreviewRepoBody(BaseModel):
    repo_url: str = Field(..., min_length=3, max_length=400)


@router.post("/preview-repo")
async def preview_repo(b: PreviewRepoBody, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    """Validate a GitHub repository and return a live preview before connecting.
    Returns 404/422 with an actionable error if the repo is unreachable — NEVER creates a collab_projects row."""
    owner, repo, canonical_url = parse_github_repo(b.repo_url)
    if not owner or not repo:
        raise HTTPException(422, "Provide a valid GitHub repository URL or owner/repo (e.g. owner/repo).")

    async with s.begin():
        token = await resolve_github_token(s, p.user.org_id, p.user.user_id)
        already_linked = bool((await s.execute(
            text("SELECT 1 FROM collab_projects WHERE org_id=:o AND github_owner=:gown AND github_repo=:grepo AND status <> 'archived'"),
            {"o": p.user.org_id, "gown": owner, "grepo": repo},
        )).scalar())

    try:
        import asyncio as _asyncio
        raw = await _asyncio.to_thread(fetch_github_sync_sync, owner, repo, token)
    except Exception as exc:
        msg = str(exc)
        if "403" in msg or "rate limit" in msg.lower():
            raise HTTPException(422, f"GitHub API rate limit hit or private repository requires OAuth. Connect your GitHub account first.")
        if "404" in msg or "Not Found" in msg:
            raise HTTPException(404, f"Repository '{owner}/{repo}' not found on GitHub. Check the URL or OAuth permissions for private repos.")
        raise HTTPException(422, f"Could not reach GitHub: {msg[:200]}")

    repo_info = raw.get("repo_info") or {}
    commits_raw = raw.get("commits") or []
    pulls_raw = raw.get("pulls") or []
    commit_details = raw.get("commit_details") or {}
    languages_raw = raw.get("languages") or {}
    contributors_raw = raw.get("contributors") or []
    rate_limit_remaining = raw.get("rate_limit_remaining")

    recent_commits = []
    for c in commits_raw[:10]:
        sha = str(c.get("sha") or "")[:7]
        detail = commit_details.get(str(c.get("sha") or "")) or {}
        recent_commits.append({
            "sha": sha,
            "message": ((c.get("commit") or {}).get("message") or "")[:120],
            "author": ((c.get("commit") or {}).get("author") or {}).get("name") or "",
            "date": ((c.get("commit") or {}).get("author") or {}).get("date") or "",
            "additions": detail.get("additions", 0),
            "deletions": detail.get("deletions", 0),
            "files_changed": detail.get("files_changed", 0),
        })

    recent_prs = []
    for pr in pulls_raw[:10]:
        recent_prs.append({
            "number": pr.get("number"),
            "title": (pr.get("title") or "")[:120],
            "state": pr.get("state") or "",
            "user": (pr.get("user") or {}).get("login") or "",
            "created_at": pr.get("created_at") or "",
            "merged_at": pr.get("merged_at"),
        })

    return {
        "full_name": repo_info.get("full_name") or f"{owner}/{repo}",
        "description": repo_info.get("description") or "",
        "default_branch": repo_info.get("default_branch") or "main",
        "visibility": "private" if repo_info.get("private") else "public",
        "stars": repo_info.get("stargazers_count", 0),
        "forks": repo_info.get("forks_count", 0),
        "open_issues": repo_info.get("open_issues_count", 0),
        "languages": languages_raw if isinstance(languages_raw, dict) else {},
        "recent_commits": recent_commits,
        "recent_prs": recent_prs,
        "contributors": [{"login": c.get("login") or "", "contributions": c.get("contributions", 0)} for c in contributors_raw[:10]],
        "rate_limit_remaining": rate_limit_remaining,
        "already_linked": already_linked,
        "canonical_url": canonical_url,
    }


@router.post("/connect-repo", status_code=201)
async def connect_github_repo(b: ConnectRepoBody, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    """Real route to connect a GitHub repository to a workspace project, persist metadata, and sync changes live."""
    owner, repo, canonical_url = parse_github_repo(b.github_repo_url)
    if not owner or not repo or not canonical_url:
        raise HTTPException(422, "Provide a valid GitHub repository URL or owner/repo.")

    async with s.begin():
        existing_row = None
        if b.project_id:
            existing_row = (await s.execute(text("SELECT id, github_owner FROM collab_projects WHERE id = :p AND org_id = :o"),
                                            {"p": b.project_id, "o": p.user.org_id})).mappings().first()
        if not existing_row or not existing_row["github_owner"]:      # re-connecting an already-connected project is free
            await bl.enforce_repos(s, p.user.org_id, 1)
        if b.project_id:
            if not existing_row:
                raise HTTPException(404, "Target collaboration project not found.")
            proj = (
                await s.execute(
                    text("""UPDATE collab_projects
                               SET github_repo_url = :gurl,
                                   github_owner = :gown,
                                   github_repo = :grepo,
                                   process_status = :pst,
                                   webhook_secret = COALESCE(:whs, webhook_secret),
                                   updated_at = clock_timestamp()
                             WHERE id = :p AND org_id = :o
                             RETURNING *"""),
                    {
                        "p": b.project_id,
                        "o": p.user.org_id,
                        "gurl": canonical_url,
                        "gown": owner,
                        "grepo": repo,
                        "pst": b.process_status,
                        "whs": b.webhook_secret.strip() if b.webhook_secret and b.webhook_secret.strip() else None,
                    },
                )
            ).mappings().one()
        else:
            proj = (
                await s.execute(
                    text("""INSERT INTO collab_projects(
                                org_id, name, description, status, progress_pct, lead_id,
                                github_repo_url, github_owner, github_repo, process_status, webhook_secret, created_by
                            )
                            VALUES (:o, :nm, :ds, 'active', 0, :lead, :gurl, :gown, :grepo, :pst, :whs, :cb)
                            RETURNING *"""),
                    {
                        "o": p.user.org_id,
                        "nm": (b.name or f"{owner}/{repo}").strip()[:180],
                        "ds": (b.description or f"GitHub repository tracking for {owner}/{repo}").strip(),
                        "lead": p.user.user_id,
                        "gurl": canonical_url,
                        "gown": owner,
                        "grepo": repo,
                        "pst": b.process_status,
                        "whs": b.webhook_secret.strip() if b.webhook_secret and b.webhook_secret.strip() else None,
                        "cb": p.user.user_id,
                    },
                )
            ).mappings().one()

        proj_id = str(proj["id"])
        await seed_project_starter(s, p.user.org_id, proj_id, p.user.user_id)
        sync_out = await sync_project_github(s, p.user.org_id, proj_id, owner, repo, user_id=p.user.user_id)
        webhook_out = {"registered": False, "reason": "not_admin", "message": "Only administrators can register webhooks automatically."}
        if await is_admin_principal(s, p):
            token = await resolve_github_token(s, p.user.org_id, p.user.user_id)
            webhook_out = await register_repo_webhook(s, p.user.org_id, proj_id, owner, repo, token)
        proj = (await s.execute(text("SELECT * FROM collab_projects WHERE id = :id"), {"id": proj_id})).mappings().one()

        await s.execute(
            text("INSERT INTO audit_logs(org_id, actor_id, action, entity_type, entity_id, after) VALUES (:o, :u, 'github.repo_connected', 'collab_project', :eid, CAST(:a AS jsonb))"),
            {"o": p.user.org_id, "u": p.user.user_id, "eid": proj_id, "a": json.dumps({"repo": f"{owner}/{repo}", "synced": sync_out.get("synced", 0)})},
        )

    await publish_org_event(p.user.org_id, "collab.project", {"project_id": proj_id, "name": proj["name"]})
    await publish_org_event(p.user.org_id, "collab.git", {"project_id": proj_id, "title": f"Connected {owner}/{repo}"})
    proj_dict = {k: v for k, v in dict(proj).items() if k != "webhook_secret"}
    proj_dict["has_webhook_secret"] = bool(proj.get("webhook_secret"))
    proj_dict["webhook_path"] = f"/github/webhook/{proj_id}"
    return {"project": proj_dict, "sync": sync_out, "webhook_path": f"/github/webhook/{proj_id}", "webhook": webhook_out}


@router.post("/sync/{project_id}")
async def sync_repo_now(project_id: str, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    """Trigger immediate live GitHub commit, push, PR, and diff synchronization for a connected project."""
    async with s.begin():
        proj = (
            await s.execute(
                text("SELECT id, github_owner, github_repo FROM collab_projects WHERE id = :p AND org_id = :o"),
                {"p": project_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not proj:
            raise HTTPException(404, "Connected repository project not found.")
        if not proj["github_owner"] or not proj["github_repo"]:
            raise HTTPException(422, "This project does not have a GitHub repository connected yet.")
        out = await sync_project_github(s, p.user.org_id, project_id, proj["github_owner"], proj["github_repo"], user_id=p.user.user_id)
    await publish_org_event(p.user.org_id, "collab.git", {"project_id": project_id, "synced": out.get("synced", 0)})
    return out


async def _handle_webhook(
    s: AsyncSession,
    project_id: str | None,
    raw_body: bytes,
    x_github_event: str,
    x_hub_signature_256: str | None,
):
    try:
        payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except Exception as exc:
        raise HTTPException(400, "Invalid webhook JSON payload.") from exc

    async with s.begin():
        if project_id:
            proj = (
                await s.execute(
                    text("SELECT id, org_id, github_owner, github_repo, webhook_secret FROM collab_projects WHERE id = :p"),
                    {"p": project_id},
                )
            ).mappings().first()
        else:
            full_name = str((payload.get("repository") or {}).get("full_name") or "").strip()
            if "/" not in full_name:
                raise HTTPException(422, "Webhook payload missing repository.full_name.")
            own, rnm = full_name.split("/", 1)
            proj = (
                await s.execute(
                    text("SELECT id, org_id, github_owner, github_repo, webhook_secret FROM collab_projects WHERE lower(github_owner)=lower(:ow) AND lower(github_repo)=lower(:rp) LIMIT 1"),
                    {"ow": own, "rp": rnm},
                )
            ).mappings().first()
        if not proj:
            raise HTTPException(404, "Matching GitHub-connected project not found.")

        if not verify_webhook_signature(proj.get("webhook_secret"), raw_body, x_hub_signature_256):
            raise HTTPException(401, "Invalid GitHub webhook signature.")

        res = await record_webhook_payload(
            s,
            str(proj["org_id"]),
            str(proj["id"]),
            proj["github_owner"],
            proj["github_repo"],
            x_github_event,
            payload,
        )

    await publish_org_event(
        str(proj["org_id"]),
        "collab.git",
        {"project_id": str(proj["id"]), "event_type": x_github_event, "title": f"GitHub {x_github_event} synced ({res.get('recorded', 0)})"},
    )
    return {"ok": True, "project_id": str(proj["id"]), **res}


@router.post("/webhook/{project_id}")
async def github_project_webhook(
    project_id: str,
    request: Request,
    x_github_event: str = Header("push"),
    x_hub_signature_256: str | None = Header(None),
    s: AsyncSession = Depends(get_session),
):
    raw_body = await request.body()
    return await _handle_webhook(s, project_id, raw_body, x_github_event, x_hub_signature_256)


@router.post("/webhook")
async def github_org_webhook(
    request: Request,
    x_github_event: str = Header("push"),
    x_hub_signature_256: str | None = Header(None),
    s: AsyncSession = Depends(get_session),
):
    raw_body = await request.body()
    return await _handle_webhook(s, None, raw_body, x_github_event, x_hub_signature_256)


async def _compute_github_analytics(
    s: AsyncSession,
    p: Principal,
    days: int,
    project_id: str | None,
    role_filter: str,
) -> dict[str, Any]:
    async with s.begin():
        admin_flag = await is_admin_principal(s, p)
        me_row = (
            await s.execute(
                text("SELECT id, name, email, employment_type, role_title, github_username, github_avatar_url, github_profile_url, github_connected_at FROM users WHERE id = :u"),
                {"u": p.user.user_id},
            )
        ).mappings().one()

        repos = (
            await s.execute(
                text("""
                    SELECT cp.id, cp.name, cp.github_repo_url, cp.github_owner, cp.github_repo,
                           cp.process_status, cp.last_synced_at, cp.github_meta,
                           (cp.webhook_secret IS NOT NULL) AS has_webhook_secret,
                           coalesce(count(ga.id) FILTER (WHERE ga.event_type='commit'), 0) AS commit_count,
                           coalesce(count(ga.id) FILTER (WHERE ga.event_type='push'), 0) AS push_count,
                           coalesce(count(ga.id) FILTER (WHERE ga.event_type='pull_request'), 0) AS pr_count,
                           coalesce(sum(ga.additions), 0) AS additions,
                           coalesce(sum(ga.deletions), 0) AS deletions,
                           coalesce(count(ga.id) FILTER (WHERE u.employment_type='intern' AND ga.event_type='commit'), 0) AS intern_commit_count
                    FROM collab_projects cp
                    LEFT JOIN project_git_activities ga ON ga.project_id = cp.id
                    LEFT JOIN users u ON u.id = ga.user_id
                    WHERE cp.org_id = :o AND cp.status <> 'archived'
                      AND (cp.github_repo_url IS NOT NULL OR cp.github_repo IS NOT NULL)
                    GROUP BY cp.id
                    ORDER BY cp.updated_at DESC
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()

        act_rows = (
            await s.execute(
                text("""
                    SELECT ga.*, cp.name AS project_name, cp.github_owner, cp.github_repo, cp.github_repo_url,
                           u.name AS user_name, u.email AS user_email, u.employment_type, u.role_title,
                           u.avatar_url AS user_avatar_url, u.github_username AS user_github_username
                    FROM project_git_activities ga
                    JOIN collab_projects cp ON cp.id = ga.project_id
                    LEFT JOIN users u ON u.id = ga.user_id
                    WHERE ga.org_id = :o
                      AND (CAST(:pid AS uuid) IS NULL OR ga.project_id = CAST(:pid AS uuid))
                    ORDER BY ga.occurred_at DESC
                    LIMIT 400
                """),
                {"o": p.user.org_id, "pid": project_id},
            )
        ).mappings().all()

        members = []
        if admin_flag:
            members = (
                await s.execute(
                    text("""
                        SELECT u.id, u.name, u.email, u.employment_type, u.role_title, u.avatar_url, u.github_username
                        FROM users u
                        WHERE u.org_id = :o AND u.status = 'active'
                        ORDER BY (u.employment_type = 'intern') DESC, u.name ASC
                    """),
                    {"o": p.user.org_id},
                )
            ).mappings().all()

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    acts = [dict(r) for r in act_rows if r.get("occurred_at") is None or r["occurred_at"] >= cutoff]
    my_gh = (me_row["github_username"] or "").lower()
    my_email = (me_row["email"] or "").lower()
    my_name = (me_row["name"] or "").lower()
    my_acts = [
        a
        for a in acts
        if str(a.get("user_id") or "") == p.user.user_id
        or (my_gh and str(a.get("author_login") or "").lower() == my_gh)
        or (my_email and str(a.get("author_email") or "").lower() == my_email)
        or (my_name and str(a.get("author_name") or "").lower() == my_name)
    ]

    my_repo_map: dict[str, dict[str, Any]] = {}
    for a in my_acts:
        rkey = f"{a.get('github_owner')}/{a.get('github_repo')}" if a.get("github_owner") else (a.get("project_name") or "Workspace")
        entry = my_repo_map.setdefault(rkey, {"repo": rkey, "project_name": a.get("project_name"), "commits": 0, "pushes": 0, "pulls": 0, "additions": 0, "deletions": 0})
        if a["event_type"] == "commit":
            entry["commits"] += 1
        elif a["event_type"] == "push":
            entry["pushes"] += 1
        elif a["event_type"] == "pull_request":
            entry["pulls"] += 1
        entry["additions"] += int(a.get("additions") or 0)
        entry["deletions"] += int(a.get("deletions") or 0)

    personal_work = {
        "counts": {
            "commits": sum(1 for a in my_acts if a["event_type"] == "commit"),
            "pushes": sum(1 for a in my_acts if a["event_type"] == "push"),
            "pulls": sum(1 for a in my_acts if a["event_type"] == "pull_request"),
            "additions": sum(int(a.get("additions") or 0) for a in my_acts),
            "deletions": sum(int(a.get("deletions") or 0) for a in my_acts),
            "files_changed": sum(int(a.get("files_changed") or 0) for a in my_acts),
            "total_events": len(my_acts),
        },
        "series": _build_series(my_acts, days),
        "by_repo": sorted(my_repo_map.values(), key=lambda x: x["commits"] + x["pushes"] + x["pulls"], reverse=True),
        "recent_changes": my_acts[:12],
    }

    admin_analytics = None
    if admin_flag:
        per_member: dict[str, dict[str, Any]] = {}
        for m in members:
            uid = str(m["id"])
            per_member[uid] = {
                "user_id": uid,
                "name": m["name"],
                "email": m["email"],
                "employment_type": m["employment_type"],
                "role_title": m["role_title"],
                "avatar_url": m["avatar_url"],
                "github_username": m["github_username"],
                "commits": 0,
                "pushes": 0,
                "pulls": 0,
                "total_events": 0,
                "additions": 0,
                "deletions": 0,
                "files_changed": 0,
                "last_activity_at": None,
                "repos": [],
                "recent_changes": [],
            }

        repo_breakdown: dict[str, dict[str, Any]] = {}
        for a in acts:
            rkey = f"{a.get('github_owner')}/{a.get('github_repo')}" if a.get("github_owner") else (a.get("project_name") or "Workspace")
            rb = repo_breakdown.setdefault(
                rkey,
                {
                    "project_id": str(a["project_id"]),
                    "project_name": a.get("project_name"),
                    "repo": rkey,
                    "commits": 0,
                    "pushes": 0,
                    "pulls": 0,
                    "intern_commits": 0,
                    "intern_pushes": 0,
                    "intern_pulls": 0,
                    "additions": 0,
                    "deletions": 0,
                },
            )
            et = a["event_type"]
            is_intern = a.get("employment_type") == "intern"
            if et == "commit":
                rb["commits"] += 1
                if is_intern:
                    rb["intern_commits"] += 1
            elif et == "push":
                rb["pushes"] += 1
                if is_intern:
                    rb["intern_pushes"] += 1
            elif et == "pull_request":
                rb["pulls"] += 1
                if is_intern:
                    rb["intern_pulls"] += 1
            rb["additions"] += int(a.get("additions") or 0)
            rb["deletions"] += int(a.get("deletions") or 0)

            uid = str(a["user_id"]) if a.get("user_id") else None
            if uid and uid in per_member:
                pm = per_member[uid]
                if et == "commit":
                    pm["commits"] += 1
                elif et == "push":
                    pm["pushes"] += 1
                elif et == "pull_request":
                    pm["pulls"] += 1
                pm["total_events"] += 1
                pm["additions"] += int(a.get("additions") or 0)
                pm["deletions"] += int(a.get("deletions") or 0)
                pm["files_changed"] += int(a.get("files_changed") or 0)
                if rkey not in pm["repos"]:
                    pm["repos"].append(rkey)
                if pm["last_activity_at"] is None and a.get("occurred_at"):
                    pm["last_activity_at"] = a["occurred_at"].isoformat()
                if len(pm["recent_changes"]) < 6:
                    pm["recent_changes"].append({
                        "id": str(a["id"]),
                        "event_type": et,
                        "sha": a.get("sha"),
                        "title": a["title"],
                        "branch": a.get("branch"),
                        "repo": rkey,
                        "additions": int(a.get("additions") or 0),
                        "deletions": int(a.get("deletions") or 0),
                        "files_changed": int(a.get("files_changed") or 0),
                        "changed_files": a.get("changed_files") or [],
                        "html_url": a.get("html_url"),
                        "occurred_at": a["occurred_at"].isoformat() if a.get("occurred_at") else None,
                    })

        member_list = list(per_member.values())
        if role_filter in ("intern", "employee"):
            member_list = [m for m in member_list if m["employment_type"] == role_filter]
        member_list.sort(key=lambda m: (m["employment_type"] == "intern", m["total_events"], m["commits"]), reverse=True)

        intern_only = [m for m in per_member.values() if m["employment_type"] == "intern"]
        admin_analytics = {
            "totals": {
                "commits": sum(1 for a in acts if a["event_type"] == "commit"),
                "pushes": sum(1 for a in acts if a["event_type"] == "push"),
                "pulls": sum(1 for a in acts if a["event_type"] == "pull_request"),
                "additions": sum(int(a.get("additions") or 0) for a in acts),
                "deletions": sum(int(a.get("deletions") or 0) for a in acts),
                "files_changed": sum(int(a.get("files_changed") or 0) for a in acts),
                "intern_commits": sum(m["commits"] for m in intern_only),
                "intern_pushes": sum(m["pushes"] for m in intern_only),
                "intern_pulls": sum(m["pulls"] for m in intern_only),
                "active_interns": sum(1 for m in intern_only if m["total_events"] > 0),
                "active_repos": len(repos),
            },
            "pr_states": {st: sum(1 for a in acts if a["event_type"] == "pull_request" and (a.get("state") or "open") == st) for st in ("open", "merged", "closed")},
            "series": _build_series(acts, days),
            "intern_records": member_list,
            "by_repo": sorted(repo_breakdown.values(), key=lambda x: x["commits"] + x["pushes"] + x["pulls"], reverse=True),
        }

    repo_list = [
        {
            **dict(r),
            "id": str(r["id"]),
            "webhook_path": f"/github/webhook/{r['id']}",
            "last_synced_at": r["last_synced_at"].isoformat() if r.get("last_synced_at") else None,
        }
        for r in repos
    ]

    return {
        "is_admin": admin_flag,
        "days": days,
        "connected_user": {
            "user_id": str(me_row["id"]),
            "name": me_row["name"],
            "employment_type": me_row["employment_type"],
            "role_title": me_row["role_title"],
            "github_username": me_row["github_username"],
            "github_avatar_url": me_row["github_avatar_url"],
            "github_profile_url": me_row["github_profile_url"],
            "github_connected_at": me_row["github_connected_at"].isoformat() if me_row.get("github_connected_at") else None,
        },
        "repos": repo_list,
        "personal_work": personal_work,
        "admin_analytics": admin_analytics,
    }


@router.get("/analytics")
async def get_github_analytics(
    days: int = Query(7, ge=7, le=30),
    project_id: str | None = Query(None),
    role_filter: str = Query("all"),
    p: Principal = Depends(get_principal),
    s: AsyncSession = Depends(get_session),
):
    """Return personal GitHub work graph for interns/devs + admin_analytics strictly for org admins."""
    return await _compute_github_analytics(s, p, days, project_id, role_filter)


@router.get("/admin-analytics")
async def get_admin_github_analytics(
    days: int = Query(7, ge=7, le=30),
    project_id: str | None = Query(None),
    role_filter: str = Query("all"),
    p: Principal = Depends(get_principal),
    s: AsyncSession = Depends(get_session),
):
    """Admin-only detailed intern & developer repository commit/push/pull analytics endpoint."""
    res = await _compute_github_analytics(s, p, days, project_id, role_filter)
    if not res["is_admin"]:
        raise HTTPException(403, "Admin role is required to inspect organization-wide GitHub intern analytics.")
    return res



# ═════════════════════════ GitHub OAuth 2.0 (connect account for private repos / higher quota / webhooks) ═════════════════════════
OAUTH_SCOPES = "repo admin:repo_hook read:user user:email"


def _oauth_creds() -> tuple[str, str]:
    return os.getenv("GITHUB_CLIENT_ID", "").strip(), os.getenv("GITHUB_CLIENT_SECRET", "").strip()


class OAuthStartBody(BaseModel):
    scope_kind: str = Field("user", pattern="^(user|org)$")


class OAuthCallbackBody(BaseModel):
    code: str = Field(min_length=4, max_length=400)
    state: str = Field(min_length=10, max_length=200)


@router.get("/oauth/status")
async def github_oauth_status(p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    cid, csec = _oauth_creds()
    async with s.begin():
        rows = (await s.execute(text("""SELECT scope_kind, github_login, token_scopes, updated_at FROM github_oauth_tokens
                                        WHERE org_id=:o AND (scope_kind='org' OR user_id=:u)"""), {"o": p.user.org_id, "u": p.user.user_id})).mappings().all()
    by = {r["scope_kind"]: r for r in rows}      # ciphertext is never selected into API responses
    def view(r):
        return None if not r else {"connected": True, "github_login": r["github_login"], "scopes": r["token_scopes"], "connected_at": r["updated_at"].isoformat()}
    return {"configured": bool(cid and csec), "user": view(by.get("user")), "org": view(by.get("org")),
            "fallback": "Public REST sync + manual HMAC webhook (set GITHUB_CLIENT_ID / GITHUB_CLIENT_SECRET to enable OAuth)."}


@router.post("/oauth/start")
async def github_oauth_start(b: OAuthStartBody, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    import secrets as _sec
    cid, csec = _oauth_creds()
    if not cid or not csec:
        raise HTTPException(503, "GitHub OAuth is not configured. Set GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET; public sync still works without it.")
    if b.scope_kind == "org":
        async with s.begin():
            if not await is_admin_principal(s, p):
                raise HTTPException(403, "Only administrators can connect a workspace-level GitHub token.")
    state = _sec.token_urlsafe(24)
    async with s.begin():
        await s.execute(text("DELETE FROM github_oauth_states WHERE expires_at < now()"))
        await s.execute(text("INSERT INTO github_oauth_states(state, org_id, user_id, scope_kind, expires_at) VALUES (:s,:o,:u,:k, now() + interval '10 minutes')"),
                        {"s": state, "o": p.user.org_id, "u": p.user.user_id, "k": b.scope_kind})
    redirect = f"{app_base_url()}/api/auth/github/callback"
    import urllib.parse as up
    url = "https://github.com/login/oauth/authorize?" + up.urlencode({"client_id": cid, "redirect_uri": redirect, "scope": OAUTH_SCOPES, "state": state, "allow_signup": "false"})
    return {"authorize_url": url, "state": state}


@router.post("/oauth/callback")
async def github_oauth_callback(b: OAuthCallbackBody, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    import urllib.parse as up
    import urllib.request as ur
    import asyncio
    from app.services.crypto import encrypt_token
    cid, csec = _oauth_creds()
    if not cid or not csec:
        raise HTTPException(503, "GitHub OAuth is not configured.")
    async with s.begin():
        st = (await s.execute(text("DELETE FROM github_oauth_states WHERE state=:s AND user_id=:u AND org_id=:o AND expires_at>now() RETURNING scope_kind"),
                              {"s": b.state, "u": p.user.user_id, "o": p.user.org_id})).first()    # single use, bound to the initiating user
    if not st:
        raise HTTPException(400, "OAuth state is invalid or expired. Start the connection again.")
    scope_kind = st[0]

    def exchange():
        def call(url, data=None, headers=None):
            req = ur.Request(url, data=data, headers={"Accept": "application/json", "User-Agent": "QEVN-People-Ops", **(headers or {})})
            with ur.urlopen(req, timeout=10) as r:
                return json.loads(r.read().decode())
        tok = call("https://github.com/login/oauth/access_token", up.urlencode({"client_id": cid, "client_secret": csec, "code": b.code, "redirect_uri": f"{app_base_url()}/api/auth/github/callback"}).encode())
        access = tok.get("access_token")
        if not access:
            return None
        me = call("https://api.github.com/user", headers={"Authorization": f"Bearer {access}"})
        return access, tok.get("scope"), me
    try:
        res = await asyncio.to_thread(exchange)
    except Exception:
        raise HTTPException(502, "Could not complete the GitHub authorization.")
    if not res:
        raise HTTPException(401, "GitHub did not return an access token.")
    access, scopes, me = res
    cipher = encrypt_token(access)
    async with s.begin():
        if scope_kind == "org":
            await s.execute(text("""INSERT INTO github_oauth_tokens(org_id, user_id, scope_kind, github_login, github_user_id, token_ciphertext, token_scopes)
                                    VALUES (:o,NULL,'org',:l,:gid,:c,:sc) ON CONFLICT (org_id) WHERE scope_kind='org'
                                    DO UPDATE SET token_ciphertext=EXCLUDED.token_ciphertext, github_login=EXCLUDED.github_login, token_scopes=EXCLUDED.token_scopes, updated_at=now()"""),
                            {"o": p.user.org_id, "l": me.get("login"), "gid": str(me.get("id")), "c": cipher, "sc": scopes})
        else:
            await s.execute(text("""INSERT INTO github_oauth_tokens(org_id, user_id, scope_kind, github_login, github_user_id, token_ciphertext, token_scopes)
                                    VALUES (:o,:u,'user',:l,:gid,:c,:sc) ON CONFLICT (org_id, user_id) WHERE scope_kind='user'
                                    DO UPDATE SET token_ciphertext=EXCLUDED.token_ciphertext, github_login=EXCLUDED.github_login, token_scopes=EXCLUDED.token_scopes, updated_at=now()"""),
                            {"o": p.user.org_id, "u": p.user.user_id, "l": me.get("login"), "gid": str(me.get("id")), "c": cipher, "sc": scopes})
            await s.execute(text("UPDATE users SET github_username=:l, github_avatar_url=:a, github_profile_url=:u, github_connected_at=now() WHERE id=:i"),
                            {"l": me.get("login"), "a": me.get("avatar_url"), "u": me.get("html_url"), "i": p.user.user_id})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'github.oauth_connected','user',:eid,CAST(:a AS jsonb))"),
                        {"o": p.user.org_id, "u": p.user.user_id, "eid": str(p.user.user_id), "a": json.dumps({"scope_kind": scope_kind, "github_login": me.get("login")})})
    return {"connected": True, "scope_kind": scope_kind, "github_login": me.get("login")}


@router.delete("/oauth", status_code=204)
async def github_oauth_disconnect(scope_kind: str = Query("user", pattern="^(user|org)$"), p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        if scope_kind == "org":
            if not await is_admin_principal(s, p):
                raise HTTPException(403, "Only administrators can remove the workspace GitHub token.")
            await s.execute(text("DELETE FROM github_oauth_tokens WHERE org_id=:o AND scope_kind='org'"), {"o": p.user.org_id})
        else:
            await s.execute(text("DELETE FROM github_oauth_tokens WHERE org_id=:o AND user_id=:u AND scope_kind='user'"), {"o": p.user.org_id, "u": p.user.user_id})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id) VALUES (:o,:u,'github.oauth_disconnected','user',:eid)"), {"o": p.user.org_id, "u": p.user.user_id, "eid": str(p.user.user_id)})


# ═════════════════════════ Admin-only GitHub activity export (worker-generated CSV/PDF) ═════════════════════════
class GithubExportBody(BaseModel):
    format: str = Field("csv", pattern="^(csv|pdf)$")
    days: int = Field(30, ge=7, le=30)
    project_id: str | None = None


@router.post("/export", status_code=202)
async def export_github_activity(b: GithubExportBody, p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        await bl.enforce_feature(s, p.user.org_id, "advanced_exports_enabled")
        if b.project_id and not (await s.execute(text("SELECT 1 FROM collab_projects WHERE id=:p AND org_id=:o"), {"p": b.project_id, "o": p.user.org_id})).scalar():
            raise HTTPException(404, "Project not found.")
        scope = {"org_id": p.user.org_id, "days": b.days, "project_id": b.project_id}
        job = (await s.execute(text("INSERT INTO export_jobs(requested_by,report_type,format,scope) VALUES (:u,'github_activity',:f,CAST(:s AS jsonb)) RETURNING id"),
                               {"u": p.user.user_id, "f": b.format, "s": json.dumps(scope)})).scalar_one()
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'github.export_requested','export_job',:j,CAST(:a AS jsonb))"),
                        {"o": p.user.org_id, "u": p.user.user_id, "j": str(job), "a": json.dumps({"format": b.format, "days": b.days, "project_id": b.project_id})})
    try:
        from redis.asyncio import Redis
        r = Redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"), socket_connect_timeout=1.5)
        await r.rpush("qevn:report-jobs", str(job))
        await r.aclose()
    except Exception:
        pass            # the worker also polls PostgreSQL; Redis is only a wake-up hint
    return {"job_id": str(job), "status": "queued", "format": b.format}
