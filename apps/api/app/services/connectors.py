"""Live external SaaS & database connector engine for B-X Nexus.

Supports real API authentication, health checks, and record extraction for:
- Stripe (Test & Live keys via Bearer REST API)
- Shopify (Admin API token shpat_... OR OAuth client_credentials exchange)
- HubSpot (CRM v3 Private App token pat-... with clear diagnostic for dev keys)
- Salesforce (SOQL REST API v60.0)
- Zoho CRM (v6 REST API with OAuth token / refresh_token support)
- PostgreSQL (read-only SELECT query via psycopg)

Never logs or echoes raw credentials in returned diagnostics.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
from typing import Any
from urllib.parse import urlparse

import httpx

TIMEOUT = httpx.Timeout(15.0, connect=8.0)
_ZOHO_ACCOUNTS_RE = re.compile(r"^https://accounts\.zoho\.(com|eu|in|com\.au|jp|ca|com\.cn)$", re.IGNORECASE)
_BLOCKED_HOSTS = {"metadata.google.internal", "metadata.goog", "169.254.169.254", "100.100.100.200"}


def _is_test_env() -> bool:
    return bool(os.environ.get("PYTEST_CURRENT_TEST"))


def _allow_local_connectors() -> bool:
    env = (os.environ.get("APP_ENV") or "development").strip().lower()
    if os.environ.get("ALLOW_LOCAL_CONNECTORS") == "1":
        return True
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
            return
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
    return s


def _validate_https_url(url: str) -> str:
    u = (url or "").strip().rstrip("/")
    parsed = urlparse(u)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise ValueError(f"invalid URL: {u!r}")
    _assert_safe_host(parsed.hostname or "", allow_localhost=False)
    return u


# --------------------------------------------------------------------------- Stripe

def _stripe_headers(cfg: dict) -> dict:
    key = (cfg.get("api_key") or "").strip()
    if not key:
        raise ValueError("Stripe api_key is required")
    return {"Authorization": f"Bearer {key}"}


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
    meta = {"customers": 0, "products": 0, "invoices": 0, "charges": 0, "livemode": False}
    with httpx.Client(timeout=TIMEOUT) as client:
        bal = client.get("https://api.stripe.com/v1/balance", headers=h)
        if bal.status_code != 200:
            err = bal.json().get("error", {}).get("message") if "json" in bal.headers.get("content-type", "") else bal.text[:160]
            raise RuntimeError(f"Stripe auth failed ({bal.status_code}): {err}")
        meta["livemode"] = bool(bal.json().get("livemode"))

        cust_map: dict[str, str] = {}
        rc = client.get("https://api.stripe.com/v1/customers?limit=50", headers=h)
        if rc.status_code == 200:
            customers = rc.json().get("data", [])
            meta["customers"] = len(customers)
            for c in customers:
                cname = c.get("name") or c.get("email") or c["id"]
                cust_map[c["id"]] = cname
                rows.append({
                    "customer_id": cname,
                    "external_id": c["id"],
                    "email": c.get("email") or "",
                    "currency": (c.get("currency") or "usd").upper(),
                    "balance": round((c.get("balance") or 0) / 100.0, 2),
                    "source_system": "stripe",
                })

        rp = client.get("https://api.stripe.com/v1/products?limit=50", headers=h)
        if rp.status_code == 200:
            products = rp.json().get("data", [])
            meta["products"] = len(products)
            for p in products:
                rows.append({
                    "product_id": p.get("name") or p["id"],
                    "external_id": p["id"],
                    "active": bool(p.get("active", True)),
                    "source_system": "stripe",
                })

        ri = client.get("https://api.stripe.com/v1/invoices?limit=50", headers=h)
        if ri.status_code == 200:
            invoices = ri.json().get("data", [])
            meta["invoices"] = len(invoices)
            for inv in invoices:
                cid = inv.get("customer") or ""
                cname = inv.get("customer_name") or cust_map.get(cid) or inv.get("customer_email") or cid or "Stripe Customer"
                rows.append({
                    "payment_id": inv.get("number") or inv["id"],
                    "order_id": inv["id"],
                    "customer_id": cname,
                    "revenue": round((inv.get("amount_paid") or inv.get("amount_due") or 0) / 100.0, 2),
                    "amount": round((inv.get("total") or 0) / 100.0, 2),
                    "status": inv.get("status") or "open",
                    "currency": (inv.get("currency") or "usd").upper(),
                    "source_system": "stripe",
                })

        rch = client.get("https://api.stripe.com/v1/charges?limit=50", headers=h)
        if rch.status_code == 200:
            charges = rch.json().get("data", [])
            meta["charges"] = len(charges)
            for ch in charges:
                cid = ch.get("customer") or ""
                cname = cust_map.get(cid) or (ch.get("billing_details") or {}).get("name") or (ch.get("billing_details") or {}).get("email") or "Stripe Customer"
                rows.append({
                    "payment_id": ch["id"],
                    "customer_id": cname,
                    "amount": round((ch.get("amount") or 0) / 100.0, 2),
                    "revenue": round((ch.get("amount_captured") or ch.get("amount") or 0) / 100.0, 2),
                    "status": ch.get("status") or "succeeded",
                    "currency": (ch.get("currency") or "usd").upper(),
                    "source_system": "stripe",
                })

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
    meta = {"products": 0, "orders": 0, "customers": 0}
    with httpx.Client(timeout=TIMEOUT) as client:
        domain, tok = _shopify_resolve_token(cfg, client)
        h = {"X-Shopify-Access-Token": tok}

        rp = client.get(f"https://{domain}/admin/api/2025-01/products.json?limit=50", headers=h)
        if rp.status_code == 200:
            prods = rp.json().get("products", [])
            meta["products"] = len(prods)
            for p in prods:
                v0 = (p.get("variants") or [{}])[0]
                rows.append({
                    "product_id": p.get("title") or str(p["id"]),
                    "sku": v0.get("sku") or str(p["id"]),
                    "stock_units": int(v0.get("inventory_quantity") or 0),
                    "unit_price": float(v0.get("price") or 0),
                    "vendor": p.get("vendor") or "",
                    "source_system": "shopify",
                })

        ro = client.get(f"https://{domain}/admin/api/2025-01/orders.json?status=any&limit=50", headers=h)
        if ro.status_code == 200:
            orders = ro.json().get("orders", [])
            meta["orders"] = len(orders)
            for o in orders:
                cust = o.get("customer") or {}
                cname = f"{cust.get('first_name', '')} {cust.get('last_name', '')}".strip() or cust.get("email") or "Guest"
                first_item = (o.get("line_items") or [{}])[0]
                rows.append({
                    "order_id": o.get("name") or str(o["id"]),
                    "customer_id": cname,
                    "product_id": first_item.get("title") or "Order Item",
                    "quantity": sum(int(li.get("quantity") or 0) for li in (o.get("line_items") or [])),
                    "revenue": float(o.get("total_price") or 0),
                    "status": o.get("financial_status") or "pending",
                    "source_system": "shopify",
                })

        rc = client.get(f"https://{domain}/admin/api/2025-01/customers.json?limit=50", headers=h)
        if rc.status_code == 200:
            custs = rc.json().get("customers", [])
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
    return "orders", rows, meta


# --------------------------------------------------------------------------- HubSpot

def _hubspot_resolve_token(cfg: dict, client: httpx.Client) -> tuple[str, str]:
    """Return (bearer_token, portal_label). Supports both Private App tokens
    (pat-...) and Personal Access Keys (CiR...) via HubSpot's refresh exchange."""
    tok = (cfg.get("api_key") or "").strip()
    if not tok:
        raise ValueError("HubSpot token (pat-... or Personal Access Key) is required")
    if tok.startswith("pat-"):
        return tok, "HubSpot CRM v3"
    # Try HubSpot Personal Access Key (PAK) exchange first when token isn't pat-...
    r = client.post(
        "https://api.hubapi.com/localdevauth/v1/auth/refresh",
        json={"encodedOAuthRefreshToken": tok},
    )
    if r.status_code == 200 and r.json().get("oauthAccessToken"):
        data = r.json()
        label = data.get("hubName") or f"HubSpot portal {data.get('hubId', '')}".strip()
        return data["oauthAccessToken"], label
    # Fall back to raw bearer (e.g. direct OAuth access token)
    return tok, "HubSpot CRM v3"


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
    meta = {"companies": 0, "deals": 0, "contacts": 0}
    with httpx.Client(timeout=TIMEOUT) as client:
        bearer, label = _hubspot_resolve_token(cfg, client)
        meta["portal"] = label
        h = {"Authorization": f"Bearer {bearer}"}
        rc = client.get("https://api.hubapi.com/crm/v3/objects/companies?limit=50&properties=name,domain,industry,annualrevenue", headers=h)
        if rc.status_code == 401:
            raise RuntimeError("HubSpot auth failed (401). Provide a valid Private App token (pat-...) or Personal Access Key.")
        if rc.status_code == 200:
            comps = rc.json().get("results", [])
            meta["companies"] = len(comps)
            for c in comps:
                p = c.get("properties") or {}
                rows.append({
                    "customer_id": p.get("name") or c["id"],
                    "domain": p.get("domain") or "",
                    "industry": p.get("industry") or "",
                    "annual_revenue": float(p.get("annualrevenue") or 0),
                    "source_system": "hubspot",
                })

        rd = client.get("https://api.hubapi.com/crm/v3/objects/deals?limit=50&properties=dealname,amount,dealstage,closedate", headers=h)
        if rd.status_code == 200:
            deals = rd.json().get("results", [])
            meta["deals"] = len(deals)
            for d in deals:
                p = d.get("properties") or {}
                dname = p.get("dealname") or d["id"]
                inferred_cust = dname.split(" - ")[0].strip() if " - " in dname else None
                rows.append({
                    "order_id": dname,
                    **({"customer_id": inferred_cust} if inferred_cust else {}),
                    "revenue": float(p.get("amount") or 0),
                    "stage": p.get("dealstage") or "",
                    "close_date": p.get("closedate") or "",
                    "source_system": "hubspot",
                })

        rk = client.get("https://api.hubapi.com/crm/v3/objects/contacts?limit=50&properties=firstname,lastname,email,company", headers=h)
        if rk.status_code == 200:
            contacts = rk.json().get("results", [])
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


