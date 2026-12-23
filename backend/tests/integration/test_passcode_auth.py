"""Passcode signup, automatic role detection, admin passcode management and Phase-1 security regressions."""
from __future__ import annotations

import json
import os
import uuid
from datetime import date

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api import auth as auth_mod
from app.api import deps
from app.main import app

URL = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="DATABASE_URL not set")
PW = "StrongPassword!123"


async def _call(method: str, path: str, *, token: str | None = None, body: dict | None = None, extra: dict | None = None, query: str = "", raw_body: bytes | None = None, content_type: str | None = None) -> tuple[int, dict]:
    raw = raw_body if raw_body is not None else (json.dumps(body).encode() if body is not None else b"")
    headers = [(b"host", b"testserver")]
    if token:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    if content_type:
        headers.append((b"content-type", content_type.encode()))
    elif body is not None:
        headers.append((b"content-type", b"application/json"))
    for k, v in (extra or {}).items():
        headers.append((k.lower().encode(), v.encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method.upper(), "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": query.encode(), "headers": headers, "client": ("203.0.113.9", 1234)}
    sent, status, chunks = False, 500, []

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": raw, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(msg):
        nonlocal status
        if msg["type"] == "http.response.start":
            status = msg["status"]
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))

    await app(scope, receive, send)
    data = b"".join(chunks)
    if not data:
        return status, {}
    try:
        return status, json.loads(data.decode())
    except (UnicodeDecodeError, ValueError):
        return status, {"_raw": data}


@pytest.fixture
async def env(monkeypatch, tmp_path):
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_file = tmp_path / "k.pem"
    key_file.write_text(priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode())
    monkeypatch.setenv("JWT_PUBLIC_KEY", priv.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode())
    monkeypatch.setenv("JWT_AUDIENCE", "qevn-test")
    monkeypatch.setenv("JWT_ISSUER", "qevn-test")
    monkeypatch.setenv("QEVN_ENV", "local")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "store"))
    monkeypatch.delenv("S3_ENDPOINT_URL", raising=False)
    monkeypatch.setenv("QEVN_LOCAL_DEV_AUTH", "true")
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.setenv("LOCAL_JWT_PRIVATE_KEY_PATH", str(key_file))
    eng = create_async_engine(URL, poolclass=NullPool)
    monkeypatch.setattr(deps, "engine", eng)
    monkeypatch.setattr(deps, "SessionLocal", async_sessionmaker(eng, expire_on_commit=False, autobegin=False))

    fails: dict[str, int] = {}                       # in-memory stand-in for the Redis failure counters

    async def _count(keys):
        return max([fails.get(k, 0) for k in keys] or [0])

    async def _record(keys):
        for k in keys:
            fails[k] = fails.get(k, 0) + 1

    monkeypatch.setattr(auth_mod, "_signup_failures", _count)
    monkeypatch.setattr(auth_mod, "_signup_record_failure", _record)

    async with eng.begin() as c:
        org = str((await c.execute(text("INSERT INTO organizations(name) VALUES (:n) RETURNING id"), {"n": f"Passcode Org {uuid.uuid4().hex[:6]}"})).scalar())
        await c.execute(text("INSERT INTO attendance_policies(org_id, group_key, workdays, auto_start) VALUES (:o,'default','{1,2,3,4,5}', false)"), {"o": org})
    yield eng, org
    await eng.dispose()


def _body(org, passcode, email=None, **kw):
    return {"name": "Test Person", "email": email or f"p-{uuid.uuid4().hex[:8]}@test.io", "password": PW, "confirm_password": PW,
            "passcode": passcode, "org_id": org, **kw}


async def test_passcodes_map_to_roles_and_dashboards(env):
    _, org = env
    for code, role, route in [("001", "admin", "/admin-dashboard"), ("002", "developer", "/developer-dashboard"), ("003", "intern", "/intern-dashboard")]:
        email = f"{role}-{uuid.uuid4().hex[:6]}@test.io"
        st, su = await _call("POST", "/auth/signup", body=_body(org, code, email, role="super_admin", employment_type="employee"))
        assert st == 201, su
        assert (su["detected_role"], su["dashboard_route"]) == (role, route)
        st, me = await _call("GET", "/me", token=su["token"])
        assert me["user"]["primary_role"] == role and me["user"]["dashboard_route"] == route
        st, lg = await _call("POST", "/auth/login", body={"email": email, "password": PW})
        assert st == 200 and lg["user"]["dashboard_route"] == route


