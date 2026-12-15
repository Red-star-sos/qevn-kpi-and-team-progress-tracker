"""PostgreSQL integration tests for KPI Health Forecast, Smart Nudges, RBAC scope, Audit, and Closed-cycle immutability.

Run against a test database:
  DATABASE_URL=postgresql+asyncpg://... pytest tests/integration/test_forecast_integration.py
"""
from __future__ import annotations

import asyncio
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
from app.nudges import recompute_active_cycle_forecasts, recompute_assignment_and_nudge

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
    query_str = b""
    if "?" in path:
        path, qs = path.split("?", 1)
        query_str = qs.encode()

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
        "query_string": query_str,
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

    async def send(message):
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = message["status"]
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    await app(scope, receive, send)
    payload_bytes = b"".join(chunks)
    return status_code, (json.loads(payload_bytes.decode()) if payload_bytes else {})


@pytest.fixture
async def forecast_env(monkeypatch):
    priv_pem, pub_pem = _generate_rsa_pair()
    monkeypatch.setenv("JWT_PUBLIC_KEY", pub_pem)
    monkeypatch.setenv("JWT_AUDIENCE", "qevn-test")
    monkeypatch.setenv("JWT_ISSUER", "qevn-test")

    eng = create_async_engine(URL, poolclass=NullPool)
    mk = async_sessionmaker(eng, expire_on_commit=False, autobegin=False)
    monkeypatch.setattr(deps, "engine", eng)
    monkeypatch.setattr(deps, "SessionLocal", mk)

    ids: dict[str, str] = {}

    def mint(sub: str) -> str:
        now = datetime.now(timezone.utc)
        return jwt.encode(
            {"sub": sub, "aud": "qevn-test", "iss": "qevn-test", "exp": now + timedelta(hours=1)},
            priv_pem,
            algorithm="RS256",
        )

    async with eng.begin() as c:
        org_id = str((await c.execute(text("INSERT INTO organizations(name) VALUES (:n) RETURNING id"), {"n": f"ForecastTest-{uuid.uuid4().hex[:6]}"})).scalar())
        ids["org"] = org_id
        await c.execute(text("INSERT INTO attendance_policies(org_id, workdays) VALUES (:o, '{1,2,3,4,5}')"), {"o": org_id})

        dept_a = str((await c.execute(text("INSERT INTO departments(org_id, name) VALUES (:o, 'Engineering') RETURNING id"), {"o": org_id})).scalar())
        dept_b = str((await c.execute(text("INSERT INTO departments(org_id, name) VALUES (:o, 'Sales') RETURNING id"), {"o": org_id})).scalar())
        team_a = str((await c.execute(text("INSERT INTO teams(org_id, department_id, name) VALUES (:o, :d, 'Team Alpha') RETURNING id"), {"o": org_id, "d": dept_a})).scalar())
        team_b = str((await c.execute(text("INSERT INTO teams(org_id, department_id, name) VALUES (:o, :d, 'Team Beta') RETURNING id"), {"o": org_id, "d": dept_b})).scalar())
        ids.update({"dept_a": dept_a, "dept_b": dept_b, "team_a": team_a, "team_b": team_b})

        # Users: admin (org_wide), mgr_a (Team Alpha manager), emp_a (Team Alpha), emp_b (Team Beta)
        for key, name, dept, team in [
            ("admin", "Admin User", dept_a, team_a),
            ("mgr_a", "Manager Alpha", dept_a, team_a),
            ("emp_a", "Emp Alpha", dept_a, team_a),
            ("emp_b", "Emp Beta", dept_b, team_b),
        ]:
            sub = f"sub-{key}-{uuid.uuid4().hex[:6]}"
            uid = str(
                (
                    await c.execute(
                        text("""
                            INSERT INTO users(org_id, auth_subject, email, name, employment_type, status, department_id, team_id)
                            VALUES (:o, :s, :e, :n, 'employee', 'active', :d, :t)
                            RETURNING id
                        """),
                        {"o": org_id, "s": sub, "e": f"{sub}@example.com", "n": name, "d": dept, "t": team},
                    )
                ).scalar()
            )
            ids[key] = uid
            ids[f"{key}_sub"] = sub
            ids[f"{key}_token"] = mint(sub)

        await c.execute(text("UPDATE users SET manager_id=:m WHERE id=:u"), {"m": ids["mgr_a"], "u": ids["emp_a"]})
        await c.execute(text("UPDATE teams SET manager_id=:m WHERE id=:t"), {"m": ids["mgr_a"], "t": team_a})

        # Roles: super_admin (org_wide), team_mgr (team scope), employee (self scope)
        r_admin = str((await c.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'admin', 'Admin', true) RETURNING id"), {"o": org_id})).scalar())
        r_mgr = str((await c.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'mgr', 'Team Manager', false) RETURNING id"), {"o": org_id})).scalar())
        r_emp = str((await c.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'emp', 'Employee', false) RETURNING id"), {"o": org_id})).scalar())

        for mod in ("cycles", "goals", "reports", "tasks", "org", "roles"):
            for act in ("view", "create", "edit", "approve"):
                await c.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'org_wide')"), {"r": r_admin, "m": mod, "a": act})
        for mod, act in [("goals", "view"), ("goals", "approve"), ("reports", "view"), ("tasks", "view"), ("cycles", "view")]:
            await c.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'team')"), {"r": r_mgr, "m": mod, "a": act})
        for mod, act in [("goals", "view"), ("goals", "edit"), ("reports", "view"), ("tasks", "view"), ("cycles", "view")]:
            await c.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'self')"), {"r": r_emp, "m": mod, "a": act})

        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": ids["admin"], "r": r_admin})
        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": ids["mgr_a"], "r": r_mgr})
        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": ids["emp_a"], "r": r_emp})
        await c.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": ids["emp_b"], "r": r_emp})

        # Draft Role Template -> add KRA + KPI -> publish version (matches DB immutability trigger)
        tpl_id = str((await c.execute(text("INSERT INTO role_templates(org_id, key, name) VALUES (:o, 'eng', 'Engineer') RETURNING id"), {"o": org_id})).scalar())
        tv_id = str((await c.execute(text("INSERT INTO role_template_versions(template_id, version, status, created_by) VALUES (:t, 1, 'draft', :u) RETURNING id"), {"t": tpl_id, "u": ids["admin"]})).scalar())
        kra_id = str((await c.execute(text("INSERT INTO kras(template_version_id, name, weight) VALUES (:v, 'Delivery', 100) RETURNING id"), {"v": tv_id})).scalar())
        kpi_id = str(
            (
                await c.execute(
                    text("""
                        INSERT INTO kpis(kra_id, name, direction, metric_type, unit, target, cadence, aggregation, weight, cap_pct, phasing_curve)
                        VALUES (:k, 'Deployments', 'higher_is_better', 'number', 'deploys', 100, 'quarterly', 'sum', 100, 120, 'linear')
                        RETURNING id
                    """),
                    {"k": kra_id},
                )
            ).scalar()
        )
        await c.execute(text("UPDATE role_template_versions SET status = 'published', published_at = now() WHERE id = :v"), {"v": tv_id})
        ids.update({"tv_id": tv_id, "kra_id": kra_id, "kpi_id": kpi_id})

        # Active Cycle covering 10 working days: 2026-10-05 .. 2026-10-16
        cyc_id = str(
            (
                await c.execute(
                    text("""
                        INSERT INTO goal_cycles(org_id, name, start_date, end_date, frequency, status, published_at, review_owner_id)
                        VALUES (:o, 'Sprint Active', '2026-10-05', '2026-10-16', 'quarterly', 'active', '2026-10-05T00:00:00Z', :u)
                        RETURNING id
                    """),
                    {"o": org_id, "u": ids["admin"]},
                )
            ).scalar()
        )
        ids["cycle"] = cyc_id

        snap = json.dumps({
            "kpi_name": "Deployments",
            "kra_id": kra_id,
            "kra_name": "Delivery",
            "kra_weight": "100",
            "direction": "higher_is_better",
            "metric_type": "number",
            "unit": "deploys",
            "cadence": "quarterly",
            "aggregation": "sum",
            "kw": "100",
            "cap_pct": "120",
            "phasing_curve": "linear",
            "target": "100",
        })

        for key in ("emp_a", "emp_b"):
            aid = str(
                (
                    await c.execute(
                        text("""
                            INSERT INTO cycle_kpi_assignments(cycle_id, user_id, kpi_id, template_version_id, effective_from, target, target_level, kpi_snapshot)
                            VALUES (:c, :u, :k, :v, '2026-10-05', 100, 'template', CAST(:s AS jsonb))
                            RETURNING id
                        """),
                        {"c": cyc_id, "u": ids[key], "k": kpi_id, "v": tv_id, "s": snap},
                    )
                ).scalar()
            )
            ids[f"ass_{key}"] = aid

        # Two approved actuals on emp_a reaching 40/100 at 50% elapsed -> At risk (80%)
        for val, ts in [
            (15, datetime(2026, 10, 6, 12, 0, tzinfo=timezone.utc)),
            (40, datetime(2026, 10, 9, 11, 0, tzinfo=timezone.utc)),
        ]:
            act_id = str(
                (
                    await c.execute(
                        text("""
                            INSERT INTO kpi_actuals(assignment_id, value, source, entered_by, entered_at)
                            VALUES (:a, :v, 'manual', :u, :ts)
                            RETURNING id
                        """),
                        {"a": ids["ass_emp_a"], "v": val, "u": ids["emp_a"], "ts": ts},
                    )
                ).scalar()
            )
            await c.execute(
                text("INSERT INTO kpi_actual_reviews(actual_id, reviewer_id, decision, comment) VALUES (:a, :r, 'approved', 'ok')"),
                {"a": act_id, "r": ids["mgr_a"]},
            )

    yield mk, ids, eng
    await eng.dispose()


