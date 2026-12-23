"""Goal cycle publishing, KPI actuals, target changes, live attainment and deterministic cycle close."""
from __future__ import annotations
import json
from datetime import date
from decimal import Decimal
from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_principal, get_session, require_orgwide, require_perm
from app.api.forecasts import enqueue_forecast_job, notify_forecast_worker
from app.domain.rbac import Forbidden, UserCtx, allows, require
from app.domain.scoring import Direction, KpiSpec, compute_kpi, kra_score, overall_score, resolve_target
from app.forecast import FORECAST_CALC_VERSION

router = APIRouter(prefix="/cycles", tags=["goals"])


class CycleBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    start_date: date
    end_date: date
    frequency: str = "quarterly"
    review_owner_id: str | None = None
    cap_pct: Decimal = Decimal(120)


class CycleEditBody(BaseModel):
    name: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    frequency: str | None = None
    review_owner_id: str | None = None
    cap_pct: Decimal | None = None


class ActualBody(BaseModel):
    value: Decimal | None = None
    denominator: Decimal | None = None
    source: str = "manual"
    evidence: list = []


class ActualDecisionBody(BaseModel):
    approve: bool
    comment: str | None = None


class TargetRequest(BaseModel):
    target: Decimal
    effective_from: date
    reason: str = Field(min_length=3)


class TargetDecisionBody(BaseModel):
    approve: bool


class OverrideBody(BaseModel):
    kpi_id: str
    level: str
    ref_id: str | None = None
    target: Decimal


class ExceptionBody(BaseModel):
    assignment_id: str
    reason: str = Field(min_length=3)


async def _ctx(s, uid):
    async def read():
        r = (await s.execute(text("SELECT id,org_id,department_id,team_id,manager_id FROM users WHERE id=:u"), {"u": uid})).mappings().first()
        return (
            UserCtx(
                str(r["id"]),
                str(r["org_id"]),
                str(r["department_id"]) if r["department_id"] else None,
                str(r["team_id"]) if r["team_id"] else None,
                str(r["manager_id"]) if r["manager_id"] else None,
            )
            if r
            else None
        )

    if s.in_transaction():
        return await read()
    async with s.begin():
        return await read()


def _kpi_spec_from_snapshot(kpi_id: str, snap: dict, target_val: Decimal | None, cycle_cap: Decimal) -> KpiSpec:
    direction = Direction(snap.get("direction") or "higher_is_better")
    weight = Decimal(str(snap.get("kw") or snap.get("weight") or 1))
    cap = Decimal(str(snap.get("cap_pct") or cycle_cap or 120))
    return KpiSpec(
        kpi_id,
        direction,
        weight,
        target=target_val if direction not in (Direction.BINARY, Direction.WITHIN_RANGE) else None,
        range_low=Decimal(str(snap["range_low"])) if snap.get("range_low") is not None else None,
        range_high=Decimal(str(snap["range_high"])) if snap.get("range_high") is not None else None,
        range_tolerance=Decimal(str(snap["range_tolerance"])) if snap.get("range_tolerance") is not None else None,
        cap=cap,
        zero_if_missing=bool(snap.get("zero_if_missing")),
    )


