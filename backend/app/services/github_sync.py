"""Shared GitHub repository sync, commit-diff enrichment, webhook ingestion, and admin scope helpers."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.rbac import Principal, scopes_for


def parse_github_repo(raw: str | None) -> tuple[str | None, str | None, str | None]:
    """Parse a public GitHub repository URL or owner/repo shorthand into (owner, repo, canonical_url)."""
    if not raw or not raw.strip():
        return None, None, None
    txt = raw.strip()
    m = re.match(r"^(?:https?://(?:www\.)?github\.com/)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git|/.*)?$", txt)
    if not m:
        raise HTTPException(422, "Enter a valid GitHub repository URL (e.g. https://github.com/owner/repo).")
    owner, repo = m.group(1), m.group(2)
    return owner, repo, f"https://github.com/{owner}/{repo}"


def parse_iso_dt(raw: str | datetime | None) -> datetime:
    """Parse an ISO-8601 GitHub timestamp string cleanly into a timezone-aware UTC datetime."""
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, str) and raw.strip():
        try:
            dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def _gh_headers(token: str | None = None) -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "QEVN-People-Ops"}
    token = (token or os.getenv("GITHUB_TOKEN", "")).strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def fetch_github_sync_sync(owner: str, repo: str, token: str | None = None) -> dict[str, Any]:
    """Synchronously fetch GitHub repo metadata, commits (+ file diffs for recent commits), pulls, and push events.
    With an OAuth token private repositories and the higher authenticated rate limit are available."""
    headers = _gh_headers(token)

    def get_json(url: str, timeout: float = 6.0):
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    repo_info = get_json(f"https://api.github.com/repos/{owner}/{repo}")
    commits = []
    pulls = []
    events = []
    try:
        commits = get_json(f"https://api.github.com/repos/{owner}/{repo}/commits?per_page=25")
    except Exception:
        commits = []
    try:
        pulls = get_json(f"https://api.github.com/repos/{owner}/{repo}/pulls?state=all&per_page=20")
    except Exception:
        pulls = []
    try:
        events = get_json(f"https://api.github.com/repos/{owner}/{repo}/events?per_page=30")
    except Exception:
        events = []

    languages = {}
    try:
        languages = get_json(f"https://api.github.com/repos/{owner}/{repo}/languages")
    except Exception:
        pass

    contributors = []
    try:
        contributors = get_json(f"https://api.github.com/repos/{owner}/{repo}/contributors?per_page=10")
    except Exception:
        pass

    rate_limit_remaining = None
    try:
        rl = get_json("https://api.github.com/rate_limit")
        rate_limit_remaining = (rl.get("rate") or {}).get("remaining")
    except Exception:
        pass

    commit_details: dict[str, dict[str, Any]] = {}
    if isinstance(commits, list):
        for c in commits[:8]:
            sha = str(c.get("sha") or "")
            if not sha:
                continue
            try:
                det = get_json(f"https://api.github.com/repos/{owner}/{repo}/commits/{sha}", timeout=4.0)
                stats = det.get("stats") or {}
                files = det.get("files") or []
                commit_details[sha] = {
                    "additions": int(stats.get("additions") or 0),
                    "deletions": int(stats.get("deletions") or 0),
                    "files_changed": len(files) if isinstance(files, list) else 0,
                    "changed_files": [str(f.get("filename")) for f in files[:10] if f.get("filename")] if isinstance(files, list) else [],
                }
            except Exception:
                continue

    return {
        "meta": {
            "stars": repo_info.get("stargazers_count", 0),
            "open_issues": repo_info.get("open_issues_count", 0),
            "default_branch": repo_info.get("default_branch", "main"),
            "language": repo_info.get("language"),
            "description": repo_info.get("description"),
            "html_url": repo_info.get("html_url") or f"https://github.com/{owner}/{repo}",
            "full_name": repo_info.get("full_name") or f"{owner}/{repo}",
            "private": bool(repo_info.get("private")),
        },
        "commits": commits if isinstance(commits, list) else [],
        "commit_details": commit_details,
        "pulls": pulls if isinstance(pulls, list) else [],
        "events": events if isinstance(events, list) else [],
        "languages": languages if isinstance(languages, dict) else {},
        "contributors": contributors if isinstance(contributors, list) else [],
        "rate_limit_remaining": rate_limit_remaining,
        "repo_info": repo_info,
    }


async def _load_user_match_maps(s: AsyncSession, org_id: str) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """Build lookup tables for github_username, email, and display name -> user_id."""
    user_rows = (
        await s.execute(
            text("SELECT id, lower(github_username) AS gh, lower(email) AS em, lower(name) AS nm FROM users WHERE org_id=:o"),
            {"o": org_id},
        )
    ).mappings().all()
    gh_map = {r["gh"]: str(r["id"]) for r in user_rows if r["gh"]}
    em_map = {r["em"]: str(r["id"]) for r in user_rows if r["em"]}
    nm_map = {r["nm"]: str(r["id"]) for r in user_rows if r["nm"]}
    return gh_map, em_map, nm_map


def _match_user_id(
    gh_map: dict[str, str],
    em_map: dict[str, str],
    nm_map: dict[str, str],
    login: str | None,
    email: str | None,
    name: str | None,
) -> str | None:
    if login and login.lower() in gh_map:
        return gh_map[login.lower()]
    if email and email.lower() in em_map:
        return em_map[email.lower()]
    if name and name.lower() in nm_map:
        return nm_map[name.lower()]
    return None


async def sync_project_github(s: AsyncSession, org_id: str, project_id: str, owner: str, repo: str, *, user_id: str | None = None) -> dict[str, Any]:
    """Fetch GitHub commits (+ per-commit diffs), pushes, and PRs and persist idempotently.
    Uses the acting user's (or the workspace's) encrypted OAuth token when present, else public REST."""
    token = await resolve_github_token(s, org_id, user_id)
    try:
        data = await asyncio.to_thread(fetch_github_sync_sync, owner, repo, token)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            hint = "" if token else " If it is private, connect GitHub (OAuth) first so QEVN can read it."
            return {"synced": 0, "error": f"GitHub repository {owner}/{repo} was not found (404).{hint}"}
        if exc.code in (401, 403) and token:
            return {"synced": 0, "error": f"GitHub refused the stored token for {owner}/{repo} (HTTP {exc.code}). Reconnect GitHub."}
        return {"synced": 0, "error": f"GitHub API returned HTTP {exc.code}; repository linked and ready for live logging."}
    except Exception:
        return {"synced": 0, "error": "GitHub API unreachable from server right now; repository linked and ready for live logging."}

    gh_map, em_map, nm_map = await _load_user_match_maps(s, org_id)
    details_map = data.get("commit_details") or {}
    inserted = 0
    default_branch = data["meta"].get("default_branch") or "main"

    for c in data["commits"]:
        sha = str(c.get("sha") or "")[:40]
        if not sha:
            continue
        commit_obj = c.get("commit") or {}
        author_obj = commit_obj.get("author") or {}
        gh_author = c.get("author") or {}
        login = gh_author.get("login")
        aemail = author_obj.get("email")
        aname = author_obj.get("name") or login or "GitHub Contributor"
        msg = (commit_obj.get("message") or "Commit").splitlines()[0][:280]
        occ = parse_iso_dt(author_obj.get("date"))
        det = details_map.get(sha) or {}
        res = await s.execute(
            text("""INSERT INTO project_git_activities(
                        project_id, org_id, event_type, external_id, sha, title, author_login, author_name, author_email,
                        user_id, branch, html_url, state, commits_count, additions, deletions, files_changed, changed_files, occurred_at
                    )
                    VALUES (:p, :o, 'commit', :eid, :sha, :ttl, :al, :an, :ae, :uid, :br, :url, 'committed', 1, :addn, :deln, :fc, CAST(:cf AS jsonb), :occ)
                    ON CONFLICT (project_id, event_type, external_id) DO UPDATE SET
                        user_id = COALESCE(project_git_activities.user_id, EXCLUDED.user_id),
                        additions = GREATEST(project_git_activities.additions, EXCLUDED.additions),
                        deletions = GREATEST(project_git_activities.deletions, EXCLUDED.deletions),
                        files_changed = GREATEST(project_git_activities.files_changed, EXCLUDED.files_changed),
                        changed_files = CASE WHEN jsonb_array_length(project_git_activities.changed_files) = 0 THEN EXCLUDED.changed_files ELSE project_git_activities.changed_files END"""),
            {
                "p": project_id,
                "o": org_id,
                "eid": sha,
                "sha": sha[:12],
                "ttl": msg,
                "al": login,
                "an": aname,
                "ae": aemail,
                "uid": _match_user_id(gh_map, em_map, nm_map, login, aemail, aname),
                "br": default_branch,
                "url": c.get("html_url"),
                "addn": int(det.get("additions") or 0),
                "deln": int(det.get("deletions") or 0),
                "fc": int(det.get("files_changed") or 0),
                "cf": json.dumps(det.get("changed_files") or []),
                "occ": occ,
            },
        )
        inserted += int(res.rowcount or 0)
        await link_git_refs_to_tasks(s, org_id, project_id, event_type="commit", external_id=sha, sha=sha[:12], title=msg,
                                     text_blob=commit_obj.get("message") or msg, html_url=c.get("html_url"), author_login=login,
                                     user_id=_match_user_id(gh_map, em_map, nm_map, login, aemail, aname))

    for ev in data["events"]:
        if ev.get("type") != "PushEvent":
            continue
        ev_id = str(ev.get("id") or "")
        if not ev_id:
            continue
        pl = ev.get("payload") or {}
        ref = str(pl.get("ref") or "").replace("refs/heads/", "") or default_branch
        cnt = max(1, int(pl.get("size") or len(pl.get("commits") or []) or 1))
        actor = ev.get("actor") or {}
        login = actor.get("login")
        head = str(pl.get("head") or "")[:12]
        occ = parse_iso_dt(ev.get("created_at"))
        res = await s.execute(
            text("""INSERT INTO project_git_activities(
                        project_id, org_id, event_type, external_id, sha, title, author_login, author_name,
                        user_id, branch, html_url, state, commits_count, occurred_at
                    )
                    VALUES (:p, :o, 'push', :eid, :sha, :ttl, :al, :an, :uid, :br, :url, 'pushed', :cnt, :occ)
                    ON CONFLICT (project_id, event_type, external_id) DO NOTHING"""),
            {
                "p": project_id,
                "o": org_id,
                "eid": ev_id,
                "sha": head or None,
                "ttl": f"Push {cnt} commit{'s' if cnt != 1 else ''} to {ref}",
                "al": login,
                "an": login or "GitHub Actor",
                "uid": _match_user_id(gh_map, em_map, nm_map, login, None, login),
                "br": ref,
                "url": f"https://github.com/{owner}/{repo}/commits/{ref}",
                "cnt": cnt,
                "occ": occ,
            },
        )
        inserted += int(res.rowcount or 0)

    for pr in data["pulls"]:
        num = pr.get("number")
        if num is None:
            continue
        login = (pr.get("user") or {}).get("login")
        pr_state = "merged" if pr.get("merged_at") else (pr.get("state") or "open")
        occ = parse_iso_dt(pr.get("updated_at") or pr.get("created_at"))
        br = ((pr.get("head") or {}).get("ref")) or default_branch
        res = await s.execute(
            text("""INSERT INTO project_git_activities(
                        project_id, org_id, event_type, external_id, sha, title, author_login, author_name,
                        user_id, branch, html_url, state, commits_count, occurred_at
                    )
                    VALUES (:p, :o, 'pull_request', :eid, :sha, :ttl, :al, :an, :uid, :br, :url, :st, 1, :occ)
                    ON CONFLICT (project_id, event_type, external_id) DO UPDATE SET state = EXCLUDED.state, user_id = COALESCE(project_git_activities.user_id, EXCLUDED.user_id)"""),
            {
                "p": project_id,
                "o": org_id,
                "eid": f"PR-{num}",
                "sha": f"#{num}",
                "ttl": f"PR #{num}: {str(pr.get('title') or '')[:240]}",
                "al": login,
                "an": login or "Contributor",
                "uid": _match_user_id(gh_map, em_map, nm_map, login, None, login),
                "br": br,
                "url": pr.get("html_url"),
                "st": pr_state,
                "occ": occ,
            },
        )
        inserted += int(res.rowcount or 0)
        await link_git_refs_to_tasks(s, org_id, project_id, event_type="pull_request", external_id=f"PR-{num}", sha=f"#{num}",
                                     title=f"PR #{num}: {str(pr.get('title') or '')[:240]}", text_blob=str(pr.get("title") or ""),
                                     html_url=pr.get("html_url"), author_login=login, user_id=_match_user_id(gh_map, em_map, nm_map, login, None, login))

    await s.execute(
        text("UPDATE collab_projects SET last_synced_at = clock_timestamp(), github_private = :pv, github_meta = CAST(:gm AS jsonb), updated_at = clock_timestamp() WHERE id = :p"),
        {"gm": json.dumps(data["meta"]), "p": project_id, "pv": bool(data["meta"].get("private"))},
    )
    return {"synced": inserted, "meta": data["meta"], "error": None}


def verify_webhook_signature(secret: str | None, body_bytes: bytes, signature_header: str | None) -> bool:
    """Verify GitHub X-Hub-Signature-256 HMAC signature when webhook_secret is configured."""
    if not secret:
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


async def record_webhook_payload(
    s: AsyncSession,
    org_id: str,
    project_id: str,
    owner: str | None,
    repo: str | None,
    event_name: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Ingest live GitHub webhook push and pull_request payloads into project_git_activities."""
    if event_name == "ping":
        return {"recorded": 0, "event": "ping", "message": "Webhook verified and listening."}

    gh_map, em_map, nm_map = await _load_user_match_maps(s, org_id)
    recorded = 0

    if event_name == "push":
        ref = str(payload.get("ref") or "refs/heads/main").replace("refs/heads/", "") or "main"
        commits = payload.get("commits") or []
        sender_login = (payload.get("sender") or {}).get("login")
        pusher = payload.get("pusher") or {}
        pusher_name = pusher.get("name") or sender_login or "GitHub Pusher"
        pusher_email = pusher.get("email")
        head_after = str(payload.get("after") or "")[:40]
        repo_url = (payload.get("repository") or {}).get("html_url") or (f"https://github.com/{owner}/{repo}" if owner and repo else None)

        push_uid = _match_user_id(gh_map, em_map, nm_map, sender_login or pusher.get("name"), pusher_email, pusher_name)
        if head_after:
            res_push = await s.execute(
                text("""INSERT INTO project_git_activities(
                            project_id, org_id, event_type, external_id, sha, title, author_login, author_name, author_email,
                            user_id, branch, html_url, state, commits_count, occurred_at
                        )
                        VALUES (:p, :o, 'push', :eid, :sha, :ttl, :al, :an, :ae, :uid, :br, :url, 'pushed', :cnt, clock_timestamp())
                        ON CONFLICT (project_id, event_type, external_id) DO NOTHING"""),
                {
                    "p": project_id,
                    "o": org_id,
                    "eid": f"wh-push-{head_after[:16]}-{ref}",
                    "sha": head_after[:12],
                    "ttl": f"Push {max(1, len(commits))} commit{'s' if len(commits) != 1 else ''} to {ref}",
                    "al": sender_login or pusher.get("name"),
                    "an": pusher_name,
                    "ae": pusher_email,
                    "uid": push_uid,
                    "br": ref,
                    "url": payload.get("compare") or repo_url,
                    "cnt": max(1, len(commits)),
                },
            )
            recorded += int(res_push.rowcount or 0)

        for c in commits:
            sha = str(c.get("id") or "")[:40]
            if not sha:
                continue
            au = c.get("author") or {}
            c_login = au.get("username") or sender_login
            c_email = au.get("email") or pusher_email
            c_name = au.get("name") or c_login or pusher_name
            added = list(c.get("added") or [])
            modified = list(c.get("modified") or [])
            removed = list(c.get("removed") or [])
            all_files = (added + modified + removed)[:15]
            occ = parse_iso_dt(c.get("timestamp"))
            res_c = await s.execute(
                text("""INSERT INTO project_git_activities(
                            project_id, org_id, event_type, external_id, sha, title, author_login, author_name, author_email,
                            user_id, branch, html_url, state, commits_count, files_changed, changed_files, occurred_at
                        )
                        VALUES (:p, :o, 'commit', :eid, :sha, :ttl, :al, :an, :ae, :uid, :br, :url, 'committed', 1, :fc, CAST(:cf AS jsonb), :occ)
                        ON CONFLICT (project_id, event_type, external_id) DO NOTHING"""),
                {
                    "p": project_id,
                    "o": org_id,
                    "eid": sha,
                    "sha": sha[:12],
                    "ttl": str(c.get("message") or "Commit").splitlines()[0][:280],
                    "al": c_login,
                    "an": c_name,
                    "ae": c_email,
                    "uid": _match_user_id(gh_map, em_map, nm_map, c_login, c_email, c_name),
                    "br": ref,
                    "url": c.get("url") or (f"{repo_url}/commit/{sha}" if repo_url else None),
                    "fc": len(added) + len(modified) + len(removed),
                    "cf": json.dumps(all_files),
                    "occ": occ,
                },
            )
            recorded += int(res_c.rowcount or 0)
            await link_git_refs_to_tasks(s, org_id, project_id, event_type="commit", external_id=sha, sha=sha[:12],
                                         title=str(c.get("message") or "Commit").splitlines()[0][:280], text_blob=str(c.get("message") or ""),
                                         html_url=c.get("url") or (f"{repo_url}/commit/{sha}" if repo_url else None), author_login=c_login,
                                         user_id=_match_user_id(gh_map, em_map, nm_map, c_login, c_email, c_name))

    elif event_name == "pull_request":
        pr = payload.get("pull_request") or {}
        num = pr.get("number") or payload.get("number")
        if num is not None:
            user_obj = pr.get("user") or payload.get("sender") or {}
            login = user_obj.get("login")
            pr_state = "merged" if pr.get("merged") else (pr.get("state") or "open")
            br = ((pr.get("head") or {}).get("ref")) or "main"
            res_pr = await s.execute(
                text("""INSERT INTO project_git_activities(
                            project_id, org_id, event_type, external_id, sha, title, author_login, author_name,
                            user_id, branch, html_url, state, commits_count, additions, deletions, files_changed, occurred_at
                        )
                        VALUES (:p, :o, 'pull_request', :eid, :sha, :ttl, :al, :an, :uid, :br, :url, :st, :cnt, :addn, :deln, :fc, :occ)
                        ON CONFLICT (project_id, event_type, external_id) DO UPDATE SET
                            state = EXCLUDED.state,
                            additions = GREATEST(project_git_activities.additions, EXCLUDED.additions),
                            deletions = GREATEST(project_git_activities.deletions, EXCLUDED.deletions),
                            files_changed = GREATEST(project_git_activities.files_changed, EXCLUDED.files_changed),
                            user_id = COALESCE(project_git_activities.user_id, EXCLUDED.user_id)"""),
                {
                    "p": project_id,
                    "o": org_id,
                    "eid": f"PR-{num}",
                    "sha": f"#{num}",
                    "ttl": f"PR #{num}: {str(pr.get('title') or '')[:240]}",
                    "al": login,
                    "an": login or "Contributor",
                    "uid": _match_user_id(gh_map, em_map, nm_map, login, None, login),
                    "br": br,
                    "url": pr.get("html_url"),
                    "st": pr_state,
                    "cnt": max(1, int(pr.get("commits") or 1)),
                    "addn": int(pr.get("additions") or 0),
                    "deln": int(pr.get("deletions") or 0),
                    "fc": int(pr.get("changed_files") or 0),
                    "occ": parse_iso_dt(pr.get("updated_at") or pr.get("created_at")),
                },
            )
            recorded += int(res_pr.rowcount or 0)
            await link_git_refs_to_tasks(s, org_id, project_id, event_type="pull_request", external_id=f"PR-{num}", sha=f"#{num}",
                                         title=f"PR #{num}: {str(pr.get('title') or '')[:240]}", text_blob=str(pr.get("title") or ""),
                                         html_url=pr.get("html_url"), author_login=login, user_id=_match_user_id(gh_map, em_map, nm_map, login, None, login))

    if recorded:
        await s.execute(
            text("UPDATE collab_projects SET last_synced_at = clock_timestamp(), updated_at = clock_timestamp() WHERE id = :p"),
            {"p": project_id},
        )
    return {"recorded": recorded, "event": event_name}


