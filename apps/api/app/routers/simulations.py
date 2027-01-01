from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from ..core.tenant import get_ctx, get_user_record
from ..core.store import insert, list_all, get as sget, update, delete as sdelete
from ..core import audit as auditlog
from ..core import roles as RBAC
from ..core import versions as ver
from ..services import simulation as sim
from ..services import formula_engine as bfl
import time
from datetime import datetime, timezone


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


router = APIRouter(prefix="/simulations", tags=["simulations"])

class SimIn(BaseModel):
    name: str = "Scenario"; changes: list[dict] = []; duration_days: int = 14
    base_graph_version: int | None = None
    formula_overrides: list[dict] = []


class ScenarioIn(BaseModel):
    name: str = Field(min_length=1)
    description: str = ""
    target_node_id: str | None = None
    changes: list[dict] = []
    base_graph_version: int | None = None
    notes: str | None = None


TEMPLATES = [
    {"name": "Supplier disappears", "changes": [{"target": "Supplier.capacity", "value": 0}]},
    {"name": "Supplier lead-time spike (+50%)", "changes": [{"target": "Supplier.lead_time_days", "value": 24}]},
    {"name": "Demand +50%", "changes": [{"target": "Demand.quantity", "value": 5250}]},
    {"name": "Material stockout", "changes": [{"target": "Material.stock_units", "value": 0}]},
    {"name": "Employee unavailable", "changes": [{"target": "Employee.daily_capacity", "value": 0}]},
    {"name": "Machine failure", "changes": [{"target": "Machine.capacity", "value": 0}]},
    {"name": "Production capacity drop (-30%)", "changes": [{"target": "Production.daily_output", "value": 500}]},
    {"name": "Price increase", "changes": [{"target": "Order.avg_value", "value": 150}]},
    {"name": "Inventory reduction", "changes": [{"target": "Inventory.available", "value": 1000}]},
    {"name": "Delivery delay", "changes": [{"target": "Supplier.lead_time", "value": 10}]},
]


def _applicable_templates(ctx: dict) -> list[dict]:
    """Templates filtered strictly to refs that exist in THIS tenant's live graph."""
    from ..services import simulation as _sim
    nodes = list_all("nodes", ctx)
    live = _sim.build_context(nodes)
    approved_f = [f for f in list_all("formulas", ctx) if f.get("status") in ("approved", "active")]
    formula_refs = {f.get("target") for f in approved_f} | {
        d for f in approved_f for d in (f.get("dependencies") or []) if isinstance(d, str)
    }
    by_type: dict[str, set[str]] = {}
    for k in live.keys():
        if "." in k:
            t, p = k.split(".", 1)
            by_type.setdefault(t, set()).add(p)
    out = []
    seen_targets: set[str] = set()
    for t in TEMPLATES:
        ch = (t.get("changes") or [{}])[0]
        tgt = ch.get("target", "")
        if "." not in tgt or tgt in seen_targets:
            continue
        tt, pp = tgt.split(".", 1)
        if (tt in by_type and pp in by_type[tt]) or tgt in formula_refs:
            cur_val = live.get(tgt)
            # Adjust relative templates dynamically to the workspace's live scale
            adj_val = ch["value"]
            if cur_val is not None and isinstance(cur_val, (int, float)) and cur_val > 0:
                if "+50%" in t["name"]:
                    adj_val = round(cur_val * 1.5, 2)
                elif "-30%" in t["name"]:
                    adj_val = round(cur_val * 0.7, 2)
            out.append({
                **t,
                "changes": [{"target": tgt, "value": adj_val}],
                "applicable": True,
                "current_value": cur_val,
                "why": f"Live workspace baseline: {cur_val:g}" if isinstance(cur_val, (int, float)) else "Active operational driver",
            })
            seen_targets.add(tgt)
    if not out and nodes:
        first = sorted(live.keys())[0] if live else None
        if first:
            out = [{"name": f"{first} → 0 (blast radius)", "changes": [{"target": first, "value": 0}],
                    "applicable": True, "current_value": live.get(first),
                    "why": f"Derived from live ref {first} in this graph"}]
    return out