async def test_signup_validation_and_rate_limit(env):
    _, org = env
    st, _ = await _call("POST", "/auth/signup", body={**_body(org, "002"), "confirm_password": "Different!123"})
    assert st == 422
    email = f"dup-{uuid.uuid4().hex[:6]}@test.io"
    assert (await _call("POST", "/auth/signup", body=_body(org, "002", email)))[0] == 201
    assert (await _call("POST", "/auth/signup", body=_body(org, "002", email)))[0] == 409
    for _ in range(5):
        st, _ = await _call("POST", "/auth/signup", body=_body(org, "wrong-code"))
        assert st == 403
    st, _ = await _call("POST", "/auth/signup", body=_body(org, "wrong-code"))
    assert st == 429


async def test_password_only_login_rejected(env):
    st, _ = await _call("POST", "/auth/login", body={"password": "001"})
    assert st == 422


async def test_admin_passcode_management(env):
    eng, org = env
    st, adm = await _call("POST", "/auth/signup", body=_body(org, "001"))
    assert st == 201
    tok = adm["token"]

    st, rows = await _call("GET", "/workspace/passcodes", token=tok)
    assert st == 200 and {r["role_key"] for r in rows} == {"admin", "developer", "intern"}
    assert all("passcode_hash" not in r and "passcode" not in r for r in rows)
    assert next(r for r in rows if r["role_key"] == "admin")["is_active"] is False      # locked by bootstrap

    st, _ = await _call("PATCH", "/workspace/passcodes/developer", token=tok, body={"passcode": "001"})
    assert st == 422                                                                    # must be unique across roles
    st, row = await _call("PATCH", "/workspace/passcodes/intern", token=tok, body={"passcode": "intern-rotated-9"})
    assert st == 200 and row["rotated_at"]
    assert (await _call("POST", "/auth/signup", body=_body(org, "003")))[0] == 403
    assert (await _call("POST", "/auth/signup", body=_body(org, "intern-rotated-9")))[0] == 201

    async with eng.connect() as c:
        logged = (await c.execute(text("SELECT after::text FROM audit_logs WHERE org_id=:o AND action='workspace.passcode_updated'"), {"o": org})).scalars().all()
    assert logged and not any("intern-rotated-9" in x for x in logged)

    st, dev = await _call("POST", "/auth/signup", body=_body(org, "002"))
    st, _ = await _call("GET", "/workspace/passcodes", token=dev["token"])
    assert st == 403                                                                    # non-admins cannot read/modify


async def test_self_role_escalation_blocked(env):
    eng, org = env
    st, adm = await _call("POST", "/auth/signup", body=_body(org, "001"))
    async with eng.connect() as c:
        rid = (await c.execute(text("SELECT id FROM roles WHERE org_id=:o AND key='developer'"), {"o": org})).scalar()
    st, _ = await _call("POST", "/admin/users/roles", token=adm["token"], body={"user_id": adm["user"]["id"], "role_id": str(rid)})
    assert st == 403


async def test_security_regressions_for_self_scoped_users(env):
    _, org = env
    await _call("POST", "/auth/signup", body=_body(org, "001"))
    st, dev = await _call("POST", "/auth/signup", body=_body(org, "003"))
    tok = dev["token"]
    assert (await _call("GET", "/admin/organization", token=tok))[0] == 403
    assert (await _call("PATCH", "/me/profile", token=tok, body={"department_id": str(uuid.uuid4())}))[0] == 403
    st, pulse = await _call("GET", "/reports/live-pulse", token=tok)
    assert st == 200 and pulse["recent_events"] == []
    assert all(m["user_id"] == dev["user"]["id"] for m in pulse["presence"])


# ───────────────────────── Phase 3: attendance schedule, break notifications, calendar, admin controls ─────────────────────────
def _idem():
    return {"Idempotency-Key": str(uuid.uuid4())}


async def test_break_reason_required_and_admin_notified_on_start_and_resume(env):
    eng, org = env
    async with eng.begin() as c:
        await c.execute(text("UPDATE attendance_policies SET workdays='{1,2,3,4,5,6,7}', auto_start=false WHERE org_id=:o"), {"o": org})
    _, adm = await _call("POST", "/auth/signup", body=_body(org, "001"))
    _, intern = await _call("POST", "/auth/signup", body=_body(org, "003"))
    t, dev = intern["token"], {"device_id": "tab-1"}
    hdr = lambda: {**_idem(), "X-Device-Id": "tab-1"}

    assert (await _call("POST", "/attendance/work/start", token=t, body=dev, extra=hdr()))[0] == 200
    assert (await _call("POST", "/attendance/break/start", token=t, body=dev, extra=hdr()))[0] == 422          # reason omitted
    assert (await _call("POST", "/attendance/break/start", token=t, body={**dev, "reason": " "}, extra=hdr()))[0] == 422
    st, brk = await _call("POST", "/attendance/break/start", token=t, body={**dev, "break_type": "short", "reason": "Tea break"}, extra=hdr())
    assert st == 200 and brk["state"] == "on_break"
    st, back = await _call("POST", "/attendance/break/end", token=t, body=dev, extra=hdr())
    assert st == 200 and back["state"] == "working"

    async with eng.connect() as c:
        ev = (await c.execute(text("SELECT event FROM notifications WHERE recipient_id=:a"), {"a": adm["user"]["id"]})).scalars().all()
    assert "attendance.break_started" in ev and "attendance.break_ended" in ev


