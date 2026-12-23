"""PostgreSQL integration tests for self-service signup, password login, Google provisioning, and profile updates."""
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


async def _asgi_json(method: str, path: str, *, token: str | None = None, body: dict | None = None) -> tuple[int, dict]:
    raw_body = json.dumps(body).encode() if body is not None else b""
    headers = [(b"host", b"testserver")]
    if token:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    if body is not None:
        headers.append((b"content-type", b"application/json"))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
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
async def auth_env(monkeypatch, tmp_path):
    priv_pem, pub_pem = _generate_rsa_pair()
    key_file = tmp_path / "test_priv.pem"
    key_file.write_text(priv_pem, encoding="utf-8")

    monkeypatch.setenv("JWT_PUBLIC_KEY", pub_pem)
    monkeypatch.setenv("JWT_AUDIENCE", "qevn-test")
    monkeypatch.setenv("JWT_ISSUER", "qevn-test")
    monkeypatch.setenv("QEVN_ENV", "local")
    monkeypatch.setenv("QEVN_LOCAL_DEV_AUTH", "true")
    monkeypatch.setenv("LOCAL_JWT_PRIVATE_KEY_PATH", str(key_file))
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)

    fails: dict[str, int] = {}

    async def _count(keys):
        return max([fails.get(k, 0) for k in keys] or [0])

    async def _record(keys):
        for k in keys:
            fails[k] = fails.get(k, 0) + 1

    from app.api import auth as auth_mod
    monkeypatch.setattr(auth_mod, "_signup_failures", _count)
    monkeypatch.setattr(auth_mod, "_signup_record_failure", _record)

    eng = create_async_engine(URL, poolclass=NullPool)
    mk = async_sessionmaker(eng, expire_on_commit=False, autobegin=False)
    monkeypatch.setattr(deps, "engine", eng)
    monkeypatch.setattr(deps, "SessionLocal", mk)

    async with eng.begin() as c:
        org_id = str((await c.execute(text("INSERT INTO organizations(name) VALUES ('QEVN Local') RETURNING id"))).scalar())
        await c.execute(text("INSERT INTO attendance_policies(org_id, workdays, auto_start) VALUES (:o, '{1,2,3,4,5}', false)"), {"o": org_id})

    yield eng, org_id, monkeypatch
    await eng.dispose()


async def test_signup_join_org_and_password_login(auth_env):
    eng, org_id, _ = auth_env
    email = f"neha-{uuid.uuid4().hex[:6]}@qevn.io"

    st, su = await _asgi_json(
        "POST",
        "/auth/signup",
        body={
            "name": "Neha Kapoor",
            "email": email,
            "password": "StrongPassword!123",
            "confirm_password": "StrongPassword!123",
            "passcode": "002",
            "org_id": org_id,
        },
    )
    assert st == 201
    assert su["user"]["email"] == email
    assert len(su["token"].split(".")) == 3

    # Verify /me returns stored PostgreSQL profile with auth_provider='email' and has_password=True
    st_me, me = await _asgi_json("GET", "/me", token=su["token"])
    assert st_me == 200
    assert me["user"]["name"] == "Neha Kapoor"
    assert me["user"]["auth_provider"] == "email"
    assert me["user"]["has_password"] is True
    assert "Developer" in me["user"]["roles"]
    assert me["user"]["primary_role"] == "developer"

    # Duplicate email fails with 409
    st_dup, _ = await _asgi_json(
        "POST",
        "/auth/signup",
        body={"name": "Neha Dup", "email": email, "password": "StrongPassword!123", "confirm_password": "StrongPassword!123", "passcode": "002", "org_id": org_id},
    )
    assert st_dup == 409

    # Wrong password rejected 401; valid password accepted 200
    st_bad, _ = await _asgi_json("POST", "/auth/login", body={"email": email, "password": "wrong"})
    assert st_bad == 401

    st_ok, lg = await _asgi_json("POST", "/auth/login", body={"email": email, "password": "StrongPassword!123"})
    assert st_ok == 200
    assert len(lg["token"].split(".")) == 3

    # Update profile & password via PATCH /me/profile
    st_pf, pf = await _asgi_json(
        "PATCH",
        "/me/profile",
        token=lg["token"],
        body={"name": "Neha K.", "role_title": "Senior Analyst", "current_password": "StrongPassword!123", "new_password": "NewPassword!456"},
    )
    assert st_pf == 200 and pf["name"] == "Neha K."

    st_new_pw, _ = await _asgi_json("POST", "/auth/login", body={"email": email, "password": "NewPassword!456"})
    assert st_new_pw == 200


