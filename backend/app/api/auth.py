"""Authentication endpoints: Email/Password Login, Self-Service Signup, Google OAuth, and Local Dev Auth.

Production RS256 JWT verification in deps.py remains unchanged. Password hashes use stdlib scrypt
and are stored strictly in PostgreSQL. Local quick-login helpers remain strictly gated on QEVN_ENV=local
and QEVN_LOCAL_DEV_AUTH=true.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import hmac
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_principal, get_session, require_admin
from app.config import app_base_url, is_production
from app.domain.rbac import Principal
from app.services import billing as billing_svc
from app.services import mailer
from app.services.attendance_service import ensure_login_auto_start
from app.services import passcodes as pc

router = APIRouter(prefix="/auth", tags=["auth"])


def local_dev_auth_enabled() -> bool:
    if os.getenv("QEVN_ENV", "production").strip().lower() != "local":
        return False
    if os.getenv("QEVN_LOCAL_DEV_AUTH", "false").strip().lower() != "true":
        return False
    key_path = os.getenv("LOCAL_JWT_PRIVATE_KEY_PATH", "").strip()
    return bool(key_path and os.path.isfile(key_path))


def _load_signing_private_key() -> str:
    from app.services.jwks import signing_private_key
    env_key = signing_private_key()
    if env_key:
        return env_key
    path_vars = ("JWT_SIGNING_PRIVATE_KEY_PATH",) if is_production() else ("JWT_SIGNING_PRIVATE_KEY_PATH", "LOCAL_JWT_PRIVATE_KEY_PATH")
    for path_var in path_vars:
        p = os.getenv(path_var, "").strip()
        if p and os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as fh:
                return fh.read()
    raise HTTPException(503, "JWT signing key is not configured on this server.")


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    n, r, p = 16384, 8, 1
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    if not stored_hash or not stored_hash.startswith("scrypt$"):
        return False
    try:
        _, n_s, r_s, p_s, salt_b64, digest_b64 = stored_hash.split("$", 5)
        salt = base64.b64decode(salt_b64.encode())
        expected = base64.b64decode(digest_b64.encode())
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def issue_user_token(auth_subject: str, *, ttl_seconds: int = 86400) -> str:
    private_key = _load_signing_private_key()
    now = datetime.now(timezone.utc)
    claims = {
        "sub": auth_subject,
        "iss": os.getenv("JWT_ISSUER", "qevn-idp"),
        "aud": os.getenv("JWT_AUDIENCE", "qevn"),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl_seconds)).timestamp()),
    }
    from app.services.jwks import kid_for_public_pem, public_pem_from_private
    try:
        kid = kid_for_public_pem(public_pem_from_private(private_key))
        return jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": kid})
    except Exception:
        raise HTTPException(503, "JWT_PRIVATE_KEY is invalid or malformed. Check PEM formatting in your environment variables.") from None


async def _safe_login_auto_start(s: AsyncSession, *, user_id: str, device_id: str) -> None:
    """Best-effort attendance timer start on login; never blocks authentication with HTTP 500."""
    try:
        await ensure_login_auto_start(s, user_id=user_id, device_id=device_id)
    except Exception:
        return


def google_oauth_credentials() -> tuple[str, str]:
    cid = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    csec = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    return cid, csec


class LocalLoginBody(BaseModel):
    user_id: str | None = None
    email: str | None = None
    device_id: str | None = None
    remember_me: bool = False


class SignupBody(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=200)
    password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)
    passcode: str = Field(min_length=1, max_length=64)
    timezone: str = Field("Asia/Kolkata", max_length=80)
    org_id: str | None = None
    device_id: str | None = None
    remember_me: bool = False


class PasswordLoginBody(BaseModel):
    email: str | None = Field(None, max_length=200)
    password: str = Field(min_length=1, max_length=128)
    org_id: str | None = None
    device_id: str | None = None
    remember_me: bool = False


class GoogleExchangeBody(BaseModel):
    code: str
    redirect_uri: str
    passcode: str | None = Field(default=None, max_length=64)
    device_id: str | None = None
    remember_me: bool = False


class GoogleAuthBody(BaseModel):
    credential: str | None = None
    passcode: str | None = Field(default=None, max_length=64)
    dev_google: bool = False
    email: str | None = None
    name: str | None = None
    avatar_url: str | None = None
    device_id: str | None = None
    remember_me: bool = False


REMEMBER_TTL_SECONDS = 30 * 86400
DEFAULT_TTL_SECONDS = 86400


def _session_ttl(remember_me: bool, *, default_ttl: int = DEFAULT_TTL_SECONDS) -> int:
    return REMEMBER_TTL_SECONDS if remember_me else default_ttl


async def _user_session_view(s: AsyncSession, user_id: str) -> dict[str, Any]:
    async with s.begin():
        r = (
            await s.execute(
                text("""
                    SELECT id, name, email, org_id, avatar_url, auth_provider, github_username,
                           github_avatar_url, onboarding_completed, preferences
                    FROM users WHERE id = :u
                """),
                {"u": user_id},
            )
        ).mappings().first()
        primary_role = await pc.primary_role_for_user(s, user_id) if r else "developer"
    if not r:
        return {"id": str(user_id)}
    return {
        "primary_role": primary_role,
        "dashboard_route": pc.DASHBOARD_ROUTES[primary_role],
        "id": str(r["id"]),
        "name": r["name"],
        "email": r["email"],
        "org_id": str(r["org_id"]),
        "avatar_url": r["avatar_url"] or r["github_avatar_url"],
        "auth_provider": r["auth_provider"],
        "github_username": r["github_username"],
        "onboarding_completed": bool(r["onboarding_completed"]),
        "last_route": (r["preferences"] or {}).get("last_route") if isinstance(r["preferences"], dict) else None,
    }


async def _ensure_default_org_roles(s: AsyncSession, org_id: str, *, is_new_org: bool = False) -> tuple[str, str]:
    """Ensure Employee and Super Admin roles exist with standard permissions; return (employee_role_id, admin_role_id)."""
    emp_id = (await s.execute(text("SELECT id FROM roles WHERE org_id=:o AND key='employee' LIMIT 1"), {"o": org_id})).scalar()
    if not emp_id:
        emp_id = (
            await s.execute(
                text("INSERT INTO roles(org_id, key, name, description, is_super_admin) VALUES (:o, 'employee', 'Employee', 'Standard individual contributor', false) RETURNING id"),
                {"o": org_id},
            )
        ).scalar_one()
        for mod, act, scp in [
            ("tasks", "view", "self"), ("tasks", "create", "self"), ("tasks", "edit", "self"),
            ("goals", "view", "self"), ("goals", "edit", "self"),
            ("cycles", "view", "self"),
            ("attendance", "view", "self"), ("attendance", "create", "self"), ("attendance", "edit", "self"),
            ("reports", "view", "self"), ("reports", "export", "self"),
        ]:
            await s.execute(
                text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,:s) ON CONFLICT DO NOTHING"),
                {"r": emp_id, "m": mod, "a": act, "s": scp},
            )

    adm_id = (await s.execute(text("SELECT id FROM roles WHERE org_id=:o AND is_super_admin=true LIMIT 1"), {"o": org_id})).scalar()
    if not adm_id:
        adm_id = (
            await s.execute(
                text("INSERT INTO roles(org_id, key, name, description, is_super_admin) VALUES (:o, 'super_admin', 'Super Admin', 'Full workspace administration', true) RETURNING id"),
                {"o": org_id},
            )
        ).scalar_one()
        for mod in ("org", "roles", "cycles", "goals", "tasks", "attendance", "reports", "audit"):
            for act in ("view", "create", "edit", "delete", "assign", "approve", "export"):
                await s.execute(
                    text("INSERT INTO role_permissions(role_id, module, action, scope) VALUES (:r,:m,:a,'org_wide') ON CONFLICT DO NOTHING"),
                    {"r": adm_id, "m": mod, "a": act},
                )

    await pc.ensure_org_roles(s, org_id)
    await pc.ensure_role_passcodes(s, org_id)
    if is_new_org:
        await s.execute(
            text("INSERT INTO attendance_policies(org_id, group_key, timezone, auto_start) VALUES (:o, 'default', 'Asia/Kolkata', true) ON CONFLICT DO NOTHING"),
            {"o": org_id},
        )
    return str(emp_id), str(adm_id)


async def _pick_default_org(s: AsyncSession, preferred_org_id: str | None = None) -> dict[str, Any]:
    if preferred_org_id:
        org = (await s.execute(text("SELECT id, name FROM organizations WHERE id = :o AND status = 'active'"), {"o": preferred_org_id})).mappings().first()
        if not org:
            raise HTTPException(404, "Selected organization was not found.")
        return dict(org)
    org = (
        await s.execute(
            text("SELECT id, name FROM organizations WHERE status = 'active' ORDER BY (name = 'QEVN Local') DESC, created_at ASC LIMIT 1")
        )
    ).mappings().first()
    if org:
        return dict(org)
    created = (
        await s.execute(
            text("INSERT INTO organizations(name, timezone) VALUES ('QEVN Workspace', 'Asia/Kolkata') RETURNING id, name")
        )
    ).mappings().one()
    return dict(created)


@router.get("/organizations")
async def list_auth_organizations(s: AsyncSession = Depends(get_session)):
    if is_production():
        return []          # tenant names are private in a multi-tenant deployment; joining is by invitation only
    async with s.begin():
        rows = (
            await s.execute(
                text("SELECT id, name FROM organizations WHERE status = 'active' ORDER BY (name = 'QEVN Local') DESC, created_at ASC")
            )
        ).mappings().all()
    return [{"id": str(r["id"]), "name": r["name"]} for r in rows]


@router.get("/local-accounts")
async def local_accounts(s: AsyncSession = Depends(get_session)):
    """Quick Demo Accounts list. 404 everywhere except QEVN_ENV=local with QEVN_LOCAL_DEV_AUTH=true."""
    if not local_dev_auth_enabled():
        raise HTTPException(404, "Not found.")
    return (await local_config(s))["users"]


@router.get("/oauth/config")
async def oauth_public_config():
    """Public OAuth & OTP delivery capabilities (never exposes secrets)."""
    cid, csec = google_oauth_credentials()
    gh_id, gh_sec = _gh_login_credentials()
    mail_prov = mailer.provider()
    return {
        "google_oauth_enabled": bool(cid and csec),
        "google_client_id": cid or None,
        "github_oauth_enabled": bool(gh_id and gh_sec),
        "github_client_id": gh_id or None,
        "local_dev_auth": local_dev_auth_enabled(),
        "mail_provider": mail_prov,
        "smtp_configured": mail_prov in ("smtp", "resend", "postmark"),
        "production": is_production(),
    }


@router.get("/local-config")
async def local_config(s: AsyncSession = Depends(get_session)):
    cid, csec = google_oauth_credentials()
    gh_id, gh_sec = _gh_login_credentials()
    google_ready = bool(cid and csec)
    gh_ready = bool(gh_id and gh_sec)
    mail_prov = mailer.provider()
    smtp_ready = mail_prov in ("smtp", "resend", "postmark")
    if not local_dev_auth_enabled():
        return {
            "local_dev_auth": False,
            "google_oauth_enabled": google_ready,
            "github_oauth_enabled": gh_ready,
            "mail_provider": mail_prov,
            "smtp_configured": smtp_ready,
            "production": is_production(),
            "users": [],
        }
    async with s.begin():
        rows = (await s.execute(text("""
            SELECT u.id, u.name, u.email, u.role_title, u.employment_type, u.avatar_url, u.auth_provider,
                   coalesce(array_agg(DISTINCT r.name) FILTER (WHERE r.id IS NOT NULL), '{}') AS roles
            FROM users u
            LEFT JOIN user_roles ur ON ur.user_id = u.id AND ur.revoked_at IS NULL
              AND ur.effective_from <= now() AND (ur.effective_to IS NULL OR ur.effective_to > now())
            LEFT JOIN roles r ON r.id = ur.role_id AND r.status = 'active'
            WHERE u.status = 'active'
            GROUP BY u.id
            ORDER BY (u.email = 'admin@qevn.local') DESC, u.created_at ASC
        """))).mappings().all()
    return {
        "local_dev_auth": True,
        "google_oauth_enabled": google_ready,
        "github_oauth_enabled": gh_ready,
        "mail_provider": mail_prov,
        "smtp_configured": smtp_ready,
        "production": False,
        "users": [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "email": r["email"],
                "role_title": r["role_title"],
                "employment_type": r["employment_type"],
                "avatar_url": r["avatar_url"],
                "auth_provider": r["auth_provider"],
                "roles": list(r["roles"] or []),
            }
            for r in rows
        ],
    }


@router.post("/local-login")
async def local_login(b: LocalLoginBody, s: AsyncSession = Depends(get_session)):
    if not local_dev_auth_enabled():
        raise HTTPException(404, "Local development authentication is disabled.")
    async with s.begin():
        if b.user_id:
            u = (await s.execute(text("SELECT id, auth_subject, email, name, status FROM users WHERE id = :id"), {"id": b.user_id})).mappings().first()
        elif b.email:
            u = (await s.execute(text("SELECT id, auth_subject, email, name, status FROM users WHERE lower(email) = lower(:e)"), {"e": b.email})).mappings().first()
        else:
            u = (await s.execute(text("""
                SELECT u.id, u.auth_subject, u.email, u.name, u.status
                FROM users u
                LEFT JOIN user_roles ur ON ur.user_id = u.id AND ur.revoked_at IS NULL
                LEFT JOIN roles r ON r.id = ur.role_id AND r.is_super_admin = true AND r.status = 'active'
                WHERE u.status = 'active'
                ORDER BY (r.id IS NOT NULL) DESC, u.created_at ASC
                LIMIT 1
            """))).mappings().first()
        if not u:
            raise HTTPException(404, "No matching user found for local sign-in.")
        if u["status"] != "active":
            raise HTTPException(403, f"Account is {u['status']} and cannot sign in.")
        await s.execute(text("UPDATE users SET last_login_at = clock_timestamp() WHERE id = :u"), {"u": u["id"]})

    await _safe_login_auto_start(s, user_id=str(u["id"]), device_id=(b.device_id or "qevn-web"))
    ttl = _session_ttl(b.remember_me, default_ttl=3600)
    token = issue_user_token(u["auth_subject"], ttl_seconds=ttl)
    return {"token": token, "expires_in": ttl, "user": await _user_session_view(s, str(u["id"]))}


_SIGNUP_FAIL_LIMIT = 5
_SIGNUP_FAIL_WINDOW = 15 * 60


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


async def _signup_failures(keys: list[str]) -> int:
    """Highest recent failed-passcode count across keys. Fails open when Redis is unavailable."""
    import time
    from app.middleware import _redis_client
    try:
        r = await _redis_client()
        now = time.time()
        counts = []
        for k in keys:
            await r.zremrangebyscore(k, 0, now - _SIGNUP_FAIL_WINDOW)
            counts.append(await r.zcard(k))
        return max(counts or [0])
    except Exception:
        return 0


async def _signup_record_failure(keys: list[str]) -> None:
    import time
    from app.middleware import _redis_client
    try:
        r = await _redis_client()
        now = time.time()
        for k in keys:
            await r.zadd(k, {f"{now}:{uuid.uuid4().hex[:8]}": now})
            await r.expire(k, _SIGNUP_FAIL_WINDOW + 1)
    except Exception:
        pass


@router.post("/signup", status_code=201)
async def signup(b: SignupBody, request: Request, s: AsyncSession = Depends(get_session)):
    """Passcode-based signup. The registration passcode — never the client — decides the role."""
    email_norm = b.email.strip().lower()
    if "@" not in email_norm or "." not in email_norm.split("@", 1)[-1]:
        raise HTTPException(422, "Please provide a valid work email address.")
    if b.password != b.confirm_password:
        raise HTTPException(422, "Passwords do not match.")
    fail_keys = [f"rl:signup_fail:ip:{_client_ip(request)}", f"rl:signup_fail:email:{email_norm}"]
    if await _signup_failures(fail_keys) >= _SIGNUP_FAIL_LIMIT:
        raise HTTPException(429, "Too many invalid passcode attempts. Try again later.")

    pw_hash = hash_password(b.password)
    auth_sub = f"email:{uuid.uuid4()}"
    entered = b.passcode.strip()
    bad_passcode = False

    async with s.begin():
        org_row = await _pick_default_org(s, b.org_id)
        org_id = str(org_row["id"])
        _emp_role_id, admin_role_id = await _ensure_default_org_roles(s, org_id)
        role_ids = await pc.ensure_org_roles(s, org_id)
        await pc.ensure_role_passcodes(s, org_id)

        existing = (await s.execute(text("SELECT id FROM users WHERE org_id=:o AND lower(email)=:e"), {"o": org_id, "e": email_norm})).scalar()
        if existing:
            raise HTTPException(409, "An account with this email already exists. Please sign in instead.")

        rows = (
            await s.execute(text("SELECT * FROM role_passcodes WHERE org_id=:o AND is_active=true FOR UPDATE"), {"o": org_id})
        ).mappings().all()
        matched = None
        for row in rows:                       # verify every active row: no early exit
            if verify_password(entered, row["passcode_hash"]) and matched is None:
                matched = row
        if matched is None:
            bad_passcode = True
        else:
            await billing_svc.enforce_seats(s, org_id, 1)
            role_key = matched["role_key"]
            rbac_key, employment_type, role_title = pc.SIGNUP_MAPPING[role_key]
            role_id = admin_role_id if role_key == "admin" else role_ids[role_key]
            user_row = (
                await s.execute(
                    text("""
                        INSERT INTO users(org_id, auth_subject, email, name, employment_type, role_title,
                                          timezone, status, password_hash, auth_provider, last_login_at, onboarding_completed)
                        VALUES (:o, :sub, :em, :nm, :et, :rt, :tz, 'active', :ph, 'email', clock_timestamp(), true)
                        RETURNING id, name, email
                    """),
                    {"o": org_id, "sub": auth_sub, "em": email_norm, "nm": b.name.strip(), "et": employment_type,
                     "rt": role_title, "tz": b.timezone or "Asia/Kolkata", "ph": pw_hash},
                )
            ).mappings().one()
            await s.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r) ON CONFLICT DO NOTHING"), {"u": user_row["id"], "r": role_id})
            await s.execute(
                text("""UPDATE role_passcodes SET uses_count = uses_count + 1, last_used_at = clock_timestamp(),
                        is_active = CASE WHEN single_use THEN false ELSE is_active END WHERE id = :i"""),
                {"i": matched["id"]},
            )
            await s.execute(
                text("INSERT INTO audit_logs(org_id, actor_id, action, entity_type, entity_id, after) VALUES (:o,:u,'auth.signup','user',:us,CAST(:a AS jsonb))"),
                {"o": org_id, "u": user_row["id"], "us": str(user_row["id"]),
                 "a": json.dumps({"email": email_norm, "role_key": role_key, "org_name": org_row["name"]})},
            )

    if bad_passcode:
        await _signup_record_failure(fail_keys)
        raise HTTPException(403, "Invalid or inactive registration passcode. Contact your workspace administrator.")

    await _send_verification(s, str(user_row["id"]), org_id, user_row["email"], user_row["name"])
    await _safe_login_auto_start(s, user_id=str(user_row["id"]), device_id=(b.device_id or "qevn-web"))
    ttl = _session_ttl(b.remember_me)
    token = issue_user_token(auth_sub, ttl_seconds=ttl)
    view = await _user_session_view(s, str(user_row["id"]))
    view["org_name"] = org_row["name"]
    return {
        "token": token,
        "expires_in": ttl,
        "user": view,
        "detected_role": role_key,
        "detected_role_label": pc.ROLE_LABELS[role_key],
        "dashboard_route": pc.DASHBOARD_ROUTES[role_key],
    }


@router.post("/login")
async def password_login(b: PasswordLoginBody, s: AsyncSession = Depends(get_session)):
    """Authenticate an active user via email + scrypt-verified password. No passcode, no password-only shortcut."""
    email_norm = (b.email or "").strip().lower()
    if not email_norm:
        raise HTTPException(422, "Enter your work email address.")

    async with s.begin():
        rows = (
            await s.execute(
                text("""
                    SELECT id, org_id, auth_subject, email, name, status, password_hash, auth_provider
                    FROM users
                    WHERE lower(email) = :e
                      AND (CAST(:o AS uuid) IS NULL OR org_id = CAST(:o AS uuid))
                    ORDER BY created_at ASC
                """),
                {"e": email_norm, "o": b.org_id},
            )
        ).mappings().all()

        if not rows:
            raise HTTPException(401, "Invalid email or password.")

        matched = None
        for r in rows:
            if verify_password(b.password, r["password_hash"]):
                matched = r
                break

        if not matched:
            if all(r["password_hash"] is None for r in rows):
                raise HTTPException(401, "This account has no password set yet. Sign in with Google or set a password after connecting.")
            raise HTTPException(401, "Invalid email or password.")

        if matched["status"] != "active":
            raise HTTPException(403, f"Account is {matched['status']}. Contact an administrator.")

        await s.execute(text("UPDATE users SET last_login_at = clock_timestamp() WHERE id = :u"), {"u": matched["id"]})
        await s.execute(
            text("INSERT INTO audit_logs(org_id, actor_id, action, entity_type, entity_id, after) VALUES (:o, :u, 'auth.login', 'user', :us, CAST(:a AS jsonb))"),
            {"o": matched["org_id"], "u": matched["id"], "us": str(matched["id"]), "a": json.dumps({"method": "password"})},
        )

    await _safe_login_auto_start(s, user_id=str(matched["id"]), device_id=(b.device_id or "qevn-web"))
    ttl = _session_ttl(b.remember_me)
    token = issue_user_token(matched["auth_subject"], ttl_seconds=ttl)
    return {
        "token": token,
        "expires_in": ttl,
        "user": await _user_session_view(s, str(matched["id"])),
    }


@router.get("/google/config")
async def google_auth_config():
    cid, csec = google_oauth_credentials()
    return {
        "google_oauth_enabled": bool(cid and csec),
        "client_id": cid or None,
        "local_dev_auth": local_dev_auth_enabled(),
    }


async def _claim_passcode(s: AsyncSession, org_id: str, entered: str | None, *, ip: str, email: str) -> dict[str, Any]:
    """Role detection for NEW Google / GitHub / OTP accounts joining the shared workspace.

    Same rules as POST /auth/signup: the registration passcode, never the client, decides the role; single-use
    codes lock in the same transaction; failed attempts are rate-limited per IP and per email. Must be called
    inside an open transaction (it locks the passcode rows)."""
    entered = (entered or "").strip()
    if not entered:
        raise HTTPException(403, {"code": "PASSCODE_REQUIRED", "message": "Enter your workspace registration passcode to finish creating your account."})
    fail_keys = [f"rl:signup_fail:ip:{ip}", f"rl:signup_fail:email:{email}"]
    if await _signup_failures(fail_keys) >= _SIGNUP_FAIL_LIMIT:
        raise HTTPException(429, "Too many invalid passcode attempts. Try again later.")
    _emp_role_id, admin_role_id = await _ensure_default_org_roles(s, org_id)
    role_ids = await pc.ensure_org_roles(s, org_id)
    await pc.ensure_role_passcodes(s, org_id)
    rows = (await s.execute(text("SELECT * FROM role_passcodes WHERE org_id=:o AND is_active=true FOR UPDATE"), {"o": org_id})).mappings().all()
    matched = None
    for row in rows:                           # verify every active row: no early exit
        if verify_password(entered, row["passcode_hash"]) and matched is None:
            matched = row
    if matched is None:
        await _signup_record_failure(fail_keys)
        raise HTTPException(403, "Invalid or inactive registration passcode. Contact your workspace administrator.")
    role_key = matched["role_key"]
    _rbac_key, employment_type, role_title = pc.SIGNUP_MAPPING[role_key]
    await s.execute(
        text("""UPDATE role_passcodes SET uses_count = uses_count + 1, last_used_at = clock_timestamp(),
                is_active = CASE WHEN single_use THEN false ELSE is_active END WHERE id = :i"""),
        {"i": matched["id"]},
    )
    return {"role_key": role_key, "role_id": admin_role_id if role_key == "admin" else role_ids[role_key],
            "employment_type": employment_type, "role_title": role_title}


async def _upsert_google_user(
    s: AsyncSession,
    *,
    google_sub: str,
    email: str,
    name: str,
    avatar_url: str | None,
    provider: str = "google",
    passcode: str | None = None,
    ip: str = "unknown",
) -> dict[str, Any]:
    email_norm = email.strip().lower()
    async with s.begin():
        existing = (
            await s.execute(
                text("""
                    SELECT id, org_id, auth_subject, email, name, status, auth_provider
                    FROM users
                    WHERE google_sub = :gs OR lower(email) = :em
                    ORDER BY (google_sub = :gs) DESC, created_at ASC
                    LIMIT 1
                """),
                {"gs": google_sub, "em": email_norm},
            )
        ).mappings().first()

        if existing:
            if existing["status"] == "deactivated" or existing["status"] == "archived":
                raise HTTPException(403, f"Account is {existing['status']}. Contact an administrator.")
            updated = (
                await s.execute(
                    text("""
                        UPDATE users
                        SET google_sub = COALESCE(google_sub, :gs),
                            avatar_url = COALESCE(:av, avatar_url),
                            status = 'active',
                            last_login_at = clock_timestamp()
                        WHERE id = :u
                        RETURNING id, org_id, auth_subject, email, name, avatar_url
                    """),
                    {"gs": google_sub, "av": avatar_url, "u": existing["id"]},
                )
            ).mappings().one()
            await s.execute(
                text("INSERT INTO audit_logs(org_id, actor_id, action, entity_type, entity_id, after) VALUES (:o, :u, 'auth.google_login', 'user', :us, CAST(:a AS jsonb))"),
                {"o": updated["org_id"], "u": updated["id"], "us": str(updated["id"]), "a": json.dumps({"email": email_norm})},
            )
            return dict(updated)

        invite = None
        claimed = None
        if is_production():
            invite = (await s.execute(text("SELECT * FROM org_invites WHERE lower(email)=:e AND status='pending' AND expires_at>now() ORDER BY created_at LIMIT 1"), {"e": email_norm})).mappings().first()
        if is_production() and not invite:
            org_row = (await s.execute(text("INSERT INTO organizations(name, timezone) VALUES (:n,'Asia/Kolkata') RETURNING id, name"),
                                       {"n": f"{(name.strip() or email_norm.split('@')[0])}'s workspace"[:140]})).mappings().one()
            org_id = str(org_row["id"])
            _, emp_role_id = await _ensure_default_org_roles(s, org_id, is_new_org=True)   # creator becomes workspace admin
            await billing_svc.ensure_subscription(s, org_id)
        elif invite:
            org_id = str(invite["org_id"])
            emp_role_id = str(invite["role_id"]) if invite["role_id"] else (await _ensure_default_org_roles(s, org_id))[0]
        else:
            org_row = await _pick_default_org(s)
            org_id = str(org_row["id"])
            claimed = await _claim_passcode(s, org_id, passcode, ip=ip, email=email_norm)   # no passcode, no account
            emp_role_id = claimed["role_id"]
        auth_sub = f"{provider}:{google_sub}"
        created = (
            await s.execute(
                text("""
                    INSERT INTO users(
                        org_id, auth_subject, email, name, employment_type, role_title,
                        timezone, status, auth_provider, google_sub, avatar_url, last_login_at
                    )
                    VALUES (:o, :sub, :em, :nm, :et, :rt, 'Asia/Kolkata', 'active', :prov, :gs, :av, clock_timestamp())
                    RETURNING id, org_id, auth_subject, email, name, avatar_url
                """),
                {"o": org_id, "sub": auth_sub, "em": email_norm, "nm": name.strip() or email_norm.split("@")[0], "gs": google_sub, "av": avatar_url, "prov": provider,
                 "et": claimed["employment_type"] if claimed else "employee", "rt": claimed["role_title"] if claimed else "Team Member"},
            )
        ).mappings().one()
        await s.execute(
            text("INSERT INTO user_roles(user_id, role_id) VALUES (:u, :r) ON CONFLICT DO NOTHING"),
            {"u": created["id"], "r": emp_role_id},
        )
        if invite:
            await s.execute(text("UPDATE org_invites SET status='accepted', accepted_at=now(), accepted_user_id=:u WHERE id=:i"), {"u": created["id"], "i": invite["id"]})
        await s.execute(
            text("INSERT INTO audit_logs(org_id, actor_id, action, entity_type, entity_id, after) VALUES (:o, :u, 'auth.google_signup', 'user', :us, CAST(:a AS jsonb))"),
            {"o": org_id, "u": created["id"], "us": str(created["id"]), "a": json.dumps({"email": email_norm, "google_sub": google_sub, **({"role_key": claimed["role_key"]} if claimed else {})})},
        )
        return dict(created)


@router.post("/google/exchange")
async def google_code_exchange(b: GoogleExchangeBody, request: Request, s: AsyncSession = Depends(get_session)):
    """Exchange Google OAuth 2.0 authorization code for profile, persist in PostgreSQL, and mint RS256 token."""
    cid, csec = google_oauth_credentials()
    if not cid or not csec:
        raise HTTPException(503, "Google OAuth client credentials are not configured on the server.")

    form = urllib.parse.urlencode({
        "code": b.code,
        "client_id": cid,
        "client_secret": csec,
        "redirect_uri": b.redirect_uri,
        "grant_type": "authorization_code",
    }).encode("utf-8")

    try:
        req = urllib.request.Request("https://oauth2.googleapis.com/token", data=form, method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            tok_data = json.loads(resp.read().decode("utf-8"))
        access_token = tok_data.get("access_token")
        if not access_token:
            raise HTTPException(401, "Google did not return an access token.")

        u_req = urllib.request.Request(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        with urllib.request.urlopen(u_req, timeout=10) as u_resp:
            info = json.loads(u_resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise HTTPException(401, f"Google authentication verification failed ({exc.code}).")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502, "Unable to reach Google OAuth endpoints.")

    if not info.get("email") or info.get("email_verified") is False:
        raise HTTPException(401, "Google account email must be verified.")

    user = await _upsert_google_user(
        s,
        google_sub=str(info["sub"]),
        email=str(info["email"]),
        name=str(info.get("name") or info["email"]),
        avatar_url=info.get("picture"),
        passcode=b.passcode, ip=_client_ip(request),
    )
    await _safe_login_auto_start(s, user_id=str(user["id"]), device_id=(b.device_id or "qevn-web"))
    ttl = _session_ttl(b.remember_me)
    token = issue_user_token(user["auth_subject"], ttl_seconds=ttl)
    return {
        "token": token,
        "expires_in": ttl,
        "user": await _user_session_view(s, str(user["id"])),
    }


@router.post("/google")
async def google_token_or_sandbox(b: GoogleAuthBody, request: Request, s: AsyncSession = Depends(get_session)):
    """Verify Google ID token via Google tokeninfo, OR run explicit local-dev Google sandbox when unconfigured."""
    cid, csec = google_oauth_credentials()
    if b.credential:
        if not cid:
            raise HTTPException(503, "GOOGLE_CLIENT_ID is not configured.")
        url = "https://oauth2.googleapis.com/tokeninfo?" + urllib.parse.urlencode({"id_token": b.credential})
        try:
            with urllib.request.urlopen(urllib.request.Request(url), timeout=10) as resp:
                info = json.loads(resp.read().decode("utf-8"))
        except Exception:
            raise HTTPException(401, "Invalid Google ID token.")
        if info.get("aud") != cid or str(info.get("email_verified")).lower() != "true":
            raise HTTPException(401, "Google token audience or verified email mismatch.")
        user = await _upsert_google_user(
            s,
            google_sub=str(info["sub"]),
            email=str(info["email"]),
            name=str(info.get("name") or info["email"]),
            avatar_url=info.get("picture"),
            passcode=b.passcode, ip=_client_ip(request),
        )
    elif b.dev_google:
        if not local_dev_auth_enabled():
            raise HTTPException(403, "Local Google sandbox is disabled outside local development mode.")
        if cid and csec:
            raise HTTPException(400, "Real Google OAuth is configured; use Google sign-in redirect instead.")
        if not b.email or "@" not in b.email:
            raise HTTPException(422, "Valid email is required.")
        email_norm = b.email.strip().lower()
        sub = "dev-google-" + hashlib.sha256(email_norm.encode("utf-8")).hexdigest()[:20]
        user = await _upsert_google_user(
            s,
            google_sub=sub,
            email=email_norm,
            name=(b.name or email_norm.split("@")[0]).strip(),
            avatar_url=b.avatar_url,
            passcode=b.passcode, ip=_client_ip(request),
        )
    else:
        raise HTTPException(422, "Provide Google credential or enable dev_google in local mode.")

    await _safe_login_auto_start(s, user_id=str(user["id"]), device_id=(b.device_id or "qevn-web"))
    ttl = _session_ttl(b.remember_me)
    token = issue_user_token(user["auth_subject"], ttl_seconds=ttl)
    return {
        "token": token,
        "expires_in": ttl,
        "user": await _user_session_view(s, str(user["id"])),
    }



# ═════════════════════════ GitHub sign-in (OAuth 2.0 authorization code) ═════════════════════════
class GithubExchangeBody(BaseModel):
    code: str = Field(min_length=4, max_length=400)
    redirect_uri: str
    passcode: str | None = Field(default=None, max_length=64)
    device_id: str | None = None
    remember_me: bool = False


def _gh_login_credentials() -> tuple[str, str]:
    return os.getenv("GITHUB_CLIENT_ID", "").strip(), os.getenv("GITHUB_CLIENT_SECRET", "").strip()


def _http_json(url: str, *, data: bytes | None = None, headers: dict[str, str] | None = None, timeout: int = 10) -> Any:
    req = urllib.request.Request(url, data=data, headers={"Accept": "application/json", "User-Agent": "QEVN-People-Ops", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


@router.post("/github/exchange")
async def github_login_exchange(b: GithubExchangeBody, request: Request, s: AsyncSession = Depends(get_session)):
    """Sign in (or sign up) with GitHub. The authorization code is exchanged server-side; the token is discarded after the profile read."""
    cid, csec = _gh_login_credentials()
    if not cid or not csec:
        raise HTTPException(503, "GitHub OAuth client credentials are not configured on the server.")
    try:
        tok = _http_json("https://github.com/login/oauth/access_token", data=urllib.parse.urlencode(
            {"client_id": cid, "client_secret": csec, "code": b.code, "redirect_uri": b.redirect_uri}).encode())
        access = tok.get("access_token")
        if not access:
            raise HTTPException(401, "GitHub did not return an access token.")
        auth_h = {"Authorization": f"Bearer {access}"}
        me = _http_json("https://api.github.com/user", headers=auth_h)
        emails = _http_json("https://api.github.com/user/emails", headers=auth_h)
    except HTTPException:
        raise
    except urllib.error.HTTPError as exc:
        raise HTTPException(401, f"GitHub authentication failed ({exc.code}).")
    except Exception:
        raise HTTPException(502, "Unable to reach GitHub.")
    primary = next((e for e in emails if e.get("primary") and e.get("verified")), None) if isinstance(emails, list) else None
    if not primary:
        raise HTTPException(401, "Your GitHub account needs a verified primary email address.")
    user = await _upsert_google_user(s, google_sub=f"gh-{me['id']}", email=primary["email"], name=str(me.get("name") or me.get("login")), avatar_url=me.get("avatar_url"), provider="github", passcode=b.passcode, ip=_client_ip(request))
    async with s.begin():
        await s.execute(text("UPDATE users SET github_username=COALESCE(github_username,:g), github_profile_url=COALESCE(github_profile_url,:u), email_verified_at=COALESCE(email_verified_at, now()) WHERE id=:i"),
                        {"g": me.get("login"), "u": me.get("html_url"), "i": user["id"]})
    await _safe_login_auto_start(s, user_id=str(user["id"]), device_id=(b.device_id or "qevn-web"))
    ttl = _session_ttl(b.remember_me)
    return {"token": issue_user_token(user["auth_subject"], ttl_seconds=ttl), "expires_in": ttl,
            "user": await _user_session_view(s, str(user["id"]))}


# ═════════════════════════ Real 6-digit Email OTP Auth (GitHub Signup / Google / Email OTP) ═════════════════════════
OTP_TTL = timedelta(minutes=10)
OTP_RESEND_COOLDOWN = timedelta(seconds=20)


class OtpRequestBody(BaseModel):
    email: str = Field(min_length=5, max_length=200)
    purpose: str = Field("github_signup", pattern="^(github_signup|github_login|google_login|email_otp)$")
    github_username: str | None = Field(None, max_length=60)
    name: str | None = Field(None, max_length=120)
    org_name: str | None = Field(None, max_length=140)
    role_title: str | None = Field(None, max_length=120)
    timezone: str = Field("Asia/Kolkata", max_length=80)
    workspace_mode: str = Field("join", pattern="^(join|create)$")


class OtpVerifyBody(BaseModel):
    email: str = Field(min_length=5, max_length=200)
    purpose: str = Field("github_signup", pattern="^(github_signup|github_login|google_login|email_otp)$")
    code: str = Field(min_length=6, max_length=12)
    passcode: str | None = Field(default=None, max_length=64)
    remember_me: bool = False
    device_id: str | None = None


def _hash_otp(salt: str, code: str) -> str:
    return hashlib.sha256(f"{salt}:{code}".encode("utf-8")).hexdigest()


def _lookup_github_profile(handle: str) -> dict[str, Any]:
    """Query public GitHub profile; falls back to github.com/{handle} if REST API is rate-limited."""
    clean = handle.strip().lstrip("@")
    if not clean or len(clean) > 39 or not all(c.isalnum() or c == "-" for c in clean):
        raise HTTPException(422, "Enter a valid GitHub username (letters, digits, hyphens only).")
    url = f"https://api.github.com/users/{urllib.parse.quote(clean)}"
    try:
        info = _http_json(url, timeout=8)
        return {
            "verified_live": True,
            "github_id": str(info.get("id") or ""),
            "github_login": str(info.get("login") or clean),
            "github_avatar_url": info.get("avatar_url") or f"https://github.com/{clean}.png",
            "github_profile_url": info.get("html_url") or f"https://github.com/{clean}",
            "github_name": info.get("name") or info.get("login") or clean,
            "public_repos": int(info.get("public_repos") or 0),
        }
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise HTTPException(404, f"GitHub account '@{clean}' does not exist on GitHub.")
        # Rate-limited (403/429) — verify handle existence via github.com profile page
        try:
            prof_req = urllib.request.Request(
                f"https://github.com/{urllib.parse.quote(clean)}",
                headers={"User-Agent": "QEVN-People-Ops"},
                method="HEAD",
            )
            with urllib.request.urlopen(prof_req, timeout=6) as resp:
                if resp.status < 400:
                    return {
                        "verified_live": True,
                        "github_id": "",
                        "github_login": clean,
                        "github_avatar_url": f"https://github.com/{clean}.png",
                        "github_profile_url": f"https://github.com/{clean}",
                        "github_name": clean,
                        "public_repos": 0,
                        "note": "Verified via GitHub profile check (REST API rate-limited).",
                    }
        except urllib.error.HTTPError as prof_exc:
            if prof_exc.code == 404:
                raise HTTPException(404, f"GitHub account '@{clean}' does not exist on GitHub.")
        except Exception:
            pass
        return {
            "verified_live": False,
            "github_id": "",
            "github_login": clean,
            "github_avatar_url": f"https://github.com/{clean}.png",
            "github_profile_url": f"https://github.com/{clean}",
            "github_name": clean,
            "public_repos": 0,
            "note": f"GitHub API returned HTTP {exc.code}; handle recorded pending email OTP verification.",
        }
    except Exception:
        return {
            "verified_live": False,
            "github_id": "",
            "github_login": clean,
            "github_avatar_url": f"https://github.com/{clean}.png",
            "github_profile_url": f"https://github.com/{clean}",
            "github_name": clean,
            "public_repos": 0,
            "note": "GitHub API temporarily unreachable; handle recorded pending email OTP verification.",
        }


@router.post("/otp/request")
async def request_auth_otp(b: OtpRequestBody, s: AsyncSession = Depends(get_session)):
    email_norm = b.email.strip().lower()
    if "@" not in email_norm or "." not in email_norm.split("@", 1)[-1]:
        raise HTTPException(422, "Please provide a valid email address.")

    gh_profile: dict[str, Any] | None = None
    gh_login: str | None = None
    if b.purpose in ("github_signup", "github_login"):
        if not (b.github_username or "").strip():
            raise HTTPException(422, "GitHub username is required for GitHub verification.")
        gh_profile = _lookup_github_profile(b.github_username or "")
        gh_login = gh_profile["github_login"]

    if b.purpose == "github_signup" and b.workspace_mode == "create":
        if not (b.org_name or "").strip() or len((b.org_name or "").strip()) < 2:
            raise HTTPException(422, "Organization name must be at least 2 characters when creating a new workspace.")

    raw_code = f"{secrets.randbelow(1_000_000):06d}"
    salt = secrets.token_hex(16)
    code_digest = _hash_otp(salt, raw_code)
    payload_meta = {
        "name": (b.name or (gh_profile or {}).get("github_name") or email_norm.split("@")[0]).strip(),
        "org_name": (b.org_name or "").strip() or None,
        "role_title": (b.role_title or "").strip() or None,
        "timezone": (b.timezone or "Asia/Kolkata").strip(),
        "workspace_mode": b.workspace_mode,
        "github_profile": gh_profile,
    }

    async with s.begin():
        recent = (
            await s.execute(
                text("""
                    SELECT created_at FROM auth_otp_codes
                    WHERE lower(email) = :e AND purpose = :p AND consumed_at IS NULL
                    ORDER BY created_at DESC LIMIT 1
                """),
                {"e": email_norm, "p": b.purpose},
            )
        ).scalar()
        if recent and (datetime.now(timezone.utc) - recent) < OTP_RESEND_COOLDOWN:
            wait_sec = max(1, int((OTP_RESEND_COOLDOWN - (datetime.now(timezone.utc) - recent)).total_seconds()))
            raise HTTPException(429, f"Please wait {wait_sec}s before requesting another OTP.")

        await s.execute(
            text("UPDATE auth_otp_codes SET consumed_at = clock_timestamp() WHERE lower(email) = :e AND purpose = :p AND consumed_at IS NULL"),
            {"e": email_norm, "p": b.purpose},
        )
        await s.execute(
            text("""
                INSERT INTO auth_otp_codes(email, github_username, purpose, code_hash, salt, payload, expires_at)
                VALUES (:e, :gh, :p, :ch, :sa, CAST(:pl AS jsonb), :ex)
            """),
            {
                "e": email_norm,
                "gh": gh_login,
                "p": b.purpose,
                "ch": code_digest,
                "sa": salt,
                "pl": json.dumps(payload_meta),
                "ex": datetime.now(timezone.utc) + OTP_TTL,
            },
        )

    ctx_labels = {
        "github_signup": f"GitHub Sign-Up (@{gh_login})",
        "github_login": f"GitHub Sign-In (@{gh_login})",
        "google_login": "Google Email Verification",
        "email_otp": "QEVN Workspace Sign-In",
    }
    sent = await mailer.send_mail(
        mailer.otp_code_mail(email_norm, payload_meta["name"], raw_code, ctx_labels.get(b.purpose, "Account Verification"))
    )
    prov = mailer.provider()
    out: dict[str, Any] = {
        "ok": True,
        "email": email_norm,
        "purpose": b.purpose,
        "expires_in": int(OTP_TTL.total_seconds()),
        "email_sent": sent,
        "mail_provider": prov,
        "github_profile": gh_profile,
    }
    if local_dev_auth_enabled() and prov == "log":
        out["dev_otp_code"] = raw_code
    return out


@router.post("/otp/verify")
async def verify_auth_otp(b: OtpVerifyBody, request: Request, s: AsyncSession = Depends(get_session)):
    email_norm = b.email.strip().lower()
    code_clean = "".join(ch for ch in b.code if ch.isdigit())
    if len(code_clean) != 6:
        raise HTTPException(422, "Enter the 6-digit verification code.")

    async with s.begin():
        otp_row = (
            await s.execute(
                text("""
                    SELECT id, email, github_username, purpose, code_hash, salt, attempts, max_attempts, payload, expires_at
                    FROM auth_otp_codes
                    WHERE lower(email) = :e AND purpose = :p AND consumed_at IS NULL
                    ORDER BY created_at DESC
                    LIMIT 1
                    FOR UPDATE
                """),
                {"e": email_norm, "p": b.purpose},
            )
        ).mappings().first()
        if not otp_row:
            raise HTTPException(400, "No active verification code found. Request a new 6-digit OTP.")
        if otp_row["expires_at"] <= datetime.now(timezone.utc):
            await s.execute(text("UPDATE auth_otp_codes SET consumed_at = clock_timestamp() WHERE id = :id"), {"id": otp_row["id"]})
            raise HTTPException(400, "This verification code has expired. Request a new OTP.")
        if int(otp_row["attempts"]) >= int(otp_row["max_attempts"]):
            raise HTTPException(429, "Too many wrong OTP attempts. Request a new verification code.")

        actual_digest = _hash_otp(otp_row["salt"], code_clean)
        if not hmac.compare_digest(actual_digest, otp_row["code_hash"]):
            new_attempts = int(otp_row["attempts"]) + 1
            await s.execute(text("UPDATE auth_otp_codes SET attempts = :a WHERE id = :id"), {"a": new_attempts, "id": otp_row["id"]})
            remaining = max(0, int(otp_row["max_attempts"]) - new_attempts)
            otp_failed = True
        else:
            otp_failed = False
            await s.execute(text("UPDATE auth_otp_codes SET consumed_at = clock_timestamp() WHERE id = :id"), {"id": otp_row["id"]})

    if otp_failed:
        raise HTTPException(401, f"Invalid 6-digit OTP. {remaining} attempt{'s' if remaining == 1 else 's'} remaining.")

    payload_meta = otp_row["payload"] if isinstance(otp_row["payload"], dict) else {}
    gh_prof = payload_meta.get("github_profile") if isinstance(payload_meta.get("github_profile"), dict) else {}
    gh_login = (gh_prof.get("github_login") or otp_row["github_username"] or "").strip() or None
    gh_avatar = gh_prof.get("github_avatar_url")
    gh_url = gh_prof.get("github_profile_url")
    display_name = str(payload_meta.get("name") or gh_login or email_norm.split("@")[0]).strip()
    provider_name = "github" if b.purpose.startswith("github") else ("google" if b.purpose == "google_login" else "email")

    try:
        async with s.begin():
            if gh_login:
                existing = (
                    await s.execute(
                        text("""
                            SELECT id, org_id, auth_subject, status
                            FROM users
                            WHERE lower(email) = :e
                               OR (github_username IS NOT NULL AND lower(github_username) = lower(:gh))
                            ORDER BY (lower(email) = :e) DESC, created_at ASC
                            LIMIT 1
                        """),
                        {"e": email_norm, "gh": gh_login},
                    )
                ).mappings().first()
            else:
                existing = (
                    await s.execute(
                        text("""
                            SELECT id, org_id, auth_subject, status
                            FROM users
                            WHERE lower(email) = :e
                            ORDER BY created_at ASC
                            LIMIT 1
                        """),
                        {"e": email_norm},
                    )
                ).mappings().first()

            if existing:
                if existing["status"] in ("deactivated", "archived"):
                    raise HTTPException(403, f"Account is {existing['status']}. Contact an administrator.")
                user_id = str(existing["id"])
                org_id = str(existing["org_id"])
                auth_sub = existing["auth_subject"]
                await s.execute(
                    text("""
                        UPDATE users
                        SET status = 'active',
                            email_verified_at = COALESCE(email_verified_at, clock_timestamp()),
                            github_username = COALESCE(CAST(:gh AS text), github_username),
                            github_avatar_url = COALESCE(CAST(:ga AS text), github_avatar_url),
                            github_profile_url = COALESCE(CAST(:gu AS text), github_profile_url),
                            github_connected_at = CASE WHEN CAST(:gh AS text) IS NOT NULL THEN COALESCE(github_connected_at, clock_timestamp()) ELSE github_connected_at END,
                            avatar_url = COALESCE(avatar_url, CAST(:ga AS text)),
                            last_login_at = clock_timestamp()
                        WHERE id = :u
                    """),
                    {"gh": gh_login, "ga": gh_avatar, "gu": gh_url, "u": existing["id"]},
                )
                audit_action = f"auth.{b.purpose}_login"
            else:
                is_new_org = payload_meta.get("workspace_mode") == "create"
                invite = None
                claimed = None
                if not is_new_org and is_production():
                    invite = (
                        await s.execute(
                            text("SELECT * FROM org_invites WHERE lower(email)=:e AND status='pending' AND expires_at>now() ORDER BY created_at LIMIT 1"),
                            {"e": email_norm},
                        )
                    ).mappings().first()

                if is_new_org:
                    org_name = str(payload_meta.get("org_name") or f"{display_name}'s Workspace").strip()[:140]
                    org_row = (
                        await s.execute(
                            text("INSERT INTO organizations(name, timezone) VALUES (:n, :tz) RETURNING id, name"),
                            {"n": org_name, "tz": payload_meta.get("timezone") or "Asia/Kolkata"},
                        )
                    ).mappings().one()
                    org_id = str(org_row["id"])
                    _, role_id = await _ensure_default_org_roles(s, org_id, is_new_org=True)
                    await billing_svc.ensure_subscription(s, org_id)
                elif invite:
                    org_id = str(invite["org_id"])
                    role_id = str(invite["role_id"]) if invite["role_id"] else (await _ensure_default_org_roles(s, org_id))[0]
                else:
                    if is_production():
                        org_row = (
                            await s.execute(
                                text("INSERT INTO organizations(name, timezone) VALUES (:n, :tz) RETURNING id, name"),
                                {"n": f"{display_name}'s Workspace"[:140], "tz": payload_meta.get("timezone") or "Asia/Kolkata"},
                            )
                        ).mappings().one()
                        org_id = str(org_row["id"])
                        _, role_id = await _ensure_default_org_roles(s, org_id, is_new_org=True)
                        await billing_svc.ensure_subscription(s, org_id)
                    else:
                        org_row = await _pick_default_org(s)
                        org_id = str(org_row["id"])
                        await billing_svc.enforce_seats(s, org_id, 1)
                        claimed = await _claim_passcode(s, org_id, b.passcode, ip=_client_ip(request), email=email_norm)   # no passcode, no account
                        role_id = claimed["role_id"]

                auth_sub = f"{provider_name}-otp:{uuid.uuid4()}"
                created = (
                    await s.execute(
                        text("""
                            INSERT INTO users(
                                org_id, auth_subject, email, name, employment_type, role_title,
                                timezone, status, auth_provider, avatar_url,
                                github_username, github_avatar_url, github_profile_url, github_connected_at,
                                email_verified_at, last_login_at, onboarding_completed
                            )
                            VALUES (
                                :o, :sub, :em, :nm, :et, :rt,
                                :tz, 'active', :prov, CAST(:ga AS text),
                                CAST(:gh AS text), CAST(:ga AS text), CAST(:gu AS text),
                                CASE WHEN CAST(:gh AS text) IS NOT NULL THEN clock_timestamp() ELSE NULL END,
                                clock_timestamp(), clock_timestamp(), :oc
                            )
                            RETURNING id
                        """),
                        {
                            "o": org_id,
                            "sub": auth_sub,
                            "em": email_norm,
                            "nm": display_name,
                            "et": claimed["employment_type"] if claimed else "employee",
                            "oc": bool(claimed),
                            "rt": claimed["role_title"] if claimed else (payload_meta.get("role_title") or ("GitHub Contributor" if gh_login else "Team Member")),
                            "tz": payload_meta.get("timezone") or "Asia/Kolkata",
                            "prov": provider_name,
                            "ga": gh_avatar,
                            "gh": gh_login,
                            "gu": gh_url,
                        },
                    )
                ).mappings().one()
                user_id = str(created["id"])
                await s.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u, :r) ON CONFLICT DO NOTHING"), {"u": created["id"], "r": role_id})
                if invite:
                    await s.execute(text("UPDATE org_invites SET status='accepted', accepted_at=now(), accepted_user_id=:u WHERE id=:i"), {"u": created["id"], "i": invite["id"]})
                audit_action = f"auth.{b.purpose}_signup"

            await s.execute(
                text("INSERT INTO audit_logs(org_id, actor_id, action, entity_type, entity_id, after) VALUES (:o, :u, :act, 'user', :us, CAST(:a AS jsonb))"),
                {
                    "o": org_id,
                    "u": user_id,
                    "act": audit_action,
                    "us": user_id,
                    "a": json.dumps({"email": email_norm, "github_username": gh_login, "purpose": b.purpose, **({"role_key": claimed["role_key"]} if not existing and claimed else {})}),
                },
            )
    except HTTPException as exc:
        # A missing / wrong passcode must not burn the one-time code the user just typed correctly.
        if exc.status_code in (403, 429):
            async with s.begin():
                await s.execute(text("UPDATE auth_otp_codes SET consumed_at = NULL WHERE id = :id"), {"id": otp_row["id"]})
        raise

    await _safe_login_auto_start(s, user_id=user_id, device_id=(b.device_id or "qevn-web"))
    ttl = _session_ttl(b.remember_me)
    token = issue_user_token(auth_sub, ttl_seconds=ttl)
    return {"token": token, "expires_in": ttl, "user": await _user_session_view(s, user_id)}


# ═════════════════════════ Email verification, password recovery ═════════════════════════
VERIFY_TTL = timedelta(hours=48)
RESET_TTL = timedelta(minutes=60)
INVITE_TTL = timedelta(days=7)


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _new_raw_token() -> str:
    return secrets.token_urlsafe(32)


async def _issue_email_token(s: AsyncSession, *, user_id: str, org_id: str, purpose: str, ttl: timedelta) -> str:
    """Create a single-use token. Only the SHA-256 digest is stored; older unused tokens of the same purpose are voided."""
    raw = _new_raw_token()
    await s.execute(text("UPDATE email_tokens SET used_at=now() WHERE user_id=:u AND purpose=:p AND used_at IS NULL"), {"u": user_id, "p": purpose})
    await s.execute(text("INSERT INTO email_tokens(user_id,org_id,purpose,token_hash,expires_at) VALUES (:u,:o,:p,:h,:e)"),
                    {"u": user_id, "o": org_id, "p": purpose, "h": _hash_token(raw), "e": datetime.now(timezone.utc) + ttl})
    return raw


async def _send_verification(s: AsyncSession, user_id: str, org_id: str, email: str, name: str) -> None:
    async with s.begin():
        raw = await _issue_email_token(s, user_id=user_id, org_id=org_id, purpose="verify_email", ttl=VERIFY_TTL)
    await mailer.send_mail(mailer.verify_email_mail(email, name, f"{app_base_url()}/verify-email?token={raw}"))


class TokenBody(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class ForgotBody(BaseModel):
    email: str = Field(min_length=5, max_length=200)


class ResetBody(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(min_length=8, max_length=128)


def _password_problem(pw: str) -> str | None:
    if len(pw) < 8:
        return "Password must be at least 8 characters."
    if pw.lower() == pw or pw.upper() == pw or not any(c.isdigit() for c in pw):
        return "Use upper and lower case letters and at least one number."
    return None


@router.post("/verify-email")
async def verify_email(b: TokenBody, s: AsyncSession = Depends(get_session)):
    async with s.begin():
        row = (await s.execute(text("""UPDATE email_tokens SET used_at=now() WHERE token_hash=:h AND purpose='verify_email' AND used_at IS NULL AND expires_at>now()
                                       RETURNING user_id, org_id"""), {"h": _hash_token(b.token)})).mappings().first()
        if not row:
            raise HTTPException(400, "This verification link is invalid or has expired.")
        await s.execute(text("UPDATE users SET email_verified_at=COALESCE(email_verified_at, now()) WHERE id=:u"), {"u": row["user_id"]})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id) VALUES (:o,:u,'auth.email_verified','user',:us)"),
                        {"o": row["org_id"], "u": row["user_id"], "us": str(row["user_id"])})
    return {"verified": True}


@router.post("/resend-verification")
async def resend_verification(p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        u = (await s.execute(text("SELECT email,name,email_verified_at FROM users WHERE id=:u"), {"u": p.user.user_id})).mappings().one()
    if u["email_verified_at"]:
        return {"sent": False, "already_verified": True}
    await _send_verification(s, p.user.user_id, p.user.org_id, u["email"], u["name"])
    return {"sent": True}


@router.post("/forgot-password")
async def forgot_password(b: ForgotBody, s: AsyncSession = Depends(get_session)):
    """Always answers 200 with the same body so the endpoint cannot be used to discover which emails have accounts."""
    email_norm = b.email.strip().lower()
    mails: list[mailer.Mail] = []
    async with s.begin():
        users = (await s.execute(text("SELECT id,org_id,name,email FROM users WHERE lower(email)=:e AND status='active' AND password_hash IS NOT NULL"), {"e": email_norm})).mappings().all()
        for u in users:
            raw = await _issue_email_token(s, user_id=str(u["id"]), org_id=str(u["org_id"]), purpose="reset_password", ttl=RESET_TTL)
            await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id) VALUES (:o,:u,'auth.password_reset_requested','user',:us)"),
                            {"o": u["org_id"], "u": u["id"], "us": str(u["id"])})
            mails.append(mailer.reset_password_mail(u["email"], u["name"], f"{app_base_url()}/reset-password?token={raw}"))
    for m in mails:
        await mailer.send_mail(m)
    return {"ok": True, "message": "If an account exists for that email, a reset link is on its way."}


@router.post("/reset-password")
async def reset_password(b: ResetBody, s: AsyncSession = Depends(get_session)):
    problem = _password_problem(b.password)
    if problem:
        raise HTTPException(422, problem)
    async with s.begin():
        row = (await s.execute(text("""UPDATE email_tokens SET used_at=now() WHERE token_hash=:h AND purpose='reset_password' AND used_at IS NULL AND expires_at>now()
                                       RETURNING user_id, org_id"""), {"h": _hash_token(b.token)})).mappings().first()   # atomic single use
        if not row:
            raise HTTPException(400, "This reset link is invalid or has expired. Request a new one.")
        await s.execute(text("UPDATE users SET password_hash=:ph, email_verified_at=COALESCE(email_verified_at, now()) WHERE id=:u"),
                        {"ph": hash_password(b.password), "u": row["user_id"]})
        await s.execute(text("UPDATE email_tokens SET used_at=now() WHERE user_id=:u AND used_at IS NULL"), {"u": row["user_id"]})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id) VALUES (:o,:u,'auth.password_reset','user',:us)"),
                        {"o": row["org_id"], "u": row["user_id"], "us": str(row["user_id"])})
    return {"ok": True}


@router.get("/dev/outbox")
async def dev_outbox():
    """Local-only: lets the E2E suite and developers read captured emails. 404 whenever local dev auth is off."""
    if not local_dev_auth_enabled():
        raise HTTPException(404, "Not found.")
    return list(mailer.OUTBOX)[-25:]


# ═════════════════════════ Workspace team invitations ═════════════════════════
class InviteBody(BaseModel):
    email: str = Field(min_length=5, max_length=200)
    role_id: str | None = None
    department_id: str | None = None
    team_id: str | None = None
    employment_type: str = Field("employee", pattern="^(intern|employee)$")
    role_title: str | None = Field(None, max_length=120)


class AcceptInviteBody(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    device_id: str | None = None


def _invite_row(r: Any) -> dict[str, Any]:
    return {k: (str(v) if k.endswith("_id") or k == "id" else (v.isoformat() if isinstance(v, datetime) else v)) for k, v in dict(r).items() if v is not None or k in ("role_title",)}


@router.post("/invites", status_code=201)
async def create_invite(b: InviteBody, p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    email_norm = b.email.strip().lower()
    if "@" not in email_norm or "." not in email_norm.split("@", 1)[-1]:
        raise HTTPException(422, "Please provide a valid email address.")
    raw = _new_raw_token()
    async with s.begin():
        org = p.user.org_id
        if (await s.execute(text("SELECT 1 FROM users WHERE org_id=:o AND lower(email)=:e AND status IN ('active','invited')"), {"o": org, "e": email_norm})).scalar():
            raise HTTPException(409, "That person already has an account in this workspace.")
        if b.role_id and not (await s.execute(text("SELECT 1 FROM roles WHERE id=:r AND org_id=:o AND status='active'"), {"r": b.role_id, "o": org})).scalar():
            raise HTTPException(404, "Role not found in this workspace.")
        if b.department_id and not (await s.execute(text("SELECT 1 FROM departments WHERE id=:d AND org_id=:o"), {"d": b.department_id, "o": org})).scalar():
            raise HTTPException(404, "Department not found in this workspace.")
        if b.team_id and not (await s.execute(text("SELECT 1 FROM teams WHERE id=:t AND org_id=:o"), {"t": b.team_id, "o": org})).scalar():
            raise HTTPException(404, "Team not found in this workspace.")
        # Invitation to a super-admin role is an admin-only privilege escalation path: only allow non-super-admin roles here.
        if b.role_id and (await s.execute(text("SELECT is_super_admin FROM roles WHERE id=:r"), {"r": b.role_id})).scalar():
            raise HTTPException(403, "Invitations cannot grant the Super Admin role. Promote the person after they join.")
        await s.execute(text("UPDATE org_invites SET status='expired' WHERE org_id=:o AND lower(email)=:e AND status='pending' AND expires_at<=now()"), {"o": org, "e": email_norm})
        if (await s.execute(text("SELECT 1 FROM org_invites WHERE org_id=:o AND lower(email)=:e AND status='pending'"), {"o": org, "e": email_norm})).scalar():
            raise HTTPException(409, "There is already a pending invitation for this email. Revoke it first to resend.")
        await billing_svc.enforce_seats(s, org, 1)
        inv = (await s.execute(text("""INSERT INTO org_invites(org_id,email,role_id,department_id,team_id,employment_type,role_title,invited_by,token_hash,expires_at)
                                       VALUES (:o,:e,:r,:d,:t,:et,:rt,:by,:h,:x) RETURNING id,email,employment_type,status,expires_at,created_at"""),
                               {"o": org, "e": email_norm, "r": b.role_id, "d": b.department_id, "t": b.team_id, "et": b.employment_type, "rt": b.role_title,
                                "by": p.user.user_id, "h": _hash_token(raw), "x": datetime.now(timezone.utc) + INVITE_TTL})).mappings().one()
        names = (await s.execute(text("SELECT (SELECT name FROM users WHERE id=:u) inviter, (SELECT name FROM organizations WHERE id=:o) org"), {"u": p.user.user_id, "o": org})).mappings().one()
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'auth.invite_created','org_invite',:i,CAST(:a AS jsonb))"),
                        {"o": org, "u": p.user.user_id, "i": str(inv["id"]), "a": json.dumps({"email": email_norm, "employment_type": b.employment_type, "role_id": b.role_id})})
    url = f"{app_base_url()}/accept-invite?token={raw}"
    sent = await mailer.send_mail(mailer.invite_mail(email_norm, names["inviter"], names["org"], url))
    out = _invite_row(inv)
    out["email_sent"] = sent
    if local_dev_auth_enabled():
        out["dev_accept_url"] = url      # local sandbox convenience only; never returned when local dev auth is off
    return out


@router.get("/invites")
async def list_invites(p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        await s.execute(text("UPDATE org_invites SET status='expired' WHERE org_id=:o AND status='pending' AND expires_at<=now()"), {"o": p.user.org_id})
        rows = (await s.execute(text("""SELECT i.id,i.email,i.employment_type,i.role_title,i.status,i.expires_at,i.created_at,i.accepted_at,
                   r.name role_name, d.name department_name, t.name team_name, inv.name invited_by_name
                   FROM org_invites i LEFT JOIN roles r ON r.id=i.role_id LEFT JOIN departments d ON d.id=i.department_id
                   LEFT JOIN teams t ON t.id=i.team_id JOIN users inv ON inv.id=i.invited_by
                   WHERE i.org_id=:o ORDER BY i.created_at DESC LIMIT 200"""), {"o": p.user.org_id})).mappings().all()
    return [{**{k: (v.isoformat() if isinstance(v, datetime) else (str(v) if k == "id" else v)) for k, v in dict(r).items()}} for r in rows]


@router.delete("/invites/{invite_id}", status_code=204)
async def revoke_invite(invite_id: str, p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        n = (await s.execute(text("UPDATE org_invites SET status='revoked' WHERE id=:i AND org_id=:o AND status='pending'"), {"i": invite_id, "o": p.user.org_id})).rowcount
        if not n:
            raise HTTPException(404, "Pending invitation not found.")
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id) VALUES (:o,:u,'auth.invite_revoked','org_invite',:i)"), {"o": p.user.org_id, "u": p.user.user_id, "i": invite_id})


@router.get("/invites/preview")
async def preview_invite(token: str, s: AsyncSession = Depends(get_session)):
    async with s.begin():
        r = (await s.execute(text("""SELECT i.email,i.employment_type,i.role_title,o.name org_name,r.name role_name FROM org_invites i
                   JOIN organizations o ON o.id=i.org_id LEFT JOIN roles r ON r.id=i.role_id
                   WHERE i.token_hash=:h AND i.status='pending' AND i.expires_at>now()"""), {"h": _hash_token(token)})).mappings().first()
    if not r:
        raise HTTPException(404, "This invitation is invalid, expired, or already used.")
    return dict(r)


@router.post("/accept-invite", status_code=201)
async def accept_invite(b: AcceptInviteBody, s: AsyncSession = Depends(get_session)):
    problem = _password_problem(b.password)
    if problem:
        raise HTTPException(422, problem)
    auth_sub = f"email:{uuid.uuid4()}"
    async with s.begin():
        inv = (await s.execute(text("""UPDATE org_invites SET status='accepted', accepted_at=now() WHERE token_hash=:h AND status='pending' AND expires_at>now()
                                       RETURNING *"""), {"h": _hash_token(b.token)})).mappings().first()        # atomic single use
        if not inv:
            raise HTTPException(400, "This invitation is invalid, expired, or already used.")
        org_id = str(inv["org_id"])
        if (await s.execute(text("SELECT 1 FROM users WHERE org_id=:o AND lower(email)=lower(:e)"), {"o": org_id, "e": inv["email"]})).scalar():
            raise HTTPException(409, "An account with this email already exists in this workspace. Sign in instead.")
        emp_role_id, _ = await _ensure_default_org_roles(s, org_id)
        role_id = str(inv["role_id"]) if inv["role_id"] else emp_role_id
        org_tz = (await s.execute(text("SELECT timezone FROM organizations WHERE id=:o"), {"o": org_id})).scalar() or "UTC"
        u = (await s.execute(text("""INSERT INTO users(org_id,auth_subject,email,name,employment_type,role_title,department_id,team_id,timezone,status,password_hash,auth_provider,email_verified_at,last_login_at)
                VALUES (:o,:sub,:em,:nm,:et,:rt,:d,:t,:tz,'active',:ph,'email',now(),clock_timestamp()) RETURNING id,name,email"""),
                              {"o": org_id, "sub": auth_sub, "em": inv["email"], "nm": b.name.strip(), "et": inv["employment_type"],
                               "rt": inv["role_title"] or ("Intern" if inv["employment_type"] == "intern" else "Team Member"),
                               "d": inv["department_id"], "t": inv["team_id"], "tz": org_tz, "ph": hash_password(b.password)})).mappings().one()
        await s.execute(text("UPDATE org_invites SET accepted_user_id=:u WHERE id=:i"), {"u": u["id"], "i": inv["id"]})
        await s.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u,:r) ON CONFLICT DO NOTHING"), {"u": u["id"], "r": role_id})
        await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'auth.invite_accepted','user',:us,CAST(:a AS jsonb))"),
                        {"o": org_id, "u": u["id"], "us": str(u["id"]), "a": json.dumps({"invite_id": str(inv["id"]), "employment_type": inv["employment_type"]})})
    await _safe_login_auto_start(s, user_id=str(u["id"]), device_id=(b.device_id or "qevn-web"))
    return {"token": issue_user_token(auth_sub, ttl_seconds=86400), "expires_in": 86400,
            "user": {"id": str(u["id"]), "name": u["name"], "email": u["email"], "org_id": org_id}}


# ═════════════════════════ Better Auth JWKS Identity Bridge & Session Sync ═════════════════════════
async def provision_better_auth_user(s: AsyncSession, claims: dict[str, Any], *, passcode: str | None = None, ip: str = "unknown") -> dict[str, Any] | None:
    """Provision or safely link a QEVN PostgreSQL user from a verified Better Auth RS256 JWT.

    Only links an existing QEVN account when `email_verified` is strictly True to prevent account takeover.
    """
    sub = str(claims.get("sub") or "").strip()
    if not sub:
        return None
    ba_user_id = sub[3:] if sub.startswith("ba:") else sub
    email_norm = str(claims.get("email") or "").strip().lower()
    email_verified = claims.get("email_verified") is True
    display_name = str(claims.get("name") or (email_norm.split("@")[0] if "@" in email_norm else "QEVN Member")).strip()
    avatar_url = str(claims.get("image") or "").strip() or None

    if not email_verified or "@" not in email_norm:
        raise HTTPException(401, "Verify your email address before accessing QEVN.")

    provider_name = "better-auth"
    gh_login: str | None = None
    gh_avatar: str | None = None
    gh_url: str | None = None

    async with s.begin():
        ba_row = (
            await s.execute(
                text('SELECT id FROM "ba_user" WHERE id = :bid AND lower(email) = :em AND "emailVerified" = true LIMIT 1'),
                {"bid": ba_user_id, "em": email_norm},
            )
        ).mappings().first()
        if not ba_row:
            return None
        acct_rows = (
            await s.execute(
                text('SELECT "providerId", "accountId" FROM "ba_account" WHERE "userId" = :bid ORDER BY "createdAt" DESC'),
                {"bid": ba_user_id},
            )
        ).mappings().all()
        if acct_rows:
            provider_name = str(acct_rows[0]["providerId"] or "better-auth")
            gh_row = next((a for a in acct_rows if a["providerId"] == "github"), None)
            if gh_row and gh_row.get("accountId"):
                try:
                    gh_info = _http_json(f"https://api.github.com/user/{urllib.parse.quote(str(gh_row['accountId']))}", timeout=5)
                    gh_login = gh_info.get("login")
                    gh_avatar = gh_info.get("avatar_url")
                    gh_url = gh_info.get("html_url")
                except Exception:
                    pass

        existing = (
            await s.execute(
                text("""
                    SELECT id, org_id, department_id, team_id, manager_id, status
                    FROM users
                    WHERE lower(email) = :e
                    ORDER BY (status = 'active') DESC, created_at ASC
                    LIMIT 1
                """),
                {"e": email_norm},
            )
        ).mappings().first()

        if existing:
            if existing["status"] != "active":
                raise HTTPException(401, f"Account is {existing['status']}. Contact an administrator.")
            # Preserve original local auth_subject if already set only via re-keying auth_subject safely -> use auth_subject = sub
            updated = (
                await s.execute(
                    text("""
                        UPDATE users
                        SET auth_subject = :sub,
                            email_verified_at = COALESCE(email_verified_at, clock_timestamp()),
                            avatar_url = COALESCE(avatar_url, CAST(:av AS text)),
                            github_username = COALESCE(github_username, CAST(:gh AS text)),
                            github_avatar_url = COALESCE(github_avatar_url, CAST(:ga AS text)),
                            github_profile_url = COALESCE(github_profile_url, CAST(:gu AS text)),
                            github_connected_at = CASE WHEN CAST(:gh AS text) IS NOT NULL THEN COALESCE(github_connected_at, clock_timestamp()) ELSE github_connected_at END,
                            last_login_at = clock_timestamp()
                        WHERE id = :u
                        RETURNING id, org_id, department_id, team_id, manager_id, status
                    """),
                    {"sub": sub, "av": avatar_url, "gh": gh_login, "ga": gh_avatar, "gu": gh_url, "u": existing["id"]},
                )
            ).mappings().one()
            await s.execute(
                text("INSERT INTO audit_logs(org_id, actor_id, action, entity_type, entity_id, after) VALUES (:o, :u, 'auth.better_auth_linked', 'user', :us, CAST(:a AS jsonb))"),
                {"o": updated["org_id"], "u": updated["id"], "us": str(updated["id"]), "a": json.dumps({"email": email_norm, "provider": provider_name, "github_username": gh_login})},
            )
            user_row = dict(updated)
        else:
            invite = None
            claimed = None
            if is_production():
                invite = (
                    await s.execute(
                        text("SELECT * FROM org_invites WHERE lower(email)=:e AND status='pending' AND expires_at>now() ORDER BY created_at LIMIT 1"),
                        {"e": email_norm},
                    )
                ).mappings().first()
            if is_production() and not invite:
                org_row = (
                    await s.execute(
                        text("INSERT INTO organizations(name, timezone) VALUES (:n, 'Asia/Kolkata') RETURNING id, name"),
                        {"n": f"{display_name}'s Workspace"[:140]},
                    )
                ).mappings().one()
                org_id = str(org_row["id"])
                _, role_id = await _ensure_default_org_roles(s, org_id, is_new_org=True)
                await billing_svc.ensure_subscription(s, org_id)
            elif invite:
                org_id = str(invite["org_id"])
                role_id = str(invite["role_id"]) if invite["role_id"] else (await _ensure_default_org_roles(s, org_id))[0]
            else:
                org_row = await _pick_default_org(s)
                org_id = str(org_row["id"])
                await billing_svc.enforce_seats(s, org_id, 1)
                claimed = await _claim_passcode(s, org_id, passcode, ip=ip, email=email_norm)   # no passcode, no account
                role_id = claimed["role_id"]

            created = (
                await s.execute(
                    text("""
                        INSERT INTO users(
                            org_id, auth_subject, email, name, employment_type, role_title,
                            timezone, status, auth_provider, avatar_url,
                            github_username, github_avatar_url, github_profile_url, github_connected_at,
                            email_verified_at, last_login_at, onboarding_completed
                        )
                        VALUES (
                            :o, :sub, :em, :nm, :et, :rt,
                            'Asia/Kolkata', 'active', :prov, CAST(:av AS text),
                            CAST(:gh AS text), CAST(:ga AS text), CAST(:gu AS text),
                            CASE WHEN CAST(:gh AS text) IS NOT NULL THEN clock_timestamp() ELSE NULL END,
                            clock_timestamp(), clock_timestamp(), :oc
                        )
                        RETURNING id, org_id, department_id, team_id, manager_id, status
                    """),
                    {
                        "o": org_id,
                        "sub": sub,
                        "em": email_norm,
                        "nm": display_name,
                        "et": claimed["employment_type"] if claimed else "employee",
                        "oc": bool(claimed),
                        "rt": claimed["role_title"] if claimed else ("GitHub Contributor" if gh_login else "Team Member"),
                        "prov": provider_name,
                        "av": avatar_url or gh_avatar,
                        "gh": gh_login,
                        "ga": gh_avatar,
                        "gu": gh_url,
                    },
                )
            ).mappings().one()
            await s.execute(text("INSERT INTO user_roles(user_id, role_id) VALUES (:u, :r) ON CONFLICT DO NOTHING"), {"u": created["id"], "r": role_id})
            if invite:
                await s.execute(text("UPDATE org_invites SET status='accepted', accepted_at=now(), accepted_user_id=:u WHERE id=:i"), {"u": created["id"], "i": invite["id"]})
            await s.execute(
                text("INSERT INTO audit_logs(org_id, actor_id, action, entity_type, entity_id, after) VALUES (:o, :u, 'auth.better_auth_signup', 'user', :us, CAST(:a AS jsonb))"),
                {"o": org_id, "u": created["id"], "us": str(created["id"]), "a": json.dumps({"email": email_norm, "provider": provider_name, "github_username": gh_login, **({"role_key": claimed["role_key"]} if claimed else {})})},
            )
            user_row = dict(created)

    await _safe_login_auto_start(s, user_id=str(user_row["id"]), device_id="qevn-web")
    return user_row


class CompleteSignupBody(BaseModel):
    passcode: str = Field(min_length=1, max_length=64)


@router.post("/complete-signup")
async def complete_signup(b: CompleteSignupBody, request: Request, s: AsyncSession = Depends(get_session)):
    """Finish creating an account for an identity that signed in with Google / GitHub / email OTP (Better Auth).

    Those identities have no QEVN user until they present a registration passcode, which decides their role
    exactly as it does on the email signup form. Existing users just get their routing info back."""
    from app.api.deps import decode_bearer_claims
    claims = decode_bearer_claims(request)
    sub = str(claims.get("sub") or "")
    async with s.begin():
        u = (await s.execute(text("SELECT id FROM users WHERE auth_subject=:s"), {"s": sub})).mappings().first()
    if not u:
        if claims.get("email_verified") is not True or not claims.get("email"):
            raise HTTPException(401, "Verify your email address before accessing QEVN.")
        u = await provision_better_auth_user(s, claims, passcode=b.passcode, ip=_client_ip(request))
        if not u:
            raise HTTPException(401, "No QEVN account matches this identity.")
    view = await _user_session_view(s, str(u["id"]))
    role_key = view.get("primary_role") or "developer"
    return {"user": view, "detected_role": role_key, "detected_role_label": pc.ROLE_LABELS.get(role_key, role_key),
            "dashboard_route": view.get("dashboard_route") or pc.DASHBOARD_ROUTES.get(role_key, "/developer-dashboard")}


@router.post("/sync-login")
async def sync_login_attendance(p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session), device_id: str | None = None):
    """Ensure active workday attendance auto-start runs when a Better Auth user signs in."""
    async with s.begin():
        await s.execute(text("UPDATE users SET last_login_at = clock_timestamp() WHERE id = :u"), {"u": p.user.user_id})
    await _safe_login_auto_start(s, user_id=p.user.user_id, device_id=(device_id or "qevn-web"))
    return {"ok": True}