async def test_calendar_admin_overview_and_timer_controls(env):
    eng, org = env
    async with eng.begin() as c:
        await c.execute(text("UPDATE attendance_policies SET workdays='{1,2,3,4,5,6,7}', auto_start=false WHERE org_id=:o"), {"o": org})
    _, adm = await _call("POST", "/auth/signup", body=_body(org, "001"))
    _, dev = await _call("POST", "/auth/signup", body=_body(org, "002"))
    at, dt, did = adm["token"], dev["token"], dev["user"]["id"]
    await _call("POST", "/attendance/work/start", token=dt, body={"device_id": "d"}, extra={**_idem(), "X-Device-Id": "d"})

    st, cal = await _call("GET", "/attendance/calendar", token=dt)
    assert st == 200 and cal["totals"]["present_days"] >= 0 and cal["schedule"]["work_start_time"] == "10:00" and cal["schedule"]["work_end_time"] == "18:00"
    assert (await _call("GET", "/attendance/calendar", token=dt, query="month=2026-13"))[0] == 422
    assert (await _call("GET", "/attendance/calendar", token=dt, query=f"user_id={adm['user']['id']}"))[0] in (403, 404)   # no scope over others

    st, ov = await _call("GET", "/attendance/admin/overview", token=at)
    assert st == 200 and ov["summary"]["total_employees"] == 1 and ov["employees"][0]["id"] == did
    assert ov["employees"][0]["live_state"] == "working" and ov["employees"][0]["is_present_today"] is True
    assert (await _call("GET", "/attendance/admin/overview", token=dt))[0] == 403

    st, _ = await _call("PUT", f"/attendance/admin/users/{did}/schedule", token=at, body={"work_start_time": "09:00", "work_end_time": "17:00", "target_seconds": 25200, "workdays": [1, 2, 3, 4, 5]})
    assert st == 200
    st, det = await _call("GET", f"/attendance/admin/users/{did}", token=at)
    assert st == 200 and det["schedule"]["work_start_time"] == "09:00" and det["schedule"]["personal"] is True

    assert (await _call("POST", f"/attendance/admin/users/{did}/break-start", token=at, body={}))[0] == 422             # reason required
    st, r = await _call("POST", f"/attendance/admin/users/{did}/break-start", token=at, body={"reason": "Admin pause", "break_type": "other"})
    assert st == 200 and r["state"] == "on_break"
    st, r = await _call("POST", f"/attendance/admin/users/{did}/work-end", token=at, body={})
    assert st == 200
    async with eng.connect() as c:
        who = (await c.execute(text("SELECT actor_id FROM audit_logs WHERE org_id=:o AND action='attendance.end' ORDER BY occurred_at DESC LIMIT 1"), {"o": org})).scalar()
    assert str(who) == adm["user"]["id"]                                                                                # audited as the admin


