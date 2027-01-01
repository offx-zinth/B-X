"""Dashboard: Executive Business Command Center & Operating Intelligence State.

Optimized for scale:
- Single-pass collection fetch + per-(tenant, graph_version, audit_access) response cache.
- Executive KPIs (Revenue, Unpaid AR, Inventory Units, Avg Lead Time, Active Orders) surfaced directly.
- Audit log items inside `recent_changes` strictly gated to Owner/Admin (`admin.write`).
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request

from ..core import http_cache as hc
from ..core import roles as RBAC
from ..core import versions as ver
from ..core.store import get_by_id_unscoped, list_all
from ..core.tenant import get_ctx, get_user_record
from ..services import ai_orchestrator as ai
from ..services import ledger as ledger_svc
from ..services import simulation as sim

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

_CACHE: OrderedDict[tuple, dict] = OrderedDict()
_CACHE_MAX = 64


def _cache_get(key: tuple) -> dict | None:
    hit = _CACHE.get(key)
    if hit is not None:
        _CACHE.move_to_end(key)
    return hit


def _cache_set(key: tuple, val: dict) -> None:
    _CACHE[key] = val
    _CACHE.move_to_end(key)
    while len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)


@router.get("/")
def overview(request: Request, ctx: dict = Depends(get_ctx)):
    user = get_user_record(ctx)
    role = user.get("role", ctx.get("role", "Viewer"))
    can_audit = RBAC.can(role, "admin.write")
    cur_ver = ver.current_version(ctx)

    nodes = list_all("nodes", ctx)
    edges = list_all("edges", ctx)
    formulas = list_all("formulas", ctx)
    sources = list_all("data_sources", ctx)
    integrations = list_all("integrations", ctx)
    workflows = list_all("workflows", ctx)
    tasks = list_all("tasks", ctx)
    runs = list_all("simulation_runs", ctx)
    scenarios = {s["id"]: s for s in list_all("scenarios", ctx)}

    # Reuse cached expensive graph analysis (bottlenecks/risks/confidence) when graph_version & counts are unchanged
    analysis_key = (
        ctx["tenant_id"],
        cur_ver,
        len(nodes),
        len(edges),
        len(formulas),
        datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    )
    rep = _cache_get(analysis_key)
    if rep is None:
        rep = ai.generate_report(ctx)
        _cache_set(analysis_key, rep)

    bn_list = rep.get("top_bottlenecks") or []
    rlist = rep.get("risks") or []
    conf = rep.get("confidence_breakdown") or ai.confidence_breakdown(ctx)
    live = sim.build_context(nodes)
    led = ledger_svc.compute_ledger(nodes, edges, integrations)
    exec_kpis = led["kpis"]
    approved = [f for f in formulas if f.get("status") in ("approved", "active")]
    pending = [f for f in formulas if f.get("status") == "pending"]
    fresh = sorted([n.get("last_observed", "") for n in nodes if n.get("last_observed")], reverse=True)

    by_node = {n["id"]: f"{n.get('name')} ({n.get('type')})" for n in nodes}
    by_int = {c["id"]: c.get("name", c.get("provider_name", "connector")) for c in integrations}
    by_wf = {w["id"]: w.get("title", "workflow") for w in workflows}
    by_task = {t["id"]: t.get("title", "task") for t in tasks}
    by_form = {f["id"]: f.get("target", "formula") for f in formulas}

    def _human(res: str) -> str:
        if not isinstance(res, str):
            return str(res)
        if res.startswith("scenario:"):
            sid = res.split(":", 1)[1]
            sc = scenarios.get(sid)
            return f"scenario '{(sc or {}).get('name', sid[:8])}'" if sc else f"scenario {sid[:8]}"
        if res.startswith("node:"):
            nid = res.split(":", 1)[1]
            return by_node.get(nid, f"node {nid[:8]}")
        if res.startswith("integration:"):
            cid = res.split(":", 1)[1]
            return f"connector '{by_int.get(cid, cid[:8])}'"
        if res.startswith("workflow:"):
            wid = res.split(":", 1)[1]
            return f"workflow '{by_wf.get(wid, wid[:8])}'"
        if res.startswith("task:"):
            tid = res.split(":", 1)[1]
            return f"task '{by_task.get(tid, tid[:8])}'"
        if res.startswith("formula:"):
            fid = res.split(":", 1)[1]
            return f"formula '{by_form.get(fid, fid[:8])}'"
        return res

    # RBAC security fix: only Owner/Admin receive tenant audit entries in dashboard activity
    if can_audit:
        recent_audit = sorted(list_all("audit_log", ctx), key=lambda r: r.get("timestamp", ""), reverse=True)[:10]
        recent = [
            {
                "id": a.get("id"),
                "timestamp": a.get("timestamp"),
                "action": a.get("action"),
                "actor": a.get("email") or (a.get("user_id", "")[:8] if a.get("user_id") else ""),
                "resource": _human(a.get("resource", "")),
                "summary": f"{a.get('email') or 'system'} · {a.get('action')} · {_human(a.get('resource', ''))}",
            }
            for a in recent_audit
        ]
    else:
        recent = [
            {
                "id": w["id"],
                "timestamp": w.get("updated_at") or w.get("created_at"),
                "action": f"workflow.{w.get('status')}",
                "actor": w.get("requested_by_email") or "",
                "resource": w.get("title", ""),
                "summary": f"Workflow {w.get('status')}: {w.get('title', '')}",
            }
            for w in sorted(workflows, key=lambda r: r.get("created_at", ""), reverse=True)[:8]
        ]

    enriched_runs = []
    for r in sorted(runs, key=lambda r: str(r.get("created_at") or r.get("timestamp") or r.get("recorded_at") or ""), reverse=True)[:5]:
        sc = scenarios.get(r.get("scenario_id", ""), {})
        res = r.get("results") or {}
        deltas = res.get("deltas") or {}
        enriched_runs.append({
            "id": r.get("id"),
            "status": r.get("status"),
            "scenario_id": r.get("scenario_id"),
            "scenario_name": sc.get("name", "Unnamed scenario"),
            "changes": sc.get("changes", res.get("changes", [])),
            "base_graph_version": sc.get("base_graph_version"),
            "duration_days": sc.get("duration_days"),
            "duration_ms": r.get("duration_ms"),
            "created_at": r.get("created_at") or sc.get("created_at"),
            "financial_impact": res.get("financial_impact") or (res.get("comparison") or {}).get("financial_impact"),
            "delta_fields": len(deltas),
            "top_deltas": list(deltas.keys())[:5],
        })

    t_row = get_by_id_unscoped("tenants", ctx["tenant_id"])
    tname = (t_row or {}).get("name", ctx["tenant_id"])

    caps = {
        "can_read": True,
        "can_ingest": RBAC.can(role, "ingest.write"),
        "can_simulate": RBAC.can(role, "simulation.write"),
        "can_propose_formula": RBAC.can(role, "formula.write"),
        "can_approve": RBAC.can(role, "formula.approve"),
        "can_manage_users": RBAC.can(role, "admin.write"),
        "can_report": RBAC.can(role, "report.read"),
    }

    try:
        now = datetime.now(timezone.utc)
        last = datetime.fromisoformat(str(fresh[0]).replace("Z", "+00:00")) if fresh else None
        age_d = (now - last).total_seconds() / 86400.0 if last else None
    except Exception:
        age_d = None
    if not nodes:
        gstatus = "empty"
    elif (age_d is not None and age_d > 30) or conf.get("stale_nodes", 0) == len(nodes):
        gstatus = "stale"
    else:
        gstatus = "live"

    payload = {
        "tenant": {"id": ctx["tenant_id"], "name": tname, "role": role, "capabilities": caps},
        "graph_status": gstatus,
        "executive_kpis": exec_kpis,
        "ledger": led,
        "business_state": {
            "nodes": len(nodes),
            "edges": len(edges),
            "active_formulas": len(approved),
            "pending_formulas": len(pending),
            "connected_systems": len(integrations),
            "pending_approvals": sum(1 for w in workflows if w.get("status") == "pending_approval") + len(pending),
            "open_tasks": sum(1 for t in tasks if t.get("status") in ("open", "in_progress")),
            "is_empty": not bool(nodes),
        },
        "live_metrics": {k: live[k] for k in list(live)[:25]},
        "live_metric_count": len(live),
        "critical_dependencies": bn_list[:5],
        "current_bottlenecks": bn_list[:5],
        "bottleneck_method": "Ranked by operational dependencies, downstream reach, capacity constraints, and utilization",
        "risk_hotspots": rlist,
        "risk_method": "Single-supplier exposure, stock cover under 5 days, order backlog, capacity shortfalls, high utilization, overdue receivables",
        "recent_changes": recent,
        "active_simulations": enriched_runs,
        "simulation_count": len(runs),
        "recommended_actions": rep.get("recommendation_details", []),
        "recommendations": rep.get("recommendations", []),
        "operational_risk": rep.get("operational_risk"),
        "operational_risk_score": rep.get("operational_risk_score"),
        "bottleneck_risk": rep.get("bottleneck_risk"),
        "business_health": rep.get("business_health"),
        "methodology": rep.get("methodology"),
        "model_confidence": conf["score"],
        "confidence_breakdown": conf,
        "data_freshness": {
            "sources": len(sources) + len(integrations),
            "file_sources": len(sources),
            "connected_systems": len(integrations),
            "last_observed": fresh[0] if fresh else None,
            "stale_nodes": conf.get("stale_nodes", 0),
            "graph_version": cur_ver,
            "versions": ver.list_versions(ctx)[-5:],
        },
    }
    return hc.json_response(request, ctx["tenant_id"], cur_ver, payload)
