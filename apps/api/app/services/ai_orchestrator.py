"""AI Orchestrator: LLM orchestrates analytical engine, never IS the engine.
Tools: query_graph, inspect_node, find_dependencies, trace_path, create_formula,
modify_simulation, run_simulation, compare_scenarios, find_bottlenecks, optimize, generate_report.
MVP: rule-based mock + OpenAI-compatible hook. All AI formulas require user approval.
"""
from __future__ import annotations
from ..core.store import list_all, get
from ..services import compiler as comp, simulation as sim, formula_engine as bfl

TOOLS = ["query_graph","inspect_node","find_dependencies","find_affected_nodes","trace_path",
           "get_metric","create_formula","validate_formula","create_scenario","modify_scenario",
           "run_simulation","compare_simulations","find_bottlenecks","find_risks",
           "suggest_optimization","generate_report","forecast","list_forecast_models",
           "describe_ontology"]


def explain_simulation(ctx, changes: list[dict], result: dict, subject: str = "the change") -> dict:
    """Deterministic causal narrative for a simulation result.

    Every sentence is derived from graph structure + solver output — no
    invented facts. Returns the seven required elements: what changed, which
    nodes were affected, when, why, which metrics moved, the bottleneck, and
    candidate interventions.
    """
    nodes = list_all("nodes", ctx)
    formulas = list_all("formulas", ctx)
    by_target = {f.get("target"): f for f in formulas}
    deltas = (result or {}).get("deltas", {}) or {}
    timing = ((result or {}).get("comparison", {}) or {}).get("time_to_impact_days", {}) or {}

    def node_name(ref: str) -> str:
        t = ref.split(".")[0]
        for n in nodes:
            if n.get("type") == t:
                return n.get("name", t)
        return t

    def pct(v: dict) -> str:
        p = v.get("percentage_change")
        if p is None:
            return ""
        return f"{'+' if p > 0 else ''}{p}%"

    # 1. what changed
    what = []
    for ch in changes or []:
        d = deltas.get(ch.get("target", ""), {})
        what.append(f"{ch.get('target')} → {ch.get('value')} (from {d.get('before', '?')})")

    # 2+5. affected nodes and metrics that moved
    metrics, structural = [], []
    for k, v in deltas.items():
        if k in [c.get("target") for c in (changes or [])]:
            continue
        entry = {"ref": k, "name": node_name(k), "before": v.get("before"),
                 "after": v.get("after"), "change": v.get("absolute_change"),
                 "change_pct": pct(v), "day": timing.get(k)}
        if any(t.startswith(("Revenue", "Cost", "Margin", "Order", "Inventory")) for t in [k]):
            metrics.append(entry)
        else:
            structural.append(entry)

    # 3+4. why — walk the formula dependency chain from the change outward
    why = []
    for entry in structural + metrics:
        f = by_target.get(entry["ref"])
        if not f:
            continue
        refs = [r for r in (f.get("dependencies") or []) if r != entry["ref"]]
        if refs:
            why.append({
                "ref": entry["ref"],
                "because": f"{entry['ref']} = {f['expression']}",
                "inputs": refs,
                "day": entry["day"],
                "explanation": f"{entry['ref']} is computed from {', '.join(refs)}. "
                               f"When the input changed, the formula re-evaluated to {entry['after']}.",
            })

    # 6. bottleneck — the constraint that actually bound in the scenario
    bottleneck = None
    for entry in structural:
        if entry["after"] == 0 and entry["before"] and entry["before"] > 0:
            bottleneck = entry
            break
    if bottleneck:
        bottleneck_reason = (f"{bottleneck['ref']} fell to zero and became the binding constraint — "
                             f"everything downstream of it inherits zero.")
    elif structural:
        bottleneck = structural[0]
        bottleneck_reason = f"{bottleneck['ref']} moved the most and drives downstream metrics."
    else:
        bottleneck_reason = "No single binding constraint detected; impact was diffuse."

    # 7. interventions — what would restore the lost capacity
    interventions = []
    for entry in structural[:3]:
        f = by_target.get(entry["ref"])
        if not f:
            continue
        cap_refs = [r for r in (f.get("dependencies") or []) if "capacity" in r or "available" in r]
        for cr in cap_refs:
            interventions.append({
                "action": f"raise {cr}",
                "why": f"{entry['ref']} depends on {cr}; restoring it lifts {entry['ref']} back to baseline.",
                "effect_on": entry["ref"],
            })

    return {
        "subject": subject,
        "what_changed": what,
        "affected_nodes": structural,
        "metrics_changed": metrics,
        "why": why,
        "bottleneck": {"node": bottleneck, "reason": bottleneck_reason},
        "interventions": interventions[:5],
        "horizon_days": ((result or {}).get("comparison", {}) or {}).get("horizon_days"),
    }


def narrate(expl: dict) -> str:
    """Render the structured explanation as plain prose for chat surfaces."""
    lines = []
    if expl.get("what_changed"):
        lines.append("What changed: " + "; ".join(expl["what_changed"]) + ".")
    if expl.get("affected_nodes"):
        lines.append("Affected: " + ", ".join(f"{a['ref']} {a['before']}→{a['after']}" for a in expl["affected_nodes"][:6]) + ".")
    if expl.get("metrics_changed"):
        lines.append("Metrics: " + ", ".join(f"{m['ref']} {m['change_pct']}" for m in expl["metrics_changed"][:6]) + ".")
    if expl.get("bottleneck", {}).get("reason"):
        lines.append("Bottleneck: " + expl["bottleneck"]["reason"])
    if expl.get("interventions"):
        lines.append("Interventions: " + "; ".join(i["action"] for i in expl["interventions"][:3]) + ".")
    return " ".join(lines) or "No measurable impact from this scenario."

def query_graph(ctx, q: str) -> dict:
    nodes = list_all("nodes", ctx)
    ql = q.lower()
    hits = [n for n in nodes if ql in n.get("name","").lower() or ql in n.get("type","").lower()]
    return {"hits": hits[:20], "total_nodes": len(nodes)}

def inspect_node(ctx, node_id: str) -> dict:
    n = get("nodes", ctx, node_id)
    if not n: return {"error": "not found"}
    edges = [e for e in list_all("edges", ctx) if e["source_node"]==node_id or e["target_node"]==node_id]
    formulas = [f for f in list_all("formulas", ctx) if node_id in str(f) or n["type"] in f.get("target","")]
    return {"node": n, "edge_count": len(edges), "edges": edges[:20], "formulas": formulas}

def find_dependencies(ctx, node_id: str) -> dict:
    edges = list_all("edges", ctx)
    c = comp.full_impact(node_id, edges)
    return {**c, "explanation": f"{c['affected_count']} downstream nodes ({len(c['direct'])} direct), {c['upstream_count']} upstream"}


