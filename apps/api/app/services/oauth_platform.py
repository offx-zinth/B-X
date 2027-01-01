"""Platform-Owned 1-Click OAuth Service for B-X Nexus.

Customers never hunt for client IDs, client secrets, or developer keys.
B-X Nexus owns one OAuth application per SaaS provider via server environment
variables (`OAUTH_<PROVIDER>_CLIENT_ID` / `OAUTH_<PROVIDER>_CLIENT_SECRET`),
signs CSRF-proof `state` tokens bound to `(tenant_id, user_id, provider_key)`,
exchanges authorization codes server-side, stores tokens AES-256-GCM encrypted,
and automatically triggers an initial sync into the unified business ledger.

In non-production / demo environments where a platform OAuth app has not yet
been registered, an instant 1-click Sandbox Connect mode lets prospective
buyers experience the full end-to-end onboarding & ledger reconciliation flow
with zero credential friction.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from typing import Any
from urllib.parse import quote_plus, urlencode

import httpx

from ..core.config import settings
from . import composio_oauth

STATE_TTL_SECONDS = 900  # 15 minutes
_CONSUMED_NONCES: dict[str, float] = {}
_NONCE_LOCK = threading.Lock()
_SHOP_DOMAIN_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\.myshopify\.com$", re.IGNORECASE)
_ZOHO_ACCOUNTS_RE = re.compile(r"^https://accounts\.zoho\.(com|eu|in|com\.au|jp|ca|com\.cn)$", re.IGNORECASE)

OAUTH_PROVIDERS: dict[str, dict[str, Any]] = {
    "shopify": {
        "key": "shopify",
        "name": "Shopify",
        "category": "Commerce & Inventory",
        "tagline": "Products, live SKU stock, customer orders, and fulfillment demand",
        "entities": ["Product", "Inventory", "Order", "Customer"],
        "requires_shop_domain": True,
        "scopes": "read_products,read_inventory,read_orders,read_customers",
        "client_id_attr": "OAUTH_SHOPIFY_CLIENT_ID",
        "client_secret_attr": "OAUTH_SHOPIFY_CLIENT_SECRET",
    },
    "stripe": {
        "key": "stripe",
        "name": "Stripe",
        "category": "Billing & Payments",
        "tagline": "Invoices, collected cash, open receivables, and customer billing",
        "entities": ["Customer", "Order", "Payment", "Revenue"],
        "requires_shop_domain": False,
        "scopes": "read_only",
        "authorize_url": "https://connect.stripe.com/oauth/authorize",
        "token_url": "https://connect.stripe.com/oauth/token",
        "client_id_attr": "OAUTH_STRIPE_CLIENT_ID",
        "client_secret_attr": "OAUTH_STRIPE_CLIENT_SECRET",
    },
    "hubspot": {
        "key": "hubspot",
        "name": "HubSpot",
        "category": "CRM & Pipeline",
        "tagline": "Companies, contacts, closed-won deals, and active sales pipeline",
        "entities": ["Customer", "Order", "Demand", "Revenue"],
        "requires_shop_domain": False,
        "scopes": "crm.objects.companies.read crm.objects.deals.read crm.objects.contacts.read",
        "authorize_url": "https://app.hubspot.com/oauth/authorize",
        "token_url": "https://api.hubapi.com/oauth/v1/token",
        "client_id_attr": "OAUTH_HUBSPOT_CLIENT_ID",
        "client_secret_attr": "OAUTH_HUBSPOT_CLIENT_SECRET",
    },
    "zoho_crm": {
        "key": "zoho_crm",
        "name": "Zoho CRM",
        "category": "CRM & Vendors",
        "tagline": "Accounts, deal pipeline, purchase vendors, and regional sales",
        "entities": ["Customer", "Supplier", "Order", "Revenue"],
        "requires_shop_domain": False,
        "scopes": "ZohoCRM.modules.accounts.READ,ZohoCRM.modules.deals.READ,ZohoCRM.modules.vendors.READ",
        "authorize_url": "https://accounts.zoho.com/oauth/v2/auth",
        "token_url": "https://accounts.zoho.com/oauth/v2/token",
        "client_id_attr": "OAUTH_ZOHO_CLIENT_ID",
        "client_secret_attr": "OAUTH_ZOHO_CLIENT_SECRET",
    },
    "quickbooks": {
        "key": "quickbooks",
        "name": "QuickBooks Online",
        "category": "Accounting & Ledger",
        "tagline": "Invoices, open receivables, vendor bills, COGS, and inventory items",
        "entities": ["Customer", "Supplier", "Payment", "Cost", "Revenue"],
        "requires_shop_domain": False,
        "scopes": "com.intuit.quickbooks.accounting",
        "authorize_url": "https://appcenter.intuit.com/connect/oauth2",
        "token_url": "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer",
        "client_id_attr": "OAUTH_QUICKBOOKS_CLIENT_ID",
        "client_secret_attr": "OAUTH_QUICKBOOKS_CLIENT_SECRET",
    },
    "xero": {
        "key": "xero",
        "name": "Xero",
        "category": "Accounting & Ledger",
        "tagline": "Receivables, payables, reconciled invoices, and margin accounts",
        "entities": ["Customer", "Payment", "Cost", "Revenue", "Margin"],
        "requires_shop_domain": False,
        "scopes": "offline_access accounting.transactions.read accounting.contacts.read accounting.settings.read",
        "authorize_url": "https://login.xero.com/identity/connect/authorize",
        "token_url": "https://identity.xero.com/connect/token",
        "client_id_attr": "OAUTH_XERO_CLIENT_ID",
        "client_secret_attr": "OAUTH_XERO_CLIENT_SECRET",
    },
}


def _platform_creds(provider_key: str) -> tuple[str, str]:
    spec = OAUTH_PROVIDERS.get(provider_key)
    if not spec:
        raise ValueError(f"Unsupported OAuth provider: {provider_key}")
    cid = (getattr(settings, spec["client_id_attr"], "") or os.environ.get(spec["client_id_attr"], "")).strip()
    csec = (getattr(settings, spec["client_secret_attr"], "") or os.environ.get(spec["client_secret_attr"], "")).strip()
    return cid, csec


def is_direct_oauth_configured(provider_key: str) -> bool:
    cid, csec = _platform_creds(provider_key)
    return bool(cid and csec)


def is_platform_configured(provider_key: str) -> bool:
    return is_direct_oauth_configured(provider_key) or composio_oauth.supports_1click(provider_key)


def oauth_engine_for(provider_key: str) -> str:
    if is_direct_oauth_configured(provider_key):
        return "direct"
    if composio_oauth.supports_1click(provider_key):
        return "composio"
    return "sandbox"


def redirect_uri_for(return_path: str = "/onboarding") -> str:
    base = (settings.OAUTH_REDIRECT_BASE_URL or settings.APP_URL or "http://localhost:3000").strip().rstrip("/")
    path = return_path if return_path.startswith("/") else f"/{return_path}"
    return f"{base}{path}"


def _state_secret() -> bytes:
    key = (settings.SECRET_ENCRYPTION_KEY or settings.JWT_SECRET or "dev-secret-change-me").encode("utf-8")
    return hashlib.sha256(b"bx-oauth-state:" + key).digest()


def sign_state(payload: dict[str, Any]) -> str:
    now = int(time.time())
    body = {
        **payload,
        "jti": str(payload.get("jti") or secrets.token_urlsafe(16)),
        "user_id": str(payload.get("user_id") or ""),
        "iat": now,
        "exp": now + STATE_TTL_SECONDS,
    }
    raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = hmac.new(_state_secret(), raw, hashlib.sha256).digest()
    return (
        base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        + "."
        + base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    )


def verify_state(token: str, *, consume: bool = True) -> dict[str, Any]:
    if not token or "." not in token:
        raise ValueError("Invalid OAuth state parameter")
    b_raw, b_sig = token.split(".", 1)

    def _pad(s: str) -> bytes:
        return base64.urlsafe_b64decode(s + "=" * ((4 - len(s) % 4) % 4))

    try:
        raw = _pad(b_raw)
        sig = _pad(b_sig)
    except Exception:
        raise ValueError("Malformed OAuth state encoding")
    expected = hmac.new(_state_secret(), raw, hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        raise ValueError("OAuth state signature verification failed")
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        raise ValueError("Invalid OAuth state payload")
    if int(data.get("exp") or 0) < int(time.time()):
        raise ValueError("OAuth session expired — please click Connect again")
    jti = str(data.get("jti") or "").strip()
    if not jti:
        raise ValueError("OAuth state missing nonce")
    now = time.time()
    exp_ts = float(data.get("exp") or 0)
    with _NONCE_LOCK:
        expired = [k for k, v in _CONSUMED_NONCES.items() if v < now]
        for k in expired:
            _CONSUMED_NONCES.pop(k, None)
        if jti in _CONSUMED_NONCES:
            raise ValueError("OAuth state already consumed — please click Connect again")
        if consume:
            _CONSUMED_NONCES[jti] = exp_ts
    return data


def normalize_shop_domain(raw: str) -> str:
    s = (raw or "").strip().lower()
    s = re.sub(r"^https?://", "", s).strip("/")
    if s and "." not in s:
        s = f"{s}.myshopify.com"
    if not _SHOP_DOMAIN_RE.match(s):
        raise ValueError("Enter a valid Shopify store domain (e.g. your-store.myshopify.com)")
    return s


def list_oauth_providers(existing_connectors: list[dict] | None = None) -> list[dict[str, Any]]:
    by_key: dict[str, dict] = {}
    for c in existing_connectors or []:
        k = str(c.get("provider_key") or "").lower()
        if k and k not in by_key:
            by_key[k] = c
    env = (settings.ENV or "development").strip().lower()
    sandbox_allowed = env not in ("production", "prod")
    out = []
    for key, spec in OAUTH_PROVIDERS.items():
        configured = is_platform_configured(key)
        conn = by_key.get(key)
        out.append({
            "key": key,
            "name": spec["name"],
            "category": spec["category"],
            "tagline": spec["tagline"],
            "entities": spec["entities"],
            "requires_shop_domain": spec["requires_shop_domain"],
            "platform_configured": configured,
            "oauth_engine": oauth_engine_for(key),
            "sandbox_available": sandbox_allowed,
            "connected": bool(conn),
            "connection_id": conn.get("id") if conn else None,
            "connection_health": conn.get("health") if conn else None,
            "last_sync_at": conn.get("last_sync_at") if conn else None,
            "records_synced": int(conn.get("records_synced") or 0) if conn else 0,
        })
    return out


def build_authorize_payload(
    provider_key: str,
    *,
    tenant_id: str,
    user_id: str,
    return_to: str = "/onboarding",
    shop_domain: str = "",
    zoho_accounts_url: str = "https://accounts.zoho.com",
) -> dict[str, Any]:
    spec = OAUTH_PROVIDERS.get(provider_key)
    if not spec:
        raise ValueError(f"Unsupported OAuth provider: {provider_key}")
    cid, csec = _platform_creds(provider_key)
    clean_return = return_to if return_to.startswith("/") and not return_to.startswith("//") else "/onboarding"
    r_uri = redirect_uri_for(clean_return)

    clean_shop = ""
    if provider_key == "shopify" and shop_domain.strip():
        clean_shop = normalize_shop_domain(shop_domain)

    clean_zoho = "https://accounts.zoho.com"
    if provider_key == "zoho_crm" and zoho_accounts_url.strip():
        z = zoho_accounts_url.strip().rstrip("/")
        if not _ZOHO_ACCOUNTS_RE.match(z):
            raise ValueError("Invalid Zoho region domain")
        clean_zoho = z

    state = sign_state({
        "tenant_id": tenant_id,
        "user_id": user_id,
        "provider_key": provider_key,
        "return_to": clean_return,
        "shop_domain": clean_shop,
        "zoho_accounts_url": clean_zoho,
    })

    if not (cid and csec):
        # Priority 2: Composio Managed 1-Click OAuth Connect Link (zero customer API keys, zero OAuth app registration)
        if composio_oauth.supports_1click(provider_key):
            cb_url = f"{r_uri}?composio_state={quote_plus(state)}"
            link = composio_oauth.create_connect_link(
                provider_key,
                tenant_id=tenant_id,
                callback_url=cb_url,
            )
            return {
                "mode": "redirect",
                "oauth_engine": "composio",
                "provider_key": provider_key,
                "provider_name": spec["name"],
                "authorize_url": link["redirect_url"],
                "connected_account_id": link["connected_account_id"],
                "redirect_uri": cb_url,
                "state": state,
            }

        env = (settings.ENV or "development").strip().lower()
        return {
            "mode": "sandbox_ready" if env not in ("production", "prod") else "not_configured",
            "oauth_engine": "sandbox",
            "provider_key": provider_key,
            "provider_name": spec["name"],
            "state": state,
            "redirect_uri": r_uri,
            "message": (
                f"1-click {spec['name']} OAuth is ready for live credentials once platform OAuth keys are set. "
                f"Connect the curated {spec['name']} live sandbox in 1 click now, or use custom credentials."
            ),
        }

    if provider_key == "shopify":
        if not clean_shop:
            raise ValueError("Enter your Shopify store name (e.g. acme-store.myshopify.com) to authorize.")
        qs = urlencode({
            "client_id": cid,
            "scope": spec["scopes"],
            "redirect_uri": r_uri,
            "state": state,
        })
        auth_url = f"https://{clean_shop}/admin/oauth/authorize?{qs}"
    elif provider_key == "stripe":
        qs = urlencode({
            "response_type": "code",
            "client_id": cid,
            "scope": spec["scopes"],
            "redirect_uri": r_uri,
            "state": state,
        })
        auth_url = f"{spec['authorize_url']}?{qs}"
    elif provider_key == "hubspot":
        qs = urlencode({
            "client_id": cid,
            "scope": spec["scopes"],
            "redirect_uri": r_uri,
            "state": state,
        })
        auth_url = f"{spec['authorize_url']}?{qs}"
    elif provider_key == "zoho_crm":
        qs = urlencode({
            "response_type": "code",
            "client_id": cid,
            "scope": spec["scopes"],
            "redirect_uri": r_uri,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        })
        auth_url = f"{clean_zoho}/oauth/v2/auth?{qs}"
    elif provider_key == "quickbooks":
        qs = urlencode({
            "client_id": cid,
            "scope": spec["scopes"],
            "redirect_uri": r_uri,
            "response_type": "code",
            "state": state,
        })
        auth_url = f"{spec['authorize_url']}?{qs}"
    elif provider_key == "xero":
        qs = urlencode({
            "response_type": "code",
            "client_id": cid,
            "redirect_uri": r_uri,
            "scope": spec["scopes"],
            "state": state,
        })
        auth_url = f"{spec['authorize_url']}?{qs}"
    else:
        raise ValueError(f"Unsupported provider {provider_key}")

    return {
        "mode": "redirect",
        "provider_key": provider_key,
        "provider_name": spec["name"],
        "authorize_url": auth_url,
        "redirect_uri": r_uri,
        "state": state,
    }


def exchange_oauth_code(
    provider_key: str,
    *,
    code: str,
    redirect_uri: str,
    shop_domain: str = "",
    realm_id: str = "",
    accounts_server: str = "",
) -> dict[str, Any]:
    """Exchange OAuth authorization code using platform-owned credentials."""
    spec = OAUTH_PROVIDERS.get(provider_key)
    if not spec:
        raise ValueError(f"Unsupported OAuth provider: {provider_key}")
    cid, csec = _platform_creds(provider_key)
    if not (cid and csec):
        raise ValueError(f"Platform OAuth credentials for {spec['name']} are not configured on this server.")

    with httpx.Client(timeout=15.0) as client:
        if provider_key == "shopify":
            clean_shop = normalize_shop_domain(shop_domain)
            r = client.post(
                f"https://{clean_shop}/admin/oauth/access_token",
                json={"client_id": cid, "client_secret": csec, "code": code.strip()},
            )
            data = r.json() if "json" in r.headers.get("content-type", "") else {}
            if r.status_code != 200 or not data.get("access_token"):
                raise ValueError(f"Shopify OAuth exchange failed: {data.get('error_description') or r.text[:160]}")
            return {
                "shop_domain": clean_shop,
                "access_token": data["access_token"],
                "auth_mode": "platform_oauth",
            }

        if provider_key == "stripe":
            r = client.post(
                spec["token_url"],
                data={"grant_type": "authorization_code", "code": code.strip(), "client_secret": csec},
            )
            data = r.json() if "json" in r.headers.get("content-type", "") else {}
            if r.status_code != 200 or not data.get("access_token"):
                raise ValueError(f"Stripe Connect exchange failed: {data.get('error_description') or r.text[:160]}")
            return {
                "api_key": data["access_token"],
                "access_token": data["access_token"],
                "refresh_token": data.get("refresh_token") or "",
                "stripe_user_id": data.get("stripe_user_id") or "",
                "account_label": data.get("stripe_user_id") or "Stripe Connected Account",
                "auth_mode": "platform_oauth",
            }

        if provider_key == "hubspot":
            r = client.post(
                spec["token_url"],
                data={
                    "grant_type": "authorization_code",
                    "client_id": cid,
                    "client_secret": csec,
                    "redirect_uri": redirect_uri,
                    "code": code.strip(),
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            data = r.json() if "json" in r.headers.get("content-type", "") else {}
            if r.status_code != 200 or not data.get("access_token"):
                raise ValueError(f"HubSpot OAuth exchange failed: {data.get('message') or r.text[:160]}")
            return {
                "api_key": data["access_token"],
                "access_token": data["access_token"],
                "refresh_token": data.get("refresh_token") or "",
                "auth_mode": "platform_oauth",
            }

        if provider_key == "zoho_crm":
            acct = (accounts_server or "https://accounts.zoho.com").strip().rstrip("/")
            if not _ZOHO_ACCOUNTS_RE.match(acct):
                raise ValueError("Invalid Zoho accounts domain")
            r = client.post(
                f"{acct}/oauth/v2/token",
                data={
                    "grant_type": "authorization_code",
                    "client_id": cid,
                    "client_secret": csec,
                    "redirect_uri": redirect_uri,
                    "code": code.strip(),
                },
            )
            data = r.json() if "json" in r.headers.get("content-type", "") else {}
            if not data.get("access_token"):
                raise ValueError(f"Zoho OAuth exchange failed: {data.get('error') or r.text[:160]}")
            return {
                "access_token": data["access_token"],
                "refresh_token": data.get("refresh_token") or "",
                "api_domain": data.get("api_domain") or "https://www.zohoapis.com",
                "accounts_url": acct,
                "auth_mode": "platform_oauth",
            }

        if provider_key == "quickbooks":
            basic = base64.b64encode(f"{cid}:{csec}".encode()).decode("ascii")
            r = client.post(
                spec["token_url"],
                data={
                    "grant_type": "authorization_code",
                    "code": code.strip(),
                    "redirect_uri": redirect_uri,
                },
                headers={
                    "Authorization": f"Basic {basic}",
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            data = r.json() if "json" in r.headers.get("content-type", "") else {}
            if r.status_code != 200 or not data.get("access_token"):
                raise ValueError(f"QuickBooks OAuth exchange failed: {data.get('error_description') or r.text[:160]}")
            return {
                "realm_id": realm_id.strip(),
                "access_token": data["access_token"],
                "refresh_token": data.get("refresh_token") or "",
                "auth_mode": "platform_oauth",
            }

        if provider_key == "xero":
            basic = base64.b64encode(f"{cid}:{csec}".encode()).decode("ascii")
            r = client.post(
                spec["token_url"],
                data={
                    "grant_type": "authorization_code",
                    "code": code.strip(),
                    "redirect_uri": redirect_uri,
                },
                headers={
                    "Authorization": f"Basic {basic}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            data = r.json() if "json" in r.headers.get("content-type", "") else {}
            if r.status_code != 200 or not data.get("access_token"):
                raise ValueError(f"Xero OAuth exchange failed: {data.get('error_description') or r.text[:160]}")
            # Resolve connected Xero organization tenant ID automatically
            tenant_ext = ""
            try:
                cr = client.get(
                    "https://api.xero.com/connections",
                    headers={"Authorization": f"Bearer {data['access_token']}"},
                )
                if cr.status_code == 200 and isinstance(cr.json(), list) and cr.json():
                    tenant_ext = str(cr.json()[0].get("tenantId") or "")
            except Exception:
                pass
            return {
                "tenant_id_ext": tenant_ext,
                "access_token": data["access_token"],
                "refresh_token": data.get("refresh_token") or "",
                "auth_mode": "platform_oauth",
            }

    raise ValueError(f"Unsupported OAuth provider: {provider_key}")


def sandbox_dataset_for(provider_key: str) -> tuple[str, list[dict[str, Any]]]:
    """Curated, realistic cross-app SMB records for instant 1-click sandbox onboarding."""
    if provider_key == "stripe":
        return "payments", [
            {"customer_id": "Apex Precision Parts", "email": "ap@apexparts.co", "currency": "USD", "balance": 0.0, "source_system": "stripe"},
            {"customer_id": "Meridian Industrial", "email": "billing@meridianind.co", "currency": "USD", "balance": 0.0, "source_system": "stripe"},
            {"payment_id": "STR-2027-0101", "order_id": "in_apex_0101", "customer_id": "Apex Precision Parts", "amount": 24500.0, "revenue": 24500.0, "status": "paid", "currency": "USD", "source_system": "stripe"},
            {"payment_id": "STR-2027-0102", "order_id": "in_meridian_0102", "customer_id": "Meridian Industrial", "amount": 18400.0, "revenue": 18400.0, "status": "open", "currency": "USD", "source_system": "stripe"},
        ]
    if provider_key == "shopify":
        return "orders", [
            {"product_id": "Carbon Composite Deck Pro", "sku": "CCD-401", "stock_units": 42, "unit_price": 490.0, "vendor": "Pacific Carbon Supply", "source_system": "shopify"},
            {"product_id": "All-Mountain Titanium Bindings", "sku": "ATB-209", "stock_units": 14, "unit_price": 280.0, "vendor": "Summit Metalworks", "source_system": "shopify"},
            {"order_id": "#SHP-4821", "customer_id": "Apex Precision Parts", "product_id": "Carbon Composite Deck Pro", "quantity": 50, "revenue": 24500.0, "status": "paid", "source_system": "shopify"},
        ]
    if provider_key == "hubspot":
        return "orders", [
            {"customer_id": "Apex Precision Parts", "industry": "Manufacturing", "annual_revenue": 1450000.0, "source_system": "hubspot"},
            {"customer_id": "Northstar Distributors", "industry": "Wholesale", "annual_revenue": 920000.0, "source_system": "hubspot"},
            {"order_id": "Apex Q1 Composite Contract", "customer_id": "Apex Precision Parts", "revenue": 24500.0, "stage": "Closed Won", "source_system": "hubspot"},
            {"order_id": "Northstar Regional Restock", "customer_id": "Northstar Distributors", "revenue": 31200.0, "stage": "open", "source_system": "hubspot"},
        ]
    if provider_key == "zoho_crm":
        return "orders", [
            {"customer_id": "Meridian Industrial", "industry": "Machinery", "annual_revenue": 1100000.0, "source_system": "zoho_crm"},
            {"supplier_id": "Pacific Carbon Supply", "lead_time_days": 11, "capacity": 420, "source_system": "zoho_crm"},
            {"order_id": "Meridian Industrial - Annual Supply", "customer_id": "Meridian Industrial", "revenue": 18400.0, "stage": "open", "source_system": "zoho_crm"},
        ]
    if provider_key == "quickbooks":
        return "payments", [
            {"customer_id": "Northstar Distributors", "email": "finance@northstardist.co", "currency": "USD", "source_system": "quickbooks"},
            {"payment_id": "QBO-INV-8814", "order_id": "qbo_8814", "customer_id": "Northstar Distributors", "amount": 31200.0, "revenue": 31200.0, "status": "overdue", "currency": "USD", "source_system": "quickbooks"},
            {"supplier_id": "Pacific Carbon Supply", "material_id": "3mm Carbon Sheet", "stock_units": 160, "daily_burn_rate": 55, "days_of_cover": 2.9, "reorder_point": 300, "unit_cost": 185.0, "source_system": "quickbooks"},
            {"production_id": "Assembly Line 1", "unit_cost": 165.0, "daily_output": 140, "source_system": "quickbooks"},
        ]
    if provider_key == "xero":
        return "payments", [
            {"customer_id": "Meridian Industrial", "email": "accounts@meridianind.co", "currency": "USD", "source_system": "xero"},
            {"payment_id": "XRO-INV-3309", "order_id": "xro_3309", "customer_id": "Meridian Industrial", "amount": 16800.0, "revenue": 16800.0, "status": "paid", "currency": "USD", "source_system": "xero"},
            {"payment_id": "XRO-INV-3315", "order_id": "xro_3315", "customer_id": "Apex Precision Parts", "amount": 12600.0, "revenue": 12600.0, "status": "overdue", "currency": "USD", "source_system": "xero"},
            {"production_id": "Core Finishing Line", "unit_cost": 140.0, "daily_output": 120, "source_system": "xero"},
        ]
    raise ValueError(f"Unsupported sandbox provider: {provider_key}")