@router.get("/properties")
def live_properties(ctx: dict = Depends(get_ctx)):
    """Return every live numeric Type.property available for scenario shocks."""
    nodes = list_all("nodes", ctx)
    live = sim.build_context(nodes)
    sample_names: dict[str, list[str]] = {}
    for n in nodes:
        t = n.get("type", "")
        if t and n.get("name"):
            sample_names.setdefault(t, [])
            if len(sample_names[t]) < 3:
                sample_names[t].append(n["name"])
    out = []
    for ref in sorted(live.keys()):
        if "." not in ref:
            continue
        t, p = ref.split(".", 1)
        out.append({
            "target": ref,
            "type": t,
            "property": p,
            "current_value": live[ref],
            "sample_nodes": sample_names.get(t, []),
        })
    return out


@router.get("/templates")
def templates(ctx: dict = Depends(get_ctx)):
    return [t["name"] for t in _applicable_templates(ctx)]

@router.get("/templates/full")
def templates_full(ctx: dict = Depends(get_ctx)):
    return _applicable_templates(ctx)

@router.post("/run")
def run(b: SimIn, ctx: dict = Depends(get_ctx)):
    RBAC.require(get_user_record(ctx), "simulation.write")
    t0 = time.perf_counter()
    if b.duration_days < 1 or b.duration_days > 365:
        raise HTTPException(400, "duration_days must be 1..365")
    for ch in b.changes:
        if "." not in (ch.get("target") or ""):
            raise HTTPException(400, f"change target must be Type.property, got {ch}")
    for ov in b.formula_overrides or []:
        if not isinstance(ov, dict):
            raise HTTPException(400, "formula override must be an object")
        target = str(ov.get("target") or "")
        expr = str(ov.get("expression") or "")
        if "." not in target:
            raise HTTPException(400, f"formula override target must be Type.property, got {target}")
        if not expr.strip():
            raise HTTPException(400, f"formula override for {target} has an empty expression")
        verdict = bfl.validate_expression(expr)
        if not verdict.get("ok"):
            raise HTTPException(400, f"invalid formula override for {target}: {verdict.get('error')}")
    nodes = list_all("nodes", ctx); edges = list_all("edges", ctx)
    # Governance: ONLY approved/active formulas may ever execute in simulations
    formulas = [f for f in list_all("formulas", ctx) if f.get("status") in ("approved", "active")]
    base_ver = b.base_graph_version or ver.current_version(ctx)
    now = _now()
    sc = insert("scenarios", ctx, {"name": b.name, "changes": b.changes,
                                   "base_graph_version": base_ver,
                                   "formula_overrides": b.formula_overrides,
                                   "duration_days": b.duration_days,
                                   "created_at": now})
    try:
        res = sim.run(nodes, edges, formulas, b.changes, steps=b.duration_days,
                      duration_days=b.duration_days, base_graph_version=base_ver,
                      formula_overrides=b.formula_overrides)
        status = "done"
        err = None
    except Exception as e:
        # retain scenario definition + error trace (never silently swallow)
        res = {"baseline": {}, "scenario": {}, "deltas": {}, "timeline": [],
               "comparison": {}, "changes": b.changes, "error": str(e)[:500]}
        status = "failed"
        err = str(e)[:500]
    run = insert("simulation_runs", ctx, {"scenario_id": sc["id"], "status": status,
                                          "created_at": now,
                                          "duration_ms": int((time.perf_counter() - t0) * 1000),
                                          "results": {"deltas": res.get("deltas"),
                                                      "comparison": res.get("comparison"),
                                                      "financial_impact": res.get("financial_impact"),
                                                      "changes": b.changes, "error": err}})
    try:
        from ..core.observability import observe_simulation
        observe_simulation(time.perf_counter() - t0, status, ctx.get("tenant_id", ""))
    except Exception:
        pass
    auditlog.record(ctx, "simulation.run", f"scenario:{sc['id']}",
                     after={"name": b.name, "status": status, "base_version": base_ver})
    return {"scenario": sc, "result": res, "run": run}


