"""Workspace (tenant) settings and the first-run onboarding checklist."""
from __future__ import annotations

import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_principal, get_session, require_admin
from app.domain.rbac import Principal

router = APIRouter(prefix="/workspace", tags=["workspace"])


class SettingsPatch(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=140)
    timezone: str | None = Field(None, max_length=80)
    logo_url: str | None = Field(None, max_length=500)
    brand_color: str | None = Field(None, max_length=9)
    retention_days: int | None = Field(None, ge=30, le=3650)


async def _read(s: AsyncSession, org_id: str) -> dict:
    r = (await s.execute(text("SELECT id,name,timezone,logo_url,brand_color,retention_days,onboarding_dismissed_at,created_at FROM organizations WHERE id=:o"), {"o": org_id})).mappings().one()
    d = dict(r)
    d["id"] = str(d["id"])
    return d


@router.get("/settings")
async def get_settings(p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        return await _read(s, p.user.org_id)


@router.patch("/settings")
async def patch_settings(b: SettingsPatch, p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    fields = b.model_fields_set
    if "timezone" in fields and b.timezone:
        try:
            ZoneInfo(b.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise HTTPException(422, "Unknown IANA timezone.")
    if "brand_color" in fields and b.brand_color and not re.fullmatch(r"#[0-9a-fA-F]{6}", b.brand_color):
        raise HTTPException(422, "brand_color must look like #0f7a4f.")
    if "logo_url" in fields and b.logo_url and not re.match(r"^https://", b.logo_url):
        raise HTTPException(422, "logo_url must be an https:// URL.")
    async with s.begin():
        before = await _read(s, p.user.org_id)
        sets, params = [], {"o": p.user.org_id}
        for col in ("name", "timezone", "logo_url", "brand_color", "retention_days"):
            if col in fields:
                sets.append(f"{col}=:{col}")
                params[col] = getattr(b, col)
        if sets:
            await s.execute(text(f"UPDATE organizations SET {', '.join(sets)} WHERE id=:o"), params)
            after = await _read(s, p.user.org_id)
            await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,before,after) VALUES (:o,:u,'workspace.settings_updated','organization',:eid,CAST(:b AS jsonb),CAST(:a AS jsonb))"),
                            {"o": p.user.org_id, "u": p.user.user_id, "eid": str(p.user.org_id), "b": json.dumps(before, default=str), "a": json.dumps(after, default=str)})
            return after
        return before


@router.get("/onboarding")
async def onboarding(p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    o = p.user.org_id
    async with s.begin():
        repo = (await s.execute(text("SELECT count(*) FROM collab_projects WHERE org_id=:o AND github_owner IS NOT NULL"), {"o": o})).scalar_one()
        team = (await s.execute(text("SELECT (SELECT count(*) FROM users WHERE org_id=:o AND status IN ('active','invited')) + (SELECT count(*) FROM org_invites WHERE org_id=:o)"), {"o": o})).scalar_one()
        tpl = (await s.execute(text("SELECT count(*) FROM role_template_versions v JOIN role_templates t ON t.id=v.template_id WHERE t.org_id=:o AND v.status='published'"), {"o": o})).scalar_one()
        cyc = (await s.execute(text("SELECT count(*) FROM goal_cycles WHERE org_id=:o AND status IN ('published','active','under_review','closed')"), {"o": o})).scalar_one()
        pol = (await s.execute(text("SELECT count(*) FROM attendance_policies WHERE org_id=:o AND (timezone IS NOT NULL OR target_seconds<>21600 OR workdays<>'{1,2,3,4,5}')"), {"o": o})).scalar_one()
        hol = (await s.execute(text("SELECT count(*) FROM calendar_days WHERE org_id=:o"), {"o": o})).scalar_one()
        dismissed = (await s.execute(text("SELECT onboarding_dismissed_at FROM organizations WHERE id=:o"), {"o": o})).scalar()
    items = [
        {"key": "connect_github_or_invite", "title": "Connect GitHub or invite your team", "done": bool(repo) or int(team) > 1, "href": "/people-organization",
         "detail": "Invite developers and interns, or connect a repository from Team Collaboration."},
        {"key": "publish_role_template", "title": "Publish your first role template", "done": bool(tpl), "href": "/role-library", "detail": "Define KRAs and KPIs and publish an immutable version."},
        {"key": "start_cycle", "title": "Start your first performance cycle", "done": bool(cyc), "href": "/performance-cycles", "detail": "Create a cycle, publish and activate it."},
        {"key": "attendance_policy", "title": "Configure attendance policy & holidays", "done": bool(pol) and bool(hol), "href": "/attendance-administration",
         "detail": "Set the net-hours target and workdays, and add organisation holidays."},
    ]
    return {"items": items, "completed": sum(1 for i in items if i["done"]), "total": len(items), "dismissed": dismissed is not None}


@router.post("/onboarding/dismiss")
async def dismiss_onboarding(p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        await s.execute(text("UPDATE organizations SET onboarding_dismissed_at=now() WHERE id=:o"), {"o": p.user.org_id})
    return {"dismissed": True}


# ---- registration passcodes (admin only; hashes / plaintext are never returned) ----
from app.services import passcodes as _pc  # noqa: E402


class PasscodePatch(BaseModel):
    passcode: str | None = Field(None, min_length=3, max_length=64)
    is_active: bool | None = None
    single_use: bool | None = None


@router.get("/passcodes")
async def list_passcodes(p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        await _pc.ensure_role_passcodes(s, p.user.org_id)
        rows = (await s.execute(text("SELECT role_key,is_active,single_use,uses_count,last_used_at,rotated_at FROM role_passcodes WHERE org_id=:o"), {"o": p.user.org_id})).mappings().all()
    order = {k: i for i, k in enumerate(_pc.ROLE_KEYS)}
    return sorted((_pc.public_row(r) for r in rows), key=lambda r: order[r["role_key"]])


@router.patch("/passcodes/{role_key}")
async def patch_passcode(role_key: str, b: PasscodePatch, p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    from app.api.auth import hash_password, verify_password

    if role_key not in _pc.ROLE_KEYS:
        raise HTTPException(404, "Unknown role.")
    async with s.begin():
        await _pc.ensure_role_passcodes(s, p.user.org_id)
        rows = (await s.execute(text("SELECT * FROM role_passcodes WHERE org_id=:o FOR UPDATE"), {"o": p.user.org_id})).mappings().all()
        cur = next(r for r in rows if r["role_key"] == role_key)
        sets, params = [], {"i": cur["id"], "u": p.user.user_id}
        rotated = False
        if b.passcode is not None:
            new = b.passcode.strip()
            if len(new) < 3:
                raise HTTPException(422, "Passcode must be at least 3 characters.")
            for r in rows:
                if r["role_key"] != role_key and verify_password(new, r["passcode_hash"]):
                    raise HTTPException(422, "Passcode must be unique across Admin, Developer, and Intern roles.")
            sets += ["passcode_hash=:h", "rotated_at=now()"]
            params["h"] = hash_password(new)
            rotated = True
        if b.is_active is not None:
            sets.append("is_active=:a")
            params["a"] = b.is_active
        if b.single_use is not None:
            sets.append("single_use=:su")
            params["su"] = b.single_use
        if sets:
            sets.append("updated_by=:u")
            await s.execute(text(f"UPDATE role_passcodes SET {', '.join(sets)} WHERE id=:i"), params)
        row = (await s.execute(text("SELECT role_key,is_active,single_use,uses_count,last_used_at,rotated_at FROM role_passcodes WHERE id=:i"), {"i": cur["id"]})).mappings().one()
        await s.execute(
            text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'workspace.passcode_updated','role_passcode',:k,CAST(:a AS jsonb))"),
            {"o": p.user.org_id, "u": p.user.user_id, "k": role_key,
             "a": json.dumps({"role_key": role_key, "rotated": rotated, "is_active": bool(row["is_active"]), "single_use": bool(row["single_use"])})},
        )
    return _pc.public_row(row)
