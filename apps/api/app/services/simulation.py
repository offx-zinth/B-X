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
import math
from datetime import date, timedelta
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


# Identifier / code fields must NEVER be aggregated as numeric simulation metrics (e.g. Product.sku)
_NON_METRIC_PROPS = {
    "sku", "id", "external_id", "code", "zip", "postal", "postal_code",
    "phone", "mobile", "account_id", "order_no", "invoice_no", "tracking_no",
    "serial", "serial_no", "barcode", "upc", "ean", "gtin", "hs_code",
}


def _is_non_metric_key(k: str) -> bool:
    kl = k.lower().strip()
    return (
        kl in _NON_METRIC_PROPS
        or kl.endswith("_id")
        or kl.endswith("_code")
        or kl.endswith("_no")
        or kl.endswith("_number")
        or kl.startswith("sku")
    )


def _r4(v: float) -> float:
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return 0.0
    return round(fv, 4) if math.isfinite(fv) else 0.0


def _safe_round(v, ndigits: int = 2):
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(fv):
        return 0.0
    return round(fv, ndigits)


def _distribute_property(targets: list[dict], prop: str, val: float) -> None:
    """Write a formula value onto matching entity nodes.

    Additive properties split proportionally across multiple instances; all
    other properties (and single instances) receive the aggregate value.
    """
    targets = targets or []
    if not targets:
        return
    if len(targets) == 1 or prop.lower() not in _ADDITIVE_PROPS:
        rv = _r4(val)
        for n in targets:
            n.setdefault("properties", {})[prop] = rv
        return
    vals = []
    for n in targets:
        props = n.get("properties") or {}
        try:
            fv = float(props.get(prop, 0.0))
        except (TypeError, ValueError):
            fv = 0.0
        if not math.isfinite(fv):
            fv = 0.0
        vals.append(fv)
    cur_sum = sum(vals)
    if abs(cur_sum) > EPSILON:
        for n, fv in zip(targets, vals):
            n.setdefault("properties", {})[prop] = _r4(fv * (val / cur_sum))
    else:
        share = _r4(val / len(targets))
        for n in targets:
            n.setdefault("properties", {})[prop] = share