def fetch_salesforce(cfg: dict) -> tuple[str, list[dict], dict]:
    base = _validate_https_url(cfg.get("instance_url") or "")
    tok = (cfg.get("access_token") or "").strip()
    if not tok:
        raise ValueError("Salesforce access_token is required")
    h = {"Authorization": f"Bearer {tok}"}
    rows: list[dict] = []
    meta = {"accounts": 0, "opportunities": 0}
    with httpx.Client(timeout=TIMEOUT) as client:
        ra = client.get(f"{base}/services/data/v60.0/query", params={"q": "SELECT Id, Name, Industry, AnnualRevenue FROM Account LIMIT 50"}, headers=h)
        if ra.status_code != 200:
            raise RuntimeError(f"Salesforce query failed (HTTP {ra.status_code}): {ra.text[:180]}")
        accs = ra.json().get("records", [])
        meta["accounts"] = len(accs)
        for a in accs:
            rows.append({
                "customer_id": a.get("Name") or a["Id"],
                "industry": a.get("Industry") or "",
                "annual_revenue": float(a.get("AnnualRevenue") or 0),
                "source_system": "salesforce",
            })

        ro = client.get(f"{base}/services/data/v60.0/query", params={"q": "SELECT Id, Name, Amount, StageName, Account.Name FROM Opportunity LIMIT 50"}, headers=h)
        if ro.status_code == 200:
            opps = ro.json().get("records", [])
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
            r = client.get(f"{api_domain}/crm/v6/{mod}", params={"fields": flds, "per_page": 50}, headers=h)
            if r.status_code == 401 and (cfg.get("refresh_token") or "").strip():
                api_domain, tok, _ = _zoho_token(cfg, client, force_refresh=True)
                meta["_refreshed_access_token"] = tok
                h = {"Authorization": f"Zoho-oauthtoken {tok}"}
                r = client.get(f"{api_domain}/crm/v6/{mod}", params={"fields": flds, "per_page": 50}, headers=h)
            if r.status_code == 401:
                raise RuntimeError(f"Zoho auth failed (401): {r.text[:160]}")
            if r.status_code == 200:
                data = r.json().get("data", [])
                meta[key_name] = len(data)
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
    return "orders", rows, meta


