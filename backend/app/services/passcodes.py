"""Role registration passcodes: hashed storage, lazy seeding, canonical role mapping, dashboard routes."""
from __future__ import annotations

import os
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

ROLE_KEYS = ("admin", "developer", "intern")
DASHBOARD_ROUTES = {"admin": "/admin-dashboard", "developer": "/developer-dashboard", "intern": "/intern-dashboard"}
ROLE_LABELS = {"admin": "Admin", "developer": "Developer (Team Member)", "intern": "Intern"}
_DEFAULTS = {"admin": ("INITIAL_ADMIN_PASSCODE", "001"), "developer": ("INITIAL_DEVELOPER_PASSCODE", "002"), "intern": ("INITIAL_INTERN_PASSCODE", "003")}

# role_key -> (rbac roles.key, employment_type, role_title)
SIGNUP_MAPPING = {
    "admin": ("super_admin", "employee", "Administrator"),
    "developer": ("developer", "employee", "Developer"),
    "intern": ("intern", "intern", "Intern"),
}


def initial_passcode(role_key: str) -> str:
    env, default = _DEFAULTS[role_key]
    return (os.getenv(env) or default).strip()


def primary_role_from(is_super_admin: bool, role_keys: list[str]) -> str:
    if is_super_admin:
        return "admin"
    if "developer" in role_keys:
        return "developer"
    if "intern" in role_keys:
        return "intern"
    return "developer"


async def primary_role_for_user(s: AsyncSession, user_id: str) -> str:
    rows = (
        await s.execute(
            text("""
                SELECT r.key, r.is_super_admin
                FROM user_roles ur JOIN roles r ON r.id = ur.role_id AND r.status = 'active'
                WHERE ur.user_id = :u AND ur.revoked_at IS NULL
                  AND ur.effective_from <= now() AND (ur.effective_to IS NULL OR ur.effective_to > now())
            """),
            {"u": user_id},
        )
    ).mappings().all()
    return primary_role_from(any(r["is_super_admin"] for r in rows), [r["key"] for r in rows])


async def ensure_role_passcodes(s: AsyncSession, org_id: str) -> None:
    """Insert any missing passcode rows for the org (idempotent). Call inside an open transaction."""
    from app.api.auth import hash_password

    have = {r[0] for r in (await s.execute(text("SELECT role_key FROM role_passcodes WHERE org_id=:o"), {"o": org_id})).all()}
    missing = [k for k in ROLE_KEYS if k not in have]
    if not missing:
        return
    admins = (
        await s.execute(
            text("""
                SELECT count(*) FROM users u
                JOIN user_roles ur ON ur.user_id = u.id AND ur.revoked_at IS NULL
                JOIN roles r ON r.id = ur.role_id AND r.is_super_admin AND r.status = 'active'
                WHERE u.org_id = :o AND u.status = 'active'
            """),
            {"o": org_id},
        )
    ).scalar() or 0
    for key in missing:
        active = True if key != "admin" else admins == 0
        await s.execute(
            text("""INSERT INTO role_passcodes(org_id, role_key, passcode_hash, is_active, single_use)
                    VALUES (:o,:k,:h,:a,:su) ON CONFLICT (org_id, role_key) DO NOTHING"""),
            {"o": org_id, "k": key, "h": hash_password(initial_passcode(key)), "a": active, "su": key == "admin"},
        )


async def ensure_org_roles(s: AsyncSession, org_id: str) -> dict[str, str]:
    """Ensure developer / intern roles + permissions exist for an org; return {role_key: role_id}."""
    perms = {
        "developer": [("tasks", "view", "self"), ("tasks", "create", "self"), ("tasks", "edit", "self"), ("tasks", "view", "assigned"),
                      ("goals", "view", "self"), ("goals", "edit", "self"), ("cycles", "view", "self"),
                      ("attendance", "view", "self"), ("attendance", "create", "self"), ("attendance", "edit", "self"),
                      ("reports", "view", "self"), ("reports", "export", "self")],
        "intern": [("tasks", "view", "self"), ("tasks", "edit", "self"), ("tasks", "view", "assigned"),
                   ("goals", "view", "self"), ("goals", "edit", "self"), ("cycles", "view", "self"),
                   ("attendance", "view", "self"), ("attendance", "create", "self"), ("attendance", "edit", "self"),
                   ("reports", "view", "self")],
    }
    names = {"developer": ("Developer", "Developer (team member)"), "intern": ("Intern", "Intern")}
    out: dict[str, str] = {}
    for key, plist in perms.items():
        rid = (await s.execute(text("SELECT id FROM roles WHERE org_id=:o AND key=:k AND status='active' ORDER BY version DESC LIMIT 1"), {"o": org_id, "k": key})).scalar()
        if not rid:
            rid = (
                await s.execute(
                    text("INSERT INTO roles(org_id,key,name,description,is_system,is_super_admin) VALUES (:o,:k,:n,:d,true,false) RETURNING id"),
                    {"o": org_id, "k": key, "n": names[key][0], "d": names[key][1]},
                )
            ).scalar_one()
            for m, a, sc in plist:
                await s.execute(text("INSERT INTO role_permissions(role_id,module,action,scope) VALUES (:r,:m,:a,:s) ON CONFLICT DO NOTHING"), {"r": rid, "m": m, "a": a, "s": sc})
        out[key] = str(rid)
    return out


def public_row(r: Any) -> dict[str, Any]:
    return {
        "role_key": r["role_key"],
        "is_active": bool(r["is_active"]),
        "single_use": bool(r["single_use"]),
        "uses_count": int(r["uses_count"] or 0),
        "last_used_at": r["last_used_at"].isoformat() if r["last_used_at"] else None,
        "rotated_at": r["rotated_at"].isoformat() if r["rotated_at"] else None,
    }
