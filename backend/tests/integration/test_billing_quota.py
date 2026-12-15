"""Integration tests for SaaS billing plans, sandbox checkout, seat quota enforcement (HTTP 402), and custom roles gate (HTTP 403)."""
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

URL = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="DATABASE_URL not set")


def _generate_rsa_pair():
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    pub_pem = priv.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return priv_pem, pub_pem


async def _asgi_json(method: str, path: str, *, token: str | None = None, body: dict | None = None) -> tuple[int, dict | list]:
    raw_body = json.dumps(body).encode() if body is not None else b""
    headers = [(b"host", b"testserver")]
    if token:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    if body is not None:
        headers.append((b"content-type", b"application/json"))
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
async def billing_env(monkeypatch, tmp_path):
    priv_pem, pub_pem = _generate_rsa_pair()
    key_file = tmp_path / "test_priv.pem"
    key_file.write_text(priv_pem, encoding="utf-8")

    monkeypatch.setenv("JWT_PUBLIC_KEY", pub_pem)
    monkeypatch.setenv("JWT_AUDIENCE", "qevn-test")
    monkeypatch.setenv("JWT_ISSUER", "qevn-test")
    monkeypatch.setenv("QEVN_ENV", "local")
    monkeypatch.setenv("QEVN_LOCAL_DEV_AUTH", "true")
    monkeypatch.setenv("LOCAL_JWT_PRIVATE_KEY_PATH", str(key_file))
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)

    eng = create_async_engine(URL, poolclass=NullPool)
    mk = async_sessionmaker(eng, expire_on_commit=False, autobegin=False)
    monkeypatch.setattr(deps, "engine", eng)
    monkeypatch.setattr(deps, "SessionLocal", mk)

    ids: dict[str, str] = {}
    async with eng.begin() as c:
        org_id = (await c.execute(text("INSERT INTO organizations(name, timezone) VALUES (:n, 'Asia/Kolkata') RETURNING id"), {"n": f"BillTest-{uuid.uuid4().hex[:6]}"})).scalar_one()
        adm_role = (await c.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'super_admin', 'Super Admin', true) RETURNING id"), {"o": org_id})).scalar_one()
        emp_role = (await c.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'employee', 'Employee', false) RETURNING id"), {"o": org_id})).scalar_one()
        for mod in ("org", "roles", "attendance", "tasks", "reports"):
            for act in ("view", "create", "edit", "delete"):
                await c.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'org_wide') ON CONFLICT DO NOTHING"), {"r": adm_role, "m": mod, "a": act})

        adm_sub = f"sub-adm-{uuid.uuid4()}"
        adm_id = (await c.execute(
            text("INSERT INTO users(org_id, auth_subject, email, name, employment_type, timezone, status) VALUES (:o, :s, :e, 'Billing Admin', 'employee', 'Asia/Kolkata', 'active') RETURNING id"),
            {"o": org_id, "s": adm_sub, "e": f"adm-{uuid.uuid4().hex[:6]}@test.io"},
        )).scalar_one()
        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u, :r)"), {"u": adm_id, "r": adm_role})

        # Seed 9 more active users -> 10 total active seats on Starter (max_active_seats = 10)
        for i in range(9):
            await c.execute(
                text("INSERT INTO users(org_id, auth_subject, email, name, employment_type, timezone, status) VALUES (:o, :s, :e, :nm, 'employee', 'Asia/Kolkata', 'active')"),
                {"o": org_id, "s": f"sub-m-{i}-{uuid.uuid4()}", "e": f"m{i}-{uuid.uuid4().hex[:5]}@test.io", "nm": f"Seat {i+2}"},
            )

        ids["org_id"] = str(org_id)
        ids["emp_role_id"] = str(emp_role)
        ids["adm_token"] = issue_user_token(adm_sub)

    yield ids
    await eng.dispose()


async def test_billing_plans_status_seat_quota_and_custom_roles_guard(billing_env):
    ids = billing_env

    st_pl, pl = await _asgi_json("GET", "/billing/plans", token=ids["adm_token"])
    assert st_pl == 200
    assert pl["current_plan"] == "starter"
    assert {p["key"] for p in pl["plans"]} >= {"starter", "growth", "enterprise"}

    st_st, status_data = await _asgi_json("GET", "/billing/status", token=ids["adm_token"])
    assert st_st == 200
    assert status_data["usage"]["seats"]["used"] == 10
    assert status_data["usage"]["seats"]["max"] == 10
    assert status_data["sandbox"] is True

    # 1. Custom roles blocked on Starter (custom_roles_enabled = false -> HTTP 403)
    st_cr, cr_err = await _asgi_json(
        "POST",
        "/admin/roles",
        token=ids["adm_token"],
        body={"key": "qa_lead", "name": "QA Lead", "description": "Custom QA role"},
    )
    assert st_cr == 403
    assert cr_err["detail"]["code"] == "PLAN_LIMIT_REACHED"

    # 2. 11th seat rejected on Starter with HTTP 402
    st_11, err_11 = await _asgi_json(
        "POST",
        "/admin/people",
        token=ids["adm_token"],
        body={
            "email": f"seat11-{uuid.uuid4().hex[:6]}@test.io",
            "name": "Eleventh Seat",
            "auth_subject": f"sub-11-{uuid.uuid4()}",
            "employment_type": "intern",
        },
    )
    assert st_11 == 402
    assert err_11["detail"]["code"] == "PLAN_LIMIT_REACHED"

    st_inv11, inv11_err = await _asgi_json(
        "POST",
        "/auth/invites",
        token=ids["adm_token"],
        body={"email": f"inv11-{uuid.uuid4().hex[:6]}@test.io", "role_id": ids["emp_role_id"], "employment_type": "intern"},
    )
    assert st_inv11 == 402
    assert inv11_err["detail"]["code"] == "PLAN_LIMIT_REACHED"

    # 3. Sandbox checkout upgrades plan to Growth -> 11th seat & custom role creation now succeed!
    st_co, co = await _asgi_json("POST", "/billing/checkout", token=ids["adm_token"], body={"plan_key": "growth"})
    assert st_co == 200
    assert co["mode"] == "sandbox"
    assert co["plan_key"] == "growth"

    st_11_ok, _ = await _asgi_json(
        "POST",
        "/auth/invites",
        token=ids["adm_token"],
        body={"email": f"inv11ok-{uuid.uuid4().hex[:6]}@test.io", "role_id": ids["emp_role_id"], "employment_type": "intern"},
    )
    assert st_11_ok == 201

    st_cr_ok, role_res = await _asgi_json(
        "POST",
        "/admin/roles",
        token=ids["adm_token"],
        body={"key": "qa_lead", "name": "QA Lead", "description": "Custom QA role"},
    )
    assert st_cr_ok == 201
    assert role_res["key"] == "qa_lead"