# --------------------------------------------------------------------------- PostgreSQL

def _validate_postgres_dsn(dsn: str) -> None:
    parsed = urlparse(dsn)
    host = parsed.hostname or ""
    if not host:
        m = re.search(r"host=([^\s]+)", dsn)
        host = m.group(1) if m else ""
    if host:
        _assert_safe_host(host, allow_localhost=True)


def test_postgresql(cfg: dict) -> dict:
    dsn = (cfg.get("connection_string") or "").strip()
    if not dsn:
        return {"ok": False, "health": "degraded", "detail": "PostgreSQL connection_string is required."}
    try:
        _validate_postgres_dsn(dsn)
        import psycopg
        with psycopg.connect(dsn, connect_timeout=6) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database(), version()")
                db, ver = cur.fetchone()
        return {"ok": True, "health": "healthy", "detail": f"Connected to PostgreSQL '{db}' ({str(ver).split(',')[0]})."}
    except Exception as e:
        return {"ok": False, "health": "error", "detail": f"PostgreSQL connection failed: {str(e)[:180]}"}


def fetch_postgresql(cfg: dict) -> tuple[str, list[dict], dict]:
    dsn = (cfg.get("connection_string") or "").strip()
    if not dsn:
        raise ValueError("PostgreSQL connection_string is required")
    _validate_postgres_dsn(dsn)
    target = (cfg.get("schema") or "public.orders").strip()
    import psycopg
    tables: list[str] = []
    rows: list[dict] = []
    with psycopg.connect(dsn, connect_timeout=6) as conn:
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
                cur.execute(f"SELECT * FROM {tbl} LIMIT 200")
                cols = [d[0] for d in cur.description]
                for rec in cur.fetchall():
                    row = {cols[i]: (float(v) if type(v).__name__ == "Decimal" else (v if isinstance(v, (int, float, bool, str, type(None))) else str(v))) for i, v in enumerate(rec)}
                    row.setdefault("source_system", "postgresql")
                    row["_table"] = tbl.split(".")[-1]
                    rows.append(row)
    first = target.split(",")[0].strip()
    hint = first.split(".")[0] if "." in first else first
    return hint, rows, {"tables": tables, "rows": len(rows)}


