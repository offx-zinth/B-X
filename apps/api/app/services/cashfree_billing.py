"""Cashfree Subscriptions Payment Gateway Service for B-X Nexus.

Supports UPI AutoPay, eNACH, and Cards via Cashfree PG Subscriptions REST API
(`https://sandbox.cashfree.com/pg` / `https://api.cashfree.com/pg`) with
cryptographic HMAC-SHA256 webhook verification on raw request bodies.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import math
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from ..core.config import settings

TIMEOUT = httpx.Timeout(15.0, connect=8.0)


def _creds() -> tuple[str, str, str, str]:
    cid = (settings.CASHFREE_CLIENT_ID or os.environ.get("CASHFREE_CLIENT_ID", "")).strip()
    csec = (settings.CASHFREE_CLIENT_SECRET or os.environ.get("CASHFREE_CLIENT_SECRET", "")).strip()
    env = (settings.CASHFREE_ENV or os.environ.get("CASHFREE_ENV", "sandbox")).strip().lower()
    api_ver = (settings.CASHFREE_API_VERSION or "2025-01-01").strip()
    return cid, csec, env, api_ver


def is_configured() -> bool:
    cid, csec, _, _ = _creds()
    return bool(cid and csec and cid != csec)


def config_status() -> dict[str, Any]:
    cid, csec, env, _ = _creds()
    norm_env = "production" if env in ("production", "prod") else env
    if cid and not csec:
        note = "Cashfree Client ID is set, but CASHFREE_CLIENT_SECRET (cfsk_...) is still needed to launch live checkout."
    elif cid and csec and cid == csec:
        note = "CASHFREE_CLIENT_SECRET matches Client ID — paste your actual cfsk_... Secret Key from Cashfree Developers → API Keys."
    elif cid and csec:
        note = f"Cashfree Subscriptions live ({norm_env} mode · UPI AutoPay, eNACH & Cards)."
    else:
        note = "Set CASHFREE_CLIENT_ID and CASHFREE_CLIENT_SECRET in .env to enable Cashfree Subscriptions."
    return {
        "configured": is_configured(),
        "env": norm_env,
        "has_client_id": bool(cid),
        "has_valid_secret": bool(csec and csec != cid),
        "detail": note,
    }


def _base_url() -> str:
    _, _, env, _ = _creds()
    return "https://api.cashfree.com/pg" if env in ("production", "prod") else "https://sandbox.cashfree.com/pg"


def _headers() -> dict[str, str]:
    cid, csec, _, api_ver = _creds()
    if not (cid and csec):
        raise ValueError("Cashfree Client ID and Client Secret are required")
    if cid == csec:
        raise ValueError("Cashfree Client Secret cannot be identical to Client ID — use your cfsk_... Secret Key")
    return {
        "accept": "application/json",
        "content-type": "application/json",
        "x-api-version": api_ver,
        "x-client-id": cid,
        "x-client-secret": csec,
    }


def ensure_plan(plan: dict[str, Any]) -> str:
    """Idempotently ensure a Cashfree recurring plan exists for a B-X tier."""
    plan_id = f"bx_{plan['key']}_monthly_inr"
    amount = float(plan.get("price_monthly_inr") or 0)
    if amount <= 0:
        return plan_id
    payload = {
        "plan_id": plan_id,
        "plan_name": f"B-X Nexus {plan['name']} Monthly",
        "plan_type": "PERIODIC",
        "plan_currency": "INR",
        "plan_recurring_amount": amount,
        "plan_max_amount": amount,
        "plan_interval_type": "MONTH",
        "plan_intervals": 1,
        "plan_max_cycles": 60,
        "plan_note": plan.get("tagline") or f"B-X Nexus {plan['name']} Plan",
    }
    with httpx.Client(timeout=TIMEOUT) as client:
        r = client.post(f"{_base_url()}/plans", json=payload, headers=_headers())
        # 200/201 created, 409 already exists -> both are valid!
        if r.status_code not in (200, 201, 409):
            body = r.json() if "json" in r.headers.get("content-type", "") else {}
            msg = body.get("message") or r.text[:180]
            if "already exist" not in str(msg).lower():
                raise ValueError(f"Cashfree plan setup failed (HTTP {r.status_code}): {msg}")
    return plan_id


def create_subscription(
    *,
    subscription_id: str,
    plan: dict[str, Any],
    customer_email: str,
    customer_name: str,
    customer_phone: str,
    return_url: str,
) -> dict[str, Any]:
    """Create a Cashfree recurring subscription supporting UPI AutoPay, eNACH, and Cards."""
    plan_id = ensure_plan(plan)
    phone_digits = re.sub(r"[^0-9]", "", customer_phone or "")[-10:]
    if len(phone_digits) != 10:
        phone_digits = "9999999999"

    payload = {
        "subscription_id": subscription_id,
        "plan_details": {"plan_id": plan_id},
        "customer_details": {
            "customer_name": (customer_name or "Workspace Owner")[:80],
            "customer_email": customer_email,
            "customer_phone": phone_digits,
        },
        "authorization_details": {
            "authorization_amount": 1.0,
            "authorization_amount_refund": True,
            "payment_methods": ["upi", "enach", "card"],
        },
        "subscription_meta": {
            "return_url": return_url,
            "notification_channel": ["EMAIL"],
        },
        "subscription_expiry_time": (datetime.now(timezone.utc) + timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    with httpx.Client(timeout=TIMEOUT) as client:
        r = client.post(f"{_base_url()}/subscriptions", json=payload, headers=_headers())
        body = r.json() if "json" in r.headers.get("content-type", "") else {}
        if r.status_code not in (200, 201):
            raise ValueError(f"Cashfree subscription creation failed (HTTP {r.status_code}): {body.get('message') or r.text[:180]}")

    _, _, env, _ = _creds()
    auth_details = body.get("authorization_details") or body.get("authorisation_details") or {}
    return {
        "subscription_id": body.get("subscription_id") or subscription_id,
        "cf_subscription_id": body.get("cf_subscription_id"),
        "subscription_session_id": body.get("subscription_session_id") or "",
        "authorization_url": auth_details.get("authorization_url")
        or auth_details.get("authorisation_url")
        or body.get("authorization_url")
        or "",
        "status": body.get("subscription_status") or "INITIALIZED",
        "env": "production" if env in ("production", "prod") else env,
    }


def get_subscription(subscription_id: str) -> dict[str, Any]:
    with httpx.Client(timeout=TIMEOUT) as client:
        r = client.get(f"{_base_url()}/subscriptions/{subscription_id}", headers=_headers())
        body = r.json() if "json" in r.headers.get("content-type", "") else {}
        if r.status_code != 200:
            raise ValueError(f"Cashfree subscription lookup failed (HTTP {r.status_code}): {body.get('message') or r.text[:160]}")
        return body


def cancel_subscription(subscription_id: str) -> dict[str, Any]:
    with httpx.Client(timeout=TIMEOUT) as client:
        r = client.post(
            f"{_base_url()}/subscriptions/{subscription_id}/manage",
            json={"subscription_id": subscription_id, "action": "CANCEL"},
            headers=_headers(),
        )
        body = r.json() if "json" in r.headers.get("content-type", "") else {}
        if r.status_code not in (200, 201):
            raise ValueError(f"Cashfree cancel failed (HTTP {r.status_code}): {body.get('message') or r.text[:160]}")
        return body


def verify_webhook_signature(timestamp: str, raw_body: bytes, received_signature: str) -> bool:
    """Verify Cashfree HMAC-SHA256 webhook signature over `timestamp + raw_body`."""
    _, csec, _, _ = _creds()
    if not csec or not timestamp or not received_signature:
        return False
    ts_str = timestamp.strip()
    try:
        ts_val = float(ts_str)
    except ValueError:
        ts_val = None
    if ts_val is not None:
        if not math.isfinite(ts_val):
            return False
        if ts_val > 1e12:
            ts_val = ts_val / 1000.0
        if abs(time.time() - ts_val) > 300.0:
            return False
    msg = timestamp.encode("utf-8") + raw_body
    digest = hmac.new(csec.encode("utf-8"), msg=msg, digestmod=hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, received_signature.strip())
