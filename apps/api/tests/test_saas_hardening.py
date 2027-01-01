"""Comprehensive Devil's Advocate SaaS Hardening & Security Regression Suite.

Verifies every P0 security fix, engine bug fix, BI/analytics query, workflow
governance/write-back, IAM/MFA/API-key/multi-org flow, and billing entitlement.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid

from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.secret_box import decrypt_secret, encrypt_secret
from app.core.security import _totp_at
from app.main import app


def _signup(org_prefix: str = "SecOrg"):
    c = TestClient(app)
    uid = uuid.uuid4().hex[:8]
    email = f"owner-{uid}@sec.co"
    r = c.post("/auth/signup", json={"org": f"{org_prefix}-{uid}", "email": email, "password": "Password123!"})
    assert r.status_code == 200, r.text
    j = r.json()
    return c, {"Authorization": f"Bearer {j['access_token']}"}, j, email


def test_aes_256_gcm_independent_from_jwt_secret(monkeypatch):
    monkeypatch.setattr(settings, "SECRET_ENCRYPTION_KEY", "k" * 40)
    monkeypatch.setattr(settings, "JWT_SECRET", "jwt-secret-one-xxxxxxxxxxxxxxxxxxxxxxxx")
    ct = encrypt_secret("sk_live_super_secret")
    assert ct.startswith("enc:v2:k1:")
    # Rotating JWT_SECRET must NOT break decrypting stored connector secrets!
    monkeypatch.setattr(settings, "JWT_SECRET", "jwt-secret-rotated-yyyyyyyyyyyyyyyyyyyy")
    assert decrypt_secret(ct) == "sk_live_super_secret"
    # Tampered ciphertext must raise ValueError instead of silently returning ""
    bad_ct = ct[:-4] + "AAAA"
    raised = False
    try:
        decrypt_secret(bad_ct)
    except ValueError:
        raised = True
    assert raised


def test_webhook_secret_shown_once_stripped_on_get_and_hmac_verified():
    c, H, _, _ = _signup("WhSec")
    cr = c.post(
        "/integrations/",
        json={"provider_key": "stripe", "name": "Stripe Billing", "config": {"api_key": "sk_test_123"}},
        headers=H,
    )
    assert cr.status_code == 200
    created = cr.json()
    secret = created.get("webhook_secret")
    assert secret and secret.startswith("bxwh_")

    # GET /integrations/ MUST NEVER expose webhook_secret!
    listed = c.get("/integrations/", headers=H).json()
    assert len(listed) == 1
    assert "webhook_secret" not in listed[0]
    assert listed[0]["has_webhook_secret"] is True

    # Verify native Stripe-Signature HMAC-SHA256 webhook ingestion works
    body_obj = {
        "type": "invoice.paid",
        "data": {
            "object": {
                "id": "in_test_99",
                "number": "INV-0099",
                "customer_name": "Kaveri Engineering",
                "amount_paid": 250000,
                "total": 250000,
                "status": "paid",
            }
        },
    }
    raw = json.dumps(body_obj).encode("utf-8")
    ts = str(int(time.time()))
    mac = hmac.new(secret.encode("utf-8"), f"{ts}.".encode("utf-8") + raw, hashlib.sha256).hexdigest()
    wh = c.post(
        f"/integrations/webhook/{created['id']}",
        content=raw,
        headers={"Content-Type": "application/json", "Stripe-Signature": f"t={ts},v1={mac}"},
    )
    assert wh.status_code == 200, wh.text
    assert wh.json()["accepted"] is True

    # Rotate webhook secret revokes old secret
    rot = c.post(f"/integrations/{created['id']}/rotate-webhook-secret", headers=H)
    assert rot.status_code == 200
    assert rot.json()["webhook_secret"] != secret
    bad_old = c.post(
        f"/integrations/webhook/{created['id']}",
        content=raw,
        headers={"Content-Type": "application/json", "X-BX-Webhook-Secret": secret},
    )
    assert bad_old.status_code == 403


def test_logout_jti_revocation_and_fired_user_immediate_401():
    c, H, j, _ = _signup("Revoke")
    # Invite analyst
    uid = uuid.uuid4().hex[:8]
    a_email = f"analyst-{uid}@sec.co"
    inv = c.post("/auth/users", json={"email": a_email, "password": "Password123!", "role": "Analyst"}, headers=H)
    assert inv.status_code == 200
    a_uid = inv.json()["id"]
    a_tok = c.post("/auth/login", json={"email": a_email, "password": "Password123!"}).json()["access_token"]
    HA = {"Authorization": f"Bearer {a_tok}"}
    assert c.get("/auth/me", headers=HA).status_code == 200

    # Delete/fire analyst -> existing JWT MUST fail immediately with 401!
    assert c.delete(f"/auth/users/{a_uid}", headers=H).status_code == 200
    assert c.get("/auth/me", headers=HA).status_code == 401

    # Owner logs out -> existing access_token JTI MUST fail immediately with 401!
    assert c.post("/auth/logout", headers=H).status_code == 200
    assert c.get("/auth/me", headers=H).status_code == 401


def test_metrics_auth_and_viewer_audit_leak_closed():
    c, H, _, _ = _signup("Metrics")
    # Unauthenticated /metrics rejected (use a fresh cookie-free client)
    anon = TestClient(app)
    assert anon.get("/metrics").status_code == 401
    assert anon.get("/metrics/prometheus").status_code == 401
    # Owner allowed
    assert c.get("/metrics", headers=H).status_code == 200
    # Audit CSV & JSON export allowed for Owner
    assert c.get("/audit/export?format=csv", headers=H).status_code == 200
    assert c.get("/audit/export?format=json", headers=H).status_code == 200

    # Invite Viewer -> Viewer blocked from /metrics, /audit/export, AND gets zero audit events in /sync & /operations/feed
    v_email = f"viewer-{uuid.uuid4().hex[:6]}@sec.co"
    c.post("/auth/users", json={"email": v_email, "password": "Password123!", "role": "Viewer"}, headers=H)
    v_tok = c.post("/auth/login", json={"email": v_email, "password": "Password123!"}).json()["access_token"]
    HV = {"Authorization": f"Bearer {v_tok}"}
    assert c.get("/metrics", headers=HV).status_code == 403
    assert c.get("/audit/export?format=csv", headers=HV).status_code == 403
    sync_body = c.get("/sync", headers=HV).json()
    assert sync_body["recent_audit"] == []
    feed = c.get("/operations/feed", headers=HV).json()
    assert all(ev.get("kind") != "audit" for ev in feed)


def test_ssrf_blocked_in_production_using_settings_env(monkeypatch):
    from app.services import connectors as conn_svc
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_CONNECTORS", False)
    for bad_url in ("http://169.254.169.254/latest/meta-data", "https://127.0.0.1/admin", "http://example.com"):
        raised = False
        try:
            conn_svc._validate_https_url(bad_url)
        except ValueError:
            raised = True
        assert raised, f"expected SSRF/HTTPS rejection for {bad_url}"


def test_simulation_physics_lead_time_delay_never_improves_and_sku_excluded():
    from app.services import simulation as sim
    nodes = [
        {"id": "s1", "type": "Supplier", "name": "Acme Metals", "properties": {"lead_time": 4, "capacity": 100}},
        {"id": "s2", "type": "Supplier", "name": "ERP Vendor", "properties": {"lead_time_days": 9, "capacity": 100}},
        {"id": "m1", "type": "Material", "name": "Steel", "properties": {"stock_units": 500}},
        {"id": "p1", "type": "Product", "name": "Widget", "properties": {"sku": 15691721209694, "stock_units": 200}},
    ]
    edges = [
        {"id": "e1", "source_node": "s1", "target_node": "m1", "type": "supplies"},
        {"id": "e2", "source_node": "s2", "target_node": "m1", "type": "supplies"},
        {"id": "e3", "source_node": "m1", "target_node": "p1", "type": "feeds"},
    ]
    ctx = sim.build_context(nodes)
    assert "Product.sku" not in ctx, "identifier sku must never be aggregated as numeric metric"
    res = sim.run(nodes, edges, [], [{"target": "Supplier.lead_time", "value": 4.6}], duration_days=14)
    # Increasing lead_time +15% must CONTRACT downstream stock_units (not expand by +23.5%!)
    mat_delta = res["deltas"].get("Material.stock_units")
    assert mat_delta is not None
    assert mat_delta["after"] < mat_delta["before"], f"expected contraction on lead_time delay, got {mat_delta}"


def test_cross_system_bridges_never_count_same_system():
    c, H, _, _ = _signup("Bridge")
    n1 = c.post("/graph/nodes", json={"type": "Supplier", "name": "SupA", "properties": {"lead_time": 5}}, headers=H).json()
    n2 = c.post("/graph/nodes", json={"type": "Material", "name": "MatA", "properties": {"stock_units": 50}}, headers=H).json()
    # Both nodes from same system (core)
    c.post("/graph/edges", json={"source_node": n1["id"], "target_node": n2["id"], "type": "supplies"}, headers=H)
    lin = c.get("/integrations/lineage", headers=H).json()
    for b in lin["bridges"]:
        assert b["from_system"] != b["to_system"], f"false same-system bridge: {b}"


def test_mfa_totp_api_keys_password_reset_and_multi_org():
    c, H, _, email = _signup("IAM")
    # 1. TOTP MFA setup + enable + login enforcement
    setup = c.post("/auth/mfa/setup", headers=H).json()
    code = _totp_at(setup["secret"], int(time.time() // 30))
    assert c.post("/auth/mfa/enable", json={"code": code}, headers=H).status_code == 200
    assert c.post("/auth/login", json={"email": email, "password": "Password123!"}).status_code == 403
    assert c.post("/auth/login", json={"email": email, "password": "Password123!", "totp_code": code}).status_code == 200

    # 2. Programmatic API Key lifecycle
    ak = c.post("/auth/api-keys", json={"name": "CI ETL", "role": "Analyst"}, headers=H).json()
    raw_key = ak["api_key"]
    assert raw_key.startswith("bxk_live_")
    assert c.get("/graph/nodes", headers={"X-API-Key": raw_key}).status_code == 200
    assert c.delete(f"/auth/api-keys/{ak['id']}", headers=H).status_code == 200
    assert c.get("/graph/nodes", headers={"X-API-Key": raw_key}).status_code == 401

    # 3. Multi-org workspace creation & switch (requires verified email to prevent cross-tenant takeover)
    vr = c.post("/auth/verify-email/request", headers=H).json()
    assert c.post("/auth/verify-email", json={"token": vr["dev_verify_token"]}, headers=H).status_code == 200
    ws2 = c.post("/auth/workspaces", json={"org": "Second Subsidiary"}, headers=H).json()
    all_ws = c.get("/auth/workspaces", headers=H).json()
    assert len(all_ws) == 2
    sw = c.post("/auth/switch-org", json={"tenant_id": ws2["tenant_id"]}, headers=H)
    assert sw.status_code == 200

    # 4. Password reset invalidates old password
    rr = c.post("/auth/password-reset/request", json={"email": email}).json()
    assert "dev_reset_token" in rr
    rc = c.post("/auth/password-reset/confirm", json={"token": rr["dev_reset_token"], "new_password": "NewPassword456!"})
    assert rc.status_code == 200
    assert c.post("/auth/login", json={"email": email, "password": "Password123!", "totp_code": code}).status_code == 401
    assert c.post("/auth/login", json={"email": email, "password": "NewPassword456!", "totp_code": code}).status_code == 200


def test_ai_conversations_analytics_bi_and_billing_plans():
    c, H, _, _ = _signup("SaaS")
    c.post("/ingest/seed", headers=H)

    # Multi-turn persisted conversation
    r1 = c.post("/ai/ask", json={"question": "What are our top risks?", "conversation_id": "new"}, headers=H)
    assert r1.status_code == 200
    cid = r1.json().get("conversation_id")
    assert cid
    r2 = c.post("/ai/ask", json={"question": "What formulas exist?", "conversation_id": cid}, headers=H)
    assert r2.status_code == 200
    # Read question about formulas must NOT silently insert a pending proposal
    assert "proposal" not in r2.json()
    conv = c.get(f"/ai/conversations/{cid}", headers=H).json()
    assert len(conv["messages"]) == 4

    # Real BI analytics summary + custom chart query
    s = c.get("/analytics/summary?days=30", headers=H).json()
    assert "kpis" in s and "time_series" in s
    q = c.post("/analytics/query", json={"group_by": "type", "metric": "count", "agg": "count"}, headers=H).json()
    assert len(q["series"]) >= 1

    # Billing plan & upgrade
    plan = c.get("/billing/plan", headers=H).json()
    assert plan["subscription"]["plan_key"] == "starter"
    up = c.post("/billing/upgrade", json={"plan_key": "growth"}, headers=H).json()
    assert up["ok"] is True and up["plan"]["key"] == "growth"

    # Workflow inventory_replenishment execution creates operational task
    wf = c.post(
        "/operations/workflows",
        json={"title": "Replenish steel stock", "workflow_type": "inventory_replenishment", "submit": True},
        headers=H,
    ).json()
    assert c.post(f"/operations/workflows/{wf['id']}/transition", json={"action": "approve", "note": "Approved"}, headers=H).status_code == 200
    ex = c.post(f"/operations/workflows/{wf['id']}/transition", json={"action": "execute"}, headers=H).json()
    assert ex["status"] == "executed"
    assert any("Dispatched operational task" in e for e in ex["execution_result"]["effects"])


def test_single_source_of_truth_financial_parity(monkeypatch):
    """Dashboard, Analytics, Graph Entity Rollup, and AI Copilot must report 100% identical numbers.

    Covers:
    - Order -[settles]-> Payment deduplication (zero Stripe double-counting)
    - Cross-system CRM Deal <-> Billing Invoice deduplication (same customer + amount)
    - Accounting identity: Collected + Open/Unpaid AR == Booked Revenue
    - Customer AR attribution across both Stripe open invoices & core Receivables
    - Production COGS -> Gross Margin & tracked Stock Cover critical item ranking
    """
    from app.services.ai import tools as ai_tools

    c, H, j, _ = _signup("LedgerParity")
    tid = j["tenant_id"]

    # Seed customers
    cust_a = c.post("/graph/nodes", json={"type": "Customer", "name": "Alpha Sports", "properties": {"balance": 0}}, headers=H).json()
    cust_b = c.post("/graph/nodes", json={"type": "Customer", "name": "Beta Retailers", "properties": {"balance": 0}}, headers=H).json()
    cust_c = c.post("/graph/nodes", json={"type": "Customer", "name": "Gamma Traders", "properties": {"balance": 0}}, headers=H).json()

    # 1. Paid Stripe Order + Payment mirror ($20,000) + Zoho CRM Deal mirror ($20,000) -> MUST count ONCE ($20,000)
    ord_paid = c.post(
        "/graph/nodes",
        json={"type": "Order", "name": "in_paid_1", "source_systems": ["stripe"],
              "properties": {"amount": 20000.0, "revenue": 20000.0, "status": "paid"}},
        headers=H,
    ).json()
    pay_paid = c.post(
        "/graph/nodes",
        json={"type": "Payment", "name": "INV-PAID-001", "source_systems": ["stripe"],
              "properties": {"amount": 20000.0, "status": "paid"}},
        headers=H,
    ).json()
    crm_deal = c.post(
        "/graph/nodes",
        json={"type": "Order", "name": "Alpha Sports - Pro Boards", "source_systems": ["zoho_crm"],
              "properties": {"revenue": 20000.0, "stage": "Closed Won"}},
        headers=H,
    ).json()
    c.post("/graph/edges", json={"source_node": cust_a["id"], "target_node": ord_paid["id"], "type": "places"}, headers=H)
    c.post("/graph/edges", json={"source_node": cust_a["id"], "target_node": pay_paid["id"], "type": "pays"}, headers=H)
    c.post("/graph/edges", json={"source_node": ord_paid["id"], "target_node": pay_paid["id"], "type": "settles"}, headers=H)
    c.post("/graph/edges", json={"source_node": cust_a["id"], "target_node": crm_deal["id"], "type": "places"}, headers=H)

    # 2. Open Stripe Order + Payment mirror ($15,000) -> MUST count ONCE ($15,000 unpaid AR)
    ord_open = c.post(
        "/graph/nodes",
        json={"type": "Order", "name": "in_open_2", "source_systems": ["stripe"],
              "properties": {"amount": 15000.0, "revenue": 15000.0, "status": "open"}},
        headers=H,
    ).json()
    pay_open = c.post(
        "/graph/nodes",
        json={"type": "Payment", "name": "INV-OPEN-002", "source_systems": ["stripe"],
              "properties": {"amount": 15000.0, "status": "open"}},
        headers=H,
    ).json()
    c.post("/graph/edges", json={"source_node": cust_b["id"], "target_node": ord_open["id"], "type": "places"}, headers=H)
    c.post("/graph/edges", json={"source_node": cust_b["id"], "target_node": pay_open["id"], "type": "pays"}, headers=H)
    c.post("/graph/edges", json={"source_node": ord_open["id"], "target_node": pay_open["id"], "type": "settles"}, headers=H)

    # 3. Core Receivables node ($40,000 outstanding, $6,000 overdue) linked to Gamma Traders
    rec_node = c.post(
        "/graph/nodes",
        json={"type": "Payment", "name": "Receivables", "properties": {"outstanding": 40000.0, "overdue": 6000.0}},
        headers=H,
    ).json()
    c.post("/graph/edges", json={"source_node": cust_c["id"], "target_node": rec_node["id"], "type": "pays"}, headers=H)

    # 4. Production COGS line ($100 * 250 = $25,000)
    c.post(
        "/graph/nodes",
        json={"type": "Production", "name": "Composite Line 1", "source_systems": ["postgresql"],
              "properties": {"unit_cost": 100.0, "daily_output": 250}},
        headers=H,
    )

    # 5. Stock Cover: critical tracked material (2.5d) + zero-stock untracked catalog SKU
    mat_crit = c.post(
        "/graph/nodes",
        json={"type": "Material", "name": "Carbon Sheet 3mm", "source_systems": ["postgresql"],
              "properties": {"stock_units": 150, "daily_burn_rate": 60, "reorder_point": 300}},
        headers=H,
    ).json()
    c.post(
        "/graph/nodes",
        json={"type": "Product", "name": "Digital Gift Card", "source_systems": ["shopify"],
              "properties": {"stock_units": 0}},
        headers=H,
    )

    # Expected reconciled truth:
    # Booked Revenue = $20,000 (paid) + $15,000 (open) + $40,000 (receivable) = $75,000
    # Collected = $20,000 | Open / Unpaid AR = $55,000 ($6,000 overdue) across 2 accounts: Gamma ($40k) > Beta ($15k)
    # Gross Margin = $75,000 - $25,000 = $50,000 (66.7%)
    # Stock Cover min = 2.5d (Carbon Sheet 3mm)
    dash = c.get("/dashboard/", headers=H).json()
    an = c.get("/analytics/summary", headers=H).json()
    led = c.get("/analytics/ledger", headers=H).json()
    ent_a = c.get(f"/analytics/ledger/entity/{cust_a['id']}", headers=H).json()
    ent_b = c.get(f"/analytics/ledger/entity/{cust_b['id']}", headers=H).json()
    ent_crm = c.get(f"/analytics/ledger/entity/{crm_deal['id']}", headers=H).json()
    ent_mat = c.get(f"/analytics/ledger/entity/{mat_crit['id']}", headers=H).json()
    ai_tool_led = ai_tools.invoke("get_financial_ledger", {"category": "all"}, {"tenant_id": tid})

    # Assert exact parity across Dashboard, Analytics, Ledger API, and AI tool
    for surface_name, k in [
        ("dashboard", dash["executive_kpis"]),
        ("analytics", an["kpis"]),
        ("ledger", led["kpis"]),
        ("ai_tool", ai_tool_led["kpis"]),
    ]:
        assert k["total_revenue"] == 75000.0, f"{surface_name} total_revenue={k['total_revenue']}"
        assert k["paid_revenue"] == 20000.0, f"{surface_name} paid_revenue={k['paid_revenue']}"
        assert k["unpaid_ar"] == 55000.0, f"{surface_name} unpaid_ar={k['unpaid_ar']}"
        assert k["overdue_ar"] == 6000.0, f"{surface_name} overdue_ar={k['overdue_ar']}"
        assert k["gross_margin"] == 50000.0, f"{surface_name} gross_margin={k['gross_margin']}"
        assert k["margin_pct"] == 66.7, f"{surface_name} margin_pct={k['margin_pct']}"
        assert k["min_stock_cover_days"] == 2.5, f"{surface_name} min_stock_cover_days={k['min_stock_cover_days']}"
        # Accounting identity: Collected + Open/Unpaid AR == Booked Revenue
        assert round(k["paid_revenue"] + k["unpaid_ar"], 2) == k["total_revenue"], surface_name

    # Verify cross-system CRM deal merged provenance cleanly without double counting
    alpha_tx = next(x for x in led["revenue"]["line_items"] if x["customer_name"] == "Alpha Sports")
    assert set(alpha_tx["systems"]) == {"stripe", "zoho_crm"}
    assert ent_crm["booked_revenue"] == 20000.0

    # Verify customer rankings & entity inspector rollups
    assert led["unpaid_ar"]["highest_customer"]["customer_name"] == "Gamma Traders"
    assert led["unpaid_ar"]["highest_customer"]["total_unpaid"] == 40000.0
    assert an["top_unpaid_ar"][0]["name"] == "Gamma Traders" and an["top_unpaid_ar"][0]["balance"] == 40000.0
    assert an["top_unpaid_ar"][1]["name"] == "Beta Retailers" and an["top_unpaid_ar"][1]["balance"] == 15000.0
    assert ent_a["booked_revenue"] == 20000.0 and ent_a["unpaid_ar"] == 0.0
    assert ent_b["booked_revenue"] == 15000.0 and ent_b["unpaid_ar"] == 15000.0
    assert led["stock_cover"]["critical_item"]["name"] == "Carbon Sheet 3mm"
    assert ent_mat["stock_cover"]["days_of_cover"] == 2.5

    # Verify AI Copilot (/ai/ask) routes unpaid balance question through get_financial_ledger
    monkeypatch.setattr(settings, "LLM_PROVIDER", "deterministic")
    ask_res = c.post("/ai/ask", json={"question": "Which customer has the highest unpaid balance?"}, headers=H)
    assert ask_res.status_code == 200, ask_res.text
    aj = ask_res.json()
    assert any(tc["tool"] == "get_financial_ledger" for tc in aj["tool_calls"]), aj["tool_calls"]
    assert "Gamma Traders" in aj["answer"] and "40,000" in aj["answer"] and "55,000" in aj["answer"], aj["answer"]


def test_platform_oauth_1click_and_state_security(monkeypatch):
    """Verify 1-click platform-owned OAuth for Shopify/Stripe/HubSpot/Zoho/QuickBooks/Xero + CSRF state integrity."""
    from app.services import oauth_platform as oauth_svc

    c, H, j, _ = _signup("OAuthOneClick")

    # 1. Provider directory exposes all 6 flagship 1-click OAuth connectors
    pr = c.get("/integrations/oauth/providers", headers=H)
    assert pr.status_code == 200, pr.text
    provs = {p["key"]: p for p in pr.json()["providers"]}
    assert set(provs.keys()) == {"shopify", "stripe", "hubspot", "zoho_crm", "quickbooks", "xero"}

    # 2. When platform OAuth credentials exist, /start returns official authorize_url + signed CSRF state
    monkeypatch.setattr(settings, "OAUTH_QUICKBOOKS_CLIENT_ID", "qb-platform-cid")
    monkeypatch.setattr(settings, "OAUTH_QUICKBOOKS_CLIENT_SECRET", "qb-platform-secret")
    st_res = c.post("/integrations/oauth/quickbooks/start", json={"return_to": "/onboarding"}, headers=H)
    assert st_res.status_code == 200, st_res.text
    st_body = st_res.json()
    assert st_body["mode"] == "redirect"
    assert st_body["authorize_url"].startswith("https://appcenter.intuit.com/connect/oauth2?")
    verified = oauth_svc.verify_state(st_body["state"])
    assert verified["tenant_id"] == j["tenant_id"] and verified["provider_key"] == "quickbooks"

    # 3. Tampered OAuth state must be rejected (CSRF protection)
    bad_ex = c.post(
        "/integrations/oauth/quickbooks/exchange",
        json={"code": "fake-code", "state": st_body["state"][:-4] + "ZZZZ"},
        headers=H,
    )
    assert bad_ex.status_code == 400

    # 4. 1-Click Quick-Connect for Stripe + QuickBooks + Shopify populates unified reconciled ledger
    for prov_key in ("stripe", "quickbooks", "shopify"):
        qc = c.post(f"/integrations/oauth/{prov_key}/quick-connect", json={}, headers=H)
        assert qc.status_code == 200, qc.text
        assert qc.json()["ok"] is True
        assert qc.json()["graph"]["rows"] >= 3

    led = c.get("/analytics/ledger", headers=H).json()
    assert led["kpis"]["total_revenue"] > 0
    assert led["kpis"]["unpaid_ar"] > 0
    assert round(led["kpis"]["paid_revenue"] + led["kpis"]["unpaid_ar"], 2) == led["kpis"]["total_revenue"]


def test_simulation_dollar_impact_dates_and_dejargoned_bottlenecks():
    """Simulations must return real dollar impact & calendar dates, and executive reports must contain zero raw jargon."""
    c, H, _, _ = _signup("ExecSim")
    # Connect sample QuickBooks + Stripe via 1-click so we have real ledger revenue & stock
    assert c.post("/integrations/oauth/stripe/quick-connect", json={}, headers=H).status_code == 200
    assert c.post("/integrations/oauth/quickbooks/quick-connect", json={}, headers=H).status_code == 200

    # Seed supplier + capacity edge
    sup = c.post("/graph/nodes", json={"type": "Supplier", "name": "Apex Steel", "properties": {"capacity": 400, "lead_time_days": 8}}, headers=H).json()
    mat = c.post("/graph/nodes", json={"type": "Material", "name": "Steel Sheet", "properties": {"stock_units": 300, "daily_burn_rate": 60}}, headers=H).json()
    c.post("/graph/edges", json={"source_node": sup["id"], "target_node": mat["id"], "type": "supplies"}, headers=H)

    # Run 14-day supplier drop simulation
    sim_res = c.post(
        "/simulations/run",
        json={"name": "Supplier Halved", "changes": [{"target": "Supplier.capacity", "value": 200}], "duration_days": 14},
        headers=H,
    )
    assert sim_res.status_code == 200, sim_res.text
    sj = sim_res.json()
    fi = sj["result"]["financial_impact"]
    assert fi["horizon_days"] == 14
    assert fi["start_date"] and fi["end_date"] and "–" in fi["horizon_label"]
    assert fi["revenue_impact_usd"] < 0
    assert fi["margin_impact_usd"] < 0
    assert abs(fi["margin_impact_usd"]) <= abs(fi["revenue_impact_usd"]) + abs(fi["cost_impact_usd"]) + 1.0
    assert sj["result"]["timeline"][0]["date_label"] == fi["start_label"]

    # Verify executive views contain zero raw "fan-out", "binding MIN()", or raw Type.property= strings in details
    dash = c.get("/dashboard/", headers=H).json()
    rep = c.get("/reports/", headers=H).json()
    for blob in (json.dumps(dash), json.dumps(rep)):
        assert "binding MIN()" not in blob
        assert "fan-out" not in blob.lower()
        assert "Production.capacity=" not in blob
        assert "Payment.overdue=" not in blob


def test_proactive_alerts_and_approval_gated_app_writeback():
    """Verify proactive AR/stock anomaly alerts, governed pending_approval drafting, and real app write-back receipts."""
    c, H, _, _ = _signup("ClosedLoop")
    # Connect Stripe + QuickBooks sandbox via 1-click so overdue AR + low stock cover exist
    assert c.post("/integrations/oauth/stripe/quick-connect", json={}, headers=H).status_code == 200
    assert c.post("/integrations/oauth/quickbooks/quick-connect", json={}, headers=H).status_code == 200

    # 1. Proactive alert detector catches both overdue AR and <5d stock cover
    al_res = c.get("/operations/alerts", headers=H)
    assert al_res.status_code == 200, al_res.text
    al_data = al_res.json()
    assert al_data["count"] >= 2
    ar_alert = next((a for a in al_data["alerts"] if a["category"] == "receivables"), None)
    stock_alert = next((a for a in al_data["alerts"] if a["category"] == "inventory"), None)
    assert ar_alert and stock_alert

    # 2. Drafting a workflow from an alert ALWAYS starts in pending_approval (never auto-executes)
    rec = ar_alert["recommended_action"]
    draft = c.post(
        "/operations/alerts/draft-workflow",
        json={
            "alert_id": ar_alert["id"],
            "title": rec["title"],
            "description": rec["description"],
            "workflow_type": rec["workflow_type"],
            "expected_impact": rec["expected_impact"],
            "linked_node_id": ar_alert.get("node_id"),
            "payload": {**rec["payload"], "target_app": "stripe"},
        },
        headers=H,
    )
    assert draft.status_code == 200, draft.text
    wf = draft.json()
    assert wf["status"] == "pending_approval"

    # 3. Approve then Execute -> emits structured delivery receipt for Stripe write-back
    assert c.post(f"/operations/workflows/{wf['id']}/transition", json={"action": "approve"}, headers=H).status_code == 200
    ex = c.post(f"/operations/workflows/{wf['id']}/transition", json={"action": "execute"}, headers=H)
    assert ex.status_code == 200, ex.text
    ex_j = ex.json()
    assert ex_j["status"] == "executed"
    deliveries = ex_j["execution_result"]["deliveries"]
    assert any(d.get("app") == "stripe" and d.get("ok") is True for d in deliveries), deliveries


def test_cashfree_billing_webhook_hmac_and_subscription_lifecycle(monkeypatch):
    """Verify Cashfree Subscriptions HMAC-SHA256 webhook security & plan activation/cancellation."""
    import base64
    from app.core.store import list_all, update
    from app.services import cashfree_billing as cf

    c, H, j, _ = _signup("CashfreeTenant")
    tid = j["tenant_id"]

    # 1. Identical client_id and client_secret must be rejected as misconfigured
    monkeypatch.setattr(settings, "CASHFREE_CLIENT_ID", "TEST_SAME_ID")
    monkeypatch.setattr(settings, "CASHFREE_CLIENT_SECRET", "TEST_SAME_ID")
    assert cf.is_configured() is False

    # 2. Configure valid distinct sandbox keys
    secret = "cfsk_ma_test_super_secret_key_12345"
    monkeypatch.setattr(settings, "CASHFREE_CLIENT_ID", "TEST11488537")
    monkeypatch.setattr(settings, "CASHFREE_CLIENT_SECRET", secret)
    assert cf.is_configured() is True

    # Initialize tenant subscription row with a pending Cashfree subscription ID
    plan_res = c.get("/billing/plan", headers=H).json()
    assert plan_res["cashfree"]["configured"] is True
    sub_row = list_all("subscriptions", {"tenant_id": tid})[0]
    cf_sub_id = f"bxsub_{tid[:8]}_growth_test"
    update("subscriptions", {"tenant_id": tid}, sub_row["id"], {"cashfree_subscription_id": cf_sub_id, "pending_plan_key": "growth"})

    # 3. Unsigned, invalid, or stale-timestamp webhook signature MUST be rejected with 403
    ts = str(int(time.time() * 1000))
    ev_activate = json.dumps({
        "type": "SUBSCRIPTION_PAYMENT_SUCCESS",
        "data": {"subscription_details": {"subscription_id": cf_sub_id, "subscription_status": "ACTIVE"}},
    }).encode("utf-8")
    bad_wh = c.post(
        "/billing/webhooks/cashfree",
        content=ev_activate,
        headers={"Content-Type": "application/json", "x-webhook-timestamp": ts, "x-webhook-signature": "invalid=="},
    )
    assert bad_wh.status_code == 403
    stale_ts = "1700000000000"
    stale_sig = base64.b64encode(hmac.new(secret.encode(), stale_ts.encode() + ev_activate, hashlib.sha256).digest()).decode()
    stale_wh = c.post(
        "/billing/webhooks/cashfree",
        content=ev_activate,
        headers={"Content-Type": "application/json", "x-webhook-timestamp": stale_ts, "x-webhook-signature": stale_sig},
    )
    assert stale_wh.status_code == 403

    # 4. Valid HMAC-SHA256 webhook activates Growth plan automatically
    good_sig = base64.b64encode(hmac.new(secret.encode(), ts.encode() + ev_activate, hashlib.sha256).digest()).decode()
    ok_wh = c.post(
        "/billing/webhooks/cashfree",
        content=ev_activate,
        headers={"Content-Type": "application/json", "x-webhook-timestamp": ts, "x-webhook-signature": good_sig},
    )
    assert ok_wh.status_code == 200 and ok_wh.json()["matched"] is True
    assert c.get("/billing/plan", headers=H).json()["subscription"]["plan_key"] == "growth"

    # 5. Valid cancellation webhook reverts tenant cleanly to Starter
    ev_cancel = json.dumps({
        "type": "SUBSCRIPTION_STATUS_CHANGED",
        "data": {"subscription_details": {"subscription_id": cf_sub_id, "subscription_status": "CANCELLED"}},
    }).encode("utf-8")
    cancel_sig = base64.b64encode(hmac.new(secret.encode(), ts.encode() + ev_cancel, hashlib.sha256).digest()).decode()
    c_wh = c.post(
        "/billing/webhooks/cashfree",
        content=ev_cancel,
        headers={"Content-Type": "application/json", "x-webhook-timestamp": ts, "x-webhook-signature": cancel_sig},
    )
    assert c_wh.status_code == 200
    assert c.get("/billing/plan", headers=H).json()["subscription"]["plan_key"] == "starter"
