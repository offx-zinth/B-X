"""Simulation Engine: operates on COPY of graph state. Never mutates live.

Model: LIVE GRAPH -> SNAPSHOT -> SIMULATION STATE.
Each run records: base_graph_version, scenario_changes, temporary formula
overrides, simulation_parameters, per-day time-series, baseline comparison.

Supports both Era-1 singleton properties (capacity, available, lead_time,
utilization) and Era-2 multi-instance connector properties (lead_time_days,
stock_units, utilization_pct, capacity_per_day, daily_output, aging_days),
plus edge-driven causal propagation when explicit BFL formulas do not cover
every downstream synced entity.
"""
from __future__ import annotations

from collections import deque
import copy
from . import formula_engine as bfl

DAMPING = 0.6
EPSILON = 1e-6

# Canonical Era-2 <-> Era-1 aliases so synced entities work with all formulas
PROP_ALIASES: dict[str, str] = {
    "lead_time_days": "lead_time",
    "lead_time": "lead_time_days",
    "stock_units": "available",
    "available": "stock_units",
    "utilization_pct": "utilization",
    "utilization": "utilization_pct",
    "capacity_per_day": "capacity",
    "daily_output": "capacity",
    "aging_days": "overdue",
}

# Additive metrics sum across multiple entities of the same Type; others average
_ADDITIVE_PROPS = {
    "capacity", "capacity_per_day", "daily_capacity", "daily_output",
    "available", "stock_units", "quantity", "demand", "revenue", "amount",
    "total_spent", "annual_revenue", "balance", "orders_count",
    "daily_burn_rate", "reorder_point", "reorder_level", "downtime_hours",
    "outstanding", "overdue", "fulfilled", "fulfillable", "backlog",
}


def _r4(v: float) -> float:
    return round(float(v), 4)


def build_context(nodes: list[dict]) -> dict[str, float]:
    buckets: dict[tuple[str, str], list[float]] = {}
    for n in nodes or []:
        t = n.get("type")
        if not t:
            continue
        for k, v in (n.get("properties") or {}).items():
            if isinstance(v, bool):
                continue
            try:
                fv = float(v)
            except (ValueError, TypeError):
                continue
            buckets.setdefault((t, k), []).append(fv)

    ctx: dict[str, float] = {}
    for (t, k), vals in buckets.items():
        if len(vals) == 1:
            agg = vals[0]
        elif k.lower() in _ADDITIVE_PROPS:
            agg = sum(vals)
        else:
            agg = sum(vals) / len(vals)
        ctx[f"{t}.{k}"] = _r4(agg)

    # Populate canonical aliases only when the target key is not explicitly set
    alias_additions: dict[str, float] = {}
    for ref, val in ctx.items():
        if "." not in ref:
            continue
        t, p = ref.split(".", 1)
        alt = PROP_ALIASES.get(p)
        if alt and f"{t}.{alt}" not in ctx and f"{t}.{alt}" not in alias_additions:
            alias_additions[f"{t}.{alt}"] = val
    ctx.update(alias_additions)
    return ctx


def _apply_changes(sim_nodes: list[dict], changes: list[dict]) -> list[tuple[dict, str, float, float]]:
    """Apply scenario shocks to sim_nodes copy. Returns [(node, prop, old_val, new_val)]."""
    applied: list[tuple[dict, str, float, float]] = []
    for ch in changes or []:
        tgt = (ch or {}).get("target", "")
        if "." not in tgt:
            continue
        try:
            val = float(ch["value"])
        except (ValueError, TypeError, KeyError):
            continue
        t, p = tgt.split(".", 1)
        target_node_id = ch.get("node_id")
        alt = PROP_ALIASES.get(p)
        for n in sim_nodes:
            if target_node_id and n.get("id") != target_node_id:
                continue
            if n.get("type") == t:
                props = n.setdefault("properties", {})
                old_raw = props.get(p)
                if old_raw is None and alt and alt in props:
                    old_raw = props.get(alt)
                try:
                    old_val = float(old_raw) if old_raw is not None else val
                except (ValueError, TypeError):
                    old_val = val
                props[p] = val
                if alt and alt in props:
                    props[alt] = val
                applied.append((n, p, old_val, val))
    return applied


