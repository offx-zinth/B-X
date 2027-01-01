"""Composio v3 Managed OAuth & Connected Account Bridge for B-X Nexus.

Provides true 1-click customer OAuth via Composio Connect Links
(`https://connect.composio.dev/link/...`) with zero customer API-key hunting
and zero per-provider OAuth app registration for managed toolkits:
- Stripe (`stripe`)
- HubSpot (`hubspot`)
- Zoho CRM (`zoho`)
- QuickBooks Online (`quickbooks`)
- Salesforce (`salesforce`)
- Slack (`slack`)

Also automatically picks up any custom Auth Config created in the Composio
dashboard (e.g. for `shopify` or `xero`).
"""
from __future__ import annotations

import os
import re
from typing import Any

import httpx

from ..core.config import settings

COMPOSIO_BASE = "https://backend.composio.dev/api/v3"
TIMEOUT = httpx.Timeout(15.0, connect=8.0)

# Map B-X Nexus provider keys -> Composio v3 toolkit slugs
BX_TO_COMPOSIO_SLUG: dict[str, str] = {
    "stripe": "stripe",
    "hubspot": "hubspot",
    "zoho_crm": "zoho",
    "quickbooks": "quickbooks",
    "salesforce": "salesforce",
    "slack": "slack",
    "shopify": "shopify",
    "xero": "xero",
}

# Toolkits confirmed to support Composio-managed OAuth2 out of the box
COMPOSIO_MANAGED_KEYS: set[str] = {
    "stripe",
    "hubspot",
    "zoho_crm",
    "quickbooks",
    "salesforce",
    "slack",
}

_AUTH_CONFIG_CACHE: dict[str, str] = {}


def api_key() -> str:
    return (settings.COMPOSIO_API_KEY or os.environ.get("COMPOSIO_API_KEY", "")).strip()


def is_enabled() -> bool:
    return bool(api_key())


def supports_1click(provider_key: str) -> bool:
    """Return True if Composio can issue a live 1-click Connect Link for this provider."""
    if not is_enabled():
        return False
    return provider_key in COMPOSIO_MANAGED_KEYS or provider_key in _AUTH_CONFIG_CACHE


def _headers() -> dict[str, str]:
    k = api_key()
    if not k:
        raise ValueError("COMPOSIO_API_KEY is not configured")
    return {"x-api-key": k, "Content-Type": "application/json"}


def ensure_auth_config(provider_key: str) -> str:
    """Find or create a Composio Auth Config ID for the given B-X provider."""
    slug = BX_TO_COMPOSIO_SLUG.get(provider_key)
    if not slug:
        raise ValueError(f"Provider {provider_key} is not mapped to a Composio toolkit")
    if provider_key in _AUTH_CONFIG_CACHE:
        return _AUTH_CONFIG_CACHE[provider_key]

    with httpx.Client(timeout=TIMEOUT) as client:
        r = client.get(f"{COMPOSIO_BASE}/auth_configs", params={"limit": 100}, headers=_headers())
        if r.status_code != 200:
            raise ValueError(f"Composio auth_configs lookup failed (HTTP {r.status_code})")
        items = r.json().get("items") or []
        # Prefer custom white-labeled auth_config first if user configured one, else managed
        matches = [i for i in items if (i.get("toolkit") or {}).get("slug") == slug and not i.get("is_disabled")]
        if matches:
            matches.sort(key=lambda i: (0 if not i.get("is_composio_managed") else 1))
            ac_id = str(matches[0]["id"])
            _AUTH_CONFIG_CACHE[provider_key] = ac_id
            return ac_id

        if provider_key not in COMPOSIO_MANAGED_KEYS:
            raise ValueError(
                f"{provider_key} requires a custom OAuth Auth Config in your Composio dashboard "
                f"(Composio does not provide a default managed OAuth app for {slug})."
            )

        cr = client.post(
            f"{COMPOSIO_BASE}/auth_configs",
            headers=_headers(),
            json={"toolkit": {"slug": slug}, "auth_config": {"type": "use_composio_managed_auth"}},
        )
        if cr.status_code not in (200, 201):
            raise ValueError(f"Could not create Composio managed auth_config for {slug} (HTTP {cr.status_code}): {cr.text[:160]}")
        body = cr.json()
        ac_id = str((body.get("auth_config") or body).get("id") or "")
        if not ac_id:
            raise ValueError(f"Composio returned no auth_config id for {slug}")
        _AUTH_CONFIG_CACHE[provider_key] = ac_id
        return ac_id


