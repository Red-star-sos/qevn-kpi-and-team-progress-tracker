"""Scoped scorecards, individual/team reports, attendance ledger, CSV/PDF export jobs, notifications, and audit access."""
from __future__ import annotations
import asyncio
import json
import os
import re
import urllib.request
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_principal, get_session, require_perm
from app.api.files import s3_presign_client
from app.api.goals import _kpi_spec_from_snapshot
from app.api.tasks import _userctx
from app.domain.attendance import is_scheduled_workday, workday_for
from app.domain.rbac import UserCtx, allows
from app.domain.scoring import CALC_VERSION, compute_kpi, kra_score, overall_score

router = APIRouter(tags=["reports"])


class PreferencesBody(BaseModel):
    timezone: str | None = None
    preferences: dict | None = None


class ExportBody(BaseModel):
    cycle_id: str
    format: str = "csv"
    user_id: str | None = None
    scope: str = "self"
    report_type: str = "combined"


class SnapshotPublishBody(BaseModel):
    cycle_id: str
    user_id: str
    manager_comment: str = ""
    recommendations: str = ""


@router.get("/me")
async def me(
    device_id: str = Header("qevn-web", alias="X-Device-Id"),
    p=Depends(get_principal),
    s: AsyncSession = Depends(get_session),
):
    from app.services.attendance_service import ensure_login_auto_start

    async with s.begin():
        profile = (
            await s.execute(
                text("""
                    SELECT u.id, u.org_id, o.name AS org_name, u.email, u.name, u.employee_code,
                           u.employment_type, u.role_title, u.department_id, d.name AS department_name,
                           u.team_id, tm.name AS team_name, u.manager_id, mgr.name AS manager_name,
                           u.timezone, u.attendance_group_key, u.start_date, u.status, u.preferences,
                           u.avatar_url, u.auth_provider, u.last_login_at, (u.password_hash IS NOT NULL) AS has_password,
                           u.github_username, u.github_avatar_url, u.github_profile_url, u.github_connected_at,
                           u.onboarding_completed, u.bio, u.skills,
                           coalesce(array_agg(DISTINCT r.name) FILTER (WHERE r.id IS NOT NULL), '{}') AS role_names,
                           coalesce(array_agg(DISTINCT r.key) FILTER (WHERE r.id IS NOT NULL), '{}') AS role_keys,
                           coalesce(bool_or(r.is_super_admin), false) AS is_super_admin
                    FROM users u
                    JOIN organizations o ON o.id = u.org_id
                    LEFT JOIN departments d ON d.id = u.department_id
                    LEFT JOIN teams tm ON tm.id = u.team_id
                    LEFT JOIN users mgr ON mgr.id = u.manager_id
                    LEFT JOIN user_roles ur ON ur.user_id = u.id AND ur.revoked_at IS NULL
                      AND ur.effective_from <= now() AND (ur.effective_to IS NULL OR ur.effective_to > now())
                    LEFT JOIN roles r ON r.id = ur.role_id AND r.status = 'active'
                    WHERE u.id = :u
                    GROUP BY u.id, o.name, d.name, tm.name, mgr.name
                """),
                {"u": p.user.user_id},
            )
        ).mappings().first()
        pol = (
            await s.execute(
                text(
                    "SELECT coalesce(g.timezone,d.timezone,u.timezone) timezone,coalesce(g.workday_cutoff,d.workday_cutoff,TIME '00:00') workday_cutoff,coalesce(g.auto_start,d.auto_start,true) auto_start "
                    "FROM users u LEFT JOIN attendance_policies g ON g.org_id=u.org_id AND g.group_key=u.attendance_group_key "
                    "LEFT JOIN attendance_policies d ON d.org_id=u.org_id AND d.group_key='default' WHERE u.id=:u"
                ),
                {"u": p.user.user_id},
            )
        ).mappings().first()
        today_wd = workday_for(datetime.now(timezone.utc), (pol["timezone"] if pol else None) or "UTC", (pol["workday_cutoff"] if pol else None) or datetime.min.time())
        has_seg_today = (
            await s.execute(
                text("SELECT 1 FROM attendance_segments WHERE user_id = :u AND workday = :d LIMIT 1"),
                {"u": p.user.user_id, "d": today_wd},
            )
        ).scalar()

    if (pol is None or pol["auto_start"]) and not has_seg_today and allows(p, "attendance", "create"):
        await ensure_login_auto_start(s, user_id=p.user.user_id, device_id=device_id)

    prof = dict(profile) if profile else {}
    user_payload = {
        **p.user.__dict__,
        "name": prof.get("name"),
        "email": prof.get("email"),
        "employee_code": prof.get("employee_code"),
        "employment_type": prof.get("employment_type"),
        "role_title": prof.get("role_title"),
        "department_name": prof.get("department_name"),
        "team_name": prof.get("team_name"),
        "manager_name": prof.get("manager_name"),
        "org_name": prof.get("org_name"),
        "timezone": prof.get("timezone") or "UTC",
        "attendance_group_key": prof.get("attendance_group_key") or "default",
        "start_date": str(prof["start_date"]) if prof.get("start_date") else None,
        "status": prof.get("status"),
        "preferences": prof.get("preferences") or {},
        "avatar_url": prof.get("avatar_url"),
        "auth_provider": prof.get("auth_provider") or "local",
        "last_login_at": prof["last_login_at"].isoformat() if prof.get("last_login_at") else None,
        "has_password": bool(prof.get("has_password")),
        "github_username": prof.get("github_username"),
        "github_avatar_url": prof.get("github_avatar_url"),
        "github_profile_url": prof.get("github_profile_url"),
        "github_connected_at": prof["github_connected_at"].isoformat() if prof.get("github_connected_at") else None,
        "onboarding_completed": bool(prof.get("onboarding_completed")),
        "bio": prof.get("bio"),
        "skills": list(prof.get("skills") or []),
        "roles": list(prof.get("role_names") or []),
        "role_keys": list(prof.get("role_keys") or []),
    }
    from app.services.passcodes import DASHBOARD_ROUTES, primary_role_from
    primary_role = primary_role_from(bool(prof.get("is_super_admin")), list(prof.get("role_keys") or []))
    user_payload["primary_role"] = primary_role
    user_payload["dashboard_route"] = DASHBOARD_ROUTES[primary_role]
    return {
        "user": user_payload,
        "permissions": [{"module": m, "action": a, "scopes": list(sc)} for (m, a), sc in p.grants.items()],
    }


class ProfilePatchBody(BaseModel):
    name: str | None = None
    role_title: str | None = None
    bio: str | None = None
    skills: list[str] | None = None
    timezone: str | None = None
    department_id: str | None = None
    team_id: str | None = None
    current_password: str | None = None
    new_password: str | None = None


class GithubConnectBody(BaseModel):
    github_username: str


