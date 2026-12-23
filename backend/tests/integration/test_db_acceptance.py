"""Needs a real PostgreSQL with db/schema.sql loaded:  DATABASE_URL=postgresql+asyncpg://…  pytest tests/integration"""
import asyncio, os, uuid
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from app.services import attendance_service as svc
from app.domain.rbac import Forbidden

URL = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="DATABASE_URL not set")


@pytest.fixture
async def env():
    eng = create_async_engine(URL, poolclass=NullPool)
    mk = async_sessionmaker(eng, expire_on_commit=False, autobegin=False)
    ids = {}
    async with eng.begin() as c:
        ids["org"] = (await c.execute(text("INSERT INTO organizations(name) VALUES ('t') RETURNING id"))).scalar()
        for k, et in (("emp", "intern"), ("mgr", "employee"), ("other", "employee")):
            ids[k] = (await c.execute(text("INSERT INTO users(org_id,auth_subject,email,name,employment_type,status) VALUES (:o,:s,:e,:n,:t,'active') RETURNING id"),
                                      dict(o=ids["org"], s=f"s-{uuid.uuid4()}", e=f"{uuid.uuid4()}@x.io", n=k, t=et))).scalar()
        await c.execute(text("INSERT INTO attendance_policies(org_id,workdays) VALUES (:o,'{1,2,3,4,5,6,7}')"), dict(o=ids["org"]))
    yield mk, ids, eng
    await eng.dispose()


def key(): return str(uuid.uuid4())


async def test_idempotent_replay_and_state_changes(env):
    mk, ids, _ = env
    async with mk() as s: a = await svc.perform(s, user_id=str(ids["emp"]), action="start", device_id="d1", idem_key="K1")
    async with mk() as s: b = await svc.perform(s, user_id=str(ids["emp"]), action="start", device_id="d1", idem_key="K1")
    assert a == b and a["state"] == "working"                                    # NFR-13: replay returns stored response
    async with mk() as s: bs = await svc.perform(s, user_id=str(ids["emp"]), action="break_start", device_id="d1", idem_key=key(), break_type="meal", break_reason="lunch")
    assert bs["state"] == "on_break"
    async with mk() as s: br = await svc.perform(s, user_id=str(ids["emp"]), action="break_end", device_id="d1", idem_key=key())
    assert br["state"] == "working"
    async with mk() as s: en = await svc.perform(s, user_id=str(ids["emp"]), action="end", device_id="d1", idem_key=key())
    assert en["state"] == "logged_out_ended"
    async with mk() as s: re = await svc.perform(s, user_id=str(ids["emp"]), action="start", device_id="d1", idem_key=key())   # re-login => new segment
    assert re["state"] == "working"


# AC-08: parallel start from two devices => exactly one wins, no overlap/double count
async def test_ac08_concurrent_devices(env):
    mk, ids, eng = env
    async def go(dev):
        try:
            async with mk() as s: return await svc.perform(s, user_id=str(ids["emp"]), action="start", device_id=dev, idem_key=key())
        except svc.AttendanceError as e: return e.code
    res = await asyncio.gather(*[go(f"dev{i}") for i in range(8)])
    assert sum(isinstance(r, dict) for r in res) == 1
    assert set(r for r in res if isinstance(r, str)) <= {"ACTIVE_ON_OTHER_DEVICE", "ALREADY_ACTIVE"}
    async with eng.connect() as c:
        assert (await c.execute(text("SELECT count(*) FROM attendance_segments WHERE user_id=:u AND ended_at IS NULL"), dict(u=ids["emp"]))).scalar() == 1


async def test_ac08_explicit_transfer_closes_previous(env):
    mk, ids, eng = env
    async with mk() as s: await svc.perform(s, user_id=str(ids["emp"]), action="start", device_id="A", idem_key=key())
    with pytest.raises(svc.AttendanceError) as e:
        async with mk() as s: await svc.perform(s, user_id=str(ids["emp"]), action="start", device_id="B", idem_key=key())
    assert e.value.code == "ACTIVE_ON_OTHER_DEVICE"
    async with mk() as s: r = await svc.perform(s, user_id=str(ids["emp"]), action="start", device_id="B", idem_key=key(), transfer=True)
    assert r["state"] == "working"
    async with eng.connect() as c:
        assert (await c.execute(text("SELECT end_reason FROM attendance_segments WHERE user_id=:u AND device_id='A'"), dict(u=ids["emp"]))).scalar() == "transferred"


