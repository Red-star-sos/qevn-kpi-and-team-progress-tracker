"""Plan & billing: plans, status/usage, Stripe Checkout + Customer Portal, idempotent signed webhooks."""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_principal, get_session, require_admin
from app.config import app_base_url, is_production
from app.domain.rbac import Principal
from app.services import billing as bl

router = APIRouter(prefix="/billing", tags=["billing"])
log = logging.getLogger("qevn.billing")


class CheckoutBody(BaseModel):
    plan_key: str = Field(pattern="^(starter|growth|enterprise)$")


async def _plans(s: AsyncSession):
    rows = (await s.execute(text(f"SELECT {bl.PLAN_COLUMNS},sort_order FROM plans ORDER BY sort_order"))).mappings().all()
    return [{k: v for k, v in dict(r).items() if k != "stripe_price_id"} for r in rows]


@router.get("/plans")
async def list_plans(p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        plans = await _plans(s)
        cur = await bl.get_org_plan(s, p.user.org_id)
    return {"plans": plans, "current_plan": cur["key"]}


@router.get("/status")
async def billing_status(p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        plan = await bl.get_org_plan(s, p.user.org_id)
        usage = await bl.usage_snapshot(s, p.user.org_id)
        plans = await _plans(s)
    return {
        "plan": {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in plan.items() if k not in ("stripe_customer_id", "stripe_subscription_id", "stripe_price_id")},
        "usage": usage, "plans": plans,
        "stripe_configured": bl.stripe_configured(),
        "sandbox": not bl.stripe_configured(),
        "has_customer": bool(plan.get("stripe_customer_id")),
    }


@router.post("/checkout")
async def checkout(b: CheckoutBody, p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        plan = (await s.execute(text("SELECT key,name,stripe_price_id FROM plans WHERE key=:k"), {"k": b.plan_key})).mappings().first()
        if not plan:
            raise HTTPException(404, "Unknown plan.")
        cur = await bl.get_org_plan(s, p.user.org_id)
    if not bl.stripe_configured():
        if is_production():
            raise HTTPException(503, "Billing is not configured on this server (STRIPE_SECRET_KEY).")
        # Local sandbox: switch plans instantly, clearly labelled as sandbox (no card, no Stripe).
        async with s.begin():
            await s.execute(text("""UPDATE org_subscriptions SET plan_key=:k, status='sandbox', updated_at=now() WHERE org_id=:o"""), {"k": b.plan_key, "o": p.user.org_id})
            await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:u,'billing.sandbox_plan_change','organization',:eid,CAST(:a AS jsonb))"),
                            {"o": p.user.org_id, "u": p.user.user_id, "eid": str(p.user.org_id), "a": json.dumps({"from": cur["key"], "to": b.plan_key})})
        return {"mode": "sandbox", "plan_key": b.plan_key, "checkout_url": None, "message": f"Sandbox mode: switched to {plan['name']} without a payment."}
    if b.plan_key == "starter":
        raise HTTPException(422, "Starter is the free plan; use the billing portal to cancel a paid subscription.")
    price = plan["stripe_price_id"] or os.getenv(f"STRIPE_PRICE_{b.plan_key.upper()}", "").strip()
    if not price:
        raise HTTPException(503, f"No Stripe price is configured for {plan['name']} (STRIPE_PRICE_{b.plan_key.upper()}).")
    form = {"mode": "subscription", "client_reference_id": p.user.org_id,
            "line_items": [{"price": price, "quantity": 1}],
            "metadata": {"org_id": p.user.org_id, "plan_key": b.plan_key},
            "subscription_data": {"metadata": {"org_id": p.user.org_id, "plan_key": b.plan_key}},
            "success_url": f"{app_base_url()}/plan-billing?checkout=success", "cancel_url": f"{app_base_url()}/plan-billing?checkout=cancelled"}
    if cur.get("stripe_customer_id"):
        form["customer"] = cur["stripe_customer_id"]
    sess = bl.stripe_api("checkout/sessions", form)
    return {"mode": "stripe", "checkout_url": sess.get("url"), "session_id": sess.get("id")}


@router.post("/portal")
async def portal(p: Principal = Depends(require_admin), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        cur = await bl.get_org_plan(s, p.user.org_id)
    if not bl.stripe_configured():
        if is_production():
            raise HTTPException(503, "Billing is not configured on this server (STRIPE_SECRET_KEY).")
        return {"mode": "sandbox", "portal_url": None, "message": "Sandbox mode: there is no Stripe customer portal. Switch plans from the plan cards."}
    if not cur.get("stripe_customer_id"):
        raise HTTPException(409, "No billing account yet. Subscribe to a paid plan first.")
    sess = bl.stripe_api("billing_portal/sessions", {"customer": cur["stripe_customer_id"], "return_url": f"{app_base_url()}/plan-billing"})
    return {"mode": "stripe", "portal_url": sess.get("url")}


def _ts(v) -> datetime | None:
    return datetime.fromtimestamp(int(v), tz=timezone.utc) if v else None


async def _apply_event(s: AsyncSession, event: dict) -> str | None:
    obj = (event.get("data") or {}).get("object") or {}
    et = event.get("type", "")
    meta = obj.get("metadata") or {}
    org_id = meta.get("org_id") or obj.get("client_reference_id")
    if et == "checkout.session.completed":
        if not org_id:
            return None
        plan_key = meta.get("plan_key")
        if plan_key and (await s.execute(text("SELECT 1 FROM plans WHERE key=:k"), {"k": plan_key})).scalar():
            await bl.ensure_subscription(s, org_id)
            await s.execute(text("""UPDATE org_subscriptions SET plan_key=:k, status='active', stripe_customer_id=:c, stripe_subscription_id=:sub, updated_at=now() WHERE org_id=:o"""),
                            {"k": plan_key, "c": obj.get("customer"), "sub": obj.get("subscription"), "o": org_id})
    elif et in ("customer.subscription.updated", "customer.subscription.deleted", "invoice.payment_failed", "invoice.paid"):
        cust = obj.get("customer")
        row = (await s.execute(text("SELECT org_id FROM org_subscriptions WHERE (CAST(:o AS uuid) IS NOT NULL AND org_id=CAST(:o AS uuid)) OR stripe_customer_id=:c LIMIT 1"),
                               {"o": org_id, "c": cust})).first()
        if not row:
            return None
        org_id = str(row[0])
        if et == "customer.subscription.deleted":
            await s.execute(text("UPDATE org_subscriptions SET status='canceled', updated_at=now() WHERE org_id=:o"), {"o": org_id})
        elif et == "invoice.payment_failed":
            await s.execute(text("UPDATE org_subscriptions SET status='past_due', updated_at=now() WHERE org_id=:o"), {"o": org_id})
        elif et == "invoice.paid":
            await s.execute(text("UPDATE org_subscriptions SET status='active', updated_at=now() WHERE org_id=:o AND status IN ('past_due','trialing')"), {"o": org_id})
        else:
            st = {"active": "active", "trialing": "trialing", "past_due": "past_due", "canceled": "canceled", "unpaid": "past_due"}.get(obj.get("status"), "active")
            await s.execute(text("""UPDATE org_subscriptions SET status=:st, current_period_end=:pe, updated_at=now() WHERE org_id=:o"""),
                            {"st": st, "pe": _ts(obj.get("current_period_end")), "o": org_id})
            if meta.get("plan_key") and (await s.execute(text("SELECT 1 FROM plans WHERE key=:k"), {"k": meta["plan_key"]})).scalar() and st != "canceled":
                await s.execute(text("UPDATE org_subscriptions SET plan_key=:k WHERE org_id=:o"), {"k": meta["plan_key"], "o": org_id})
    return str(org_id) if org_id else None


@router.post("/webhook")
async def stripe_webhook(request: Request, stripe_signature: str | None = Header(None, alias="Stripe-Signature"), s: AsyncSession = Depends(get_session)):
    raw = await request.body()
    secret = bl.stripe_webhook_secret()
    if secret:
        if not bl.verify_stripe_signature(secret, raw, stripe_signature):
            raise HTTPException(400, "Invalid Stripe signature.")
    elif is_production():
        raise HTTPException(503, "Stripe webhook secret is not configured.")
    # (local sandbox with no secret configured: unsigned events accepted so the flow can be exercised end to end)
    try:
        event = json.loads(raw.decode() or "{}")
        event_id = str(event["id"])
    except Exception:
        raise HTTPException(400, "Malformed Stripe event.")
    async with s.begin():
        inserted = (await s.execute(text("INSERT INTO stripe_events(stripe_event_id,event_type) VALUES (:i,:t) ON CONFLICT DO NOTHING"),
                                    {"i": event_id, "t": str(event.get("type", ""))[:120]})).rowcount
        if not inserted:
            return {"received": True, "duplicate": True}
        org_id = await _apply_event(s, event)
        if org_id:
            await s.execute(text("UPDATE stripe_events SET org_id=:o WHERE stripe_event_id=:i"), {"o": org_id, "i": event_id})
            await s.execute(text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after,source) VALUES (:o,NULL,'billing.stripe_event','organization',:eid,CAST(:a AS jsonb),'stripe')"),
                            {"o": org_id, "eid": str(org_id), "a": json.dumps({"type": event.get("type"), "event_id": event_id})})
    return {"received": True, "duplicate": False}
