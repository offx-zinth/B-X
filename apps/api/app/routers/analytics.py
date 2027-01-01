"""BI Analytics & Custom Chart Builder API router."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from ..core.store import list_all
from ..core.tenant import get_ctx
from ..services import ledger as ledger_svc
from ..services import metrics_ts as mts

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/ledger")
def canonical_ledger(
    system: str = Query("all"),
    entity_type: str = Query("all"),
    ctx: dict = Depends(get_ctx),
):
    """Single-source-of-truth financial & operational ledger with line-item proof."""
    return ledger_svc.build_ledger(ctx, system=system, entity_type=entity_type)


@router.get("/ledger/entity/{node_id}")
def entity_ledger(node_id: str, ctx: dict = Depends(get_ctx)):
    """Reconciled revenue, unpaid AR, cost, and stock-cover rollup for one graph entity."""
    return ledger_svc.entity_ledger_summary(ctx, node_id)


@router.get("/summary")
def analytics_summary(
    days: int = Query(30, ge=1, le=365),
    system: str = Query("all"),
    entity_type: str = Query("all"),
    ctx: dict = Depends(get_ctx),
):
    return mts.build_analytics_summary(ctx, days=days, system=system, entity_type=entity_type)


class CustomChartQuery(BaseModel):
    group_by: str = "type"       # type | source_system | status | industry
    metric: str = "count"        # count | revenue | amount | balance | stock_units | lead_time_days | annual_revenue
    agg: str = "sum"             # sum | avg | count | max
    system: str = "all"
    entity_type: str = "all"


@router.post("/query")
def custom_chart_query(b: CustomChartQuery, ctx: dict = Depends(get_ctx)):
    """Dynamic Power BI-style chart builder aggregation with drill-down entities."""
    nodes = list_all("nodes", ctx)
    edges = list_all("edges", ctx)
    sys_f = (b.system or "all").strip().lower()
    type_f = (b.entity_type or "all").strip().lower()

    groups: dict[str, list[float]] = {}
    drilldown: dict[str, list[dict]] = {}

    use_ledger_revenue = b.metric in ("revenue", "amount") and b.agg != "count"
    if use_ledger_revenue:
        by_id = {n["id"]: n for n in nodes if n.get("id")}
        led = ledger_svc.compute_ledger(nodes, edges, system=b.system, entity_type=b.entity_type)
        for it in led["revenue"]["line_items"]:
            src = by_id.get(it.get("node_id") or "") or {}
            sp = src.get("properties") or {}
            nsys = it.get("systems") or mts._node_systems(src) if src else (it.get("systems") or ["core"])
            ntype = str(src.get("type") or ("Payment" if it.get("source_type") in ("payment", "receivable_ledger") else "Order"))
            if b.group_by == "source_system":
                gkeys = nsys
            elif b.group_by == "status":
                gkeys = [str(it.get("status") or "open")]
            elif b.group_by == "industry":
                gkeys = [str(sp.get("industry") or sp.get("category") or "General")]
            else:
                gkeys = [ntype]
            val = float(it.get("amount") or 0.0)
            for gk in gkeys:
                groups.setdefault(gk, []).append(val)
                drilldown.setdefault(gk, []).append({
                    "id": it.get("node_id") or it.get("id"),
                    "name": src.get("name") or it.get("ref"),
                    "type": ntype,
                    "systems": nsys,
                    "value": round(val, 2),
                })

    for n in nodes:
        nsys = mts._node_systems(n)
        ntype = str(n.get("type") or "Entity")
        ntype_l = ntype.lower()
        if sys_f != "all" and sys_f not in nsys:
            continue
        if type_f != "all" and ntype_l != type_f:
            continue
        if use_ledger_revenue and ntype_l in ("order", "payment", "revenue", "customer"):
            continue
        p = n.get("properties") or {}
        status = str(p.get("status") or p.get("stage") or "").strip().lower()
        if ntype_l in ("order", "payment") and status in ledger_svc._EXCLUDED_STATUSES:
            if not (b.group_by == "status" and b.metric == "count"):
                continue

        if b.group_by == "source_system":
            gkeys = nsys
        elif b.group_by == "status":
            gkeys = [str(p.get("status") or p.get("stage") or n.get("state") or "active")]
        elif b.group_by == "industry":
            gkeys = [str(p.get("industry") or p.get("category") or "General")]
        else:
            gkeys = [ntype]

        val: float | None
        if b.metric == "count" or b.agg == "count":
            val = 1.0
        else:
            val = mts._num(p.get(b.metric))
            if val is None and b.metric == "revenue":
                val = mts._num(p.get("amount")) or mts._num(p.get("total"))
            if val is None and b.metric == "stock_units":
                val = mts._num(p.get("available"))
            if val is None and b.metric == "lead_time_days":
                val = mts._num(p.get("lead_time"))
            if val is None:
                continue

        for gk in gkeys:
            groups.setdefault(gk, []).append(float(val))
            drilldown.setdefault(gk, []).append({
                "id": n["id"],
                "name": n.get("name"),
                "type": ntype,
                "systems": nsys,
                "value": round(float(val), 2),
            })

    rows = []
    for gk, vals in groups.items():
        if b.agg == "avg":
            out_v = sum(vals) / len(vals)
        elif b.agg == "max":
            out_v = max(vals)
        elif b.agg == "count" or b.metric == "count":
            out_v = float(len(vals))
        else:
            out_v = sum(vals)
        rows.append({
            "label": gk,
            "value": round(out_v, 2),
            "count": len(vals),
            "entities": drilldown.get(gk, [])[:25],
        })
    rows.sort(key=lambda r: r["value"], reverse=True)
    return {"group_by": b.group_by, "metric": b.metric, "agg": b.agg, "series": rows[:20]}
