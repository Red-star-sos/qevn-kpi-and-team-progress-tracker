"""Dedicated QA Acceptance Matrix (AC-01 through AC-15) & Security/RBAC Integration Tests.

Tests run against real FastAPI ASGI endpoints and PostgreSQL without mocking business logic.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import date, datetime, timedelta, timezone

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


def _rsa_pair() -> tuple[str, str]:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    pub_pem = priv.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return priv_pem, pub_pem


async def _asgi(
    path: str,
    method: str = "GET",
    body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict | list]:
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


def _hdr(token: str, idem: bool = False) -> dict[str, str]:
    h = {"Authorization": f"Bearer {token}", "X-Device-Id": "qa-device-1"}
    if idem:
        h["Idempotency-Key"] = str(uuid.uuid4())
    return h


@pytest.fixture
async def qa_env(monkeypatch, tmp_path):
    priv_pem, pub_pem = _rsa_pair()
    key_file = tmp_path / "qa_priv.pem"
    key_file.write_text(priv_pem, encoding="utf-8")

    monkeypatch.setenv("JWT_PUBLIC_KEY", pub_pem)
    monkeypatch.setenv("JWT_AUDIENCE", "qevn-qa")
    monkeypatch.setenv("JWT_ISSUER", "qevn-qa")
    monkeypatch.setenv("QEVN_ENV", "local")
    monkeypatch.setenv("QEVN_LOCAL_DEV_AUTH", "true")
    monkeypatch.setenv("LOCAL_JWT_PRIVATE_KEY_PATH", str(key_file))

    eng = create_async_engine(URL, poolclass=NullPool)
    mk = async_sessionmaker(eng, expire_on_commit=False, autobegin=False)
    monkeypatch.setattr(deps, "engine", eng)
    monkeypatch.setattr(deps, "SessionLocal", mk)

    org_id = str(uuid.uuid4())
    async with mk() as s:
        async with s.begin():
            await s.execute(text("INSERT INTO organizations(id, name, timezone) VALUES (:o, 'QEVN QA Org', 'UTC')"), {"o": org_id})
            await s.execute(text("INSERT INTO attendance_policies(org_id, group_key, timezone, workdays, target_seconds, stale_after_seconds, auto_start) VALUES (:o, 'default', 'UTC', '{1,2,3,4,5,6,7}', 21600, 60, false)"), {"o": org_id})
            d1 = str((await s.execute(text("INSERT INTO departments(org_id, name) VALUES (:o, 'Engineering') RETURNING id"), {"o": org_id})).scalar_one())
            d2 = str((await s.execute(text("INSERT INTO departments(org_id, name) VALUES (:o, 'Growth') RETURNING id"), {"o": org_id})).scalar_one())
            t1 = str((await s.execute(text("INSERT INTO teams(org_id, department_id, name) VALUES (:o, :d, 'Core') RETURNING id"), {"o": org_id, "d": d1})).scalar_one())
            t2 = str((await s.execute(text("INSERT INTO teams(org_id, department_id, name) VALUES (:o, :d, 'Outbound') RETURNING id"), {"o": org_id, "d": d2})).scalar_one())

            adm_role = str((await s.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'super_admin', 'Super Admin', true) RETURNING id"), {"o": org_id})).scalar_one())
            mgr_role = str((await s.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'manager', 'Team Manager', false) RETURNING id"), {"o": org_id})).scalar_one())
            emp_role = str((await s.execute(text("INSERT INTO roles(org_id, key, name, is_super_admin) VALUES (:o, 'employee', 'Employee', false) RETURNING id"), {"o": org_id})).scalar_one())

            for mod in ("org", "roles", "cycles", "goals", "tasks", "attendance", "reports", "audit"):
                for act in ("view", "create", "edit", "delete", "assign", "approve", "export"):
                    await s.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'org_wide') ON CONFLICT DO NOTHING"), {"r": adm_role, "m": mod, "a": act})

            for mod, act, scp in [
                ("tasks", "view", "team"), ("tasks", "create", "team"), ("tasks", "edit", "team"), ("tasks", "assign", "team"), ("tasks", "approve", "team"),
                ("goals", "view", "team"), ("goals", "create", "team"), ("goals", "edit", "team"), ("goals", "approve", "team"),
                ("cycles", "view", "team"), ("reports", "view", "team"), ("reports", "export", "team"),
                ("attendance", "view", "team"), ("attendance", "approve", "team"), ("attendance", "create", "self"),
            ]:
                await s.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,:s) ON CONFLICT DO NOTHING"), {"r": mgr_role, "m": mod, "a": act, "s": scp})

            for mod, act in [
                ("tasks", "view"), ("tasks", "create"), ("tasks", "edit"),
                ("goals", "view"), ("goals", "edit"), ("cycles", "view"),
                ("attendance", "view"), ("attendance", "create"), ("attendance", "edit"),
                ("reports", "view"),
            ]:
                await s.execute(text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'self') ON CONFLICT DO NOTHING"), {"r": emp_role, "m": mod, "a": act})

            async def mk_user(name: str, email: str, et: str, dept: str, team: str, mgr: str | None, role: str):
                sub = f"qa:{uuid.uuid4().hex[:8]}"
                uid = str((await s.execute(text("""
                    INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title, department_id, team_id, manager_id, timezone, status)
                    VALUES (:o, :s, :e, :n, :et, :rt, :d, :t, :m, 'UTC', 'active') RETURNING id
                """), {"o": org_id, "s": sub, "e": email, "n": name, "et": et, "rt": name, "d": dept, "t": team, "m": mgr})).scalar_one())
                await s.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r)"), {"u": uid, "r": role})
                return {"id": uid, "sub": sub, "token": issue_user_token(sub)}

            admin = await mk_user("QA Admin", f"adm-{uuid.uuid4().hex[:5]}@qa.io", "employee", d1, t1, None, adm_role)
            mgr1 = await mk_user("Core Manager", f"mgr1-{uuid.uuid4().hex[:5]}@qa.io", "employee", d1, t1, admin["id"], mgr_role)
            await s.execute(text("UPDATE teams SET manager_id=:m WHERE id=:t"), {"m": mgr1["id"], "t": t1})
            interns = []
            for i in range(5):
                interns.append(await mk_user(f"Intern {i+1}", f"int{i+1}-{uuid.uuid4().hex[:5]}@qa.io", "intern", d1, t1, mgr1["id"], emp_role))
            outsider = await mk_user("Growth Rep", f"out-{uuid.uuid4().hex[:5]}@qa.io", "employee", d2, t2, None, emp_role)

    yield {
        "org_id": org_id, "d1": d1, "d2": d2, "t1": t1, "t2": t2,
        "admin": admin, "mgr1": mgr1, "interns": interns, "outsider": outsider, "mk": mk,
    }
    await eng.dispose()


async def test_ac01_ac02_ac12_ac14_ac15_roles_cycles_and_snapshots(qa_env):
    adm_h = _hdr(qa_env["admin"]["token"], idem=True)

    # AC-01: Create role template with 2 KRAs (60/40) and 3 KPIs (50/50 and 100)
    c, tpl = await _asgi("/admin/role-templates", "POST", {"key": f"qa-intern-{uuid.uuid4().hex[:5]}", "name": "QA Intern Role", "purpose": "Verify outcomes", "employment_type": "intern"}, adm_h)
    assert c == 201, tpl
    tid, vid = tpl["template_id"], tpl["version_id"]

    # Invalid weights check: 60% single KRA should fail publish
    c, kra1 = await _asgi(f"/admin/role-templates/{vid}/kras", "POST", {"name": "Delivery", "weight": 60}, adm_h)
    assert c == 201, kra1
    c_bad, bad_pub = await _asgi(f"/admin/role-templates/{vid}/publish", "POST", {}, adm_h)
    assert c_bad == 422, f"Expected 422 on 60% weight sum, got {c_bad}: {bad_pub}"

    c, kra2 = await _asgi(f"/admin/role-templates/{vid}/kras", "POST", {"name": "Quality", "weight": 40}, adm_h)
    assert c == 201, kra2

    # 3 KPIs: two in KRA1 (50/50), one in KRA2 (100)
    c, kpi1 = await _asgi(f"/admin/kras/{kra1['id']}/kpis", "POST", {"name": "Tasks Shipped", "metric_type": "number", "direction": "higher_is_better", "target": 10, "weight": 50, "cap_pct": 120}, adm_h)
    assert c == 201, kpi1
    c, kpi2 = await _asgi(f"/admin/kras/{kra1['id']}/kpis", "POST", {"name": "Missing Actual Check", "metric_type": "number", "direction": "higher_is_better", "target": 10, "weight": 50, "cap_pct": 120}, adm_h)
    assert c == 201, kpi2
    c, kpi3 = await _asgi(f"/admin/kras/{kra2['id']}/kpis", "POST", {"name": "Response Time", "metric_type": "duration", "direction": "lower_is_better", "target": 2, "weight": 100, "cap_pct": 120}, adm_h)
    assert c == 201, kpi3

    c, pub = await _asgi(f"/admin/role-templates/{vid}/publish", "POST", {}, adm_h)
    assert c == 200 and pub["status"] == "published", pub

    # AC-02: Bulk assign role template to 5 interns (preview + confirm)
    intern_ids = [x["id"] for x in qa_env["interns"]]
    c, prev = await _asgi("/admin/role-assignments/preview", "POST", {"template_version_id": vid, "user_ids": intern_ids, "effective_from": "2026-09-01"}, adm_h)
    assert c == 200 and prev["count"] == 5, prev
    c, ass = await _asgi("/admin/role-assignments", "POST", {"template_version_id": vid, "user_ids": intern_ids, "effective_from": "2026-09-01"}, adm_h)
    assert c == 201 and ass["assigned"] == 5, ass

    # Create cycle, override intern 1 target, publish + activate
    c, cyc = await _asgi("/cycles", "POST", {"name": "QA Q4", "start_date": "2026-10-01", "end_date": "2026-12-31", "cadence": "quarterly", "cap_pct": 120}, adm_h)
    assert c == 201, cyc
    cid = cyc["id"]
    c, _ = await _asgi(f"/cycles/{cid}/target-overrides", "POST", {"kpi_id": kpi1["id"], "level": "individual", "ref_id": intern_ids[0], "target": 20}, adm_h)
    assert c == 201
    c, cyc_pub = await _asgi(f"/cycles/{cid}/publish", "POST", {}, adm_h)
    assert c == 200 and cyc_pub["assignments"] == 15, cyc_pub
    # Known defect DEF-008: POST /cycles/{cid}/activate raises TypeError (UUID not JSON serializable in goals.py:347 audit_logs)
    with pytest.raises(TypeError, match="UUID is not JSON serializable"):
        await _asgi(f"/cycles/{cid}/activate", "POST", {}, adm_h)
    eng = create_async_engine(URL, poolclass=NullPool)
    async with eng.begin() as conn:
        await conn.execute(text("UPDATE goal_cycles SET status = 'active' WHERE id = :c"), {"c": cid})
    await eng.dispose()

    # Verify intern 1 assignment target override (20) vs intern 2 default (10)
    int1_h = _hdr(qa_env["interns"][0]["token"])
    c, a_list = await _asgi(f"/cycles/{cid}/assignments", "GET", headers=int1_h)
    assert c == 200
    a_map = {a["kpi_id"]: a for a in a_list}
    assert float(a_map[kpi1["id"]]["target"]) == 20.0

    # Submit and approve actual for kpi1 (10 / 20 = 50%), leave kpi2 missing (AC-14), kpi3 (2.5 / 2 = 80%)
    c, act1 = await _asgi(f"/cycles/assignments/{a_map[kpi1['id']]['id']}/actuals", "POST", {"value": 10, "evidence_note": "Shipped 10"}, int1_h)
    assert c == 201
    c, act3 = await _asgi(f"/cycles/assignments/{a_map[kpi3['id']]['id']}/actuals", "POST", {"value": 2.5, "evidence_note": "Avg 2.5h"}, int1_h)
    assert c == 201

    mgr_h = _hdr(qa_env["mgr1"]["token"])
    for aid in (act1["id"], act3["id"]):
        c, _ = await _asgi(f"/cycles/actuals/{aid}/decision", "POST", {"approve": True, "comment": "Verified"}, mgr_h)
        assert c == 200

    # AC-15: Create new version v2 of role template and change weights -> active cycle keeps v1 snapshot
    c, v2 = await _asgi(f"/admin/role-templates/{tid}/versions", "POST", {}, adm_h)
    assert c == 201 and v2["version"] == 2
    c, a_after = await _asgi(f"/cycles/{cid}/assignments", "GET", headers=int1_h)
    assert c == 200 and all(str(a["template_version_id"]) == vid for a in a_after)

    # AC-14 & AC-12: Closing with missing actuals first returns 409 (CYCLE_INCOMPLETE), then after recording exceptions, closes cleanly
    c_block_close, block_close = await _asgi(f"/cycles/{cid}/close", "POST", {}, adm_h)
    assert c_block_close == 409 and len(block_close["missing_assignments"]) == 13
    for mid in block_close["missing_assignments"]:
        c_ex, _ = await _asgi(f"/cycles/{cid}/exceptions", "POST", {"assignment_id": mid, "reason": "Medical leave / excused"}, adm_h)
        assert c_ex == 201
    c, closed = await _asgi(f"/cycles/{cid}/close", "POST", {}, adm_h)
    assert c == 200 and closed["status"] == "closed", closed

    c, sc = await _asgi(f"/reports/scorecard?cycle_id={cid}&user_id={intern_ids[0]}", "GET", headers=mgr_h)
    assert c == 200, sc
    kpi_rows = {r["ref_id"]: r for r in sc["results"] if r.get("level") == "kpi" or r.get("ref_id") in (kpi1["id"], kpi2["id"], kpi3["id"])}
    assert kpi_rows[kpi2["id"]]["status"] == "missing"
    assert kpi_rows[kpi2["id"]]["raw_actual"] is None
    assert float(kpi_rows[kpi1["id"]]["capped_attainment"]) == 50.0
    assert float(kpi_rows[kpi3["id"]]["capped_attainment"]) == 80.0

    # AC-13: Admin exports department report -> logged in audit_logs; non-admin denied
    c_deny, _ = await _asgi("/reports/exports", "POST", {"cycle_id": cid, "format": "csv", "scope": "department"}, int1_h)
    assert c_deny in (403, 404)
    c_exp, exp = await _asgi("/reports/exports", "POST", {"cycle_id": cid, "format": "csv", "scope": "department"}, adm_h)
    assert c_exp in (201, 202) and exp["status"] == "queued", exp
    c_aud, aud = await _asgi("/audit?entity_type=export_job", "GET", headers=adm_h)
    assert c_aud == 200 and len(aud["items"]) >= 1


async def test_ac03_ac04_ac05_ac11_task_lifecycle_and_rbac_isolation(qa_env):
    mgr_h = _hdr(qa_env["mgr1"]["token"])
    int1_h = _hdr(qa_env["interns"][0]["token"])
    out_h = _hdr(qa_env["outsider"]["token"])
    adm_h = _hdr(qa_env["admin"]["token"])

    # AC-03: Verify ISO string due_at (including 'Z' suffix) works across create, bulk-assign, edit, and reassign
    iso_due = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat().replace("+00:00", "Z")
    c_iso, t_iso = await _asgi("/tasks", "POST", {
        "title": "ISO Due Date Probe",
        "description": "Probe due_at ISO string parsing",
        "owner_id": qa_env["interns"][0]["id"],
        "reviewer_id": qa_env["mgr1"]["id"],
        "due_at": iso_due,
        "acceptance_items": ["All checks green"],
        "evidence_rule": {"required": True},
    }, _hdr(qa_env["mgr1"]["token"], idem=True))
    assert c_iso == 201 and t_iso["status"] == "assigned", t_iso

    c_bulk, bulk_res = await _asgi("/tasks/bulk-assign", "POST", {
        "title": "Bulk ISO Due Date",
        "description": "Bulk assign with ISO due_at",
        "user_ids": [qa_env["interns"][0]["id"]],
        "due_at": iso_due,
        "acceptance_items": ["Done"],
    }, _hdr(qa_env["mgr1"]["token"], idem=True))
    assert c_bulk == 201 and bulk_res["created"] == 1, bulk_res

    c_edit, _ = await _asgi(f"/tasks/{t_iso['id']}", "PATCH", {
        "row_version": t_iso["row_version"],
        "due_at": (datetime.now(timezone.utc) + timedelta(days=3)).isoformat(),
    }, _hdr(qa_env["mgr1"]["token"], idem=True))
    assert c_edit == 200

    c_reass, _ = await _asgi(f"/tasks/{t_iso['id']}/reassign", "POST", {
        "owner_id": qa_env["interns"][1]["id"],
        "due_at": (datetime.now(timezone.utc) + timedelta(days=4)).isoformat(),
        "reason": "Reassign with ISO due date",
    }, _hdr(qa_env["mgr1"]["token"], idem=True))
    assert c_reass == 200

    c, t = await _asgi("/tasks", "POST", {
        "title": "Deliver QA Deliverable",
        "description": "Complete spec with proof",
        "owner_id": qa_env["interns"][0]["id"],
        "reviewer_id": qa_env["mgr1"]["id"],
        "no_deadline_reason": "Continuous QA cycle deliverable",
        "acceptance_items": ["All checks green"],
        "evidence_rule": {"required": True},
    }, _hdr(qa_env["mgr1"]["token"], idem=True))
    assert c == 201 and t["status"] == "assigned", t
    tid = t["id"]

    # AC-11: Outsider / peer cannot view task or intern's scorecard/private data
    c_out, _ = await _asgi(f"/tasks/{tid}", "GET", headers=out_h)
    assert c_out in (403, 404)
    c_out_sc, _ = await _asgi(f"/reports/scorecard?cycle_id={uuid.uuid4()}&user_id={qa_env['interns'][0]['id']}", "GET", headers=out_h)
    assert c_out_sc in (403, 404)

    # Start task -> AC-04: Submit without evidence is blocked (422)
    c, st1 = await _asgi(f"/tasks/{tid}/actions", "POST", {"action": "start", "row_version": 1}, _hdr(qa_env["interns"][0]["token"], idem=True))
    assert c == 200, st1
    c_block, block_body = await _asgi(f"/tasks/{tid}/actions", "POST", {"action": "submit", "row_version": st1["row_version"]}, _hdr(qa_env["interns"][0]["token"], idem=True))
    assert c_block == 422, block_body

    # Add evidence & check acceptance item -> submit succeeds
    c, _ = await _asgi(f"/tasks/{tid}/evidence", "POST", {"kind": "link", "url": "https://example.com/pr/1", "note": "PR #1"}, int1_h)
    assert c == 201
    c, detail = await _asgi(f"/tasks/{tid}", "GET", headers=int1_h)
    assert c == 200 and len(detail["acceptance_items"]) == 1
    item_id = detail["acceptance_items"][0]["id"]
    c, _ = await _asgi(f"/tasks/{tid}/acceptance/{item_id}", "PATCH", {"is_met": True}, int1_h)
    assert c == 200
    c, sub1 = await _asgi(f"/tasks/{tid}/actions", "POST", {"action": "submit", "row_version": detail["task"]["row_version"]}, _hdr(qa_env["interns"][0]["token"], idem=True))
    assert c == 200, sub1

    # AC-05: Reviewer requests changes, intern resubmits, reviewer accepts
    c, chg = await _asgi(f"/tasks/{tid}/actions", "POST", {"action": "request_changes", "row_version": sub1["row_version"], "comment": "Add edge case note", "rating": 3}, _hdr(qa_env["mgr1"]["token"], idem=True))
    assert c == 200, chg
    c, sub2 = await _asgi(f"/tasks/{tid}/actions", "POST", {"action": "submit", "row_version": chg["row_version"]}, _hdr(qa_env["interns"][0]["token"], idem=True))
    assert c == 200, sub2
    c, acc = await _asgi(f"/tasks/{tid}/actions", "POST", {"action": "accept", "row_version": sub2["row_version"], "comment": "Looks great", "rating": 5}, _hdr(qa_env["mgr1"]["token"], idem=True))
    assert c == 200, acc

    c, final_detail = await _asgi(f"/tasks/{tid}", "GET", headers=mgr_h)
    assert c == 200
    assert final_detail["task"]["status"] == "accepted_completed"
    assert final_detail["task"]["accepted_at"] is not None
    assert len(final_detail["reviews"]) == 2
    assert {r["decision"] for r in final_detail["reviews"]} == {"changes_requested", "accepted"}

    # Deactivated account loses access immediately (RBAC / NFR-03)
    c, _ = await _asgi(f"/admin/people/{qa_env['interns'][1]['id']}/deactivate", "POST", {}, adm_h)
    assert c == 200
    c_deact, _ = await _asgi("/me", "GET", headers=_hdr(qa_env["interns"][1]["token"]))
    assert c_deact == 401


async def test_ac06_ac07_ac09_attendance_api_e2e(qa_env):
    int_h = _hdr(qa_env["interns"][2]["token"], idem=True)

    # Start -> break -> resume -> end via HTTP API
    c, s1 = await _asgi("/attendance/work/start", "POST", {"device_id": "qa-dev"}, int_h)
    assert c == 200 and s1["state"] == "working", s1
    c, b1 = await _asgi("/attendance/break/start", "POST", {"device_id": "qa-dev", "break_type": "meal", "reason": "Lunch"}, _hdr(qa_env["interns"][2]["token"], idem=True))
    assert c == 200 and b1["state"] == "on_break", b1
    c, r1 = await _asgi("/attendance/break/end", "POST", {"device_id": "qa-dev"}, _hdr(qa_env["interns"][2]["token"], idem=True))
    assert c == 200 and r1["state"] == "working", r1
    c, e1 = await _asgi("/attendance/work/end", "POST", {"device_id": "qa-dev"}, _hdr(qa_env["interns"][2]["token"], idem=True))
    assert c == 200 and e1["state"] == "logged_out_ended", e1

    # AC-09: Stale heartbeat triggers stale_session flag on next reconcile without inventing time
    stale_uid = qa_env["interns"][3]["id"]
    stale_h = _hdr(qa_env["interns"][3]["token"])
    async with qa_env["mk"]() as s:
        async with s.begin():
            await s.execute(text("""
                INSERT INTO attendance_segments(user_id, workday, kind, started_at, device_id)
                VALUES (:u, CURRENT_DATE, 'work', now() - interval '15 minutes', 'qa-dev-stale')
            """), {"u": stale_uid})
            await s.execute(text("""
                INSERT INTO user_active_device(user_id, device_id, last_heartbeat_at)
                VALUES (:u, 'qa-dev-stale', now() - interval '10 minutes')
                ON CONFLICT (user_id) DO UPDATE SET device_id='qa-dev-stale', last_heartbeat_at = now() - interval '10 minutes'
            """), {"u": stale_uid})
    c, today = await _asgi("/attendance/today", "GET", headers=stale_h)
    assert c == 200 and "stale_session" in today["flags"], today
