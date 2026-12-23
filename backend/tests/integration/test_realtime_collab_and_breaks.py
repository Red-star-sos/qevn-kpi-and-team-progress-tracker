"""Integration tests for login auto-start, break reason + admin notification, task assigning, live pulse, and Team Collaboration hub."""
from __future__ import annotations

import json
import os
import uuid

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api import deps
from app.api.auth import hash_password, issue_user_token
from app.main import app

URL = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="DATABASE_URL not set")


def _generate_rsa_pair():
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = priv.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    pub_pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()
    return priv_pem, pub_pem


async def _asgi_json(
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict | list]:
    raw_body = json.dumps(body).encode() if body is not None else b""
    headers = [(b"host", b"testserver")]
    if token:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    if body is not None:
        headers.append((b"content-type", b"application/json"))
    if extra_headers:
        for k, v in extra_headers.items():
            headers.append((k.lower().encode(), v.encode()))

    raw_path, _, query = path.partition("?")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": raw_path,
        "raw_path": raw_path.encode(),
        "query_string": query.encode(),
        "headers": headers,
    }
    sent = False
    status_code = 500
    chunks: list[bytes] = []

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": raw_body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(msg):
        nonlocal status_code
        if msg["type"] == "http.response.start":
            status_code = msg["status"]
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))

    await app(scope, receive, send)
    payload_bytes = b"".join(chunks)
    return status_code, (json.loads(payload_bytes.decode()) if payload_bytes else {})


@pytest.fixture
async def collab_env(monkeypatch, tmp_path):
    priv_pem, pub_pem = _generate_rsa_pair()
    key_file = tmp_path / "test_priv.pem"
    key_file.write_text(priv_pem, encoding="utf-8")

    monkeypatch.setenv("JWT_PUBLIC_KEY", pub_pem)
    monkeypatch.setenv("JWT_AUDIENCE", "qevn-test")
    monkeypatch.setenv("JWT_ISSUER", "qevn-test")
    monkeypatch.setenv("QEVN_ENV", "local")
    monkeypatch.setenv("QEVN_LOCAL_DEV_AUTH", "true")
    monkeypatch.setenv("LOCAL_JWT_PRIVATE_KEY_PATH", str(key_file))

    eng = create_async_engine(URL, poolclass=NullPool)
    mk = async_sessionmaker(eng, expire_on_commit=False, autobegin=False)
    monkeypatch.setattr(deps, "engine", eng)
    monkeypatch.setattr(deps, "SessionLocal", mk)

    ids: dict[str, str] = {}
    async with eng.begin() as c:
        org_id = (await c.execute(text("INSERT INTO organizations(name, timezone) VALUES (:n, 'Asia/Kolkata') RETURNING id"), {"n": f"CollabTest-{uuid.uuid4().hex[:6]}"})).scalar_one()
        ids["org"] = str(org_id)
        await c.execute(
            text("INSERT INTO attendance_policies(org_id, group_key, workdays, auto_start, stale_after_seconds) VALUES (:o, 'default', '{1,2,3,4,5,6,7}', true, 300)"),
            {"o": org_id},
        )
        adm_role = (await c.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'super_admin', 'Super Admin', true) RETURNING id"), {"o": org_id})).scalar_one()
        emp_role = (await c.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'employee', 'Employee', false) RETURNING id"), {"o": org_id})).scalar_one()
        for mod in ("org", "roles", "cycles", "goals", "tasks", "attendance", "reports", "audit"):
            for act in ("view", "create", "edit", "delete", "assign", "approve", "export"):
                await c.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'org_wide') ON CONFLICT DO NOTHING"), {"r": adm_role, "m": mod, "a": act})
        for mod, act in [("tasks", "view"), ("tasks", "edit"), ("attendance", "view"), ("attendance", "create"), ("reports", "view")]:
            await c.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'self') ON CONFLICT DO NOTHING"), {"r": emp_role, "m": mod, "a": act})

        pw_hash = hash_password("TestPass123!")
        adm_sub = f"sub-adm-{uuid.uuid4()}"
        int_sub = f"sub-int-{uuid.uuid4()}"
        dev_sub = f"sub-dev-{uuid.uuid4()}"

        adm_id = (await c.execute(
            text("INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title, timezone, status, password_hash) VALUES (:o, :s, :e, 'Admin Lead', 'employee', 'Admin', 'Asia/Kolkata', 'active', :ph) RETURNING id"),
            {"o": org_id, "s": adm_sub, "e": f"adm-{uuid.uuid4().hex[:6]}@test.io", "ph": pw_hash},
        )).scalar_one()
        int_id = (await c.execute(
            text("INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title, manager_id, timezone, status, password_hash) VALUES (:o, :s, :e, 'Maya Intern', 'intern', 'Engineering Intern', :mgr, 'Asia/Kolkata', 'active', :ph) RETURNING id"),
            {"o": org_id, "s": int_sub, "e": f"int-{uuid.uuid4().hex[:6]}@test.io", "mgr": adm_id, "ph": pw_hash},
        )).scalar_one()
        dev_id = (await c.execute(
            text("INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title, manager_id, timezone, status, password_hash) VALUES (:o, :s, :e, 'Liam Dev', 'employee', 'Backend Developer', :mgr, 'Asia/Kolkata', 'active', :ph) RETURNING id"),
            {"o": org_id, "s": dev_sub, "e": f"dev-{uuid.uuid4().hex[:6]}@test.io", "mgr": adm_id, "ph": pw_hash},
        )).scalar_one()

        ids["int_email"] = (await c.execute(text("SELECT email FROM users WHERE id=:u"), {"u": int_id})).scalar_one()
        ids["adm_id"] = str(adm_id)
        ids["int_id"] = str(int_id)
        ids["dev_id"] = str(dev_id)
        ids["adm_token"] = issue_user_token(adm_sub)
        ids["int_token"] = issue_user_token(int_sub)
        ids["dev_token"] = issue_user_token(dev_sub)

        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u, :r)"), {"u": adm_id, "r": adm_role})
        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u, :r)"), {"u": int_id, "r": emp_role})
        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u, :r)"), {"u": dev_id, "r": emp_role})

    yield ids
    await eng.dispose()


