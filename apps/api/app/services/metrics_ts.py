"""Executive Business KPIs & Time-Series Metric Observations Engine.

Delegates ALL financial & operational KPI math (Revenue, Unpaid AR, Gross Margin,
Stock Cover) directly to `app.services.ledger.compute_ledger` so Dashboard,
Analytics, Graph Inspector, and AI Copilot share one canonical source of truth.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from ..core.store import insert, list_all
from . import ledger as ledger_svc


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _num(v: Any) -> float | None:
    return ledger_svc._num(v)


def _node_systems(n: dict) -> list[str]:
    return ledger_svc.node_systems(n)


def compute_executive_kpis(nodes: list[dict], edges: list[dict], integrations: list[dict] | None = None) -> dict:
    """Canonical executive KPIs delegated to `ledger.compute_ledger`."""
    return ledger_svc.compute_ledger(nodes, edges, integrations)["kpis"]


def record_snapshot(ctx: dict, source: str = "sync", force: bool = False) -> dict | None:
    """Persist a timestamped KPI observation row into `metric_observations`."""
    now = _now()
    existing = list_all("metric_observations", ctx)
    if existing and not force:
        existing.sort(key=lambda r: r.get("recorded_at", ""), reverse=True)
        try:
            last_dt = datetime.fromisoformat(str(existing[0].get("recorded_at", "")).replace("Z", "+00:00"))
            if (now - last_dt).total_seconds() < 15:
                return existing[0]
        except Exception:
            pass
    nodes = list_all("nodes", ctx)
    edges = list_all("edges", ctx)
    integrations = list_all("integrations", ctx)
    kpis = compute_executive_kpis(nodes, edges, integrations)
    by_system: dict[str, int] = {}
    for n in nodes:
        for s in _node_systems(n):
            by_system[s] = by_system.get(s, 0) + 1
    return insert(
        "metric_observations",
        ctx,
        {
            "recorded_at": now.isoformat(),
            "date": now.strftime("%Y-%m-%d"),
            "source": source,
            "kpis": kpis,
            "by_system": by_system,
        },
    )


def metric_history(ctx: dict, ref: str) -> list[float]:
    """Return historical numeric observations for a KPI / metric ref (for forecasting)."""
    rows = list_all("metric_observations", ctx)
    if not rows:
        return []
    rows.sort(key=lambda r: r.get("recorded_at", ""))
    rl = (ref or "").lower()
    key = "total_revenue"
    if "lead_time" in rl:
        key = "avg_lead_time_days"
    elif "inventory" in rl or "stock" in rl or "available" in rl:
        key = "inventory_units"
    elif "order" in rl or "demand" in rl:
        key = "active_orders"
    elif "ar" in rl or "balance" in rl or "unpaid" in rl:
        key = "unpaid_ar"
    elif "margin" in rl:
        key = "gross_margin"
    vals = []
    for r in rows[-60:]:
        v = _num((r.get("kpis") or {}).get(key))
        if v is not None:
            vals.append(v)
    return vals


def build_analytics_summary(ctx: dict, *, days: int = 30, system: str = "all", entity_type: str = "all") -> dict:
    """Filtered BI dataset backed by the canonical ledger with time-series trends & proof."""
    days = max(1, min(int(days or 30), 365))
    sys_filter = (system or "all").strip().lower()
    type_filter = (entity_type or "all").strip().lower()

    all_nodes = list_all("nodes", ctx)
    all_edges = list_all("edges", ctx)
    integrations = list_all("integrations", ctx)

    available_systems = sorted({s for n in all_nodes for s in _node_systems(n)})
    available_types = sorted({str(n.get("type") or "Entity") for n in all_nodes})

    led = ledger_svc.compute_ledger(
        all_nodes, all_edges, integrations, system=sys_filter, entity_type=type_filter
    )
    kpis = led["kpis"]

    filtered_nodes = []
    for n in all_nodes:
        nsys = _node_systems(n)
        ntype = str(n.get("type") or "").lower()
        if sys_filter != "all" and sys_filter not in nsys:
            continue
        if type_filter != "all" and ntype != type_filter:
            continue
        filtered_nodes.append(n)

    # Time-series from persisted metric_observations within date window.
    # Snapshots in metric_observations are unfiltered workspace totals, so when
    # system/entity_type filters are active we must NOT mix unfiltered history
    # with filtered today KPIs to compute period_deltas_pct.
    is_filtered = sys_filter != "all" or type_filter != "all"
    today_str = _now().strftime("%Y-%m-%d")
    series = []
    if not is_filtered:
        cutoff = _now() - timedelta(days=days)
        obs = list_all("metric_observations", ctx)
        obs.sort(key=lambda r: r.get("recorded_at", ""))
        in_window = []
        for r in obs:
            try:
                dt = datetime.fromisoformat(str(r.get("recorded_at", "")).replace("Z", "+00:00"))
                if dt >= cutoff:
                    in_window.append(r)
            except Exception:
                continue
        for r in in_window[-60:]:
            rk = r.get("kpis") or {}
            series.append({
                "date": r.get("date") or str(r.get("recorded_at", ""))[:10],
                "recorded_at": r.get("recorded_at"),
                "revenue": float(rk.get("total_revenue") or 0),
                "unpaid_ar": float(rk.get("unpaid_ar") or 0),
                "gross_margin": float(rk.get("gross_margin") or 0),
                "inventory_units": float(rk.get("inventory_units") or 0),
                "entities": int(rk.get("entity_count") or 0),
                "orders": int(rk.get("active_orders") or 0),
                "avg_lead_time": float(rk.get("avg_lead_time_days") or 0),
            })
    if not series or series[-1]["date"] != today_str:
        series.append({
            "date": today_str,
            "recorded_at": _now().isoformat(),
            "revenue": kpis["total_revenue"],
            "unpaid_ar": kpis["unpaid_ar"],
            "gross_margin": kpis["gross_margin"],
            "inventory_units": kpis["inventory_units"],
            "entities": kpis["entity_count"],
            "orders": kpis["active_orders"],
            "avg_lead_time": kpis["avg_lead_time_days"],
        })

    deltas = {}
    if len(series) >= 2:
        first, last = series[0], series[-1]
        for k in ("revenue", "unpaid_ar", "gross_margin", "inventory_units", "entities", "orders"):
            a, b = float(first.get(k) or 0), float(last.get(k) or 0)
            deltas[k] = round(((b - a) / a) * 100.0, 1) if a > 0 else (100.0 if b > 0 else 0.0)
    else:
        deltas = {k: 0.0 for k in ("revenue", "unpaid_ar", "gross_margin", "inventory_units", "entities", "orders")}

    by_type: dict[str, int] = {}
    by_system: dict[str, int] = {}
    for n in filtered_nodes:
        t = str(n.get("type") or "Entity")
        by_type[t] = by_type.get(t, 0) + 1
        for s in _node_systems(n):
            by_system[s] = by_system.get(s, 0) + 1

    # Reconciled top unpaid accounts directly from canonical ledger (NEVER disagrees with Unpaid AR KPI!)
    top_unpaid_ar = [
        {
            "id": c["customer_id"] or (c["items"][0]["node_id"] if c.get("items") else ""),
            "name": c["customer_name"],
            "balance": c["total_unpaid"],
            "overdue": c["overdue"],
            "invoice_count": c["invoice_count"],
            "systems": c["systems"],
            "items": c["items"],
        }
        for c in led["unpaid_ar"]["by_customer"][:10]
    ]

    top_revenue = [
        {"name": it["customer_name"], "ref": it["ref"], "node_id": it["node_id"], "value": it["amount"], "status": it["status"]}
        for it in led["revenue"]["line_items"][:10]
    ]

    return {
        "filters": {"days": days, "system": sys_filter, "entity_type": type_filter},
        "available_systems": available_systems,
        "available_types": available_types,
        "kpis": kpis,
        "ledger": led,
        "period_deltas_pct": deltas,
        "time_series": series,
        "by_type": [{"name": k, "value": v} for k, v in sorted(by_type.items(), key=lambda kv: kv[1], reverse=True)],
        "by_system": [{"name": k, "value": v} for k, v in sorted(by_system.items(), key=lambda kv: kv[1], reverse=True)],
        "top_revenue": top_revenue,
        "top_unpaid_ar": top_unpaid_ar,
        "matching_entities": [
            {
                "id": n["id"],
                "name": n.get("name"),
                "type": n.get("type"),
                "systems": _node_systems(n),
                "properties": n.get("properties") or {},
                "confidence": n.get("confidence", 0.9),
            }
            for n in filtered_nodes[:100]
        ],
    }