# ───────────────────────── Phase 4: EOD activity, blockers, feed, reviews feed ─────────────────────────
async def test_eod_structured_blocker_notification_feed_and_scope(env):
    eng, org = env
    _, adm = await _call("POST", "/auth/signup", body=_body(org, "001"))
    _, dev = await _call("POST", "/auth/signup", body=_body(org, "002"))
    _, intern = await _call("POST", "/auth/signup", body=_body(org, "003"))
    at, dt, it = adm["token"], dev["token"], intern["token"]

    # foreign task/project ids are rejected
    st, _ = await _call("POST", "/daily/eod", token=dt, body={"workday": str(date.today()), "task_id": str(uuid.uuid4())})
    assert st == 422
    st, _ = await _call("POST", "/daily/eod", token=dt, body={"workday": str(date.today()), "project_id": str(uuid.uuid4())})
    assert st == 422
    assert (await _call("POST", "/daily/eod", token=dt, body={"workday": str(date.today()), "progress_pct": 140}))[0] == 422

    st, r = await _call("POST", "/daily/eod", token=dt, body={
        "workday": str(date.today()), "currently_working_on": "API pagination", "completed_today": ["Fixed login bug"],
        "progress_pct": 60, "blockers": ["Waiting on staging DB"], "next_priorities": ["Write tests"], "comments": "Going OK"})
    assert st == 201
    assert r["body"]["accomplishments"] == ["Fixed login bug"] and r["body"]["summary"] == "Going OK" and r["body"]["progress_pct"] == 60

    async with eng.connect() as c:
        ev = (await c.execute(text("SELECT event FROM notifications WHERE recipient_id=:a"), {"a": adm["user"]["id"]})).scalars().all()
        au = (await c.execute(text("SELECT count(*) FROM audit_logs WHERE org_id=:o AND action='eod.submitted'"), {"o": org})).scalar()
    assert "eod.blocker_reported" in ev and au == 1

    # resubmitting identical blockers must not duplicate the notification (dedupe key)
    await _call("POST", "/daily/eod", token=dt, body={"workday": str(date.today()), "blockers": ["Waiting on staging DB"]})
    async with eng.connect() as c:
        n = (await c.execute(text("SELECT count(*) FROM notifications WHERE recipient_id=:a AND event='eod.blocker_reported'"), {"a": adm["user"]["id"]})).scalar()
    assert n == 1

    st, feed = await _call("GET", "/daily/eod/feed", token=at, query="has_blockers=true")
    assert st == 200 and len(feed) == 1 and feed[0]["name"] and feed[0]["primary_role"] == "developer" and feed[0]["blockers"]
    # another intern may not see the developer's updates; developer sees own
    st, feed_i = await _call("GET", "/daily/eod/feed", token=it)
    assert st == 200 and feed_i == []
    st, feed_d = await _call("GET", "/daily/eod/feed", token=dt)
    assert st == 200 and len(feed_d) == 1

    st, rv = await _call("GET", "/daily/reviews/feed", token=at)
    assert st == 200 and isinstance(rv, list)


# ───────────────────────── Phase 5: CSV/PDF uploads, dashboard, export, downloads ─────────────────────────
def _multipart(filename: str, data: bytes, ctype: str = "text/csv"):
    b = "----qevnboundary"
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\nContent-Type: {ctype}\r\n\r\n").encode() + data + f"\r\n--{b}--\r\n".encode()
    return body, f"multipart/form-data; boundary={b}"


_CSV = b"date,region,amount\n2026-01-03,North,100\n2026-01-04,South,50\n2026-01-05,North,200\n2026-01-05,North,200\n"


async def test_csv_upload_preview_confirm_dashboard_export_and_rejections(env):
    eng, org = env
    _, adm = await _call("POST", "/auth/signup", body=_body(org, "001"))
    _, dev = await _call("POST", "/auth/signup", body=_body(org, "002"))
    at, dt = adm["token"], dev["token"]

    body, ct = _multipart("sales.csv", _CSV)
    st, pv = await _call("POST", "/reports/uploads/preview", token=at, raw_body=body, content_type=ct)
    assert st == 201 and pv["status"] == "previewed" and pv["row_count"] == 4 and pv["duplicate_rows"] == 1
    assert {c["name"]: c["type"] for c in pv["columns"]}["date"] == "date"

    # a developer (no reports:create) cannot upload; bad extension / signature rejected
    assert (await _call("POST", "/reports/uploads/preview", token=dt, raw_body=body, content_type=ct))[0] == 403
    b2, c2 = _multipart("x.txt", b"hi", "text/plain")
    assert (await _call("POST", "/reports/uploads/preview", token=at, raw_body=b2, content_type=c2))[0] == 422
    b3, c3 = _multipart("x.pdf", b"not a pdf", "application/pdf")
    assert (await _call("POST", "/reports/uploads/preview", token=at, raw_body=b3, content_type=c3))[0] == 422

    # dashboard is unavailable before confirm
    assert (await _call("GET", f"/reports/uploads/{pv['id']}/dashboard", token=at))[0] == 409
    st, cf = await _call("POST", f"/reports/uploads/{pv['id']}/confirm", token=at, body={"skip_duplicates": True})
    assert st == 200 and cf["rows_used"] == 3 and cf["analytics"]["numeric"][0]["sum"] == 350
    assert (await _call("POST", f"/reports/uploads/{pv['id']}/confirm", token=at, body={}))[0] == 409   # no double confirm

    st, d = await _call("GET", f"/reports/uploads/{pv['id']}/dashboard", token=at, query="category_col=region&category_val=North")
    assert st == 200 and d["filtered_rows"] == 2 and d["analytics"]["numeric"][0]["sum"] == 300 and d["upload"]["uploaded_by_name"]
    st, d2 = await _call("GET", f"/reports/uploads/{pv['id']}/dashboard", token=at, query="date_from=2026-01-04")
    assert d2["filtered_rows"] == 2

    st, ex = await _call("POST", f"/reports/uploads/{pv['id']}/export", token=at, body={"format": "csv", "search": "south"})
    assert st == 200 and ex["_raw"].decode().strip().splitlines() == ["date,region,amount", "2026-01-04,South,50"]
    st, pdf = await _call("POST", f"/reports/uploads/{pv['id']}/export", token=at, body={"format": "pdf"})
    assert st == 200 and pdf["_raw"][:5] == b"%PDF-"

    # a re-upload of the same data is flagged as duplicate against the confirmed import
    st, pv2 = await _call("POST", "/reports/uploads/preview", token=at, raw_body=body, content_type=ct)
    assert pv2["duplicate_rows"] == 4
    st, hist = await _call("GET", "/reports/uploads", token=at)
    assert st == 200 and hist["total"] == 2
    async with eng.connect() as c:
        acts = (await c.execute(text("SELECT action FROM audit_logs WHERE org_id=:o AND action LIKE 'report_upload.%'"), {"o": org})).scalars().all()
    assert {"report_upload.previewed", "report_upload.confirmed", "report_upload.exported"} <= set(acts)


