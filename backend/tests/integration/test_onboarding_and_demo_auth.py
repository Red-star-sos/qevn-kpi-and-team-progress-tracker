"""Integration tests: demo logins (001/002), signup password policy, onboarding & profile persistence."""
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
async def onboarding_env(monkeypatch, tmp_path):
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
    arjun_sub = f"local:arjun:{uuid.uuid4().hex[:6]}"

    async with mk() as s:
        async with s.begin():
            await s.execute(text("INSERT INTO organizations(id, name, timezone) VALUES (:o, 'QEVN Onboarding Test', 'Asia/Kolkata')"), {"o": org_id})
            adm_role = (await s.execute(
                text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'super_admin', 'Super Admin', true) RETURNING id"),
                {"o": org_id},
            )).scalar_one()
            emp_role = (await s.execute(
                text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'employee', 'Employee', false) RETURNING id"),
                {"o": org_id},
            )).scalar_one()
            for mod in ("org", "roles", "cycles", "goals", "tasks", "attendance", "reports", "audit"):
                for act in ("view", "create", "edit", "delete", "assign", "approve", "export"):
                    await s.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'org_wide') ON CONFLICT DO NOTHING"), {"r": adm_role, "m": mod, "a": act})
            for mod, act in [("tasks", "view"), ("tasks", "edit"), ("goals", "view"), ("attendance", "view"), ("attendance", "create"), ("reports", "view")]:
                await s.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'self') ON CONFLICT DO NOTHING"), {"r": emp_role, "m": mod, "a": act})

            admin_id = (await s.execute(text("""
                INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title, timezone, status, password_hash, auth_provider, onboarding_completed)
                VALUES (:o, :sub, 'admin@qevn.local', 'QEVN Local Admin', 'employee', 'Workspace Administrator', 'Asia/Kolkata', 'active', :pw, 'local', true)
                RETURNING id
            """), {"o": org_id, "sub": admin_sub, "pw": hash_password("001")})).scalar_one()
            neha_id = (await s.execute(text("""
                INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title, timezone, status, password_hash, auth_provider, onboarding_completed)
                VALUES (:o, :sub, 'neha.intern@qevn.local', 'Neha Verma', 'intern', '', 'Asia/Kolkata', 'active', :pw, 'local', false)
                RETURNING id
            """), {"o": org_id, "sub": neha_sub, "pw": hash_password("002")})).scalar_one()
            arjun_id = (await s.execute(text("""
                INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title, timezone, status, password_hash, auth_provider, onboarding_completed)
                VALUES (:o, :sub, 'arjun.demo@qevn.local', 'Arjun Demo', 'intern', 'Software Engineer Intern', 'Asia/Kolkata', 'active', :pw, 'local', true)
                RETURNING id
            """), {"o": org_id, "sub": arjun_sub, "pw": hash_password("002")})).scalar_one()

            await s.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": admin_id, "r": adm_role})
            await s.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": neha_id, "r": emp_role})
            await s.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": arjun_id, "r": emp_role})

    yield {
        "org_id": org_id,
        "admin_token": issue_user_token(admin_sub),
        "neha_token": issue_user_token(neha_sub),
        "neha_id": str(neha_id),
        "mk": mk,
    }
    await eng.dispose()


async def test_demo_admin_login_001(onboarding_env):
    code, body = await _asgi_json("/auth/login", "POST", {"email": "admin@qevn.local", "password": "001", "org_id": onboarding_env["org_id"]})
    assert code == 200, f"Expected 200, got {code}: {body}"
    assert body["user"]["email"] == "admin@qevn.local"
    assert len(body["token"].split(".")) == 3


async def test_demo_intern_login_002(onboarding_env):
    code, body = await _asgi_json("/auth/login", "POST", {"email": "neha.intern@qevn.local", "password": "002", "org_id": onboarding_env["org_id"]})
    assert code == 200, f"Expected 200, got {code}: {body}"
    assert body["user"]["email"] == "neha.intern@qevn.local"


