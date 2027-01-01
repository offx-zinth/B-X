"""Canonical Business Ledger — Single Source of Truth for Financial & Operational KPIs.

Guarantees 100% numerical parity across Dashboard, Analytics, Graph Inspector,
and the AI Copilot by computing Revenue, Unpaid AR, Gross Margin, and Stock Cover
from ONE deduplicated graph-aware ledger with full line-item drill-down proof.

Key reconciliation invariants:
1. Order <-> Payment deduplication: when an Order connects to a Payment via a
   `settles`/`pays` edge (e.g. Stripe invoice + payment mirror) or via matching
   `invoice_id` / `order_id` properties, they collapse into ONE reconciled
   transaction so neither Revenue nor Unpaid AR is ever double-counted.
2. Customer attribution via graph edges: resolves the owning Customer through
   `places` (Customer -> Order) and `pays` (Customer -> Payment) edges, not just
   `Customer.balance`, so open/overdue invoices roll up accurately per customer.
3. Every headline metric carries `line_items` citing exact `node_id`, source
   system(s), status, and dollar/unit contribution for clickable audit proof.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from ..core.store import list_all

_PAID_STATUSES = {"paid", "settled", "closed won", "closedwon", "succeeded", "completed", "won"}
_OPEN_STATUSES = {"open", "unpaid", "pending", "overdue", "past_due", "invoiced", "draft_invoice", "partially_paid"}
_OVERDUE_STATUSES = {"overdue", "past_due"}
_EXCLUDED_STATUSES = {
    "void", "voided", "canceled", "cancelled", "refunded", "uncollectible",
    "closed lost", "closedlost", "closed_lost", "lost", "draft", "deleted", "failed",
}
_REFUND_STATUSES = {"refunded", "refund", "credit", "credit_note", "reversed", "chargeback"}
_FX_TO_USD = {
    "USD": 1.0, "INR": 0.012, "EUR": 1.08, "GBP": 1.27, "CAD": 0.73,
    "AUD": 0.65, "SGD": 0.74, "AED": 0.27, "JPY": 0.0067,
}
_ITEM_DATE_FIELDS = ("created_at", "date", "order_date", "invoice_date", "last_observed")


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        return float(v)
    except (ValueError, TypeError):
        return None


def _cur(v: Any) -> str:
    return str(v or "USD").strip().upper() or "USD"


def _fx(v: float, currency: str) -> float:
    return round(v * _FX_TO_USD.get(_cur(currency), 1.0), 2)


def _parse_date(v: Any) -> date | None:
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    try:
        if "T" in s or " " in s:
            return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
        return date.fromisoformat(s[:10])
    except (ValueError, TypeError):
        return None


def _paid_from_props(props: dict, amount: float, status: str) -> float:
    """Resolve already-collected cash on a node, honoring amount_paid / amount_due."""
    amt_r = round(amount, 2)
    explicit = _num(props.get("amount_paid"))
    if explicit is not None:
        return round(min(max(explicit, 0.0), amt_r), 2)
    due = _num(props.get("amount_due"))
    if due is not None and due > 0 and status not in _PAID_STATUSES:
        return round(min(max(amt_r - due, 0.0), amt_r), 2)
    return amt_r if status in _PAID_STATUSES else 0.0


def node_systems(n: dict) -> list[str]:
    sys_list = [str(s).strip().lower() for s in (n.get("source_systems") or []) if str(s).strip()]
    if sys_list:
        return sorted(set(sys_list))
    docs = n.get("source_docs") or []
    out = []
    for d in docs:
        ds = str(d)
        if ds.startswith("connector:"):
            parts = ds.split(":")
            if len(parts) >= 2 and parts[1]:
                out.append(parts[1].strip().lower())
    return sorted(set(out)) or ["core"]


def compute_ledger(
    all_nodes: list[dict],
    all_edges: list[dict],
    integrations: list[dict] | None = None,
    *,
    system: str = "all",
    entity_type: str = "all",
) -> dict:
    """Build reconciled Revenue, Unpaid AR, Margin, and Stock Cover with line-item proof."""
    sys_f = (system or "all").strip().lower()
    type_f = (entity_type or "all").strip().lower()

    by_id = {n["id"]: n for n in (all_nodes or []) if n.get("id")}

    # Build graph attribution maps on the FULL tenant graph so filtered subsets still know
    # their owning Customer and Order<->Payment settlement links!
    order_to_payments: dict[str, list[str]] = {}
    payment_to_orders: dict[str, list[str]] = {}
    tx_to_customer: dict[str, dict] = {}
    customer_to_txs: dict[str, set[str]] = {}

    def _add_link(oid: str, pid: str) -> None:
        if oid not in by_id or pid not in by_id:
            return
        lst = order_to_payments.setdefault(oid, [])
        if pid not in lst:
            lst.append(pid)
        plst = payment_to_orders.setdefault(pid, [])
        if oid not in plst:
            plst.append(oid)

    for e in all_edges or []:
        s_id = e.get("source_node")
        t_id = e.get("target_node")
        rel = str(e.get("type") or "").strip().lower()
        sn = by_id.get(s_id)
        tn = by_id.get(t_id)
        if not sn or not tn:
            continue
        st = str(sn.get("type") or "").lower()
        tt = str(tn.get("type") or "").lower()
        if st == "order" and tt == "payment":
            _add_link(s_id, t_id)
        elif st == "payment" and tt == "order":
            _add_link(t_id, s_id)
        elif st == "customer" and tt in ("order", "payment"):
            tx_to_customer[t_id] = sn
            customer_to_txs.setdefault(s_id, set()).add(t_id)
        elif tt == "customer" and st in ("order", "payment"):
            tx_to_customer[s_id] = tn
            customer_to_txs.setdefault(t_id, set()).add(s_id)

    # Property-level Order <-> Payment links (invoice_id / order_id), deduplicated against graph edges.
    all_order_nodes = [n for n in (all_nodes or []) if str(n.get("type") or "").lower() == "order"]
    all_payment_nodes = [n for n in (all_nodes or []) if str(n.get("type") or "").lower() == "payment"]
    pay_by_key: dict[str, list[str]] = {}
    for n in all_payment_nodes:
        p = n.get("properties") or {}
        for k in (p.get("invoice_id"), n.get("name"), n["id"]):
            key = str(k or "").strip()
            if key:
                pay_by_key.setdefault(key, []).append(n["id"])
    ord_by_key: dict[str, list[str]] = {}
    for n in all_order_nodes:
        p = n.get("properties") or {}
        for k in (p.get("invoice_id"), p.get("order_id"), n.get("name"), n["id"]):
            key = str(k or "").strip()
            if key:
                ord_by_key.setdefault(key, []).append(n["id"])
    for n in all_order_nodes:
        inv = str((n.get("properties") or {}).get("invoice_id") or "").strip()
        if inv:
            for pid in pay_by_key.get(inv, []):
                _add_link(n["id"], pid)
    for n in all_payment_nodes:
        p = n.get("properties") or {}
        for key_val in (p.get("order_id"), p.get("invoice_id")):
            key = str(key_val or "").strip()
            if key:
                for oid in ord_by_key.get(key, []):
                    _add_link(oid, n["id"])

    def _matches_filter(n: dict) -> bool:
        if sys_f != "all" and sys_f not in node_systems(n):
            return False
        if type_f != "all" and str(n.get("type") or "").lower() != type_f:
            return False
        return True

    filtered_nodes = [n for n in (all_nodes or []) if _matches_filter(n)]
    filtered_ids = {n["id"] for n in filtered_nodes}
    filtered_edges = [
        e for e in (all_edges or [])
        if e.get("source_node") in filtered_ids or e.get("target_node") in filtered_ids
    ]

    # ------------------------------------------------------------------
    # 1 & 2. Reconciled Transactions -> Revenue + Unpaid AR (Zero double counting!)
    # ------------------------------------------------------------------
    revenue_items: list[dict] = []
    ar_items: list[dict] = []
    cost_items: list[dict] = []
    consumed_payment_ids: set[str] = set()
    customer_ar_from_tx: dict[str, list[tuple[float, str]]] = {}
    currencies_seen: set[str] = set()

    def _track_currency(c: Any) -> str:
        c = _cur(c)
        currencies_seen.add(c)
        return c

    def _resolve_customer(node: dict, paired_ids: list[str]) -> tuple[str | None, str]:
        if node["id"] in tx_to_customer:
            c = tx_to_customer[node["id"]]
            return c["id"], str(c.get("name") or "Customer")
        for pid in paired_ids:
            if pid in tx_to_customer:
                c = tx_to_customer[pid]
                return c["id"], str(c.get("name") or "Customer")
        p = node.get("properties") or {}
        if p.get("customer_id"):
            return None, str(p["customer_id"])
        return None, "Unassigned Account"

    # Pass A: Process Order nodes (billing/paired orders first so CRM deals with identical
    # customer + amount merge into the same reconciled transaction instead of double-counting!)
    _CRM_SYSTEMS = {"zoho_crm", "hubspot", "salesforce"}
    order_nodes = [n for n in filtered_nodes if str(n.get("type") or "").lower() == "order"]
    order_nodes.sort(
        key=lambda n: (
            0 if order_to_payments.get(n["id"]) else 1,
            1 if set(node_systems(n)).issubset(_CRM_SYSTEMS) else 0,
            str(n.get("id") or ""),
        )
    )
    seen_customer_amount: dict[tuple[str, float], dict] = {}

    for n in order_nodes:
        p = n.get("properties") or {}
        amt = _num(p.get("revenue"))
        if amt is None:
            amt = _num(p.get("amount"))
        if amt is None:
            continue
        amt_r = round(amt, 2)
        status = str(p.get("status") or p.get("stage") or "open").strip().lower()
        linked_pids = order_to_payments.get(n["id"], [])

        if amt < 0:
            if status in _REFUND_STATUSES or p.get("is_refund") or p.get("credit_note"):
                cust_id, cust_name = _resolve_customer(n, linked_pids)
                cur = _track_currency(p.get("currency"))
                revenue_items.append({
                    "id": n["id"],
                    "node_id": n["id"],
                    "payment_node_id": None,
                    "payment_node_ids": [],
                    "ref": str(n.get("name") or n["id"][:8]),
                    "order_ref": str(n.get("name") or ""),
                    "customer_id": cust_id,
                    "customer_name": cust_name,
                    "amount": amt_r,
                    "paid_amount": amt_r,
                    "unpaid_amount": 0.0,
                    "overdue_amount": 0.0,
                    "status": status,
                    "currency": cur,
                    "systems": node_systems(n),
                    "source_type": "credit_note",
                })
            continue
        if amt == 0 or status in _EXCLUDED_STATUSES:
            continue

        # Pair exact-match payments first, then partial payments until the order is settled.
        exact_payments: list[tuple[str, dict, str, float]] = []
        partial_payments: list[tuple[str, dict, str, float]] = []
        for pid in linked_pids:
            if pid in consumed_payment_ids:
                continue
            pnode = by_id.get(pid)
            if not pnode:
                continue
            pp = pnode.get("properties") or {}
            pstat = str(pp.get("status") or pp.get("stage") or "paid").strip().lower()
            if pstat in _EXCLUDED_STATUSES:
                continue
            pamt = _num(pp.get("amount"))
            if pamt is None:
                pamt = _num(pp.get("revenue"))
            if pamt is None or pamt <= 0:
                continue
            if abs(pamt - amt) < 0.01:
                exact_payments.append((pid, pnode, pstat, pamt))
            elif pamt <= amt + 0.01:
                partial_payments.append((pid, pnode, pstat, pamt))
        partial_payments.sort(key=lambda x: x[3], reverse=True)
        paired_payments: list[tuple[str, dict, str, float]] = []
        settled = 0.0
        if exact_payments:
            paired_payments = [exact_payments[0]]
        else:
            for cand in partial_payments:
                if settled >= amt - 0.01:
                    break
                paired_payments.append(cand)
                settled += cand[3]
        for pid, _, _, _ in paired_payments:
            consumed_payment_ids.add(pid)

        primary_payment = paired_payments[0][1] if paired_payments else None
        if exact_payments and paired_payments:
            pstat = paired_payments[0][2]
            if pstat in _PAID_STATUSES or pstat in _OPEN_STATUSES:
                status = pstat

        cust_id, cust_name = _resolve_customer(n, [pid for pid, _, _, _ in paired_payments] or linked_pids)
        systems = sorted(
            set(node_systems(n) + [s for _, pn, _, _ in paired_payments for s in node_systems(pn)])
        )
        cur = _track_currency(p.get("currency"))

        # Cross-system deduplication: if a CRM deal (Zoho/HubSpot/Salesforce) mirrors an already
        # billed Stripe/ERP Order for the exact same customer & exact same amount, merge provenance!
        if cust_id and not paired_payments and set(systems).issubset(_CRM_SYSTEMS):
            dedup_key = (cust_id, amt_r)
            if dedup_key in seen_customer_amount:
                existing = seen_customer_amount[dedup_key]
                existing["systems"] = sorted(set(existing["systems"] + systems))
                existing["crm_deal_node_id"] = n["id"]
                continue

        paired_paid = sum(
            _paid_from_props(pn.get("properties") or {}, pamt, pstat)
            for _, pn, pstat, pamt in paired_payments
        )
        ord_explicit_paid = _num(p.get("amount_paid"))
        ord_explicit_due = _num(p.get("amount_due"))
        if paired_payments and ord_explicit_paid is None and ord_explicit_due is None:
            raw_paid = paired_paid
        else:
            order_paid = _paid_from_props(p, amt, status)
            raw_paid = max(order_paid, paired_paid) if paired_payments else order_paid
        paid_r = round(min(max(raw_paid, 0.0), amt_r), 2)
        unpaid_r = round(amt_r - paid_r, 2)
        if unpaid_r <= 0:
            status = "paid"
        elif 0 < paid_r < amt_r and status in _PAID_STATUSES:
            status = "partially_paid"
        is_open = unpaid_r > 0
        is_overdue = is_open and status in _OVERDUE_STATUSES

        ref_label = str(primary_payment.get("name") if primary_payment else (n.get("name") or n["id"][:8]))
        item = {
            "id": primary_payment["id"] if primary_payment else n["id"],
            "node_id": n["id"],
            "payment_node_id": primary_payment["id"] if primary_payment else None,
            "payment_node_ids": [pid for pid, _, _, _ in paired_payments],
            "ref": ref_label,
            "order_ref": str(n.get("name") or ""),
            "customer_id": cust_id,
            "customer_name": cust_name,
            "amount": amt_r,
            "paid_amount": paid_r,
            "unpaid_amount": unpaid_r if is_open else 0.0,
            "overdue_amount": unpaid_r if is_overdue else 0.0,
            "status": status,
            "currency": cur,
            "systems": systems,
            "source_type": "invoice" if primary_payment else "order",
        }
        revenue_items.append(item)
        if cust_id:
            seen_customer_amount.setdefault((cust_id, amt_r), item)
        if is_open:
            ar_items.append(item)
            if cust_id:
                customer_ar_from_tx.setdefault(cust_id, []).append((item["unpaid_amount"], cur))

    # Pass B: Process Payment / Receivables nodes NOT already paired with an Order
    for n in filtered_nodes:
        if str(n.get("type") or "").lower() != "payment":
            continue
        if n["id"] in consumed_payment_ids:
            continue
        p = n.get("properties") or {}
        linked_oids = payment_to_orders.get(n["id"], [])
        cust_id, cust_name = _resolve_customer(n, linked_oids)
        systems = node_systems(n)
        status = str(p.get("status") or p.get("stage") or "paid").strip().lower()

        # Case B1: Aggregate Receivables node with explicit `outstanding` / `overdue` (e.g. Acme Receivables)
        outstanding = _num(p.get("outstanding"))
        overdue = _num(p.get("overdue")) or 0.0
        if outstanding is not None and outstanding > 0:
            if status in _EXCLUDED_STATUSES:
                continue
            out_r = round(outstanding, 2)
            cur = _track_currency(p.get("currency"))
            item = {
                "id": n["id"],
                "node_id": n["id"],
                "payment_node_id": n["id"],
                "payment_node_ids": [n["id"]],
                "ref": str(n.get("name") or "Receivables"),
                "order_ref": "",
                "customer_id": cust_id,
                "customer_name": cust_name,
                "amount": out_r,
                "paid_amount": 0.0,
                "unpaid_amount": out_r,
                "overdue_amount": round(min(overdue, out_r), 2) if overdue > 0 else 0.0,
                "status": "overdue" if overdue > 0 else status,
                "currency": cur,
                "systems": systems,
                "source_type": "receivable_ledger",
            }
            revenue_items.append(item)
            ar_items.append(item)
            if cust_id:
                customer_ar_from_tx.setdefault(cust_id, []).append((out_r, cur))
            continue

        # Case B2: Standalone Payment / Invoice node (no matching Order)
        amt = _num(p.get("amount"))
        if amt is None:
            amt = _num(p.get("revenue"))
        if amt is None:
            continue
        amt_r = round(amt, 2)
        if amt < 0:
            if status in _REFUND_STATUSES or p.get("is_refund") or p.get("credit_note"):
                cur = _track_currency(p.get("currency"))
                revenue_items.append({
                    "id": n["id"],
                    "node_id": n["id"],
                    "payment_node_id": n["id"],
                    "payment_node_ids": [n["id"]],
                    "ref": str(n.get("name") or n["id"][:8]),
                    "order_ref": "",
                    "customer_id": cust_id,
                    "customer_name": cust_name,
                    "amount": amt_r,
                    "paid_amount": amt_r,
                    "unpaid_amount": 0.0,
                    "overdue_amount": 0.0,
                    "status": status,
                    "currency": cur,
                    "systems": systems,
                    "source_type": "credit_note",
                })
            continue
        if amt == 0 or status in _EXCLUDED_STATUSES:
            continue

        cur = _track_currency(p.get("currency"))
        paid_r = round(min(max(_paid_from_props(p, amt, status), 0.0), amt_r), 2)
        unpaid_r = round(amt_r - paid_r, 2)
        if unpaid_r <= 0:
            status = "paid"
        elif 0 < paid_r < amt_r and status in _PAID_STATUSES:
            status = "partially_paid"
        is_overdue = unpaid_r > 0 and status in _OVERDUE_STATUSES
        item = {
            "id": n["id"],
            "node_id": n["id"],
            "payment_node_id": n["id"],
            "payment_node_ids": [n["id"]],
            "ref": str(n.get("name") or n["id"][:8]),
            "order_ref": str(p.get("invoice_id") or ""),
            "customer_id": cust_id,
            "customer_name": cust_name,
            "amount": amt_r,
            "paid_amount": paid_r,
            "unpaid_amount": unpaid_r,
            "overdue_amount": unpaid_r if is_overdue else 0.0,
            "status": status,
            "currency": cur,
            "systems": systems,
            "source_type": "payment",
        }
        revenue_items.append(item)
        if unpaid_r > 0:
            ar_items.append(item)
            if cust_id:
                customer_ar_from_tx.setdefault(cust_id, []).append((unpaid_r, cur))

    # Explicit Cost nodes first (their currency participates in multi-currency detection)
    for n in filtered_nodes:
        if str(n.get("type") or "").lower() == "cost":
            p = n.get("properties") or {}
            cv = _num(p.get("total")) or _num(p.get("production")) or _num(p.get("amount")) or _num(p.get("cost"))
            if cv is not None and cv > 0:
                cost_items.append({
                    "node_id": n["id"],
                    "name": str(n.get("name") or "Cost"),
                    "category": "explicit_cost",
                    "amount": round(cv, 2),
                    "currency": _track_currency(p.get("currency")),
                    "systems": node_systems(n),
                    "detail": "Explicit cost ledger node",
                })

    # Customer balances with currency also participate in reporting-currency detection
    for n in filtered_nodes:
        if str(n.get("type") or "").lower() == "customer":
            bal = _num((n.get("properties") or {}).get("balance"))
            if bal is not None and bal > 0:
                _track_currency((n.get("properties") or {}).get("currency"))

    currencies_detected = sorted(currencies_seen) or ["USD"]
    multi_currency = len(currencies_detected) > 1
    reporting_currency = "USD" if multi_currency else currencies_detected[0]

    # Pass C: Customer.balance delta above open invoices already attributed to that customer
    for n in filtered_nodes:
        if str(n.get("type") or "").lower() != "customer":
            continue
        p = n.get("properties") or {}
        bal = _num(p.get("balance"))
        if bal is None or bal <= 0:
            continue
        cust_cur = _cur(p.get("currency"))
        tx_ar = sum(_fx(a, c) if multi_currency else a for a, c in customer_ar_from_tx.get(n["id"], []))
        bal_norm = _fx(bal, cust_cur) if multi_currency else bal
        delta = round(max(0.0, bal_norm - tx_ar), 2)
        if delta <= 0:
            continue
        item = {
            "id": f"bal:{n['id']}",
            "node_id": n["id"],
            "payment_node_id": None,
            "payment_node_ids": [],
            "ref": f"{n.get('name')} account balance",
            "order_ref": "",
            "customer_id": n["id"],
            "customer_name": str(n.get("name") or "Customer"),
            "amount": delta,
            "paid_amount": 0.0,
            "unpaid_amount": delta,
            "overdue_amount": 0.0,
            "status": "open",
            "currency": reporting_currency,
            "systems": node_systems(n),
            "source_type": "customer_balance",
        }
        revenue_items.append(item)
        ar_items.append(item)

    # Fallback: explicit Revenue node only if zero order/payment transactions exist
    if not revenue_items:
        for n in filtered_nodes:
            if str(n.get("type") or "").lower() == "revenue":
                p = n.get("properties") or {}
                rv = _num(p.get("total")) or _num(p.get("revenue")) or _num(p.get("amount"))
                if rv and rv > 0:
                    cur = _track_currency(p.get("currency"))
                    revenue_items.append({
                        "id": n["id"],
                        "node_id": n["id"],
                        "payment_node_id": None,
                        "payment_node_ids": [],
                        "ref": str(n.get("name") or "Revenue"),
                        "order_ref": "",
                        "customer_id": None,
                        "customer_name": "Booked Revenue",
                        "amount": round(rv, 2),
                        "paid_amount": round(rv, 2),
                        "unpaid_amount": 0.0,
                        "overdue_amount": 0.0,
                        "status": "settled",
                        "currency": cur,
                        "systems": node_systems(n),
                        "source_type": "revenue_summary",
                    })

    currencies_detected = sorted(currencies_seen) or ["USD"]
    multi_currency = len(currencies_detected) > 1
    reporting_currency = "USD" if multi_currency else currencies_detected[0]

    # Native-currency breakdown before any FX normalization
    by_currency: dict[str, dict] = {}

    def _cur_bucket(c: Any) -> dict:
        return by_currency.setdefault(
            _cur(c),
            {"total_revenue": 0.0, "paid_amount": 0.0, "unpaid_ar": 0.0, "total_cost": 0.0, "transaction_count": 0},
        )

    for it in revenue_items:
        b = _cur_bucket(it.get("currency"))
        b["total_revenue"] = round(b["total_revenue"] + it["amount"], 2)
        b["paid_amount"] = round(b["paid_amount"] + it["paid_amount"], 2)
        b["transaction_count"] += 1
    for it in ar_items:
        b = _cur_bucket(it.get("currency"))
        b["unpaid_ar"] = round(b["unpaid_ar"] + it["unpaid_amount"], 2)
    for ci in cost_items:
        b = _cur_bucket(ci.get("currency"))
        b["total_cost"] = round(b["total_cost"] + ci["amount"], 2)

    # Normalize all monetary items to USD when multiple currencies are present, while
    # preserving the exact invariant amount == paid_amount + unpaid_amount.
    if multi_currency:
        seen_item_ids: set[int] = set()
        for it in revenue_items + ar_items:
            if id(it) in seen_item_ids:
                continue
            seen_item_ids.add(id(it))
            rate = _FX_TO_USD.get(_cur(it.get("currency")), 1.0)
            if rate == 1.0:
                continue
            amt_r = round(it["amount"] * rate, 2)
            if amt_r < 0:
                paid_r, unpaid_r, overdue_r = amt_r, 0.0, 0.0
            else:
                paid_r = round(min(max(it["paid_amount"] * rate, 0.0), amt_r), 2)
                unpaid_r = round(amt_r - paid_r, 2)
                overdue_r = round(min(it["overdue_amount"] * rate, unpaid_r), 2)
            it.update(
                amount=amt_r, paid_amount=paid_r, unpaid_amount=unpaid_r,
                overdue_amount=overdue_r, currency="USD",
            )
        for ci in cost_items:
            rate = _FX_TO_USD.get(_cur(ci.get("currency")), 1.0)
            if rate != 1.0:
                ci["amount"] = round(ci["amount"] * rate, 2)
                ci["currency"] = "USD"

    revenue_items.sort(key=lambda x: x["amount"], reverse=True)
    ar_items.sort(key=lambda x: x["unpaid_amount"], reverse=True)

    total_revenue = round(sum(x["amount"] for x in revenue_items), 2)
    collected_revenue = round(sum(x["paid_amount"] for x in revenue_items), 2)
    open_billed_revenue = round(sum(x["unpaid_amount"] for x in revenue_items), 2)

    total_unpaid_ar = round(sum(x["unpaid_amount"] for x in ar_items), 2)
    total_overdue_ar = round(sum(x["overdue_amount"] for x in ar_items), 2)

    # Observed transaction/observation span in days (aligns daily COGS to the revenue period)
    observed_dates: set[date] = set()
    for it in revenue_items:
        n = by_id.get(it.get("node_id"))
        if not n:
            continue
        p = n.get("properties") or {}
        for f in _ITEM_DATE_FIELDS:
            d = _parse_date(p.get(f))
            if d is not None:
                observed_dates.add(d)
        d = _parse_date(n.get("last_observed"))
        if d is not None:
            observed_dates.add(d)
    if observed_dates:
        observed_span_days = max(1, (max(observed_dates) - min(observed_dates)).days + 1)
    else:
        observed_span_days = 1

    # Roll up Unpaid AR per customer (single canonical ranking across Dashboard, Analytics, Graph & AI!)
    by_cust_map: dict[str, dict] = {}
    for it in ar_items:
        ckey = it["customer_id"] or f"name:{it['customer_name']}"
        entry = by_cust_map.setdefault(
            ckey,
            {
                "customer_id": it["customer_id"],
                "customer_name": it["customer_name"],
                "total_unpaid": 0.0,
                "overdue": 0.0,
                "invoice_count": 0,
                "systems": set(),
                "items": [],
            },
        )
        entry["total_unpaid"] = round(entry["total_unpaid"] + it["unpaid_amount"], 2)
        entry["overdue"] = round(entry["overdue"] + it["overdue_amount"], 2)
        entry["invoice_count"] += 1
        entry["systems"].update(it["systems"])
        entry["items"].append({
            "node_id": it["node_id"],
            "ref": it["ref"],
            "amount": it["unpaid_amount"],
            "status": it["status"],
            "systems": it["systems"],
            "source_type": it["source_type"],
        })

    ar_by_customer = sorted(
        [
            {**v, "systems": sorted(v["systems"])}
            for v in by_cust_map.values()
        ],
        key=lambda x: x["total_unpaid"],
        reverse=True,
    )

    # ------------------------------------------------------------------
    # 3. Reconciled Gross Margin (Revenue vs. Observed Cost / Production COGS)
    # ------------------------------------------------------------------
    cost_basis = "explicit_cost_nodes" if cost_items else "production_run_rate"
    if not cost_items:
        span_scale = max(1, min(30, observed_span_days))
        # Derive direct production COGS from active Production lines (unit_cost * daily_output * days)
        for n in filtered_nodes:
            if str(n.get("type") or "").lower() == "production":
                p = n.get("properties") or {}
                uc = _num(p.get("unit_cost"))
                out = _num(p.get("daily_output"))
                if uc is not None and out is not None and uc > 0 and out > 0:
                    line_cost = round(uc * out * span_scale, 2)
                    cost_items.append({
                        "node_id": n["id"],
                        "name": str(n.get("name") or "Production Line"),
                        "category": "daily_production_cogs",
                        "amount": line_cost,
                        "currency": reporting_currency,
                        "unit_cost": uc,
                        "daily_output": out,
                        "systems": node_systems(n),
                        "detail": f"{out:g} units/day × ${uc:g}/unit × {span_scale:d}d",
                    })
        if not cost_items:
            # Fallback: material daily burn cost (unit_cost * daily_burn_rate * days)
            cost_basis = "material_burn_cogs"
            for n in filtered_nodes:
                if str(n.get("type") or "").lower() == "material":
                    p = n.get("properties") or {}
                    uc = _num(p.get("unit_cost"))
                    burn = _num(p.get("daily_burn_rate"))
                    if uc is not None and burn is not None and uc > 0 and burn > 0:
                        cost_items.append({
                            "node_id": n["id"],
                            "name": str(n.get("name") or "Material"),
                            "category": "material_burn",
                            "amount": round(uc * burn * span_scale, 2),
                            "currency": reporting_currency,
                            "systems": node_systems(n),
                            "detail": f"{burn:g} units/day × ${uc:g}/unit × {span_scale:d}d",
                        })
        derived_total = round(sum(x["amount"] for x in cost_items), 2)
        cap = round(total_revenue * 0.95, 2)
        if total_revenue > 0 and derived_total > cap:
            ratio = cap / derived_total if derived_total > 0 else 0.0
            for ci in cost_items:
                ci["amount"] = round(ci["amount"] * ratio, 2)
            drift = round(cap - sum(ci["amount"] for ci in cost_items), 2)
            if drift and cost_items:
                cost_items[0]["amount"] = round(cost_items[0]["amount"] + drift, 2)

    cost_items.sort(key=lambda x: x["amount"], reverse=True)
    total_cost = round(sum(x["amount"] for x in cost_items), 2)
    gross_margin = round(total_revenue - total_cost, 2)
    margin_pct = round((gross_margin / total_revenue) * 100.0, 1) if total_revenue > 0 else 0.0

    # ------------------------------------------------------------------
    # 4. Reconciled Stock Cover (Inventory, Material & Product line items)
    # ------------------------------------------------------------------
    stock_items: list[dict] = []
    for n in filtered_nodes:
        t = str(n.get("type") or "").lower()
        if t not in ("inventory", "material", "product"):
            continue
        p = n.get("properties") or {}
        stk = _num(p.get("stock_units"))
        if stk is None:
            stk = _num(p.get("available"))
        if stk is None:
            continue
        burn = _num(p.get("daily_burn_rate"))
        cov = _num(p.get("days_of_cover"))
        if cov is None and burn is not None and burn > 0:
            cov = round(stk / burn, 1)
        reorder = _num(p.get("reorder_point"))
        if reorder is None:
            reorder = _num(p.get("reorder_level"))

        if stk <= 0 or (cov is not None and cov <= 3):
            st_label = "critical"
        elif (cov is not None and cov < 5) or (reorder is not None and stk < reorder):
            st_label = "low"
        else:
            st_label = "healthy"

        stock_items.append({
            "node_id": n["id"],
            "name": str(n.get("name") or n["id"][:8]),
            "type": str(n.get("type") or "Inventory"),
            "systems": node_systems(n),
            "stock_units": round(stk, 1),
            "daily_burn_rate": round(burn, 1) if burn is not None else None,
            "days_of_cover": round(cov, 1) if cov is not None else None,
            "reorder_point": round(reorder, 1) if reorder is not None else None,
            "unit_cost": _num(p.get("unit_cost")) or _num(p.get("unit_price")),
            "status": st_label,
        })

    # Sort critical items with tracked days_of_cover first so critical_item matches min_days_cover,
    # followed by zero-stock catalog SKUs, then low-buffer and healthy items.
    stock_items.sort(
        key=lambda x: (
            0 if (x["status"] == "critical" and x["days_of_cover"] is not None)
            else (1 if x["status"] == "critical" else (2 if x["status"] == "low" else 3)),
            x["days_of_cover"] if x["days_of_cover"] is not None else 9999.0,
            x["stock_units"],
        )
    )
    total_units = round(sum(x["stock_units"] for x in stock_items), 1)
    cover_vals = [x["days_of_cover"] for x in stock_items if x["days_of_cover"] is not None]
    avg_cover = round(sum(cover_vals) / len(cover_vals), 1) if cover_vals else None
    min_cover = round(min(cover_vals), 1) if cover_vals else None
    low_buffer_items = [x for x in stock_items if x["status"] in ("critical", "low")]
    critical_item = low_buffer_items[0] if low_buffer_items else (stock_items[0] if stock_items else None)

    # Operational counts & lead times
    lead_times = []
    suppliers = 0
    customers = 0
    for n in filtered_nodes:
        t = str(n.get("type") or "").lower()
        p = n.get("properties") or {}
        if t in ("supplier", "vendor"):
            suppliers += 1
            lt = _num(p.get("lead_time_days"))
            if lt is None:
                lt = _num(p.get("lead_time"))
            if lt is not None and lt > 0:
                lead_times.append(lt)
        elif t == "customer":
            customers += 1
    avg_lead = round(sum(lead_times) / len(lead_times), 1) if lead_times else 0.0

    return {
        "currency": reporting_currency,
        "currencies_detected": currencies_detected,
        "by_currency": by_currency,
        "kpis": {
            "currency": reporting_currency,
            "total_revenue": total_revenue,
            "paid_revenue": collected_revenue,
            "open_billed_revenue": open_billed_revenue,
            "unpaid_ar": total_unpaid_ar,
            "overdue_ar": total_overdue_ar,
            "gross_margin": gross_margin,
            "margin_pct": margin_pct,
            "total_cost": total_cost,
            "cost_basis": cost_basis,
            "inventory_units": total_units,
            "avg_stock_cover_days": avg_cover,
            "min_stock_cover_days": min_cover,
            "low_stock_items": len(low_buffer_items),
            "avg_lead_time_days": avg_lead,
            "active_orders": len(revenue_items),
            "unpaid_accounts": len(ar_by_customer),
            "customer_count": customers,
            "supplier_count": suppliers,
            "entity_count": len(filtered_nodes),
            "edge_count": len(filtered_edges),
            "connected_systems": len(integrations or []),
        },
        "revenue": {
            "total": total_revenue,
            "collected": collected_revenue,
            "open": open_billed_revenue,
            "transaction_count": len(revenue_items),
            "observed_span_days": observed_span_days,
            "line_items": revenue_items,
        },
        "unpaid_ar": {
            "total": total_unpaid_ar,
            "overdue": total_overdue_ar,
            "account_count": len(ar_by_customer),
            "invoice_count": len(ar_items),
            "highest_customer": ar_by_customer[0] if ar_by_customer else None,
            "by_customer": ar_by_customer,
            "line_items": ar_items,
        },
        "margin": {
            "gross_margin": gross_margin,
            "margin_pct": margin_pct,
            "revenue_total": total_revenue,
            "cost_total": total_cost,
            "cost_basis": cost_basis,
            "line_items": cost_items,
        },
        "stock_cover": {
            "total_units": total_units,
            "avg_days_cover": avg_cover,
            "min_days_cover": min_cover,
            "low_buffer_count": len(low_buffer_items),
            "critical_item": critical_item,
            "line_items": stock_items,
        },
    }


def build_ledger(ctx: dict, *, system: str = "all", entity_type: str = "all") -> dict:
    """Tenant-scoped entry point used by Dashboard, Analytics, Graph Inspector, and AI Copilot."""
    nodes = list_all("nodes", ctx)
    edges = list_all("edges", ctx)
    integrations = list_all("integrations", ctx)
    return compute_ledger(nodes, edges, integrations, system=system, entity_type=entity_type)


def entity_ledger_summary(ctx: dict, node_id: str) -> dict:
    """Return reconciled financial & stock-cover facts for a single selected Graph node."""
    nodes = list_all("nodes", ctx)
    edges = list_all("edges", ctx)
    integrations = list_all("integrations", ctx)
    ledger = compute_ledger(nodes, edges, integrations)
    node = next((n for n in nodes if n.get("id") == node_id), None)
    if not node:
        return {"found": False}

    t = str(node.get("type") or "").lower()
    rev_rows = [
        r for r in ledger["revenue"]["line_items"]
        if r.get("node_id") == node_id
        or r.get("payment_node_id") == node_id
        or node_id in (r.get("payment_node_ids") or [])
        or r.get("crm_deal_node_id") == node_id
        or r.get("customer_id") == node_id
    ]
    ar_rows = [
        r for r in ledger["unpaid_ar"]["line_items"]
        if r.get("node_id") == node_id
        or r.get("payment_node_id") == node_id
        or node_id in (r.get("payment_node_ids") or [])
        or r.get("crm_deal_node_id") == node_id
        or r.get("customer_id") == node_id
    ]
    cost_rows = [c for c in ledger["margin"]["line_items"] if c.get("node_id") == node_id]
    stock_row = next((s for s in ledger["stock_cover"]["line_items"] if s.get("node_id") == node_id), None)

    return {
        "found": True,
        "node_id": node_id,
        "name": node.get("name"),
        "type": node.get("type"),
        "booked_revenue": round(sum(r["amount"] for r in rev_rows), 2),
        "collected_revenue": round(sum(r["paid_amount"] for r in rev_rows), 2),
        "unpaid_ar": round(sum(r["unpaid_amount"] for r in ar_rows), 2),
        "overdue_ar": round(sum(r["overdue_amount"] for r in ar_rows), 2),
        "cost_contribution": round(sum(c["amount"] for c in cost_rows), 2),
        "stock_cover": stock_row,
        "transactions": rev_rows[:10],
        "open_receivables": ar_rows[:10],
        "workspace_totals": {
            "total_revenue": ledger["kpis"]["total_revenue"],
            "unpaid_ar": ledger["kpis"]["unpaid_ar"],
            "gross_margin": ledger["kpis"]["gross_margin"],
            "margin_pct": ledger["kpis"]["margin_pct"],
            "min_stock_cover_days": ledger["kpis"]["min_stock_cover_days"],
        },
        "entity_role": t,
    }