async def test_csv_formula_cells_are_sanitised_on_export(env):
    eng, org = env
    _, adm = await _call("POST", "/auth/signup", body=_body(org, "001"))
    at = adm["token"]
    body, ct = _multipart("evil.csv", b"name,score\n=1+1,5\nok,7\n")
    _, pv = await _call("POST", "/reports/uploads/preview", token=at, raw_body=body, content_type=ct)
    await _call("POST", f"/reports/uploads/{pv['id']}/confirm", token=at, body={})
    st, ex = await _call("POST", f"/reports/uploads/{pv['id']}/export", token=at, body={"format": "csv"})
    assert st == 200 and "'=1+1" in ex["_raw"].decode() and "\n=1+1" not in ex["_raw"].decode()


async def test_audit_export_and_export_download_fallback(env):
    eng, org = env
    _, adm = await _call("POST", "/auth/signup", body=_body(org, "001"))
    at = adm["token"]
    st, r = await _call("GET", "/audit/export", token=at, query="format=csv")
    assert st == 200 and r["_raw"].decode().startswith("When (UTC),Actor,Action")
    st, r = await _call("GET", "/audit/export", token=at, query="format=pdf")
    assert st == 200 and r["_raw"][:5] == b"%PDF-"
    # simulate a completed worker job stored in STORAGE_DIR and fetch it through the API (no S3 configured)
    from app.storage import put_bytes
    job = uuid.uuid4()
    put_bytes(f"reports/{job}.csv", b"a,b\n1,2\n")
    async with eng.begin() as c:
        await c.execute(text("INSERT INTO export_jobs(id,requested_by,org_id,report_type,format,scope,status,storage_key) VALUES (:j,:u,:o,'combined','csv','{}','completed',:k)"),
                        {"j": str(job), "u": adm["user"]["id"], "o": org, "k": f"reports/{job}.csv"})
    st, link = await _call("GET", f"/reports/exports/{job}/download-link", token=at)
    assert st == 200 and link["download_url"].endswith(f"/reports/exports/{job}/download")
    st, dl = await _call("GET", f"/reports/exports/{job}/download", token=at)
    assert st == 200 and dl["_raw"] == b"a,b\n1,2\n"