async def test_login_auto_start_break_reason_notifies_admin_and_task_collab(collab_env):
    ids = collab_env

    # 1. Intern logs in via password -> attendance session auto-starts automatically
    st_login, _ = await _asgi_json("POST", "/auth/login", body={"email": ids["int_email"], "password": "TestPass123!"})
    assert st_login == 200

    st_today, today = await _asgi_json("GET", "/attendance/today", token=ids["int_token"], extra_headers={"X-Device-Id": "qevn-web"})
    assert st_today == 200
    assert today["state"] == "working"

    # 2. Intern starts a Break with written reason -> Admin gets real notification & live pulse shows reason
    st_brk, brk = await _asgi_json(
        "POST",
        "/attendance/break/start",
        token=ids["int_token"],
        extra_headers={"Idempotency-Key": str(uuid.uuid4())},
        body={"device_id": "qevn-web", "break_type": "meal", "reason": "Lunch break until 2:00 PM"},
    )
    assert st_brk == 200
    assert brk["state"] == "on_break"
    assert brk["current_break_reason"] == "Lunch break until 2:00 PM"

    st_notifs, adm_notifs = await _asgi_json("GET", "/notifications", token=ids["adm_token"])
    assert st_notifs == 200
    brk_notifs = [n for n in adm_notifs if n["event"] == "attendance.break_started" and n["payload"].get("user_id") == ids["int_id"]]
    assert len(brk_notifs) >= 1
    assert "Lunch break until 2:00 PM" in brk_notifs[0]["payload"]["reason"]

    st_pulse, pulse = await _asgi_json("GET", "/reports/live-pulse", token=ids["adm_token"])
    assert st_pulse == 200
    int_presence = next(p for p in pulse["presence"] if p["user_id"] == ids["int_id"])
    assert int_presence["status"] == "on_break"
    assert int_presence["break_reason"] == "Lunch break until 2:00 PM"

    # 3. Admin loads /tasks/assignees and assigns a task with intern owner + dev contributor -> both notified
    st_ass, ass = await _asgi_json("GET", "/tasks/assignees", token=ids["adm_token"])
    assert st_ass == 200
    emp_types = {p["id"]: p["employment_type"] for p in ass["people"]}
    assert emp_types[ids["int_id"]] == "intern"
    assert emp_types[ids["dev_id"]] == "employee"

    st_task, task_res = await _asgi_json(
        "POST",
        "/tasks",
        token=ids["adm_token"],
        extra_headers={"Idempotency-Key": str(uuid.uuid4())},
        body={
            "title": "Build Real-Time Collaboration UI",
            "description": "Deliver project chat and milestones",
            "owner_id": ids["int_id"],
            "contributor_ids": [ids["dev_id"]],
            "no_deadline_reason": "Active sprint deliverable",
            "acceptance_items": ["Chat works", "Milestones update progress"],
        },
    )
    assert st_task == 201
    assert task_res["notified_count"] >= 2

    _, int_notifs = await _asgi_json("GET", "/notifications", token=ids["int_token"])
    assert any(n["event"] == "task.assigned" and n["payload"].get("title") == "Build Real-Time Collaboration UI" for n in int_notifs)

    # 4. Team Collaboration Hub: project, chat message (with admin badge), milestone, idea vote & promote
    st_projs, projs = await _asgi_json("GET", "/collab/projects", token=ids["adm_token"])
    assert st_projs == 200
    proj_id = projs[0]["id"]

    st_msg, _ = await _asgi_json(
        "POST",
        f"/collab/projects/{proj_id}/messages",
        token=ids["adm_token"],
        body={"channel": "general", "body": "Team, let us align on milestones today @all"},
    )
    assert st_msg == 201

    st_ms, _ = await _asgi_json(
        "POST",
        f"/collab/projects/{proj_id}/milestones",
        token=ids["adm_token"],
        body={"title": "Ship Team Chat MVP", "phase": "build", "status": "done", "owner_id": ids["dev_id"]},
    )
    assert st_ms == 201

    st_idea, idea = await _asgi_json(
        "POST",
        f"/collab/projects/{proj_id}/ideas",
        token=ids["int_token"],
        body={"title": "Add keyboard shortcut to jump channels", "category": "design"},
    )
    assert st_idea == 201

    st_prom, _ = await _asgi_json("POST", f"/collab/ideas/{idea['id']}/promote", token=ids["adm_token"])
    assert st_prom == 200

    st_ws, ws = await _asgi_json("GET", f"/collab/projects/{proj_id}/workspace", token=ids["int_token"])
    assert st_ws == 200
    adm_msgs = [m for m in ws["messages"] if "align on milestones today" in m["body"]]
    assert adm_msgs and adm_msgs[0]["author_is_admin"] is True
    assert any(m["title"] == "Add keyboard shortcut to jump channels" for m in ws["milestones"])
    # Break start must also automatically post a chat notice into the collab #general channel
    assert any("Break Notice" in m["body"] and "Lunch break until 2:00 PM" in m["body"] for m in ws["messages"])


