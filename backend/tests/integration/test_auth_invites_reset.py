"""Integration tests for SaaS team invites, invite revocation/acceptance, and single-use password reset flows."""
from __future__ import annotations

import json
import os
import re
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
from app.services import mailer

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
async def invite_reset_env(monkeypatch, tmp_path):
    priv_pem, pub_pem = _generate_rsa_pair()
    key_file = tmp_path / "test_priv.pem"
    key_file.write_text(priv_pem, encoding="utf-8")

    monkeypatch.setenv("JWT_PUBLIC_KEY", pub_pem)
    monkeypatch.setenv("JWT_AUDIENCE", "qevn-test")
    monkeypatch.setenv("JWT_ISSUER", "qevn-test")
    monkeypatch.setenv("QEVN_ENV", "local")
    monkeypatch.setenv("QEVN_LOCAL_DEV_AUTH", "true")
    monkeypatch.setenv("LOCAL_JWT_PRIVATE_KEY_PATH", str(key_file))
    mailer.OUTBOX.clear()

    eng = create_async_engine(URL, poolclass=NullPool)
    mk = async_sessionmaker(eng, expire_on_commit=False, autobegin=False)
    monkeypatch.setattr(deps, "engine", eng)
    monkeypatch.setattr(deps, "SessionLocal", mk)

    ids: dict[str, str] = {}
    async with eng.begin() as c:
        org_id = (await c.execute(text("INSERT INTO organizations(name, timezone) VALUES (:n, 'Asia/Kolkata') RETURNING id"), {"n": f"InvReset-{uuid.uuid4().hex[:6]}"})).scalar_one()
        dept_id = (await c.execute(text("INSERT INTO departments(org_id, name) VALUES (:o, 'Engineering') RETURNING id"), {"o": org_id})).scalar_one()
        adm_role = (await c.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'super_admin', 'Super Admin', true) RETURNING id"), {"o": org_id})).scalar_one()
        emp_role = (await c.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'employee', 'Employee', false) RETURNING id"), {"o": org_id})).scalar_one()
        for mod in ("org", "roles", "attendance", "tasks", "reports"):
            for act in ("view", "create", "edit", "delete", "approve"):
                await c.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'org_wide') ON CONFLICT DO NOTHING"), {"r": adm_role, "m": mod, "a": act})
        for mod, act in [("tasks", "view"), ("attendance", "view"), ("attendance", "create")]:
            await c.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'self') ON CONFLICT DO NOTHING"), {"r": emp_role, "m": mod, "a": act})

        adm_sub = f"sub-adm-{uuid.uuid4()}"
        adm_id = (await c.execute(
            text("INSERT INTO users(org_id, auth_subject, email, name, employment_type, timezone, status, password_hash) VALUES (:o, :s, :e, 'Org Admin', 'employee', 'Asia/Kolkata', 'active', :ph) RETURNING id"),
            {"o": org_id, "s": adm_sub, "e": f"adm-{uuid.uuid4().hex[:6]}@test.io", "ph": hash_password("AdminPass123!")},
        )).scalar_one()
        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u, :r)"), {"u": adm_id, "r": adm_role})
        ids["org_id"] = str(org_id)
        ids["dept_id"] = str(dept_id)
        ids["emp_role_id"] = str(emp_role)
        ids["adm_role_id"] = str(adm_role)
        ids["adm_token"] = issue_user_token(adm_sub)

    yield ids
    await eng.dispose()