async def test_db_backstops_overlap_and_append_only(env):
    mk, ids, eng = env
    async with eng.begin() as c:
        await c.execute(text("INSERT INTO attendance_segments(user_id,workday,kind,started_at,ended_at,device_id) VALUES (:u,current_date,'work',now()-interval '3h',now()-interval '2h','d')"), dict(u=ids["emp"]))
    with pytest.raises(DBAPIError):                                              # overlapping interval rejected by exclusion constraint
        async with eng.begin() as c:
            await c.execute(text("INSERT INTO attendance_segments(user_id,workday,kind,started_at,ended_at,device_id) VALUES (:u,current_date,'work',now()-interval '150min',now()-interval '1h','d2')"), dict(u=ids["emp"]))
    with pytest.raises(DBAPIError):                                              # closed segment immutable
        async with eng.begin() as c: await c.execute(text("UPDATE attendance_segments SET ended_at=now() WHERE user_id=:u"), dict(u=ids["emp"]))
    with pytest.raises(DBAPIError):                                              # audit log append-only (AUD-05)
        async with eng.begin() as c:
            await c.execute(text("INSERT INTO audit_logs(action,entity_type,entity_id) VALUES ('x','y','1')"))
        async with eng.begin() as c: await c.execute(text("DELETE FROM audit_logs"))


# AC-10: correction → approval appends an adjustment + audit; original segments untouched; no self-approval
async def test_ac10_correction_flow(env):
    mk, ids, eng = env
    from datetime import date
    cid = await svc.request_correction(mk(), user_id=str(ids["emp"]), workday=date.today(), delta_work_seconds=1800, reason="forgot to start timer")
    with pytest.raises(svc.AttendanceError) as e:
        await svc.decide_correction(mk(), correction_id=cid, approver_id=str(ids["emp"]), approve=True, decision_reason="me", authorize=lambda u: None)
    assert e.value.code == "SELF_APPROVAL_FORBIDDEN"
    def deny(_): raise Forbidden("out of scope")
    with pytest.raises(Forbidden):
        await svc.decide_correction(mk(), correction_id=cid, approver_id=str(ids["other"]), approve=True, decision_reason="x", authorize=deny)
    await svc.decide_correction(mk(), correction_id=cid, approver_id=str(ids["mgr"]), approve=True, decision_reason="verified with lead", authorize=lambda u: None)
    async with mk() as s: t = await svc.perform(s, user_id=str(ids["emp"]), action="today", device_id="d", idem_key="-")
    assert t["net_seconds"] == 1800
    async with eng.connect() as c:
        assert (await c.execute(text("SELECT count(*) FROM audit_logs WHERE entity_id=:i"), dict(i=cid))).scalar() == 2   # requested + approved


# RBAC-07: last active Super Admin cannot be removed/deactivated, even concurrently
async def test_rbac07_last_super_admin(env):
    mk, ids, eng = env
    async with eng.begin() as c:
        rid = (await c.execute(text("INSERT INTO roles(org_id,key,name,is_super_admin) VALUES (:o,'sa','Super Admin',true) RETURNING id"), dict(o=ids["org"]))).scalar()
        for k in ("mgr", "other"):
            await c.execute(text("INSERT INTO user_roles(user_id,role_id) VALUES (:u,:r)"), dict(u=ids[k], r=rid))
    async def deactivate(k):
        try:
            async with eng.begin() as c: await c.execute(text("UPDATE users SET status='deactivated' WHERE id=:u"), dict(u=ids[k]))
            return "ok"
        except DBAPIError as e: return "blocked" if "LAST_SUPER_ADMIN" in str(e) else repr(e)
    res = await asyncio.gather(deactivate("mgr"), deactivate("other"))
    assert sorted(res) == ["blocked", "ok"]


# AC-15: published template versions are immutable
async def test_ac15_published_version_immutable(env):
    _, ids, eng = env
    async with eng.begin() as c:
        t = (await c.execute(text("INSERT INTO role_templates(org_id,key,name) VALUES (:o,'bd','BD') RETURNING id"), dict(o=ids["org"]))).scalar()
        v = (await c.execute(text("INSERT INTO role_template_versions(template_id,version) VALUES (:t,1) RETURNING id"), dict(t=t))).scalar()
        k = (await c.execute(text("INSERT INTO kras(template_version_id,name,weight) VALUES (:v,'k',100) RETURNING id"), dict(v=v))).scalar()
        await c.execute(text("UPDATE role_template_versions SET status='published' WHERE id=:v"), dict(v=v))
    with pytest.raises(DBAPIError):
        async with eng.begin() as c: await c.execute(text("UPDATE kras SET weight=50 WHERE id=:k"), dict(k=k))
    with pytest.raises(DBAPIError):
        async with eng.begin() as c: await c.execute(text("INSERT INTO kpis(kra_id,name,metric_type,direction,cadence,aggregation,weight) VALUES (:k,'x','number','higher_is_better','weekly','sum',100)"), dict(k=k))


# TASK-03 / AC-04 DB-level guards
async def test_task_constraints(env):
    _, ids, eng = env
    base = dict(o=ids["org"], u=ids["emp"])
    with pytest.raises(IntegrityError):                                          # no due date and no reason
        async with eng.begin() as c: await c.execute(text("INSERT INTO tasks(org_id,title,description,status,primary_owner_id,created_by) VALUES (:o,'t','d','assigned',:u,:u)"), base)
    with pytest.raises(IntegrityError):                                          # blocked needs reason+owner
        async with eng.begin() as c: await c.execute(text("INSERT INTO tasks(org_id,title,description,status,primary_owner_id,created_by,no_deadline_reason) VALUES (:o,'t','d','blocked',:u,:u,'n/a')"), base)