def _order_and_split(formulas: list[dict]) -> tuple[list[dict], list[dict]]:
    formulas = [f for f in (formulas or []) if f.get("target")]
    for f in formulas:
        try:
            bfl.compile(f.get("expression", ""))
        except Exception:
            pass
    stock, flow = [], []
    for f in formulas:
        refs = set(bfl.dependencies_of(f.get("expression", "")))
        if f["target"] in refs or any(r.startswith("prev.") for r in refs):
            stock.append(f)
        else:
            flow.append(f)
    flow_targets = {f["target"] for f in flow}
    indeg = {t: 0 for t in flow_targets}
    adj: dict[str, list[str]] = {t: [] for t in flow_targets}
    for f in flow:
        for r in bfl.dependencies_of(f.get("expression", "")):
            if r in flow_targets and r != f["target"]:
                adj[r].append(f["target"])
                indeg[f["target"]] += 1
    q = deque([t for t, d in indeg.items() if d == 0])
    ordered: list[str] = []
    while q:
        cur = q.popleft()
        ordered.append(cur)
        for nxt in adj.get(cur, []):
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                q.append(nxt)
    by_target = {f["target"]: f for f in flow}
    ordered_flow = [by_target[t] for t in ordered if t in by_target]
    ordered_flow += [f for f in flow if f["target"] not in ordered]
    return ordered_flow, stock


def _evaluate_layer(formulas: list[dict], ctx: dict, sim_nodes: list[dict],
                      by_type: dict[str, list[dict]] | None = None) -> dict:
    detail: dict[str, dict] = {}
    for f in formulas:
        target = f["target"]
        ev = bfl.evaluate_detailed(f.get("expression", ""), ctx)
        v = _r4(float(ev["value"] if not ev["error"] else 0.0))
        ctx[target] = v
        if "." in target:
            t, p = target.split(".", 1)
            targets = (by_type.get(t) if by_type else None)
            if targets is None:
                targets = [n for n in sim_nodes if n.get("type") == t]
            for n in targets:
                n.setdefault("properties", {})[p] = v
        detail[target] = {"value": v, "trace": ev["trace"],
                          "warnings": ev["warnings"], "error": ev["error"]}
    return detail


def _solve_cycles(cyclic: list[dict], ctx: dict,
                  by_type: dict[str, list[dict]], max_iterations: int = 50,
                  tolerance: float = 1e-5) -> dict:
    detail: dict[str, dict] = {}
    for _ in range(max_iterations):
        max_delta = 0.0
        for f in cyclic:
            target = f["target"]
            ev = bfl.evaluate_detailed(f.get("expression", ""), ctx)
            v = float(ev["value"] if not ev["error"] else 0.0)
            old = float(ctx.get(target, 0.0))
            nv = DAMPING * v + (1.0 - DAMPING) * old
            max_delta = max(max_delta, abs(nv - old))
            ctx[target] = _r4(nv)
            if "." in target:
                t, p = target.split(".", 1)
                for n in by_type.get(t, []):
                    n.setdefault("properties", {})[p] = _r4(nv)
            detail[target] = {"value": _r4(nv), "trace": ev["trace"],
                              "warnings": ev["warnings"], "error": ev["error"]}
        if max_delta < tolerance:
            break
    return detail


def _step_day(scen_ctx: dict, flow: list[dict], stock: list[dict],
              sim_nodes: list[dict], prev_ctx: dict,
              by_type: dict[str, list[dict]] | None = None,
              cyclic: list[dict] | None = None) -> dict:
    detail = _evaluate_layer(flow, scen_ctx, sim_nodes, by_type)
    if cyclic:
        detail.update(_solve_cycles(cyclic, scen_ctx, by_type or {}))
    if stock:
        stock_ctx = dict(scen_ctx)
        for k, v in prev_ctx.items():
            stock_ctx[f"prev.{k}"] = v
        detail.update(_evaluate_layer(stock, stock_ctx, sim_nodes, by_type))
        for f in stock:
            target = f["target"]
            if target in stock_ctx:
                scen_ctx[target] = stock_ctx[target]
    return detail