async def is_admin_principal(s: AsyncSession, p: Principal) -> bool:
    """Return True strictly for org Admins (super_admin, hr_admin, admin, or org_wide org:view)."""
    if "org_wide" in scopes_for(p, "org", "view"):
        return True
    row = (
        await s.execute(
            text("""
                SELECT 1
                FROM user_roles ur
                JOIN roles r ON r.id = ur.role_id
                WHERE ur.user_id = :u
                  AND ur.revoked_at IS NULL
                  AND ur.effective_from <= now()
                  AND (ur.effective_to IS NULL OR ur.effective_to > now())
                  AND r.status = 'active'
                  AND (r.is_super_admin = true OR r.key IN ('super_admin', 'hr_admin', 'admin'))
                LIMIT 1
            """),
            {"u": p.user.user_id},
        )
    ).scalar()
    return bool(row)



# ───────────────────────── OAuth tokens (Fernet-encrypted at rest) ─────────────────────────
async def resolve_github_token(s: AsyncSession, org_id: str, user_id: str | None) -> str | None:
    """Prefer the acting user's OAuth token, then the workspace-level token. Returns plaintext for in-process use only."""
    from app.services.crypto import decrypt_token
    row = (await s.execute(text("""SELECT token_ciphertext FROM github_oauth_tokens WHERE org_id=:o AND
                                   ((scope_kind='user' AND user_id=CAST(:u AS uuid)) OR scope_kind='org')
                                   ORDER BY (scope_kind='user') DESC LIMIT 1"""), {"o": org_id, "u": user_id})).first()
    return decrypt_token(row[0]) if row else None


