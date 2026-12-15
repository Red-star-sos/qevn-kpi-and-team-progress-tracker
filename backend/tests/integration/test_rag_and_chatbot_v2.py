"""Integration tests: RAG indexer backfill, idempotency, chatbot v2 intents, and strict RBAC isolation."""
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
from app.services.rag_indexer import backfill_org_rag, index_source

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
async def rag_env(monkeypatch, tmp_path):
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
            await s.execute(text("INSERT INTO organizations(id, name, timezone) VALUES (:o, 'QEVN RAG Org', 'Asia/Kolkata')"), {"o": org_id})
            adm_role = (await s.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'super_admin', 'Super Admin', true) RETURNING id"), {"o": org_id})).scalar_one()
            emp_role = (await s.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'employee', 'Employee', false) RETURNING id"), {"o": org_id})).scalar_one()
            for mod in ("org", "roles", "cycles", "goals", "tasks", "attendance", "reports", "audit"):
                for act in ("view", "create", "edit", "delete", "assign", "approve", "export"):
                    await s.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'org_wide') ON CONFLICT DO NOTHING"), {"r": adm_role, "m": mod, "a": act})
            for mod, act in [("tasks", "view"), ("goals", "view"), ("attendance", "view"), ("reports", "view")]:
                await s.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'self') ON CONFLICT DO NOTHING"), {"r": emp_role, "m": mod, "a": act})

            admin_id = (await s.execute(text("""
                INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title, timezone, status, onboarding_completed)
                VALUES (:o, :sub, 'admin@qevn.local', 'QEVN Local Admin', 'employee', 'Workspace Admin', 'Asia/Kolkata', 'active', true) RETURNING id
            """), {"o": org_id, "sub": admin_sub})).scalar_one()
            neha_id = (await s.execute(text("""
                INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title, timezone, status, onboarding_completed)
                VALUES (:o, :sub, 'neha.intern@qevn.local', 'Neha Verma', 'intern', 'Frontend Intern', 'Asia/Kolkata', 'active', true) RETURNING id
            """), {"o": org_id, "sub": neha_sub})).scalar_one()
            arjun_id = (await s.execute(text("""
                INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title, timezone, status, onboarding_completed)
                VALUES (:o, :sub, 'arjun.demo@qevn.local', 'Arjun Demo', 'intern', 'Backend Intern', 'Asia/Kolkata', 'active', true) RETURNING id
            """), {"o": org_id, "sub": arjun_sub})).scalar_one()
            await s.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": admin_id, "r": adm_role})
            await s.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": neha_id, "r": emp_role})
            await s.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": arjun_id, "r": emp_role})

            # Seed tasks, cycle + KPI assignment without actual, EOD, manager note, project + git
            today = date.today()
            cycle_id = (await s.execute(text("""
                INSERT INTO goal_cycles(org_id, name, start_date, end_date, frequency, status)
                VALUES (:o, 'Q4 2026 Review', :sd, :ed, 'quarterly', 'active') RETURNING id
            """), {"o": org_id, "sd": today - timedelta(days=30), "ed": today + timedelta(days=30)})).scalar_one()

            tmpl_id = (await s.execute(text("INSERT INTO role_templates(org_id, key, name) VALUES (:o, 'intern_role', 'Intern Role') RETURNING id"), {"o": org_id})).scalar_one()
            ver_id = (await s.execute(text("INSERT INTO role_template_versions(template_id, version, status, created_by) VALUES (:t, 1, 'draft', :u) RETURNING id"), {"t": tmpl_id, "u": admin_id})).scalar_one()
            kra_id = (await s.execute(text("INSERT INTO kras(template_version_id, name, weight) VALUES (:v, 'Delivery', 100) RETURNING id"), {"v": ver_id})).scalar_one()
            kpi_id = (await s.execute(text("""
                INSERT INTO kpis(kra_id, name, metric_type, unit, direction, aggregation, cadence, weight, target)
                VALUES (:k, 'PR Turnaround', 'duration', 'hours', 'lower_is_better', 'average', 'weekly', 100, 12) RETURNING id
            """), {"k": kra_id})).scalar_one()
            await s.execute(text("UPDATE role_template_versions SET status='published' WHERE id=:v"), {"v": ver_id})
            await s.execute(text("""
                INSERT INTO cycle_kpi_assignments(cycle_id, user_id, kpi_id, template_version_id, effective_from, target, target_level, kpi_snapshot)
                VALUES (:c, :u, :k, :v, :sd, 12, 'standard', CAST(:snap AS jsonb))
            """), {"c": cycle_id, "u": neha_id, "k": kpi_id, "v": ver_id, "sd": today - timedelta(days=30), "snap": json.dumps({"kpi_name": "PR Turnaround", "direction": "lower_is_better", "aggregation": "average", "weight": 100})})

            await s.execute(text("""
                INSERT INTO tasks(org_id, title, description, status, priority, primary_owner_id, created_by, cycle_id, no_deadline_reason)
                VALUES (:o, 'Build SVG charts', 'Velocity graph task', 'in_progress', 'high', :u, :adm, :c, 'Sprint delivery')
            """), {"o": org_id, "u": neha_id, "adm": admin_id, "c": cycle_id})

            await s.execute(text("""
                INSERT INTO eod_updates(user_id, workday, body)
                VALUES (:u, :wd, CAST(:b AS jsonb))
            """), {"u": neha_id, "wd": today, "b": json.dumps({"accomplishments": "Finished preview card", "blockers": "Waiting on token", "next_priorities": "Ship RAG search"})})

            note_id = (await s.execute(text("""
                INSERT INTO manager_notes(subject_user_id, author_id, body)
                VALUES (:sub, :adm, 'RBAC_TEST_SECRET_MANAGER_NOTE_XYZ123') RETURNING id
            """), {"sub": neha_id, "adm": admin_id})).scalar_one()

            proj_id = (await s.execute(text("""
                INSERT INTO collab_projects(org_id, name, description, created_by)
                VALUES (:o, 'Core Sync', 'Workspace', :adm) RETURNING id
            """), {"o": org_id, "adm": admin_id})).scalar_one()
            await s.execute(text("""
                INSERT INTO project_git_activities(org_id, project_id, user_id, event_type, external_id, title, author_name, branch, commits_count)
                VALUES (:o, :p, :u, 'commit', 'sha-rag-001', 'feat: telemetry widget', 'Arjun Demo', 'main', 1)
            """), {"o": org_id, "p": proj_id, "u": arjun_id})

    yield {
        "org_id": org_id,
        "admin_token": issue_user_token(admin_sub),
        "neha_token": issue_user_token(neha_sub),
        "note_id": str(note_id),
        "mk": mk,
    }
    await eng.dispose()