def _compute_edge_effects(
    nodes: list[dict],
    edges: list[dict],
    applied: list[tuple[dict, str, float, float]],
    formula_targets: set[str],
    base_ctx: dict[str, float],
) -> dict[str, tuple[float, int]]:
    """Compute causal downstream propagation over graph edges for metrics not
    already controlled by explicit BFL formulas.

    Returns {Type.prop: (target_multiplier, delay_days)}.
    """
    if not applied or not edges:
        return {}
    by_id = {n.get("id"): n for n in nodes if n.get("id")}
    adj: dict[str, list[str]] = {}
    for e in edges:
        s, t = e.get("source_node"), e.get("target_node")
        if s and t:
            adj.setdefault(s, []).append(t)

    # Determine shock factor per shocked node (<1.0 = contraction, >1.0 = expansion)
    node_shock: dict[str, float] = {}
    for node, prop, old_val, new_val in applied:
        nid = node.get("id")
        if not nid or old_val == new_val:
            continue
        pl = prop.lower()
        if "lead_time" in pl or "downtime" in pl or "defect" in pl or "aging" in pl:
            # Higher lead time / downtime reduces downstream throughput proportionally
            if old_val > 0 and new_val > old_val:
                ratio = max(0.15, old_val / new_val)
            elif new_val < old_val and new_val >= 0 and old_val > 0:
                ratio = min(1.5, 1.0 + (old_val - new_val) / max(old_val, 1.0) * 0.5)
            else:
                continue
        else:
            if old_val > 0:
                ratio = max(0.0, min(2.5, new_val / old_val))
            elif new_val == 0:
                ratio = 0.0
            else:
                ratio = 1.2
        if abs(ratio - 1.0) > 1e-4:
            cur = node_shock.get(nid, 1.0)
            node_shock[nid] = min(cur, ratio) if ratio < 1.0 else max(cur, ratio)

    if not node_shock:
        return {}

    # BFS up to 4 hops downstream, attenuating slightly each hop so distant ripple is realistic
    downstream_props = (
        "stock_units", "available", "days_of_cover", "daily_output",
        "capacity_per_day", "capacity", "revenue", "amount", "quantity",
    )
    effects: dict[str, tuple[float, int]] = {}
    for start_id, start_ratio in node_shock.items():
        q = deque([(start_id, 0)])
        seen = {start_id}
        while q:
            cur_id, hop = q.popleft()
            if hop >= 4:
                continue
            for nxt_id in adj.get(cur_id, []):
                if nxt_id in seen:
                    continue
                seen.add(nxt_id)
                nxt = by_id.get(nxt_id)
                if not nxt:
                    continue
                nhop = hop + 1
                # Damped propagation: hop1=0.85, hop2=0.70, hop3=0.55, hop4=0.40
                atten = max(0.35, 1.0 - 0.15 * nhop)
                eff_mult = 1.0 + (start_ratio - 1.0) * atten
                ntype = nxt.get("type", "")
                nprops = nxt.get("properties") or {}
                for p in downstream_props:
                    if p not in nprops:
                        continue
                    ref = f"{ntype}.{p}"
                    if ref in formula_targets or ref not in base_ctx:
                        continue
                    prev_eff = effects.get(ref)
                    if prev_eff is None or abs(eff_mult - 1.0) > abs(prev_eff[0] - 1.0):
                        effects[ref] = (eff_mult, nhop)
                q.append((nxt_id, nhop))
    return effects


def _compare(baseline: dict, scenario: dict) -> dict:
    """Baseline vs simulation with clean rounded absolute / percentage change."""
    deltas: dict[str, dict] = {}
    for k, v in scenario.items():
        b = baseline.get(k)
        if isinstance(v, (int, float)) and isinstance(b, (int, float)) and abs(v - b) > EPSILON:
            abs_chg = _r4(v - b)
            pct = ((v - b) / abs(b) * 100.0) if abs(b) > EPSILON else (100.0 if v != 0 else 0.0)
            deltas[k] = {
                "before": _r4(b),
                "after": _r4(v),
                "absolute_change": abs_chg,
                "percentage_change": round(pct, 2),
            }
    return deltas


