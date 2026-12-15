import pytest
from app.domain.rbac import *

ORG = "o1"
def U(i, team="t1", dept="d1", mgr=None, org=ORG): return UserCtx(i, org, dept, team, mgr)
def P(user, grants, **k): return Principal(user, {g: frozenset(s) for g, s in grants.items()}, **k)

# AC-11: manager outside assigned team scope is denied, whatever ID is supplied
def test_ac11_out_of_scope_denied():
    mgr = P(U("m", team="t1"), {("reports", "view"): {"team"}})
    assert allows(mgr, "reports", "view", U("e1", team="t1"))
    assert not allows(mgr, "reports", "view", U("e2", team="t9"))
    assert not allows(mgr, "reports", "view", U("e3", team="t1", org="other"))   # tenant boundary
    with pytest.raises(Forbidden): require(mgr, "reports", "view", U("e2", team="t9"))

def test_scopes():
    lead = P(U("l"), {("tasks", "assign"): {"direct_reports"}})
    assert allows(lead, "tasks", "assign", U("a", mgr="l")) and not allows(lead, "tasks", "assign", U("b", mgr="x"))
    emp = P(U("e"), {("reports", "view"): {"self"}})
    assert allows(emp, "reports", "view", U("e")) and not allows(emp, "reports", "view", U("f"))
    rev = P(U("r"), {("tasks", "approve"): {"assigned"}})
    assert allows(rev, "tasks", "approve", U("x"), assignees=["r"]) and not allows(rev, "tasks", "approve", U("x"), assignees=["q"])
    adm = P(U("a"), {("reports", "export"): {"org_wide"}})
    assert allows(adm, "reports", "export", U("z", team="zz", dept="dd"))
    assert not allows(emp, "reports", "export")                                   # action not granted at all
    mgr_dept = P(U("m"), {("reports", "view"): {"department"}}, managed_department_ids=frozenset({"d7"}))
    assert allows(mgr_dept, "reports", "view", U("q", dept="d7")) and not allows(mgr_dept, "reports", "view", U("q", dept="d8"))

def test_employment_type_is_not_a_permission():          # intern with team-lead role works; intern without role gets nothing
    assert not allows(P(U("intern"), {}), "tasks", "assign", U("x"))
    assert allows(P(U("intern"), {("tasks", "assign"): {"team"}}), "tasks", "assign", U("x"))