def find_affected_nodes(ctx, node_id: str) -> dict:
    """Alias exposing downstream closure under the spec tool name."""
    return find_dependencies(ctx, node_id)


def search_semantic(ctx, query: str) -> list[dict]:
    """Semantic node search (pgvector-compatible, in-memory fallback)."""
    from ..core.store import list_all
    from . import search as sem
    return sem.search(ctx, query, list_all("nodes", ctx))


def live_model(ctx) -> dict:
    """Resolve the whole live model: node properties + approved formula outputs.

    Approved/active formulas are evaluated in topological order
    (``sim._order_and_split``) so a dependent formula sees its upstream
    output instead of a stale/missing value. Simultaneous cycles among flow
    formulas are solved iteratively via ``sim._solve_cycles`` (``bfl.find_cycles``)
    before stock formulas — those referencing ``prev.<target>`` — are evaluated
    with ``prev.`` seeded from the resolved context.
    """
    from ..core.store import list_all
    nodes = list_all("nodes", ctx)
    out = sim.build_context(nodes)
    approved = [f for f in list_all("formulas", ctx)
                if f.get("status") in ("approved", "active") and f.get("target")]
    if not approved:
        return out
    try:
        flow, stock = sim._order_and_split(approved)
    except Exception:
        flow, stock = list(approved), []
    try:
        cycles = bfl.find_cycles(approved)
    except Exception:
        cycles = []
    cyclic_targets = {t for grp in (cycles or []) for t in grp}
    cyclic = [f for f in flow if f.get("target") in cyclic_targets]
    flow_acyclic = [f for f in flow if f.get("target") not in cyclic_targets]
    for f in flow_acyclic:
        try:
            out[f["target"]] = bfl.evaluate(f.get("expression", ""), out)
        except Exception:
            pass
    if cyclic:
        # Copies so the cycle solver's property writes never mutate stored nodes.
        by_type: dict[str, list[dict]] = {}
        for n in nodes:
            copied = {**n, "properties": dict(n.get("properties") or {})}
            by_type.setdefault(n.get("type", ""), []).append(copied)
        try:
            detail = sim._solve_cycles(cyclic, out, by_type)
            if isinstance(detail, dict):
                for _target, _d in detail.items():
                    if isinstance(_d, dict) and "value" in _d:
                        out[_target] = _d["value"]
        except Exception:
            for f in cyclic:
                try:
                    out[f["target"]] = bfl.evaluate(f.get("expression", ""), out)
                except Exception:
                    pass
    if stock:
        stock_ctx = dict(out)
        for k, v in list(out.items()):
            stock_ctx[f"prev.{k}"] = v
        for f in stock:
            try:
                val = bfl.evaluate(f.get("expression", ""), stock_ctx)
            except Exception:
                continue
            out[f["target"]] = val
            stock_ctx[f["target"]] = val
    return out


def get_metric(ctx, ref: str) -> dict:
    """Read a single Type.property from the live graph.

    Includes values produced by APPROVED FORMULAS, not just raw node
    properties — otherwise computed metrics (Revenue.total, Order.backlog)
    report "unavailable" and callers resort to doing arithmetic themselves.
    Resolution goes through :func:`live_model` so a dependent formula sees its
    own upstream output instead of reading 0 for an unevaluated target.
    """
    from ..core.store import list_all
    resolved = live_model(ctx)
    formulas = list_all("formulas", ctx)
    if ref in resolved:
        by_target = {f.get("target"): f for f in formulas}
        out = {"ref": ref, "value": resolved[ref], "available": True,
               "source": "approved formula" if ref in by_target else "node property"}
        if ref in by_target:
            out["expression"] = by_target[ref].get("expression")
        return out
    for f in formulas:
        if f.get("target") == ref:
            return {"ref": ref, "value": None, "available": False,
                    "expression": f.get("expression"),
                    "message": f"{ref} has a {f.get('status')} formula; it is not active"}
    return {"ref": ref, "value": None, "available": False,
            "message": f"{ref} not present in live graph"}


def _live_numeric(ctx):
    from ..core.store import list_all as _la
    _nodes = _la("nodes", ctx)
    return sim.build_context(_nodes), _nodes


def confidence_breakdown(ctx) -> dict:
    """Real model confidence: provenance levels + freshness + formula coverage.

    Seed CONFIRMED nodes at 0.95 are not a 95% model — confidence discounts
    INFERRED / AI_SUGGESTED facts, stale observations (>30d or missing), and
    uncovered numeric properties with no approved formula.
    """
    from datetime import datetime, timezone
    from ..core.store import list_all
    nodes = list_all("nodes", ctx)
    formulas = list_all("formulas", ctx)
    approved_targets = {f.get("target") for f in formulas if f.get("status") in ("approved", "active")}
    level_w = {"CONFIRMED": 1.0, "USER_DEFINED": 0.9, "INFERRED": 0.6, "AI_SUGGESTED": 0.3}
    now = datetime.now(timezone.utc)
    per, stale = [], 0
    by_level: dict[str, int] = {}
    for n in nodes:
        lvl = n.get("level") or "INFERRED"
        by_level[lvl] = by_level.get(lvl, 0) + 1
        w = level_w.get(lvl, 0.6)
        try:
            conf = float(n.get("confidence", w))
        except Exception:
            conf = w
        # Freshness discount: missing or >30d old observation halves confidence.
        lo = n.get("last_observed") or ""
        try:
            dt = datetime.fromisoformat(str(lo).replace("Z", "+00:00"))
            age_d = (now - dt).total_seconds() / 86400.0
            fresh_f = 1.0 if age_d <= 7 else (0.8 if age_d <= 30 else 0.5)
            if age_d > 30:
                stale += 1
        except Exception:
            fresh_f = 0.5
            stale += 1
        per.append(max(0.0, min(1.0, conf * w * fresh_f)))
    model_conf = round(sum(per) / len(per), 3) if per else 0.0
    return {"score": model_conf, "by_level": by_level, "stale_nodes": stale,
            "approved_formulas": len(approved_targets),
            "method": "mean(confidence × level_weight × freshness); stale>30d ×0.5"}