async def test_github_project_process_analytics_team_tracker_and_break_chat(collab_env, monkeypatch):
    ids = collab_env

    # Prevent real outbound HTTP in offline/unit environment
    from app.api import reports as reports_mod
    from app.services import github_sync as gh_sync

    monkeypatch.setattr(
        reports_mod,
        "_fetch_gh_user",
        lambda username: {"login": username, "avatar_url": f"https://avatars.githubusercontent.com/{username}", "html_url": f"https://github.com/{username}"},
    )
    from datetime import datetime as _dt, timezone as _tz
    now_iso = _dt.now(_tz.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")   # must sit inside the 7-day analytics window
    monkeypatch.setattr(
        gh_sync,
        "fetch_github_sync_sync",
        lambda owner, repo, token=None: {
            "meta": {"stars": 42, "open_issues": 3, "default_branch": "main", "language": "TypeScript", "description": "Core repo"},
            "commits": [
                {
                    "sha": "sha-demo-101",
                    "html_url": f"https://github.com/{owner}/{repo}/commit/sha-demo-101",
                    "author": {"login": "maya-demo"},
                    "commit": {"message": "Initial analytics graph", "author": {"name": "Maya Demo", "date": now_iso}},
                }
            ],
            "commit_details": {},
            "pulls": [
                {
                    "id": 9912,
                    "number": 12,
                    "title": "PR #12: Wire GitHub sync into project hub",
                    "state": "open",
                    "user": {"login": "liam-dev"},
                    "head": {"ref": "feat/github-sync"},
                    "html_url": f"https://github.com/{owner}/{repo}/pull/12",
                    "updated_at": now_iso,
                }
            ],
            "events": [],
        },
    )

    # 1. Connect developer's GitHub handle via /me/github
    st_gh, gh_me = await _asgi_json(
        "PATCH",
        "/me/github",
        token=ids["dev_token"],
        body={"github_username": "@liam-dev"},
    )
    assert st_gh == 200
    assert gh_me["github_username"] == "liam-dev"

    # 2. Add Project with public GitHub repository + initial working status
    st_cp, proj = await _asgi_json(
        "POST",
        "/collab/projects",
        token=ids["adm_token"],
        body={
            "name": "QEVN Platform Core",
            "description": "Primary repo tracking",
            "github_repo_url": "https://github.com/octocat/Hello-World",
            "process_status": "working",
        },
    )
    assert st_cp == 201
    assert f"{proj['github_owner']}/{proj['github_repo']}" == "octocat/Hello-World"
    assert proj["process_status"] == "working"
    proj_id = proj["id"]

    # 3. Record git push & commit directly + toggle process_status to stopped and inspect workspace analytics
    st_rec1, _ = await _asgi_json(
        "POST",
        f"/collab/projects/{proj_id}/github/record",
        token=ids["dev_token"],
        body={
            "event_type": "push",
            "title": "git push origin feat/analytics — Push commit metrics bar chart",
            "branch": "feat/analytics",
            "additions": 45,
            "deletions": 8,
        },
    )
    assert st_rec1 == 201

    st_rec2, _ = await _asgi_json(
        "POST",
        f"/collab/projects/{proj_id}/github/record",
        token=ids["int_token"],
        body={
            "event_type": "commit",
            "title": "Fix intern task assignment filter",
            "branch": "fix/intern-tasks",
            "additions": 22,
            "deletions": 4,
        },
    )
    assert st_rec2 == 201

    st_patch, patched = await _asgi_json(
        "PATCH",
        f"/collab/projects/{proj_id}",
        token=ids["adm_token"],
        body={"process_status": "stopped"},
    )
    assert st_patch == 200
    assert patched["process_status"] == "stopped"

    st_ws, ws = await _asgi_json("GET", f"/collab/projects/{proj_id}/workspace", token=ids["adm_token"])
    assert st_ws == 200
    assert ws["git_analytics"]["counts"]["commits"] >= 2
    assert ws["git_analytics"]["counts"]["pushes"] >= 1
    assert ws["git_analytics"]["counts"]["pulls"] >= 1
    assert len(ws["git_analytics"]["series"]) == 7
    assert len(ws["git_analytics"]["contributors"]) >= 2

    # 4. Admin assigns an intern a task -> Admin Team Tracker shows Dev & Intern attendance + assigned tasks
    st_t, _ = await _asgi_json(
        "POST",
        "/tasks",
        token=ids["adm_token"],
        extra_headers={"Idempotency-Key": str(uuid.uuid4())},
        body={
            "title": "Audit Intern Repo Sync",
            "description": "Verify commit analytics in tracker",
            "owner_id": ids["int_id"],
            "no_deadline_reason": "Ongoing sprint verification",
            "acceptance_items": ["Check commits"],
        },
    )
    assert st_t == 201

    st_trk, trk = await _asgi_json("GET", "/admin/team-tracker", token=ids["adm_token"])
    assert st_trk == 200
    intern_row = next(m for m in trk if m["user_id"] == ids["int_id"])
    assert intern_row["employment_type"] == "intern"
    assert any(t["title"] == "Audit Intern Repo Sync" for t in intern_row["tasks"])
    assert any(m["user_id"] == ids["dev_id"] and m["github_username"] == "liam-dev" for m in trk)

    # 5. Signup with explicit browser device_id auto-starts timer on that same device_id -> break start succeeds without device conflict
    su_email = f"signup-intern-{uuid.uuid4().hex[:6]}@test.io"
    st_su, su = await _asgi_json(
        "POST",
        "/auth/signup",
        body={
            "name": "Zoe NewIntern",
            "email": su_email,
            "password": "SignupPass123!",
            "confirm_password": "SignupPass123!",
            "passcode": "003",
            "org_id": ids["org"],
            "device_id": "tab-su-1",
        },
    )
    assert st_su == 201
    st_su_today, su_today = await _asgi_json("GET", "/attendance/today", token=su["token"], extra_headers={"X-Device-Id": "tab-su-1"})
    assert st_su_today == 200
    assert su_today["state"] == "working"
    assert su_today["active_device_id"] == "tab-su-1"

    st_su_brk, su_brk = await _asgi_json(
        "POST",
        "/attendance/break/start",
        token=su["token"],
        extra_headers={"Idempotency-Key": str(uuid.uuid4())},
        body={"device_id": "tab-su-1", "break_type": "short", "reason": "Tea break for 10 mins"},
    )
    assert st_su_brk == 200
    assert su_brk["state"] == "on_break"
    assert su_brk["current_break_reason"] == "Tea break for 10 mins"

    # Admin sees break popup notice posted into chat as well
    _, ws_after = await _asgi_json("GET", f"/collab/projects/{proj_id}/workspace", token=ids["adm_token"])
    assert any("Zoe NewIntern" in m["body"] and "Tea break for 10 mins" in m["body"] for m in ws_after["messages"])


async def test_dedicated_github_connect_webhook_and_admin_only_analytics(collab_env, monkeypatch):
    import hashlib
    import hmac
    from app.api import reports as reports_mod
    from app.services import github_sync as gh_sync

    ids = collab_env
    from datetime import datetime as _dt2, timezone as _tz2
    now_iso = _dt2.now(_tz2.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")   # keep inside the 7-day analytics window
    monkeypatch.setattr(
        reports_mod,
        "_fetch_gh_user",
        lambda username: {"login": username, "avatar_url": f"https://avatars.githubusercontent.com/{username}", "html_url": f"https://github.com/{username}"},
    )
    monkeypatch.setattr(
        gh_sync,
        "fetch_github_sync_sync",
        lambda owner, repo, token=None: {
            "meta": {"stars": 18, "open_issues": 2, "default_branch": "main", "language": "Python", "description": "Live Sync Repo"},
            "commits": [
                {
                    "sha": "abc111222333444",
                    "html_url": f"https://github.com/{owner}/{repo}/commit/abc111222333444",
                    "author": {"login": "maya-intern-gh"},
                    "commit": {"message": "feat: add SVG chart components", "author": {"name": "Maya Intern", "date": now_iso}},
                }
            ],
            "commit_details": {
                "abc111222333444": {
                    "additions": 140,
                    "deletions": 18,
                    "files_changed": 2,
                    "changed_files": ["frontend/DashboardView.tsx", "frontend/style.css"],
                }
            },
            "pulls": [],
            "events": [],
        },
    )

    # 1. Intern connects their GitHub handle
    st_i, _ = await _asgi_json("PATCH", "/me/github", token=ids["int_token"], body={"github_username": "maya-intern-gh"})
    assert st_i == 200

    # 2. Admin connects real GitHub repo via dedicated POST /github/connect-repo with webhook secret
    secret = "qevn-hook-secret"
    st_conn, conn_res = await _asgi_json(
        "POST",
        "/github/connect-repo",
        token=ids["adm_token"],
        body={
            "name": "QEVN Intern Tracker Repo",
            "github_repo_url": "https://github.com/octocat/Spoon-Knife",
            "process_status": "working",
            "webhook_secret": secret,
        },
    )
    assert st_conn == 201
    proj_id = conn_res["project"]["id"]
    assert conn_res["webhook_path"] == f"/github/webhook/{proj_id}"
    assert conn_res["sync"]["synced"] == 1, conn_res["sync"]

    # 3. Webhook signature check rejects bad signature (401) and accepts valid HMAC SHA-256 push payload
    wh_payload = {
        "ref": "refs/heads/feat/intern-graph",
        "after": "999888777666555",
        "sender": {"login": "maya-intern-gh"},
        "pusher": {"name": "maya-intern-gh", "email": ids["int_email"]},
        "repository": {"full_name": "octocat/Spoon-Knife", "html_url": "https://github.com/octocat/Spoon-Knife"},
        "commits": [
            {
                "id": "whc000111222333",
                "message": "fix: wire webhook changed_files tracking",
                "timestamp": now_iso,
                "url": "https://github.com/octocat/Spoon-Knife/commit/whc000111222333",
                "author": {"name": "Maya Intern", "username": "maya-intern-gh", "email": ids["int_email"]},
                "added": ["backend/app/api/github.py"],
                "modified": ["backend/worker.py"],
                "removed": [],
            }
        ],
    }
    raw_bytes = json.dumps(wh_payload).encode("utf-8")
    st_bad, _ = await _asgi_json(
        "POST",
        f"/github/webhook/{proj_id}",
        body=wh_payload,
        extra_headers={"X-GitHub-Event": "push", "X-Hub-Signature-256": "sha256=deadbeef"},
    )
    assert st_bad == 401

    sig = "sha256=" + hmac.new(secret.encode("utf-8"), raw_bytes, hashlib.sha256).hexdigest()
    # Send exact raw_bytes via body=wh_payload using deterministic dumps matching _asgi_json
    sig_match = "sha256=" + hmac.new(secret.encode("utf-8"), json.dumps(wh_payload).encode(), hashlib.sha256).hexdigest()
    st_ok, ok_res = await _asgi_json(
        "POST",
        f"/github/webhook/{proj_id}",
        body=wh_payload,
        extra_headers={"X-GitHub-Event": "push", "X-Hub-Signature-256": sig_match},
    )
    assert st_ok == 200
    assert ok_res["recorded"] == 2  # 1 push + 1 commit

    # 4. Intern calls GET /github/analytics -> gets their graphical work data, but admin_analytics is None; GET /github/admin-analytics -> 403
    st_int_ga, int_ga = await _asgi_json("GET", "/github/analytics?days=7", token=ids["int_token"])
    assert st_int_ga == 200
    assert int_ga["is_admin"] is False
    assert int_ga["admin_analytics"] is None
    assert int_ga["personal_work"]["counts"]["commits"] == 2
    assert int_ga["personal_work"]["counts"]["pushes"] == 1
    assert int_ga["personal_work"]["counts"]["files_changed"] == 4
    assert len(int_ga["personal_work"]["series"]) == 7

    st_int_adm, _ = await _asgi_json("GET", "/github/admin-analytics", token=ids["int_token"])
    assert st_int_adm == 403

    # 5. Admin calls GET /github/analytics & GET /github/admin-analytics -> full intern breakdown with commits, pushes, files changed
    st_adm_ga, adm_ga = await _asgi_json("GET", "/github/admin-analytics?days=7", token=ids["adm_token"])
    assert st_adm_ga == 200
    assert adm_ga["is_admin"] is True
    assert adm_ga["admin_analytics"]["totals"]["intern_commits"] == 2
    assert adm_ga["admin_analytics"]["totals"]["intern_pushes"] == 1
    intern_rec = next(r for r in adm_ga["admin_analytics"]["intern_records"] if r["user_id"] == ids["int_id"])
    assert intern_rec["commits"] == 2
    assert intern_rec["pushes"] == 1
    assert intern_rec["additions"] == 140
    assert intern_rec["files_changed"] == 4
    assert any("backend/app/api/github.py" in (rc.get("changed_files") or []) for rc in intern_rec["recent_changes"])