def run(nodes: list[dict], edges: list[dict], formulas: list[dict],
        changes: list[dict], steps: int = 1, duration_days: int = 14,
        base_graph_version: int | None = None,
        formula_overrides: list[dict] | None = None) -> dict:
    """Execute deterministic what-if simulation on a deep copy of the graph."""
    eff_formulas = list(formulas or [])
    if formula_overrides:
        ov = {f.get("target"): f for f in formula_overrides if f.get("target")}
        eff_formulas = [ov.get(f.get("target"), f) for f in eff_formulas]
        for tgt, f in ov.items():
            if all(g.get("target") != tgt for g in eff_formulas):
                eff_formulas.append(f)

    flow, stock = _order_and_split(eff_formulas)
    formula_targets = {f.get("target") for f in eff_formulas if f.get("target")}
    try:
        cycles = bfl.find_cycles(eff_formulas)
    except Exception:
        cycles = []
    cyclic_targets = {t for grp in cycles for t in grp}
    cyclic = [f for f in flow if f.get("target") in cyclic_targets]
    flow_acyclic = [f for f in flow if f.get("target") not in cyclic_targets]

    def _run_horizon(chg: list[dict], days: int, edge_effects: dict[str, tuple[float, int]] | None = None) -> tuple[dict, list[dict], dict]:
        work = copy.deepcopy(nodes or [])
        applied = _apply_changes(work, chg)
        by_type: dict[str, list[dict]] = {}
        for n in work:
            by_type.setdefault(n.get("type", ""), []).append(n)
        ctx = build_context(work)
        initial_ctx = dict(ctx)
        prev = {k: v for k, v in ctx.items() if isinstance(v, (int, float))}
        series: list[dict] = []
        sparse: list[dict] = []
        prev_snap: dict = {}

        for day in range(days):
            if edge_effects:
                for ref, (mult, delay_day) in edge_effects.items():
                    if day >= delay_day and ref in initial_ctx:
                        # Smooth ramp over 3 days after onset so timelines show realistic propagation
                        progress = min(1.0, (day - delay_day + 1) / 3.0)
                        cur_mult = 1.0 + (mult - 1.0) * progress
                        ctx[ref] = _r4(initial_ctx[ref] * cur_mult)
            _step_day(ctx, flow_acyclic, stock, work, prev, by_type, cyclic)
            snap = {k: (_r4(v) if isinstance(v, float) else v) for k, v in ctx.items()}
            snap["_day"] = day
            series.append(snap)
            delta = {k: v for k, v in snap.items() if prev_snap.get(k) != v}
            delta["_day"] = day
            sparse.append(delta)
            prev_snap = snap
            prev = {k: v for k, v in ctx.items() if isinstance(v, (int, float))}
        return ctx, series, {"sparse": sparse, "applied": applied}

    horizon = max(1, min(int(duration_days or steps or 1), 365))
    baseline_full, base_series, _ = _run_horizon([], horizon)

    # Preview applied changes on a copy to compute edge-driven downstream ripple
    probe_nodes = copy.deepcopy(nodes or [])
    applied_changes = _apply_changes(probe_nodes, changes or [])
    edge_effects = _compute_edge_effects(nodes or [], edges or [], applied_changes, formula_targets, baseline_full)

    scen_ctx, timeline, meta = _run_horizon(changes or [], horizon, edge_effects=edge_effects)

    # Compute true per-day first_impact_day and maximum_impact across the horizon
    first_impact_day: dict[str, int] = {}
    max_impact: dict[str, float] = {}
    for day in range(min(len(base_series), len(timeline))):
        bs = base_series[day]
        ss = timeline[day]
        for k, v in ss.items():
            if k == "_day":
                continue
            b = bs.get(k)
            if isinstance(v, (int, float)) and isinstance(b, (int, float)):
                mag = abs(v - b)
                if mag > EPSILON:
                    if k not in first_impact_day:
                        first_impact_day[k] = day
                    if mag > max_impact.get(k, 0.0):
                        max_impact[k] = _r4(mag)

    deltas = _compare(baseline_full, scen_ctx)

    comparison = {
        "metrics": deltas,
        "time_to_impact_days": first_impact_day,
        "maximum_impact": max_impact,
        "horizon_days": horizon,
        "cycles": cycles,
        "edge_propagated_metrics": sorted(edge_effects.keys()),
    }
    return {
        "baseline": {k: _r4(v) for k, v in baseline_full.items()},
        "scenario": {k: _r4(v) for k, v in scen_ctx.items()},
        "deltas": deltas,
        "steps": timeline,
        "timeline": timeline,
        "baseline_timeline": base_series,
        "timeline_sparse": meta.get("sparse", []),
        "comparison": comparison,
        "changes": changes or [],
        "parameters": {
            "duration_days": horizon,
            "base_graph_version": base_graph_version,
            "formula_overrides": formula_overrides or [],
        },
    }