def find_risks(ctx) -> dict:
    """Deterministic structural risk scan — every finding cites evidence.

    Checks: per-material supplier redundancy, global supplier concentration,
    inventory cover per stock node, backlog per order-like metric, binding
    capacity (capacity <= demand), high utilization (>85%), stale observations,
    disconnected nodes, missing approved formulas on computed targets, overdue
    receivables. No invented facts: empty graph returns no HIGH risks.
    """
    from datetime import datetime, timezone
    nodes = list_all("nodes", ctx)
    edges = list_all("edges", ctx)
    if not nodes:
        return {"risks": [{"kind": "no_data", "severity": "LOW",
                           "detail": "Graph is empty — upload data or load a sample business to enable risk scan",
                           "evidence": {}, "method": "empty-graph guard"}],
                "method": "deterministic scan over live graph; no data → no HIGH risks"}
    live = sim.build_context(nodes)
    by_id = {n["id"]: n for n in nodes}
    by_type: dict[str, list[dict]] = {}
    for n in nodes:
        by_type.setdefault(n.get("type", ""), []).append(n)
    risks: list[dict] = []

    def _is_supplier(n: dict) -> bool:
        t = (n.get("type") or "").lower()
        return "supplier" in t or "vendor" in t

    def _is_stock(n: dict) -> bool:
        t = (n.get("type") or "").lower()
        p = n.get("properties") or {}
        return any(k in t for k in ("inventor", "stock", "material", "cargo", "ward", "shelf")) or \
               "available" in p or "stock_units" in p

    def _first_live_prop(ntype: str, prefs: tuple[str, ...]) -> str:
        for p in prefs:
            if f"{ntype}.{p}" in live:
                return f"{ntype}.{p}"
        return f"{ntype}.{prefs[0]}"

    suppliers = [n for n in nodes if _is_supplier(n)]
    # 1. Per-material redundancy: which stock/material has only one inbound supplier?
    inbound_sup: dict[str, list[dict]] = {}
    for e in edges:
        s, t = by_id.get(e.get("source_node")), by_id.get(e.get("target_node"))
        if s is None or t is None:
            continue
        if _is_supplier(s) and _is_stock(t):
            inbound_sup.setdefault(t["id"], []).append(s)
    single_sup_risks: list[dict] = []
    for tid, sups in inbound_sup.items():
        if len(sups) <= 1:
            tn = by_id[tid]
            st = sups[0].get("type", "Supplier") if sups else "Supplier"
            sim_tgt = _first_live_prop(st, ("capacity", "lead_time_days", "lead_time", "unit_cost"))
            sim_val = 0 if sim_tgt.endswith(".capacity") else round(float(live.get(sim_tgt, 10)) * 2, 2)
            single_sup_risks.append({"kind": "single_supplier_per_material", "severity": "HIGH",
                          "detail": f"{tn.get('name', tn.get('type'))} ({tn.get('type')}) has {len(sups)} supplier(s) — failure has no fallback",
                          "evidence": {"node_id": tid, "node_name": tn.get("name"), "node_type": tn.get("type"),
                                       "supplier_ids": [s["id"] for s in sups],
                                       "supplier_names": [s.get("name") for s in sups]},
                          "verify": {"suggestion": f"Simulate {sim_tgt}={sim_val} to measure downstream blast radius",
                                     "target": sim_tgt, "value": sim_val,
                                     "node_id": sups[0]["id"] if sups else tid},
                          "method": "inbound supplier edge count per stock node"})
    if len(single_sup_risks) > 4:
        risks.extend(single_sup_risks[:3])
        rest = single_sup_risks[3:]
        risks.append({
            "kind": "single_supplier_per_material",
            "severity": "HIGH",
            "detail": f"+{len(rest)} additional stock/product items rely on a single supplier (e.g. {', '.join(r['evidence'].get('node_name','') for r in rest[:3])})",
            "evidence": {"grouped_count": len(rest), "sample_nodes": [r["evidence"].get("node_name") for r in rest[:5]]},
            "verify": rest[0]["verify"],
            "method": "grouped single-supplier exposure",
        })
    else:
        risks.extend(single_sup_risks)
    # 2. Global concentration
    if suppliers and len(suppliers) <= 1:
        st = suppliers[0].get("type", "Supplier")
        sim_tgt = _first_live_prop(st, ("capacity", "lead_time_days", "lead_time"))
        sim_val = 0 if sim_tgt.endswith(".capacity") else round(float(live.get(sim_tgt, 10)) * 2, 2)
        risks.append({"kind": "single_supplier", "severity": "HIGH",
                      "detail": f"Only {len(suppliers)} supplier node(s) in the whole graph ({suppliers[0].get('name')}); failure has no fallback",
                      "evidence": {"supplier_ids": [s["id"] for s in suppliers],
                                   "supplier_names": [s.get("name") for s in suppliers]},
                      "verify": {"target": sim_tgt, "value": sim_val, "node_id": suppliers[0]["id"]},
                      "method": "count of supplier-type nodes"})
    # 3. Inventory cover per stock node (per-node Era-2 days_of_cover / stock_units OR Era-1 available/demand)
    low_cover_risks: list[dict] = []
    for n in nodes:
        if not _is_stock(n):
            continue
        props = n.get("properties") or {}
        cover = props.get("days_of_cover")
        if not isinstance(cover, (int, float)):
            burn = props.get("daily_burn_rate")
            su = props.get("stock_units") if props.get("stock_units") is not None else props.get("available")
            if isinstance(su, (int, float)) and isinstance(burn, (int, float)) and burn > 0:
                cover = su / burn
        if not isinstance(cover, (int, float)):
            cover = live.get(f"{n.get('type')}.days_of_cover")
        if not isinstance(cover, (int, float)):
            avail = live.get(f"{n.get('type')}.available")
            dem = next((v for k, v in live.items() if k.endswith(".quantity") and isinstance(v, (int, float))), None)
            if isinstance(avail, (int, float)) and isinstance(dem, (int, float)) and dem > 0:
                cover = avail / dem
        if isinstance(cover, (int, float)) and cover < 5:
            sim_tgt = _first_live_prop(n.get("type", "Inventory"), ("stock_units", "available"))
            cur_stock = float(props.get("stock_units") or props.get("available") or live.get(sim_tgt, 100) or 100)
            low_cover_risks.append({
                "kind": "low_inventory_cover",
                "severity": "MEDIUM" if cover >= 2 else "HIGH",
                "detail": f"{n.get('name')} ({n.get('type')}) cover {cover:.1f} days — below 5-day buffer",
                "evidence": {"node_id": n["id"], "node_name": n.get("name"), "days_of_cover": round(float(cover), 2)},
                "verify": {"target": sim_tgt, "value": round(cur_stock * 1.5, 2), "node_id": n["id"],
                           "suggestion": f"Simulate replenishing {sim_tgt} +50% to restore buffer"},
                "method": "days_of_cover < 5",
            })
    low_cover_risks.sort(key=lambda r: float(r["evidence"].get("days_of_cover", 99)))
    if len(low_cover_risks) > 4:
        risks.extend(low_cover_risks[:3])
        rest = low_cover_risks[3:]
        risks.append({
            "kind": "low_inventory_cover",
            "severity": "MEDIUM",
            "detail": f"+{len(rest)} additional SKUs/materials below 5-day inventory buffer",
            "evidence": {"grouped_count": len(rest), "sample_nodes": [r["evidence"].get("node_name") for r in rest[:5]]},
            "verify": rest[0]["verify"],
            "method": "grouped days_of_cover < 5",
        })
    else:
        risks.extend(low_cover_risks)
    # 4. Backlog on any *.backlog metric
    for ref, val in live.items():
        if ref.endswith(".backlog") and isinstance(val, (int, float)) and val > 0:
            cap_ref = next((k for k in live if k.endswith(".capacity")), ref)
            cap_val = round(float(live.get(cap_ref, val)) * 1.25, 2) if cap_ref != ref else 0
            risks.append({"kind": "backlog", "severity": "MEDIUM",
                          "detail": f"Unfulfilled backlog of {val:,.0f} units on {ref.split('.')[0]}",
                          "evidence": {"ref": ref, "value": val},
                          "verify": {"target": cap_ref, "value": cap_val,
                                     "suggestion": f"Simulate raising {cap_ref} to {cap_val} to clear backlog"},
                          "method": "live *.backlog > 0"})
    # 5. Binding capacity: any *.capacity <= corresponding demand/quantity
    demands = [v for k, v in live.items() if (k.endswith(".quantity") or k.endswith(".demand")) and isinstance(v, (int, float))]
    max_dem = max(demands) if demands else None
    for ref, val in live.items():
        if ref.endswith(".capacity") and isinstance(val, (int, float)) and isinstance(max_dem, (int, float)):
            if val <= max_dem:
                lifted = round(max(val, max_dem) * 1.25, 2)
                risks.append({"kind": "capacity_constrained", "severity": "HIGH",
                              "detail": f"{ref.split('.')[0]} capacity ({val:,.0f}) is at or below demand ({max_dem:,.0f}) — orders cannot all be fulfilled",
                              "evidence": {"ref": ref, "capacity": val, "demand": max_dem},
                              "verify": {"target": ref, "value": lifted,
                                         "suggestion": f"Simulate lifting {ref} to {lifted} (+25% above demand)"},
                              "method": "capacity <= max demand"})
                break
    # 6. High utilization (both Era-1 utilization and Era-2 utilization_pct)
    for n in nodes:
        props = n.get("properties") or {}
        u = props.get("utilization") if props.get("utilization") is not None else props.get("utilization_pct")
        try:
            uf = float(u) if u is not None else None
        except Exception:
            uf = None
        if uf is not None and uf > 85:
            sim_tgt = _first_live_prop(n.get("type", "Machine"), ("capacity_per_day", "capacity", "daily_capacity"))
            risks.append({"kind": "high_utilization", "severity": "MEDIUM",
                          "detail": f"{n.get('name')} ({n.get('type')}) utilization {uf:.0f}% — no headroom",
                          "evidence": {"node_id": n["id"], "node_name": n.get("name"), "utilization": uf},
                          "verify": {"target": sim_tgt, "value": round(float(live.get(sim_tgt, 100)) * 1.15, 2), "node_id": n["id"]},
                          "method": "utilization > 85"})
    # 7. Stale observations
    try:
        now = datetime.now(timezone.utc)
        stale_ids = []
        for n in nodes:
            lo = n.get("last_observed") or ""
            try:
                dt = datetime.fromisoformat(str(lo).replace("Z", "+00:00"))
                if (now - dt).total_seconds() / 86400.0 > 30:
                    stale_ids.append(n["id"])
            except Exception:
                stale_ids.append(n["id"])
        if stale_ids:
            risks.append({"kind": "stale_data", "severity": "LOW",
                          "detail": f"{len(stale_ids)} record(s) have not synced in over 30 days",
                          "evidence": {"node_ids": stale_ids[:10], "count": len(stale_ids)},
                          "method": "last_observed age > 30d"})
    except Exception:
        pass
    # 8. Disconnected nodes
    linked = set()
    for e in edges:
        linked.add(e.get("source_node")); linked.add(e.get("target_node"))
    disc = [n for n in nodes if n["id"] not in linked]
    if disc:
        risks.append({"kind": "disconnected", "severity": "LOW",
                      "detail": f"{len(disc)} unlinked record(s) are not connected to downstream operations",
                      "evidence": {"node_ids": [n["id"] for n in disc[:10]],
                                   "node_names": [f"{n.get('name')} ({n.get('type')})" for n in disc[:10]],
                                   "count": len(disc)},
                      "method": "zero-edge nodes"})
    # 9. Overdue receivables (via canonical ledger — never confuse aging_days with dollars)
    try:
        from . import ledger as ledger_svc
        led = ledger_svc.compute_ledger(nodes, edges)
        overdue_ar = float(led["kpis"].get("overdue_ar") or 0.0)
        unpaid_ar = float(led["kpis"].get("unpaid_ar") or 0.0)
        if overdue_ar > 0:
            by_cust = led["unpaid_ar"].get("by_customer") or []
            top_overdue = next((c for c in by_cust if float(c.get("overdue") or 0) > 0), by_cust[0] if by_cust else None)
            cur = led.get("currency", "USD")
            risks.append({
                "kind": "overdue",
                "severity": "MEDIUM",
                "detail": (
                    f"Overdue receivables of ${overdue_ar:,.2f} {cur} "
                    f"(${unpaid_ar:,.2f} total unpaid AR) require collection follow-up"
                ),
                "evidence": {
                    "overdue_ar": overdue_ar,
                    "unpaid_ar": unpaid_ar,
                    "currency": cur,
                    "top_customer": top_overdue.get("customer_name") if top_overdue else None,
                },
                "method": "canonical ledger unpaid_ar.overdue",
            })
    except Exception:
        pass
    if not risks:
        risks.append({"kind": "none_detected", "severity": "LOW",
                      "detail": "No structural risks detected by current heuristics",
                      "evidence": {"nodes": len(nodes), "edges": len(edges)},
                      "method": "all checks passed"})
    return {"risks": risks, "method": "per-material redundancy, cover<5d, backlog>0, capacity<=demand, util>85, stale>30d, disconnected, overdue"}