@router.get("/scenarios")
def list_scenarios(ctx: dict = Depends(get_ctx)):
    rows = list_all("scenarios", ctx)
    rows.sort(key=lambda r: r.get("created_at", "") or r.get("id", ""), reverse=True)
    return rows


@router.post("/scenarios")
def create_scenario(b: ScenarioIn, request: Request, ctx: dict = Depends(get_ctx)):
    RBAC.require(get_user_record(ctx), "simulation.write")
    base_ver = b.base_graph_version or ver.current_version(ctx)
    rec = insert("scenarios", ctx, {
        "name": b.name,
        "description": b.description,
        "target_node_id": b.target_node_id,
        "changes": b.changes,
        "base_graph_version": base_ver,
        "notes": b.notes,
        "status": "active",
        "created_at": _now(),
    })
    auditlog.record(ctx, "scenario.create", f"scenario:{rec['id']}",
                    after={"name": b.name, "base_graph_version": base_ver})
    return rec


@router.patch("/scenarios/{scenario_id}")
def patch_scenario(scenario_id: str, b: ScenarioIn, ctx: dict = Depends(get_ctx)):
    RBAC.require(get_user_record(ctx), "simulation.write")
    sc = sget("scenarios", ctx, scenario_id)
    if not sc:
        raise HTTPException(404, "scenario not found")
    out = update("scenarios", ctx, scenario_id, {
        "name": b.name,
        "description": b.description,
        "target_node_id": b.target_node_id,
        "changes": b.changes,
        "base_graph_version": b.base_graph_version or sc.get("base_graph_version"),
        "notes": b.notes,
    })
    auditlog.record(ctx, "scenario.update", f"scenario:{scenario_id}", after={"name": b.name})
    return out


@router.delete("/scenarios/{scenario_id}")
def delete_scenario(scenario_id: str, ctx: dict = Depends(get_ctx)):
    RBAC.require(get_user_record(ctx), "simulation.write")
    ok = sdelete("scenarios", ctx, scenario_id)
    if not ok:
        raise HTTPException(404, "scenario not found")
    auditlog.record(ctx, "scenario.delete", f"scenario:{scenario_id}")
    return {"ok": True}

@router.get("/")
def history(ctx: dict = Depends(get_ctx), limit: int = 50, offset: int = 0):
    runs = list_all("simulation_runs", ctx)
    scenarios = {s["id"]: s for s in list_all("scenarios", ctx)}
    runs.sort(key=lambda r: (str(r.get("created_at") or r.get("timestamp") or ""), str(r.get("id", ""))), reverse=True)
    limit = max(1, min(int(limit or 50), 200)); offset = max(0, int(offset or 0))
    out = []
    for r in runs[offset:offset + limit]:
        sc = scenarios.get(r.get("scenario_id", ""), {})
        res = r.get("results") or {}
        deltas = res.get("deltas") or {}
        out.append({**r, "scenario_name": sc.get("name", "Unnamed scenario"),
                    "changes": sc.get("changes", res.get("changes", [])),
                    "base_graph_version": sc.get("base_graph_version"),
                    "duration_days": sc.get("duration_days"),
                    "financial_impact": res.get("financial_impact") or (res.get("comparison") or {}).get("financial_impact"),
                    "delta_fields": len(deltas),
                    "top_deltas": list(deltas.keys())[:5]})
    return out

@router.get("/{run_id}")
def one(run_id: str, ctx: dict = Depends(get_ctx)):
    r = sget("simulation_runs", ctx, run_id)
    if not r: raise HTTPException(404, "run not found")
    return r