# ───────────────────────── Commit / PR → task linking ─────────────────────────
TASK_REF_RE = re.compile(r"(?:#TASK-|\btask:)([0-9a-fA-F]{6,36})\b", re.IGNORECASE)


def extract_task_refs(*texts: str | None) -> list[str]:
    """Lower-cased unique uuid prefixes referenced as `#TASK-<short-id>` or `task:<uuid-prefix>`."""
    seen: list[str] = []
    for t in texts:
        for m in TASK_REF_RE.finditer(t or ""):
            ref = m.group(1).lower()
            if ref not in seen:
                seen.append(ref)
    return seen


async def link_git_refs_to_tasks(
    s: AsyncSession, org_id: str, project_id: str, *, event_type: str, external_id: str, sha: str | None, title: str,
    text_blob: str, html_url: str | None, author_login: str | None, user_id: str | None,
) -> int:
    """Record linked evidence + a timeline event on every task (same org, unambiguous prefix) referenced by a commit/PR."""
    refs = extract_task_refs(text_blob, title)
    linked = 0
    for ref in refs[:10]:
        rows = (await s.execute(text("SELECT id, primary_owner_id, created_by FROM tasks WHERE org_id=:o AND replace(id::text,'-','') LIKE :p AND archived_at IS NULL LIMIT 2"),
                                {"o": org_id, "p": ref.replace("-", "") + "%"})).mappings().all()
        if len(rows) != 1:          # unknown or ambiguous reference: never guess
            continue
        task = rows[0]
        ins = await s.execute(text("""INSERT INTO task_git_links(org_id, task_id, project_id, event_type, external_id, sha, title, html_url, author_login)
                                      VALUES (:o,:t,:p,:et,:eid,:sha,:ttl,:url,:al) ON CONFLICT DO NOTHING"""),
                              {"o": org_id, "t": task["id"], "p": project_id, "et": event_type, "eid": external_id, "sha": sha, "ttl": title[:280], "url": html_url, "al": author_login})
        if not ins.rowcount:
            continue
        actor = user_id or (str(task["primary_owner_id"]) if task["primary_owner_id"] else str(task["created_by"]))
        label = "Commit" if event_type == "commit" else "Pull request"
        if html_url:
            await s.execute(text("INSERT INTO task_evidence(task_id, kind, url, note, added_by) VALUES (:t,'link',:u,:n,:a)"),
                            {"t": task["id"], "u": html_url, "n": f"{label} {sha or ''}: {title}"[:500], "a": actor})
        await s.execute(text("INSERT INTO task_events(task_id, actor_id, type, payload) VALUES (:t,:a,'git_linked',CAST(:p AS jsonb))"),
                        {"t": task["id"], "a": actor, "p": json.dumps({"event_type": event_type, "sha": sha, "title": title[:200], "url": html_url, "author": author_login})})
        linked += 1
    return linked


