import sys; sys.path.insert(0, "apps/api")
from fastapi.testclient import TestClient
from app.main import app
from app.core.store import clear

def _client():
    clear()
    c = TestClient(app)
    tok = c.post("/auth/signup", json={"org": "T", "email": "t@t.co", "password": "secret123"}).json()["token"]
    return c, {"Authorization": f"Bearer {tok}"}

def test_etag_304():
    c, H = _client()
    c.post("/ingest/seed", headers=H)
    for path in ["/dashboard/", "/graph/nodes", "/graph/export", "/sync"]:
        r1 = c.get(path, headers=H)
        etag = r1.headers.get("etag")
        assert etag
        r2 = c.get(path, headers={**H, "If-None-Match": etag})
        assert r2.status_code == 304

def test_reports_pure():
    c, H = _client()
    c.post("/ingest/seed", headers=H)
    before = len(c.get("/reports/history", headers=H).json())
    c.get("/reports/", headers=H)
    c.get("/reports/", headers=H)
    after = len(c.get("/reports/history", headers=H).json())
    assert after == before
    r = c.post("/reports/generate", headers=H)
    assert r.status_code == 200
    assert len(c.get("/reports/history", headers=H).json()) == before + 1

def test_export_hash_stable():
    c, H = _client()
    c.post("/ingest/seed", headers=H)
    r1 = c.get("/graph/export", headers=H).json()
    r2 = c.get("/graph/export", headers=H).json()
    assert r1["content_hash"] == r2["content_hash"]

def test_sync_up_to_date():
    c, H = _client()
    c.post("/ingest/seed", headers=H)
    ver = c.get("/graph/export", headers=H).json()["graph_version"]
    r = c.get(f"/sync?since_version={ver}", headers=H).json()
    assert r["up_to_date"] is True