async def test_backfill_populates_knowledge_chunks_and_is_idempotent(rag_env):
    async with rag_env["mk"]() as s:
        r1 = await backfill_org_rag(s, rag_env["org_id"])
    assert r1["chunks_upserted"] >= 4

    async with rag_env["mk"]() as s:
        r2 = await backfill_org_rag(s, rag_env["org_id"])
    assert r2["chunks_upserted"] == r1["chunks_upserted"]

    async with rag_env["mk"]() as s:
        async with s.begin():
            cnt = (await s.execute(text("SELECT count(*) FROM knowledge_chunks WHERE org_id=:o"), {"o": rag_env["org_id"]})).scalar()
    assert cnt == r2["chunks_upserted"]


async def test_chatbot_scorecard_compare_eod_profile_intents(rag_env):
    hdr = {"Authorization": f"Bearer {rag_env['admin_token']}"}
    c1, b1 = await _asgi_json("/assistant/ask", "POST", {"message": "Why is our Q4 cycle scorecard incomplete and how do we fix it?"}, headers=hdr)
    assert c1 == 200 and b1["intent"] == "scorecard", b1

    c2, b2 = await _asgi_json("/assistant/ask", "POST", {"message": "Compare Arjun and Neha commits and tasks this week"}, headers=hdr)
    assert c2 == 200 and b2["intent"] == "compare", b2

    c3, b3 = await _asgi_json("/assistant/ask", "POST", {"message": "Show me EOD updates and blockers from the team"}, headers=hdr)
    assert c3 == 200 and b3["intent"] in ("eod", "blockers"), b3

    c4, b4 = await _asgi_json("/assistant/ask", "POST", {"message": "Can I set up my profile and GitHub?"}, headers={"Authorization": f"Bearer {rag_env['neha_token']}"})
    assert c4 == 200 and b4["intent"] == "profile", b4


async def test_chatbot_rbac_intern_cannot_see_private_manager_note_and_search_works(rag_env):
    async with rag_env["mk"]() as s:
        await backfill_org_rag(s, rag_env["org_id"])
        await index_source(s, rag_env["org_id"], "manager_note", rag_env["note_id"])

    # Admin CAN find manager note via RAG search
    c_adm, b_adm = await _asgi_json("/assistant/ask", "POST", {"message": "RBAC_TEST_SECRET_MANAGER_NOTE_XYZ123"}, headers={"Authorization": f"Bearer {rag_env['admin_token']}"})
    assert c_adm == 200 and b_adm["intent"] == "search", b_adm
    assert "RBAC_TEST_SECRET_MANAGER_NOTE_XYZ123" in json.dumps(b_adm)

    # Intern CANNOT retrieve private manager note via RAG search
    c_int, b_int = await _asgi_json("/assistant/ask", "POST", {"message": "RBAC_TEST_SECRET_MANAGER_NOTE_XYZ123"}, headers={"Authorization": f"Bearer {rag_env['neha_token']}"})
    assert c_int == 200, b_int
    combined = json.dumps(b_int)
    assert "RBAC_TEST_SECRET_MANAGER_NOTE_XYZ123" not in combined

    # Intern CAN retrieve owned/team item via RAG search fallback (query without keyword 'task')
    c_task, b_task = await _asgi_json("/assistant/ask", "POST", {"message": "Velocity graph SVG charts"}, headers={"Authorization": f"Bearer {rag_env['neha_token']}"})
    assert c_task == 200 and b_task["intent"] == "search", b_task
    assert "Build SVG charts" in json.dumps(b_task)