def build_context(nodes: list[dict]) -> dict[str, float]:
    buckets: dict[tuple[str, str], list[float]] = {}
    for n in nodes or []:
        t = n.get("type")
        if not t:
            continue
        for k, v in (n.get("properties") or {}).items():
            if isinstance(v, bool) or _is_non_metric_key(str(k)):
                continue
            try:
                fv = float(v)
            except (ValueError, TypeError):
                continue
            if not math.isfinite(fv):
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
    """Apply scenario shocks to sim_nodes copy. Returns [(node, prop, old_val, new_val)].

    Physics invariant: when Era-1 `lead_time` (e.g. 4 → 4.6, +15%) is shocked across
    a multi-source graph containing Era-2 nodes with `lead_time_days` (e.g. 9),
    scale alias properties proportionally (`9 * 1.15 = 10.35`) rather than clobbering
    them down to `4.6` (which inverted sign and turned a delay into a speedup!).
    """
    base_ctx = build_context(sim_nodes)
    applied: list[tuple[dict, str, float, float]] = []
    for ch in changes or []:
        tgt = (ch or {}).get("target", "")
        if "." not in tgt:
            continue
        try:
            val = float(ch["value"])
        except (ValueError, TypeError, KeyError):
            continue
        if not math.isfinite(val):
            val = 0.0
        t, p = tgt.split(".", 1)
        target_node_id = ch.get("node_id")
        alt = PROP_ALIASES.get(p)
        ref_base = base_ctx.get(tgt)
        scale = (val / ref_base) if (ref_base is not None and abs(ref_base) > EPSILON) else None
        matching = [
            n for n in sim_nodes
            if (not target_node_id or n.get("id") == target_node_id) and n.get("type") == t
        ]
        additive_multi = (
            target_node_id is None
            and p.lower() in _ADDITIVE_PROPS
            and len(matching) > 1
        )
        if additive_multi:
            direct_nodes = [n for n in matching if p in (n.get("properties") or {})]
            direct_vals: list[float] = []
            for n in direct_nodes:
                try:
                    fv = float((n.get("properties") or {}).get(p))
                except (ValueError, TypeError):
                    fv = 0.0
                if not math.isfinite(fv):
                    fv = 0.0
                direct_vals.append(fv)
            current_sum = sum(direct_vals)
            direct_val_by_node = {id(n): v for n, v in zip(direct_nodes, direct_vals)}
            for n in matching:
                props = n.setdefault("properties", {})
                has_direct = p in props
                has_alt = bool(alt and alt in props)
                if has_direct:
                    old_val = direct_val_by_node.get(id(n), 0.0)
                    if abs(current_sum) > EPSILON:
                        new_val = old_val * (val / current_sum)
                    else:
                        new_val = (val / len(direct_nodes)) if direct_nodes else val
                    new_val = _r4(new_val)
                    props[p] = new_val
                    if has_alt and alt:
                        try:
                            old_alt = float(props[alt])
                        except (ValueError, TypeError):
                            old_alt = new_val
                        if not math.isfinite(old_alt):
                            old_alt = 0.0
                        if abs(current_sum) > EPSILON:
                            new_alt = old_alt * (val / current_sum)
                        elif abs(old_val) > EPSILON:
                            new_alt = old_alt * (new_val / old_val)
                        else:
                            new_alt = val / len(matching)
                        props[alt] = _r4(new_alt)
                    applied.append((n, p, old_val, new_val))
                elif has_alt and alt:
                    try:
                        old_alt = float(props[alt])
                    except (ValueError, TypeError):
                        old_alt = val
                    if not math.isfinite(old_alt):
                        old_alt = 0.0
                    new_alt = _r4(old_alt * scale) if scale is not None else _r4(val / len(matching))
                    props[alt] = new_alt
                    applied.append((n, alt, old_alt, new_alt))
                else:
                    new_val = _r4(val / len(matching))
                    props[p] = new_val
                    applied.append((n, p, ref_base if ref_base is not None else new_val, new_val))
            continue
        for n in matching:
            props = n.setdefault("properties", {})
            has_direct = p in props
            has_alt = bool(alt and alt in props)
            if has_direct:
                try:
                    old_val = float(props[p])
                except (ValueError, TypeError):
                    old_val = val
                if not math.isfinite(old_val):
                    old_val = 0.0
                new_val = _r4(val)
                props[p] = new_val
                if has_alt and alt:
                    try:
                        old_alt = float(props[alt])
                    except (ValueError, TypeError):
                        old_alt = new_val
                    if not math.isfinite(old_alt):
                        old_alt = 0.0
                    props[alt] = _r4(old_alt * scale) if scale is not None else new_val
                applied.append((n, p, old_val, new_val))
            elif has_alt and alt:
                try:
                    old_alt = float(props[alt])
                except (ValueError, TypeError):
                    old_alt = val
                if not math.isfinite(old_alt):
                    old_alt = 0.0
                new_alt = _r4(old_alt * scale) if (scale is not None and not target_node_id) else _r4(val)
                props[alt] = new_alt
                applied.append((n, alt, old_alt, new_alt))
            else:
                new_val = _r4(val)
                props[p] = new_val
                applied.append((n, p, ref_base if ref_base is not None else new_val, new_val))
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
            _distribute_property(targets, p, v)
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
                _distribute_property(by_type.get(t, []), p, _r4(nv))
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


def _fmt_cal(d: date) -> str:
    return d.strftime("%b ") + str(d.day)