async def test_concurrent_workers_and_retries_emit_single_notification(forecast_env):
    mk, ids, eng = forecast_env
    as_of_mid = datetime(2026, 10, 9, 12, 0, tzinfo=timezone.utc)

    async def worker_run():
        async with mk() as s:
            async with s.begin():
                return await recompute_assignment_and_nudge(s, ids["ass_emp_a"], as_of=as_of_mid)

    # 6 concurrent worker invocations + 1 retry
    results = await asyncio.gather(*[worker_run() for _ in range(6)])
    assert all(r is not None and r["status"] == "at_risk" for r in results)

    retry_res = await worker_run()
    assert retry_res["status"] == "at_risk"

    async with eng.connect() as c:
        nudge_count = (
            await c.execute(
                text("SELECT count(*) FROM forecast_nudge_log WHERE kpi_assignment_id = :a AND nudge_type = 'status_worsened'"),
                {"a": ids["ass_emp_a"]},
            )
        ).scalar()
        notif_count = (
            await c.execute(
                text("SELECT count(*) FROM notifications WHERE recipient_id = :u AND event = 'kpi.forecast_worsened'"),
                {"u": ids["emp_a"]},
            )
        ).scalar()
    assert nudge_count == 1
    assert notif_count == 1


async def test_out_of_scope_manager_denied_on_forecast_and_health(forecast_env):
    mk, ids, _ = forecast_env

    # Ensure forecasts exist first
    as_of_mid = datetime(2026, 10, 9, 12, 0, tzinfo=timezone.utc)
    async with mk() as s:
        async with s.begin():
            await recompute_active_cycle_forecasts(s, cycle_id=ids["cycle"], as_of=as_of_mid)

    # Manager Alpha CANNOT read Emp Beta's assignment forecast (Team Beta / Dept Sales)
    st_other, _ = await _asgi_json("GET", f"/kpi-assignments/{ids['ass_emp_b']}/forecast", token=ids["mgr_a_token"])
    assert st_other in (403, 404)

    # Manager Alpha CAN read Emp Alpha's assignment forecast
    st_own, body_own = await _asgi_json("GET", f"/kpi-assignments/{ids['ass_emp_a']}/forecast", token=ids["mgr_a_token"])
    assert st_own == 200
    assert body_own["status"] == "at_risk"
    assert "Projection, not a rating" in body_own["disclaimer"]

    # Manager Alpha CANNOT request /reports/health filtered by Team Beta or Dept Sales
    st_team, _ = await _asgi_json("GET", f"/reports/health?cycle_id={ids['cycle']}&team_id={ids['team_b']}", token=ids["mgr_a_token"])
    st_dept, _ = await _asgi_json("GET", f"/reports/health?cycle_id={ids['cycle']}&department_id={ids['dept_b']}", token=ids["mgr_a_token"])
    assert st_team in (403, 404)
    assert st_dept in (403, 404)

    # Manager Alpha's unscoped /reports/health includes Emp Alpha ONLY (never Emp Beta)
    st_hl, hl = await _asgi_json("GET", f"/reports/health?cycle_id={ids['cycle']}", token=ids["mgr_a_token"])
    assert st_hl == 200
    person_ids = [p["user_id"] for p in hl["persons"]]
    assert ids["emp_a"] in person_ids
    assert ids["emp_b"] not in person_ids