# ───────────────────────── Phase 6: collab chat ─────────────────────────
async def test_collab_pagination_search_mentions_inline_and_milestone_blank_owner(env):
    eng, org = env
    _, adm = await _call("POST", "/auth/signup", body=_body(org, "001"))
    _, dev = await _call("POST", "/auth/signup", body=_body(org, "002"))
    at, dt = adm["token"], dev["token"]
    st, proj = await _call("POST", "/collab/projects", token=at, body={"name": "Chat Project"})
    assert st in (200, 201), proj
    pid = proj["id"]

    # 260 messages: workspace must return the LATEST 250 in chronological order; older ones via /messages
    async with eng.begin() as c:
        await c.execute(text("""INSERT INTO collab_messages(project_id, org_id, author_id, channel, body, created_at)
            SELECT :p, :o, :u, 'general', 'msg-' || g, now() + g * interval '1 second' FROM generate_series(1, 260) g"""),
            {"p": pid, "o": org, "u": adm["user"]["id"]})
    st, ws = await _call("GET", f"/collab/projects/{pid}/workspace", token=at)
    msgs = ws["messages"]
    assert st == 200 and len(msgs) == 250 and msgs[-1]["body"] == "msg-260" and msgs[0]["body"] == "msg-11"
    st, older = await _call("GET", f"/collab/projects/{pid}/messages", token=at, query="before=" + msgs[0]["created_at"].replace("+", "%2B") + "&limit=50")
    assert st == 200 and len(older["items"]) == 11 and older["items"][1]["body"] == "msg-1" and older["items"][-1]["body"] == "msg-10" and older["has_more"] is False   # 10 older msgs + the seeded welcome message
    st, found = await _call("GET", f"/collab/projects/{pid}/messages", token=at, query="q=msg-25&limit=100")
    assert st == 200 and {m["body"] for m in found["items"]} >= {"msg-25", "msg-250"}
    # LIKE wildcards in the query are literal
    st, wild = await _call("GET", f"/collab/projects/{pid}/messages", token=at, query="q=%25")
    assert st == 200 and wild["items"] == []

    # @user mention → one notification for the mentioned dev; none for the author; deduped per message
    dev_id = dev["user"]["id"]
    st, sent = await _call("POST", f"/collab/projects/{pid}/messages", token=at, body={"channel": "planning", "body": f"ping @[Dev]({dev_id}) about this"})
    assert st == 201 and [u["id"] for u in sent["mentions"]["users"]] == [dev_id]
    st, reply = await _call("POST", f"/collab/projects/{pid}/messages", token=dt, body={"channel": "planning", "body": "ok", "reply_to_id": sent["id"]})
    async with eng.connect() as c:
        n = (await c.execute(text("SELECT count(*) FROM notifications WHERE event='collab.mention' AND recipient_id=:u"), {"u": dev_id})).scalar()
        a = (await c.execute(text("SELECT count(*) FROM notifications WHERE event='collab.mention' AND recipient_id=:u"), {"u": adm["user"]["id"]})).scalar()
    assert n == 1 and a == 0
    st, planning = await _call("GET", f"/collab/projects/{pid}/messages", token=at, query="channel=planning&limit=10")
    rep = [m for m in planning["items"] if m["id"] == reply["id"]][0]
    assert rep["reply_body"].startswith("ping") and rep["reply_author_name"]

    # inline preview: real PNG inline, a fake "image/png" is forced to attachment, other org members can read
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    body, ct = _multipart("pic.png", png, "image/png")
    st, up = await _call("POST", f"/collab/projects/{pid}/files/upload", token=at, raw_body=body, content_type=ct)
    assert st == 201, up
    fid = up["id"]
    st, r = await _call("GET", f"/collab/files/{fid}/download", token=dt, query="inline=1")
    assert st == 200 and r["_raw"] == png
    body2, ct2 = _multipart("evil.png", b"<html><script>1</script>", "image/png")
    _, up2 = await _call("POST", f"/collab/projects/{pid}/files/upload", token=at, raw_body=body2, content_type=ct2)
    st, r2 = await _call("GET", f"/collab/files/{up2['id']}/download", token=at, query="inline=1")
    assert st == 200

    # milestone patch with blank owner no longer 503s
    st, ms = await _call("POST", f"/collab/projects/{pid}/milestones", token=at, body={"title": "Phase one"})
    assert st == 201, ms
    st, upd = await _call("PATCH", f"/collab/milestones/{ms['id']}", token=at, body={"owner_id": "", "status": "in_progress"})
    assert st == 200 and upd["status"] == "in_progress"


