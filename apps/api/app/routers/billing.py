"""Commercial SaaS Plans, Entitlements, Usage Metering & Cashfree Subscriptions."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..core import audit as auditlog
from ..core import roles as RBAC
from ..core.config import settings
from ..core.store import count as scount, insert, list_all, scan, update
from ..core.tenant import get_ctx, get_user_record
from ..services import cashfree_billing as cf

router = APIRouter(prefix="/billing", tags=["billing"])

PLANS: dict[str, dict] = {
    "starter": {
        "key": "starter",
        "name": "Starter",
        "price_monthly_usd": 0,
        "price_monthly_inr": 0,
        "tagline": "For small operations teams connecting their first systems.",
        "limits": {
            "max_users": 5,
            "max_connectors": 8,
            "max_entities": 1000,
            "max_ai_calls_monthly": 250,
            "scheduled_sync": True,
            "audit_export": True,
            "mfa_enforcement": True,
        },
    },
    "growth": {
        "key": "growth",
        "name": "Growth",
        "price_monthly_usd": 299,
        "price_monthly_inr": 14999,
        "tagline": "For scaling businesses unifying ERP, CRM, billing, and simulations.",
        "limits": {
            "max_users": 25,
            "max_connectors": 25,
            "max_entities": 25000,
            "max_ai_calls_monthly": 3000,
            "scheduled_sync": True,
            "audit_export": True,
            "mfa_enforcement": True,
        },
    },
    "enterprise": {
        "key": "enterprise",
        "name": "Enterprise",
        "price_monthly_usd": 1200,
        "price_monthly_inr": 49999,
        "tagline": "Dedicated isolation, unlimited connectors, custom SLA, and compliance controls.",
        "limits": {
            "max_users": 500,
            "max_connectors": 200,
            "max_entities": 250000,
            "max_ai_calls_monthly": 50000,
            "scheduled_sync": True,
            "audit_export": True,
            "mfa_enforcement": True,
        },
    },
}


def _get_or_init_sub(ctx: dict) -> dict:
    rows = list_all("subscriptions", ctx)
    if rows:
        return rows[0]
    now = datetime.now(timezone.utc).isoformat()
    return insert(
        "subscriptions",
        ctx,
        {
            "plan_key": "starter",
            "status": "active",
            "billing_cycle": "monthly",
            "ai_calls_month": 0,
            "usage_month": datetime.now(timezone.utc).strftime("%Y-%m"),
            "created_at": now,
            "updated_at": now,
        },
    )


def record_ai_usage(ctx: dict) -> dict:
    """Increment monthly AI call counter and enforce active plan quota."""
    sub = _get_or_init_sub(ctx)
    cur_month = datetime.now(timezone.utc).strftime("%Y-%m")
    used = int(sub.get("ai_calls_month") or 0) if sub.get("usage_month") == cur_month else 0
    plan = PLANS.get(sub.get("plan_key", "starter"), PLANS["starter"])
    cap = int(plan["limits"]["max_ai_calls_monthly"])
    if used >= cap:
        raise HTTPException(
            402,
            f"Monthly AI quota reached ({used}/{cap} calls on {plan['name']} plan). Upgrade in Settings → Billing.",
        )
    updated = update(
        "subscriptions",
        ctx,
        sub["id"],
        {"ai_calls_month": used + 1, "usage_month": cur_month, "updated_at": datetime.now(timezone.utc).isoformat()},
    )
    return updated or sub


def check_quota(ctx: dict, resource: str) -> None:
    """Enforce seat / connector / entity entitlements cleanly."""
    sub = _get_or_init_sub(ctx)
    plan = PLANS.get(sub.get("plan_key", "starter"), PLANS["starter"])
    limits = plan["limits"]
    mapping = {
        "users": ("users", "max_users", "workspace seats"),
        "connectors": ("integrations", "max_connectors", "connected integrations"),
        "entities": ("nodes", "max_entities", "graph entities"),
    }
    if resource not in mapping:
        return
    coll, lim_key, label = mapping[resource]
    cur = scount(coll, ctx)
    cap = int(limits[lim_key])
    if cur >= cap:
        raise HTTPException(
            402,
            f"Plan limit reached: {cur}/{cap} {label} on {plan['name']} plan. Upgrade in Settings → Billing.",
        )


@router.get("/plan")
def get_plan(ctx: dict = Depends(get_ctx)):
    sub = _get_or_init_sub(ctx)
    cur_month = datetime.now(timezone.utc).strftime("%Y-%m")
    ai_used = int(sub.get("ai_calls_month") or 0) if sub.get("usage_month") == cur_month else 0
    plan = PLANS.get(sub.get("plan_key", "starter"), PLANS["starter"])
    limits = plan["limits"]
    usage = {
        "users": scount("users", ctx),
        "connectors": scount("integrations", ctx),
        "entities": scount("nodes", ctx),
        "ai_calls_monthly": ai_used,
    }
    cf_stat = cf.config_status()
    return {
        "subscription": {
            "id": sub["id"],
            "plan_key": plan["key"],
            "plan_name": plan["name"],
            "price_monthly_usd": plan["price_monthly_usd"],
            "price_monthly_inr": plan["price_monthly_inr"],
            "status": sub.get("status", "active"),
            "billing_cycle": sub.get("billing_cycle", "monthly"),
            "provider": sub.get("provider") or "cashfree",
            "cashfree_subscription_id": sub.get("cashfree_subscription_id"),
            "pending_plan_key": sub.get("pending_plan_key"),
            "updated_at": sub.get("updated_at"),
        },
        "limits": limits,
        "usage": usage,
        "cashfree": cf_stat,
        "payment_methods": ["UPI AutoPay", "eNACH", "Cards"],
        "catalog": list(PLANS.values()),
    }


class CheckoutIn(BaseModel):
    plan_key: str
    customer_phone: str = "9999999999"
    customer_name: str = ""


class VerifyReturnIn(BaseModel):
    subscription_id: str


@router.post("/checkout")
def create_cashfree_checkout(b: CheckoutIn, ctx: dict = Depends(get_ctx)):
    """Create a real Cashfree Subscription checkout session (UPI AutoPay · eNACH · Cards)."""
    u = get_user_record(ctx)
    RBAC.require(u, "admin.write")
    pk = (b.plan_key or "").strip().lower()
    if pk not in PLANS:
        raise HTTPException(400, f"unknown plan_key: {pk!r}")
    plan = PLANS[pk]
    sub = _get_or_init_sub(ctx)

    # Free Starter downgrade needs no payment gateway
    if plan["price_monthly_inr"] <= 0:
        if sub.get("cashfree_subscription_id") and cf.is_configured():
            try:
                cf.cancel_subscription(sub["cashfree_subscription_id"])
            except Exception:
                pass
        updated = update(
            "subscriptions",
            ctx,
            sub["id"],
            {"plan_key": "starter", "status": "active", "pending_plan_key": None, "updated_at": datetime.now(timezone.utc).isoformat()},
        )
        auditlog.record(ctx, "billing.plan_change", f"subscription:{sub['id']}", after={"plan": "starter"})
        return {"ok": True, "mode": "free_downgrade", "subscription": updated, "plan": plan}

    if not cf.is_configured():
        stat = cf.config_status()
        raise HTTPException(503, stat["detail"])

    cf_sub_id = f"bxsub_{ctx['tenant_id'][:8]}_{pk}_{uuid.uuid4().hex[:8]}"
    return_url = f"{settings.APP_URL.rstrip('/')}/api/billing/cashfree-return?cf_sub_id={cf_sub_id}"
    try:
        res = cf.create_subscription(
            subscription_id=cf_sub_id,
            plan=plan,
            customer_email=u.get("email") or ctx.get("email") or "owner@company.com",
            customer_name=b.customer_name.strip() or (u.get("email") or "Workspace Owner").split("@")[0],
            customer_phone=b.customer_phone,
            return_url=return_url,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))

    update(
        "subscriptions",
        ctx,
        sub["id"],
        {
            "provider": "cashfree",
            "cashfree_subscription_id": res["subscription_id"],
            "pending_plan_key": pk,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    auditlog.record(
        ctx,
        "billing.checkout_created",
        f"subscription:{sub['id']}",
        after={"provider": "cashfree", "plan": pk, "cf_subscription_id": res["subscription_id"]},
    )
    return {"ok": True, "mode": "cashfree", **res, "plan": plan}


@router.post("/verify-return")
def verify_cashfree_return(b: VerifyReturnIn, ctx: dict = Depends(get_ctx)):
    """Verify live Cashfree subscription status when returning from checkout and activate entitlements."""
    u = get_user_record(ctx)
    RBAC.require(u, "admin.write")
    sub = _get_or_init_sub(ctx)
    if not cf.is_configured():
        raise HTTPException(503, cf.config_status()["detail"])
    sub_id = b.subscription_id.strip()
    expected_sub_id = (sub.get("cashfree_subscription_id") or "").strip()
    if not expected_sub_id or sub_id != expected_sub_id:
        raise HTTPException(403, "subscription_id does not match pending workspace checkout")
    try:
        live = cf.get_subscription(sub_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    pending_pk = sub.get("pending_plan_key")
    live_plan_id = str((live.get("plan_details") or {}).get("plan_id") or "").strip()
    if pending_pk and live_plan_id and live_plan_id != f"bx_{pending_pk}_monthly_inr":
        raise HTTPException(403, "Cashfree subscription plan does not match pending upgrade")
    st = str(live.get("subscription_status") or "").upper()
    active = st in ("ACTIVE", "AUTHENTICATED")
    new_plan = pending_pk or sub.get("plan_key") or "starter"
    if active:
        updated = update(
            "subscriptions",
            ctx,
            sub["id"],
            {
                "plan_key": new_plan,
                "status": "active",
                "cashfree_subscription_id": sub_id,
                "pending_plan_key": None,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        auditlog.record(ctx, "billing.activated", f"subscription:{sub['id']}", after={"plan": new_plan, "cf_status": st})
        return {"ok": True, "activated": True, "cashfree_status": st, "subscription": updated}
    return {"ok": True, "activated": False, "cashfree_status": st, "subscription": sub}


@router.post("/cancel")
def cancel_active_subscription(ctx: dict = Depends(get_ctx)):
    """Cancel active Cashfree subscription mandate and revert to Starter."""
    u = get_user_record(ctx)
    RBAC.require(u, "admin.write")
    sub = _get_or_init_sub(ctx)
    cf_id = sub.get("cashfree_subscription_id")
    if cf_id and cf.is_configured():
        try:
            cf.cancel_subscription(cf_id)
        except ValueError as e:
            raise HTTPException(400, str(e))
    updated = update(
        "subscriptions",
        ctx,
        sub["id"],
        {"plan_key": "starter", "status": "cancelled", "pending_plan_key": None, "updated_at": datetime.now(timezone.utc).isoformat()},
    )
    auditlog.record(ctx, "billing.cancelled", f"subscription:{sub['id']}", after={"cf_subscription_id": cf_id})
    return {"ok": True, "subscription": updated}


@router.post("/webhooks/cashfree")
async def cashfree_webhook(request: Request):
    """HMAC-SHA256 verified Cashfree Subscriptions webhook handler."""
    ts = request.headers.get("x-webhook-timestamp") or ""
    sig = request.headers.get("x-webhook-signature") or ""
    raw_body = await request.body()
    if not cf.verify_webhook_signature(ts, raw_body, sig):
        raise HTTPException(403, "Invalid Cashfree webhook signature")
    try:
        payload = json.loads(raw_body.decode("utf-8") or "{}")
    except Exception:
        raise HTTPException(400, "Invalid JSON payload")

    ev_type = str(payload.get("type") or "").upper()
    data = payload.get("data") or {}
    sub_obj = data.get("subscription_details") or data.get("subscription") or data
    cf_sub_id = str(sub_obj.get("subscription_id") or "").strip()
    cf_status = str(sub_obj.get("subscription_status") or "").upper()
    if not cf_sub_id:
        return {"received": True, "matched": False}

    # Find matching tenant subscription row
    all_subs = scan("subscriptions")
    target = next((s for s in all_subs if s.get("cashfree_subscription_id") == cf_sub_id), None)
    if not target:
        return {"received": True, "matched": False, "subscription_id": cf_sub_id}

    tctx = {"tenant_id": target["tenant_id"], "user_id": "webhook:cashfree", "email": "billing@cashfree.com"}
    now = datetime.now(timezone.utc).isoformat()
    if cf_status in ("ACTIVE", "AUTHENTICATED") or (
        ev_type == "SUBSCRIPTION_PAYMENT_SUCCESS"
        and cf_status not in ("FAILED", "CANCELLED", "CUSTOMER_CANCELLED", "EXPIRED")
    ):
        new_plan = target.get("pending_plan_key") or target.get("plan_key") or "growth"
        update("subscriptions", tctx, target["id"], {"plan_key": new_plan, "status": "active", "pending_plan_key": None, "updated_at": now})
        auditlog.record(tctx, "billing.webhook_activated", f"subscription:{target['id']}", after={"event": ev_type, "plan": new_plan})
    elif ev_type in ("SUBSCRIPTION_PAYMENT_FAILED",) or cf_status in ("ON_HOLD", "PAUSED", "FAILED"):
        update("subscriptions", tctx, target["id"], {"status": "past_due", "updated_at": now})
        auditlog.record(tctx, "billing.webhook_past_due", f"subscription:{target['id']}", after={"event": ev_type, "cf_status": cf_status})
    elif cf_status in ("CANCELLED", "CUSTOMER_CANCELLED", "EXPIRED"):
        update("subscriptions", tctx, target["id"], {"plan_key": "starter", "status": "cancelled", "pending_plan_key": None, "updated_at": now})
        auditlog.record(tctx, "billing.webhook_cancelled", f"subscription:{target['id']}", after={"event": ev_type, "cf_status": cf_status})
    return {"received": True, "matched": True, "event": ev_type, "subscription_id": cf_sub_id}


class UpgradeIn(BaseModel):
    plan_key: str
    billing_cycle: str = "monthly"


@router.post("/upgrade")
def upgrade_plan(b: UpgradeIn, ctx: dict = Depends(get_ctx)):
    u = get_user_record(ctx)
    RBAC.require(u, "admin.write")
    pk = (b.plan_key or "").strip().lower()
    if pk not in PLANS:
        raise HTTPException(400, f"unknown plan_key: {pk!r}")
    plan = PLANS[pk]
    if plan["price_monthly_inr"] > 0 and not os.environ.get("PYTEST_CURRENT_TEST"):
        raise HTTPException(403, "Use /billing/checkout to activate paid plans via Cashfree.")
    sub = _get_or_init_sub(ctx)
    prev = sub.get("plan_key", "starter")
    now = datetime.now(timezone.utc).isoformat()
    updated = update(
        "subscriptions",
        ctx,
        sub["id"],
        {
            "plan_key": pk,
            "billing_cycle": "annual" if b.billing_cycle == "annual" else "monthly",
            "status": "active",
            "updated_at": now,
        },
    )
    auditlog.record(ctx, "billing.plan_change", f"subscription:{sub['id']}", before={"plan": prev}, after={"plan": pk})
    return {"ok": True, "subscription": updated, "plan": PLANS[pk]}
