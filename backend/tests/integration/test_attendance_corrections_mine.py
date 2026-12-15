"""Integration tests for self-service GET /attendance/corrections/mine isolation and approver metadata."""
from __future__ import annotations

import json
import os
import uuid
from datetime import date, timedelta

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api import deps
from app.api.auth import issue_user_token
from app.main import app

URL = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="DATABASE_URL not set")


def _generate_rsa_pair():
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    pub_pem = priv.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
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
async def corr_mine_env(monkeypatch, tmp_path):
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
        org_id = (await c.execute(text("INSERT INTO organizations(name, timezone) VALUES (:n, 'Asia/Kolkata') RETURNING id"), {"n": f"CorrMine-{uuid.uuid4().hex[:6]}"})).scalar_one()
        adm_role = (await c.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'super_admin', 'Super Admin', true) RETURNING id"), {"o": org_id})).scalar_one()
        emp_role = (await c.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'employee', 'Employee', false) RETURNING id"), {"o": org_id})).scalar_one()
        for act in ("view", "create", "approve"):
            await c.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,'attendance',:a,'org_wide') ON CONFLICT DO NOTHING"), {"r": adm_role, "a": act})
        for act in ("view", "create"):
            await c.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,'attendance',:a,'self') ON CONFLICT DO NOTHING"), {"r": emp_role, "a": act})

        adm_sub = f"sub-adm-{uuid.uuid4()}"
        u1_sub = f"sub-u1-{uuid.uuid4()}"
        u2_sub = f"sub-u2-{uuid.uuid4()}"
        adm_id = (await c.execute(text("INSERT INTO users(org_id, auth_subject, email, name, employment_type, status) VALUES (:o, :s, :e, 'Admin Approver', 'employee', 'active') RETURNING id"), {"o": org_id, "s": adm_sub, "e": f"a-{uuid.uuid4().hex[:5]}@test.io"})).scalar_one()
        u1_id = (await c.execute(text("INSERT INTO users(org_id, auth_subject, email, name, employment_type, manager_id, status) VALUES (:o, :s, :e, 'Intern Alpha', 'intern', :m, 'active') RETURNING id"), {"o": org_id, "s": u1_sub, "e": f"u1-{uuid.uuid4().hex[:5]}@test.io", "m": adm_id})).scalar_one()
        u2_id = (await c.execute(text("INSERT INTO users(org_id, auth_subject, email, name, employment_type, manager_id, status) VALUES (:o, :s, :e, 'Intern Beta', 'intern', :m, 'active') RETURNING id"), {"o": org_id, "s": u2_sub, "e": f"u2-{uuid.uuid4().hex[:5]}@test.io", "m": adm_id})).scalar_one()
        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": adm_id, "r": adm_role})
        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": u1_id, "r": emp_role})
        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": u2_id, "r": emp_role})

        ids["adm_token"] = issue_user_token(adm_sub)
        ids["u1_token"] = issue_user_token(u1_sub)
        ids["u2_token"] = issue_user_token(u2_sub)

    yield ids
    await eng.dispose()


async def test_attendance_corrections_mine_returns_only_caller_records_with_approver_fields(corr_mine_env):
    ids = corr_mine_env
    day = (date.today() - timedelta(days=1)).isoformat()

    # Both interns submit attendance corrections; neither has attendance:approve
    st1, c1 = await _asgi_json(
        "POST",
        "/attendance/corrections",
        token=ids["u1_token"],
        extra_headers={"Idempotency-Key": str(uuid.uuid4())},
        body={"workday": day, "delta_work_seconds": 1800, "reason": "Alpha forgot to click Resume Work"},
    )
    assert st1 == 201

    st2, c2 = await _asgi_json(
        "POST",
        "/attendance/corrections",
        token=ids["u2_token"],
        extra_headers={"Idempotency-Key": str(uuid.uuid4())},
        body={"workday": day, "delta_work_seconds": 900, "reason": "Beta had network drop"},
    )
    assert st2 == 201

    # Regular intern still gets 403 on org-wide /corrections/history
    st_forb, _ = await _asgi_json("GET", "/attendance/corrections/history", token=ids["u1_token"])
    assert st_forb == 403

    # Admin approves Intern Alpha's request
    st_dec, _ = await _asgi_json(
        "POST",
        f"/attendance/corrections/{c1['id']}/decision",
        token=ids["adm_token"],
        extra_headers={"Idempotency-Key": str(uuid.uuid4())},
        body={"approve": True, "reason": "Verified commit log for missed 30 mins"},
    )
    assert st_dec == 200

    # Intern Alpha calls GET /attendance/corrections/mine -> sees only Alpha's approved row with approver details
    st_m1, mine1 = await _asgi_json("GET", "/attendance/corrections/mine", token=ids["u1_token"])
    assert st_m1 == 200
    assert len(mine1) == 1
    assert mine1[0]["id"] == c1["id"]
    assert mine1[0]["status"] == "approved"
    assert mine1[0]["approver_name"] == "Admin Approver"
    assert mine1[0]["decision_reason"] == "Verified commit log for missed 30 mins"
    assert mine1[0]["decided_at"] is not None

    # Intern Beta calls GET /attendance/corrections/mine -> sees only Beta's pending row, never Alpha's
    st_m2, mine2 = await _asgi_json("GET", "/attendance/corrections/mine", token=ids["u2_token"])
    assert st_m2 == 200
    assert len(mine2) == 1
    assert mine2[0]["id"] == c2["id"]
    assert mine2[0]["status"] == "pending"
    assert mine2[0]["approver_name"] is None
