"""Live external SaaS & database connector engine for B-X Nexus.

Supports real API authentication, health checks, cursor/page-based pagination,
and read-only record extraction for:
- Stripe (Test & Live keys via Bearer REST API with `starting_after` pagination)
- Shopify (Admin API token or OAuth client_credentials with `Link` header pagination + all variants/line_items)
- HubSpot (CRM v3 Private App token or Personal Access Key with `paging.next.after` + Deal↔Company Associations)
- Salesforce (SOQL REST API v60.0 with `nextRecordsUrl` pagination)
- Zoho CRM (v6 REST API with OAuth refresh + `page` / `more_records` pagination)
- PostgreSQL (read-only transaction session with configurable row limit up to 2000 & optional cursor)

Security invariants:
- SSRF host validation reads `settings.ENV` and `settings.ALLOW_LOCAL_CONNECTORS` (never raw `APP_ENV`).
- All external HTTP endpoints enforce `https://` strictly.
- PostgreSQL connections always enforce `default_transaction_read_only=on`.
- Never logs or echoes raw credentials in returned diagnostics.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
from typing import Any
from urllib.parse import quote_plus, urlparse

import httpx

from ..core.config import settings

TIMEOUT = httpx.Timeout(15.0, connect=8.0)
MAX_RECORDS_PER_RESOURCE = 500
_ZOHO_ACCOUNTS_RE = re.compile(r"^https://accounts\.zoho\.(com|eu|in|com\.au|jp|ca|com\.cn)$", re.IGNORECASE)
_BLOCKED_HOSTS = {"metadata.google.internal", "metadata.goog", "169.254.169.254", "100.100.100.200"}
_LINK_NEXT_RE = re.compile(r'<([^>]+)>;\s*rel="next"')


def _is_test_env() -> bool:
    return bool(os.environ.get("PYTEST_CURRENT_TEST"))


def _allow_local_connectors() -> bool:
    if settings.ALLOW_LOCAL_CONNECTORS or os.environ.get("ALLOW_LOCAL_CONNECTORS") == "1":
        return True
    env = (settings.ENV or "development").strip().lower()
    return env not in ("production", "prod")


def _assert_safe_host(host: str, *, allow_localhost: bool = False) -> None:
    h = (host or "").strip().lower().strip("[]")
    if not h:
        raise ValueError("host is required")
    if h in _BLOCKED_HOSTS:
        raise ValueError(f"blocked target host: {h}")
    if h in ("localhost", "127.0.0.1", "::1"):
        if allow_localhost and _allow_local_connectors():
            return
        raise ValueError("loopback hosts are disabled in production")
    try:
        ips = [ipaddress.ip_address(h)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(h, None)
            ips = [ipaddress.ip_address(info[4][0]) for info in infos if info[4]]
        except OSError:
            raise ValueError(f"DNS resolution failed for host {h!r}")
    if not ips:
        raise ValueError(f"DNS resolution failed for host {h!r}")
    for ip in ips:
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            raise ValueError(f"blocked target address: {ip}")
        if ip.is_loopback and not (allow_localhost and _allow_local_connectors()):
            raise ValueError("loopback addresses are disabled in production")
        if ip.is_private and not _allow_local_connectors():
            raise ValueError(f"private network addresses are blocked in production: {ip}")


def validate_zoho_accounts_url(url: str) -> str:
    u = (url or "https://accounts.zoho.com").strip().rstrip("/")
    if not _ZOHO_ACCOUNTS_RE.match(u):
        raise ValueError("accounts_server must be an official https://accounts.zoho.* domain")
    return u


def _clean_shop_domain(raw: str) -> str:
    s = (raw or "").strip().lower()
    s = re.sub(r"^https?://", "", s).strip("/")
    if s and "." not in s:
        s = f"{s}.myshopify.com"
    _assert_safe_host(s, allow_localhost=False)
    return s


def _validate_https_url(url: str) -> str:
    u = (url or "").strip().rstrip("/")
    parsed = urlparse(u)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"HTTPS URL required, got: {u!r}")
    _assert_safe_host(parsed.hostname or "", allow_localhost=False)
    return u


# --------------------------------------------------------------------------- Stripe

def stripe_divisor(currency: str | None) -> float:
    zero_decimal = {
        "bif", "clp", "djf", "gnf", "jpy", "kmf", "krw", "mga",
        "pyg", "rwf", "ugx", "vnd", "vuv", "xaf", "xof", "xpf",
    }
    return 1.0 if (currency or "").strip().lower() in zero_decimal else 100.0


def _stripe_headers(cfg: dict) -> dict:
    key = (cfg.get("access_token") or cfg.get("api_key") or "").strip()
    if not key:
        raise ValueError("Stripe access_token or api_key is required")
    return {"Authorization": f"Bearer {key}"}


def _stripe_paginate(client: httpx.Client, endpoint: str, headers: dict, max_items: int = MAX_RECORDS_PER_RESOURCE) -> list[dict]:
    items: list[dict] = []
    starting_after: str | None = None
    while len(items) < max_items:
        params: dict[str, Any] = {"limit": min(100, max_items - len(items))}
        if starting_after:
            params["starting_after"] = starting_after
        r = client.get(endpoint, params=params, headers=headers)
        if r.status_code != 200:
            break
        payload = r.json()
        batch = payload.get("data") or []
        if not batch:
            break
        items.extend(batch)
        if not payload.get("has_more"):
            break
        starting_after = batch[-1].get("id")
        if not starting_after:
            break
    return items


def test_stripe(cfg: dict) -> dict:
    with httpx.Client(timeout=TIMEOUT) as client:
        r = client.get("https://api.stripe.com/v1/balance", headers=_stripe_headers(cfg))
        if r.status_code == 200:
            data = r.json()
            mode = "live" if data.get("livemode") else "test"
            avail = data.get("available") or []
            cur = avail[0]["currency"].upper() if avail else "USD"
            return {"ok": True, "health": "healthy", "detail": f"Connected to Stripe ({mode} mode, currency {cur})."}
        err = r.json().get("error", {}).get("message") if r.headers.get("content-type", "").startswith("application/json") else r.text[:160]
        return {"ok": False, "health": "error", "detail": f"Stripe HTTP {r.status_code}: {err}"}


def fetch_stripe(cfg: dict) -> tuple[str, list[dict], dict]:
    h = _stripe_headers(cfg)
    rows: list[dict] = []
    meta: dict[str, Any] = {"customers": 0, "products": 0, "invoices": 0, "charges": 0, "livemode": False}
    with httpx.Client(timeout=TIMEOUT) as client:
        bal = client.get("https://api.stripe.com/v1/balance", headers=h)
        if bal.status_code != 200:
            err = bal.json().get("error", {}).get("message") if "json" in bal.headers.get("content-type", "") else bal.text[:160]
            raise RuntimeError(f"Stripe auth failed ({bal.status_code}): {err}")
        meta["livemode"] = bool(bal.json().get("livemode"))

        cust_map: dict[str, str] = {}
        customers = _stripe_paginate(client, "https://api.stripe.com/v1/customers", h)
        meta["customers"] = len(customers)
        for c in customers:
            cname = c.get("name") or c.get("email") or c["id"]
            cust_map[c["id"]] = cname
            ccur = c.get("currency") or "usd"
            rows.append({
                "customer_id": cname,
                "external_id": c["id"],
                "email": c.get("email") or "",
                "currency": ccur.upper(),
                "balance": round((c.get("balance") or 0) / stripe_divisor(ccur), 2),
                "source_system": "stripe",
            })

        products = _stripe_paginate(client, "https://api.stripe.com/v1/products", h)
        meta["products"] = len(products)
        for p in products:
            rows.append({
                "product_id": p.get("name") or p["id"],
                "external_id": p["id"],
                "active": bool(p.get("active", True)),
                "source_system": "stripe",
            })

        invoices = _stripe_paginate(client, "https://api.stripe.com/v1/invoices", h)
        meta["invoices"] = len(invoices)
        for inv in invoices:
            cid = inv.get("customer") or ""
            cname = inv.get("customer_name") or cust_map.get(cid) or inv.get("customer_email") or cid or "Stripe Customer"
            icur = inv.get("currency") or "usd"
            idiv = stripe_divisor(icur)
            rows.append({
                "payment_id": inv.get("number") or inv["id"],
                "order_id": inv["id"],
                "order_external_id": inv["id"],
                "payment_external_id": inv["id"],
                "customer_id": cname,
                "revenue": round((inv.get("amount_paid") or inv.get("amount_due") or 0) / idiv, 2),
                "amount": round((inv.get("total") or 0) / idiv, 2),
                "amount_due": round((inv.get("amount_remaining") or 0) / idiv, 2),
                "status": inv.get("status") or "open",
                "currency": icur.upper(),
                "source_system": "stripe",
            })

        charges = _stripe_paginate(client, "https://api.stripe.com/v1/charges", h)
        meta["charges"] = len(charges)
        for ch in charges:
            if ch.get("invoice"):
                continue
            cid = ch.get("customer") or ""
            cname = cust_map.get(cid) or (ch.get("billing_details") or {}).get("name") or (ch.get("billing_details") or {}).get("email") or "Stripe Customer"
            chcur = ch.get("currency") or "usd"
            chdiv = stripe_divisor(chcur)
            rows.append({
                "payment_id": ch["id"],
                "payment_external_id": ch["id"],
                "customer_id": cname,
                "amount": round((ch.get("amount") or 0) / chdiv, 2),
                "revenue": round((ch.get("amount_captured") or ch.get("amount") or 0) / chdiv, 2),
                "status": ch.get("status") or "succeeded",
                "currency": chcur.upper(),
                "source_system": "stripe",
            })

        if invoices:
            meta["cursor"] = invoices[0].get("id")
    return "payments", rows, meta


# --------------------------------------------------------------------------- Shopify

def _shopify_resolve_token(cfg: dict, client: httpx.Client) -> tuple[str, str]:
    domain = _clean_shop_domain(cfg.get("shop_domain") or "")
    if not domain:
        raise ValueError("Shopify shop_domain (e.g. your-store.myshopify.com) is required")
    tok = (cfg.get("access_token") or "").strip()
    if tok:
        return domain, tok
    cid = (cfg.get("client_id") or "").strip()
    csec = (cfg.get("client_secret") or "").strip()
    if cid and csec:
        r = client.post(
            f"https://{domain}/admin/oauth/access_token",
            data={"grant_type": "client_credentials", "client_id": cid, "client_secret": csec},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if r.status_code == 200 and r.json().get("access_token"):
            return domain, r.json()["access_token"]
        if "app_not_installed" in r.text:
            raise RuntimeError(
                f"App is not installed on {domain} yet. Open Shopify Dev Dashboard → your app → Home → Install app on {domain}, then click Sync again."
            )
        raise RuntimeError(
            f"Shopify token exchange failed (HTTP {r.status_code}): {r.text[:160]}. "
            "Verify shop_domain and app installation (or provide an Admin API access_token shpat_...)."
        )
    raise ValueError("Provide Shopify access_token (shpat_...) OR client_id + client_secret")


def _shopify_paginate(client: httpx.Client, first_url: str, key: str, headers: dict, max_items: int = MAX_RECORDS_PER_RESOURCE) -> list[dict]:
    items: list[dict] = []
    url: str | None = first_url
    while url and len(items) < max_items:
        r = client.get(url, headers=headers)
        if r.status_code != 200:
            break
        batch = r.json().get(key) or []
        if not batch:
            break
        items.extend(batch)
        m = _LINK_NEXT_RE.search(r.headers.get("link") or "")
        url = m.group(1) if m else None
    return items[:max_items]


def test_shopify(cfg: dict) -> dict:
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            domain, tok = _shopify_resolve_token(cfg, client)
            r = client.get(f"https://{domain}/admin/api/2025-01/shop.json", headers={"X-Shopify-Access-Token": tok})
            if r.status_code == 200:
                shop = r.json().get("shop") or {}
                return {"ok": True, "health": "healthy", "detail": f"Connected to Shopify store '{shop.get('name', domain)}' ({shop.get('currency', 'USD')})."}
            return {"ok": False, "health": "error", "detail": f"Shopify HTTP {r.status_code}: {r.text[:160]}"}
    except Exception as e:
        return {"ok": False, "health": "error", "detail": str(e)[:220]}


def fetch_shopify(cfg: dict) -> tuple[str, list[dict], dict]:
    rows: list[dict] = []
    meta: dict[str, Any] = {"products": 0, "orders": 0, "customers": 0}
    with httpx.Client(timeout=TIMEOUT) as client:
        domain, tok = _shopify_resolve_token(cfg, client)
        h = {"X-Shopify-Access-Token": tok}

        prods = _shopify_paginate(client, f"https://{domain}/admin/api/2025-01/products.json?limit=250", "products", h)
        meta["products"] = len(prods)
        for p in prods:
            variants = p.get("variants") or [{}]
            total_stock = sum(int(v.get("inventory_quantity") or 0) for v in variants)
            v0 = variants[0]
            rows.append({
                "product_id": p.get("title") or str(p["id"]),
                "sku": v0.get("sku") or str(p["id"]),
                "stock_units": total_stock,
                "variant_count": len(variants),
                "unit_price": float(v0.get("price") or 0),
                "vendor": p.get("vendor") or "",
                "source_system": "shopify",
            })

        orders = _shopify_paginate(client, f"https://{domain}/admin/api/2025-01/orders.json?status=any&limit=250", "orders", h)
        meta["orders"] = len(orders)
        for o in orders:
            cust = o.get("customer") or {}
            cname = f"{cust.get('first_name', '')} {cust.get('last_name', '')}".strip() or cust.get("email") or "Guest"
            line_items = o.get("line_items") or [{}]
            # Emit one linked record per line item so every purchased product connects cleanly in the graph
            for idx, li in enumerate(line_items):
                line_total = round(float(li.get("price") or 0) * int(li.get("quantity") or 1), 2)
                row = {
                    "order_id": o.get("name") or str(o["id"]),
                    "customer_id": cname,
                    "product_id": li.get("title") or "Order Item",
                    "quantity": int(li.get("quantity") or 1),
                    "line_total": line_total,
                    "status": o.get("financial_status") or "pending",
                    "source_system": "shopify",
                }
                if idx == 0:
                    row["revenue"] = float(o.get("total_price") or 0)
                rows.append(row)

        custs = _shopify_paginate(client, f"https://{domain}/admin/api/2025-01/customers.json?limit=250", "customers", h)
        meta["customers"] = len(custs)
        for c in custs:
            cname = f"{c.get('first_name', '')} {c.get('last_name', '')}".strip() or c.get("email") or str(c["id"])
            rows.append({
                "customer_id": cname,
                "email": c.get("email") or "",
                "orders_count": int(c.get("orders_count") or 0),
                "total_spent": float(c.get("total_spent") or 0),
                "source_system": "shopify",
            })
        if orders:
            meta["cursor"] = str(orders[0].get("id"))
    return "orders", rows, meta


# --------------------------------------------------------------------------- HubSpot

def _hubspot_resolve_token(cfg: dict, client: httpx.Client) -> tuple[str, str]:
    oauth_tok = (cfg.get("access_token") or "").strip()
    if oauth_tok and cfg.get("auth_mode") == "platform_oauth":
        return oauth_tok, "HubSpot OAuth CRM v3"
    tok = (cfg.get("api_key") or oauth_tok).strip()
    if not tok:
        raise ValueError("HubSpot OAuth token or Private App access token is required")
    if tok.startswith("pat-") or cfg.get("refresh_token"):
        return tok, "HubSpot CRM v3"
    r = client.post(
        "https://api.hubapi.com/localdevauth/v1/auth/refresh",
        json={"encodedOAuthRefreshToken": tok},
    )
    if r.status_code == 200 and r.json().get("oauthAccessToken"):
        data = r.json()
        label = data.get("hubName") or f"HubSpot portal {data.get('hubId', '')}".strip()
        return data["oauthAccessToken"], label
    return tok, "HubSpot CRM v3"


def _hubspot_paginate(client: httpx.Client, url: str, params: dict, headers: dict, max_items: int = MAX_RECORDS_PER_RESOURCE) -> list[dict]:
    items: list[dict] = []
    after: str | None = None
    while len(items) < max_items:
        p = {**params, "limit": min(100, max_items - len(items))}
        if after:
            p["after"] = after
        r = client.get(url, params=p, headers=headers)
        if r.status_code == 401:
            raise RuntimeError("HubSpot auth failed (401). Provide a valid Private App token (pat-...) or Personal Access Key.")
        if r.status_code != 200:
            break
        body = r.json()
        batch = body.get("results") or []
        if not batch:
            break
        items.extend(batch)
        after = ((body.get("paging") or {}).get("next") or {}).get("after")
        if not after:
            break
    return items


def test_hubspot(cfg: dict) -> dict:
    tok = (cfg.get("api_key") or "").strip()
    if not tok:
        return {"ok": False, "health": "degraded", "detail": "HubSpot Private App token (pat-...) or Personal Access Key is required."}
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            bearer, label = _hubspot_resolve_token(cfg, client)
            r = client.get("https://api.hubapi.com/crm/v3/objects/companies?limit=1", headers={"Authorization": f"Bearer {bearer}"})
            if r.status_code == 200:
                return {"ok": True, "health": "healthy", "detail": f"Connected to HubSpot ({label})."}
            if r.status_code == 401 and not tok.startswith("pat-"):
                return {
                    "ok": False,
                    "health": "error",
                    "detail": "HubSpot returned 401. Use a Private App token (pat-...) or a HubSpot Personal Access Key.",
                }
            return {"ok": False, "health": "error", "detail": f"HubSpot HTTP {r.status_code}: {r.text[:180]}"}
    except Exception as e:
        return {"ok": False, "health": "error", "detail": str(e)[:200]}


def fetch_hubspot(cfg: dict) -> tuple[str, list[dict], dict]:
    rows: list[dict] = []
    meta: dict[str, Any] = {"companies": 0, "deals": 0, "contacts": 0}
    with httpx.Client(timeout=TIMEOUT) as client:
        bearer, label = _hubspot_resolve_token(cfg, client)
        meta["portal"] = label
        h = {"Authorization": f"Bearer {bearer}"}

        comp_by_id: dict[str, str] = {}
        comps = _hubspot_paginate(
            client,
            "https://api.hubapi.com/crm/v3/objects/companies",
            {"properties": "name,domain,industry,annualrevenue"},
            h,
        )
        meta["companies"] = len(comps)
        for c in comps:
            p = c.get("properties") or {}
            cname = p.get("name") or c["id"]
            comp_by_id[str(c["id"])] = cname
            rows.append({
                "customer_id": cname,
                "domain": p.get("domain") or "",
                "industry": p.get("industry") or "",
                "annual_revenue": float(p.get("annualrevenue") or 0),
                "source_system": "hubspot",
            })

        deals = _hubspot_paginate(
            client,
            "https://api.hubapi.com/crm/v3/objects/deals",
            {"properties": "dealname,amount,dealstage,closedate", "associations": "companies"},
            h,
        )
        meta["deals"] = len(deals)
        for d in deals:
            p = d.get("properties") or {}
            dname = p.get("dealname") or d["id"]
            assoc_comps = (((d.get("associations") or {}).get("companies") or {}).get("results") or [])
            assoc_cust = comp_by_id.get(str(assoc_comps[0].get("id"))) if assoc_comps else None
            inferred_cust = assoc_cust or (dname.split(" - ")[0].strip() if " - " in dname else None)
            rows.append({
                "order_id": dname,
                **({"customer_id": inferred_cust} if inferred_cust else {}),
                "revenue": float(p.get("amount") or 0),
                "stage": p.get("dealstage") or "",
                "close_date": p.get("closedate") or "",
                "source_system": "hubspot",
            })

        contacts = _hubspot_paginate(
            client,
            "https://api.hubapi.com/crm/v3/objects/contacts",
            {"properties": "firstname,lastname,email,company"},
            h,
        )
        meta["contacts"] = len(contacts)
        for k in contacts:
            p = k.get("properties") or {}
            name = f"{p.get('firstname', '')} {p.get('lastname', '')}".strip() or p.get("email") or k["id"]
            rows.append({
                "customer_id": p.get("company") or name,
                "contact_name": name,
                "email": p.get("email") or "",
                "source_system": "hubspot",
            })
    return "orders", rows, meta


# --------------------------------------------------------------------------- Salesforce

def test_salesforce(cfg: dict) -> dict:
    try:
        base = _validate_https_url(cfg.get("instance_url") or "")
        tok = (cfg.get("access_token") or "").strip()
        if not tok:
            return {"ok": False, "health": "degraded", "detail": "Salesforce access_token is required."}
        with httpx.Client(timeout=TIMEOUT) as client:
            r = client.get(f"{base}/services/data/v60.0/limits", headers={"Authorization": f"Bearer {tok}"})
            if r.status_code == 200:
                return {"ok": True, "health": "healthy", "detail": f"Connected to Salesforce ({base})."}
            return {"ok": False, "health": "error", "detail": f"Salesforce HTTP {r.status_code}: {r.text[:160]}"}
    except Exception as e:
        return {"ok": False, "health": "error", "detail": str(e)[:200]}


def _sf_query_all(client: httpx.Client, base: str, soql: str, headers: dict, max_items: int = MAX_RECORDS_PER_RESOURCE) -> list[dict]:
    records: list[dict] = []
    r = client.get(f"{base}/services/data/v60.0/query", params={"q": soql}, headers=headers)
    if r.status_code != 200:
        raise RuntimeError(f"Salesforce query failed (HTTP {r.status_code}): {r.text[:180]}")
    body = r.json()
    records.extend(body.get("records") or [])
    next_url = body.get("nextRecordsUrl")
    while next_url and len(records) < max_items:
        rn = client.get(f"{base}{next_url}", headers=headers)
        if rn.status_code != 200:
            break
        body = rn.json()
        records.extend(body.get("records") or [])
        next_url = body.get("nextRecordsUrl")
    return records[:max_items]


def fetch_salesforce(cfg: dict) -> tuple[str, list[dict], dict]:
    base = _validate_https_url(cfg.get("instance_url") or "")
    tok = (cfg.get("access_token") or "").strip()
    if not tok:
        raise ValueError("Salesforce access_token is required")
    h = {"Authorization": f"Bearer {tok}"}
    rows: list[dict] = []
    meta: dict[str, Any] = {"accounts": 0, "opportunities": 0}
    with httpx.Client(timeout=TIMEOUT) as client:
        accs = _sf_query_all(client, base, "SELECT Id, Name, Industry, AnnualRevenue FROM Account LIMIT 500", h)
        meta["accounts"] = len(accs)
        for a in accs:
            rows.append({
                "customer_id": a.get("Name") or a["Id"],
                "industry": a.get("Industry") or "",
                "annual_revenue": float(a.get("AnnualRevenue") or 0),
                "source_system": "salesforce",
            })

        opps = _sf_query_all(client, base, "SELECT Id, Name, Amount, StageName, Account.Name FROM Opportunity LIMIT 500", h)
        meta["opportunities"] = len(opps)
        for o in opps:
            rows.append({
                "order_id": o.get("Name") or o["Id"],
                "customer_id": (o.get("Account") or {}).get("Name") or "Salesforce Account",
                "revenue": float(o.get("Amount") or 0),
                "stage": o.get("StageName") or "",
                "source_system": "salesforce",
            })
    return "orders", rows, meta


# --------------------------------------------------------------------------- Zoho CRM

def _zoho_refresh(cfg: dict, client: httpx.Client) -> str:
    ref = (cfg.get("refresh_token") or "").strip()
    cid = (cfg.get("client_id") or "").strip()
    csec = (cfg.get("client_secret") or "").strip()
    accounts_url = validate_zoho_accounts_url(cfg.get("accounts_url") or "https://accounts.zoho.com")
    if not (ref and cid and csec):
        raise ValueError("Provide Zoho access_token OR refresh_token + client_id + client_secret")
    r = client.post(
        f"{accounts_url}/oauth/v2/token",
        data={"refresh_token": ref, "client_id": cid, "client_secret": csec, "grant_type": "refresh_token"},
    )
    if r.status_code == 200 and r.json().get("access_token"):
        return r.json()["access_token"]
    raise RuntimeError(f"Zoho OAuth refresh failed (HTTP {r.status_code}): {r.text[:160]}")


def _zoho_token(cfg: dict, client: httpx.Client, force_refresh: bool = False) -> tuple[str, str, bool]:
    api_domain = _validate_https_url(cfg.get("api_domain") or "https://www.zohoapis.com")
    tok = (cfg.get("access_token") or "").strip()
    if tok and not force_refresh:
        return api_domain, tok, False
    return api_domain, _zoho_refresh(cfg, client), True


def test_zoho(cfg: dict) -> dict:
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            api_domain, tok, _ = _zoho_token(cfg, client)
            r = client.get(f"{api_domain}/crm/v6/org", headers={"Authorization": f"Zoho-oauthtoken {tok}"})
            if r.status_code == 401 and (cfg.get("refresh_token") or "").strip():
                api_domain, tok, _ = _zoho_token(cfg, client, force_refresh=True)
                r = client.get(f"{api_domain}/crm/v6/org", headers={"Authorization": f"Zoho-oauthtoken {tok}"})
            if r.status_code == 200:
                org = (r.json().get("org") or [{}])[0]
                return {"ok": True, "health": "healthy", "detail": f"Connected to Zoho CRM '{org.get('company_name', 'org')}'."}
            return {"ok": False, "health": "error", "detail": f"Zoho HTTP {r.status_code}: {r.text[:160]}"}
    except Exception as e:
        return {"ok": False, "health": "error", "detail": str(e)[:200]}


def fetch_zoho(cfg: dict) -> tuple[str, list[dict], dict]:
    rows: list[dict] = []
    meta: dict[str, Any] = {"accounts": 0, "deals": 0, "vendors": 0}
    with httpx.Client(timeout=TIMEOUT) as client:
        api_domain, tok, refreshed = _zoho_token(cfg, client)
        if refreshed:
            meta["_refreshed_access_token"] = tok
        h = {"Authorization": f"Zoho-oauthtoken {tok}"}
        zoho_modules = (
            ("Accounts", "accounts", "Account_Name,Industry,Annual_Revenue"),
            ("Deals", "deals", "Deal_Name,Account_Name,Amount,Stage,Closing_Date"),
            ("Vendors", "vendors", "Vendor_Name,Category"),
        )
        for mod, key_name, flds in zoho_modules:
            page = 1
            collected = 0
            while collected < MAX_RECORDS_PER_RESOURCE and page <= 5:
                r = client.get(f"{api_domain}/crm/v6/{mod}", params={"fields": flds, "per_page": 200, "page": page}, headers=h)
                if r.status_code == 401 and (cfg.get("refresh_token") or "").strip():
                    api_domain, tok, _ = _zoho_token(cfg, client, force_refresh=True)
                    meta["_refreshed_access_token"] = tok
                    h = {"Authorization": f"Zoho-oauthtoken {tok}"}
                    r = client.get(f"{api_domain}/crm/v6/{mod}", params={"fields": flds, "per_page": 200, "page": page}, headers=h)
                if r.status_code == 401:
                    raise RuntimeError(f"Zoho auth failed (401): {r.text[:160]}")
                if r.status_code != 200:
                    break
                payload = r.json()
                data = payload.get("data") or []
                if not data:
                    break
                collected += len(data)
                for rec in data:
                    if mod == "Accounts":
                        rows.append({
                            "customer_id": rec.get("Account_Name") or rec["id"],
                            "industry": rec.get("Industry") or "",
                            "annual_revenue": float(rec.get("Annual_Revenue") or 0),
                            "source_system": "zoho_crm",
                        })
                    elif mod == "Deals":
                        acct = rec.get("Account_Name")
                        acct_name = acct.get("name") if isinstance(acct, dict) else None
                        dname = rec.get("Deal_Name") or rec["id"]
                        if not acct_name and " - " in dname:
                            acct_name = dname.split(" - ")[0].strip()
                        rows.append({
                            "order_id": dname,
                            "customer_id": acct_name or "Zoho Account",
                            "revenue": float(rec.get("Amount") or 0),
                            "stage": rec.get("Stage") or "",
                            "close_date": rec.get("Closing_Date") or "",
                            "source_system": "zoho_crm",
                        })
                    elif mod == "Vendors":
                        rows.append({
                            "supplier_id": rec.get("Vendor_Name") or rec["id"],
                            "category": rec.get("Category") or "",
                            "source_system": "zoho_crm",
                        })
                if not (payload.get("info") or {}).get("more_records"):
                    break
                page += 1
            meta[key_name] = collected
    return "orders", rows, meta


# --------------------------------------------------------------------------- PostgreSQL

def _resolve_postgres_dsn(cfg: dict) -> str:
    dsn = (cfg.get("connection_string") or "").strip()
    if dsn:
        return dsn
    host = (cfg.get("host") or "").strip()
    db = (cfg.get("database") or "").strip()
    port = str(cfg.get("port") or "5432").strip()
    user = (cfg.get("user") or cfg.get("username") or "").strip()
    pw = (cfg.get("password") or "").strip()
    if host and db:
        auth = f"{quote_plus(user)}:{quote_plus(pw)}@" if user else ""
        return f"postgresql://{auth}{host}:{port}/{db}"
    raise ValueError("PostgreSQL connection_string (or host + database) is required")


def _validate_postgres_dsn(dsn: str) -> None:
    parsed = urlparse(dsn)
    host = parsed.hostname or ""
    if not host:
        m = re.search(r"host=([^\s]+)", dsn)
        host = m.group(1) if m else ""
    if host:
        _assert_safe_host(host, allow_localhost=True)


def test_postgresql(cfg: dict) -> dict:
    try:
        dsn = _resolve_postgres_dsn(cfg)
        _validate_postgres_dsn(dsn)
        import psycopg
        with psycopg.connect(dsn, connect_timeout=6, options="-c default_transaction_read_only=on") as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database(), version()")
                db, ver = cur.fetchone()
        return {"ok": True, "health": "healthy", "detail": f"Connected read-only to PostgreSQL '{db}' ({str(ver).split(',')[0]})."}
    except Exception as e:
        return {"ok": False, "health": "error", "detail": f"PostgreSQL connection failed: {str(e)[:180]}"}


def fetch_postgresql(cfg: dict) -> tuple[str, list[dict], dict]:
    dsn = _resolve_postgres_dsn(cfg)
    _validate_postgres_dsn(dsn)
    target = (cfg.get("schema") or "public.orders").strip()
    row_limit = max(1, min(int(cfg.get("row_limit") or 1000), 2000))
    import psycopg
    tables: list[str] = []
    rows: list[dict] = []
    with psycopg.connect(dsn, connect_timeout=6, options="-c default_transaction_read_only=on") as conn:
        with conn.cursor() as cur:
            if "," in target:
                tables = [t.strip() for t in target.split(",") if t.strip()]
            elif "." not in target:
                if not re.match(r"^[A-Za-z0-9_]+$", target):
                    raise ValueError("schema name must contain only alphanumeric or underscore characters")
                cur.execute(
                    "SELECT table_schema || '.' || table_name FROM information_schema.tables "
                    "WHERE table_schema = %s AND table_type = 'BASE TABLE' ORDER BY table_name",
                    (target,),
                )
                tables = [r[0] for r in cur.fetchall()]
            else:
                tables = [target]

            for tbl in tables:
                if not re.match(r"^[A-Za-z0-9_.]+$", tbl):
                    raise ValueError(f"invalid table identifier: {tbl!r}")
                cur.execute(f"SELECT * FROM {tbl} ORDER BY 1 LIMIT %s", (row_limit,))
                cols = [d[0] for d in cur.description]
                for rec in cur.fetchall():
                    row = {
                        cols[i]: (
                            float(v)
                            if type(v).__name__ == "Decimal"
                            else (v if isinstance(v, (int, float, bool, str, type(None))) else str(v))
                        )
                        for i, v in enumerate(rec)
                    }
                    row.setdefault("source_system", "postgresql")
                    row["_table"] = tbl.split(".")[-1]
                    rows.append(row)
    first = target.split(",")[0].strip()
    hint = first.split(".")[0] if "." in first else first
    return hint, rows, {"tables": tables, "rows": len(rows), "row_limit": row_limit}


# --------------------------------------------------------------------------- QuickBooks Online

def _qbo_base(cfg: dict) -> str:
    env_mode = str(cfg.get("environment") or "production").strip().lower()
    if env_mode == "sandbox":
        return "https://sandbox-quickbooks.api.intuit.com"
    return "https://quickbooks.api.intuit.com"


def _qbo_token(cfg: dict, client: httpx.Client, force_refresh: bool = False) -> tuple[str, str, bool]:
    realm = (cfg.get("realm_id") or "").strip()
    if not realm:
        raise ValueError("QuickBooks realm_id (Company ID) is required")
    tok = (cfg.get("access_token") or "").strip()
    rtok = (cfg.get("refresh_token") or "").strip()
    if tok and not force_refresh:
        return realm, tok, False
    if rtok and settings.OAUTH_QUICKBOOKS_CLIENT_ID and settings.OAUTH_QUICKBOOKS_CLIENT_SECRET:
        import base64
        basic = base64.b64encode(
            f"{settings.OAUTH_QUICKBOOKS_CLIENT_ID}:{settings.OAUTH_QUICKBOOKS_CLIENT_SECRET}".encode()
        ).decode("ascii")
        r = client.post(
            "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer",
            data={"grant_type": "refresh_token", "refresh_token": rtok},
            headers={"Authorization": f"Basic {basic}", "Accept": "application/json"},
        )
        if r.status_code == 200 and r.json().get("access_token"):
            return realm, r.json()["access_token"], True
        raise RuntimeError(f"QuickBooks token refresh failed (HTTP {r.status_code})")
    if tok:
        return realm, tok, False
    raise ValueError("QuickBooks OAuth access_token is required")


def test_quickbooks(cfg: dict) -> dict:
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            realm, tok, _ = _qbo_token(cfg, client)
            r = client.get(
                f"{_qbo_base(cfg)}/v3/company/{realm}/companyinfo/{realm}",
                headers={"Authorization": f"Bearer {tok}", "Accept": "application/json"},
            )
            if r.status_code == 200:
                name = (r.json().get("CompanyInfo") or {}).get("CompanyName") or realm
                return {"ok": True, "health": "healthy", "detail": f"Connected to QuickBooks Online ({name})."}
            return {"ok": False, "health": "error", "detail": f"QuickBooks HTTP {r.status_code}: {r.text[:160]}"}
    except Exception as e:
        return {"ok": False, "health": "error", "detail": str(e)[:200]}


def fetch_quickbooks(cfg: dict) -> tuple[str, list[dict], dict]:
    rows: list[dict] = []
    meta: dict[str, Any] = {"customers": 0, "invoices": 0, "bills": 0, "items": 0}
    with httpx.Client(timeout=TIMEOUT) as client:
        realm, tok, refreshed = _qbo_token(cfg, client)
        if refreshed:
            meta["_refreshed_access_token"] = tok
        h = {"Authorization": f"Bearer {tok}", "Accept": "application/json"}
        base = f"{_qbo_base(cfg)}/v3/company/{realm}/query"

        def _q(base_sql: str, key: str) -> list[dict]:
            nonlocal tok, h
            items: list[dict] = []
            start = 1
            last_batch_len = 0
            last_page_size = 0
            while len(items) < MAX_RECORDS_PER_RESOURCE:
                page_size = min(200, MAX_RECORDS_PER_RESOURCE - len(items))
                if page_size <= 0:
                    break
                q = f"{base_sql} STARTPOSITION {start} MAXRESULTS {page_size}"
                r = client.get(base, params={"query": q}, headers=h)
                if r.status_code == 401 and (cfg.get("refresh_token") or "").strip():
                    _, tok, _ = _qbo_token(cfg, client, force_refresh=True)
                    meta["_refreshed_access_token"] = tok
                    h = {"Authorization": f"Bearer {tok}", "Accept": "application/json"}
                    r = client.get(base, params={"query": q}, headers=h)
                if r.status_code != 200:
                    break
                batch = (r.json().get("QueryResponse") or {}).get(key) or []
                last_batch_len = len(batch)
                last_page_size = page_size
                if not batch:
                    break
                items.extend(batch)
                start += len(batch)
                if len(batch) < page_size:
                    break
                if len(items) >= MAX_RECORDS_PER_RESOURCE:
                    break
            if len(items) >= MAX_RECORDS_PER_RESOURCE and last_batch_len == last_page_size:
                print(f"[connectors] QuickBooks {key} truncated at {MAX_RECORDS_PER_RESOURCE} records", flush=True)
                meta[f"{key.lower()}_truncated"] = True
            return items[:MAX_RECORDS_PER_RESOURCE]

        custs = _q("SELECT * FROM Customer", "Customer")
        meta["customers"] = len(custs)
        for c in custs:
            rows.append({
                "customer_id": c.get("DisplayName") or c.get("CompanyName") or str(c.get("Id")),
                "email": (c.get("PrimaryEmailAddr") or {}).get("Address") or "",
                "balance": float(c.get("Balance") or 0),
                "currency": (c.get("CurrencyRef") or {}).get("value") or "USD",
                "source_system": "quickbooks",
            })

        invs = _q("SELECT * FROM Invoice", "Invoice")
        meta["invoices"] = len(invs)
        for inv in invs:
            total = float(inv.get("TotalAmt") or 0)
            bal = float(inv.get("Balance") or 0)
            cname = (inv.get("CustomerRef") or {}).get("name") or "QuickBooks Customer"
            status = "paid" if bal <= 0.01 else "open"
            rows.append({
                "payment_id": inv.get("DocNumber") or f"QBO-{inv.get('Id')}",
                "order_id": f"qbo_inv_{inv.get('Id')}",
                "customer_id": cname,
                "amount": total,
                "revenue": total,
                "amount_due": bal,
                "status": status,
                "currency": (inv.get("CurrencyRef") or {}).get("value") or "USD",
                "source_system": "quickbooks",
            })

        bills = _q("SELECT * FROM Bill", "Bill")
        meta["bills"] = len(bills)
        for b in bills:
            vname = (b.get("VendorRef") or {}).get("name") or "QuickBooks Vendor"
            rows.append({
                "bill_id": b.get("DocNumber") or f"QBO-BILL-{b.get('Id')}",
                "external_id": f"qbo_bill_{b.get('Id')}",
                "supplier_id": vname,
                "cost": float(b.get("TotalAmt") or 0),
                "currency": (b.get("CurrencyRef") or {}).get("value") or "USD",
                "source_system": "quickbooks",
            })

        items = _q("SELECT * FROM Item WHERE Type = 'Inventory'", "Item")
        meta["items"] = len(items)
        for it in items:
            rows.append({
                "product_id": it.get("Name") or str(it.get("Id")),
                "sku": it.get("Sku") or str(it.get("Id")),
                "stock_units": float(it.get("QtyOnHand") or 0),
                "unit_price": float(it.get("UnitPrice") or 0),
                "unit_cost": float(it.get("PurchaseCost") or 0),
                "source_system": "quickbooks",
            })
    return "payments", rows, meta


# --------------------------------------------------------------------------- Xero Accounting

def _xero_token(cfg: dict, client: httpx.Client, force_refresh: bool = False) -> tuple[str, str, bool]:
    tid = (cfg.get("tenant_id_ext") or "").strip()
    if not tid:
        raise ValueError("Xero tenant_id_ext (Organization Tenant ID) is required")
    tok = (cfg.get("access_token") or "").strip()
    rtok = (cfg.get("refresh_token") or "").strip()
    if tok and not force_refresh:
        return tid, tok, False
    if rtok and settings.OAUTH_XERO_CLIENT_ID and settings.OAUTH_XERO_CLIENT_SECRET:
        import base64
        basic = base64.b64encode(
            f"{settings.OAUTH_XERO_CLIENT_ID}:{settings.OAUTH_XERO_CLIENT_SECRET}".encode()
        ).decode("ascii")
        r = client.post(
            "https://identity.xero.com/connect/token",
            data={"grant_type": "refresh_token", "refresh_token": rtok},
            headers={"Authorization": f"Basic {basic}"},
        )
        if r.status_code == 200 and r.json().get("access_token"):
            return tid, r.json()["access_token"], True
        raise RuntimeError(f"Xero token refresh failed (HTTP {r.status_code})")
    if tok:
        return tid, tok, False
    raise ValueError("Xero OAuth access_token is required")


def test_xero(cfg: dict) -> dict:
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            tid, tok, _ = _xero_token(cfg, client)
            r = client.get(
                "https://api.xero.com/api.xro/2.0/Organisation",
                headers={"Authorization": f"Bearer {tok}", "Xero-Tenant-Id": tid, "Accept": "application/json"},
            )
            if r.status_code == 200:
                orgs = r.json().get("Organisations") or [{}]
                name = orgs[0].get("Name") or tid
                return {"ok": True, "health": "healthy", "detail": f"Connected to Xero organization '{name}'."}
            return {"ok": False, "health": "error", "detail": f"Xero HTTP {r.status_code}: {r.text[:160]}"}
    except Exception as e:
        return {"ok": False, "health": "error", "detail": str(e)[:200]}


def fetch_xero(cfg: dict) -> tuple[str, list[dict], dict]:
    rows: list[dict] = []
    meta: dict[str, Any] = {"contacts": 0, "invoices": 0, "items": 0}
    with httpx.Client(timeout=TIMEOUT) as client:
        tid, tok, refreshed = _xero_token(cfg, client)
        if refreshed:
            meta["_refreshed_access_token"] = tok
        h = {"Authorization": f"Bearer {tok}", "Xero-Tenant-Id": tid, "Accept": "application/json"}

        def _get(ep: str, key: str) -> list[dict]:
            nonlocal tok, h
            items: list[dict] = []
            seen: set[str] = set()
            id_field = {"Contacts": "ContactID", "Invoices": "InvoiceID", "Items": "ItemID"}.get(key)
            page = 1
            while len(items) < MAX_RECORDS_PER_RESOURCE:
                url = f"https://api.xero.com/api.xro/2.0/{ep}?page={page}"
                r = client.get(url, headers=h)
                if r.status_code == 401 and (cfg.get("refresh_token") or "").strip():
                    _, tok, _ = _xero_token(cfg, client, force_refresh=True)
                    meta["_refreshed_access_token"] = tok
                    h = {"Authorization": f"Bearer {tok}", "Xero-Tenant-Id": tid, "Accept": "application/json"}
                    r = client.get(url, headers=h)
                if r.status_code != 200:
                    break
                batch = r.json().get(key) or []
                if not batch:
                    break
                new_count = 0
                for rec in batch:
                    if id_field:
                        rid = str(rec.get(id_field))
                        if rid in seen:
                            continue
                        seen.add(rid)
                    items.append(rec)
                    new_count += 1
                    if len(items) >= MAX_RECORDS_PER_RESOURCE:
                        break
                if new_count == 0:
                    break
                if len(items) >= MAX_RECORDS_PER_RESOURCE:
                    break
                page += 1
            if len(items) >= MAX_RECORDS_PER_RESOURCE:
                print(f"[connectors] Xero {key} truncated at {MAX_RECORDS_PER_RESOURCE} records", flush=True)
                meta[f"{key.lower()}_truncated"] = True
            return items

        contacts = _get("Contacts", "Contacts")
        meta["contacts"] = len(contacts)
        for c in contacts:
            if c.get("IsCustomer"):
                rows.append({
                    "customer_id": c.get("Name") or str(c.get("ContactID")),
                    "email": c.get("EmailAddress") or "",
                    "source_system": "xero",
                })
            elif c.get("IsSupplier"):
                rows.append({
                    "supplier_id": c.get("Name") or str(c.get("ContactID")),
                    "source_system": "xero",
                })

        invs = _get("Invoices", "Invoices")
        meta["invoices"] = len(invs)
        for inv in invs:
            inv_type = str(inv.get("Type") or "").upper()
            cname = (inv.get("Contact") or {}).get("Name") or "Xero Account"
            total = float(inv.get("Total") or 0)
            due = float(inv.get("AmountDue") or 0)
            raw_st = str(inv.get("Status") or "").upper()
            if inv_type == "ACCREC":
                if raw_st in ("VOIDED", "DELETED"):
                    status = "void"
                else:
                    status = "paid" if (raw_st == "PAID" or due <= 0.01) else "open"
                rows.append({
                    "payment_id": inv.get("InvoiceNumber") or str(inv.get("InvoiceID")),
                    "order_id": f"xro_inv_{inv.get('InvoiceID')}",
                    "customer_id": cname,
                    "amount": total,
                    "revenue": total,
                    "amount_due": due,
                    "status": status,
                    "currency": inv.get("CurrencyCode") or "USD",
                    "source_system": "xero",
                })
            elif inv_type == "ACCPAY":
                rows.append({
                    "bill_id": inv.get("InvoiceNumber") or f"XRO-BILL-{inv.get('InvoiceID')}",
                    "external_id": f"xro_bill_{inv.get('InvoiceID')}",
                    "supplier_id": cname,
                    "cost": total,
                    "status": "void" if raw_st in ("VOIDED", "DELETED") else ("paid" if (raw_st == "PAID" or due <= 0.01) else "open"),
                    "currency": inv.get("CurrencyCode") or "USD",
                    "source_system": "xero",
                })

        items = _get("Items", "Items")
        meta["items"] = len(items)
        for it in items:
            rows.append({
                "product_id": it.get("Name") or it.get("Code") or str(it.get("ItemID")),
                "sku": it.get("Code") or str(it.get("ItemID")),
                "stock_units": float(it.get("QuantityOnHand") or 0),
                "unit_price": float((it.get("SalesDetails") or {}).get("UnitPrice") or 0),
                "unit_cost": float((it.get("PurchaseDetails") or {}).get("UnitPrice") or 0),
                "source_system": "xero",
            })
    return "payments", rows, meta


# --------------------------------------------------------------------------- Dispatchers

LIVE_TESTERS = {
    "stripe": test_stripe,
    "shopify": test_shopify,
    "hubspot": test_hubspot,
    "salesforce": test_salesforce,
    "zoho_crm": test_zoho,
    "quickbooks": test_quickbooks,
    "xero": test_xero,
    "postgresql": test_postgresql,
}

LIVE_FETCHERS = {
    "stripe": fetch_stripe,
    "shopify": fetch_shopify,
    "hubspot": fetch_hubspot,
    "salesforce": fetch_salesforce,
    "zoho_crm": fetch_zoho,
    "quickbooks": fetch_quickbooks,
    "xero": fetch_xero,
    "postgresql": fetch_postgresql,
}


def run_live_test(provider_key: str, cfg: dict, force_live: bool | None = None) -> dict | None:
    use_live = (not _is_test_env()) if force_live is None else force_live
    if not use_live:
        return None
    fn = LIVE_TESTERS.get(provider_key)
    if not fn:
        return None
    return fn(cfg)


def run_live_fetch(provider_key: str, cfg: dict, force_live: bool | None = None) -> tuple[str, list[dict], dict] | None:
    use_live = (not _is_test_env()) if force_live is None else force_live
    if not use_live:
        return None
    fn = LIVE_FETCHERS.get(provider_key)
    if not fn:
        return None
    return fn(cfg)