# --------------------------------------------------------------------------- Dispatchers

LIVE_TESTERS = {
    "stripe": test_stripe,
    "shopify": test_shopify,
    "hubspot": test_hubspot,
    "salesforce": test_salesforce,
    "zoho_crm": test_zoho,
    "postgresql": test_postgresql,
}

LIVE_FETCHERS = {
    "stripe": fetch_stripe,
    "shopify": fetch_shopify,
    "hubspot": fetch_hubspot,
    "salesforce": fetch_salesforce,
    "zoho_crm": fetch_zoho,
    "postgresql": fetch_postgresql,
}


def run_live_test(provider_key: str, cfg: dict, force_live: bool | None = None) -> dict | None:
    """Return live test result for supported providers, or None if not live-tested."""
    use_live = (not _is_test_env()) if force_live is None else force_live
    if not use_live:
        return None
    fn = LIVE_TESTERS.get(provider_key)
    if not fn:
        return None
    return fn(cfg)


def run_live_fetch(provider_key: str, cfg: dict, force_live: bool | None = None) -> tuple[str, list[dict], dict] | None:
    """Fetch live records from a supported provider, or return None to fall back."""
    use_live = (not _is_test_env()) if force_live is None else force_live
    if not use_live:
        return None
    fn = LIVE_FETCHERS.get(provider_key)
    if not fn:
        return None
    return fn(cfg)