def _fetch_gh_user(handle: str) -> dict:
    req = urllib.request.Request(
        f"https://api.github.com/users/{handle}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "QEVN-People-Ops"},
    )
    with urllib.request.urlopen(req, timeout=5.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


@router.patch("/me/github")
async def connect_github(b: GithubConnectBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    handle = b.github_username.strip().lstrip("@")
    if "github.com/" in handle:
        handle = handle.split("github.com/", 1)[-1].strip("/").split("/")[0]
    if not re.match(r"^[A-Za-z0-9-]{1,39}$", handle):
        raise HTTPException(422, "Enter a valid GitHub username (e.g. octocat).")

    avatar_url = f"https://github.com/{handle}.png"
    profile_url = f"https://github.com/{handle}"
    try:
        info = await asyncio.to_thread(_fetch_gh_user, handle)
        if info.get("avatar_url"):
            avatar_url = info["avatar_url"]
        if info.get("html_url"):
            profile_url = info["html_url"]
        if info.get("login"):
            handle = info["login"]
    except Exception:
        pass

    async with s.begin():
        await s.execute(
            text("""UPDATE users
                       SET github_username=:gh, github_avatar_url=:av, github_profile_url=:pu, github_connected_at=clock_timestamp()
                     WHERE id=:u"""),
            {"gh": handle, "av": avatar_url, "pu": profile_url, "u": p.user.user_id},
        )
        await s.execute(
            text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'user.github_connected','user',:eid,CAST(:a AS jsonb))"),
            {"o": p.user.org_id, "u": p.user.user_id, "eid": p.user.user_id, "a": json.dumps({"github_username": handle, "profile_url": profile_url})},
        )
    return {"github_username": handle, "github_avatar_url": avatar_url, "github_profile_url": profile_url}


@router.delete("/me/github")
async def disconnect_github(p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        await s.execute(
            text("UPDATE users SET github_username=NULL, github_avatar_url=NULL, github_profile_url=NULL, github_connected_at=NULL WHERE id=:u"),
            {"u": p.user.user_id},
        )
        await s.execute(
            text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id) VALUES (:o,:u,'user.github_disconnected','user',:eid)"),
            {"o": p.user.org_id, "u": p.user.user_id, "eid": p.user.user_id},
        )
    return {"connected": False}


@router.patch("/me/profile")
async def update_my_profile(b: ProfilePatchBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    from app.api.auth import hash_password, verify_password

    async with s.begin():
        cur = (
            await s.execute(
                text("SELECT name, role_title, password_hash FROM users WHERE id=:u FOR UPDATE"),
                {"u": p.user.user_id},
            )
        ).mappings().one()
        new_pw_hash = cur["password_hash"]
        if b.new_password is not None:
            if len(b.new_password) < 8:
                raise HTTPException(422, "Password must be at least 8 characters.")
            if cur["password_hash"] and not verify_password(b.current_password or "", cur["password_hash"]):
                raise HTTPException(401, "Current password is incorrect.")
            new_pw_hash = hash_password(b.new_password)
        new_name = b.name.strip() if (b.name and b.name.strip()) else cur["name"]
        new_rt = b.role_title.strip() if b.role_title is not None else cur["role_title"]
        new_bio = b.bio if b.bio is not None else None
        set_clauses = "name=:n, role_title=:rt, password_hash=:ph"
        params: dict = {"n": new_name, "rt": new_rt, "ph": new_pw_hash, "u": p.user.user_id}
        if b.bio is not None:
            set_clauses += ", bio=:bio"
            params["bio"] = b.bio.strip()
        if b.skills is not None:
            set_clauses += ", skills=:skills"
            params["skills"] = b.skills
        if b.timezone:
            set_clauses += ", timezone=:tz"
            params["tz"] = b.timezone
        if (b.department_id or b.team_id) and "org_wide" not in p.grants.get(("org", "edit"), frozenset()):
            raise HTTPException(403, "Department and team can only be changed by an administrator.")
        if b.department_id:
            set_clauses += ", department_id=:dept"
            params["dept"] = b.department_id
        if b.team_id:
            set_clauses += ", team_id=:team"
            params["team"] = b.team_id
        await s.execute(text(f"UPDATE users SET {set_clauses} WHERE id=:u"), params)
        await s.execute(
            text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'user.profile_updated','user',:eid,CAST(:a AS jsonb))"),
            {"o": p.user.org_id, "u": p.user.user_id, "eid": p.user.user_id, "a": json.dumps({"name": new_name, "role_title": new_rt, "password_updated": b.new_password is not None})},
        )
    return {"name": new_name, "role_title": new_rt, "has_password": bool(new_pw_hash)}


@router.get("/me/onboarding")
async def me_onboarding(p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        row = (await s.execute(text(
            "SELECT onboarding_completed, name, role_title, bio, skills, timezone, avatar_url, github_username FROM users WHERE id=:u"),
            {"u": p.user.user_id})).mappings().first()
    if not row:
        raise HTTPException(404, "User not found")
    steps = [
        {"key": "identity", "label": "Name & Role", "done": bool(row["name"] and row["role_title"] and row["name"] != row.get("email", ""))},
        {"key": "skills", "label": "Skills & Timezone", "done": bool(row["skills"]) and bool(row["timezone"])},
        {"key": "github", "label": "Connect GitHub", "done": bool(row["github_username"])},
    ]
    return {"onboarding_completed": bool(row["onboarding_completed"]), "steps": steps,
            "profile": {"name": row["name"], "role_title": row["role_title"], "bio": row["bio"],
                        "skills": list(row["skills"] or []), "timezone": row["timezone"],
                        "avatar_url": row["avatar_url"], "github_username": row["github_username"]}}


@router.post("/me/complete-profile", status_code=200)
async def complete_profile(p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    """Mark profile as complete (all required steps done)."""
    async with s.begin():
        row = (await s.execute(text("SELECT name, role_title FROM users WHERE id=:u"), {"u": p.user.user_id})).mappings().first()
        if not row or not row["name"] or not row["role_title"]:
            raise HTTPException(422, "Complete name and role title first.")
        await s.execute(text(
            "UPDATE users SET onboarding_completed=TRUE, profile_completed_at=COALESCE(profile_completed_at, now()) WHERE id=:u"),
            {"u": p.user.user_id})
        await s.execute(text(
            "INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id) VALUES (:o,:u,'user.onboarding_completed','user',:eid)"),
            {"o": p.user.org_id, "u": p.user.user_id, "eid": str(p.user.user_id)})
    return {"onboarding_completed": True}


@router.patch("/me/preferences")
async def update_my_preferences(b: PreferencesBody, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        old = (await s.execute(text("SELECT timezone, preferences FROM users WHERE id=:u FOR UPDATE"), {"u": p.user.user_id})).mappings().first()
        merged = dict(old["preferences"] or {})
        if b.preferences:
            merged.update(b.preferences)
        tz = b.timezone or old["timezone"]
        await s.execute(text("UPDATE users SET timezone=:tz, preferences=CAST(:pr AS jsonb) WHERE id=:u"), {"tz": tz, "pr": json.dumps(merged), "u": p.user.user_id})
        await s.execute(
            text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,before,after) VALUES (:o,:u,'user.preferences_updated','user',:eid,CAST(:b AS jsonb),CAST(:a AS jsonb))"),
            {"o": p.user.org_id, "u": p.user.user_id, "eid": p.user.user_id, "b": json.dumps(dict(old)), "a": json.dumps({"timezone": tz, "preferences": merged})},
        )
    return {"timezone": tz, "preferences": merged}


async def _compute_live_user_scorecard(s: AsyncSession, cycle: dict, user_id: str) -> dict:
    rows = (
        await s.execute(
            text("""
                SELECT a.*, k.kra_id AS fallback_kra_id, k.direction AS fallback_direction, k.weight AS fallback_weight, x.value, x.denominator, x.source, x.evidence, x.entered_at,
                       lat.id AS pending_id, lat.value AS pending_value, lrv.decision AS pending_decision
                FROM (
                  SELECT DISTINCT ON(cycle_id,user_id,kpi_id) *
                  FROM cycle_kpi_assignments
                  WHERE cycle_id=:c AND user_id=:u
                  ORDER BY cycle_id,user_id,kpi_id,revision DESC
                ) a
                LEFT JOIN kpis k ON k.id=a.kpi_id
                LEFT JOIN LATERAL (
                  SELECT x.value, x.denominator, x.source, x.evidence, x.entered_at
                  FROM cycle_kpi_assignments old
                  JOIN kpi_actuals x ON x.assignment_id=old.id
                  JOIN kpi_actual_reviews rv ON rv.actual_id=x.id AND rv.decision='approved'
                  WHERE old.cycle_id=a.cycle_id AND old.user_id=a.user_id AND old.kpi_id=a.kpi_id
                  ORDER BY x.entered_at DESC LIMIT 1
                ) x ON true
                LEFT JOIN LATERAL (
                  SELECT x.id, x.value
                  FROM cycle_kpi_assignments old
                  JOIN kpi_actuals x ON x.assignment_id=old.id
                  WHERE old.cycle_id=a.cycle_id AND old.user_id=a.user_id AND old.kpi_id=a.kpi_id
                  ORDER BY x.entered_at DESC LIMIT 1
                ) lat ON true
                LEFT JOIN kpi_actual_reviews lrv ON lrv.actual_id=lat.id
            """),
            {"c": str(cycle["id"]), "u": user_id},
        )
    ).mappings().all()

    if not rows:
        return {"kras": [], "overall_score": None, "completeness": 0, "is_final": False, "results": []}

    kras_grouped: dict[str, list] = {}
    for a in rows:
        snap = dict(a["kpi_snapshot"] or {})
        kra_id = str(snap.get("kra_id") or a["fallback_kra_id"] or "default")
        snap["kra_id"] = kra_id
        snap.setdefault("direction", a.get("fallback_direction") or "higher_is_better")
        snap.setdefault("weight", str(a.get("fallback_weight") or 1))
        target = Decimal(str(a["target"] if a["target"] is not None else snap.get("target") or 0))
        spec = _kpi_spec_from_snapshot(str(a["kpi_id"]), snap, target, Decimal(str(cycle["cap_pct"])))
        kr = compute_kpi(spec, Decimal(a["value"]) if a["value"] is not None else None, Decimal(a["denominator"]) if a["denominator"] is not None else None)
        kras_grouped.setdefault(kra_id, []).append((snap, kr, a))

    kra_out = []
    rolls = []
    flat_results = []
    now_iso = datetime.now(timezone.utc).isoformat()
    for kid, items in kras_grouped.items():
        roll = kra_score([x[1] for x in items])
        kw = Decimal(str(items[0][0].get("kra_weight") or 1))
        rolls.append((kid, kw, roll))
        kpi_w_sum = sum((x[1].weight for x in items), Decimal(0)) or Decimal(1)
        kpi_items = []
        for snap, res, a in items:
            w_score = float(res.capped_attainment * res.weight / kpi_w_sum) if res.capped_attainment is not None else None
            kpi_obj = {
                "assignment_id": str(a["id"]),
                "kpi_id": res.kpi_id,
                "name": snap.get("kpi_name") or snap.get("name"),
                "unit": snap.get("unit"),
                "direction": snap.get("direction"),
                "aggregation": snap.get("aggregation"),
                "target": float(a["target"]) if a["target"] is not None else (float(snap["target"]) if snap.get("target") is not None else None),
                "weight": float(res.weight),
                "raw_actual": float(res.raw_actual) if res.raw_actual is not None else None,
                "raw_attainment": float(res.raw_attainment) if res.raw_attainment is not None else None,
                "capped_attainment": float(res.capped_attainment) if res.capped_attainment is not None else None,
                "weighted_score": w_score,
                "status": res.status.value,
                "source": a["source"],
                "evidence": a["evidence"] or [],
                "entered_at": a["entered_at"].isoformat() if a["entered_at"] else None,
                "pending_actual": float(a["pending_value"]) if (a["pending_id"] and a["pending_decision"] is None and a["pending_value"] is not None) else None,
            }
            kpi_items.append(kpi_obj)
            flat_results.append({
                "user_id": user_id,
                "level": "kpi",
                "ref_id": res.kpi_id,
                "label": kpi_obj["name"],
                "aggregation": kpi_obj["aggregation"],
                "status": res.status.value,
                "raw_actual": kpi_obj["raw_actual"],
                "raw_attainment": kpi_obj["raw_attainment"],
                "capped_attainment": kpi_obj["capped_attainment"],
                "weighted_score": w_score,
                "completeness": 100 if res.status.value == "computed" else 0,
                "calc_version": CALC_VERSION,
                "computed_at": now_iso,
            })
        kra_out.append({
            "kra_id": kid,
            "name": items[0][0].get("kra_name") or "KRA",
            "weight": float(kw),
            "score": float(roll.score) if roll.score is not None else None,
            "completeness": float(roll.completeness),
            "is_final": roll.is_final,
            "kpis": kpi_items,
        })
        flat_results.append({
            "user_id": user_id,
            "level": "kra",
            "ref_id": kid,
            "label": items[0][0].get("kra_name") or "KRA",
            "status": "computed" if roll.is_final else "incomplete",
            "weighted_score": float(roll.score) if roll.score is not None else None,
            "completeness": float(roll.completeness),
            "calc_version": CALC_VERSION,
            "computed_at": now_iso,
        })

    tot = overall_score(rolls)
    flat_results.append({
        "user_id": user_id,
        "level": "overall",
        "ref_id": None,
        "label": "Overall Scorecard",
        "status": "computed" if tot.is_final else "incomplete",
        "weighted_score": float(tot.score) if tot.score is not None else None,
        "completeness": float(tot.completeness),
        "calc_version": CALC_VERSION,
        "computed_at": now_iso,
    })
    return {
        "kras": kra_out,
        "overall_score": float(tot.score) if tot.score is not None else None,
        "completeness": float(tot.completeness),
        "is_final": tot.is_final,
        "results": flat_results,
    }


@router.get("/reports/scorecard")
async def scorecard(cycle_id: str, user_id: str | None = None, p=Depends(require_perm("reports", "view")), s: AsyncSession = Depends(get_session)):
    user_id = user_id or p.user.user_id
    async with s.begin():
        ctx = await _userctx(s, user_id)
        if not ctx or not allows(p, "reports", "view", ctx):
            raise HTTPException(404)
        cycle = (
            await s.execute(
                text("SELECT c.*, ro.name AS review_owner_name FROM goal_cycles c LEFT JOIN users ro ON ro.id=c.review_owner_id WHERE c.id=:c AND c.org_id=:o"),
                {"c": cycle_id, "o": p.user.org_id},
            )
        ).mappings().first()
        if not cycle:
            raise HTTPException(404)
        profile = (
            await s.execute(
                text("""
                    SELECT u.id, u.name, u.email, u.employment_type, u.role_title, u.timezone,
                           d.name AS department_name, tm.name AS team_name, mgr.name AS manager_name,
                           rt.name AS role_template_name, rtv.version AS role_template_version
                    FROM users u
                    LEFT JOIN departments d ON d.id = u.department_id
                    LEFT JOIN teams tm ON tm.id = u.team_id
                    LEFT JOIN users mgr ON mgr.id = u.manager_id
                    LEFT JOIN LATERAL (
                      SELECT ra.template_version_id FROM role_assignments ra
                      WHERE ra.user_id = u.id ORDER BY ra.effective_from DESC LIMIT 1
                    ) cur_ra ON true
                    LEFT JOIN role_template_versions rtv ON rtv.id = cur_ra.template_version_id
                    LEFT JOIN role_templates rt ON rt.id = rtv.template_id
                    WHERE u.id = :u
                """),
                {"u": user_id},
            )
        ).mappings().first()

        is_closed = cycle["status"] in ("closed", "archived")
        kras_data = []
        results = []
        overall_val = None
        completeness_val = 0.0
        refreshed_at = None

        if is_closed:
            rows = (
                await s.execute(
                    text("""
                        SELECT r.user_id, r.level, r.ref_id, r.status, r.raw_actual, r.raw_attainment, r.capped_attainment,
                               r.weighted_score, r.completeness, r.calc_version, r.computed_at,
                               coalesce(a.kpi_snapshot->>'kpi_name', a.kpi_snapshot->>'name', kr.name, 'Overall Scorecard') AS label,
                               a.kpi_snapshot->>'aggregation' AS aggregation,
                               a.kpi_snapshot->>'kra_name' AS kra_name,
                               a.kpi_snapshot->>'unit' AS unit,
                               a.kpi_snapshot->>'direction' AS direction,
                               a.target
                        FROM cycle_results r
                        LEFT JOIN cycle_kpi_assignments a ON a.cycle_id=r.cycle_id AND a.user_id=r.user_id AND a.kpi_id::text=r.ref_id::text
                        LEFT JOIN kras kr ON kr.id::text=r.ref_id::text AND r.level='kra'
                        WHERE r.cycle_id=:c AND r.user_id=:u
                        ORDER BY r.revision DESC, r.level, r.ref_id
                    """),
                    {"c": cycle_id, "u": user_id},
                )
            ).mappings().all()
            latest = {}
            for r in rows:
                latest.setdefault((r["level"], str(r["ref_id"])), dict(r))
            results = list(latest.values())
            ov = next((x for x in results if x["level"] == "overall"), None)
            overall_val = float(ov["weighted_score"]) if ov and ov["weighted_score"] is not None else None
            completeness_val = float(ov["completeness"]) if ov and ov["completeness"] is not None else 0.0
            refreshed_at = max((r["computed_at"] for r in results), default=None)
        else:
            live = await _compute_live_user_scorecard(s, dict(cycle), user_id)
            kras_data = live["kras"]
            results = live["results"]
            overall_val = live["overall_score"]
            completeness_val = live["completeness"]
            refreshed_at = datetime.now(timezone.utc)

        # Task delivery summary (PRD §10.1)
        task_summary = (
            await s.execute(
                text("""
                    SELECT count(*) AS assigned,
                           count(*) FILTER (WHERE status='accepted_completed') AS accepted,
                           count(*) FILTER (WHERE status='cancelled') AS cancelled,
                           count(*) FILTER (WHERE status NOT IN ('accepted_completed','cancelled')) AS open_count,
                           count(*) FILTER (WHERE due_at < clock_timestamp() AND status NOT IN ('accepted_completed','cancelled')) AS overdue,
                           count(*) FILTER (WHERE status='accepted_completed' AND (due_at IS NULL OR accepted_at <= due_at)) AS on_time,
                           (SELECT count(*) FROM task_reviews tr JOIN tasks tk ON tk.id=tr.task_id WHERE tk.primary_owner_id=:u AND (CAST(:c AS uuid) IS NULL OR tk.cycle_id=CAST(:c AS uuid)) AND tr.decision='changes_requested') AS changes_requested_count,
                           (SELECT round(avg(tr.rating)::numeric, 2) FROM task_reviews tr JOIN tasks tk ON tk.id=tr.task_id WHERE tk.primary_owner_id=:u AND (CAST(:c AS uuid) IS NULL OR tk.cycle_id=CAST(:c AS uuid)) AND tr.rating IS NOT NULL) AS avg_rating
                    FROM tasks
                    WHERE org_id=:o AND archived_at IS NULL AND primary_owner_id=:u AND (cycle_id=:c OR cycle_id IS NULL)
                """),
                {"o": p.user.org_id, "u": user_id, "c": cycle_id},
            )
        ).mappings().one()

        # Attendance summary (separate dimension per PRD §6.2 & §10.1)
        att_summary = (
            await s.execute(
                text("""
                    SELECT count(*) AS recorded_days,
                           coalesce(sum(target_seconds), 0) AS expected_seconds,
                           coalesce(sum(net_seconds), 0) AS net_seconds,
                           coalesce(sum(break_seconds), 0) AS break_seconds,
                           coalesce(sum(gap_seconds), 0) AS gap_seconds,
                           coalesce(sum(overtime_seconds), 0) AS overtime_seconds,
                           count(*) FILTER (WHERE status='target_met') AS target_met_days,
                           count(*) FILTER (WHERE exception_flags <> '[]'::jsonb) AS exception_days,
                           (SELECT count(*) FROM attendance_corrections ac WHERE ac.user_id=:u AND ac.workday BETWEEN :sd AND :ed) AS corrections_count
                    FROM attendance_days
                    WHERE user_id=:u AND workday BETWEEN :sd AND :ed
                """),
                {"u": user_id, "sd": cycle["start_date"], "ed": cycle["end_date"]},
            )
        ).mappings().one()

        feedback = (
            await s.execute(
                text("SELECT sf.id, sf.body, sf.created_at, au.name AS author_name FROM shared_feedback sf JOIN users au ON au.id=sf.author_id WHERE sf.subject_user_id=:u AND (sf.cycle_id=:c OR sf.cycle_id IS NULL) ORDER BY sf.created_at DESC LIMIT 20"),
                {"u": user_id, "c": cycle_id},
            )
        ).mappings().all()

        snapshots = (
            await s.execute(
                text("SELECT rs.id, rs.generated_at, rs.published_to_employee_at, rs.payload, gb.name AS generated_by_name FROM report_snapshots rs JOIN users gb ON gb.id=rs.generated_by WHERE rs.org_id=:o AND rs.cycle_id=:c AND rs.scope->>'user_id' = :u ORDER BY rs.generated_at DESC LIMIT 10"),
                {"o": p.user.org_id, "c": cycle_id, "u": user_id},
            )
        ).mappings().all()

    return {
        "cycle_id": cycle_id,
        "cycle": dict(cycle),
        "user_id": user_id,
        "profile": dict(profile) if profile else None,
        "is_closed": is_closed,
        "formula": "KPI attainment capped at cycle cap (default 120%); KRA = Σ(capped KPI attainment × KPI weight) / Σ(present KPI weight); Overall = Σ(KRA score × KRA weight) / Σ(present KRA weight)",
        "aggregation": "Weighted mean of present measures; missing KPIs reduce completeness and are never silently zeroed unless zero_if_missing is configured",
        "overall_score": overall_val,
        "completeness": completeness_val,
        "refreshed_at": refreshed_at,
        "kras": kras_data,
        "results": results,
        "tasks": dict(task_summary),
        "attendance": dict(att_summary),
        "feedback": [dict(f) for f in feedback],
        "published_snapshots": [dict(sn) for sn in snapshots],
    }


@router.post("/reports/snapshots", status_code=201)
async def publish_report_snapshot(b: SnapshotPublishBody, p=Depends(require_perm("reports", "approve")), s: AsyncSession = Depends(get_session)):
    """RPT-06: Manager adds contextual review comments and publishes individual report snapshot to employee."""
    async with s.begin():
        ctx = await _userctx(s, b.user_id)
        if not ctx or not allows(p, "reports", "approve", ctx):
            raise HTTPException(404)
        c = (await s.execute(text("SELECT id, start_date, end_date, name FROM goal_cycles WHERE id=:c AND org_id=:o"), {"c": b.cycle_id, "o": p.user.org_id})).mappings().first()
        if not c:
            raise HTTPException(404)
        period_str = f"[{c['start_date']},{c['end_date']}]"
        payload = {"manager_comment": b.manager_comment, "recommendations": b.recommendations, "cycle_name": c["name"]}
        r = (
            await s.execute(
                text("INSERT INTO report_snapshots(org_id,scope,period,cycle_id,calc_version,generated_by,published_to_employee_at,payload) VALUES (:o,CAST(:sc AS jsonb),CAST(:pr AS daterange),:c,:cv,:gb,clock_timestamp(),CAST(:pl AS jsonb)) RETURNING id,generated_at,published_to_employee_at"),
                {"o": p.user.org_id, "sc": json.dumps({"user_id": b.user_id}), "pr": period_str, "c": b.cycle_id, "cv": CALC_VERSION, "gb": p.user.user_id, "pl": json.dumps(payload)},
            )
        ).mappings().one()
        await s.execute(
            text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:u,'report.published',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
            {"u": b.user_id, "k": f"report:{r['id']}:published", "p": json.dumps({"snapshot_id": str(r["id"]), "cycle_id": b.cycle_id, "cycle_name": c["name"]})},
        )
        await s.execute(
            text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'report.published','report_snapshot',:id,CAST(:a AS jsonb))"),
            {"o": p.user.org_id, "u": p.user.user_id, "id": str(r["id"]), "a": json.dumps({"user_id": b.user_id, "cycle_id": b.cycle_id})},
        )
    return dict(r)


@router.get("/reports/overview")
async def report_overview(cycle_id: str, scope: str = "team", p=Depends(require_perm("reports", "view")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        cycle = (await s.execute(text("SELECT * FROM goal_cycles WHERE id=:c AND org_id=:o"), {"c": cycle_id, "o": p.user.org_id})).mappings().first()
        if not cycle:
            raise HTTPException(404)
        people = (
            await s.execute(
                text("""
                    SELECT u.id, u.org_id, u.department_id, u.team_id, u.manager_id, u.name, u.email, u.role_title, u.employment_type,
                           d.name AS department_name, tm.name AS team_name
                    FROM users u
                    LEFT JOIN departments d ON d.id = u.department_id
                    LEFT JOIN teams tm ON tm.id = u.team_id
                    WHERE u.org_id=:o AND u.status='active'
                    ORDER BY u.name
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()
    visible = []
    for u in people:
        ctx = UserCtx(str(u["id"]), str(u["org_id"]), str(u["department_id"]) if u["department_id"] else None, str(u["team_id"]) if u["team_id"] else None, str(u["manager_id"]) if u["manager_id"] else None)
        if allows(p, "reports", "view", ctx):
            visible.append(dict(u))
    if scope == "self":
        visible = [u for u in visible if str(u["id"]) == p.user.user_id]
    elif scope == "team":
        visible = [u for u in visible if u["team_id"] and str(u["team_id"]) in (p.managed_team_ids | ({p.user.team_id} if p.user.team_id else set()))]
    elif scope == "department":
        visible = [u for u in visible if u["department_id"] and str(u["department_id"]) in (p.managed_department_ids | ({p.user.department_id} if p.user.department_id else set()))]
    elif scope != "org":
        raise HTTPException(422, "scope must be self, team, department, or org")

    ids = [str(x["id"]) for x in visible]
    async with s.begin():
        scores = []
        person_summaries = []
        if ids:
            if cycle["status"] in ("closed", "archived"):
                rows = (
                    await s.execute(
                        text("SELECT DISTINCT ON(user_id) user_id,weighted_score,completeness,status,computed_at FROM cycle_results WHERE cycle_id=:c AND level='overall' AND user_id=ANY(CAST(:ids AS uuid[])) ORDER BY user_id,revision DESC"),
                        {"c": cycle_id, "ids": ids},
                    )
                ).mappings().all()
                scores = [dict(x) for x in rows]
            else:
                for u in visible:
                    live = await _compute_live_user_scorecard(s, dict(cycle), str(u["id"]))
                    if live["results"]:
                        scores.append({
                            "user_id": u["id"],
                            "weighted_score": live["overall_score"],
                            "completeness": live["completeness"],
                            "status": "computed" if live["is_final"] else "incomplete",
                            "computed_at": datetime.now(timezone.utc),
                        })

            task = (
                await s.execute(
                    text("""
                        SELECT count(*) FILTER(WHERE status NOT IN ('accepted_completed','cancelled')) open,
                               count(*) FILTER(WHERE status='accepted_completed') accepted,
                               count(*) FILTER(WHERE due_at<clock_timestamp() AND status NOT IN ('accepted_completed','cancelled')) overdue,
                               count(*) FILTER(WHERE status='blocked') blocked,
                               count(*) FILTER(WHERE status='submitted_for_review') in_review
                        FROM tasks
                        WHERE org_id=:o AND archived_at IS NULL AND (cycle_id=:c OR cycle_id IS NULL) AND primary_owner_id=ANY(CAST(:ids AS uuid[]))
                    """),
                    {"o": p.user.org_id, "ids": ids, "c": cycle_id},
                )
            ).mappings().one()
            att = (
                await s.execute(
                    text("SELECT count(*) days,count(*) FILTER(WHERE status='target_met') target_met,coalesce(avg(net_seconds),0) avg_net_seconds,count(*) FILTER(WHERE exception_flags<>'[]'::jsonb) exceptions FROM attendance_days WHERE user_id=ANY(CAST(:ids AS uuid[])) AND workday BETWEEN :sd AND :ed"),
                    {"ids": ids, "sd": cycle["start_date"], "ed": cycle["end_date"]},
                )
            ).mappings().one()

            score_by_uid = {str(sc["user_id"]): sc for sc in scores}
            for u in visible:
                uid = str(u["id"])
                sc = score_by_uid.get(uid)
                ut = (
                    await s.execute(
                        text("SELECT count(*) FILTER(WHERE status NOT IN ('accepted_completed','cancelled')) open_tasks, count(*) FILTER(WHERE due_at<clock_timestamp() AND status NOT IN ('accepted_completed','cancelled')) overdue_tasks FROM tasks WHERE org_id=:o AND archived_at IS NULL AND primary_owner_id=:u"),
                        {"o": p.user.org_id, "u": uid},
                    )
                ).mappings().one()
                ua = (
                    await s.execute(
                        text("SELECT coalesce(sum(net_seconds),0) net_seconds, count(*) FILTER(WHERE status='target_met') target_met_days, count(*) FILTER(WHERE exception_flags<>'[]'::jsonb) exceptions FROM attendance_days WHERE user_id=:u AND workday BETWEEN :sd AND :ed"),
                        {"u": uid, "sd": cycle["start_date"], "ed": cycle["end_date"]},
                    )
                ).mappings().one()
                person_summaries.append({
                    "user_id": uid,
                    "name": u["name"],
                    "email": u["email"],
                    "role_title": u["role_title"],
                    "employment_type": u["employment_type"],
                    "department_name": u["department_name"],
                    "team_name": u["team_name"],
                    "overall_score": float(sc["weighted_score"]) if sc and sc["weighted_score"] is not None else None,
                    "completeness": float(sc["completeness"]) if sc and sc["completeness"] is not None else 0,
                    "score_status": sc["status"] if sc else "unassigned",
                    "open_tasks": ut["open_tasks"],
                    "overdue_tasks": ut["overdue_tasks"],
                    "net_seconds": ua["net_seconds"],
                    "target_met_days": ua["target_met_days"],
                    "attendance_exceptions": ua["exceptions"],
                })
        else:
            task = {"open": 0, "accepted": 0, "overdue": 0, "blocked": 0, "in_review": 0}
            att = {"days": 0, "target_met": 0, "avg_net_seconds": 0, "exceptions": 0}

    return {
        "cycle_id": cycle_id,
        "cycle_name": cycle["name"],
        "cycle_status": cycle["status"],
        "scope": scope,
        "formula": "Weighted KPI attainment, then weighted KRA roll-up (cap 120%)",
        "refreshed_at": max((x["computed_at"] for x in scores), default=datetime.now(timezone.utc)),
        "headcount": len(visible),
        "scorecards": scores,
        "person_summaries": person_summaries,
        "tasks": dict(task),
        "attendance": dict(att),
        "completeness": sum(float(x["completeness"] or 0) for x in scores) / len(scores) if scores else 0,
    }


@router.get("/attendance/ledger")
async def ledger(user_id: str | None = None, from_day: str | None = None, to_day: str | None = None, p=Depends(require_perm("attendance", "view")), s: AsyncSession = Depends(get_session)):
    uid = user_id or p.user.user_id
    async with s.begin():
        ctx = await _userctx(s, uid)
        if not ctx or not allows(p, "attendance", "view", ctx):
            raise HTTPException(404)
        days = (await s.execute(text("SELECT d.*,u.name FROM attendance_days d JOIN users u ON u.id=d.user_id WHERE d.user_id=:u AND (CAST(:f AS date) IS NULL OR workday>=CAST(:f AS date)) AND (CAST(:t AS date) IS NULL OR workday<=CAST(:t AS date)) ORDER BY workday DESC LIMIT 400"), {"u": uid, "f": from_day, "t": to_day})).mappings().all()
        segs = (await s.execute(text("SELECT id,workday,kind,break_type,started_at,ended_at,device_id,end_reason FROM attendance_segments WHERE user_id=:u AND (CAST(:f AS date) IS NULL OR workday>=CAST(:f AS date)) AND (CAST(:t AS date) IS NULL OR workday<=CAST(:t AS date)) ORDER BY started_at DESC LIMIT 2000"), {"u": uid, "f": from_day, "t": to_day})).mappings().all()
        events = (await s.execute(text("SELECT id,workday,type,occurred_at,device_id,payload FROM attendance_events WHERE user_id=:u AND (CAST(:f AS date) IS NULL OR workday>=CAST(:f AS date)) AND (CAST(:t AS date) IS NULL OR workday<=CAST(:t AS date)) ORDER BY occurred_at DESC LIMIT 2000"), {"u": uid, "f": from_day, "t": to_day})).mappings().all()
        adjustments = (await s.execute(text("SELECT id,workday,delta_work_seconds,created_at FROM attendance_adjustments WHERE user_id=:u AND (CAST(:f AS date) IS NULL OR workday>=CAST(:f AS date)) AND (CAST(:t AS date) IS NULL OR workday<=CAST(:t AS date)) ORDER BY created_at DESC"), {"u": uid, "f": from_day, "t": to_day})).mappings().all()
        corrections = (await s.execute(text("SELECT c.id,c.workday,c.proposed_delta_work_seconds,c.proposed_start,c.proposed_end,c.reason,c.status,c.requested_at,c.approver_id,ap.name AS approver_name,c.decided_at,c.decision_reason FROM attendance_corrections c LEFT JOIN users ap ON ap.id=c.approver_id WHERE c.user_id=:u AND (CAST(:f AS date) IS NULL OR c.workday>=CAST(:f AS date)) AND (CAST(:t AS date) IS NULL OR c.workday<=CAST(:t AS date)) ORDER BY c.requested_at DESC"), {"u": uid, "f": from_day, "t": to_day})).mappings().all()
    return {"days": [dict(x) for x in days], "segments": [dict(x) for x in segs], "events": [dict(x) for x in events], "adjustments": [dict(x) for x in adjustments], "corrections": [dict(x) for x in corrections]}


@router.get("/reports/exports")
async def list_exports(p=Depends(require_perm("reports", "view")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        rows = (
            await s.execute(
                text("SELECT id, report_type, format, scope, status, storage_key, attempts, created_at, completed_at FROM export_jobs WHERE requested_by=:u ORDER BY created_at DESC LIMIT 100"),
                {"u": p.user.user_id},
            )
        ).mappings().all()
    return [dict(r) for r in rows]


@router.post("/reports/exports", status_code=202)
async def export_report(
    cycle_id: str | None = Query(None),
    format: str = Query("csv"),
    user_id: str | None = Query(None),
    scope: str = Query("self"),
    report_type: str = Query("combined"),
    body: ExportBody | None = Body(None),
    p=Depends(require_perm("reports", "export")),
    s: AsyncSession = Depends(get_session),
):
    c_id = body.cycle_id if body is not None else cycle_id
    fmt = body.format if body is not None else format
    u_id = body.user_id if body is not None else user_id
    scp = body.scope if body is not None else scope
    r_type = body.report_type if body is not None else report_type
    if not c_id:
        raise HTTPException(422, "cycle_id is required")
    if fmt not in ("csv", "pdf"):
        raise HTTPException(422, "format must be csv or pdf")
    if r_type not in ("combined", "scorecard", "attendance", "tasks"):
        raise HTTPException(422, "invalid report type")
    uid = u_id or p.user.user_id
    async with s.begin():
        cycle_org = (await s.execute(text("SELECT id FROM goal_cycles WHERE id=:c AND org_id=:o"), {"c": c_id, "o": p.user.org_id})).scalar()
        if not cycle_org:
            raise HTTPException(404)
        people = (await s.execute(text("SELECT id,org_id,department_id,team_id,manager_id FROM users WHERE org_id=:o AND status='active'"), {"o": p.user.org_id})).mappings().all()
        permitted = []
        for person in people:
            ctx = UserCtx(str(person["id"]), str(person["org_id"]), str(person["department_id"]) if person["department_id"] else None, str(person["team_id"]) if person["team_id"] else None, str(person["manager_id"]) if person["manager_id"] else None)
            if ctx and allows(p, "reports", "export", ctx):
                permitted.append(person)
        if scp == "self":
            permitted = [x for x in permitted if str(x["id"]) == uid]
        elif scp == "team":
            permitted = [x for x in permitted if x["team_id"] and str(x["team_id"]) in (p.managed_team_ids | ({p.user.team_id} if p.user.team_id else set()))]
        elif scp == "department":
            permitted = [x for x in permitted if x["department_id"] and str(x["department_id"]) in (p.managed_department_ids | ({p.user.department_id} if p.user.department_id else set()))]
        elif scp != "org":
            raise HTTPException(422, "scope must be self, team, department, or org")
        ids = [str(x["id"]) for x in permitted]
        if not ids:
            raise HTTPException(404, "no records in permitted export scope")
        job = (await s.execute(text("INSERT INTO export_jobs(requested_by,org_id,report_type,format,scope) VALUES (:u,:org,:rt,:f,CAST(:s AS jsonb)) RETURNING id"), {"u": p.user.user_id, "org": p.user.org_id, "rt": r_type, "f": fmt, "s": json.dumps({"cycle_id": c_id, "user_ids": ids, "scope": scp})})).scalar_one()
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'report.export_requested','export_job',:j,CAST(:s AS jsonb))"), {"o": p.user.org_id, "u": p.user.user_id, "j": str(job), "s": json.dumps({"format": fmt, "cycle_id": c_id, "scope": scp, "report_type": r_type, "user_count": len(ids)})})
        await s.execute(text("INSERT INTO notifications(recipient_id,event,dedupe_key,payload) VALUES (:u,'export.queued',:k,CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"), {"u": p.user.user_id, "k": f"export:{job}:queued", "p": json.dumps({"job_id": str(job), "format": fmt, "report_type": r_type})})
    try:
        from redis.asyncio import Redis

        q = Redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"))
        await q.rpush("qevn:report-jobs", str(job))
        await q.aclose()
    except Exception:
        pass
    return {"job_id": str(job), "status": "queued", "scope": scp, "report_type": r_type, "people": len(ids)}


@router.get("/reports/exports/{job_id}")
async def export_status(job_id: str, p=Depends(require_perm("reports", "view")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        j = (await s.execute(text("SELECT id,report_type,status,format,storage_key,created_at,completed_at FROM export_jobs WHERE id=:j AND requested_by=:u"), {"j": job_id, "u": p.user.user_id})).mappings().first()
    if not j:
        raise HTTPException(404)
    return dict(j)


def _s3_configured() -> bool:
    return bool(os.getenv("S3_ENDPOINT_URL"))


@router.get("/reports/exports/{job_id}/download-link")
async def export_download_link(job_id: str, p=Depends(require_perm("reports", "view")), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        j = (await s.execute(text("SELECT storage_key,format FROM export_jobs WHERE id=:j AND requested_by=:u AND status='completed'"), {"j": job_id, "u": p.user.user_id})).mappings().first()
    if not j:
        raise HTTPException(404)
    if not _s3_configured():
        # Local STORAGE_DIR fallback: stream through the API instead of failing with 503.
        return {"download_url": f"/api/backend/reports/exports/{job_id}/download", "expires_in": 300, "format": j["format"], "via": "api"}
    try:
        url = s3_presign_client().generate_presigned_url(
            "get_object",
            Params={"Bucket": os.getenv("S3_BUCKET", "qevn"), "Key": j["storage_key"]},
            ExpiresIn=300,
        )
    except Exception as e:
        raise HTTPException(503, "report storage is unavailable") from e
    return {"download_url": url, "expires_in": 300, "format": j["format"]}


@router.get("/reports/exports/{job_id}/download")
async def export_download(job_id: str, p=Depends(require_perm("reports", "view")), s: AsyncSession = Depends(get_session)):
    """Authenticated download that streams from S3 or the STORAGE_DIR fallback (requester only)."""
    from fastapi.responses import Response

    from app.storage import get_bytes

    async with s.begin():
        j = (await s.execute(text("SELECT storage_key,format,report_type FROM export_jobs WHERE id=:j AND requested_by=:u AND status='completed'"), {"j": job_id, "u": p.user.user_id})).mappings().first()
        if not j or not j["storage_key"]:
            raise HTTPException(404)
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'report.export_downloaded','export_job',:j,CAST(:a AS jsonb))"),
                        {"o": p.user.org_id, "u": p.user.user_id, "j": job_id, "a": json.dumps({"format": j["format"], "report_type": j["report_type"]})})
    try:
        data = get_bytes(j["storage_key"])
    except Exception as e:
        raise HTTPException(404, "export file is no longer available") from e
    mt = "text/csv" if j["format"] == "csv" else "application/pdf"
    return Response(data, media_type=mt, headers={"Content-Disposition": f'attachment; filename="qevn-{j["report_type"]}-{job_id[:8]}.{j["format"]}"', "X-Content-Type-Options": "nosniff"})


@router.get("/notifications")
async def notifications(p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        rows = (await s.execute(text("SELECT id,event,payload,delivery_status,read_at,created_at FROM notifications WHERE recipient_id=:u ORDER BY created_at DESC LIMIT 100"), {"u": p.user.user_id})).mappings().all()
    return [dict(r) for r in rows]


@router.post("/notifications/{notification_id}/read")
async def mark_notification_read(notification_id: str, p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        r = (await s.execute(text("UPDATE notifications SET read_at=clock_timestamp() WHERE id=:i AND recipient_id=:u RETURNING id,read_at"), {"i": notification_id, "u": p.user.user_id})).mappings().first()
    if not r:
        raise HTTPException(404)
    return dict(r)


@router.post("/notifications/read-all")
async def mark_all_notifications_read(p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        res = await s.execute(text("UPDATE notifications SET read_at=clock_timestamp() WHERE recipient_id=:u AND read_at IS NULL"), {"u": p.user.user_id})
    return {"updated": res.rowcount or 0}


@router.get("/audit")
async def audit_logs(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    action: str | None = None,
    entity_type: str | None = None,
    actor_id: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    q: str | None = None,
    p=Depends(require_perm("audit", "view")),
    s: AsyncSession = Depends(get_session),
):
    if "org_wide" not in p.grants.get(("audit", "view"), frozenset()):
        raise HTTPException(403, "organization scope required")
    args = {
        "o": p.user.org_id,
        "n": limit,
        "off": offset,
        "act": action.strip() if action and action.strip() else None,
        "et": entity_type.strip() if entity_type and entity_type.strip() else None,
        "aid": actor_id,
        "fd": from_date,
        "td": to_date,
        "q": f"%{q.strip()}%" if q and q.strip() else None,
    }
    where = (
        "a.org_id=:o "
        "AND (CAST(:act AS text) IS NULL OR a.action ILIKE '%' || CAST(:act AS text) || '%') "
        "AND (CAST(:et AS text) IS NULL OR a.entity_type = CAST(:et AS text)) "
        "AND (CAST(:aid AS uuid) IS NULL OR a.actor_id = CAST(:aid AS uuid)) "
        "AND (CAST(:fd AS date) IS NULL OR a.occurred_at::date >= CAST(:fd AS date)) "
        "AND (CAST(:td AS date) IS NULL OR a.occurred_at::date <= CAST(:td AS date)) "
        "AND (CAST(:q AS text) IS NULL OR a.action ILIKE CAST(:q AS text) OR a.entity_id ILIKE CAST(:q AS text) OR coalesce(a.reason,'') ILIKE CAST(:q AS text) OR coalesce(u.name,'') ILIKE CAST(:q AS text))"
    )
    async with s.begin():
        total = (await s.execute(text(f"SELECT count(*) FROM audit_logs a LEFT JOIN users u ON u.id=a.actor_id WHERE {where}"), args)).scalar_one()
        rows = (
            await s.execute(
                text(f"""
                    SELECT a.id, a.actor_id, u.name AS actor_name, u.email AS actor_email,
                           a.action, a.entity_type, a.entity_id, a.before, a.after, a.source, a.reason, a.occurred_at
                    FROM audit_logs a
                    LEFT JOIN users u ON u.id = a.actor_id
                    WHERE {where}
                    ORDER BY a.occurred_at DESC
                    LIMIT :n OFFSET :off
                """),
                args,
            )
        ).mappings().all()
    return {"items": [dict(r) for r in rows], "total": total}


@router.get("/audit/export")
async def audit_export(
    format: str = Query("csv", pattern="^(csv|pdf)$"),
    action: str | None = None,
    entity_type: str | None = None,
    actor_id: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    q: str | None = None,
    p=Depends(require_perm("audit", "export")),
    s: AsyncSession = Depends(get_session),
):
    """Filtered audit log as sanitised CSV or PDF (max 5,000 most recent matching rows)."""
    import csv
    import io

    from fastapi.responses import Response

    from app.services.exports import _csv_safe

    items: list[dict] = []
    for page in range(10):
        res = await audit_logs(limit=500, offset=page * 500, action=action, entity_type=entity_type, actor_id=actor_id, from_date=from_date, to_date=to_date, q=q, p=p, s=s)
        items.extend(res["items"])
        if len(res["items"]) < 500:
            break
    async with s.begin():
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'audit.exported','audit_log','export',CAST(:a AS jsonb))"),
                        {"o": p.user.org_id, "u": p.user.user_id, "a": json.dumps({"format": format, "rows": len(items), "action": action, "entity_type": entity_type, "actor_id": actor_id,
                                                                                      "from": str(from_date) if from_date else None, "to": str(to_date) if to_date else None})})
    head = ["When (UTC)", "Actor", "Action", "Entity type", "Entity id", "Source", "Reason"]
    def line(r: dict) -> list:
        return [r["occurred_at"].isoformat() if r.get("occurred_at") else "", r.get("actor_name") or "system", r["action"], r["entity_type"], r["entity_id"], r.get("source") or "", r.get("reason") or ""]
    if format == "csv":
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(head)
        for r in items:
            w.writerow([_csv_safe(c) for c in line(r)])
        return Response(out.getvalue().encode("utf-8"), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="qevn-audit-log.csv"'})
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    st = getSampleStyleSheet()
    cell = st["BodyText"].clone("c", fontSize=7, leading=8.5)
    hd = st["BodyText"].clone("h", fontSize=7.5, leading=9, textColor=colors.white)
    esc = lambda v: str(v)[:140].replace("&", "&amp;").replace("<", "&lt;")
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(letter), leftMargin=28, rightMargin=28, topMargin=32, bottomMargin=32)
    t = Table([[Paragraph(h, hd) for h in head]] + [[Paragraph(esc(c), cell) for c in line(r)] for r in items], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1d5c3a")), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c9d4cd")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    doc.build([Paragraph("QEVN Audit Log", st["Title"]), Paragraph(f"{len(items)} row(s)", st["BodyText"]), Spacer(1, 8), t])
    return Response(buf.getvalue(), media_type="application/pdf", headers={"Content-Disposition": 'attachment; filename="qevn-audit-log.pdf"'})


@router.get("/reports/dashboard-summary")
async def dashboard_summary(
    cycle_id: str | None = None,
    p=Depends(get_principal),
    s: AsyncSession = Depends(get_session),
):
    """Unified real-time personal dashboard metrics: weekly attendance bars, task delivery rate + sparklines, cycle countdown & role purpose."""
    now = datetime.now(timezone.utc)
    async with s.begin():
        u = (
            await s.execute(
                text("""
                    SELECT u.id, u.org_id, u.timezone, u.attendance_group_key, u.role_title,
                           coalesce(g.target_seconds, d.target_seconds, 21600) AS target_seconds,
                           coalesce(g.workdays, d.workdays, '{1,2,3,4,5}') AS workdays,
                           coalesce(g.workday_cutoff, d.workday_cutoff, TIME '00:00') AS workday_cutoff
                    FROM users u
                    LEFT JOIN attendance_policies g ON g.org_id = u.org_id AND g.group_key = u.attendance_group_key
                    LEFT JOIN attendance_policies d ON d.org_id = u.org_id AND d.group_key = 'default'
                    WHERE u.id = :u
                """),
                {"u": p.user.user_id},
            )
        ).mappings().one()

        role_tpl = (
            await s.execute(
                text("""
                    SELECT rt.name AS role_name, rtv.purpose, rtv.version
                    FROM role_assignments ra
                    JOIN role_template_versions rtv ON rtv.id = ra.template_version_id
                    JOIN role_templates rt ON rt.id = rtv.template_id
                    WHERE ra.user_id = :u
                      AND (ra.effective_to IS NULL OR ra.effective_to >= CURRENT_DATE)
                    ORDER BY ra.effective_from DESC
                    LIMIT 1
                """),
                {"u": p.user.user_id},
            )
        ).mappings().first()

        tz = u["timezone"] or "UTC"
        today_day = workday_for(now, tz, u["workday_cutoff"])
        week_start = today_day - timedelta(days=today_day.weekday())  # Monday
        week_end = week_start + timedelta(days=6)
        workdays_list = list(u["workdays"] or [1, 2, 3, 4, 5])
        target_sec = int(u["target_seconds"] or 21600)

        att_rows = (
            await s.execute(
                text("""
                    SELECT workday, net_seconds, break_seconds, target_seconds, target_met_at, status
                    FROM attendance_days
                    WHERE user_id = :u AND workday BETWEEN :ws AND :we
                """),
                {"u": p.user.user_id, "ws": week_start, "we": week_end},
            )
        ).mappings().all()
        att_by_day = {r["workday"]: dict(r) for r in att_rows}

        cal_rows = (
            await s.execute(
                text("SELECT day, kind FROM calendar_days WHERE org_id = :o AND day BETWEEN :ws AND :we"),
                {"o": p.user.org_id, "ws": week_start, "we": week_end},
            )
        ).mappings().all()
        cal_by_day = {r["day"]: r["kind"] for r in cal_rows}

        leave_rows = (
            await s.execute(
                text("SELECT start_day, end_day, half_day FROM leave_intervals WHERE user_id = :u AND status = 'approved' AND end_day >= :ws AND start_day <= :we"),
                {"u": p.user.user_id, "ws": week_start, "we": week_end},
            )
        ).mappings().all()

        weekly_days = []
        total_net = 0
        total_target = 0
        for i in range(7):
            d = week_start + timedelta(days=i)
            on_leave = any(lv["start_day"] <= d <= lv["end_day"] and not lv["half_day"] for lv in leave_rows)
            day_kind = cal_by_day.get(d)
            scheduled = is_scheduled_workday(d, workdays_list, day_kind, on_approved_leave=on_leave)
            rec = att_by_day.get(d)
            net_s = int(rec["net_seconds"]) if rec else 0
            brk_s = int(rec["break_seconds"]) if rec else 0
            day_target = int(rec["target_seconds"]) if rec else (target_sec if scheduled else 0)
            if d <= today_day or scheduled:
                if i < 5 or net_s > 0 or scheduled:
                    total_net += net_s
                    if scheduled:
                        total_target += day_target
                    weekly_days.append({
                        "day": d.isoformat(),
                        "label": "Today" if d == today_day else d.strftime("%a"),
                        "net_seconds": net_s,
                        "break_seconds": brk_s,
                        "target_seconds": day_target,
                        "scheduled": scheduled,
                        "day_kind": day_kind,
                        "target_met": bool((rec and rec["target_met_at"] is not None) or (day_target > 0 and net_s >= day_target)),
                        "is_today": d == today_day,
                    })

        # Task delivery metrics + 6-point weekly sparkline
        t_stats = (
            await s.execute(
                text("""
                    SELECT
                      count(*) FILTER (WHERE status NOT IN ('accepted_completed', 'cancelled')) AS open_count,
                      count(*) FILTER (WHERE status = 'blocked') AS blocked_count,
                      count(*) FILTER (WHERE due_at < clock_timestamp() AND status NOT IN ('accepted_completed', 'cancelled')) AS overdue_count,
                      count(*) FILTER (WHERE status = 'accepted_completed') AS delivered_count,
                      count(*) FILTER (WHERE status = 'accepted_completed' AND (due_at IS NULL OR accepted_at <= due_at)) AS on_time_count
                    FROM tasks
                    WHERE org_id = :o AND primary_owner_id = :u AND archived_at IS NULL
                """),
                {"o": p.user.org_id, "u": p.user.user_id},
            )
        ).mappings().one()

        spark_rows = (
            await s.execute(
                text("""
                    SELECT date_trunc('week', accepted_at)::date AS wk, count(*) AS cnt
                    FROM tasks
                    WHERE org_id = :o AND primary_owner_id = :u AND status = 'accepted_completed' AND accepted_at IS NOT NULL
                    GROUP BY 1 ORDER BY 1 DESC LIMIT 6
                """),
                {"o": p.user.org_id, "u": p.user.user_id},
            )
        ).mappings().all()
        task_spark = [int(r["cnt"]) for r in reversed(spark_rows)]

        delivered = int(t_stats["delivered_count"] or 0)
        on_time = int(t_stats["on_time_count"] or 0)
        delivery_rate = round((on_time / delivered) * 100, 1) if delivered > 0 else None

        # Active or specified cycle info + personal scorecard + attainment trend
        if cycle_id:
            cycle = (
                await s.execute(
                    text("SELECT * FROM goal_cycles WHERE id = :c AND org_id = :o"),
                    {"c": cycle_id, "o": p.user.org_id},
                )
            ).mappings().first()
        else:
            cycle = (
                await s.execute(
                    text("""
                        SELECT * FROM goal_cycles
                        WHERE org_id = :o AND status IN ('active', 'under_review', 'published')
                        ORDER BY (status = 'active') DESC, start_date DESC LIMIT 1
                    """),
                    {"o": p.user.org_id},
                )
            ).mappings().first()

        cycle_info = None
        if cycle:
            c_start = cycle["start_date"]
            c_end = cycle["end_date"]
            total_cal_days = max(1, (c_end - c_start).days + 1)
            elapsed_cal_days = min(total_cal_days, max(0, (today_day - c_start).days + 1)) if today_day >= c_start else 0
            days_rem = max(0, (c_end - today_day).days)
            elapsed_pct = round((elapsed_cal_days / total_cal_days) * 100, 1)

            sc_live = await _compute_live_user_scorecard(s, dict(cycle), p.user.user_id)
            act_hist = (
                await s.execute(
                    text("""
                        SELECT x.entered_at, x.value
                        FROM cycle_kpi_assignments a
                        JOIN kpi_actuals x ON x.assignment_id = a.id
                        JOIN kpi_actual_reviews rv ON rv.actual_id = x.id AND rv.decision = 'approved'
                        WHERE a.cycle_id = :c AND a.user_id = :u
                        ORDER BY x.entered_at ASC LIMIT 8
                    """),
                    {"c": str(cycle["id"]), "u": p.user.user_id},
                )
            ).mappings().all()

            cycle_info = {
                "id": str(cycle["id"]),
                "name": cycle["name"],
                "status": cycle["status"],
                "start_date": c_start.isoformat(),
                "end_date": c_end.isoformat(),
                "days_remaining": days_rem,
                "elapsed_pct": elapsed_pct,
                "overall_score": sc_live.get("overall_score"),
                "completeness": sc_live.get("completeness", 0),
                "attainment_spark": [float(r["value"]) for r in act_hist if r["value"] is not None],
            }

    return {
        "role_purpose": role_tpl["purpose"] if role_tpl else None,
        "role_name": role_tpl["role_name"] if role_tpl else u["role_title"],
        "weekly_attendance": {
            "total_net_seconds": total_net,
            "total_target_seconds": total_target or (target_sec * 5),
            "daily_target_seconds": target_sec,
            "days": weekly_days,
            "spark": [round(d["net_seconds"] / 3600, 2) for d in weekly_days],
        },
        "task_delivery": {
            "open_count": int(t_stats["open_count"] or 0),
            "blocked_count": int(t_stats["blocked_count"] or 0),
            "overdue_count": int(t_stats["overdue_count"] or 0),
            "delivered_count": delivered,
            "on_time_count": on_time,
            "delivery_rate_pct": delivery_rate,
            "spark": task_spark,
        },
        "cycle": cycle_info,
    }


@router.get("/reviews/summary")
async def review_counts_summary(
    p=Depends(get_principal),
    s: AsyncSession = Depends(get_session),
):
    """Scoped count of pending review items for navigation badge and Inbox summary."""
    tasks_pending = 0
    corrections_pending = 0
    actuals_pending = 0
    async with s.begin():
        if allows(p, "tasks", "approve"):
            t_rows = (
                await s.execute(
                    text("SELECT id, primary_owner_id, team_queue_id FROM tasks WHERE org_id = :o AND status = 'submitted_for_review' AND archived_at IS NULL"),
                    {"o": p.user.org_id},
                )
            ).mappings().all()
            for r in t_rows:
                if r["primary_owner_id"]:
                    ctx = await _userctx(s, str(r["primary_owner_id"]))
                    if ctx and allows(p, "tasks", "approve", ctx):
                        tasks_pending += 1
                elif allows(p, "tasks", "approve"):
                    tasks_pending += 1

        if allows(p, "attendance", "approve"):
            c_rows = (
                await s.execute(
                    text("SELECT c.user_id FROM attendance_corrections c JOIN users u ON u.id = c.user_id WHERE u.org_id = :o AND c.status = 'pending'"),
                    {"o": p.user.org_id},
                )
            ).mappings().all()
            for r in c_rows:
                ctx = await _userctx(s, str(r["user_id"]))
                if ctx and allows(p, "attendance", "approve", ctx):
                    corrections_pending += 1

        if allows(p, "goals", "approve"):
            a_rows = (
                await s.execute(
                    text("""
                        SELECT a.user_id, x.entered_by
                        FROM kpi_actuals x
                        JOIN cycle_kpi_assignments a ON a.id = x.assignment_id
                        JOIN goal_cycles c ON c.id = a.cycle_id
                        LEFT JOIN kpi_actual_reviews rv ON rv.actual_id = x.id
                        WHERE c.org_id = :o AND c.status IN ('active', 'under_review', 'published') AND rv.id IS NULL
                    """),
                    {"o": p.user.org_id},
                )
            ).mappings().all()
            for r in a_rows:
                if str(r["entered_by"]) == p.user.user_id:
                    continue
                ctx = await _userctx(s, str(r["user_id"]))
                if ctx and allows(p, "goals", "approve", ctx):
                    actuals_pending += 1

    return {
        "tasks_pending": tasks_pending,
        "corrections_pending": corrections_pending,
        "actuals_pending": actuals_pending,
        "total": tasks_pending + corrections_pending + actuals_pending,
    }


@router.get("/reports/live-pulse")
async def live_pulse(p=Depends(get_principal), s: AsyncSession = Depends(get_session)):
    """Real-time org presence (Working / On Break + reason), recent activity, and active collaboration projects."""
    now = datetime.now(timezone.utc)
    async with s.begin():
        members = (
            await s.execute(
                text("""
                    SELECT u.id, u.name, u.email, u.employment_type, u.role_title, u.avatar_url,
                           u.department_id, u.team_id, u.manager_id,
                           tm.name AS team_name,
                           coalesce(bool_or(r.is_super_admin), false) AS is_admin,
                           osg.kind AS open_kind, osg.break_type AS open_break_type, osg.start_reason AS open_break_reason,
                           osg.started_at AS open_started_at,
                           ad.status AS day_status, coalesce(ad.net_seconds, 0) AS net_seconds,
                           coalesce(ad.break_seconds, 0) AS break_seconds, coalesce(ad.target_seconds, 21600) AS target_seconds
                    FROM users u
                    LEFT JOIN teams tm ON tm.id = u.team_id
                    LEFT JOIN user_roles ur ON ur.user_id = u.id AND ur.revoked_at IS NULL
                      AND ur.effective_from <= now() AND (ur.effective_to IS NULL OR ur.effective_to > now())
                    LEFT JOIN roles r ON r.id = ur.role_id AND r.status = 'active'
                    LEFT JOIN attendance_segments osg ON osg.user_id = u.id AND osg.ended_at IS NULL
                    LEFT JOIN attendance_days ad ON ad.user_id = u.id AND ad.workday = (now() AT TIME ZONE COALESCE((SELECT ap_.timezone FROM attendance_policies ap_ WHERE ap_.org_id = u.org_id AND ap_.group_key = 'default'), u.timezone, 'UTC'))::date
                    WHERE u.org_id = :o AND u.status = 'active'
                    GROUP BY u.id, tm.name, osg.kind, osg.break_type, osg.start_reason, osg.started_at, ad.status, ad.net_seconds, ad.break_seconds, ad.target_seconds
                    ORDER BY (osg.kind = 'work') DESC, (osg.kind = 'break') DESC, u.name ASC
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()

        projects = (
            await s.execute(
                text("""
                    SELECT cp.id, cp.name, cp.status, cp.progress_pct, cp.updated_at,
                           cp.github_repo_url, cp.github_owner, cp.github_repo, cp.process_status, cp.last_synced_at,
                           (SELECT count(*) FROM collab_messages cm WHERE cm.project_id = cp.id) AS message_count,
                           (SELECT count(*) FROM collab_milestones ml WHERE ml.project_id = cp.id) AS milestone_total,
                           (SELECT count(*) FROM collab_milestones ml WHERE ml.project_id = cp.id AND ml.status = 'done') AS milestone_done,
                           (SELECT count(*) FROM collab_ideas ci WHERE ci.project_id = cp.id) AS idea_count,
                           (SELECT count(*) FROM project_git_activities ga WHERE ga.project_id = cp.id AND ga.event_type = 'commit') AS commit_count,
                           (SELECT count(*) FROM project_git_activities ga WHERE ga.project_id = cp.id AND ga.event_type = 'push') AS push_count,
                           (SELECT count(*) FROM project_git_activities ga WHERE ga.project_id = cp.id AND ga.event_type = 'pull_request') AS pr_count
                    FROM collab_projects cp
                    WHERE cp.org_id = :o AND cp.status <> 'archived'
                    ORDER BY cp.updated_at DESC
                    LIMIT 6
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()

        task_breakdown_row = (
            await s.execute(
                text("""
                    SELECT
                      count(*) FILTER (WHERE status IN ('draft','assigned')) AS assigned_cnt,
                      count(*) FILTER (WHERE status IN ('in_progress','changes_requested')) AS in_progress_cnt,
                      count(*) FILTER (WHERE status = 'blocked') AS blocked_cnt,
                      count(*) FILTER (WHERE status = 'submitted_for_review') AS in_review_cnt,
                      count(*) FILTER (WHERE status = 'accepted_completed') AS completed_cnt,
                      count(*) FILTER (WHERE due_at < clock_timestamp() AND status NOT IN ('accepted_completed','cancelled')) AS overdue_cnt
                    FROM tasks
                    WHERE org_id = :o AND archived_at IS NULL
                      AND (:allorg OR primary_owner_id = :me OR created_by = :me)
                """),
                {"o": p.user.org_id, "me": p.user.user_id,
                 "allorg": "org_wide" in p.grants.get(("tasks", "view"), frozenset())},
            )
        ).mappings().one()

        recent_events = [] if not allows(p, "audit", "view") else (
            await s.execute(
                text("""
                    SELECT a.id, a.action, a.entity_type, a.entity_id, a.reason, a.after, a.occurred_at,
                           u.name AS actor_name, u.employment_type AS actor_employment_type
                    FROM audit_logs a
                    LEFT JOIN users u ON u.id = a.actor_id
                    WHERE a.org_id = :o
                      AND a.action IN (
                        'attendance.start','attendance.break_start','attendance.break_end','attendance.end',
                        'task.created','task.assigned','task.bulk_assigned','task.reassigned','task.submit','task.accept'
                      )
                    ORDER BY a.occurred_at DESC
                    LIMIT 12
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()

    can_view_all_att = "org_wide" in p.grants.get(("attendance", "view"), frozenset()) or "team" in p.grants.get(("attendance", "view"), frozenset())
    presence = []
    for r in members:
        uid = str(r["id"])
        ctx = UserCtx(uid, p.user.org_id, str(r["department_id"]) if r["department_id"] else None, str(r["team_id"]) if r["team_id"] else None, str(r["manager_id"]) if r["manager_id"] else None)
        if not (uid == p.user.user_id or allows(p, "attendance", "view", ctx) or allows(p, "org", "view", ctx)):
            continue
        can_see_detail = uid == p.user.user_id or allows(p, "attendance", "view", ctx)
        status = "working" if r["open_kind"] == "work" else ("on_break" if r["open_kind"] == "break" else (r["day_status"] or "not_started"))
        presence.append({
            "user_id": uid,
            "name": r["name"],
            "email": r["email"],
            "employment_type": r["employment_type"],
            "role_title": r["role_title"],
            "team_name": r["team_name"],
            "avatar_url": r["avatar_url"],
            "is_admin": bool(r["is_admin"]),
            "status": status,
            "break_type": r["open_break_type"] if can_see_detail else None,
            "break_reason": r["open_break_reason"] if can_see_detail else None,
            "open_started_at": r["open_started_at"].isoformat() if (r["open_started_at"] and can_see_detail) else None,
            "net_seconds": int(r["net_seconds"] or 0) if can_see_detail else 0,
            "target_seconds": int(r["target_seconds"] or 21600),
        })

    return {
        "server_time": now.isoformat(),
        "counts": {
            "working": sum(1 for m in presence if m["status"] == "working"),
            "on_break": sum(1 for m in presence if m["status"] == "on_break"),
            "target_met": sum(1 for m in presence if m["status"] == "target_met"),
            "total_active": len(presence),
        },
        "presence": presence,
        "projects": [dict(pr) for pr in projects],
        "task_breakdown": {
            "assigned": int(task_breakdown_row["assigned_cnt"] or 0),
            "in_progress": int(task_breakdown_row["in_progress_cnt"] or 0),
            "blocked": int(task_breakdown_row["blocked_cnt"] or 0),
            "in_review": int(task_breakdown_row["in_review_cnt"] or 0),
            "completed": int(task_breakdown_row["completed_cnt"] or 0),
            "overdue": int(task_breakdown_row["overdue_cnt"] or 0),
        },
        "recent_events": [
            {
                "id": e["id"],
                "action": e["action"],
                "actor_name": e["actor_name"] or "System",
                "actor_employment_type": e["actor_employment_type"],
                "reason": e["reason"],
                "after": e["after"],
                "occurred_at": e["occurred_at"].isoformat() if e["occurred_at"] else None,
            }
            for e in recent_events
        ],
    }


@router.get("/admin/team-tracker")
async def admin_team_tracker(
    employment_type: str | None = None,
    p=Depends(require_perm("tasks", "view")),
    s: AsyncSession = Depends(get_session),
):
    """Scoped Admin & Manager tracker combining Developer/Intern live attendance, recent 7d hours, git counts, and full task records."""
    async with s.begin():
        people = (
            await s.execute(
                text("""
                    SELECT u.id, u.org_id, u.department_id, u.team_id, u.manager_id,
                           u.name, u.email, u.employment_type, u.role_title, u.avatar_url,
                           u.github_username, u.last_login_at,
                           d.name AS department_name, tm.name AS team_name,
                           coalesce(bool_or(r.is_super_admin), false) AS is_admin,
                           osg.kind AS open_kind, osg.break_type AS open_break_type, osg.start_reason AS open_break_reason,
                           osg.started_at AS open_started_at,
                           ad.status AS today_status, coalesce(ad.net_seconds, 0) AS today_net_seconds,
                           coalesce(ad.break_seconds, 0) AS today_break_seconds, coalesce(ad.target_seconds, 21600) AS today_target_seconds,
                           coalesce((SELECT sum(net_seconds) FROM attendance_days w WHERE w.user_id = u.id AND w.workday >= (now() AT TIME ZONE COALESCE((SELECT ap_.timezone FROM attendance_policies ap_ WHERE ap_.org_id = u.org_id AND ap_.group_key = 'default'), u.timezone, 'UTC'))::date - 6), 0)::int AS week_net_seconds,
                           coalesce((SELECT count(*) FROM attendance_days w WHERE w.user_id = u.id AND w.workday >= (now() AT TIME ZONE COALESCE((SELECT ap_.timezone FROM attendance_policies ap_ WHERE ap_.org_id = u.org_id AND ap_.group_key = 'default'), u.timezone, 'UTC'))::date - 6 AND w.net_seconds > 0), 0)::int AS week_days_worked,
                           coalesce((SELECT count(*) FROM project_git_activities ga WHERE ga.user_id = u.id), 0)::int AS git_events_count
                    FROM users u
                    LEFT JOIN departments d ON d.id = u.department_id
                    LEFT JOIN teams tm ON tm.id = u.team_id
                    LEFT JOIN user_roles ur ON ur.user_id = u.id AND ur.revoked_at IS NULL
                      AND ur.effective_from <= now() AND (ur.effective_to IS NULL OR ur.effective_to > now())
                    LEFT JOIN roles r ON r.id = ur.role_id AND r.status = 'active'
                    LEFT JOIN attendance_segments osg ON osg.user_id = u.id AND osg.ended_at IS NULL
                    LEFT JOIN attendance_days ad ON ad.user_id = u.id AND ad.workday = (now() AT TIME ZONE COALESCE((SELECT ap_.timezone FROM attendance_policies ap_ WHERE ap_.org_id = u.org_id AND ap_.group_key = 'default'), u.timezone, 'UTC'))::date
                    WHERE u.org_id = :o AND u.status = 'active'
                      AND (CAST(:et AS text) IS NULL OR u.employment_type = CAST(:et AS text))
                    GROUP BY u.id, d.name, tm.name, osg.kind, osg.break_type, osg.start_reason, osg.started_at, ad.status, ad.net_seconds, ad.break_seconds, ad.target_seconds
                    ORDER BY (u.employment_type = 'intern') DESC, u.name ASC
                """),
                {"o": p.user.org_id, "et": employment_type},
            )
        ).mappings().all()

        task_rows = (
            await s.execute(
                text("""
                    SELECT t.id, t.title, t.status, t.priority, t.due_at, t.no_deadline_reason, t.created_at,
                           t.primary_owner_id, t.team_queue_id, t.category,
                           (t.due_at < clock_timestamp() AND t.status NOT IN ('accepted_completed','cancelled')) AS overdue,
                           (SELECT count(*) FROM task_acceptance_items ai WHERE ai.task_id=t.id AND ai.is_active=true) AS checklist_total,
                           (SELECT count(*) FROM task_acceptance_items ai WHERE ai.task_id=t.id AND ai.is_active=true AND ai.is_met=true) AS checklist_met
                    FROM tasks t
                    WHERE t.org_id = :o AND t.archived_at IS NULL
                    ORDER BY overdue DESC, t.due_at NULLS LAST, t.created_at DESC
                """),
                {"o": p.user.org_id},
            )
        ).mappings().all()

    tasks_by_owner: dict[str, list[dict]] = {}
    for tk in task_rows:
        if tk["primary_owner_id"]:
            tasks_by_owner.setdefault(str(tk["primary_owner_id"]), []).append({
                "id": str(tk["id"]),
                "title": tk["title"],
                "status": tk["status"],
                "priority": tk["priority"],
                "category": tk["category"],
                "due_at": tk["due_at"].isoformat() if tk["due_at"] else None,
                "no_deadline_reason": tk["no_deadline_reason"],
                "overdue": bool(tk["overdue"]),
                "checklist_total": int(tk["checklist_total"] or 0),
                "checklist_met": int(tk["checklist_met"] or 0),
            })

    out = []
    for r in people:
        uid = str(r["id"])
        ctx = UserCtx(uid, str(r["org_id"]), str(r["department_id"]) if r["department_id"] else None, str(r["team_id"]) if r["team_id"] else None, str(r["manager_id"]) if r["manager_id"] else None)
        if not (uid == p.user.user_id or allows(p, "tasks", "view", ctx) or allows(p, "attendance", "view", ctx)):
            continue
        my_tasks = tasks_by_owner.get(uid, [])
        att_status = "working" if r["open_kind"] == "work" else ("on_break" if r["open_kind"] == "break" else (r["today_status"] or "not_started"))
        out.append({
            "user_id": uid,
            "name": r["name"],
            "email": r["email"],
            "employment_type": r["employment_type"],
            "role_title": r["role_title"],
            "department_name": r["department_name"],
            "team_name": r["team_name"],
            "avatar_url": r["avatar_url"],
            "github_username": r["github_username"],
            "is_admin": bool(r["is_admin"]),
            "attendance": {
                "status": att_status,
                "net_seconds": int(r["today_net_seconds"] or 0),
                "break_seconds": int(r["today_break_seconds"] or 0),
                "target_seconds": int(r["today_target_seconds"] or 21600),
                "break_type": r["open_break_type"],
                "break_reason": r["open_break_reason"],
                "open_started_at": r["open_started_at"].isoformat() if r["open_started_at"] else None,
                "week_net_seconds": int(r["week_net_seconds"] or 0),
                "week_days_worked": int(r["week_days_worked"] or 0),
            },
            "task_counts": {
                "total": len(my_tasks),
                "active": sum(1 for x in my_tasks if x["status"] not in ("accepted_completed", "cancelled")),
                "in_progress": sum(1 for x in my_tasks if x["status"] == "in_progress"),
                "in_review": sum(1 for x in my_tasks if x["status"] == "submitted_for_review"),
                "blocked": sum(1 for x in my_tasks if x["status"] == "blocked"),
                "completed": sum(1 for x in my_tasks if x["status"] == "accepted_completed"),
                "overdue": sum(1 for x in my_tasks if x["overdue"]),
            },
            "tasks": my_tasks,
            "git_events_count": int(r["git_events_count"] or 0),
        })
    return out