async def test_audit_logged_threshold_changes_and_closed_cycle_immutability(forecast_env):
    mk, ids, eng = forecast_env

    # 1. Invalid threshold (amber >= green) rejected with 422; non-admin rejected with 403
    st_emp, _ = await _asgi_json(
        "PATCH",
        f"/cycles/{ids['cycle']}/forecast-settings",
        token=ids["emp_a_token"],
        body={"green_threshold": 90, "amber_threshold": 70},
    )
    assert st_emp == 403

    st_bad, _ = await _asgi_json(
        "PATCH",
        f"/cycles/{ids['cycle']}/forecast-settings",
        token=ids["admin_token"],
        body={"green_threshold": 70, "amber_threshold": 75},
    )
    assert st_bad == 422

    # 2. Valid threshold change succeeds and writes before/after audit log
    st_ok, res_ok = await _asgi_json(
        "PATCH",
        f"/cycles/{ids['cycle']}/forecast-settings",
        token=ids["admin_token"],
        body={"green_threshold": 92, "amber_threshold": 72},
    )
    assert st_ok == 200
    assert res_ok["green_threshold"] == 92.0 and res_ok["amber_threshold"] == 72.0

    async with eng.connect() as c:
        aud = (
            await c.execute(
                text("SELECT before, after FROM audit_logs WHERE org_id=:o AND action='cycle.forecast_settings_updated' AND entity_id=:c"),
                {"o": ids["org"], "c": ids["cycle"]},
            )
        ).mappings().first()
    assert aud is not None
    assert aud["before"]["green_threshold"] == 95.0
    assert aud["after"]["green_threshold"] == 92.0

    # 3. Record close exception for emp_b so cycle closes cleanly, then verify closed cycle results stay immutable
    st_exc, _ = await _asgi_json(
        "POST",
        f"/cycles/{ids['cycle']}/exceptions",
        token=ids["admin_token"],
        body={"assignment_id": ids["ass_emp_b"], "reason": "Medical exemption for test"},
    )
    assert st_exc == 201

    st_close, _ = await _asgi_json("POST", f"/cycles/{ids['cycle']}/close", token=ids["admin_token"])
    assert st_close == 200

    st_rep1, rep_before = await _asgi_json("GET", f"/reports/scorecard?cycle_id={ids['cycle']}&user_id={ids['emp_a']}", token=ids["admin_token"])
    assert st_rep1 == 200 and rep_before["is_closed"] is True

    # Running worker forecast recompute + reading forecast endpoint must NOT alter cycle_results or report output
    async with mk() as s:
        async with s.begin():
            await recompute_active_cycle_forecasts(s, cycle_id=ids["cycle"])
    fc_closed = await _asgi_json("GET", f"/kpi-assignments/{ids['ass_emp_a']}/forecast", token=ids["admin_token"])

    assert fc_closed[0] == 200
    assert fc_closed[1]["is_closed_final"] is True

    st_rep2, rep_after = await _asgi_json("GET", f"/reports/scorecard?cycle_id={ids['cycle']}&user_id={ids['emp_a']}", token=ids["admin_token"])
    assert st_rep2 == 200
    assert rep_after["overall_score"] == rep_before["overall_score"]
    assert rep_after["results"] == rep_before["results"]

    # Threshold edits are blocked once closed
    st_closed_patch, _ = await _asgi_json(
        "PATCH",
        f"/cycles/{ids['cycle']}/forecast-settings",
        token=ids["admin_token"],
        body={"green_threshold": 90, "amber_threshold": 70},
    )
    assert st_closed_patch == 409