def create_connect_link(provider_key: str, *, tenant_id: str, callback_url: str) -> dict[str, Any]:
    """Generate a live 1-click Composio Connect Link URL scoped to this tenant."""
    ac_id = ensure_auth_config(provider_key)
    with httpx.Client(timeout=TIMEOUT) as client:
        r = client.post(
            f"{COMPOSIO_BASE}/connected_accounts/link",
            headers=_headers(),
            json={
                "user_id": f"bx_tenant_{tenant_id}",
                "auth_config_id": ac_id,
                "callback_url": callback_url,
            },
        )
        if r.status_code not in (200, 201):
            raise ValueError(f"Composio Connect Link creation failed (HTTP {r.status_code}): {r.text[:180]}")
        data = r.json()
        url = str(data.get("redirect_url") or "")
        ca_id = str(data.get("connected_account_id") or "")
        if not url or not ca_id:
            raise ValueError("Composio returned an incomplete Connect Link response")
        return {
            "redirect_url": url,
            "connected_account_id": ca_id,
            "link_token": str(data.get("link_token") or ""),
            "expires_at": data.get("expires_at"),
            "auth_config_id": ac_id,
        }


def fetch_connected_account(connected_account_id: str) -> dict[str, Any]:
    """Retrieve an ACTIVE Composio connected account and extract live OAuth tokens for B-X sync."""
    ca_id = (connected_account_id or "").strip()
    if not ca_id:
        raise ValueError("connected_account_id is required")
    if not re.match(r"^[A-Za-z0-9_-]+$", ca_id):
        raise ValueError("Invalid connected_account_id")
    with httpx.Client(timeout=TIMEOUT) as client:
        r = client.get(f"{COMPOSIO_BASE}/connected_accounts/{ca_id}", headers=_headers())
        if r.status_code != 200:
            raise ValueError(f"Composio connected account lookup failed (HTTP {r.status_code}): {r.text[:160]}")
        data = r.json()

    status = str(data.get("status") or "").upper()
    val = (data.get("state") or {}).get("val") or {}
    params = data.get("params") or {}
    access_token = str(val.get("access_token") or data.get("access_token") or "").strip()
    refresh_token = str(val.get("refresh_token") or "").strip()

    cfg: dict[str, Any] = {
        "auth_mode": "composio_oauth",
        "composio_account_id": ca_id,
    }
    if access_token:
        cfg["access_token"] = access_token
        cfg["api_key"] = access_token
    if refresh_token:
        cfg["refresh_token"] = refresh_token
    # Provider-specific metadata from Composio OAuth handshake
    if val.get("api_domain"):
        cfg["api_domain"] = str(val["api_domain"])
    if val.get("instance_url"):
        cfg["instance_url"] = str(val["instance_url"])
    realm = val.get("realmId") or val.get("realm_id") or params.get("realmId") or params.get("realm_id")
    if realm:
        cfg["realm_id"] = str(realm)
    if val.get("stripe_user_id"):
        cfg["stripe_user_id"] = str(val["stripe_user_id"])
    if val.get("shop") or params.get("shop"):
        cfg["shop_domain"] = str(val.get("shop") or params.get("shop"))

    tk_raw = data.get("toolkit")
    if isinstance(tk_raw, dict):
        toolkit_slug = str(tk_raw.get("slug") or "")
    elif isinstance(tk_raw, str):
        toolkit_slug = tk_raw
    else:
        toolkit_slug = ""

    return {
        "id": ca_id,
        "status": status,
        "active": status == "ACTIVE" and bool(access_token),
        "toolkit": toolkit_slug,
        "user_id": data.get("user_id") or "",
        "config": cfg,
    }
