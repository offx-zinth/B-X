"""Execute layer: workflows, tasks, approvals + unified activity feed.

Governance rules:
- NO auto-execution of consequential actions.
- Explicit state machine: draft -> pending_approval -> approved | rejected -> executed (or cancelled).
- Segregation of duties: non-Owner cannot approve their own request when another approver exists.
- Audit feed entries inside /operations/feed are restricted to Owner/Admin (`admin.write`).
- Real execution write-back: governed graph node mutation, outbound signed webhook / Slack dispatch,
  and/or structured operational task creation with full delivery receipt.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..core.tenant import get_ctx, get_user_record
from ..core.store import delete as sdelete, insert, list_all, update, get as sget
from ..core import audit as auditlog
from ..core import roles as RBAC
from ..core import http_cache as hc
from ..core import versions as ver

router = APIRouter(prefix="/operations", tags=["operations"])

WORKFLOW_STATUSES = {"draft", "pending_approval", "approved", "rejected", "executed", "cancelled"}
TASK_STATUSES = {"open", "in_progress", "done", "blocked"}

TRANSITIONS = {
    "submit": ({"draft"}, "pending_approval", "workflow.write"),
    "approve": ({"pending_approval"}, "approved", "workflow.approve"),
    "reject": ({"pending_approval"}, "rejected", "workflow.approve"),
    "execute": ({"approved"}, "executed", "workflow.execute"),
    "cancel": ({"draft", "pending_approval", "approved"}, "cancelled", "workflow.write"),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _user(ctx: dict) -> dict:
    return get_user_record(ctx)


def _require(ctx: dict, action: str) -> dict:
    u = _user(ctx)
    RBAC.require(u, action)
    return u


def _dispatch_outbound_webhook(url: str, body: dict, secret: str = "") -> dict:
    """Send a signed outbound HTTPS webhook (Slack / ERP / Zapier / n8n) with SSRF guard."""
    from ..services.connectors import _validate_https_url
    safe_url = _validate_https_url(url)
    raw = json.dumps(body, default=str).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "BX-Nexus-Workflow/1.0"}
    if secret:
        sig = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
        headers["X-BX-Signature"] = f"sha256={sig}"
    with httpx.Client(timeout=10.0) as client:
        r = client.post(safe_url, content=raw, headers=headers)
    return {"url": safe_url, "status_code": r.status_code, "ok": 200 <= r.status_code < 300, "response_preview": r.text[:160]}


# --------------------------------------------------------------------------- proactive alerts

class DraftAlertWorkflowIn(BaseModel):
    alert_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = ""
    workflow_type: str = "operational_change"
    expected_impact: str | None = None
    linked_node_id: str | None = None
    payload: dict = Field(default_factory=dict)


@router.get("/alerts")
def list_proactive_alerts(ctx: dict = Depends(get_ctx)):
    """Return live proactive cash, inventory, and sync-health alerts with 1-click approval workflows."""
    from ..services import alerts as alert_svc
    return alert_svc.detect_proactive_alerts(ctx)


@router.post("/alerts/draft-workflow")
def draft_workflow_from_alert(b: DraftAlertWorkflowIn, request: Request, ctx: dict = Depends(get_ctx)):
    """Turn a proactive alert into a governed pending_approval workflow (never auto-executes)."""
    _require(ctx, "workflow.write")
    now = _now()
    rec = insert("workflows", ctx, {
        "title": b.title,
        "description": b.description,
        "workflow_type": b.workflow_type,
        "payload": {**(b.payload or {}), "source_alert_id": b.alert_id},
        "linked_node_id": b.linked_node_id,
        "linked_scenario_id": None,
        "expected_impact": b.expected_impact,
        "status": "pending_approval",
        "requested_by": ctx.get("user_id", ""),
        "requested_by_email": ctx.get("email", ""),
        "created_at": now,
        "updated_at": now,
    })
    auditlog.record(
        ctx,
        "workflow.create",
        f"workflow:{rec['id']}",
        after={"status": "pending_approval", "workflow_type": b.workflow_type, "source_alert_id": b.alert_id},
    )
    return hc.json_response(request, ctx["tenant_id"], 0, rec)


# --------------------------------------------------------------------------- workflows

class WorkflowIn(BaseModel):
    title: str = Field(min_length=1)
    description: str = ""
    workflow_type: str = "custom"
    payload: dict = {}
    linked_node_id: str | None = None
    linked_scenario_id: str | None = None
    expected_impact: str | None = None
    submit: bool = False


class TransitionIn(BaseModel):
    action: str
    note: str | None = None


@router.get("/workflows")
def list_workflows(ctx: dict = Depends(get_ctx), status: str | None = None):
    rows = list_all("workflows", ctx)
    if status:
        rows = [r for r in rows if r.get("status") == status]
    rows.sort(key=lambda r: r.get("created_at", ""), reverse=True)
    return rows


@router.post("/workflows")
def create_workflow(b: WorkflowIn, request: Request, ctx: dict = Depends(get_ctx)):
    _require(ctx, "workflow.write")
    status = "pending_approval" if b.submit else "draft"
    rec = insert("workflows", ctx, {
        "title": b.title,
        "description": b.description,
        "workflow_type": b.workflow_type,
        "payload": b.payload,
        "linked_node_id": b.linked_node_id,
        "linked_scenario_id": b.linked_scenario_id,
        "expected_impact": b.expected_impact,
        "status": status,
        "requested_by": ctx.get("user_id", ""),
        "requested_by_email": ctx.get("email", ""),
        "created_at": _now(),
        "updated_at": _now(),
    })
    auditlog.record(ctx, "workflow.create", f"workflow:{rec['id']}",
                    after={"status": status, "workflow_type": b.workflow_type})
    return hc.json_response(request, ctx["tenant_id"], 0, rec)


@router.post("/workflows/{workflow_id}/transition")
def transition(workflow_id: str, b: TransitionIn, request: Request, ctx: dict = Depends(get_ctx)):
    w = sget("workflows", ctx, workflow_id)
    if not w:
        raise HTTPException(404, "workflow not found")
    action = (b.action or "").strip()
    spec = TRANSITIONS.get(action)
    if not spec:
        raise HTTPException(400, f"unknown action {action!r}")
    allowed_from, to, perm = spec
    actor = _require(ctx, perm)
    if w.get("status") not in allowed_from:
        raise HTTPException(409, f"cannot {action} from {w.get('status')}")

    sod_override = False
    if action == "approve" and w.get("requested_by") and w.get("requested_by") == ctx.get("user_id"):
        # Segregation of duties: require a second approver when another Admin/Owner exists.
        other_approvers = [
            u for u in list_all("users", ctx)
            if u["id"] != ctx.get("user_id") and RBAC.can(u.get("role", "Viewer"), "workflow.approve")
        ]
        if other_approvers and RBAC.role_of(actor) != "Owner":
            raise HTTPException(
                403,
                "Segregation of duties: another Admin or Owner must approve a workflow you requested.",
            )
        sod_override = True

    before = {"status": w.get("status")}
    now = _now()
    patch: dict = {"status": to, "updated_at": now, "note": b.note}
    if action in ("approve", "reject"):
        patch["reviewed_by"] = ctx.get("email") or ctx.get("user_id", "")
        patch["reviewed_at"] = now
        if sod_override:
            patch["self_approved_owner_override"] = True

    execution_result: dict | None = None
    if action == "execute":
        effects: list[str] = []
        deliveries: list[dict] = []
        payload = dict(w.get("payload") or {})
        lnode_id = w.get("linked_node_id") or payload.get("node_id")
        prop = payload.get("property")
        val = payload.get("value")

        # 1. Governed live graph mutation when workflow specifies a target node & property
        if lnode_id and prop and val is not None:
            node = sget("nodes", ctx, lnode_id)
            if node:
                props = dict(node.get("properties") or {})
                old_v = props.get(prop)
                try:
                    val_parsed = float(val) if isinstance(val, str) and val.replace(".", "", 1).replace("-", "", 1).isdigit() else val
                except Exception:
                    val_parsed = val
                props[prop] = val_parsed
                update("nodes", ctx, lnode_id, {"properties": props, "last_observed": now})
                snap = ver.snapshot(ctx, source=f"workflow.execute:{workflow_id}")
                effects.append(f"Updated {node.get('name')} ({prop}: {old_v} → {val_parsed}, graph v{snap.get('version')})")

        # 2. Real outbound write-back dispatch (Slack webhook / external REST webhook)
        webhook_url = str(payload.get("webhook_url") or payload.get("slack_webhook_url") or "").strip()
        if webhook_url:
            is_slack = "hooks.slack.com" in webhook_url.lower() or bool(payload.get("slack_webhook_url"))
            outbound_body = (
                {
                    "text": f"*[B-X Nexus Approved Workflow Executed]* {w.get('title')}\n{w.get('description') or ''}\nImpact: {w.get('expected_impact') or 'N/A'}\nExecuted by: {ctx.get('email')}",
                }
                if is_slack
                else {
                    "event": "bx.workflow.executed",
                    "workflow_id": workflow_id,
                    "title": w.get("title"),
                    "workflow_type": w.get("workflow_type"),
                    "expected_impact": w.get("expected_impact"),
                    "payload": {k: v for k, v in payload.items() if "secret" not in k.lower()},
                    "executed_by": ctx.get("email"),
                    "executed_at": now,
                }
            )
            try:
                delivery = _dispatch_outbound_webhook(webhook_url, outbound_body, str(payload.get("webhook_secret") or ""))
                deliveries.append(delivery)
                effects.append(
                    f"Dispatched {'Slack' if is_slack else 'webhook'} write-back (HTTP {delivery['status_code']})"
                )
            except Exception as exc:
                deliveries.append({"url": webhook_url, "ok": False, "error": str(exc)[:180]})
                effects.append(f"Outbound webhook delivery failed: {str(exc)[:120]}")

        # 2b. Real external SaaS write-back (Stripe reminder / HubSpot task / Zoho task / Slack alert)
        target_app = str(payload.get("target_app") or "").strip().lower()
        if target_app:
            from ..services import writebacks as wb_svc
            receipt = wb_svc.execute_app_writeback(ctx, w, payload)
            deliveries.append(receipt)
            effects.append(receipt.get("detail") or f"Dispatched {target_app} write-back")

        # 3. Record governed follow-up operational task for replenishment / supplier / operational workflows
        if w.get("workflow_type") in (
            "inventory_replenishment",
            "replenishment",
            "receivables_collection",
            "supplier_approval",
            "operational_change",
            "budget_reallocation",
            "custom",
            "webhook_dispatch",
        ) or not effects:
            t_rec = insert("tasks", ctx, {
                "title": f"[Executed] {w.get('title', 'Workflow')}",
                "description": w.get("description") or f"Dispatched from approved workflow '{w.get('title')}'.",
                "priority": "high",
                "assignee": payload.get("assignee") or ctx.get("email") or ctx.get("user_id", ""),
                "linked_node_id": w.get("linked_node_id"),
                "linked_scenario_id": w.get("linked_scenario_id"),
                "status": "in_progress",
                "notes": f"Dispatched by workflow {workflow_id}" + (f" · Note: {b.note}" if b.note else ""),
                "created_at": now,
                "updated_at": now,
            })
            effects.append(f"Dispatched operational task '{t_rec['title']}'")

        execution_result = {
            "executed_at": now,
            "executed_by": ctx.get("email") or ctx.get("user_id", ""),
            "effects": effects,
            "deliveries": deliveries,
        }
        patch["executed_at"] = now
        patch["execution_result"] = execution_result

    out = update("workflows", ctx, workflow_id, patch)
    auditlog.record(
        ctx,
        f"workflow.{action}",
        f"workflow:{workflow_id}",
        before=before,
        after={
            "status": to,
            "note": b.note,
            "sod_override": sod_override,
            "execution_result": execution_result,
        },
    )
    return hc.json_response(request, ctx["tenant_id"], 0, out)


# --------------------------------------------------------------------------- tasks

class TaskIn(BaseModel):
    title: str = Field(min_length=1)
    description: str = ""
    priority: str = "medium"
    assignee: str | None = None
    linked_node_id: str | None = None
    linked_scenario_id: str | None = None
    due_date: str | None = None
    status: str = "open"


class TaskPatch(BaseModel):
    status: str | None = None
    assignee: str | None = None
    priority: str | None = None
    notes: str | None = None


@router.get("/tasks")
def list_tasks(ctx: dict = Depends(get_ctx), status: str | None = None):
    rows = list_all("tasks", ctx)
    if status:
        rows = [r for r in rows if r.get("status") == status]
    rows.sort(key=lambda r: r.get("created_at", ""), reverse=True)
    return rows


@router.post("/tasks")
def create_task(b: TaskIn, request: Request, ctx: dict = Depends(get_ctx)):
    _require(ctx, "workflow.write")
    if b.status not in TASK_STATUSES:
        raise HTTPException(400, f"status must be one of {sorted(TASK_STATUSES)}")
    rec = insert("tasks", ctx, {
        "title": b.title,
        "description": b.description,
        "priority": b.priority,
        "assignee": b.assignee,
        "linked_node_id": b.linked_node_id,
        "linked_scenario_id": b.linked_scenario_id,
        "due_date": b.due_date,
        "status": b.status,
        "notes": "",
        "created_at": _now(),
        "updated_at": _now(),
    })
    auditlog.record(ctx, "task.create", f"task:{rec['id']}",
                    after={"status": b.status, "assignee": b.assignee})
    return hc.json_response(request, ctx["tenant_id"], 0, rec)


@router.patch("/tasks/{task_id}")
def patch_task(task_id: str, b: TaskPatch, request: Request, ctx: dict = Depends(get_ctx)):
    _require(ctx, "workflow.write")
    t = sget("tasks", ctx, task_id)
    if not t:
        raise HTTPException(404, "task not found")
    patch = {}
    if b.status is not None:
        if b.status not in TASK_STATUSES:
            raise HTTPException(400, f"status must be one of {sorted(TASK_STATUSES)}")
        patch["status"] = b.status
    if b.assignee is not None:
        patch["assignee"] = b.assignee
    if b.priority is not None:
        patch["priority"] = b.priority
    if b.notes is not None:
        patch["notes"] = b.notes
    patch["updated_at"] = _now()
    out = update("tasks", ctx, task_id, patch)
    auditlog.record(ctx, "task.update", f"task:{task_id}", before={k: t.get(k) for k in patch}, after=patch)
    return hc.json_response(request, ctx["tenant_id"], 0, out)


@router.delete("/tasks/{task_id}")
def delete_task(task_id: str, ctx: dict = Depends(get_ctx)):
    _require(ctx, "workflow.write")
    t = sget("tasks", ctx, task_id)
    if not t:
        raise HTTPException(404, "task not found")
    sdelete("tasks", ctx, task_id)
    auditlog.record(ctx, "task.delete", f"task:{task_id}", before={"title": t.get("title")})
    return {"deleted": True, "id": task_id}


# --------------------------------------------------------------------------- members helper for assignees

@router.get("/assignees")
def list_assignees(ctx: dict = Depends(get_ctx)):
    """Lightweight workspace member list for operational task assignment dropdowns."""
    actor = _user(ctx)
    is_viewer = RBAC.role_of(actor) == "Viewer"
    return [
        {"id": u["id"], "email": u.get("email", "")}
        if is_viewer
        else {"id": u["id"], "email": u.get("email", ""), "role": u.get("role", "Viewer")}
        for u in list_all("users", ctx)
    ]


# --------------------------------------------------------------------------- approvals inbox

def _human_maps(ctx: dict):
    users = {u["id"]: u.get("email", u["id"][:8]) for u in list_all("users", ctx)}
    scenarios = {s["id"]: s.get("name", s["id"][:8]) for s in list_all("scenarios", ctx)}
    workflows = {w["id"]: w.get("title", w["id"][:8]) for w in list_all("workflows", ctx)}
    tasks = {t["id"]: t.get("title", t["id"][:8]) for t in list_all("tasks", ctx)}
    nodes = {n["id"]: f"{n.get('name')} ({n.get('type')})" for n in list_all("nodes", ctx)}
    integrations = {c["id"]: c.get("name", c.get("provider_name", c["id"][:8])) for c in list_all("integrations", ctx)}
    formulas = {f["id"]: f.get("target", f["id"][:8]) for f in list_all("formulas", ctx)}
    return users, scenarios, workflows, tasks, nodes, integrations, formulas


def _human_resource(res: str, scenarios: dict, workflows: dict, tasks: dict, nodes: dict, integrations: dict, formulas: dict) -> str:
    if not isinstance(res, str) or ":" not in res:
        return str(res or "")
    prefix, rid = res.split(":", 1)
    if prefix == "scenario":
        return f"scenario '{scenarios.get(rid, rid[:8])}'"
    if prefix == "workflow":
        return f"workflow '{workflows.get(rid, rid[:8])}'"
    if prefix == "task":
        return f"task '{tasks.get(rid, rid[:8])}'"
    if prefix == "node":
        return nodes.get(rid, f"node {rid[:8]}")
    if prefix == "integration":
        return f"connector '{integrations.get(rid, rid[:8])}'"
    if prefix == "formula":
        return f"formula '{formulas.get(rid, rid[:8])}'"
    return res


@router.get("/approvals")
def approvals(ctx: dict = Depends(get_ctx), status: str = "pending"):
    st = (status or "pending").strip().lower()
    wf_match = {
        "pending": {"pending_approval"},
        "approved": {"approved", "executed"},
        "rejected": {"rejected", "cancelled"},
        "all": WORKFLOW_STATUSES,
    }.get(st, {"pending_approval"})
    fm_match = {
        "pending": {"pending"},
        "approved": {"approved", "active"},
        "rejected": {"rejected"},
        "all": {"pending", "approved", "active", "rejected"},
    }.get(st, {"pending"})

    users = {u["id"]: u.get("email", u["id"][:8]) for u in list_all("users", ctx)}
    items = []
    for w in list_all("workflows", ctx):
        if w.get("status") in wf_match:
            req_by = w.get("requested_by", "")
            items.append({
                "id": w["id"], "kind": "workflow", "title": w.get("title", ""),
                "summary": w.get("description", ""), "status": w.get("status"),
                "requested_by": users.get(req_by, req_by),
                "requested_by_id": req_by,
                "created_at": w.get("created_at", ""),
                "updated_at": w.get("updated_at", ""),
                "note": w.get("note"),
                "payload": {
                    "workflow_type": w.get("workflow_type"),
                    "payload": w.get("payload"),
                    "expected_impact": w.get("expected_impact"),
                    "execution_result": w.get("execution_result"),
                },
            })
    for f in list_all("formulas", ctx):
        if f.get("status") in fm_match:
            req_by = f.get("created_by", "")
            items.append({
                "id": f["id"], "kind": "formula", "title": f.get("target", ""),
                "summary": f.get("expression", ""), "status": f.get("status"),
                "requested_by": users.get(req_by, req_by),
                "created_at": f.get("created_at", ""),
                "payload": {"dependencies": f.get("dependencies"), "expression": f.get("expression")},
            })
    items.sort(key=lambda r: r.get("created_at", ""), reverse=True)
    return items


# --------------------------------------------------------------------------- feed

@router.get("/feed")
def feed(ctx: dict = Depends(get_ctx), limit: int = 50):
    """Unified chronological activity feed: workflows, tasks, simulation_runs,
    reports, and (for Owner/Admin only) audit_log. Newest first."""
    limit = max(1, min(int(limit or 50), 100))
    events = []
    users, scenarios, workflows_map, tasks_map, nodes_map, ints_map, forms_map = _human_maps(ctx)
    actor = _user(ctx)
    can_view_audit = RBAC.can(actor.get("role", "Viewer"), "admin.write")

    for w in list_all("workflows", ctx):
        req_by = w.get("requested_by", "")
        events.append({
            "id": f"workflow:{w['id']}", "kind": "workflow",
            "title": w.get("title", ""), "status": w.get("status"),
            "created_at": w.get("created_at", ""),
            "summary": f"Workflow {str(w.get('status', '')).replace('_', ' ')}: {w.get('title', '')}",
            "actor": users.get(req_by, req_by),
        })
    for t in list_all("tasks", ctx):
        events.append({
            "id": f"task:{t['id']}", "kind": "task",
            "title": t.get("title", ""), "status": t.get("status"),
            "created_at": t.get("created_at", ""),
            "summary": f"Task {str(t.get('status', '')).replace('_', ' ')}: {t.get('title', '')}",
            "actor": users.get(t.get("assignee", ""), t.get("assignee", "")),
        })
    for r in list_all("simulation_runs", ctx):
        sc_name = scenarios.get(r.get("scenario_id", ""), "Scenario Run")
        delta_n = len((r.get("results") or {}).get("deltas") or {})
        events.append({
            "id": f"simulation_run:{r['id']}", "kind": "simulation_run",
            "title": sc_name, "status": r.get("status"),
            "created_at": r.get("created_at") or r.get("timestamp", ""),
            "summary": f"Simulation '{sc_name}' {r.get('status')} ({delta_n} metrics moved)",
            "actor": "",
        })
    for r in list_all("reports", ctx):
        rep = r.get("report") or {}
        events.append({
            "id": f"report:{r['id']}", "kind": "report",
            "title": rep.get("executive_summary", "report")[:80] or "report",
            "status": "generated", "created_at": r.get("created_at", ""),
            "summary": "report generated",
            "actor": "",
        })
    if can_view_audit:
        for a in list_all("audit_log", ctx):
            res_lbl = _human_resource(a.get("resource", ""), scenarios, workflows_map, tasks_map, nodes_map, ints_map, forms_map)
            actor_lbl = a.get("email") or users.get(a.get("user_id", ""), "")
            events.append({
                "id": f"audit:{a.get('id') or a.get('timestamp', '')}", "kind": "audit",
                "title": a.get("action", ""), "status": "",
                "created_at": a.get("timestamp", ""),
                "summary": f"{a.get('action')} · {res_lbl}",
                "actor": actor_lbl,
            })

    events.sort(key=lambda r: r.get("created_at", ""), reverse=True)
    return events[:limit]