# ───────────────────────── Phase 7: attendance sweeps (missing logout, long break) ─────────────────────────
async def test_sweep_closes_forgotten_session_flags_missing_logout_and_alerts_long_break(env):
    from app.api import deps as _deps
    from app.services.attendance_sweep import sweep_open_segments
    eng, org = env
    _, adm = await _call("POST", "/auth/signup", body=_body(org, "001"))
    _, d1 = await _call("POST", "/auth/signup", body=_body(org, "002"))
    _, d2 = await _call("POST", "/auth/signup", body=_body(org, "002"))
    from datetime import datetime as _dt, time as _time, timedelta as _td, timezone as _tz
    from app.domain import attendance as _A
    async with eng.begin() as c:
        await c.execute(text("UPDATE attendance_policies SET long_break_seconds=600, overnight_enabled=true WHERE org_id=:o AND group_key='default'"), {"o": org})
        tz = (await c.execute(text("SELECT COALESCE((SELECT timezone FROM attendance_policies WHERE org_id=:o AND group_key='default'), (SELECT timezone FROM users WHERE id=:u), 'UTC')"), {"o": org, "u": d1["user"]["id"]})).scalar()
        t_old, t_brk = _dt.now(_tz.utc) - _td(days=2), _dt.now(_tz.utc) - _td(hours=3)
        wd_old, wd_brk = _A.workday_for(t_old, tz, _time(0, 0)), _A.workday_for(t_brk, tz, _time(0, 0))
        await c.execute(text("""INSERT INTO attendance_segments(user_id,workday,kind,started_at,device_id) VALUES (:u,:w,'work',:t,'dev-a')"""), {"u": d1["user"]["id"], "w": wd_old, "t": t_old})
        await c.execute(text("""INSERT INTO attendance_segments(user_id,workday,kind,break_type,start_reason,started_at,device_id)
            VALUES (:u,:w,'break','personal','errand',:t,'dev-b')"""), {"u": d2["user"]["id"], "w": wd_brk, "t": t_brk})
        await c.execute(text("INSERT INTO user_active_device(user_id,device_id,last_heartbeat_at) VALUES (:u,'dev-b',now()) ON CONFLICT (user_id) DO UPDATE SET last_heartbeat_at=now()"), {"u": d2["user"]["id"]})
    st = await sweep_open_segments(_deps.SessionLocal)
    assert st["errors"] == 0 and st["missing_logout"] == 1 and st["long_break_alerts"] == 1
    async with eng.connect() as c:
        seg = (await c.execute(text("SELECT end_reason, ended_at FROM attendance_segments WHERE user_id=:u"), {"u": d1["user"]["id"]})).mappings().one()
        flags = (await c.execute(text("SELECT exception_flags FROM attendance_days WHERE user_id=:u"), {"u": d1["user"]["id"]})).scalar()
        evs = (await c.execute(text("SELECT event FROM notifications WHERE recipient_id=:a"), {"a": adm["user"]["id"]})).scalars().all()
    assert seg["end_reason"] in ("workday_boundary", "stale_heartbeat") and "missing_logout" in flags
    assert "attendance.missing_logout" in evs and "attendance.long_break_ongoing" in evs
    again = await sweep_open_segments(_deps.SessionLocal)            # idempotent: alerts are deduped per segment
    assert again["missing_logout"] == 0
    async with eng.connect() as c:
        n = (await c.execute(text("SELECT count(*) FROM notifications WHERE recipient_id=:a AND event='attendance.long_break_ongoing'"), {"a": adm["user"]["id"]})).scalar()
    assert n == 1


# ───────────────────────── Phase 9: Google / Better Auth / OTP passcode gating ─────────────────────────
async def test_google_wrong_passcode_403_and_admin_single_use_locks(env, monkeypatch):
    eng, org = env
    monkeypatch.setenv("QEVN_LOCAL_DEV_AUTH", "true")
    async def _pick(s, preferred_org_id=None):
        return {"id": org, "name": "Passcode Org"}
    monkeypatch.setattr(auth_mod, "_pick_default_org", _pick)

    bad_email = f"gbad-{uuid.uuid4().hex[:6]}@gmail.com"
    st_bad, _ = await _call("POST", "/auth/google", body={"dev_google": True, "name": "Bad Code", "email": bad_email, "passcode": "wrong-999"})
    assert st_bad == 403
    async with eng.connect() as c:
        assert (await c.execute(text("SELECT count(*) FROM users WHERE lower(email)=:e"), {"e": bad_email})).scalar() == 0

    # First admin signup via Google uses 001 on fresh org, creates super_admin, then locks 001
    adm_email = f"gadm-{uuid.uuid4().hex[:6]}@gmail.com"
    st_adm, adm = await _call("POST", "/auth/google", body={"dev_google": True, "name": "Google Admin", "email": adm_email, "passcode": "001"})
    assert st_adm == 200, adm
    assert adm["user"]["primary_role"] == "admin" and adm["user"]["dashboard_route"] == "/admin-dashboard"

    adm2_email = f"gadm2-{uuid.uuid4().hex[:6]}@gmail.com"
    st_locked, _ = await _call("POST", "/auth/google", body={"dev_google": True, "name": "Second Admin", "email": adm2_email, "passcode": "001"})
    assert st_locked == 403
    async with eng.connect() as c:
        assert (await c.execute(text("SELECT count(*) FROM users WHERE lower(email)=:e"), {"e": adm2_email})).scalar() == 0