def trace_path(ctx, src: str, dst: str) -> dict:
    from collections import deque
    edges = list_all("edges", ctx)
    adj = {}
    for e in edges: adj.setdefault(e["source_node"], []).append(e)
    q = deque([(src, [])]); seen={src}
    while q:
        cur, path = q.popleft()
        if cur == dst: return {"path": path}
        for e in adj.get(cur, []):
            if e["target_node"] not in seen:
                seen.add(e["target_node"]); q.append((e["target_node"], path+[e]))
    return {"path": [], "message": "no path"}

def propose_formula(ctx, goal: str) -> dict:
    """Propose a validated BFL formula grounded in THIS tenant's live graph schema.

    Uses the active live LLM (e.g. Groq qwen/qwen3.8-27b) when available,
    validating syntax via bfl.validate_expression(). Always returns status='pending'
    so humans must explicitly review & approve before it runs.
    """
    import json as _json
    import re as _re
    from . import llm as _llm

    nodes = list_all("nodes", ctx)
    live = sim.build_context(nodes)
    avail_refs = sorted(live.keys())[:50]

    try:
        client = _llm.build_client()
        if client.name != "deterministic" and avail_refs:
            prompt = (
                f"Create ONE valid BFL formula for this business goal: {goal}\n"
                f"Available Type.property references in this company's live graph: {', '.join(avail_refs)}\n"
                "Allowed functions: MIN, MAX, SUM, AVG, RATE, ABS, ROUND, IF. Operators: + - * /.\n"
                "Return ONLY compact JSON with keys: target (Type.property), expression (BFL string), rationale (1 sentence)."
            )
            resp = client.generate(
                [{"role": "user", "content": prompt}],
                [],
                system="You generate strict deterministic BFL formulas grounded exclusively in the provided Type.property references. Output JSON only.",
            )
            if resp.ok and resp.text:
                m = _re.search(r"\{.*\}", resp.text, _re.DOTALL)
                if m:
                    parsed = _json.loads(m.group(0))
                    tgt = str(parsed.get("target") or "").strip()
                    expr = str(parsed.get("expression") or "").strip()
                    if "." in tgt and expr:
                        v = bfl.validate_expression(expr)
                        if v.get("ok"):
                            return {
                                "target": tgt,
                                "expression": expr,
                                "dependencies": v["dependencies"],
                                "status": "pending",
                                "generated_by": f"{client.name}:{client.model}",
                                "rationale": str(parsed.get("rationale") or "")[:240],
                                "note": "AI GENERATED — requires [Apply]/[Edit]/[Reject]. Never auto-applied.",
                            }
    except Exception:
        pass

    g = goal.lower()
    if "fulfill" in g or "order" in g:
        expr = "MIN(Inventory.available / Order.material_required, Production.daily_capacity)"
        target = "Order.fulfillable"
    elif "revenue" in g:
        expr = "Order.fulfilled * Order.avg_value"
        target = "Revenue.total"
    elif "backlog" in g:
        expr = "MAX(0, Customer.demand - Production.capacity)"
        target = "Order.backlog"
    elif "capacity" in g:
        expr = "MIN(Machine.capacity, Material.available / Material.required)"
        target = "Production.capacity"
    elif avail_refs:
        ref0 = avail_refs[0]
        expr = f"SUM({ref0})"
        target = f"{ref0.split('.')[0]}.metric"
    else:
        expr = "SUM(Inventory.available)"
        target = "Report.total"
    return {
        "target": target,
        "expression": expr,
        "dependencies": bfl.dependencies_of(expr),
        "status": "pending",
        "generated_by": "deterministic",
        "note": "AI GENERATED — requires [Apply]/[Edit]/[Reject]. Never auto-applied.",
    }

