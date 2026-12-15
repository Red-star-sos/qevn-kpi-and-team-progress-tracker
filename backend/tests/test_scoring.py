from decimal import Decimal as D
import pytest
from app.domain.scoring import *

def spec(i, dirn, w, **k): return KpiSpec(i, dirn, D(w), **{a: (D(b) if b is not None and not isinstance(b, bool) else b) for a, b in k.items()})

# AC-01: role with 2 KRAs / 3 KPIs: weights validate
def test_ac01_weights_validate():
    assert validate_weights({"k1": D(60), "k2": D(40)}, {"k1": {"a": D(50), "b": D(50)}, "k2": {"c": D(100)}}) == []
    errs = validate_weights({"k1": D(60), "k2": D(30)}, {"k1": {"a": D(50), "b": D(40)}, "k2": {"c": D(100)}})
    assert len(errs) == 2
    assert validate_weights({"k1": D(30)}, {}, mode="custom") == []        # explicit alternative weighting model

@pytest.mark.parametrize("dirn,kw,actual,raw", [
    (Direction.HIGHER, dict(target=10), "8", "80"),                          # PRD example
    (Direction.LOWER, dict(target=2), "2.5", "80"),                          # PRD example
    (Direction.WITHIN_RANGE, dict(range_low=4, range_high=5), "4.5", "100"),
    (Direction.WITHIN_RANGE, dict(range_low=4, range_high=5, range_tolerance=2), "3", "50"),
    (Direction.BINARY, {}, "1", "100"), (Direction.BINARY, {}, "0", "0"),
    (Direction.HIGHER, dict(target=10), "15", "150"),
])
def test_attainment(dirn, kw, actual, raw):
    r = compute_kpi(spec("x", dirn, 100, **kw), D(actual))
    assert r.raw_attainment == D(raw)

def test_overachievement_cap_and_separate_storage():
    r = compute_kpi(spec("x", Direction.HIGHER, 100, target=10), D(15))
    assert (r.raw_actual, r.raw_attainment, r.capped_attainment) == (D(15), D(150), D(120))
    r2 = compute_kpi(spec("x", Direction.HIGHER, 100, target=10, cap=150), D(15))
    assert r2.capped_attainment == D(150)

def test_lower_is_better_zero_boundary():
    assert compute_kpi(spec("x", Direction.LOWER, 1, target=2), D(0)).raw_attainment == D(120)
    assert compute_kpi(spec("x", Direction.LOWER, 1, target=0), D(0)).raw_attainment == D(100)
    assert compute_kpi(spec("x", Direction.LOWER, 1, target=0), D(3)).raw_attainment == D(0)

def test_ratio_and_zero_denominator():
    s = spec("x", Direction.RATIO, 1, target=50)
    assert compute_kpi(s, D(10), D(40)).raw_attainment == D(50)               # 25% vs 50% target
    assert compute_kpi(s, D(10), D(0)).status is Status.MISSING

def test_weighted_rollup_formula():
    rs = [compute_kpi(spec("a", Direction.HIGHER, 50, target=10), D(8)), compute_kpi(spec("b", Direction.HIGHER, 50, target=10), D(12))]
    k = kra_score(rs)                                                          # (80*50+120*50)/100 = 100
    assert k.score == D(100) and k.is_final and k.completeness == D(100)
    o = overall_score([("k1", D(60), k), ("k2", D(40), Rollup(D(50), D(100), (), True))])
    assert o.score == D(80)                                                    # 100*.6 + 50*.4

# AC-14: no actual by cycle close => Missing/Incomplete, never silently zero
def test_ac14_missing_not_zero():
    r = compute_kpi(spec("a", Direction.HIGHER, 100, target=10), None)
    assert r.status is Status.MISSING and r.capped_attainment is None
    k = kra_score([r, compute_kpi(spec("b", Direction.HIGHER, 100, target=10), D(10))])
    assert k.score == D(100) and not k.is_final and k.missing == ("a",) and k.completeness == D(50)
    assert not overall_score([("k", D(100), k)]).is_final
    z = compute_kpi(spec("a", Direction.HIGHER, 100, target=10, zero_if_missing=True) if False else KpiSpec("a", Direction.HIGHER, D(100), D(10), zero_if_missing=True), None)
    assert z.status is Status.COMPUTED and z.capped_attainment == D(0)         # only when KPI definition says so

def test_target_precedence_individual_wins():
    assert resolve_target({"org": D(10), "team": D(12), "individual": D(8)}, D(5)) == (D(8), "individual")
    assert resolve_target({"org": D(10), "department": D(11)}, D(5)) == (D(11), "department")
    assert resolve_target({}, D(5)) == (D(5), "template")

def test_determinism():
    s = spec("x", Direction.LOWER, 1, target=3)
    assert compute_kpi(s, D("7")) == compute_kpi(s, D("7"))
