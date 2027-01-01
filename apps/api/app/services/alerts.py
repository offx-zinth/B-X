"""Proactive Operational & Financial Anomaly Detector.

Scans the canonical reconciled ledger and connector health to surface
high-priority, actionable alerts with pre-built approval-gated workflows:
- Overdue / high open receivables -> Stripe reminder or CRM collection task
- Low stock cover (< 5 days) -> Replenishment PO + Slack/ops alert
- Stale or errored connector syncs -> Sync health alert
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..core.store import list_all
from . import ledger as ledger_svc


def detect_proactive_alerts(ctx: dict) -> dict[str, Any]:
    nodes = list_all("nodes", ctx)
    edges = list_all("edges", ctx)
    conns = list_all("integrations", ctx)
    led = ledger_svc.compute_ledger(nodes, edges, conns)

    connected_apps = sorted({str(c.get("provider_key") or "").lower() for c in conns if c.get("enabled", True)})
    writeback_ready = [a for a in ("stripe", "hubspot", "zoho_crm", "slack") if a in connected_apps]

    alerts: list[dict[str, Any]] = []

    # 1. Overdue & high-value open receivables
    unpaid_line_items = sorted(
        (led["unpaid_ar"].get("line_items") or []),
        key=lambda rv: (1 if float(rv.get("overdue_amount") or 0) > 0 else 0, float(rv.get("unpaid_amount") or 0)),
        reverse=True,
    )
    for cust in (led["unpaid_ar"].get("by_customer") or [])[:4]:
        total = float(cust.get("total_unpaid") or 0)
        overdue = float(cust.get("overdue") or 0)
        if total <= 0:
            continue
        cust_id = cust.get("customer_id")
        cust_name = cust.get("customer_name")
        cust_unpaid_items = [
            rv for rv in unpaid_line_items
            if float(rv.get("unpaid_amount") or 0) > 0
            and str(rv.get("status") or "").strip().lower() not in ledger_svc._PAID_STATUSES
            and (
                (cust_id and rv.get("customer_id") == cust_id)
                or (not cust_id and rv.get("customer_name") == cust_name)
            )
        ]
        if not cust_unpaid_items and not (cust.get("items") or []):
            continue
        is_overdue = overdue > 0
        first_item = (cust.get("items") or [{}])[0]
        item_sys = set(cust.get("systems") or [])
        # Pick best connected write-back target for this customer
        target_app = ""
        invoice_id = ""
        if "stripe" in item_sys and "stripe" in writeback_ready:
            target_app = "stripe"
            # Only attach Stripe invoice_id (in_...) from genuinely unpaid/overdue AR line items
            for rv in cust_unpaid_items:
                for cand in (rv.get("order_ref"), rv.get("ref")):
                    if str(cand or "").startswith("in_"):
                        invoice_id = str(cand)
                        break
                if invoice_id:
                    break
        elif "hubspot" in writeback_ready:
            target_app = "hubspot"
        elif "zoho_crm" in writeback_ready:
            target_app = "zoho_crm"
        elif "slack" in writeback_ready:
            target_app = "slack"

        alerts.append({
            "id": f"ar:{cust.get('customer_id') or cust.get('customer_name')}",
            "category": "receivables",
            "severity": "HIGH" if is_overdue else "MEDIUM",
            "title": (
                f"{cust['customer_name']} has ${overdue:,.0f} overdue (${total:,.0f} total open)"
                if is_overdue
                else f"{cust['customer_name']} has ${total:,.0f} open receivable"
            ),
            "detail": (
                f"Source: {', '.join(cust.get('systems') or ['core'])} · Ref {first_item.get('ref', 'Receivables')}"
            ),
            "amount_usd": total,
            "node_id": cust.get("customer_id") or first_item.get("node_id"),
            "recommended_action": {
                "label": f"Send {target_app.replace('_', ' ').title()} follow-up" if target_app else "Draft collection workflow",
                "title": f"Collect open balance from {cust['customer_name']} (${total:,.0f})",
                "description": (
                    f"Follow up on ${total:,.0f} open balance"
                    + (f" (${overdue:,.0f} past due)" if is_overdue else "")
                    + f" for {cust['customer_name']} ({first_item.get('ref', 'Receivables')})."
                ),
                "workflow_type": "receivables_collection",
                "expected_impact": f"Recover ${total:,.0f} cash into collected revenue",
                "payload": {
                    **({"target_app": target_app} if target_app else {}),
                    **({"invoice_id": invoice_id} if invoice_id else {}),
                    "customer_name": cust["customer_name"],
                    "amount_usd": total,
                },
            },
        })

    # 2. Critical & low stock cover (< 5 days) and zero-stock items (stock_units <= 0)
    for item in (led["stock_cover"].get("line_items") or []):
        cov = item.get("days_of_cover")
        stk = float(item.get("stock_units") or 0)
        is_zero_stock = stk <= 0
        is_low_cover = cov is not None and float(cov) < 5.0
        if not is_zero_stock and not is_low_cover:
            continue
        raw_reorder = item.get("reorder_point")
        has_reorder = raw_reorder is not None and float(raw_reorder) > 0
        reorder = float(raw_reorder) if has_reorder else None
        sys_str = ", ".join(item.get("systems") or ["core"])
        target_app = "slack" if "slack" in writeback_ready else ("hubspot" if "hubspot" in writeback_ready else "")
        severity = "HIGH" if (is_zero_stock or (cov is not None and float(cov) <= 3.0)) else "MEDIUM"
        if is_zero_stock:
            title = f"{item['name']} is out of stock ({stk:g} units remaining)"
            detail = (
                f"{stk:g} units on hand vs {reorder:g} reorder threshold ({sys_str})"
                if has_reorder
                else f"{stk:g} units on hand — immediate restock needed ({sys_str})"
            )
            desc = (
                f"{item['name']} is out of stock ({stk:g} units remaining). Issue purchase order to restore buffer to {reorder:g} units."
                if has_reorder
                else f"{item['name']} is out of stock ({stk:g} units remaining). Issue purchase order to replenish stock."
            )
            impact = "Restore out-of-stock item availability"
        else:
            title = f"{item['name']} has only {cov} days of stock cover"
            detail = (
                f"{stk:g} units on hand vs {reorder:g} reorder threshold ({sys_str})"
                if has_reorder
                else f"{stk:g} units on hand ({cov}d cover; {sys_str})"
            )
            desc = (
                f"{item['name']} is down to {cov} days of cover ({stk:g} units remaining). Issue purchase order to restore buffer above {reorder:g} units."
                if has_reorder
                else f"{item['name']} is down to {cov} days of cover ({stk:g} units remaining). Issue purchase order to replenish stock."
            )
            impact = f"Prevent stockout in {cov} days"
        payload: dict[str, Any] = {
            **({"target_app": target_app} if target_app else {}),
            "node_id": item["node_id"],
            "property": "stock_units",
        }
        if reorder is not None:
            payload["value"] = reorder
        alerts.append({
            "id": f"stock:{item['node_id']}",
            "category": "inventory",
            "severity": severity,
            "title": title,
            "detail": detail,
            "node_id": item["node_id"],
            "recommended_action": {
                "label": "Draft replenishment PO",
                "title": f"Replenish {item['name']} to {reorder:g} units" if has_reorder else f"Replenish {item['name']}",
                "description": desc,
                "workflow_type": "inventory_replenishment",
                "expected_impact": impact,
                "payload": payload,
            },
        })

    # 3. Connector sync health alerts
    now = datetime.now(timezone.utc)
    for c in conns:
        if not c.get("enabled", True):
            continue
        health = str(c.get("health") or "configured").lower()
        stale = False
        if c.get("last_sync_at"):
            try:
                dt = datetime.fromisoformat(str(c["last_sync_at"]).replace("Z", "+00:00"))
                stale = (now - dt).total_seconds() > 86_400
            except Exception:
                pass
        if health == "error" or stale:
            alerts.append({
                "id": f"sync:{c['id']}",
                "category": "sync_health",
                "severity": "HIGH" if health == "error" else "LOW",
                "title": f"{c.get('name')} sync {'failed' if health == 'error' else 'is overdue (>24h)'}",
                "detail": f"Check connection in Data Sources to keep executive numbers fresh.",
                "recommended_action": None,
            })

    alerts.sort(key=lambda a: (0 if a["severity"] == "HIGH" else (1 if a["severity"] == "MEDIUM" else 2)))
    return {
        "alerts": alerts[:10],
        "count": len(alerts),
        "high_count": sum(1 for a in alerts if a["severity"] == "HIGH"),
        "writeback_apps": writeback_ready,
    }