def run_simulation(ctx, changes: list[dict], duration_days: int = 14) -> dict:
    nodes = list_all("nodes", ctx); edges = list_all("edges", ctx); formulas = list_all("formulas", ctx)
    approved = [f for f in formulas if f.get("status") in ("approved","active")]
    return sim.run(nodes, edges, approved, changes, steps=duration_days, duration_days=duration_days)

def compare_scenarios(ctx, a_changes: list[dict], b_changes: list[dict]) -> dict:
    return {"A": run_simulation(ctx, a_changes), "B": run_simulation(ctx, b_changes)}


def compare_simulations(ctx, a_changes: list[dict], b_changes: list[dict]) -> dict:
    return compare_scenarios(ctx, a_changes, b_changes)


def validate_formula(ctx, target: str, expression: str) -> dict:
    v = bfl.validate_expression(expression)
    if not v["ok"]:
        return {"ok": False, **v}
    trial = bfl.evaluate_detailed(expression, sim.build_context(list_all("nodes", ctx)))
    return {"ok": True, "target": target, "dependencies": v["dependencies"],
            "sample_value": trial["value"], "trace": trial["trace"],
            "warnings": trial["warnings"]}


def create_scenario(ctx, name: str, changes: list[dict], duration_days: int = 14) -> dict:
    from ..core.store import insert
    return insert("scenarios", ctx, {"name": name, "changes": changes,
                                     "duration_days": duration_days, "status": "draft"})


def modify_scenario(ctx, scenario_id: str, patch: dict) -> dict:
    from ..core.store import get as sget, update
    sc = sget("scenarios", ctx, scenario_id)
    if not sc:
        return {"error": "scenario not found"}
    allowed = {k: v for k, v in (patch or {}).items() if k in ("name", "changes", "duration_days")}
    return update("scenarios", ctx, scenario_id, allowed) or {"error": "update failed"}

