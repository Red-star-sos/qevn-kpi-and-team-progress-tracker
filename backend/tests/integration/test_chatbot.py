"""Integration tests for deterministic QEVN Assistant Chatbot intents, RBAC isolation, history, and commands."""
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
async def chatbot_env(monkeypatch, tmp_path):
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
        org_id = (await c.execute(text("INSERT INTO organizations(name, timezone) VALUES (:n, 'Asia/Kolkata') RETURNING id"), {"n": f"BotTest-{uuid.uuid4().hex[:6]}"})).scalar_one()
        adm_role = (await c.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'super_admin', 'Super Admin', true) RETURNING id"), {"o": org_id})).scalar_one()
        emp_role = (await c.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'employee', 'Employee', false) RETURNING id"), {"o": org_id})).scalar_one()
        for mod in ("org", "roles", "cycles", "goals", "tasks", "attendance", "reports", "audit"):
            for act in ("view", "create", "edit", "delete", "assign", "approve", "export"):
                await c.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'org_wide') ON CONFLICT DO NOTHING"), {"r": adm_role, "m": mod, "a": act})
        for mod, act in [("tasks", "view"), ("attendance", "view"), ("goals", "view"), ("reports", "view")]:
            await c.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'self') ON CONFLICT DO NOTHING"), {"r": emp_role, "m": mod, "a": act})

        adm_sub = f"sub-adm-{uuid.uuid4()}"
        int1_sub = f"sub-i1-{uuid.uuid4()}"
        int2_sub = f"sub-i2-{uuid.uuid4()}"
        adm_id = (await c.execute(text("INSERT INTO users(org_id, auth_subject, email, name, employment_type, status) VALUES (:o, :s, :e, 'Admin Lead', 'employee', 'active') RETURNING id"), {"o": org_id, "s": adm_sub, "e": f"a-{uuid.uuid4().hex[:5]}@test.io"})).scalar_one()
        int1_id = (await c.execute(text("INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title, manager_id, status, github_username) VALUES (:o, :s, :e, 'Neha Verma', 'intern', 'Frontend Intern', :m, 'active', 'neha-verma-dev') RETURNING id"), {"o": org_id, "s": int1_sub, "e": f"n-{uuid.uuid4().hex[:5]}@test.io", "m": adm_id})).scalar_one()
        int2_id = (await c.execute(text("INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title, manager_id, status, github_username) VALUES (:o, :s, :e, 'Rohan Mehta', 'intern', 'Backend Intern', :m, 'active', 'rohan-codes') RETURNING id"), {"o": org_id, "s": int2_sub, "e": f"r-{uuid.uuid4().hex[:5]}@test.io", "m": adm_id})).scalar_one()
        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": adm_id, "r": adm_role})
        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": int1_id, "r": emp_role})
        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": int2_id, "r": emp_role})

        # Tasks (one open for Neha, one submitted for Admin review)
        await c.execute(
            text("INSERT INTO tasks(org_id, title, description, status, priority, original_assignee_id, primary_owner_id, no_deadline_reason, created_by) VALUES (:o, 'Ship Chatbot UI Cards', 'Build structured reply cards', 'in_progress', 'high', :u, :u, 'Sprint work', :a)"),
            {"o": org_id, "u": int1_id, "a": adm_id},
        )
        await c.execute(
            text("INSERT INTO tasks(org_id, title, description, status, priority, original_assignee_id, primary_owner_id, no_deadline_reason, created_by) VALUES (:o, 'Verify Webhook Routes', 'Review HMAC check', 'submitted_for_review', 'medium', :u, :u, 'Sprint review', :a)"),
            {"o": org_id, "u": int2_id, "a": adm_id},
        )

        # Active break for Rohan so /team shows on_break + reason
        await c.execute(
            text("INSERT INTO attendance_segments(user_id, workday, kind, break_type, start_reason, started_at, device_id) VALUES (:u, current_date, 'break', 'meal', 'Lunch break until 1:30 PM', now() - interval '10 minutes', 'web-1')"),
            {"u": int2_id},
        )

        # Connected GitHub Project + commit activity
        proj_id = (await c.execute(
            text("INSERT INTO collab_projects(org_id, name, status, progress_pct, github_repo_url, github_owner, github_repo, process_status, created_by) VALUES (:o, 'QEVN Core Platform', 'active', 70, 'https://github.com/octocat/Hello-World', 'octocat', 'Hello-World', 'working', :a) RETURNING id"),
            {"o": org_id, "a": adm_id},
        )).scalar_one()
        await c.execute(
            text("INSERT INTO project_git_activities(project_id, org_id, event_type, external_id, sha, title, author_login, author_name, user_id, branch) VALUES (:p, :o, 'commit', 'c-neha-1', '111aaaa', 'feat: chart cards', 'neha-verma-dev', 'Neha Verma', :u, 'main')"),
            {"p": proj_id, "o": org_id, "u": int1_id},
        )

        # Active cycle + KPI forecast for Neha
        today = date.today()
        cyc_id = (await c.execute(
            text("INSERT INTO goal_cycles(org_id, name, start_date, end_date, frequency, status) VALUES (:o, 'Q4 2026 Bot Test', :s, :e, 'quarterly', 'active') RETURNING id"),
            {"o": org_id, "s": today - timedelta(days=30), "e": today + timedelta(days=30)},
        )).scalar_one()
        tpl_id = (await c.execute(text("INSERT INTO role_templates(org_id, key, name) VALUES (:o, 'fe-int', 'FE Intern') RETURNING id"), {"o": org_id})).scalar_one()
        ver_id = (await c.execute(text("INSERT INTO role_template_versions(template_id, version, purpose, status, effective_from, created_by) VALUES (:t, 1, 'FE delivery', 'draft', :d, :a) RETURNING id"), {"t": tpl_id, "d": today - timedelta(days=30), "a": adm_id})).scalar_one()
        kra_id = (await c.execute(text("INSERT INTO kras(template_version_id, name, weight, position) VALUES (:v, 'Frontend Quality', 100, 1) RETURNING id"), {"v": ver_id})).scalar_one()
        kpi_id = (await c.execute(text("INSERT INTO kpis(kra_id, name, metric_type, direction, unit, target, cadence, aggregation, weight, cap_pct) VALUES (:k, 'PR Velocity', 'number', 'higher_is_better', 'PRs', 10, 'quarterly', 'sum', 100, 120) RETURNING id"), {"k": kra_id})).scalar_one()
        await c.execute(text("UPDATE role_template_versions SET status='published' WHERE id=:v"), {"v": ver_id})
        ass_id = (await c.execute(
            text("INSERT INTO cycle_kpi_assignments(cycle_id, user_id, kpi_id, template_version_id, effective_from, target, target_level, kpi_snapshot) VALUES (:c, :u, :k, :v, :d, 10, 'template', CAST(:s AS jsonb)) RETURNING id"),
            {"c": cyc_id, "u": int1_id, "k": kpi_id, "v": ver_id, "d": today - timedelta(days=30), "s": json.dumps({"kpi_name": "PR Velocity", "kra_name": "Frontend Quality", "unit": "PRs"})},
        )).scalar_one()
        await c.execute(
            text("INSERT INTO kpi_forecasts(kpi_assignment_id, cycle_id, elapsed_fraction, working_days_elapsed, working_days_total, actual_to_date, projected_actual, raw_projected_attainment, projected_attainment, status, confidence, phasing_curve, calc_version) VALUES (:a, :c, 0.5, 22, 44, 6, 12, 120, 120, 'on_track', 'high', 'linear', 'v1')"),
            {"a": ass_id, "c": cyc_id},
        )

        ids["adm_token"] = issue_user_token(adm_sub)
        ids["int1_token"] = issue_user_token(int1_sub)
        ids["int2_token"] = issue_user_token(int2_sub)
        ids["proj_id"] = str(proj_id)

    yield ids
    await eng.dispose()


