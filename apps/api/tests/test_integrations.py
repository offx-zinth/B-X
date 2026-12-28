import uuid
from fastapi.testclient import TestClient
from app.main import app


def _new_tenant(org_prefix="IntOrg"):
    c = TestClient(app)
    uid = uuid.uuid4().hex[:8]
    email = f"owner-{uid}@int.co"
    r = c.post("/auth/signup", json={"email": email, "password": "Password123!", "org": f"{org_prefix}-{uid}"})
    assert r.status_code == 200, r.text
    tok = r.json()["access_token"]
    return c, {"Authorization": f"Bearer {tok}"}


def test_catalog_and_connector_lifecycle_and_secret_masking():
    c, H = _new_tenant("Cat")
    cat = c.get("/integrations/catalog", headers=H)
    assert cat.status_code == 200
    body = cat.json()
    assert len(body["connectors"]) >= 15
    assert "ERP & Finance" in body["categories"]
    assert "Databases & Warehouses" in body["categories"]

    # Create a Salesforce connector with secret token -> must mask on read
    cr = c.post(
        "/integrations/",
        json={
            "provider_key": "salesforce",
            "name": "Salesforce Production",
            "config": {"instance_url": "https://acme.my.salesforce.com", "access_token": "super-secret-token-999"},
            "sync_mode": "hourly",
        },
        headers=H,
    )
    assert cr.status_code == 200, cr.text
    conn = cr.json()
    assert conn["config"]["access_token"] == "••••••••"
    assert conn["config"]["instance_url"] == "https://acme.my.salesforce.com"
    assert conn["has_webhook_secret"] is True

    # Test connection
    t = c.post(f"/integrations/{conn['id']}/test", headers=H)
    assert t.status_code == 200
    assert t.json()["ok"] is True
    assert t.json()["health"] == "healthy"

    # Sync connection into the real operating graph
    sy = c.post(f"/integrations/{conn['id']}/sync", json={}, headers=H)
    assert sy.status_code == 200, sy.text
    out = sy.json()
    assert out["run"]["status"] == "COMPLETED"
    assert out["graph"]["rows"] >= 1
    assert out["graph"]["nodes"] >= 1

    # Verify runs list & lineage
    runs = c.get("/integrations/runs", headers=H).json()
    assert len(runs) >= 1 and runs[0]["status"] == "COMPLETED"

    lin = c.get("/integrations/lineage", headers=H).json()
    assert lin["connected_systems"] == 1
    assert lin["total_entities"] >= 1

    # Disconnect cleanly
    dl = c.delete(f"/integrations/{conn['id']}", headers=H)
    assert dl.status_code == 200
    assert c.get("/integrations/", headers=H).json() == []


def test_webhook_secret_enforcement_and_custom_payload_sync():
    c, H = _new_tenant("Wh")
    cr = c.post(
        "/integrations/",
        json={"provider_key": "webhook_api", "name": "Internal WMS", "config": {"source_label": "WMS"}},
        headers=H,
    ).json()
    cid = cr["id"]
    # Bad secret rejected
    bad = c.post(
        f"/integrations/webhook/{cid}",
        json={"table": "orders", "records": [{"order_id": "W-1", "customer_id": "Acme", "amount": 500}]},
        headers={**H, "X-BX-Webhook-Secret": "wrong"},
    )
    assert bad.status_code == 403

    # Custom payload sync via authenticated /sync works and compiles records
    ok = c.post(
        f"/integrations/{cid}/sync",
        json={"table_hint": "orders", "records": [{"order_id": "W-1", "customer_id": "Acme", "amount": 500}]},
        headers=H,
    )
    assert ok.status_code == 200
    assert ok.json()["graph"]["rows"] == 1


def test_integrations_rbac_and_tenant_isolation():
    c1, H1 = _new_tenant("IsoA")
    c2, H2 = _new_tenant("IsoB")

    # Invite Viewer into tenant A
    uid = uuid.uuid4().hex[:8]
    v_email = f"viewer-{uid}@int.co"
    c1.post("/auth/users", json={"email": v_email, "password": "Password123!", "role": "Viewer"}, headers=H1)
    v_tok = c1.post("/auth/login", json={"email": v_email, "password": "Password123!"}).json()["access_token"]
    HV = {"Authorization": f"Bearer {v_tok}"}

    assert c1.post("/integrations/", json={"provider_key": "stripe", "name": "Stripe", "config": {"api_key": "rk_1"}}, headers=HV).status_code == 403

    conn = c1.post("/integrations/", json={"provider_key": "stripe", "name": "Stripe Prod", "config": {"api_key": "rk_1"}}, headers=H1).json()
    # Tenant B cannot list, sync, or delete Tenant A's connector
    assert not any(x["id"] == conn["id"] for x in c2.get("/integrations/", headers=H2).json())
    assert c2.post(f"/integrations/{conn['id']}/sync", json={}, headers=H2).status_code == 404
    assert c2.delete(f"/integrations/{conn['id']}", headers=H2).status_code == 404