async def test_signup_admin_passcode_grants_super_admin_once(auth_env):
    _, org_id, _ = auth_env
    base = {"password": "FounderPassword!99", "confirm_password": "FounderPassword!99", "passcode": "001", "org_id": org_id}
    st, su = await _asgi_json("POST", "/auth/signup", body={**base, "name": "Founder Priya", "email": f"founder-{uuid.uuid4().hex[:6]}@acme.io"})
    assert st == 201, su
    assert su["detected_role"] == "admin" and su["dashboard_route"] == "/admin-dashboard"

    st_me, me = await _asgi_json("GET", "/me", token=su["token"])
    assert st_me == 200
    assert "Super Admin" in me["user"]["roles"]
    assert me["user"]["primary_role"] == "admin"

    # single-use admin passcode is now locked
    st2, _ = await _asgi_json("POST", "/auth/signup", body={**base, "name": "Second Admin", "email": f"second-{uuid.uuid4().hex[:6]}@acme.io"})
    assert st2 == 403


async def test_google_user_provisioning_and_prod_guard(auth_env):
    eng, _, monkeypatch = auth_env
    email = f"guser-{uuid.uuid4().hex[:6]}@gmail.com"

    # A NEW Google identity cannot join the shared workspace without a registration passcode
    st0, g0 = await _asgi_json("POST", "/auth/google", body={"dev_google": True, "name": "Dev Google User", "email": email})
    assert st0 == 403 and g0["detail"]["code"] == "PASSCODE_REQUIRED"
    st0b, _ = await _asgi_json("POST", "/auth/google", body={"dev_google": True, "name": "Dev Google User", "email": email, "passcode": "not-a-code"})
    assert st0b == 403
    async with eng.begin() as c:
        assert (await c.execute(text("SELECT count(*) FROM users WHERE lower(email)=:e"), {"e": email})).scalar() == 0

    # With the developer passcode the first Google sign-in creates an active PostgreSQL user with google_sub and avatar_url
    st1, g1 = await _asgi_json(
        "POST",
        "/auth/google",
        body={"dev_google": True, "name": "Dev Google User", "email": email, "avatar_url": "https://example.com/avatar.png", "passcode": "002"},
    )
    assert st1 == 200
    assert g1["user"]["primary_role"] == "developer" and g1["user"]["dashboard_route"] == "/developer-dashboard"
    assert g1["user"]["avatar_url"] == "https://example.com/avatar.png"

    st_me, me = await _asgi_json("GET", "/me", token=g1["token"])
    assert st_me == 200
    assert me["user"]["auth_provider"] == "google"
    assert me["user"]["avatar_url"] == "https://example.com/avatar.png"

    # Second Google sign-in reuses exact user without duplicate
    st2, g2 = await _asgi_json(
        "POST",
        "/auth/google",
        body={"dev_google": True, "name": "Dev Google User", "email": email},
    )
    assert st2 == 200
    assert g2["user"]["id"] == g1["user"]["id"]

    # Local dev Google sandbox is strictly disabled in production mode
    monkeypatch.setenv("QEVN_ENV", "production")
    st_prod, _ = await _asgi_json(
        "POST",
        "/auth/google",
        body={"dev_google": True, "name": "Blocked", "email": "blocked@gmail.com"},
    )
    assert st_prod == 403