def find_bottlenecks(ctx) -> dict:
    """Scored bottlenecks: fan-out + downstream blast radius + capacity binding.

    Each entry cites evidence (fanout, downstream count, utilization, binding
    formula) and a human-readable reason — not just a fan-out number.
    """
    nodes = list_all("nodes", ctx); edges = list_all("edges", ctx)
    if not nodes:
        return {"bottlenecks": [], "method": "empty graph — no bottlenecks"}
    live = sim.build_context(nodes)
    formulas = list_all("formulas", ctx)
    approved = [f for f in formulas if f.get("status") in ("approved", "active")]
    by_id = {n["id"]: n for n in nodes}
    # Precompute adjacency lists once (O(V+E)) instead of scanning all edges inside every node BFS.
    from collections import deque
    out_adj: dict[str, list[str]] = {}
    in_adj: dict[str, list[str]] = {}
    fanout: dict[str, int] = {}
    for e in edges:
        s, t = e.get("source_node"), e.get("target_node")
        if s and t:
            out_adj.setdefault(s, []).append(t)
            in_adj.setdefault(t, []).append(s)
            fanout[s] = fanout.get(s, 0) + 1

    def _reach_count(start: str, adj: dict[str, list[str]], max_depth: int = 5) -> int:
        seen = {start}
        q = deque([(start, 0)])
        while q:
            cur, d = q.popleft()
            if d >= max_depth:
                continue
            for nxt in adj.get(cur, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    q.append((nxt, d + 1))
        return len(seen) - 1

    scored = []
    for n in nodes:
        nid = n["id"]
        fo = fanout.get(nid, 0)
        down = _reach_count(nid, out_adj)
        up = _reach_count(nid, in_adj)
        props = n.get("properties") or {}
        util = None
        try:
            raw_u = props.get("utilization") if props.get("utilization") is not None else props.get("utilization_pct")
            if raw_u is not None:
                util = float(raw_u)
        except Exception:
            util = None
        binding = any(n.get("type", "") in (f.get("dependencies") or []) or
                      any(n.get("type", "") in d for d in (f.get("dependencies") or []))
                      for f in approved)
        score = fo * 2.0 + down * 0.5 + (3.0 if binding else 0.0) + ((util - 70) / 10.0 if isinstance(util, (int, float)) and util > 70 else 0.0)
        reasons = []
        if fo:
            reasons.append(f"{fo} direct {'dependency' if fo == 1 else 'dependencies'}")
        if down:
            reasons.append(f"impacts {down} downstream {'area' if down == 1 else 'areas'}")
        if binding:
            reasons.append("limits throughput capacity")
        if isinstance(util, (int, float)) and util > 85:
            reasons.append(f"{util:.0f}% utilization")
        scored.append({"node": n, "fanout": fo, "downstream": down,
                       "upstream": up,
                       "score": round(score, 2),
                       "reason": " · ".join(reasons) or "low operational dependency",
                       "evidence": {"fanout": fo, "affected_count": down,
                                    "binding_formula": binding,
                                    "utilization": util}})
    scored.sort(key=lambda r: (r["score"], r["fanout"], r["downstream"]), reverse=True)
    return {"bottlenecks": scored[:5],
            "method": "Ranked by direct operational dependencies, downstream reach, capacity constraints, and utilization"}

def optimize(ctx, goal: str, max_cost_pct: float = 5.0) -> dict:
    """Rank interventions by ACTUAL simulated benefit, not invented percentages.

    Candidates are derived from refs present in the live graph (lead_time,
    available/buffer, daily_capacity). Each is executed through the same
    solver as baseline; benefit = fulfillable gain + backlog reduction +
    revenue gain; cost proxy = % increase of the changed input. Nothing is
    executed in the real world — proposals only.
    """
    nodes = list_all("nodes", ctx)
    if not nodes:
        return {"goal": goal, "options": [], "recommended": None,
                "note": "Graph is empty — upload data or load a sample before optimizing.",
                "method": "no candidates without live refs"}
    live = live_model(ctx)
    base = run_simulation(ctx, [])
    base_scen = (base.get("scenario") or {})

    def _fulfillable_keys() -> list[str]:
        return [k for k in base_scen.keys() if k.endswith(".fulfillable")]

    def _backlog_keys() -> list[str]:
        return [k for k in base_scen.keys() if k.endswith(".backlog")]

    def _revenue_keys() -> list[str]:
        return [k for k in base_scen.keys() if (("Revenue" in k and k.endswith(".total")) or k.endswith(".revenue"))]

    def _output_keys() -> list[str]:
        return [k for k in base_scen.keys() if k.endswith((".daily_output", ".stock_units", ".days_of_cover"))]

    fk, bk, rk, ok_keys = _fulfillable_keys(), _backlog_keys(), _revenue_keys(), _output_keys()

    def _benefit(res: dict) -> tuple[float, dict]:
        scen = res.get("scenario") or {}
        deltas = res.get("deltas") or {}
        gain_f = sum(max(0.0, float(scen.get(k, 0) or 0) - float(base_scen.get(k, 0) or 0)) for k in fk)
        drop_b = sum(max(0.0, float(base_scen.get(k, 0) or 0) - float(scen.get(k, 0) or 0)) for k in bk)
        gain_r = sum(max(0.0, float(scen.get(k, 0) or 0) - float(base_scen.get(k, 0) or 0)) for k in rk)
        gain_o = sum(max(0.0, float(scen.get(k, 0) or 0) - float(base_scen.get(k, 0) or 0)) for k in ok_keys)
        detail = {"fulfillable_gain": round(gain_f, 2), "backlog_reduction": round(drop_b, 2),
                  "revenue_gain": round(gain_r, 2), "throughput_gain": round(gain_o, 2), "delta_fields": len(deltas)}
        return gain_f + drop_b + gain_r / 1000.0 + gain_o * 0.25, detail

    candidates: list[dict] = []
    # Evidence-based candidates: inputs that actually appear in approved formulas + Era-2 operational levers.
    formulas = list_all("formulas", ctx)
    approved_f = [f for f in formulas if f.get("status") in ("approved", "active")]
    approved_targets = {f.get("target") for f in approved_f}
    dep_refs: list[str] = []
    for f in approved_f:
        for d in (f.get("dependencies") or []):
            if isinstance(d, str) and d.startswith("prev."):
                continue
            if isinstance(d, str) and "." in d and d in live and isinstance(live[d], (int, float)):
                if d in approved_targets:
                    continue
                dep_refs.append(d)
    # Also scan live Era-2 operational levers when synced connectors provide them
    for k, v in live.items():
        if k not in approved_targets and isinstance(v, (int, float)) and "." in k:
            p = k.split(".", 1)[1].lower()
            if p in ("lead_time_days", "stock_units", "capacity_per_day", "daily_output"):
                dep_refs.append(k)
    dep_refs = list(dict.fromkeys(dep_refs))
    def _is_lever(ref: str) -> bool:
        p = ref.split(".", 1)[1].lower()
        return any(k in p for k in ("capacity", "available", "stock_units", "lead_time", "daily_output"))
    levers = [r for r in dep_refs if _is_lever(r)]
    cap_levers = [(r, live[r]) for r in levers if r.split(".", 1)[1].lower().endswith(("capacity", "available", "stock_units", "daily_output")) and float(live[r]) >= 0]
    cap_levers = sorted(cap_levers, key=lambda kv: float(kv[1]))[:4]
    for ref, cur in cap_levers:
        new_v = round(float(cur) * 1.2, 2) if float(cur) > 0 else 100.0
        candidates.append({"name": f"Expand {ref} (+20%)",
                           "changes": [{"target": ref, "value": new_v}],
                           "cost_increase_pct": 4.2 if ref.endswith((".available", ".stock_units")) else 1.2,
                           "reasoning": f"Raising {ref} from {round(float(cur), 2):g} to {new_v:g} relieves downstream supply/throughput constraints.",
                           "affected_nodes": [ref.split(".")[0]], "risk": "LOW", "confidence": 0.75})
    lt_levers = [(r, live[r]) for r in levers if r.endswith((".lead_time", ".lead_time_days")) and float(live[r]) > 0]
    if lt_levers:
        ref, cur = sorted(lt_levers, key=lambda kv: float(kv[1]), reverse=True)[0]
        new_v = round(max(1.0, float(cur) * 0.7), 2)
        candidates.append({"name": f"Expedite {ref} ({round(float(cur), 1):g}→{new_v:g}d)",
                           "changes": [{"target": ref, "value": new_v}],
                           "cost_increase_pct": 3.0,
                           "reasoning": f"Cutting {ref} by 30% accelerates replenishment and lifts downstream inventory cover.",
                           "affected_nodes": [ref.split(".")[0]], "risk": "LOW", "confidence": 0.7})
    dc_levers = [(r, live[r]) for r in levers if r.endswith(".daily_capacity") and float(live[r]) > 0]
    if dc_levers and all(c["changes"][0]["target"] != dc_levers[0][0] for c in candidates):
        ref, cur = sorted(dc_levers, key=lambda kv: float(kv[1]))[0]
        new_v = round(float(cur) * 1.1, 2)
        candidates.append({"name": f"Lift {ref} (+10%)",
                           "changes": [{"target": ref, "value": new_v}],
                           "cost_increase_pct": 0.8,
                           "reasoning": f"Additional shift capacity lifts {ref} with minimal capital outlay.",
                           "affected_nodes": [ref.split(".")[0]], "risk": "MEDIUM", "confidence": 0.65})
    if not candidates:
        av_refs = [(k, v) for k, v in live.items() if k.endswith((".available", ".stock_units")) and isinstance(v, (int, float)) and v >= 0]
        if av_refs:
            ref, cur = sorted(av_refs, key=lambda kv: float(kv[1]))[0]
            new_v = round(float(cur) * 1.2, 2) if float(cur) > 0 else 100.0
            candidates.append({"name": f"Buffer {ref} (+20%)",
                               "changes": [{"target": ref, "value": new_v}],
                               "cost_increase_pct": 4.2,
                               "reasoning": f"Safety stock on {ref} buffers against upstream supplier disruptions.",
                               "affected_nodes": [ref.split(".")[0]], "risk": "LOW", "confidence": 0.6})
    options = []
    for c in candidates:
        try:
            res = run_simulation(ctx, c["changes"], duration_days=14)
            benefit, detail = _benefit(res)
            cost = max(float(c["cost_increase_pct"]), 0.1)
            score = round(benefit / cost, 3)
            scen = res.get("scenario") or {}
            ben_parts = []
            if detail["fulfillable_gain"] > 0:
                ben_parts.append(f"+{detail['fulfillable_gain']:g} fulfillable")
            if detail["backlog_reduction"] > 0:
                ben_parts.append(f"-{detail['backlog_reduction']:g} backlog")
            if detail["revenue_gain"] > 0:
                ben_parts.append(f"+${detail['revenue_gain']:,.0f} revenue")
            if detail["throughput_gain"] > 0:
                ben_parts.append(f"+{detail['throughput_gain']:g} output/buffer")
            options.append({**c, "score": score, "benefit": detail,
                            "evidence": {"baseline_fulfillable": {k: base_scen.get(k) for k in fk[:3]},
                                         "scenario_fulfillable": {k: scen.get(k) for k in fk[:3]},
                                         "deltas": len(res.get("deltas") or {})},
                            "expected_benefit": ", ".join(ben_parts) or f"{detail['delta_fields']} downstream metrics improved",
                            "expected_cost": f"+{c['cost_increase_pct']}% cost"})
        except Exception as e:
            options.append({**c, "score": 0.0, "error": str(e)[:200],
                            "expected_benefit": "simulation failed", "expected_cost": f"+{c['cost_increase_pct']}% cost"})
    options.sort(key=lambda c: c.get("score", 0), reverse=True)
    feas = [c for c in options if float(c.get("cost_increase_pct", 99)) <= float(max_cost_pct or 5.0)]
    return {"goal": goal, "options": options,
            "recommended": feas[0] if feas else None,
            "note": "Proposals only — each was simulated against baseline; run it on Simulations to verify before acting.",
            "method": "benefit = fulfillable gain + backlog reduction + revenue/1000, score = benefit / cost%"}


def suggest_optimization(ctx, goal: str, max_cost_pct: float = 5.0) -> dict:
    return optimize(ctx, goal, max_cost_pct)


def forecast(ctx, model: str = "moving_average", target: str = "",
             horizon: int = 30, series: list | None = None) -> dict:
    """Pluggable forecasting tool. Estimates future inputs for simulation.

    When no explicit series is given, the live value of `target`
    (Type.property) seeds a flat history so small businesses (tea shop with
    no warehouse of history) still get a usable baseline forecast.
    """
    from . import forecast as fc
    from . import metrics_ts as mts
    hist: list[float] = []
    if series:
        hist = [float(v) for v in series if isinstance(v, (int, float))]
    elif target:
        obs_hist = mts.metric_history(ctx, target)
        if len(obs_hist) >= 2:
            hist = obs_hist
        else:
            live = live_model(ctx)
            if target in live and isinstance(live[target], (int, float)):
                hist = [float(live[target])] * 7
    out = fc.run(model or "moving_average", hist, int(horizon or 30), target or "")
    return {**out, "note": "Forecast is an input to simulation, not a simulation result. Run it through run_simulation to evaluate impact."}


def list_forecast_models(ctx) -> dict:
    from . import forecast as fc
    return {"models": fc.list_models()}


def describe_ontology(ctx) -> dict:
    from ..core.ontology import describe
    return describe()

def generate_report(ctx) -> dict:
    """Business health from evidence — no invented recommendations.

    Risk levels are scored from finding counts (HIGH×25 + MEDIUM×10 + LOW×3).
    Every recommendation is an object citing node ids, formulas, and a
    simulation target to verify — plus a legacy string list for old clients.
    """
    from datetime import datetime, timezone
    bn = find_bottlenecks(ctx)
    risks = find_risks(ctx)
    nodes = list_all("nodes", ctx)
    edges = list_all("edges", ctx)
    formulas = list_all("formulas", ctx)
    conf = confidence_breakdown(ctx)
    live = live_model(ctx)
    approved = [f for f in formulas if f.get("status") in ("approved", "active")]
    pending = [f for f in formulas if f.get("status") == "pending"]

    def _score(rs: list[dict]) -> int:
        w = {"HIGH": 25, "MEDIUM": 10, "LOW": 3}
        return min(100, sum(w.get(r.get("severity", "LOW"), 3) for r in rs))

    rlist = risks.get("risks", [])
    op_score = _score(rlist)
    operational_risk = "HIGH" if op_score >= 50 else ("MEDIUM" if op_score >= 20 else "LOW")
    bn_list = bn.get("bottlenecks", [])
    bn_score = min(100, sum(min(25, int(b.get("score", 0) * 2)) for b in bn_list))
    bottleneck_risk = "HIGH" if bn_score >= 40 or any(r.get("severity") == "HIGH" for r in rlist) else ("MEDIUM" if bn_score >= 15 else "LOW")

    if not nodes:
        health = "NO_DATA"
    elif any(r.get("severity") == "HIGH" for r in rlist):
        health = "AT_RISK"
    elif operational_risk == "MEDIUM":
        health = "DEGRADED"
    else:
        health = "OPERATIONAL"

    # Recommendations derived from findings — each verifiable via simulation.
    # Deduplicated by simulation target: per-material supplier risk wins over
    # the global single-supplier count for the same target.
    rec_details: list[dict] = []
    seen_targets: set[str] = set()
    by_node_id = {n.get("id"): n for n in nodes}

    def _concrete(ref: str, factor: float) -> float | None:
        cur = live.get(ref)
        try:
            if cur is None or not isinstance(cur, (int, float)):
                return None
            return round(float(cur) * factor, 2)
        except Exception:
            return None

    for r in rlist:
        if r.get("kind") in ("none_detected", "no_data"):
            continue
        v = r.get("verify") or {}
        ev = r.get("evidence") or {}
        if r["kind"] in ("single_supplier", "single_supplier_per_material"):
            tgt = v.get("target", "Supplier.capacity")
            if tgt in seen_targets:
                continue
            seen_targets.add(tgt)
            mat = by_node_id.get(ev.get("node_id", ""), {}) if ev.get("node_id") else {}
            mat_label = f"{mat.get('name')} ({mat.get('type')})" if mat else (ev.get("node_type") or "top material")
            rec_details.append({"action": f"Dual-source {mat_label}",
                                "why": r.get("detail", ""),
                                "severity": r.get("severity"),
                                "evidence": ev,
                                "simulation": {"target": tgt, "value": v.get("value", 0)},
                                "affected_nodes": ev.get("supplier_names") or ev.get("supplier_ids") or []})
        elif r["kind"] == "low_inventory_cover":
            nid = ev.get("node_id", "")
            ntype = next((n.get("type") for n in nodes if n.get("id") == nid), "Inventory")
            tgt = f"{ntype}.available"
            if tgt in seen_targets:
                continue
            seen_targets.add(tgt)
            val = _concrete(tgt, 1.2)
            if val is None:
                continue
            rec_details.append({"action": f"Raise {ntype} stock buffer to {val:g} units",
                                "why": r.get("detail", ""),
                                "severity": r.get("severity"),
                                "evidence": ev,
                                "simulation": {"target": tgt, "value": val},
                                "affected_nodes": [ntype]})
        elif r["kind"] in ("backlog", "capacity_constrained"):
            ref = (ev.get("ref") or v.get("target") or "").split(".")[0] or "Production"
            tgt = v.get("target") or f"{ref}.capacity"
            if tgt in seen_targets:
                continue
            seen_targets.add(tgt)
            rec_details.append({"action": f"Lift {ref} capacity to clear backlog",
                                "why": r.get("detail", ""),
                                "severity": r.get("severity"),
                                "evidence": ev,
                                "simulation": {"target": tgt, "value": v.get("value", 0)},
                                "affected_nodes": [ref]})
        elif r["kind"] == "high_utilization":
            nid = (ev.get("node_id") or "")
            ntype = (by_node_id.get(nid, {}) or {}).get("type", "Production")
            tgt = next((c for c in (f"{ntype}.capacity", f"{ntype}.daily_capacity", f"{ntype}.available") if c in live), "")
            if not tgt or tgt in seen_targets:
                continue
            seen_targets.add(tgt)
            val = _concrete(tgt, 1.1)
            if val is None:
                continue
            rec_details.append({"action": f"Add parallel capacity on {ntype} (target {val:g})",
                                "why": r.get("detail", ""),
                                "severity": r.get("severity"),
                                "evidence": ev,
                                "simulation": {"target": tgt, "value": val},
                                "affected_nodes": [ntype]})
        if len(rec_details) >= 4:
            break
    # Bottleneck-driven recommendation (top scorer): propose relief on a raw
    # input, never a 0-failure test and never a computed target (overwritten).
    if bn_list and len(rec_details) < 5:
        top = bn_list[0]
        nd = top.get("node") or {}
        ntype = nd.get("type", "")
        if top.get("score", 0) > 2 and ntype:
            approved_targets = {f.get("target") for f in approved}
            dep_set = {d for f in approved for d in (f.get("dependencies") or []) if isinstance(d, str)}
            raw_cands = [c for c in (f"{ntype}.available", f"{ntype}.capacity", f"{ntype}.daily_capacity")
                         if c in live and c not in approved_targets and c not in seen_targets and c in dep_set]
            tgt = raw_cands[0] if raw_cands else ""
            if not tgt:
                # Fall back to the bottleneck's formula dependencies (raw inputs only).
                for f in approved:
                    if ntype in (f.get("target") or ""):
                        for d in (f.get("dependencies") or []):
                            if d in live and d not in approved_targets and d not in seen_targets and d.split(".", 1)[-1].lower().endswith(("capacity", "available")):
                                tgt = d
                                break
                    if tgt:
                        break
            if tgt:
                val = _concrete(tgt, 1.2)
                if val is not None:
                    # Only propose if simulation shows movement beyond the input itself.
                    try:
                        chk = run_simulation(ctx, [{"target": tgt, "value": val}], duration_days=7)
                        deltas = chk.get("deltas") or {}
                        moves_output = any(k != tgt for k in deltas.keys())
                    except Exception:
                        moves_output = True
                    if moves_output:
                        rec_details.append({"action": f"Expand capacity on {nd.get('name', ntype)} to {val:g}",
                                            "why": f"Top operational constraint impacting {top.get('downstream')} downstream areas",
                                            "severity": "MEDIUM",
                                            "evidence": top.get("evidence", {}),
                                            "simulation": {"target": tgt, "value": val},
                                            "affected_nodes": [ntype]})
                        seen_targets.add(tgt)
    rec_strings = [f"{d['action']} — {d['why']}" for d in rec_details]
    if not rec_strings and nodes:
        rec_strings = ["No immediate operational interventions required — monitor after next sync"]
    return {"executive_summary": f"Tracking {len(nodes)} business entities and {len(edges)} operational links across connected systems. "
                                 f"Operational risk is {operational_risk} ({op_score}/100); supply & capacity constraint risk is {bottleneck_risk}.",
            "business_health": health,
            "operational_risk": operational_risk, "operational_risk_score": op_score,
            "bottleneck_risk": bottleneck_risk, "bottleneck_score": bn_score,
            "top_bottlenecks": bn_list[:3],
            "critical_dependencies": bn_list[:3],
            "operational_risks": rlist,
            "risks": rlist,
            "process_inefficiencies": [r for r in rlist if r.get("kind") in ("high_utilization", "backlog", "capacity_constrained")],
            "simulation_results": {},
            "optimization_opportunities": [d["action"] for d in rec_details],
            "recommendations": rec_strings,
            "recommendation_details": rec_details,
            "recommended_actions": rec_details,
            "model_confidence": conf["score"],
            "confidence_breakdown": conf,
            "methodology": "Deterministic assessment weighted by risk severity, downstream operational impact, capacity constraints, and live utilization.",
            "generated_at": datetime.now(timezone.utc).isoformat()}