async def test_demo_dev_login_002(onboarding_env):
    code, body = await _asgi_json("/auth/login", "POST", {"email": "arjun.demo@qevn.local", "password": "002", "org_id": onboarding_env["org_id"]})
    assert code == 200, f"Expected 200, got {code}: {body}"
    assert body["user"]["email"] == "arjun.demo@qevn.local"


async def test_password_only_login_local_and_prod_guard(onboarding_env, monkeypatch):
    code_adm, body_adm = await _asgi_json("/auth/login", "POST", {"password": "001", "org_id": onboarding_env["org_id"]})
    assert code_adm == 200, f"Expected 200 for local password-only 001, got {code_adm}: {body_adm}"
    assert body_adm["user"]["email"] == "admin@qevn.local"

    code_int, body_int = await _asgi_json("/auth/login", "POST", {"password": "002", "org_id": onboarding_env["org_id"]})
    assert code_int == 200, f"Expected 200 for local password-only 002, got {code_int}: {body_int}"
    assert body_int["user"]["email"] in ("neha.intern@qevn.local", "arjun.demo@qevn.local")

    monkeypatch.setenv("QEVN_ENV", "production")
    code_prod, _ = await _asgi_json("/auth/login", "POST", {"password": "001", "org_id": onboarding_env["org_id"]})
    assert code_prod == 422


async def test_signup_enforces_min_length(onboarding_env):
    code, body = await _asgi_json("/auth/signup", "POST", {
        "email": f"new+{uuid.uuid4().hex[:6]}@example.com",
        "password": "short",
        "name": "Test User",
        "org_id": onboarding_env["org_id"],
    })
    assert code == 422, f"Expected 422 for short password, got {code}: {body}"


async def test_me_onboarding_returns_steps_and_completes(onboarding_env):
    code, body = await _asgi_json("/me/onboarding", headers={"Authorization": f"Bearer {onboarding_env['neha_token']}"})
    assert code == 200, f"{code}: {body}"
    assert body["onboarding_completed"] is False
    steps_by_key = {s["key"]: s for s in body["steps"]}
    assert steps_by_key["identity"]["done"] is False

    c1, _ = await _asgi_json("/me/profile", "PATCH", {
        "name": "Neha Verma",
        "role_title": "Frontend Intern",
        "bio": "Building QEVN charts",
        "skills": ["React", "TypeScript"],
        "timezone": "Asia/Kolkata",
    }, headers={"Authorization": f"Bearer {onboarding_env['neha_token']}"})
    assert c1 == 200

    c2, b2 = await _asgi_json("/me/complete-profile", "POST", {}, headers={"Authorization": f"Bearer {onboarding_env['neha_token']}"})
    assert c2 == 200, f"{c2}: {b2}"
    assert b2["onboarding_completed"] is True

    c3, b3 = await _asgi_json("/me/onboarding", headers={"Authorization": f"Bearer {onboarding_env['neha_token']}"})
    assert c3 == 200 and b3["onboarding_completed"] is True
    assert {s["key"]: s["done"] for s in b3["steps"]}["identity"] is True


async def test_patch_me_profile_persists(onboarding_env):
    code, body = await _asgi_json("/me/profile", "PATCH", {
        "name": "Neha Verma",
        "role_title": "Frontend Intern",
        "bio": "Frontend intern at QEVN",
        "skills": ["React", "TypeScript"],
        "timezone": "Asia/Kolkata",
    }, headers={"Authorization": f"Bearer {onboarding_env['neha_token']}"})
    assert code == 200, f"{code}: {body}"

    async with onboarding_env["mk"]() as s:
        async with s.begin():
            row = (await s.execute(text("SELECT bio, skills, timezone FROM users WHERE id=:u"), {"u": onboarding_env["neha_id"]})).mappings().first()
    assert row["bio"] == "Frontend intern at QEVN"
    assert row["skills"] == ["React", "TypeScript"]
    assert row["timezone"] == "Asia/Kolkata"
