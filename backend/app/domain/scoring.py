"""Deterministic KPI/KRA scoring engine (PRD §6.1). Pure functions, Decimal math, no I/O, no LLM."""
from __future__ import annotations
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum
from typing import Mapping, Optional, Sequence

CALC_VERSION = "scoring/1.0"
D = Decimal
HUNDRED = D(100)
_Q = D("0.0001")
_TOL = D("0.0001")


def q(x: Decimal) -> Decimal:
    return x.quantize(_Q, rounding=ROUND_HALF_UP)


class Direction(str, Enum):
    HIGHER = "higher_is_better"
    LOWER = "lower_is_better"
    WITHIN_RANGE = "within_range"
    BINARY = "binary_milestone"
    RATIO = "percentage_ratio"


class Status(str, Enum):
    COMPUTED = "computed"
    MISSING = "missing"


@dataclass(frozen=True)
class KpiSpec:
    kpi_id: str
    direction: Direction
    weight: Decimal
    target: Optional[Decimal] = None
    range_low: Optional[Decimal] = None
    range_high: Optional[Decimal] = None
    range_tolerance: Optional[Decimal] = None   # distance outside range at which attainment hits 0
    cap: Decimal = D(120)                       # configurable overachievement cap (default 120%)
    zero_if_missing: bool = False               # only when the KPI definition explicitly says so


@dataclass(frozen=True)
class KpiResult:
    kpi_id: str
    status: Status
    weight: Decimal
    raw_actual: Optional[Decimal] = None
    raw_attainment: Optional[Decimal] = None
    capped_attainment: Optional[Decimal] = None
    note: str = ""


def compute_kpi(spec: KpiSpec, actual: Optional[Decimal], denominator: Optional[Decimal] = None) -> KpiResult:
    """Returns raw actual, raw attainment and capped attainment (stored separately)."""
    if spec.weight < 0 or spec.cap < 0: raise ValueError("KPI weight and cap must be non-negative")
    d = spec.direction
    missing = actual is None or (d is Direction.RATIO and (denominator is None or denominator == 0))
    if missing:
        if spec.zero_if_missing:
            return KpiResult(spec.kpi_id, Status.COMPUTED, spec.weight, None, D(0), D(0), "explicit_zero_if_missing")
        return KpiResult(spec.kpi_id, Status.MISSING, spec.weight, note="no_actual")

    note = ""
    if d is Direction.HIGHER:
        _need_target(spec, positive=True)
        raw = max(D(0), actual / spec.target * HUNDRED)
    elif d is Direction.LOWER:
        if actual < 0:
            raise ValueError("lower_is_better actual cannot be negative")
        t = _need_target(spec)
        if actual == 0:                       # boundary: nothing consumed => best possible
            raw = HUNDRED if t == 0 else spec.cap
            note = "zero_actual_boundary"
        elif t == 0:
            raw = D(0)
        else:
            raw = t / actual * HUNDRED
    elif d is Direction.WITHIN_RANGE:
        lo, hi = spec.range_low, spec.range_high
        if lo is None or hi is None or hi < lo:
            raise ValueError("within_range requires range_low <= range_high")
        if lo <= actual <= hi:
            raw = HUNDRED
        else:
            dist = lo - actual if actual < lo else actual - hi
            tol = spec.range_tolerance if spec.range_tolerance is not None else (hi - lo)
            raw = D(0) if tol <= 0 else max(D(0), HUNDRED * (1 - dist / tol))
            note = "outside_range_linear_penalty"
    elif d is Direction.BINARY:                # actual = approved fraction of milestone weight (0..1)
        if not (D(0) <= actual <= D(1)):
            raise ValueError("binary_milestone actual must be within [0,1]")
        raw = actual * HUNDRED
    elif d is Direction.RATIO:
        if denominator is not None and denominator < 0: raise ValueError("ratio denominator cannot be negative")
        if actual < 0: raise ValueError("ratio numerator cannot be negative")
        pct = actual / denominator * HUNDRED
        raw = pct if spec.target is None else pct / _need_target(spec, positive=True) * HUNDRED
    else:  # pragma: no cover
        raise ValueError(d)
    raw = q(raw)
    return KpiResult(spec.kpi_id, Status.COMPUTED, spec.weight, actual, raw, min(raw, spec.cap), note)