async def test_dashboard_summary_timeline_and_review_counts(forecast_env):
    mk, ids, eng = forecast_env

    # Assign role template + purpose to emp_a and check GET /cycles/{id}
    async with eng.begin() as c:
        await c.execute(text("UPDATE role_template_versions SET purpose='Deliver reliable releases' WHERE id=:v"), {"v": ids["tv_id"]})
        await c.execute(text("INSERT INTO role_assignments(user_id, template_version_id, effective_from) VALUES (:u, :v, '2026-10-01')"), {"u": ids["emp_a"], "v": ids["tv_id"]})
        # Grant emp_a attendance view/create + add a pending actual so mgr_a sees it in /reviews/summary
        emp_role_id = (await c.execute(text("SELECT id FROM roles WHERE org_id=:o AND key='emp'"), {"o": ids["org"]})).scalar()
        for act in ("view", "create", "edit"):
            await c.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,'attendance',:a,'self') ON CONFLICT DO NOTHING"), {"r": emp_role_id, "a": act})
        await c.execute(
            text("INSERT INTO kpi_actuals(assignment_id, value, source, entered_by) VALUES (:a, 50, 'manual', :u)"),
            {"a": ids["ass_emp_a"], "u": ids["emp_a"]},
        )

    st_cyc, cyc_det = await _asgi_json("GET", f"/cycles/{ids['cycle']}", token=ids["emp_a_token"])
    assert st_cyc == 200
    assert cyc_det["role_purpose"] == "Deliver reliable releases"
    assert "days_remaining" in cyc_det["cycle_progress"]

    st_sum, sum_body = await _asgi_json("GET", "/reports/dashboard-summary", token=ids["emp_a_token"])
    assert st_sum == 200
    assert sum_body["role_purpose"] == "Deliver reliable releases"
    assert len(sum_body["weekly_attendance"]["days"]) >= 5
    assert sum_body["cycle"]["id"] == ids["cycle"]

    st_rev, rev_body = await _asgi_json("GET", "/reviews/summary", token=ids["mgr_a_token"])
    assert st_rev == 200
    assert rev_body["actuals_pending"] >= 1
    assert rev_body["total"] >= 1

    # Verify /attendance/today exposes segments when work is started
    from app.services import attendance_service as att_svc
    async with mk() as s:
        res_start = await att_svc.perform(s, user_id=ids["emp_a"], action="start", device_id="web-1", idem_key=str(uuid.uuid4()))
    assert isinstance(res_start.get("segments"), list) and len(res_start["segments"]) == 1
    assert res_start["segments"][0]["kind"] == "work"