# ───────────────────────── Automatic webhook registration ─────────────────────────
def _gh_request(method: str, url: str, token: str, body: dict | None = None) -> Any:
    headers = _gh_headers(token)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=8) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def webhook_public_url(project_id: str) -> str | None:
    """Public URL GitHub can reach. Requires GITHUB_WEBHOOK_BASE_URL (e.g. https://qevn.example.com/api/backend); never localhost."""
    base = os.getenv("GITHUB_WEBHOOK_BASE_URL", "").strip().rstrip("/")
    if not base or "localhost" in base or "127.0.0.1" in base:
        return None
    return f"{base}/github/webhook/{project_id}"


async def register_repo_webhook(s: AsyncSession, org_id: str, project_id: str, owner: str, repo: str, token: str | None) -> dict[str, Any]:
    """POST /repos/{owner}/{repo}/hooks with an HMAC secret. Falls back (never raises) to manual-webhook instructions."""
    import secrets
    url = webhook_public_url(project_id)
    if not token:
        return {"registered": False, "reason": "no_oauth_token", "message": "Connect GitHub (OAuth) to register the webhook automatically, or add it manually."}
    if not url:
        return {"registered": False, "reason": "no_public_url", "message": "Set GITHUB_WEBHOOK_BASE_URL to a public HTTPS URL to enable automatic webhooks."}
    secret = (await s.execute(text("SELECT webhook_secret FROM collab_projects WHERE id=:p"), {"p": project_id})).scalar() or secrets.token_hex(24)
    try:
        hook = await asyncio.to_thread(_gh_request, "POST", f"https://api.github.com/repos/{owner}/{repo}/hooks", token, {
            "name": "web", "active": True, "events": ["push", "pull_request"],
            "config": {"url": url, "content_type": "json", "secret": secret, "insecure_ssl": "0"}})
    except urllib.error.HTTPError as exc:
        return {"registered": False, "reason": f"github_{exc.code}", "message": "GitHub did not allow webhook creation (admin rights on the repository are required)."}
    except Exception:
        return {"registered": False, "reason": "unreachable", "message": "GitHub was unreachable; add the webhook manually."}
    await s.execute(text("UPDATE collab_projects SET webhook_secret=:sec, github_webhook_id=:hid WHERE id=:p"), {"sec": secret, "hid": hook.get("id"), "p": project_id})
    return {"registered": True, "hook_id": hook.get("id"), "url": url}