async def test_chatbot_intents_rbac_history_and_commands(chatbot_env):
    ids = chatbot_env

    # 1. /assistant/commands returns slash commands + default suggestions
    st_cmd, cmd_res = await _asgi_json("GET", "/assistant/commands", token=ids["int1_token"])
    assert st_cmd == 200
    assert any(c["command"] == "/tasks" for c in cmd_res["commands"])

    # 2. Intern asks for today's tasks -> returns Neha's open task
    st_t, r_tasks = await _asgi_json("POST", "/assistant/ask", token=ids["int1_token"], body={"message": "What's my today's task?"})
    assert st_t == 200
    assert r_tasks["intent"] == "tasks"
    assert "Ship Chatbot UI Cards" in r_tasks["body"] or any("Ship Chatbot UI Cards" in str(c) for c in r_tasks["cards"])

    # 3. Person intent + RBAC isolation:
    # Admin asks about Neha -> succeeds with progress stats
    st_pa, r_pa = await _asgi_json("POST", "/assistant/ask", token=ids["adm_token"], body={"message": "What's Neha Verma's progress?"})
    assert st_pa == 200
    assert r_pa["intent"] == "person"
    assert "Neha Verma" in r_pa["body"]

    # Rohan (another intern) asks about Neha -> strictly refused (permission_denied)
    st_pi, r_pi = await _asgi_json("POST", "/assistant/ask", token=ids["int2_token"], body={"message": "What's Neha Verma's progress?"})
    assert st_pi == 200
    assert r_pi["intent"] == "permission_denied"

    # 4. Team presence/break intent -> Admin sees Rohan on break + reason
    st_tm, r_tm = await _asgi_json("POST", "/assistant/ask", token=ids["adm_token"], body={"message": "/team"})
    assert st_tm == 200
    assert r_tm["intent"] == "team"
    assert "Rohan Mehta" in str(r_tm) or "Lunch break" in str(r_tm)

    # 5. Project details intent -> QEVN Core Platform
    st_pj, r_pj = await _asgi_json("POST", "/assistant/ask", token=ids["adm_token"], body={"message": "/project QEVN Core Platform"})
    assert st_pj == 200
    assert r_pj["intent"] == "project"
    assert "QEVN Core Platform" in r_pj["body"]

    # 6. Git intent: Intern gets personal commits; Admin gets cross-intern org summary
    st_gi, r_gi = await _asgi_json("POST", "/assistant/ask", token=ids["int1_token"], body={"message": "/git"})
    assert st_gi == 200
    assert r_gi["intent"] == "git"

    st_ga, r_ga = await _asgi_json("POST", "/assistant/ask", token=ids["adm_token"], body={"message": "Show intern commits summary"})
    assert st_ga == 200
    assert r_ga["intent"] == "git"
    assert "Neha Verma" in str(r_ga["cards"])

    # 7. KPI forecast intent -> Intern sees PR Velocity on_track + disclaimer
    st_kpi, r_kpi = await _asgi_json("POST", "/assistant/ask", token=ids["int1_token"], body={"message": "/kpi"})
    assert st_kpi == 200
    assert r_kpi["intent"] == "kpi"
    assert "PR Velocity" in str(r_kpi)

    # 8. Reviews intent -> Admin sees submitted task waiting for review
    st_rev, r_rev = await _asgi_json("POST", "/assistant/ask", token=ids["adm_token"], body={"message": "/reviews"})
    assert st_rev == 200
    assert r_rev["intent"] == "reviews"
    assert "Verify Webhook Routes" in str(r_rev)

    # 9. Thread history is persisted per user and private
    st_hist, hist = await _asgi_json("GET", "/assistant/history", token=ids["int1_token"])
    assert st_hist == 200
    assert len(hist) >= 6  # user + assistant turns stored privately for int1
    assert not any("What's Neha Verma's progress?" in m["body"] for m in hist)