async def test_invites_lifecycle_revoke_and_accept(invite_reset_env):
    ids = invite_reset_env
    intern_email = f"neha-{uuid.uuid4().hex[:6]}@test.io"
    rev_email = f"revoke-{uuid.uuid4().hex[:6]}@test.io"

    # Super Admin role cannot be granted directly by invite
    st_sup, _ = await _asgi_json(
        "POST",
        "/auth/invites",
        token=ids["adm_token"],
        body={"email": intern_email, "role_id": ids["adm_role_id"], "employment_type": "intern"},
    )
    assert st_sup == 403

    # Create valid intern invite + second invite to revoke
    st_inv, inv = await _asgi_json(
        "POST",
        "/auth/invites",
        token=ids["adm_token"],
        body={
            "email": intern_email,
            "role_id": ids["emp_role_id"],
            "department_id": ids["dept_id"],
            "employment_type": "intern",
            "role_title": "Frontend Intern",
        },
    )
    assert st_inv == 201
    assert inv["employment_type"] == "intern"
    accept_url = inv["dev_accept_url"]
    tok = accept_url.split("token=")[-1]

    st_inv2, inv2 = await _asgi_json(
        "POST",
        "/auth/invites",
        token=ids["adm_token"],
        body={"email": rev_email, "role_id": ids["emp_role_id"], "employment_type": "employee"},
    )
    assert st_inv2 == 201
    tok2 = inv2["dev_accept_url"].split("token=")[-1]

    # List invites includes both pending invitations
    st_list, inv_list = await _asgi_json("GET", "/auth/invites", token=ids["adm_token"])
    assert st_list == 200
    assert any(r["email"] == intern_email and r["status"] == "pending" for r in inv_list)

    # Revoke second invite -> 204 and cannot be accepted
    st_del, _ = await _asgi_json("DELETE", f"/auth/invites/{inv2['id']}", token=ids["adm_token"])
    assert st_del == 204
    st_acc_rev, _ = await _asgi_json(
        "POST",
        "/auth/accept-invite",
        body={"token": tok2, "name": "Revoked User", "password": "StrongPassword123!"},
    )
    assert st_acc_rev == 400

    # Accept valid intern invite -> 201, single-use replay -> 400, and email/password login works
    st_acc, acc = await _asgi_json(
        "POST",
        "/auth/accept-invite",
        body={"token": tok, "name": "Neha Invite", "password": "InternPass123!", "device_id": "inv-tab-1"},
    )
    assert st_acc == 201
    assert acc["user"]["email"] == intern_email

    st_replay, _ = await _asgi_json(
        "POST",
        "/auth/accept-invite",
        body={"token": tok, "name": "Neha Again", "password": "InternPass123!"},
    )
    assert st_replay == 400

    st_login, login_res = await _asgi_json(
        "POST",
        "/auth/login",
        body={"email": intern_email, "password": "InternPass123!"},
    )
    assert st_login == 200
    assert login_res["user"]["email"] == intern_email


async def test_forgot_and_reset_password_single_use_and_expiry(invite_reset_env):
    ids = invite_reset_env
    user_email = f"reset-{uuid.uuid4().hex[:6]}@test.io"

    # Invite & accept user so password account exists
    st_i, inv = await _asgi_json(
        "POST",
        "/auth/invites",
        token=ids["adm_token"],
        body={"email": user_email, "role_id": ids["emp_role_id"], "employment_type": "employee"},
    )
    assert st_i == 201
    st_a, _ = await _asgi_json(
        "POST",
        "/auth/accept-invite",
        body={"token": inv["dev_accept_url"].split("token=")[-1], "name": "Reset Person", "password": "OldPassword123!"},
    )
    assert st_a == 201
    mailer.OUTBOX.clear()

    # Unknown email still returns 200 (non-enumerating)
    st_unk, _ = await _asgi_json("POST", "/auth/forgot-password", body={"email": "nobody-here@test.io"})
    assert st_unk == 200

    # Wrong token fails with 400
    st_wrong, _ = await _asgi_json("POST", "/auth/reset-password", body={"token": "invalid-reset-token-123", "password": "NewPassword123!"})
    assert st_wrong == 400

    # Valid forgot-password emits reset link to dev outbox -> reset works once -> second attempt returns 400
    st_fp, _ = await _asgi_json("POST", "/auth/forgot-password", body={"email": user_email})
    assert st_fp == 200
    reset_mails = [m for m in mailer.OUTBOX if user_email in str(m.get("to", ""))]
    assert reset_mails
    last_mail = reset_mails[-1]
    match = re.search(r"token=([A-Za-z0-9_-]+)", str(last_mail.get("html", "")) + " " + str(last_mail.get("text", "")))
    assert match is not None
    reset_tok = match.group(1)

    st_rst, _ = await _asgi_json("POST", "/auth/reset-password", body={"token": reset_tok, "password": "UpdatedPass999!"})
    assert st_rst == 200

    st_rst_replay, _ = await _asgi_json("POST", "/auth/reset-password", body={"token": reset_tok, "password": "AnotherPass999!"})
    assert st_rst_replay == 400

    # Old password fails (401), new password succeeds (200)
    st_old, _ = await _asgi_json("POST", "/auth/login", body={"email": user_email, "password": "OldPassword123!"})
    assert st_old == 401
    st_new, _ = await _asgi_json("POST", "/auth/login", body={"email": user_email, "password": "UpdatedPass999!"})
    assert st_new == 200

    # Expired token rejected with 400
    st_fp2, _ = await _asgi_json("POST", "/auth/forgot-password", body={"email": user_email})
    assert st_fp2 == 200
    exp_mail = mailer.OUTBOX[-1]
    expired_match = re.search(r"token=([A-Za-z0-9_-]+)", str(exp_mail.get("html", "")) + " " + str(exp_mail.get("text", "")))
    exp_tok = expired_match.group(1)
    eng = create_async_engine(URL, poolclass=NullPool)
    async with eng.begin() as c:
        await c.execute(text("UPDATE email_tokens SET expires_at = now() - interval '5 minutes' WHERE purpose='reset_password'"))
    await eng.dispose()
    st_exp, _ = await _asgi_json("POST", "/auth/reset-password", body={"token": exp_tok, "password": "ExpiredPass123!"})
    assert st_exp == 400
