"""PostgreSQL integration tests for Better Auth JWT provisioning, verified email linking, and account security."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api import deps
from app.main import app
from app.services.jwks import kid_for_public_pem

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


def _sign_ba_jwt(priv_pem: str, pub_pem: str, *, sub: str, email: str, name: str, email_verified: bool) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": sub,
            "email": email,
            "name": name,
            "email_verified": email_verified,
            "iss": "qevn-test",
            "aud": "qevn-test",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=30)).timestamp()),
        },
        priv_pem,
        algorithm="RS256",
        headers={"kid": kid_for_public_pem(pub_pem)},
    )


@pytest.fixture
async def ba_env(monkeypatch, tmp_path):
    priv_pem, pub_pem = _generate_rsa_pair()
    key_file = tmp_path / "ba_priv.pem"
    key_file.write_text(priv_pem, encoding="utf-8")

    monkeypatch.setenv("JWT_PUBLIC_KEY", pub_pem)
    monkeypatch.setenv("JWT_AUDIENCE", "qevn-test")
    monkeypatch.setenv("JWT_ISSUER", "qevn-test")
    monkeypatch.setenv("QEVN_ENV", "local")
    monkeypatch.setenv("QEVN_LOCAL_DEV_AUTH", "true")
    monkeypatch.setenv("LOCAL_JWT_PRIVATE_KEY_PATH", str(key_file))
    monkeypatch.delenv("JWT_JWKS_URL", raising=False)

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

    yield eng, org_id, priv_pem, pub_pem
    await eng.dispose()


async def test_better_auth_verified_provisioning_and_unverified_guard(ba_env):
    eng, _org_id, priv_pem, pub_pem = ba_env
    ba_id = f"ba-user-{uuid.uuid4().hex[:8]}"
    email = f"ba-{uuid.uuid4().hex[:6]}@qevn.io"

    async with eng.begin() as c:
        await c.execute(
            text('INSERT INTO "ba_user"(id, name, email, "emailVerified") VALUES (:id, :nm, :em, false)'),
            {"id": ba_id, "nm": "Better Auth User", "em": email},
        )

    # 1. Unverified Better Auth user MUST be rejected with 401
    unverified_tok = _sign_ba_jwt(priv_pem, pub_pem, sub=ba_id, email=email, name="Better Auth User", email_verified=False)
    st_unv, _ = await _asgi_json("GET", "/me", token=unverified_tok)
    assert st_unv == 401

    # 2. Mark emailVerified=true -> verified JWT provisions QEVN user and allows /me + /auth/sync-login
    async with eng.begin() as c:
        await c.execute(text('UPDATE "ba_user" SET "emailVerified" = true WHERE id = :id'), {"id": ba_id})

    verified_tok = _sign_ba_jwt(priv_pem, pub_pem, sub=ba_id, email=email, name="Better Auth User", email_verified=True)
    # A verified but brand-new identity gets NO account until it presents a registration passcode
    st_gate, gate = await _asgi_json("GET", "/me", token=verified_tok)
    assert st_gate == 403 and gate["detail"]["code"] == "PASSCODE_REQUIRED"
    st_bad, _ = await _asgi_json("POST", "/auth/complete-signup", token=verified_tok, body={"passcode": "wrong-code"})
    assert st_bad == 403
    async with eng.begin() as c:
        assert (await c.execute(text("SELECT count(*) FROM users WHERE lower(email)=:e"), {"e": email})).scalar() == 0
    st_done, done = await _asgi_json("POST", "/auth/complete-signup", token=verified_tok, body={"passcode": "002"})
    assert st_done == 200
    assert done["detected_role"] == "developer" and done["dashboard_route"] == "/developer-dashboard"
    st_me, me_body = await _asgi_json("GET", "/me", token=verified_tok)
    assert st_me == 200
    assert me_body["user"]["email"] == email
    assert me_body["user"]["onboarding_completed"] is True

    st_sync, sync_body = await _asgi_json("POST", "/auth/sync-login", token=verified_tok)
    assert st_sync == 200
    assert sync_body["ok"] is True


async def test_better_auth_links_existing_verified_email_only(ba_env):
    eng, org_id, priv_pem, pub_pem = ba_env
    existing_email = f"dup-{uuid.uuid4().hex[:6]}@qevn.io"
    ba_id = f"ba-link-{uuid.uuid4().hex[:8]}"

    # Seed pre-existing active user (e.g. created earlier via password/invite)
    async with eng.begin() as c:
        uid = str(
            (
                await c.execute(
                    text("""
                        INSERT INTO users(org_id, auth_subject, email, name, employment_type, status)
                        VALUES (:o, :sub, :em, 'Existing User', 'employee', 'active')
                        RETURNING id
                    """),
                    {"o": org_id, "sub": f"email:{uuid.uuid4()}", "em": existing_email},
                )
            ).scalar()
        )
        await c.execute(
            text('INSERT INTO "ba_user"(id, name, email, "emailVerified") VALUES (:id, :nm, :em, true)'),
            {"id": ba_id, "nm": "Existing User", "em": existing_email},
        )

    tok = _sign_ba_jwt(priv_pem, pub_pem, sub=ba_id, email=existing_email, name="Existing User", email_verified=True)
    st, body = await _asgi_json("GET", "/me", token=tok)
    assert st == 200
    assert body["user"]["user_id"] == uid

    # Subsequent calls reuse the same user without creating duplicates
    async with eng.begin() as c:
        cnt = (await c.execute(text("SELECT count(*) FROM users WHERE lower(email) = :e"), {"e": existing_email})).scalar()
    assert cnt == 1
