"""Plans, subscriptions, server-side quota enforcement and Stripe helpers.

Quota checks run inside the caller's transaction and lock the organization row (`FOR UPDATE`) so two concurrent
requests cannot both squeeze past a limit. Violations raise HTTP 402 (capacity) or 403 (feature) with an upgrade CTA.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

UPGRADE_PATH = "/plan-billing"
PLAN_COLUMNS = "key,name,price_cents,currency,stripe_price_id,max_active_seats,max_github_repos,max_storage_mb,sync_interval_seconds,advanced_exports_enabled,custom_roles_enabled"


def quota_error(limit: str, *, current: int | float, maximum: int | float, plan: str, status: int = 402, label: str | None = None) -> HTTPException:
    names = {"max_active_seats": "active seats", "max_github_repos": "connected GitHub repositories", "max_storage_mb": "storage (MB)",
             "advanced_exports_enabled": "advanced exports", "custom_roles_enabled": "custom roles"}
    what = label or names.get(limit, limit)
    msg = (f"Your {plan} plan allows {maximum:g} {what}; you are using {current:g}. Upgrade to add more."
           if status == 402 else f"{what.capitalize()} are not included in the {plan} plan. Upgrade to enable them.")
    return HTTPException(status, {"code": "PLAN_LIMIT_REACHED", "limit": limit, "current": current, "max": maximum, "plan": plan,
                                  "message": msg, "upgrade_url": UPGRADE_PATH, "cta": "Upgrade plan"})


async def ensure_subscription(s: AsyncSession, org_id: str) -> None:
    await s.execute(text("""INSERT INTO org_subscriptions(org_id, plan_key, status, trial_ends_at)
                            VALUES (:o,'starter','trialing', now() + interval '14 days') ON CONFLICT (org_id) DO NOTHING"""), {"o": org_id})


async def get_org_plan(s: AsyncSession, org_id: str) -> dict[str, Any]:
    """Effective plan limits + subscription state for an org. Must run inside an open transaction."""
    await ensure_subscription(s, org_id)
    row = (await s.execute(text(f"""
        SELECT sub.status, sub.stripe_customer_id, sub.stripe_subscription_id, sub.current_period_end, sub.trial_ends_at, sub.plan_key AS subscribed_plan,
               pl.key,pl.name,pl.price_cents,pl.currency,pl.stripe_price_id,pl.max_active_seats,pl.max_github_repos,pl.max_storage_mb,
               pl.sync_interval_seconds,pl.advanced_exports_enabled,pl.custom_roles_enabled
        FROM org_subscriptions sub JOIN plans pl ON pl.key = sub.plan_key WHERE sub.org_id=:o"""), {"o": org_id})).mappings().one()
    d = dict(row)
    if d["status"] == "canceled":     # lapsed customers fall back to Starter limits (data is kept)
        st = (await s.execute(text(f"SELECT {PLAN_COLUMNS} FROM plans WHERE key='starter'"))).mappings().one()
        d.update(dict(st))
    return d


async def lock_org(s: AsyncSession, org_id: str) -> None:
    await s.execute(text("SELECT 1 FROM organizations WHERE id=:o FOR UPDATE"), {"o": org_id})


async def count_seats(s: AsyncSession, org_id: str, *, include_pending_invites: bool = True) -> int:
    n = (await s.execute(text("SELECT count(*) FROM users WHERE org_id=:o AND status IN ('active','invited')"), {"o": org_id})).scalar_one()
    if include_pending_invites:
        n += (await s.execute(text("SELECT count(*) FROM org_invites WHERE org_id=:o AND status='pending' AND expires_at>now()"), {"o": org_id})).scalar_one()
    return int(n)


async def enforce_seats(s: AsyncSession, org_id: str, adding: int = 1) -> None:
    await lock_org(s, org_id)
    plan = await get_org_plan(s, org_id)
    used = await count_seats(s, org_id)
    if used + adding > plan["max_active_seats"]:
        raise quota_error("max_active_seats", current=used, maximum=plan["max_active_seats"], plan=plan["name"])


async def count_repos(s: AsyncSession, org_id: str) -> int:
    return int((await s.execute(text("SELECT count(*) FROM collab_projects WHERE org_id=:o AND status<>'archived' AND github_owner IS NOT NULL AND github_repo IS NOT NULL"), {"o": org_id})).scalar_one())


async def enforce_repos(s: AsyncSession, org_id: str, adding: int = 1) -> None:
    await lock_org(s, org_id)
    plan = await get_org_plan(s, org_id)
    used = await count_repos(s, org_id)
    if used + adding > plan["max_github_repos"]:
        raise quota_error("max_github_repos", current=used, maximum=plan["max_github_repos"], plan=plan["name"])


async def storage_used_bytes(s: AsyncSession, org_id: str) -> int:
    files = (await s.execute(text("SELECT coalesce(sum(size_bytes),0) FROM collab_files WHERE org_id=:o"), {"o": org_id})).scalar_one()
    ev = (await s.execute(text("SELECT coalesce(sum(quantity),0) FROM usage_events WHERE org_id=:o AND kind='evidence_upload_bytes'"), {"o": org_id})).scalar_one()
    ru = (await s.execute(text("SELECT coalesce(sum(size_bytes),0) FROM report_uploads WHERE org_id=:o"), {"o": org_id})).scalar_one()
    return int(files) + int(ev) + int(ru)


async def enforce_storage(s: AsyncSession, org_id: str, adding_bytes: int) -> None:
    await lock_org(s, org_id)
    plan = await get_org_plan(s, org_id)
    used = await storage_used_bytes(s, org_id)
    cap = plan["max_storage_mb"] * 1024 * 1024
    if used + max(0, adding_bytes) > cap:
        raise quota_error("max_storage_mb", current=round(used / 1048576, 2), maximum=plan["max_storage_mb"], plan=plan["name"])


async def enforce_feature(s: AsyncSession, org_id: str, feature: str) -> None:
    if feature not in ("advanced_exports_enabled", "custom_roles_enabled"):
        raise ValueError(feature)
    plan = await get_org_plan(s, org_id)
    if not plan[feature]:
        raise quota_error(feature, current=0, maximum=0, plan=plan["name"], status=403)


async def record_usage(s: AsyncSession, org_id: str, kind: str, quantity: int = 1, meta: dict | None = None) -> None:
    await s.execute(text("INSERT INTO usage_events(org_id,kind,quantity,meta) VALUES (:o,:k,:q,CAST(:m AS jsonb))"),
                    {"o": org_id, "k": kind, "q": quantity, "m": json.dumps(meta or {})})


async def usage_snapshot(s: AsyncSession, org_id: str) -> dict[str, Any]:
    plan = await get_org_plan(s, org_id)
    seats = await count_seats(s, org_id)
    repos = await count_repos(s, org_id)
    used = await storage_used_bytes(s, org_id)
    return {"seats": {"used": seats, "max": plan["max_active_seats"]}, "github_repos": {"used": repos, "max": plan["max_github_repos"]},
            "storage_mb": {"used": round(used / 1048576, 2), "max": plan["max_storage_mb"]}}


# ── Stripe ──────────────────────────────────────────────────────────────────
def stripe_configured() -> bool:
    return bool(os.getenv("STRIPE_SECRET_KEY", "").strip())


def stripe_webhook_secret() -> str:
    return os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()


def verify_stripe_signature(secret: str, payload: bytes, header: str | None, tolerance: int = 300, now: float | None = None) -> bool:
    """Verify a `Stripe-Signature: t=…,v1=…` header (HMAC-SHA256 over `t.payload`) with replay tolerance."""
    if not secret or not header:
        return False
    parts: dict[str, list[str]] = {}
    for item in header.split(","):
        k, _, v = item.strip().partition("=")
        parts.setdefault(k, []).append(v)
    try:
        ts = int(parts.get("t", [""])[0])
    except ValueError:
        return False
    if abs((now or time.time()) - ts) > tolerance:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, sig) for sig in parts.get("v1", []))


def sign_stripe_payload(secret: str, payload: bytes, ts: int | None = None) -> str:
    """Test/sandbox helper that produces a valid Stripe-Signature header."""
    ts = ts or int(time.time())
    return f"t={ts},v1=" + hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()


def stripe_api(path: str, form: dict[str, Any]) -> dict[str, Any]:
    key = os.environ["STRIPE_SECRET_KEY"]
    flat: list[tuple[str, str]] = []

    def add(prefix: str, val: Any):
        if isinstance(val, dict):
            for k, v in val.items():
                add(f"{prefix}[{k}]", v)
        elif isinstance(val, list):
            for i, v in enumerate(val):
                add(f"{prefix}[{i}]", v)
        elif val is not None:
            flat.append((prefix, str(val)))

    for k, v in form.items():
        add(k, v)
    auth = base64.b64encode(f"{key}:".encode()).decode()
    req = urllib.request.Request(f"https://api.stripe.com/v1/{path}", data=urllib.parse.urlencode(flat).encode(),
                                 headers={"Authorization": f"Basic {auth}", "Content-Type": "application/x-www-form-urlencoded"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise HTTPException(502, f"Stripe rejected the request ({exc.code}).") from None
    except Exception:
        raise HTTPException(502, "Stripe is unreachable.") from None
