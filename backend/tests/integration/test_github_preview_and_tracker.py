"""Integration tests: POST /github/preview-repo, GET /tasks/team-tracker (never 500), and RBAC."""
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
from app.api.auth import issue_user_token
from app.main import app
from app.services import github_sync as gh_sync

URL = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="DATABASE_URL not set")


def _generate_rsa_pair() -> tuple[str, str]:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    pub_pem = priv.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return priv_pem, pub_pem


async def _asgi_json(path: str, method: str = "GET", body: dict | None = None,
                     headers: dict | None = None) -> tuple[int, dict | list]:
    raw_body = json.dumps(body).encode() if body is not None else b""
    hdrs = [(b"host", b"testserver")]
    for k, v in (headers or {}).items():
        hdrs.append((k.lower().encode(), v.encode()))
    if body is not None:
        hdrs.append((b"content-type", b"application/json"))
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
        "headers": hdrs,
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
    payload = b"".join(chunks)
    if not payload:
        return status_code, {}
    try:
        return status_code, json.loads(payload.decode())
    except Exception:
        return status_code, {"_text": payload.decode(errors="replace")}


@pytest.fixture
async def github_preview_env(monkeypatch, tmp_path):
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

    org_id = str(uuid.uuid4())
    admin_sub = f"local:admin:{uuid.uuid4().hex[:6]}"
    neha_sub = f"local:neha:{uuid.uuid4().hex[:6]}"

    async with mk() as s:
        async with s.begin():
            await s.execute(text("INSERT INTO organizations(id, name, timezone) VALUES (:o, 'QEVN GH Preview Org', 'Asia/Kolkata')"), {"o": org_id})
            adm_role = (await s.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'super_admin', 'Super Admin', true) RETURNING id"), {"o": org_id})).scalar_one()
            emp_role = (await s.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'employee', 'Employee', false) RETURNING id"), {"o": org_id})).scalar_one()
            for mod in ("org", "roles", "cycles", "goals", "tasks", "attendance", "reports", "audit"):
                for act in ("view", "create", "edit", "delete", "assign", "approve", "export"):
                    await s.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'org_wide') ON CONFLICT DO NOTHING"), {"r": adm_role, "m": mod, "a": act})
            for mod, act in [("tasks", "view"), ("attendance", "view"), ("reports", "view")]:
                await s.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'self') ON CONFLICT DO NOTHING"), {"r": emp_role, "m": mod, "a": act})

            admin_id = (await s.execute(text("""
                INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title, timezone, status, onboarding_completed)
                VALUES (:o, :sub, 'admin@qevn.local', 'Admin', 'employee', 'Admin', 'Asia/Kolkata', 'active', true) RETURNING id
            """), {"o": org_id, "sub": admin_sub})).scalar_one()
            neha_id = (await s.execute(text("""
                INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title, timezone, status, onboarding_completed)
                VALUES (:o, :sub, 'neha.intern@qevn.local', 'Neha', 'intern', 'Intern', 'Asia/Kolkata', 'active', true) RETURNING id
            """), {"o": org_id, "sub": neha_sub})).scalar_one()
            await s.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": admin_id, "r": adm_role})
            await s.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": neha_id, "r": emp_role})

    yield {
        "org_id": org_id,
        "admin_token": issue_user_token(admin_sub),
        "neha_token": issue_user_token(neha_sub),
        "mk": mk,
    }
    await eng.dispose()


async def test_preview_repo_success_and_404_never_creates_project(github_preview_env, monkeypatch):
    def fake_ok(owner, repo, token=None):
        return {
            "repo_info": {
                "full_name": f"{owner}/{repo}",
                "description": "Demo repo",
                "default_branch": "main",
                "private": False,
                "stargazers_count": 42,
                "forks_count": 5,
                "open_issues_count": 2,
            },
            "commits": [{"sha": "abc1234567", "commit": {"message": "feat: add preview", "author": {"name": "Neha", "date": "2026-12-15T10:00:00Z"}}}],
            "pulls": [{"number": 12, "title": "PR preview", "state": "closed", "user": {"login": "neha"}, "created_at": "2026-12-15T09:00:00Z", "merged_at": "2026-12-15T09:30:00Z"}],
            "commit_details": {"abc1234567": {"additions": 10, "deletions": 2, "files_changed": 1}},
            "languages": {"TypeScript": 12000, "Python": 8000},
            "contributors": [{"login": "neha", "contributions": 9}],
            "rate_limit_remaining": 59,
        }

    monkeypatch.setattr(gh_sync, "fetch_github_sync_sync", fake_ok)
    import app.api.github as gh_api
    monkeypatch.setattr(gh_api, "fetch_github_sync_sync", fake_ok)

    code, body = await _asgi_json("/github/preview-repo", "POST", {"repo_url": "octocat/Hello-World"}, headers={"Authorization": f"Bearer {github_preview_env['admin_token']}"})
    assert code == 200, f"Expected 200, got {code}: {body}"
    assert body["full_name"] == "octocat/Hello-World"
    assert body["stars"] == 42
    assert len(body["recent_commits"]) == 1
    assert body["already_linked"] is False

    def fake_missing(owner, repo, token=None):
        raise RuntimeError("GitHub API returned HTTP 404: Not Found")

    monkeypatch.setattr(gh_sync, "fetch_github_sync_sync", fake_missing)
    monkeypatch.setattr(gh_api, "fetch_github_sync_sync", fake_missing)
    code_nf, body_nf = await _asgi_json("/github/preview-repo", "POST", {"repo_url": "nonexistent-owner-99999/nonexistent-repo-99999"}, headers={"Authorization": f"Bearer {github_preview_env['admin_token']}"})
    assert code_nf == 404, f"Expected 404, got {code_nf}: {body_nf}"

    async with github_preview_env["mk"]() as s:
        async with s.begin():
            cnt = (await s.execute(text("SELECT count(*) FROM collab_projects WHERE org_id=:o"), {"o": github_preview_env["org_id"]})).scalar()
    assert cnt == 0


async def test_preview_repo_422_on_invalid_url(github_preview_env):
    code, body = await _asgi_json("/github/preview-repo", "POST", {"repo_url": "not-a-valid-github-url-!!!"}, headers={"Authorization": f"Bearer {github_preview_env['admin_token']}"})
    assert code == 422, f"Expected 422, got {code}: {body}"


async def test_tasks_team_tracker_never_500_and_admin_tracker_200(github_preview_env):
    code, body = await _asgi_json("/tasks/team-tracker", headers={"Authorization": f"Bearer {github_preview_env['admin_token']}"})
    assert code in (404, 422), f"Expected 404 or 422 (never 500), got {code}: {body}"

    c_adm, b_adm = await _asgi_json("/admin/team-tracker", headers={"Authorization": f"Bearer {github_preview_env['admin_token']}"})
    assert c_adm == 200, f"Expected 200, got {c_adm}: {b_adm}"


async def test_github_admin_analytics_403_for_intern(github_preview_env):
    code, body = await _asgi_json("/github/admin-analytics", headers={"Authorization": f"Bearer {github_preview_env['neha_token']}"})
    assert code == 403, f"Expected 403 for intern, got {code}: {body}"