def _compute_financial_impact(
    nodes: list[dict],
    edges: list[dict],
    deltas: dict[str, dict],
    timeline: list[dict],
    base_series: list[dict],
    first_impact_day: dict[str, int],
    horizon: int,
    start_dt: date,
    stock_targets: set[str] | None = None,
) -> dict:
    """Translate operational simulation deltas into deterministic dollar impact & calendar dates."""
    from . import ledger as ledger_svc

    stock_targets = set(stock_targets or ())
    led = ledger_svc.compute_ledger(nodes or [], edges or [])
    kpis = led["kpis"]
    booked_rev = float(kpis.get("total_revenue") or 0.0)
    margin_pct = float(kpis.get("margin_pct") or 0.0)
    total_cost = float(kpis.get("total_cost") or 0.0)
    if not math.isfinite(booked_rev):
        booked_rev = 0.0
    if not math.isfinite(margin_pct):
        margin_pct = 0.0
    if not math.isfinite(total_cost):
        total_cost = 0.0

    # Daily revenue run-rate from the actual observed ledger date span, not a blind /30.
    span_days = 0.0
    try:
        span_days = float((led.get("revenue") or {}).get("observed_span_days") or 0.0)
    except (TypeError, ValueError):
        span_days = 0.0
    if not math.isfinite(span_days) or span_days <= 0:
        span_days = 0.0
        date_values: list[date] = []

        def _coerce_date(raw) -> date | None:
            if isinstance(raw, date):
                return raw
            if raw is None:
                return None
            txt = str(raw).strip()
            if len(txt) < 10:
                return None
            try:
                return date.fromisoformat(txt[:10])
            except ValueError:
                return None

        tx_nodes = [
            n for n in (nodes or [])
            if str(n.get("type") or "").lower() in ("order", "payment")
        ]
        for n in tx_nodes:
            props = n.get("properties") or {}
            for k, v in props.items():
                kl = str(k).lower()
                if "date" in kl or kl in ("created_at", "updated_at", "timestamp", "paid_at", "created", "ts"):
                    dv = _coerce_date(v)
                    if dv is not None:
                        date_values.append(dv)
        if not date_values:
            for n in tx_nodes:
                dv = _coerce_date(n.get("created_at") or n.get("updated_at") or n.get("date"))
                if dv is not None:
                    date_values.append(dv)
        if date_values:
            span_days = max(1.0, float((max(date_values) - min(date_values)).days + 1))
        else:
            try:
                active_orders = float(kpis.get("active_orders") or 0.0)
            except (TypeError, ValueError):
                active_orders = 0.0
            if math.isfinite(active_orders) and active_orders > 0:
                span_days = active_orders
            else:
                span_days = 30.0
    daily_rev_base = (booked_rev / span_days) if booked_rev > 0 and span_days > 0 else 0.0
    if not math.isfinite(daily_rev_base) or daily_rev_base < 0:
        daily_rev_base = 0.0
    if daily_rev_base <= 0:
        for key in ("Revenue.total", "Order.revenue"):
            if key in deltas and deltas[key].get("before"):
                prev_before = float(deltas[key]["before"])
                if math.isfinite(prev_before):
                    daily_rev_base = (prev_before / max(horizon, 1)) if key in stock_targets else prev_before
                break

    # Margin transparency: only use the 0.45 fallback when cost data is genuinely absent.
    has_real_cost = total_cost > 0 and booked_rev > 0
    if has_real_cost:
        eff_margin = margin_pct / 100.0
        margin_is_estimated = False
        margin_assumption = f"ledger gross margin {margin_pct:g}% from observed cost data"
    else:
        eff_margin = 0.45
        margin_is_estimated = True
        margin_assumption = "45% fallback gross margin (cost data unavailable)"
    if not math.isfinite(eff_margin):
        eff_margin = 0.0

    def _impact_for(key: str) -> float:
        """Horizon impact for a metric. Daily flows sum per-day deltas; stocks keep level change."""
        if key in stock_targets:
            try:
                return float(deltas[key].get("absolute_change") or 0.0)
            except (KeyError, TypeError, ValueError):
                return 0.0
        total = 0.0
        seen = False
        for b_row, s_row in zip(base_series or [], timeline or []):
            bv = b_row.get(key)
            sv = s_row.get(key)
            if (
                isinstance(bv, (int, float)) and not isinstance(bv, bool)
                and isinstance(sv, (int, float)) and not isinstance(sv, bool)
            ):
                bf = float(bv); sf = float(sv)
                if math.isfinite(bf) and math.isfinite(sf):
                    seen = True
                    total += sf - bf
        if not seen:
            try:
                total = float(deltas[key].get("absolute_change") or 0.0)
            except (KeyError, TypeError, ValueError):
                total = 0.0
        return total if math.isfinite(total) else 0.0

    # 1. Determine dollar revenue, cost & margin impact on ONE consistent horizon scale
    rev_impact = 0.0
    cost_impact = 0.0
    margin_impact = 0.0
    basis_parts: list[str] = []
    if "Revenue.total" in deltas:
        rev_impact = _impact_for("Revenue.total")
        if "Cost.production" in deltas:
            cost_impact = _impact_for("Cost.production")
        if "Margin.total" in deltas:
            margin_impact = _impact_for("Margin.total")
        else:
            margin_impact = rev_impact - cost_impact if abs(cost_impact) > EPSILON else rev_impact * eff_margin
        basis_parts.append("Direct formula-computed revenue & margin shift")
    elif "Order.revenue" in deltas:
        rev_impact = _impact_for("Order.revenue")
        if "Cost.production" in deltas:
            cost_impact = _impact_for("Cost.production")
        if "Margin.total" in deltas:
            margin_impact = _impact_for("Margin.total")
        else:
            margin_impact = rev_impact * eff_margin - cost_impact
        basis_parts.append("Order revenue shift")
    else:
        # Price operational throughput contraction/expansion (fulfillable orders, production, stock)
        driver_pct = None
        driver_name = None
        driver_key = None
        for key, label in (
            ("Order.fulfillable", "fulfillable orders"),
            ("Production.capacity", "production capacity"),
            ("Production.daily_output", "daily production output"),
            ("Inventory.available", "available inventory"),
            ("Material.stock_units", "material stock"),
            ("Supplier.capacity", "supplier capacity"),
            ("Supplier.lead_time_days", "supplier lead time"),
            ("Supplier.lead_time", "supplier lead time"),
        ):
            if key in deltas:
                pct = float(deltas[key].get("percentage_change") or 0.0)
                if not math.isfinite(pct):
                    pct = 0.0
                if "lead_time" in key:
                    pct = -pct * 0.5  # Higher lead time reduces delivered revenue
                driver_pct = pct
                driver_name = label
                driver_key = key
                break
        if driver_pct is not None and daily_rev_base > 0 and driver_key is not None:
            rev_total = 0.0
            seen_driver_days = False
            for b_row, s_row in zip(base_series or [], timeline or []):
                bv = b_row.get(driver_key)
                sv = s_row.get(driver_key)
                if (
                    isinstance(bv, (int, float)) and not isinstance(bv, bool)
                    and isinstance(sv, (int, float)) and not isinstance(sv, bool)
                ):
                    bf = float(bv); sf = float(sv)
                    if math.isfinite(bf) and math.isfinite(sf):
                        seen_driver_days = True
                        frac = ((sf - bf) / abs(bf)) if abs(bf) > EPSILON else 0.0
                        if "lead_time" in driver_key:
                            frac = -frac * 0.5
                        rev_total += daily_rev_base * frac
            if seen_driver_days:
                rev_impact = _safe_round(rev_total, 2)
            else:
                rev_impact = _safe_round(daily_rev_base * horizon * (driver_pct / 100.0), 2)
            basis_parts.append(f"{driver_pct:+.1f}% {driver_name} applied to ${booked_rev:,.0f} booked revenue run-rate")
        if "Cost.production" in deltas:
            cost_impact = _impact_for("Cost.production")
        margin_impact = rev_impact * eff_margin - cost_impact

    rev_impact = _safe_round(rev_impact, 2)
    cost_impact = _safe_round(cost_impact, 2)
    margin_impact = _safe_round(margin_impact, 2)
    basis_parts.append(f"Margin basis: {margin_assumption}")
    daily_rev_impact = _safe_round(rev_impact / max(horizon, 1), 2)

    # 3. Calendar dates: window, first impact, peak impact, and stockout date (if any)
    end_dt = start_dt + timedelta(days=max(0, horizon - 1))
    first_day = min(first_impact_day.values()) if first_impact_day else None
    first_dt = (start_dt + timedelta(days=first_day)) if first_day is not None else None

    peak_day = None
    peak_score = 0.0
    stockout_day = None
    stock_keys = ("Material.stock_units", "Material.available", "Inventory.stock_units", "Inventory.available")
    for idx in range(min(len(base_series), len(timeline))):
        bs = base_series[idx]
        ss = timeline[idx]
        day_mag = 0.0
        for k, v in ss.items():
            if k.startswith("_") or k in ("date", "date_label"):
                continue
            b = bs.get(k)
            if isinstance(v, (int, float)) and isinstance(b, (int, float)) and abs(b) > EPSILON:
                vf = float(v); bf = float(b)
                if math.isfinite(vf) and math.isfinite(bf):
                    day_mag = max(day_mag, abs(vf - bf) / abs(bf))
            if stockout_day is None and k in stock_keys and isinstance(v, (int, float)) and v <= 0 and isinstance(b, (int, float)) and b > 0:
                stockout_day = idx
        if day_mag > peak_score + 1e-6:
            peak_score = day_mag
            peak_day = idx

    peak_dt = (start_dt + timedelta(days=peak_day)) if peak_day is not None else None
    stockout_dt = (start_dt + timedelta(days=stockout_day)) if stockout_day is not None else None

    return {
        "currency": "USD",
        "horizon_days": horizon,
        "start_date": start_dt.isoformat(),
        "end_date": end_dt.isoformat(),
        "start_label": _fmt_cal(start_dt),
        "end_label": _fmt_cal(end_dt),
        "horizon_label": f"{_fmt_cal(start_dt)} – {_fmt_cal(end_dt)}",
        "revenue_impact_usd": rev_impact,
        "daily_revenue_impact_usd": daily_rev_impact,
        "margin_impact_usd": margin_impact,
        "cost_impact_usd": cost_impact,
        "margin_is_estimated": margin_is_estimated,
        "margin_assumption": margin_assumption,
        "first_impact_day": first_day,
        "first_impact_date": first_dt.isoformat() if first_dt else None,
        "first_impact_label": _fmt_cal(first_dt) if first_dt else None,
        "peak_impact_day": peak_day,
        "peak_impact_date": peak_dt.isoformat() if peak_dt else None,
        "peak_impact_label": _fmt_cal(peak_dt) if peak_dt else None,
        "stockout_day": stockout_day,
        "stockout_date": stockout_dt.isoformat() if stockout_dt else None,
        "stockout_label": _fmt_cal(stockout_dt) if stockout_dt else None,
        "baseline_booked_revenue_usd": _safe_round(booked_rev, 2),
        "baseline_margin_pct": _safe_round(margin_pct, 2),
        "basis": "; ".join(basis_parts) if basis_parts else f"{horizon}-day forecast ({_fmt_cal(start_dt)} – {_fmt_cal(end_dt)})",
    }