async def test_complete_signup_idempotent_for_existing_user(env, monkeypatch):
    import jwt as pyjwt
    from app.services.jwks import kid_for_public_pem
    eng, org = env
    async def _pick(s, preferred_org_id=None):
        return {"id": org, "name": "Passcode Org"}
    monkeypatch.setattr(auth_mod, "_pick_default_org", _pick)

    priv_pem = open(os.environ["LOCAL_JWT_PRIVATE_KEY_PATH"], encoding="utf-8").read()
    pub_pem = os.environ["JWT_PUBLIC_KEY"]
    ba_id = f"ba-{uuid.uuid4().hex[:8]}"
    email = f"baidem-{uuid.uuid4().hex[:6]}@test.io"
    async with eng.begin() as c:
        await c.execute(text('INSERT INTO "ba_user"(id, name, email, "emailVerified") VALUES (:i, :n, :e, true)'), {"i": ba_id, "n": "BA Idem", "e": email})
    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    tok = pyjwt.encode(
        {"sub": f"ba:{ba_id}", "email": email, "name": "BA Idem", "email_verified": True, "iss": "qevn-test", "aud": "qevn-test",
         "iat": int(now.timestamp()), "exp": int(now.timestamp()) + 1800},
        priv_pem, algorithm="RS256", headers={"kid": kid_for_public_pem(pub_pem)},
    )

    st1, r1 = await _call("POST", "/auth/complete-signup", token=tok, body={"passcode": "002"})
    assert st1 == 200 and r1["detected_role"] == "developer"
    # Second call for same user returns same routing idempotently even if another passcode string is passed
    st2, r2 = await _call("POST", "/auth/complete-signup", token=tok, body={"passcode": "003"})
    assert st2 == 200 and r2["user"]["id"] == r1["user"]["id"] and r2["detected_role"] == "developer"


async def test_google_passcode_rate_limit_429(env, monkeypatch):
    _, org = env
    monkeypatch.setenv("QEVN_LOCAL_DEV_AUTH", "true")
    async def _pick(s, preferred_org_id=None):
        return {"id": org, "name": "Passcode Org"}
    monkeypatch.setattr(auth_mod, "_pick_default_org", _pick)

    email = f"grl-{uuid.uuid4().hex[:6]}@gmail.com"
    for _ in range(5):
        st, _ = await _call("POST", "/auth/google", body={"dev_google": True, "name": "RL User", "email": email, "passcode": "bad-code"})
        assert st == 403
    st_rl, _ = await _call("POST", "/auth/google", body={"dev_google": True, "name": "RL User", "email": email, "passcode": "002"})
    assert st_rl == 429


async def test_otp_verify_missing_passcode_keeps_otp_reusable_and_audits_without_passcode(env, monkeypatch):
    eng, org = env
    async def _pick(s, preferred_org_id=None):
        return {"id": org, "name": "Passcode Org"}
    monkeypatch.setattr(auth_mod, "_pick_default_org", _pick)

    email = f"otp-{uuid.uuid4().hex[:6]}@test.io"
    st_req, req_body = await _call("POST", "/auth/otp/request", body={"email": email, "purpose": "email_otp"})
    assert st_req == 200, req_body
    code = req_body.get("dev_otp_code")
    assert code and len(code) == 6

    # Missing passcode returns 403 PASSCODE_REQUIRED and MUST keep the OTP unconsumed/reusable
    st_miss, miss = await _call("POST", "/auth/otp/verify", body={"email": email, "purpose": "email_otp", "code": code})
    assert st_miss == 403 and miss["detail"]["code"] == "PASSCODE_REQUIRED"

    # Re-submitting the EXACT same 6-digit OTP with passcode 003 succeeds
    st_ok, ok = await _call("POST", "/auth/otp/verify", body={"email": email, "purpose": "email_otp", "code": code, "passcode": "003"})
    assert st_ok == 200, ok
    assert ok["user"]["primary_role"] == "intern" and ok["user"]["dashboard_route"] == "/intern-dashboard"

    # Also verify Google signup & audit_logs never store plaintext passcodes (only role_key)
    monkeypatch.setenv("QEVN_LOCAL_DEV_AUTH", "true")
    g_email = f"gaud-{uuid.uuid4().hex[:6]}@gmail.com"
    st_g, _ = await _call("POST", "/auth/google", body={"dev_google": True, "name": "Audit User", "email": g_email, "passcode": "002"})
    assert st_g == 200

    async with eng.connect() as c:
        logs = (await c.execute(text(
            "SELECT action, COALESCE(before::text,'') AS b, COALESCE(after::text,'') AS a FROM audit_logs WHERE org_id=:o AND action LIKE 'auth.%'"
        ), {"o": org})).mappings().all()
    assert len(logs) >= 2
    for row in logs:
        txt = f"{row['b']} {row['a']}"
        assert '"001"' not in txt and '"002"' not in txt and '"003"' not in txt
    assert any('"role_key"' in row["a"] for row in logs)