@router.get("")
async def list_cycles(p=Depends(require_perm("cycles", "view")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        rows = (
            await s.execute(
                text("""
                    SELECT c.id, c.name, c.start_date, c.end_date, c.frequency, c.status, c.cap_pct, c.revision,
                           c.green_threshold, c.amber_threshold, c.min_elapsed_fraction, c.min_data_points,
                           c.stale_update_days, c.red_escalation_days,
                           c.review_owner_id, ro.name AS review_owner_name, c.published_at, c.closed_at,
                           count(DISTINCT a.user_id) AS participant_count,
                           count(DISTINCT a.id) AS assignment_count
                    FROM goal_cycles c
                    LEFT JOIN users ro ON ro.id = c.review_owner_id
                    LEFT JOIN cycle_kpi_assignments a ON a.cycle_id = c.id
                    WHERE c.org_id = :o
                    GROUP BY c.id, ro.name
                    ORDER BY c.start_date DESC
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()
    return [dict(r) for r in rows]


@router.get("/{cycle_id}")
async def cycle_detail(cycle_id: str, p=Depends(require_perm("cycles", "view")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        c = (
            await s.execute(
                text("SELECT c.*, ro.name AS review_owner_name FROM goal_cycles c LEFT JOIN users ro ON ro.id=c.review_owner_id WHERE c.id=:c AND c.org_id=:o"),
                {"c": cycle_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not c:
            raise HTTPException(404)
        overrides = (
            await s.execute(
                text("""
                    SELECT o.*, k.name AS kpi_name, kr.name AS kra_name
                    FROM kpi_target_overrides o
                    JOIN kpis k ON k.id = o.kpi_id
                    JOIN kras kr ON kr.id = k.kra_id
                    WHERE o.cycle_id = :c
                    ORDER BY o.created_at DESC
                """),
                {"c": cycle_id},
            )
        ).mappings().all()
        exceptions = (
            await s.execute(
                text("""
                    SELECT ex.*, u.name AS recorded_by_name, a.user_id, target_u.name AS user_name, a.kpi_snapshot->>'kpi_name' AS kpi_name
                    FROM cycle_close_exceptions ex
                    JOIN users u ON u.id = ex.recorded_by
                    LEFT JOIN cycle_kpi_assignments a ON a.id = ex.assignment_id
                    LEFT JOIN users target_u ON target_u.id = a.user_id
                    WHERE ex.cycle_id = :c
                    ORDER BY ex.recorded_at DESC
                """),
                {"c": cycle_id},
            )
        ).mappings().all()
        role_tpl = (
            await s.execute(
                text("""
                    SELECT rt.name AS role_name, rtv.purpose
                    FROM role_assignments ra
                    JOIN role_template_versions rtv ON rtv.id = ra.template_version_id
                    JOIN role_templates rt ON rt.id = rtv.template_id
                    WHERE ra.user_id = :u AND (ra.effective_to IS NULL OR ra.effective_to >= CURRENT_DATE)
                    ORDER BY ra.effective_from DESC LIMIT 1
                """),
                {"u": p.user.user_id},
            )
        ).mappings().first()
    c_start = c["start_date"]
    c_end = c["end_date"]
    today = date.today()
    total_days = max(1, (c_end - c_start).days + 1)
    elapsed_days = min(total_days, max(0, (today - c_start).days + 1)) if today >= c_start else 0
    return {
        "cycle": dict(c),
        "target_overrides": [dict(x) for x in overrides],
        "exceptions": [dict(x) for x in exceptions],
        "role_purpose": role_tpl["purpose"] if role_tpl else None,
        "role_name": role_tpl["role_name"] if role_tpl else None,
        "cycle_progress": {
            "days_remaining": max(0, (c_end - today).days),
            "elapsed_pct": round((elapsed_days / total_days) * 100, 1),
        },
    }


@router.post("", status_code=201)
async def create_cycle(b: CycleBody, p=Depends(require_perm("cycles", "create")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "cycles", "create")
    if b.end_date < b.start_date:
        raise HTTPException(422, "end_date must be on or after start_date")
    async with s.begin():
        if b.review_owner_id and not (await s.execute(text("SELECT 1 FROM users WHERE id=:u AND org_id=:o AND status='active'"), {"u": b.review_owner_id, "o": p.user.org_id})).scalar():
            raise HTTPException(404, "review owner not found")
        r = (
            await s.execute(
                text("INSERT INTO goal_cycles(org_id,name,start_date,end_date,frequency,review_owner_id,cap_pct) VALUES (:o,:n,:sd,:ed,:f,:ro,:cap) RETURNING id,name,status,start_date,end_date,frequency,cap_pct"),
                {"o": p.user.org_id, "n": b.name.strip(), "sd": b.start_date, "ed": b.end_date, "f": b.frequency, "ro": b.review_owner_id, "cap": b.cap_pct},
            )
        ).mappings().one()
        await s.execute(
            text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'cycle.created','goal_cycle',:c,CAST(:a AS jsonb))"),
            {"o": p.user.org_id, "u": p.user.user_id, "c": str(r["id"]), "a": json.dumps(dict(r), default=str)},
        )
    return dict(r)


@router.patch("/{cycle_id}")
async def update_cycle(cycle_id: str, b: CycleEditBody, p=Depends(require_perm("cycles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "cycles", "edit")
    fields = b.model_fields_set
    if not fields:
        raise HTTPException(422, "no changes supplied")
    async with s.begin():
        c = (await s.execute(text("SELECT * FROM goal_cycles WHERE id=:c AND org_id=:o FOR UPDATE"), {"c": cycle_id, "o": p.user.org_id})).mappings().first()
        if not c:
            raise HTTPException(404)
        if c["status"] != "draft":
            raise HTTPException(409, "only draft cycles can be edited directly")
        sd = b.start_date if b.start_date is not None else c["start_date"]
        ed = b.end_date if b.end_date is not None else c["end_date"]
        if ed < sd:
            raise HTTPException(422, "end_date must be on or after start_date")
        r = (
            await s.execute(
                text("""
                    UPDATE goal_cycles SET
                      name = COALESCE(:n, name),
                      start_date = :sd,
                      end_date = :ed,
                      frequency = COALESCE(:f, frequency),
                      review_owner_id = CASE WHEN :ro_set THEN :ro ELSE review_owner_id END,
                      cap_pct = COALESCE(:cap, cap_pct)
                    WHERE id = :c
                    RETURNING id, name, start_date, end_date, frequency, status, cap_pct
                """),
                {"c": cycle_id, "n": b.name, "sd": sd, "ed": ed, "f": b.frequency, "ro_set": "review_owner_id" in fields, "ro": b.review_owner_id, "cap": b.cap_pct},
            )
        ).mappings().one()
    return dict(r)


@router.post("/{cycle_id}/target-overrides", status_code=201)
async def add_target_override(cycle_id: str, b: OverrideBody, p=Depends(require_perm("cycles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "cycles", "edit")
    if b.level not in ("org", "department", "team", "individual"):
        raise HTTPException(422, "invalid override level")
    if b.level != "org" and not b.ref_id:
        raise HTTPException(422, "ref_id is required for scoped overrides")
    async with s.begin():
        r = (
            await s.execute(
                text(
                    "INSERT INTO kpi_target_overrides(cycle_id,kpi_id,level,ref_id,target,created_by) "
                    "SELECT c.id,k.id,:l,:r,:t,:u FROM goal_cycles c JOIN kpis k ON k.id=:k JOIN kras kr ON kr.id=k.kra_id JOIN role_template_versions v ON v.id=kr.template_version_id JOIN role_templates rt ON rt.id=v.template_id "
                    "WHERE c.id=:c AND c.org_id=:o AND c.status='draft' AND rt.org_id=c.org_id RETURNING id"
                ),
                {"l": b.level, "r": b.ref_id, "t": b.target, "u": p.user.user_id, "k": b.kpi_id, "c": cycle_id, "o": p.user.org_id},
            )
        ).scalar()
        if not r:
            raise HTTPException(404, "draft cycle or KPI not found")
    return {"id": str(r), "level": b.level, "target": str(b.target)}


@router.post("/{cycle_id}/publish")
async def publish_cycle(cycle_id: str, p=Depends(require_perm("cycles", "approve")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "cycles", "approve")
    async with s.begin():
        c = (await s.execute(text("SELECT * FROM goal_cycles WHERE id=:c AND org_id=:o FOR UPDATE"), {"c": cycle_id, "o": p.user.org_id})).mappings().first()
        if not c or c["status"] != "draft":
            raise HTTPException(409, "cycle must be a draft")
        ass = (
            await s.execute(
                text("""
                    SELECT ra.user_id, ra.template_version_id, rv.version, rt.name AS role_template_name,
                           k.id kpi_id, k.target, k.weight kw, k.direction, k.metric_type, k.unit, k.cadence, k.aggregation,
                           k.cap_pct, k.zero_if_missing, k.phasing_curve, k.range_low, k.range_high, k.range_tolerance, k.evidence_rule,
                           kr.id kra_id, kr.name kra_name, kr.weight kra_weight, k.name kpi_name
                    FROM role_assignments ra
                    JOIN users u ON u.id=ra.user_id AND u.status='active'
                    JOIN role_template_versions rv ON rv.id=ra.template_version_id
                    JOIN role_templates rt ON rt.id=rv.template_id
                    JOIN kras kr ON kr.template_version_id=rv.id
                    JOIN kpis k ON k.kra_id=kr.id
                    WHERE u.org_id=:o AND ra.effective_from<=:d AND (ra.effective_to IS NULL OR ra.effective_to>=:d) AND rv.status IN ('published','superseded')
                """),
                {"o": p.user.org_id, "d": c["start_date"]},
            )
        ).mappings().all()
        if not ass:
            raise HTTPException(422, "no active role assignments for cycle start")
        users_notified = set()
        for a in ass:
            snap = {k: (str(v) if isinstance(v, Decimal) else (str(v) if hasattr(v, "hex") else v)) for k, v in dict(a).items() if k not in ("user_id", "template_version_id", "version", "kpi_id", "target")}
            snap["template_version"] = a["version"]
            u = (await s.execute(text("SELECT department_id,team_id FROM users WHERE id=:u"), {"u": a["user_id"]})).mappings().one()
            overrides = (
                await s.execute(
                    text("SELECT level,target FROM kpi_target_overrides WHERE cycle_id=:c AND kpi_id=:k AND (level='org' OR (level='department' AND ref_id=:d) OR (level='team' AND ref_id=:t) OR (level='individual' AND ref_id=:u)) ORDER BY created_at"),
                    {"c": cycle_id, "k": a["kpi_id"], "d": str(u["department_id"]) if u["department_id"] else None, "t": str(u["team_id"]) if u["team_id"] else None, "u": str(a["user_id"])},
                )
            ).mappings().all()
            by_level = {str(x["level"]): Decimal(x["target"]) for x in overrides}
            target, level = resolve_target(by_level, Decimal(a["target"]) if a["target"] is not None else None)
            if target is not None:
                snap["target"] = str(target)
            await s.execute(
                text("INSERT INTO cycle_kpi_assignments(cycle_id,user_id,kpi_id,template_version_id,effective_from,target,target_level,kpi_snapshot) VALUES (:c,:u,:k,:t,:d,:tg,:lv,CAST(:s AS jsonb)) ON CONFLICT DO NOTHING"),
                {"c": cycle_id, "u": a["user_id"], "k": a["kpi_id"], "t": a["template_version_id"], "d": c["start_date"], "tg": target, "lv": level, "s": json.dumps(snap)},
            )
            users_notified.add(str(a["user_id"]))
        await s.execute(text("UPDATE goal_cycles SET status='published',published_at=clock_timestamp() WHERE id=:c"), {"c": cycle_id})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'cycle.published','goal_cycle',:c,CAST(:a AS jsonb))"), {"o": p.user.org_id, "u": p.user.user_id, "c": cycle_id, "a": json.dumps({"assignments": len(ass)})})
        for uid in users_notified:
            await s.execute(
                text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:r,'cycle.published',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                {"r": uid, "k": f"cycle:{cycle_id}:published", "p": json.dumps({"cycle_id": cycle_id, "title": c["name"]})},
            )
    return {"id": cycle_id, "status": "published", "assignments": len(ass)}


@router.post("/{cycle_id}/activate")
async def activate_cycle(cycle_id: str, p=Depends(require_perm("cycles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "cycles", "edit")
    job_id: str | None = None
    async with s.begin():
        r = (await s.execute(text("UPDATE goal_cycles SET status='active' WHERE id=:c AND org_id=:o AND status='published' RETURNING id,status"), {"c": cycle_id, "o": p.user.org_id})).mappings().first()
        if r:
            await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'cycle.activated','goal_cycle',:c,CAST(:j AS jsonb))"), {"o": p.user.org_id, "u": p.user.user_id, "c": cycle_id, "j": json.dumps(dict(r), default=str)})
            job_id = await enqueue_forecast_job(s, cycle_id=cycle_id, kpi_assignment_id=None)
    if not r:
        raise HTTPException(409, "cycle must be published")
    if job_id:
        await notify_forecast_worker([job_id])
    return {**dict(r), "id": str(r["id"])}


@router.post("/{cycle_id}/under-review")
async def mark_under_review(cycle_id: str, p=Depends(require_perm("cycles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "cycles", "edit")
    async with s.begin():
        r = (await s.execute(text("UPDATE goal_cycles SET status='under_review' WHERE id=:c AND org_id=:o AND status='active' RETURNING id,status"), {"c": cycle_id, "o": p.user.org_id})).mappings().first()
        if r:
            await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'cycle.under_review','goal_cycle',:c,CAST(:j AS jsonb))"), {"o": p.user.org_id, "u": p.user.user_id, "c": cycle_id, "j": json.dumps(dict(r), default=str)})
    if not r:
        raise HTTPException(409, "cycle must be active")
    return {**dict(r), "id": str(r["id"])}


@router.post("/{cycle_id}/archive")
async def archive_cycle(cycle_id: str, p=Depends(require_perm("cycles", "edit")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "cycles", "edit")
    async with s.begin():
        r = (await s.execute(text("UPDATE goal_cycles SET status='archived' WHERE id=:c AND org_id=:o AND status='closed' RETURNING id,status"), {"c": cycle_id, "o": p.user.org_id})).mappings().first()
        if r:
            await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'cycle.archived','goal_cycle',:c,CAST(:j AS jsonb))"), {"o": p.user.org_id, "u": p.user.user_id, "c": cycle_id, "j": json.dumps(dict(r), default=str)})
    if not r:
        raise HTTPException(409, "only closed cycles can be archived")
    return {**dict(r), "id": str(r["id"])}


@router.get("/{cycle_id}/assignments")
async def assignments(cycle_id: str, user_id: str | None = None, p=Depends(require_perm("goals", "view")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        cycle = (await s.execute(text("SELECT id, cap_pct, status FROM goal_cycles WHERE id=:c AND org_id=:o"), {"c": cycle_id, "o": p.user.org_id})).mappings().first()
        if not cycle:
            raise HTTPException(404)
        rows = (
            await s.execute(
                text("""
                    SELECT a.id, a.user_id, u.name AS user_name, u.email AS user_email, u.role_title,
                           d.name AS department_name, tm.name AS team_name,
                           a.kpi_id, k.kra_id AS fallback_kra_id, a.template_version_id, rtv.version AS template_version, rt.name AS role_template_name,
                           a.revision, a.effective_from, a.target, a.target_level, a.kpi_snapshot,
                           app.value AS actual, app.denominator, app.source, app.evidence, app.entered_at,
                           lat.id AS latest_actual_id, lat.value AS latest_value, lat.denominator AS latest_denominator,
                           lat.source AS latest_source, lat.entered_at AS latest_entered_at, lat.entered_by AS latest_entered_by,
                           lrv.decision AS latest_decision, lrv.comment AS latest_comment,
                           fc.status AS forecast_status, fc.confidence AS forecast_confidence,
                           fc.projected_actual AS forecast_projected_actual,
                           fc.projected_attainment AS forecast_projected_attainment,
                           fc.elapsed_fraction AS forecast_elapsed_fraction,
                           fc.working_days_elapsed AS forecast_wd_elapsed,
                           fc.working_days_total AS forecast_wd_total,
                           fc.phasing_curve AS forecast_phasing_curve,
                           fc.computed_at AS forecast_computed_at
                    FROM (
                      SELECT DISTINCT ON (cycle_id, user_id, kpi_id) *
                      FROM cycle_kpi_assignments
                      WHERE cycle_id = :c
                      ORDER BY cycle_id, user_id, kpi_id, revision DESC
                    ) a
                    JOIN users u ON u.id = a.user_id
                    LEFT JOIN departments d ON d.id = u.department_id
                    LEFT JOIN teams tm ON tm.id = u.team_id
                    LEFT JOIN kpis k ON k.id = a.kpi_id
                    LEFT JOIN role_template_versions rtv ON rtv.id = a.template_version_id
                    LEFT JOIN role_templates rt ON rt.id = rtv.template_id
                    LEFT JOIN kpi_forecasts fc ON fc.kpi_assignment_id = a.id AND fc.calc_version = :fver
                    LEFT JOIN LATERAL (
                      SELECT x.value, x.denominator, x.source, x.evidence, x.entered_at
                      FROM cycle_kpi_assignments old
                      JOIN kpi_actuals x ON x.assignment_id = old.id
                      JOIN kpi_actual_reviews rv ON rv.actual_id = x.id AND rv.decision = 'approved'
                      WHERE old.cycle_id = a.cycle_id AND old.user_id = a.user_id AND old.kpi_id = a.kpi_id
                      ORDER BY x.entered_at DESC LIMIT 1
                    ) app ON true
                    LEFT JOIN LATERAL (
                      SELECT x.*
                      FROM cycle_kpi_assignments old
                      JOIN kpi_actuals x ON x.assignment_id = old.id
                      WHERE old.cycle_id = a.cycle_id AND old.user_id = a.user_id AND old.kpi_id = a.kpi_id
                      ORDER BY x.entered_at DESC LIMIT 1
                    ) lat ON true
                    LEFT JOIN kpi_actual_reviews lrv ON lrv.actual_id = lat.id
                    WHERE (CAST(:uid AS uuid) IS NULL OR a.user_id = CAST(:uid AS uuid))
                    ORDER BY u.name, a.kpi_id
                """),
                {"c": cycle_id, "uid": user_id, "fver": FORECAST_CALC_VERSION},
            )
        ).mappings().all()
    visible = []
    for r in rows:
        ctx = await _ctx(s, str(r["user_id"]))
        if ctx and allows(p, "goals", "view", ctx):
            item = dict(r)
            snap = dict(item.get("kpi_snapshot") or {})
            if not snap.get("kra_id") and item.get("fallback_kra_id"):
                snap["kra_id"] = str(item["fallback_kra_id"])
            item["kpi_snapshot"] = snap
            target_val = Decimal(str(item["target"])) if item["target"] is not None else (Decimal(str(snap["target"])) if snap.get("target") is not None else None)
            spec = _kpi_spec_from_snapshot(str(item["kpi_id"]), snap, target_val, Decimal(str(cycle["cap_pct"])))
            try:
                kr = compute_kpi(spec, Decimal(item["actual"]) if item["actual"] is not None else None, Decimal(item["denominator"]) if item["denominator"] is not None else None)
                item["kpi_status"] = kr.status.value
                item["raw_attainment"] = float(kr.raw_attainment) if kr.raw_attainment is not None else None
                item["capped_attainment"] = float(kr.capped_attainment) if kr.capped_attainment is not None else None
                item["remaining_gap"] = float(target_val - Decimal(item["actual"])) if (target_val is not None and item["actual"] is not None) else None
            except Exception:
                item["kpi_status"] = "missing"
                item["raw_attainment"] = None
                item["capped_attainment"] = None
                item["remaining_gap"] = None
            item["forecast"] = (
                {
                    "status": item.pop("forecast_status"),
                    "confidence": item.pop("forecast_confidence"),
                    "projected_actual": float(item["forecast_projected_actual"]) if item.get("forecast_projected_actual") is not None else None,
                    "projected_attainment": float(item["forecast_projected_attainment"]) if item.get("forecast_projected_attainment") is not None else None,
                    "elapsed_fraction": float(item["forecast_elapsed_fraction"]) if item.get("forecast_elapsed_fraction") is not None else None,
                    "working_days_elapsed": float(item["forecast_wd_elapsed"]) if item.get("forecast_wd_elapsed") is not None else None,
                    "working_days_total": float(item["forecast_wd_total"]) if item.get("forecast_wd_total") is not None else None,
                    "phasing_curve": item.pop("forecast_phasing_curve") or "linear",
                    "computed_at": item.pop("forecast_computed_at"),
                }
                if item.get("forecast_status") is not None
                else None
            )
            for k_drop in ("forecast_status", "forecast_confidence", "forecast_projected_actual", "forecast_projected_attainment", "forecast_elapsed_fraction", "forecast_wd_elapsed", "forecast_wd_total", "forecast_phasing_curve", "forecast_computed_at"):
                item.pop(k_drop, None)
            item["pending_actual"] = (
                {
                    "id": str(item["latest_actual_id"]),
                    "value": item["latest_value"],
                    "denominator": item["latest_denominator"],
                    "source": item["latest_source"],
                    "entered_at": item["latest_entered_at"],
                    "entered_by": str(item["latest_entered_by"]),
                }
                if item["latest_actual_id"] and item["latest_decision"] is None
                else None
            )
            visible.append(item)
    return visible


@router.get("/{cycle_id}/actuals/pending")
async def pending_actuals(cycle_id: str, p=Depends(require_perm("goals", "approve")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        rows = (
            await s.execute(
                text("""
                    SELECT x.id, x.assignment_id, x.value, x.denominator, x.source, x.evidence, x.entered_at, x.entered_by,
                           eb.name AS entered_by_name,
                           a.user_id, u.name AS user_name, u.email AS user_email, u.avatar_url AS user_avatar_url, u.role_title AS user_role_title, a.target, a.kpi_snapshot
                    FROM kpi_actuals x
                    JOIN cycle_kpi_assignments a ON a.id = x.assignment_id
                    JOIN goal_cycles c ON c.id = a.cycle_id
                    JOIN users u ON u.id = a.user_id
                    JOIN users eb ON eb.id = x.entered_by
                    LEFT JOIN kpi_actual_reviews rv ON rv.actual_id = x.id
                    WHERE c.id = :c AND c.org_id = :o AND rv.id IS NULL
                    ORDER BY x.entered_at ASC
                """),
                {"c": cycle_id, "o": p.user.org_id},
            )
        ).mappings().all()
    out = []
    for r in rows:
        ctx = await _ctx(s, str(r["user_id"]))
        if ctx and allows(p, "goals", "approve", ctx):
            out.append(dict(r))
    return out


@router.get("/{cycle_id}/target-changes")
async def list_target_changes(cycle_id: str, p=Depends(require_perm("goals", "view")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        rows = (
            await s.execute(
                text("""
                    SELECT r.*, a.user_id, u.name AS user_name, u.avatar_url AS user_avatar_url, u.role_title AS user_role_title, a.target AS current_target, a.kpi_snapshot->>'kpi_name' AS kpi_name,
                           req.name AS requested_by_name, dec.name AS decided_by_name
                    FROM target_change_requests r
                    JOIN cycle_kpi_assignments a ON a.id = r.assignment_id
                    JOIN goal_cycles c ON c.id = a.cycle_id
                    JOIN users u ON u.id = a.user_id
                    JOIN users req ON req.id = r.requested_by
                    LEFT JOIN users dec ON dec.id = r.decided_by
                    WHERE c.id = :c AND c.org_id = :o
                    ORDER BY (r.status = 'pending') DESC, r.effective_from DESC
                """),
                {"c": cycle_id, "o": p.user.org_id},
            )
        ).mappings().all()
    out = []
    for r in rows:
        ctx = await _ctx(s, str(r["user_id"]))
        if ctx and allows(p, "goals", "view", ctx):
            out.append(dict(r))
    return out


@router.post("/assignments/{assignment_id}/actuals", status_code=201)
async def add_actual(assignment_id: str, b: ActualBody, p=Depends(require_perm("goals", "edit")), s: AsyncSession = Depends(get_session)):
    job_id: str | None = None
    async with s.begin():
        a = (
            await s.execute(
                text("SELECT a.id, a.user_id, a.kpi_snapshot, c.id AS cycle_id, c.org_id, c.status FROM cycle_kpi_assignments a JOIN goal_cycles c ON c.id=a.cycle_id WHERE a.id=:i AND c.org_id=:o"),
                {"i": assignment_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not a:
            raise HTTPException(404)
        try:
            require(p, "goals", "edit", await _ctx(s, str(a["user_id"])))
        except Forbidden:
            raise HTTPException(404)
        if a["status"] not in ("published", "active", "under_review"):
            raise HTTPException(409, "cycle is read only")
        ev_rule = (a["kpi_snapshot"] or {}).get("evidence_rule") or {}
        if ev_rule.get("required") and not b.evidence:
            raise HTTPException(422, "This KPI requires supporting evidence before submission.")
        r = (
            await s.execute(
                text("INSERT INTO kpi_actuals(assignment_id,value,denominator,source,evidence,entered_by) VALUES (:a,:v,:d,:s,CAST(:e AS jsonb),:u) RETURNING id,entered_at"),
                {"a": assignment_id, "v": b.value, "d": b.denominator, "s": b.source, "e": json.dumps(b.evidence), "u": p.user.user_id},
            )
        ).mappings().one()
        await s.execute(
            text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'kpi.actual_recorded','kpi_assignment',:a,CAST(:j AS jsonb))"),
            {"o": p.user.org_id, "u": p.user.user_id, "a": assignment_id, "j": json.dumps({"actual": str(b.value), "source": b.source})},
        )
        # Notify manager/review owner
        mgr = (await s.execute(text("SELECT manager_id FROM users WHERE id=:u"), {"u": a["user_id"]})).scalar()
        if mgr and str(mgr) != p.user.user_id:
            await s.execute(
                text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:m,'kpi.actual_submitted',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                {"m": str(mgr), "k": f"actual:{r['id']}:submitted", "p": json.dumps({"actual_id": str(r["id"]), "assignment_id": assignment_id, "kpi_name": (a["kpi_snapshot"] or {}).get("kpi_name")})},
            )
        if a["status"] in ("active", "under_review"):
            job_id = await enqueue_forecast_job(s, cycle_id=str(a["cycle_id"]), kpi_assignment_id=assignment_id)
    if job_id:
        await notify_forecast_worker([job_id])
    return dict(r)


@router.post("/assignments/{assignment_id}/target-change")
async def request_target(assignment_id: str, b: TargetRequest, p=Depends(require_perm("goals", "edit")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        owner = (await s.execute(text("SELECT a.user_id FROM cycle_kpi_assignments a JOIN goal_cycles c ON c.id=a.cycle_id WHERE a.id=:a AND c.org_id=:o"), {"a": assignment_id, "o": p.user.org_id})).scalar()
        if not owner:
            raise HTTPException(404)
        try:
            require(p, "goals", "edit", await _ctx(s, str(owner)))
        except Forbidden:
            raise HTTPException(404)
        r = (
            await s.execute(
                text("INSERT INTO target_change_requests(assignment_id,proposed_target,effective_from,reason,requested_by) SELECT a.id,:t,:d,:r,:u FROM cycle_kpi_assignments a JOIN goal_cycles c ON c.id=a.cycle_id WHERE a.id=:a AND c.org_id=:o RETURNING id,status"),
                {"t": b.target, "d": b.effective_from, "r": b.reason, "u": p.user.user_id, "a": assignment_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not r:
            raise HTTPException(404)
    return dict(r)


@router.post("/actuals/{actual_id}/decision")
async def decide_actual(
    actual_id: str,
    approve: bool | None = Query(None),
    comment: str | None = Query(None),
    body: ActualDecisionBody | None = Body(None),
    p=Depends(require_perm("goals", "approve")),
    s: AsyncSession = Depends(get_session),
):
    dec_approve = body.approve if body is not None else approve
    dec_comment = body.comment if body is not None else comment
    if dec_approve is None:
        raise HTTPException(422, "approve boolean is required")
    job_id: str | None = None
    async with s.begin():
        r = (
            await s.execute(
                text("SELECT x.id,x.assignment_id,x.entered_by,a.user_id,a.kpi_snapshot,a.cycle_id FROM kpi_actuals x JOIN cycle_kpi_assignments a ON a.id=x.assignment_id JOIN goal_cycles c ON c.id=a.cycle_id WHERE x.id=:i AND c.org_id=:o AND c.status IN ('active','under_review','published')"),
                {"i": actual_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not r:
            raise HTTPException(404, "pending actual not found")
        if str(r["entered_by"]) == p.user.user_id:
            raise HTTPException(403, "self approval is not allowed")
        try:
            require(p, "goals", "approve", await _ctx(s, str(r["user_id"])))
        except Forbidden:
            raise HTTPException(404)
        prior = (await s.execute(text("SELECT id FROM kpi_actual_reviews WHERE actual_id=:i ORDER BY decided_at DESC LIMIT 1"), {"i": actual_id})).scalar()
        if prior:
            raise HTTPException(409, "actual already reviewed")
        decision = "approved" if dec_approve else "rejected"
        await s.execute(text("INSERT INTO kpi_actual_reviews(actual_id,reviewer_id,decision,comment) VALUES (:i,:u,:d,:c)"), {"i": actual_id, "u": p.user.user_id, "d": decision, "c": dec_comment})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,reason,after) VALUES (:o,:u,:a,'kpi_actual',:i,:c,CAST(:j AS jsonb))"), {"o": p.user.org_id, "u": p.user.user_id, "a": f"kpi.actual_{decision}", "i": actual_id, "c": dec_comment, "j": json.dumps({"decision": decision})})
        await s.execute(
            text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:u,:e,:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
            {"u": str(r["entered_by"]), "e": f"kpi.actual_{decision}", "k": f"actual:{actual_id}:{decision}", "p": json.dumps({"actual_id": actual_id, "kpi_name": (r["kpi_snapshot"] or {}).get("kpi_name"), "comment": dec_comment})},
        )
        job_id = await enqueue_forecast_job(s, cycle_id=str(r["cycle_id"]), kpi_assignment_id=str(r["assignment_id"]))
    if job_id:
        await notify_forecast_worker([job_id])
    return {"id": str(r["id"]), "approved": dec_approve, "decision": decision}


@router.post("/target-changes/{request_id}/decision")
async def decide_target(
    request_id: str,
    approve: bool | None = Query(None),
    body: TargetDecisionBody | None = Body(None),
    p=Depends(require_perm("goals", "approve")),
    s: AsyncSession = Depends(get_session),
):
    dec_approve = body.approve if body is not None else approve
    if dec_approve is None:
        raise HTTPException(422, "approve boolean is required")
    async with s.begin():
        t = (
            await s.execute(
                text("SELECT r.*,a.cycle_id,a.user_id,a.kpi_id,a.template_version_id,a.effective_from,a.kpi_snapshot,a.revision,c.org_id FROM target_change_requests r JOIN cycle_kpi_assignments a ON a.id=r.assignment_id JOIN goal_cycles c ON c.id=a.cycle_id WHERE r.id=:i AND c.org_id=:o FOR UPDATE OF r,c"),
                {"i": request_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not t or t["status"] != "pending":
            raise HTTPException(404, "pending request not found")
        try:
            require(p, "goals", "approve", await _ctx(s, str(t["user_id"])))
        except Forbidden:
            raise HTTPException(404)
        status = "approved" if dec_approve else "rejected"
        await s.execute(text("UPDATE target_change_requests SET status=:s,decided_by=:u,decided_at=clock_timestamp() WHERE id=:i"), {"s": status, "u": p.user.user_id, "i": request_id})
        job_id: str | None = None
        if dec_approve:
            snap = dict(t["kpi_snapshot"])
            snap["target"] = str(t["proposed_target"])
            new_aid = (
                await s.execute(
                    text("INSERT INTO cycle_kpi_assignments(cycle_id,user_id,kpi_id,template_version_id,revision,effective_from,target,target_level,kpi_snapshot) VALUES (:c,:u,:k,:v,:r,:d,:t,'individual',CAST(:s AS jsonb)) RETURNING id"),
                    {"c": t["cycle_id"], "u": t["user_id"], "k": t["kpi_id"], "v": t["template_version_id"], "r": int(t["revision"]) + 1, "d": t["effective_from"], "t": t["proposed_target"], "s": json.dumps(snap)},
                )
            ).scalar_one()
            job_id = await enqueue_forecast_job(s, cycle_id=str(t["cycle_id"]), kpi_assignment_id=str(new_aid))
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after,reason) VALUES (:o,:u,:a,'target_change_request',:i,CAST(:j AS jsonb),:r)"), {"o": p.user.org_id, "u": p.user.user_id, "a": f"target_change.{status}", "i": request_id, "j": json.dumps({"target": str(t["proposed_target"])}), "r": t["reason"]})
        await s.execute(
            text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:u,:e,:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
            {"u": str(t["requested_by"]), "e": f"target_change.{status}", "k": f"target_change:{request_id}:{status}", "p": json.dumps({"request_id": request_id, "proposed_target": str(t["proposed_target"])})},
        )
    if job_id:
        await notify_forecast_worker([job_id])
    return {"id": request_id, "status": status}


@router.post("/{cycle_id}/exceptions", status_code=201)
async def record_close_exception(
    cycle_id: str,
    assignment_id: str | None = Query(None),
    reason: str | None = Query(None),
    body: ExceptionBody | None = Body(None),
    p=Depends(require_perm("cycles", "approve")),
    s: AsyncSession = Depends(get_session),
):
    require_orgwide(p, "cycles", "approve")
    aid = body.assignment_id if body is not None else assignment_id
    rsn = body.reason if body is not None else reason
    if not aid or not rsn or len(rsn.strip()) < 3:
        raise HTTPException(422, "assignment_id and reason (>= 3 chars) are required")
    async with s.begin():
        r = (
            await s.execute(
                text("INSERT INTO cycle_close_exceptions(cycle_id,assignment_id,reason,recorded_by) SELECT c.id,a.id,:r,:u FROM goal_cycles c JOIN cycle_kpi_assignments a ON a.cycle_id=c.id WHERE c.id=:c AND c.org_id=:o AND c.status IN ('active','under_review') AND a.id=:a RETURNING id"),
                {"r": rsn.strip(), "u": p.user.user_id, "c": cycle_id, "o": p.user.org_id, "a": aid},
            )
        ).scalar()
        if not r:
            raise HTTPException(404)
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after,reason) VALUES (:o,:u,'cycle.exception_recorded','goal_cycle',:c,CAST(:j AS jsonb),:r)"), {"o": p.user.org_id, "u": p.user.user_id, "c": cycle_id, "j": json.dumps({"assignment_id": aid}), "r": rsn.strip()})
    return {"id": str(r)}


async def _compute_and_store_cycle_results(s: AsyncSession, cycle: dict, revision: int) -> int:
    cycle_id = str(cycle["id"])
    ass = (
        await s.execute(
            text("""
                SELECT a.*, k.kra_id AS fallback_kra_id, x.value, x.denominator
                FROM (
                  SELECT DISTINCT ON(a.cycle_id,a.user_id,a.kpi_id) a.*
                  FROM cycle_kpi_assignments a
                  JOIN goal_cycles c ON c.id=a.cycle_id
                  WHERE a.cycle_id=:c AND a.effective_from<=c.end_date
                  ORDER BY a.cycle_id,a.user_id,a.kpi_id,a.revision DESC
                ) a
                LEFT JOIN kpis k ON k.id=a.kpi_id
                LEFT JOIN LATERAL (
                  SELECT x.value,x.denominator
                  FROM cycle_kpi_assignments old
                  JOIN kpi_actuals x ON x.assignment_id=old.id
                  JOIN kpi_actual_reviews rv ON rv.actual_id=x.id AND rv.decision='approved'
                  WHERE old.cycle_id=a.cycle_id AND old.user_id=a.user_id AND old.kpi_id=a.kpi_id
                  ORDER BY x.entered_at DESC LIMIT 1
                ) x ON true
            """),
            {"c": cycle_id},
        )
    ).mappings().all()
    grouped = {}
    for a in ass:
        snap = dict(a["kpi_snapshot"] or {})
        kra_id = str(snap.get("kra_id") or a["fallback_kra_id"])
        snap["kra_id"] = kra_id
        target = Decimal(str(a["target"] if a["target"] is not None else snap.get("target") or 0))
        spec = _kpi_spec_from_snapshot(str(a["kpi_id"]), snap, target, Decimal(str(cycle["cap_pct"])))
        kr = compute_kpi(spec, Decimal(a["value"]) if a["value"] is not None else None, Decimal(a["denominator"]) if a["denominator"] is not None else None)
        grouped.setdefault(str(a["user_id"]), {}).setdefault(kra_id, []).append((snap, kr, a))
    for uid, kras in grouped.items():
        rolls = []
        for kid, items in kras.items():
            roll = kra_score([x[1] for x in items])
            kw = Decimal(str(items[0][0].get("kra_weight") or 1))
            rolls.append((kid, kw, roll))
            kpi_w_sum = sum((x[1].weight for x in items), Decimal(0)) or Decimal(1)
            for snap, res, a in items:
                w_score = (res.capped_attainment * res.weight / kpi_w_sum) if res.capped_attainment is not None else None
                await s.execute(
                    text("INSERT INTO cycle_results(cycle_id,user_id,revision,level,ref_id,status,raw_actual,raw_attainment,capped_attainment,weighted_score,completeness,calc_version) VALUES (:c,:u,:r,'kpi',:id,:st,:act,:raw,:cap,:score,:comp,'scoring/1.0')"),
                    {"c": cycle_id, "u": uid, "r": revision, "id": res.kpi_id, "st": res.status.value, "act": res.raw_actual, "raw": res.raw_attainment, "cap": res.capped_attainment, "score": w_score, "comp": 100 if res.status.value == "computed" else 0},
                )
            await s.execute(
                text("INSERT INTO cycle_results(cycle_id,user_id,revision,level,ref_id,status,weighted_score,completeness,calc_version) VALUES (:c,:u,:r,'kra',:id,:s,:v,:co,'scoring/1.0')"),
                {"c": cycle_id, "u": uid, "r": revision, "id": kid, "s": "computed" if roll.is_final else "incomplete", "v": roll.score, "co": roll.completeness},
            )
        total = overall_score(rolls)
        await s.execute(
            text("INSERT INTO cycle_results(cycle_id,user_id,revision,level,status,weighted_score,completeness,calc_version) VALUES (:c,:u,:r,'overall',:s,:v,:co,'scoring/1.0')"),
            {"c": cycle_id, "u": uid, "r": revision, "s": "computed" if total.is_final else "incomplete", "v": total.score, "co": total.completeness},
        )
    return len(grouped)


@router.post("/{cycle_id}/close")
async def close_cycle(cycle_id: str, p=Depends(require_perm("cycles", "approve")), s: AsyncSession = Depends(get_session)):
    require_orgwide(p, "cycles", "approve")
    async with s.begin():
        c = (await s.execute(text("SELECT * FROM goal_cycles WHERE id=:c AND org_id=:o FOR UPDATE"), {"c": cycle_id, "o": p.user.org_id})).mappings().first()
        if not c or c["status"] not in ("active", "under_review"):
            raise HTTPException(409, "cycle is not ready to close")
        ass = (
            await s.execute(
                text("""
                    SELECT a.*, x.value
                    FROM (SELECT DISTINCT ON(a.cycle_id,a.user_id,a.kpi_id) a.* FROM cycle_kpi_assignments a JOIN goal_cycles c ON c.id=a.cycle_id WHERE a.cycle_id=:c AND a.effective_from<=c.end_date ORDER BY a.cycle_id,a.user_id,a.kpi_id,a.revision DESC) a
                    LEFT JOIN LATERAL (SELECT x.value FROM cycle_kpi_assignments old JOIN kpi_actuals x ON x.assignment_id=old.id JOIN kpi_actual_reviews rv ON rv.actual_id=x.id AND rv.decision='approved' WHERE old.cycle_id=a.cycle_id AND old.user_id=a.user_id AND old.kpi_id=a.kpi_id ORDER BY x.entered_at DESC LIMIT 1) x ON true
                """),
                {"c": cycle_id},
            )
        ).mappings().all()
        if not ass:
            raise HTTPException(422, "cycle contains no KPI assignments")
        pending = [a for a in ass if a["value"] is None and not (a["kpi_snapshot"] or {}).get("zero_if_missing")]
        if pending:
            covered = set(str(x) for x in (await s.execute(text("SELECT assignment_id FROM cycle_close_exceptions WHERE cycle_id=:c"), {"c": cycle_id})).scalars().all())
            missing_ids = [str(a["id"]) for a in pending if str(a["id"]) not in covered]
            if missing_ids:
                await s.execute(text("UPDATE goal_cycles SET status='under_review' WHERE id=:c"), {"c": cycle_id})
                return JSONResponse(status_code=409, content={"code": "CYCLE_INCOMPLETE", "message": f"{len(missing_ids)} KPI assignments lack approved actuals or close exceptions.", "missing_assignments": missing_ids})
        revision = int(c["revision"]) + 1
        users_count = await _compute_and_store_cycle_results(s, dict(c), revision)
        await s.execute(text("UPDATE goal_cycles SET status='closed',closed_at=clock_timestamp(),revision=:r WHERE id=:c"), {"r": revision, "c": cycle_id})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'cycle.closed','goal_cycle',:c,CAST(:j AS jsonb))"), {"o": p.user.org_id, "u": p.user.user_id, "c": cycle_id, "j": json.dumps({"revision": revision, "users": users_count})})
    return {"id": cycle_id, "status": "closed", "revision": revision, "users": users_count}


@router.post("/{cycle_id}/revisions")
async def create_closed_revision(cycle_id: str, reason: str = Query(..., min_length=3), p=Depends(require_perm("cycles", "approve")), s: AsyncSession = Depends(get_session)):
    """GOAL-07: Create a new audited revision of cycle_results without mutating historical revisions."""
    require_orgwide(p, "cycles", "approve")
    async with s.begin():
        c = (await s.execute(text("SELECT * FROM goal_cycles WHERE id=:c AND org_id=:o FOR UPDATE"), {"c": cycle_id, "o": p.user.org_id})).mappings().first()
        if not c or c["status"] != "closed":
            raise HTTPException(409, "only closed cycles can create post-close revisions")
        revision = int(c["revision"]) + 1
        users_count = await _compute_and_store_cycle_results(s, dict(c), revision)
        await s.execute(text("UPDATE goal_cycles SET revision=:r WHERE id=:c"), {"r": revision, "c": cycle_id})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after,reason) VALUES (:o,:u,'cycle.revision_created','goal_cycle',:c,CAST(:j AS jsonb),:r)"), {"o": p.user.org_id, "u": p.user.user_id, "c": cycle_id, "j": json.dumps({"revision": revision, "users": users_count}), "r": reason})
    return {"id": cycle_id, "status": "closed", "revision": revision, "users": users_count}
