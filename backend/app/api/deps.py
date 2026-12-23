"""Auth (RS256 JWT → active user) and RBAC dependencies. Permissions are re-read from the DB on every request ⇒ role changes
and deactivation take effect immediately (RBAC-06, NFR-03)."""
from __future__ import annotations
import os
from typing import AsyncIterator
import jwt
from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from app.db_url import configured_database_url, normalize_asyncpg_url
from app.domain.rbac import Principal, UserCtx, allows, scopes_for
from app.migrate import ensure_migrated_once
from app.services.jwks import verification_keys

_db_url, _db_connect_args = normalize_asyncpg_url()
_engine_kwargs = {"connect_args": _db_connect_args, "pool_pre_ping": True}
if os.environ.get("VERCEL"):
    _engine_kwargs.update({"pool_size": 2, "max_overflow": 3, "pool_recycle": 120})
engine = create_async_engine(_db_url, **_engine_kwargs)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, autobegin=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    if os.environ.get("VERCEL") and not configured_database_url():
        raise HTTPException(503, "Backend DATABASE_URL environment variable is not configured.")
    try:
        await ensure_migrated_once()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, f"Database unavailable or migration failed ({type(exc).__name__}). Verify DATABASE_URL and PostgreSQL SSL/connectivity.") from None
    async with SessionLocal() as s:
        yield s


def decode_bearer_claims(request: Request) -> dict:
    """Verify the RS256 bearer token (iss/aud/exp) and return its claims. Shared by get_principal and the
    pre-account endpoints that must authenticate an identity before a QEVN user row exists."""
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(401, "Missing authentication bearer token.")
    claims = None
    last_err: Exception | None = None
    try:
        keys = verification_keys(auth[7:])
    except Exception:
        raise HTTPException(401, "Invalid authentication token.")
    if not keys:
        raise HTTPException(503, "Authentication keys are not configured on this server.")
    for key in keys:            # several keys are tried during a rotation window
        try:
            claims = jwt.decode(auth[7:], key, algorithms=["RS256"],      # RS256 only: no alg confusion
                                audience=os.environ.get("JWT_AUDIENCE"), issuer=os.environ.get("JWT_ISSUER"),
                                options={"require": ["exp", "sub"]})
            break
        except jwt.ExpiredSignatureError:
            raise HTTPException(401, "Session token has expired. Please reconnect.")
        except (jwt.InvalidAudienceError, jwt.InvalidIssuerError):
            raise HTTPException(401, "Token issuer or audience does not match this QEVN environment.")
        except jwt.PyJWTError as exc:
            last_err = exc
    if claims is None:
        raise HTTPException(401, "Invalid authentication token.")
    return claims


async def get_principal(request: Request, session: AsyncSession = Depends(get_session)) -> Principal:
    claims = decode_bearer_claims(request)
    async with session.begin():
        u = (await session.execute(text("SELECT id,org_id,department_id,team_id,manager_id,status FROM users WHERE auth_subject=:s"), {"s": claims["sub"]})).mappings().first()
    if not u and claims.get("email_verified") is True and claims.get("email"):
        from app.api.auth import provision_better_auth_user
        u = await provision_better_auth_user(session, claims)
    if not u:
        raise HTTPException(401, "No QEVN account matches this identity.")
    if u["status"] != "active":
        raise HTTPException(401, f"Account is {u['status']}. Contact an administrator.")
    async with session.begin():
        meta = (await session.execute(text("""
            SELECT
              COALESCE((SELECT json_agg(json_build_array(rp.module, rp.action, rp.scope))
                        FROM user_roles ur
                        JOIN roles r ON r.id=ur.role_id AND r.status='active' AND r.org_id=:org
                        JOIN role_permissions rp ON rp.role_id=r.id
                        WHERE ur.user_id=:u AND ur.revoked_at IS NULL
                          AND ur.effective_from<=now() AND (ur.effective_to IS NULL OR ur.effective_to>now())), '[]'::json) AS perms,
              COALESCE((SELECT array_agg(id::text) FROM teams WHERE manager_id=:u), '{}') AS mt,
              COALESCE((SELECT array_agg(id::text) FROM departments WHERE manager_id=:u), '{}') AS md
        """), {"u": u["id"], "org": u["org_id"]})).mappings().one()
    grants: dict[tuple[str, str], set[str]] = {}
    for m, a, sc in (meta["perms"] or []):
        grants.setdefault((m, a), set()).add(sc)
    mt = set(meta["mt"] or ())
    md = set(meta["md"] or ())
    ctx = UserCtx(str(u["id"]), str(u["org_id"]), str(u["department_id"]) if u["department_id"] else None,
                  str(u["team_id"]) if u["team_id"] else None, str(u["manager_id"]) if u["manager_id"] else None)
    request.state.org_id, request.state.user_id = str(u["org_id"]), str(u["id"])      # picked up by the access-log middleware
    return Principal(ctx, {k: frozenset(v) for k, v in grants.items()}, frozenset(mt), frozenset(md))


def require_perm(module: str, action: str):
    async def dep(p: Principal = Depends(get_principal)) -> Principal:
        if not allows(p, module, action):
            raise HTTPException(403, "forbidden")
        return p
    return dep

def require_orgwide(p: Principal, module: str, action: str) -> None:
    """Organization configuration and permission administration require an explicit org scope."""
    if "org_wide" not in scopes_for(p,module,action):
        raise HTTPException(403,"organization-wide permission required")


async def load_user_ctx(session: AsyncSession, user_id: str) -> UserCtx | None:
    async with session.begin():
        r = (await session.execute(text("SELECT id,org_id,department_id,team_id,manager_id FROM users WHERE id=:u"), {"u": user_id})).mappings().first()
    return UserCtx(*(str(r[k]) if r[k] else None for k in ("id", "org_id", "department_id", "team_id", "manager_id"))) if r else None


def idempotency_key(key: str | None = Header(None, alias="Idempotency-Key")) -> str:
    if not key or len(key) > 128:
        raise HTTPException(400, "Idempotency-Key header required (<=128 chars)")
    return key


async def require_admin(p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)) -> Principal:
    """Workspace administrators only (super admin / hr_admin / admin roles, or org-wide org:view)."""
    from app.services.github_sync import is_admin_principal
    async with s.begin():
        ok = await is_admin_principal(s, p)
    if not ok:
        raise HTTPException(403, "Administrator access is required.")
    return p