def _need_target(spec: KpiSpec, positive: bool = False) -> Decimal:
    if spec.target is None or (positive and spec.target <= 0):
        raise ValueError(f"KPI {spec.kpi_id}: invalid target for {spec.direction.value}")
    return spec.target


@dataclass(frozen=True)
class Rollup:
    score: Optional[Decimal]          # None => nothing to score
    completeness: Decimal             # % of weight backed by data
    missing: tuple[str, ...]
    is_final: bool                    # False while anything is missing/incomplete (never silently zeroed)


def weighted(items: Sequence[tuple[str, Decimal, Optional[Decimal]]]) -> Rollup:
    """items = (id, weight, value|None). score = Σ(v·w)/Σ(w of present)."""
    if any(w < 0 for _,w,_ in items): raise ValueError("weights must be non-negative")
    tot = sum((w for _, w, _ in items), D(0))
    present = [(i, w, v) for i, w, v in items if v is not None]
    missing = tuple(i for i, _, v in items if v is None)
    pw = sum((w for _, w, _ in present), D(0))
    if not present or pw == 0:
        return Rollup(None, D(0), missing, False)
    score = q(sum((v * w for _, w, v in present), D(0)) / pw)
    comp = q(pw / tot * HUNDRED) if tot else D(0)
    return Rollup(score, comp, missing, not missing)


def kra_score(results: Sequence[KpiResult]) -> Rollup:
    return weighted([(r.kpi_id, r.weight, r.capped_attainment if r.status is Status.COMPUTED else None) for r in results])


def overall_score(kras: Sequence[tuple[str, Decimal, Rollup]]) -> Rollup:
    base = weighted([(i, w, r.score) for i, w, r in kras])
    tot = sum((w for _, w, _ in kras), D(0))
    comp = q(sum((w * r.completeness for _, w, r in kras), D(0)) / tot) if tot else D(0)
    missing = tuple(m for _, _, r in kras for m in r.missing) + base.missing
    return Rollup(base.score, comp, missing, all(r.is_final for _, _, r in kras) and base.is_final)


def validate_weights(kra_weights: Mapping[str, Decimal], kpi_weights: Mapping[str, Mapping[str, Decimal]], mode: str = "sum_100") -> list[str]:
    """ROLE-05. Returns human-readable errors; empty list => valid."""
    if mode != "sum_100":
        errs=[f"{k}: weight must be >= 0" for k, w in kra_weights.items() if w < 0]
        for kra,kw in kpi_weights.items():
            if not kw: errs.append(f"KRA {kra} has no KPIs")
            errs.extend(f"{kra}/{k}: weight must be >= 0" for k,w in kw.items() if w<0)
        return errs
    errs = []
    errs.extend(f"{k}: weight must be >= 0" for k,w in kra_weights.items() if w<0)
    if abs(sum(kra_weights.values(), D(0)) - HUNDRED) > _TOL:
        errs.append(f"KRA weights sum to {sum(kra_weights.values(), D(0))}, expected 100")
    for kra, kw in kpi_weights.items():
        if not kw:
            errs.append(f"KRA {kra} has no KPIs")
        elif any(w<0 for w in kw.values()):
            errs.extend(f"{kra}/{k}: weight must be >= 0" for k,w in kw.items() if w<0)
        elif abs(sum(kw.values(), D(0)) - HUNDRED) > _TOL:
            errs.append(f"KPI weights in KRA {kra} sum to {sum(kw.values(), D(0))}, expected 100")
    for kra in kra_weights:
        if kra not in kpi_weights:
            errs.append(f"KRA {kra} has no KPIs")
    return errs


_PRECEDENCE = ("individual", "team", "department", "org")


def resolve_target(overrides: Mapping[str, Decimal], template_default: Optional[Decimal]) -> tuple[Optional[Decimal], str]:
    """GOAL-03: individual > team > department > org > template default."""
    for lvl in _PRECEDENCE:
        if lvl in overrides:
            return overrides[lvl], lvl
    return template_default, "template"
