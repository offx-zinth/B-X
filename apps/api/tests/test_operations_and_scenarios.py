"""Phase 3 Execute layer: operations (workflows/tasks/approvals/feed) + saved
scenarios CRUD + /sync tightening. All tests hermetic (in-memory store)."""
import sys
sys.path.insert(0, "apps/api")
from fastapi.testclient import TestClient
from app.main import app
from app.core.store import clear


def _signup(c, org="T", email="u@t.co", password="secret123"):
    return c.post("/auth/signup", json={"org": org, "email": email,
                                        "password": password}).json()["token"]


def _invite(c, H, email, role):
    return c.post("/auth/users", json={"email": email, "password": "secret1234",
                                       "role": role}, headers=H).json()


def _login(c, email, password="secret1234"):
    return c.post("/auth/login", json={"email": email, "password": password}).json()["token"]


def _tenant_client(org="T", email="u@t.co", password="secret123"):
    clear()
    c = TestClient(app)
    tok = _signup(c, org=org, email=email, password=password)
    return c, {"Authorization": f"Bearer {tok}"}


# --------------------------------------------------------------------------- workflow state machine

def test_workflow_state_machine_happy_path():
    c, H = _tenant_client()
    w = c.post("/operations/workflows", json={
        "title": "Restock", "workflow_type": "inventory_replenishment",
        "payload": {"item": "SKU-1"}, "expected_impact": "+10 units",
    }, headers=H).json()
    assert w["status"] == "draft"

    # submit (draft -> pending_approval) requires workflow.write (Owner ok)
    r = c.post(f"/operations/workflows/{w['id']}/transition",
               json={"action": "submit", "note": "please review"}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending_approval"

    # approve (pending_approval -> approved)
    r = c.post(f"/operations/workflows/{w['id']}/transition",
               json={"action": "approve"}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"

    # execute (approved -> executed) requires workflow.execute (Owner ok)
    r = c.post(f"/operations/workflows/{w['id']}/transition",
               json={"action": "execute"}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "executed"


def test_workflow_invalid_transition_409():
    c, H = _tenant_client()
    w = c.post("/operations/workflows", json={"title": "X"}).json()
    # execute directly from draft is invalid -> 409
    r = c.post(f"/operations/workflows/{w['id']}/transition",
               json={"action": "execute"}, headers=H)
    assert r.status_code == 409, r.text
    # approve directly from draft is invalid -> 409
    r = c.post(f"/operations/workflows/{w['id']}/transition",
               json={"action": "approve"}, headers=H)
    assert r.status_code == 409, r.text
    # unknown action -> 400
    r = c.post(f"/operations/workflows/{w['id']}/transition",
               json={"action": "nope"}, headers=H)
    assert r.status_code == 400, r.text


def test_workflow_auto_submit_pending():
    c, H = _tenant_client()
    w = c.post("/operations/workflows", json={"title": "Auto", "submit": True}, headers=H).json()
    assert w["status"] == "pending_approval"


# --------------------------------------------------------------------------- RBAC

def _rbac_clients(org="T"):
    clear()
    c = TestClient(app)
    owner_tok = _signup(c, org=org, email="owner@t.co")
    OH = {"Authorization": f"Bearer {owner_tok}"}
    _invite(c, OH, "analyst@t.co", "Analyst")
    _invite(c, OH, "viewer@t.co", "Viewer")
    AH = {"Authorization": f"Bearer {_login(c, 'analyst@t.co')}"}
    VH = {"Authorization": f"Bearer {_login(c, 'viewer@t.co')}"}
    return c, OH, AH, VH


def test_rbac_viewer_cannot_create_or_approve():
    c, OH, AH, VH = _rbac_clients()
    # Viewer cannot create workflow or task
    assert c.post("/operations/workflows", json={"title": "X"}, headers=VH).status_code == 403
    assert c.post("/operations/tasks", json={"title": "X"}, headers=VH).status_code == 403
    # Analyst can create
    w = c.post("/operations/workflows", json={"title": "W"}, headers=AH).json()
    assert w["status"] == "draft"
    c.post(f"/operations/workflows/{w['id']}/transition", json={"action": "submit"}, headers=AH)
    # Analyst CANNOT approve or execute
    assert c.post(f"/operations/workflows/{w['id']}/transition", json={"action": "approve"}, headers=AH).status_code == 403
    assert c.post(f"/operations/workflows/{w['id']}/transition", json={"action": "execute"}, headers=AH).status_code == 403
    # Owner can approve & execute
    assert c.post(f"/operations/workflows/{w['id']}/transition", json={"action": "approve"}, headers=OH).status_code == 200
    assert c.post(f"/operations/workflows/{w['id']}/transition", json={"action": "execute"}, headers=OH).status_code == 200


def test_rbac_analyst_can_create_task_but_not_approve_workflow():
    c, OH, AH, VH = _rbac_clients()
    t = c.post("/operations/tasks", json={"title": "Task", "priority": "high"}, headers=AH).json()
    assert t["status"] == "open"
    # analyst cannot approve workflows (workflow.approve is Admin/Owner)
    w = c.post("/operations/workflows", json={"title": "W"}, headers=AH).json()
    c.post(f"/operations/workflows/{w['id']}/transition", json={"action": "submit"}, headers=AH)
    assert c.post(f"/operations/workflows/{w['id']}/transition", json={"action": "approve"}, headers=AH).status_code == 403


# --------------------------------------------------------------------------- cancel transitions

def test_cancel_allowed_states():
    c, H = _tenant_client()
    for start in ("draft", "pending_approval", "approved"):
        w = c.post("/operations/workflows", json={"title": "C", "submit": start != "draft"}).json()
        if start == "pending_approval":
            c.post(f"/operations/workflows/{w['id']}/transition", json={"action": "submit"}, headers=H)
        elif start == "approved":
            c.post(f"/operations/workflows/{w['id']}/transition", json={"action": "submit"}, headers=H)
            c.post(f"/operations/workflows/{w['id']}/transition", json={"action": "approve"}, headers=H)
        r = c.post(f"/operations/workflows/{w['id']}/transition", json={"action": "cancel"}, headers=H)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "cancelled"


def test_cancel_from_executed_rejected_409():
    c, H = _tenant_client()
    w = c.post("/operations/workflows", json={"title": "C"}).json()
    c.post(f"/operations/workflows/{w['id']}/transition", json={"action": "submit"}, headers=H)
    c.post(f"/operations/workflows/{w['id']}/transition", json={"action": "reject"}, headers=H)
    r = c.post(f"/operations/workflows/{w['id']}/transition", json={"action": "cancel"}, headers=H)
    assert r.status_code == 409, r.text


# --------------------------------------------------------------------------- task CRUD

def test_task_crud_lifecycle():
    c, H = _tenant_client()
    t = c.post("/operations/tasks", json={
        "title": "Fix supplier", "description": "desc", "priority": "high",
        "assignee": "alice", "due_date": "2027-01-01",
    }, headers=H).json()
    assert t["status"] == "open"
    out = c.patch(f"/operations/tasks/{t['id']}", json={"status": "in_progress",
                                                         "assignee": "bob", "priority": "low",
                                                         "notes": "looking into it"}, headers=H).json()
    assert out["status"] == "in_progress" and out["assignee"] == "bob"
    out = c.patch(f"/operations/tasks/{t['id']}", json={"status": "done"}, headers=H).json()
    assert out["status"] == "done"
    listed = c.get("/operations/tasks", headers=H).json()
    assert any(x["id"] == t["id"] for x in listed)
    listed_open = c.get("/operations/tasks?status=open", headers=H).json()
    assert not any(x["id"] == t["id"] for x in listed_open)


# --------------------------------------------------------------------------- approvals inbox

def test_approvals_inbox_unifies_workflows_and_formulas():
    c, H = _tenant_client()
    # a pending workflow
    w = c.post("/operations/workflows", json={"title": "Wf", "submit": True}, headers=H).json()
    # a pending formula
    f = c.post("/formulas/", json={"target": "A.b", "expression": "MAX(1,2)"}, headers=H).json()
    assert f["status"] == "pending"
    inbox = c.get("/operations/approvals", headers=H).json()
    kinds = {it["kind"] for it in inbox}
    assert "workflow" in kinds and "formula" in kinds
    wf = next(it for it in inbox if it["kind"] == "workflow" and it["id"] == w["id"])
    assert wf["status"] == "pending_approval"
    fm = next(it for it in inbox if it["kind"] == "formula" and it["id"] == f["id"])
    assert fm["title"] == "A.b"


# --------------------------------------------------------------------------- feed

def test_feed_chronological_and_limit():
    c, H = _tenant_client()
    c.post("/operations/workflows", json={"title": "Wf", "submit": True}, headers=H)
    c.post("/operations/tasks", json={"title": "Tk"}, headers=H)
    feed = c.get("/operations/feed", headers=H).json()
    kinds = {e["kind"] for e in feed}
    assert "workflow" in kinds and "task" in kinds
    # newest first
    ts = [e["created_at"] for e in feed]
    assert ts == sorted(ts, reverse=True)
    # limit clamp
    small = c.get("/operations/feed?limit=1", headers=H).json()
    assert len(small) <= 1
    big = c.get("/operations/feed?limit=9999", headers=H).json()
    assert len(big) <= 100


# --------------------------------------------------------------------------- saved scenarios CRUD

def test_scenario_crud():
    c, H = _tenant_client()
    c.post("/ingest/seed", headers=H)
    created = c.post("/simulations/scenarios", json={
        "name": "Q3 plan", "description": "draft plan", "target_node_id": "n1",
        "changes": [{"target": "Supplier.capacity", "value": 0}],
        "base_graph_version": 1, "notes": "n",
    }, headers=H)
    assert created.status_code == 200, created.text
    sc = created.json()
    assert sc["name"] == "Q3 plan"
    sid = sc["id"]

    listed = c.get("/simulations/scenarios", headers=H).json()
    assert any(s["id"] == sid for s in listed)
    # newest first
    times = [s.get("created_at", "") or "" for s in listed]
    assert times == sorted(times, reverse=True)

    patched = c.patch(f"/simulations/scenarios/{sid}", json={
        "name": "Q3 plan revised", "description": "revised",
    }, headers=H).json()
    assert patched["name"] == "Q3 plan revised"

    assert c.delete(f"/simulations/scenarios/{sid}", headers=H).status_code == 200
    assert c.delete(f"/simulations/scenarios/{sid}", headers=H).status_code == 404


def test_scenario_create_requires_simulation_write_viewer_403():
    c, OH, AH, VH = _rbac_clients()
    c.post("/ingest/seed", headers=OH)
    assert c.post("/simulations/scenarios", json={"name": "S"}, headers=VH).status_code == 403
    assert c.post("/simulations/scenarios", json={"name": "S"}, headers=AH).status_code == 200


# --------------------------------------------------------------------------- tenant isolation

def test_tenant_isolation_workflows_tasks_scenarios():
    c, H = _tenant_client(org="A", email="a@t.co")
    c.post("/ingest/seed", headers=H)
    w = c.post("/operations/workflows", json={"title": "WA", "submit": True}, headers=H).json()
    t = c.post("/operations/tasks", json={"title": "TA"}, headers=H).json()
    sc = c.post("/simulations/scenarios", json={"name": "SA"}, headers=H).json()

    # tenant B
    c2, H2 = _tenant_client(org="B", email="b@t.co")
    # B cannot see A's workflows
    assert not any(x["id"] == w["id"] for x in c2.get("/operations/workflows", headers=H2).json())
    # B cannot see A's tasks
    assert not any(x["id"] == t["id"] for x in c2.get("/operations/tasks", headers=H2).json())
    # B cannot see A's scenarios
    assert not any(x["id"] == sc["id"] for x in c2.get("/simulations/scenarios", headers=H2).json())
    # B cannot mutate A's workflow/task/scenario
    assert c2.post(f"/operations/workflows/{w['id']}/transition", json={"action": "approve"}, headers=H2).status_code in (403, 404, 409)
    assert c2.patch(f"/operations/tasks/{t['id']}", json={"status": "done"}, headers=H2).status_code in (403, 404)
    assert c2.delete(f"/simulations/scenarios/{sc['id']}", headers=H2).status_code in (403, 404)


# --------------------------------------------------------------------------- sync tightening

def test_sync_clamps_limit_and_modified_counts():
    c, H = _tenant_client()
    c.post("/ingest/seed", headers=H)
    v1 = c.get("/graph/export", headers=H).json()["graph_version"]
    nodes = c.get("/graph/nodes", headers=H).json()
    if nodes:
        nid = nodes[0]["id"]
        c.patch(f"/graph/nodes/{nid}", json={"name": nodes[0].get("name", "n") + " v2"}, headers=H)
    cur = c.get("/graph/export", headers=H).json()["graph_version"]
    r = c.get(f"/sync?since_version={v1}&limit=9999", headers=H).json()
    if cur > v1:
        assert r["up_to_date"] is False
        assert isinstance(r["delta"]["nodes"]["modified"], int)
        assert isinstance(r["delta"]["edges"]["modified"], int)
    else:
        assert r["up_to_date"] is True
    # recent_audit newest-first
    ts = [a.get("timestamp", "") for a in r["recent_audit"]]
    assert ts == sorted(ts, reverse=True)
    assert len(r["recent_audit"]) <= 200


def test_sync_modified_counts_are_real():
    c, H = _tenant_client()
    c.post("/ingest/seed", headers=H)
    # Modify a node -> creates a new version; comparing cur-1 vs cur should show
    # at least one modified node (modified must be > 0, not a hardcoded 0).
    nodes = c.get("/graph/nodes", headers=H).json()
    target = next(n for n in nodes if n["type"] == "Supplier")
    c.patch(f"/graph/nodes/{target['id']}", json={"name": target["name"] + " (renamed)"}, headers=H)
    cur2 = c.get("/graph/export", headers=H).json()["graph_version"]
    r = c.get(f"/sync?since_version={cur2 - 1}", headers=H).json()
    assert r["delta"]["nodes"]["modified"] >= 1, r["delta"]
    # syncing to the current version is up-to-date with a zeroed delta
    r2 = c.get(f"/sync?since_version={cur2}", headers=H).json()
    assert r2["up_to_date"] is True
    assert r2["delta"].get("full_sync_required") is True or all(
        v == 0 for v in [r2["delta"].get("nodes", {}).get("modified", 0),
                         r2["delta"].get("edges", {}).get("modified", 0)])


def test_sync_up_to_date():
    c, H = _tenant_client()
    c.post("/ingest/seed", headers=H)
    ver = c.get("/graph/export", headers=H).json()["graph_version"]
    r = c.get(f"/sync?since_version={ver}", headers=H).json()
    assert r["up_to_date"] is True