def _compare(baseline: dict, scenario: dict) -> dict:
    """Baseline vs simulation with clean rounded absolute / percentage change."""
    deltas: dict[str, dict] = {}
    for k, v in scenario.items():
        b = baseline.get(k)
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            continue
        if not isinstance(b, (int, float)) or isinstance(b, bool):
            continue
        vf = float(v); bf = float(b)
        if not math.isfinite(vf) or not math.isfinite(bf):
            continue
        if abs(vf - bf) > EPSILON:
            abs_chg = _safe_round(vf - bf, 4)
            pct = ((vf - bf) / abs(bf) * 100.0) if abs(bf) > EPSILON else (100.0 if vf != 0 else 0.0)
            deltas[k] = {
                "before": _safe_round(bf, 4),
                "after": _safe_round(vf, 4),
                "absolute_change": abs_chg,
                "percentage_change": _safe_round(pct, 2),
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

    def _delay_days_of(ch: dict) -> int:
        try:
            return int(float((ch or {}).get("delay_days") or 0))
        except (TypeError, ValueError):
            return 0

    def _run_horizon(chg: list[dict], days: int, edge_effects: dict[str, tuple[float, int]] | None = None) -> tuple[dict, list[dict], dict]:
        all_changes = list(chg or [])
        immediate: list[dict] = []
        delayed_by_day: dict[int, list[dict]] = {}
        delays: list[int] = []
        for c in all_changes:
            d = _delay_days_of(c)
            delays.append(d)
            if d <= 0:
                immediate.append(c)
            else:
                delayed_by_day.setdefault(d, []).append(c)
        edge_offset = max(0, min(delays)) if delays else 0

        work = copy.deepcopy(nodes or [])
        applied = _apply_changes(work, immediate)
        applied_all = list(applied)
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
            if day in delayed_by_day:
                new_applied = _apply_changes(work, delayed_by_day[day])
                applied_all.extend(new_applied)
                if new_applied:
                    new_ctx = build_context(work)
                    touched: set[str] = set()
                    for node, prop, _old, _new in new_applied:
                        t = node.get("type")
                        if not t:
                            continue
                        cand = {prop}
                        if PROP_ALIASES.get(prop):
                            cand.add(PROP_ALIASES[prop])
                        for ap, base in PROP_ALIASES.items():
                            if base == prop:
                                cand.add(ap)
                        for pp in cand:
                            ref = f"{t}.{pp}"
                            if ref in new_ctx:
                                touched.add(ref)
                    for ref in touched:
                        ctx[ref] = new_ctx[ref]
                        initial_ctx[ref] = new_ctx[ref]
            if edge_effects:
                for ref, (mult, delay_day) in edge_effects.items():
                    onset = delay_day + edge_offset
                    if day >= onset and ref in initial_ctx:
                        # Smooth ramp over 3 days after onset so timelines show realistic propagation
                        progress = min(1.0, (day - onset + 1) / 3.0)
                        cur_mult = 1.0 + (mult - 1.0) * progress
                        ctx[ref] = _r4(initial_ctx[ref] * cur_mult)
            _step_day(ctx, flow_acyclic, stock, work, prev, by_type, cyclic)
            snap = {k: (_r4(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v) for k, v in ctx.items()}
            snap["_day"] = day
            series.append(snap)
            delta = {k: v for k, v in snap.items() if prev_snap.get(k) != v}
            delta["_day"] = day
            sparse.append(delta)
            prev_snap = snap
            prev = {k: v for k, v in ctx.items() if isinstance(v, (int, float))}
        return ctx, series, {"sparse": sparse, "applied": applied_all}

    horizon = max(1, min(int(duration_days or steps or 1), 365))
    start_dt = date.today()
    baseline_full, base_series, _ = _run_horizon([], horizon)

    # Preview applied changes on a copy to compute edge-driven downstream ripple
    probe_nodes = copy.deepcopy(nodes or [])
    applied_changes = _apply_changes(probe_nodes, changes or [])
    edge_effects = _compute_edge_effects(nodes or [], edges or [], applied_changes, formula_targets, baseline_full)

    scen_ctx, timeline, meta = _run_horizon(changes or [], horizon, edge_effects=edge_effects)

    # Stamp real calendar dates onto every day of both timelines for executive readability
    for idx, row in enumerate(timeline):
        dt = start_dt + timedelta(days=idx)
        row["date"] = dt.isoformat()
        row["date_label"] = _fmt_cal(dt)
    for idx, row in enumerate(base_series):
        dt = start_dt + timedelta(days=idx)
        row["date"] = dt.isoformat()
        row["date_label"] = _fmt_cal(dt)

    # Compute true per-day first_impact_day and maximum_impact across the horizon
    first_impact_day: dict[str, int] = {}
    max_impact: dict[str, float] = {}
    for day in range(min(len(base_series), len(timeline))):
        bs = base_series[day]
        ss = timeline[day]
        for k, v in ss.items():
            if k in ("_day", "date", "date_label"):
                continue
            b = bs.get(k)
            if isinstance(v, (int, float)) and isinstance(b, (int, float)) and not isinstance(v, bool) and not isinstance(b, bool):
                vf = float(v); bf = float(b)
                if not math.isfinite(vf) or not math.isfinite(bf):
                    continue
                mag = abs(vf - bf)
                if mag > EPSILON:
                    if k not in first_impact_day:
                        first_impact_day[k] = day
                    if mag > max_impact.get(k, 0.0):
                        max_impact[k] = _safe_round(mag, 4)

    deltas = _compare(baseline_full, scen_ctx)
    impact_dates = {
        k: {
            "day": d,
            "date": (start_dt + timedelta(days=d)).isoformat(),
            "date_label": _fmt_cal(start_dt + timedelta(days=d)),
        }
        for k, d in first_impact_day.items()
    }
    stock_targets = {f.get("target") for f in stock if f.get("target")}
    financial_impact = _compute_financial_impact(
        nodes or [], edges or [], deltas, timeline, base_series, first_impact_day, horizon, start_dt,
        stock_targets=stock_targets,
    )

    comparison = {
        "metrics": deltas,
        "time_to_impact_days": first_impact_day,
        "impact_dates": impact_dates,
        "maximum_impact": max_impact,
        "horizon_days": horizon,
        "start_date": financial_impact["start_date"],
        "end_date": financial_impact["end_date"],
        "horizon_label": financial_impact["horizon_label"],
        "financial_impact": financial_impact,
        "cycles": cycles,
        "edge_propagated_metrics": sorted(edge_effects.keys()),
    }
    return {
        "baseline": {k: _safe_round(v, 4) for k, v in baseline_full.items()},
        "scenario": {k: _safe_round(v, 4) for k, v in scen_ctx.items()},
        "deltas": deltas,
        "financial_impact": financial_impact,
        "steps": timeline,
        "timeline": timeline,
        "baseline_timeline": base_series,
        "timeline_sparse": meta.get("sparse", []),
        "comparison": comparison,
        "changes": changes or [],
        "parameters": {
            "duration_days": horizon,
            "start_date": financial_impact["start_date"],
            "end_date": financial_impact["end_date"],
            "base_graph_version": base_graph_version,
            "formula_overrides": formula_overrides or [],
        },
    }
