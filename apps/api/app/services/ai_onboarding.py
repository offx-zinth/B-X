"""AI-Assisted Schema Onboarding, Messy Format Normalization & Fuzzy Entity Resolution.

Turns arbitrary, non-standard exports/payloads from disconnected company apps
(Tally, Excel, custom WMS JSON, Razorpay/bank statements, legacy ERP dumps,
cryptic webhooks) into a human-reviewable B-X Nexus ontology mapping plan,
fuzzy cross-app entity merge proposals, and compiled graph updates.

Governance invariant:
- `analyze_payload(...)` is strictly READ-ONLY (never mutates the graph).
- `apply_plan(...)` executes ONLY the user-reviewed/approved column mapping
  and approved entity aliases, logging an audit trail and immutable snapshot.
"""
from __future__ import annotations

import csv
import difflib
import io
import json
import os
import re
from typing import Any

from . import ingestion as ing
from .llm import factory as llm_factory

# Canonical B-X target roles users & AI can map any messy source column into.
CANONICAL_FIELDS: dict[str, dict[str, str]] = {
    # Entity identity roles
    "supplier_id": {"label": "Supplier Name / ID", "group": "Entity", "entity": "Supplier", "kind": "str"},
    "material_id": {"label": "Raw Material / Component", "group": "Entity", "entity": "Material", "kind": "str"},
    "machine_id": {"label": "Machine / Equipment", "group": "Entity", "entity": "Machine", "kind": "str"},
    "production_line": {"label": "Production / Assembly Line", "group": "Entity", "entity": "Production", "kind": "str"},
    "product_id": {"label": "Finished Product / SKU", "group": "Entity", "entity": "Product", "kind": "str"},
    "warehouse": {"label": "Warehouse / Hub / Store", "group": "Entity", "entity": "Inventory", "kind": "str"},
    "customer_id": {"label": "Customer / Buyer / Client", "group": "Entity", "entity": "Customer", "kind": "str"},
    "order_id": {"label": "Order / Deal / Consignment", "group": "Entity", "entity": "Order", "kind": "str"},
    "payment_id": {"label": "Payment / Invoice / Txn Ref", "group": "Entity", "entity": "Payment", "kind": "str"},
    "employee_name": {"label": "Employee / Supervisor", "group": "Entity", "entity": "Employee", "kind": "str"},
    # Quantitative & operational properties
    "lead_time_days": {"label": "Lead Time (days)", "group": "Metric", "entity": "Supplier", "kind": "num"},
    "unit_cost": {"label": "Unit Cost / Rate", "group": "Metric", "entity": "Material", "kind": "num"},
    "unit_price": {"label": "Unit Selling Price", "group": "Metric", "entity": "Product", "kind": "num"},
    "reliability": {"label": "Supplier Reliability (0-1)", "group": "Metric", "entity": "Supplier", "kind": "num"},
    "stock_units": {"label": "Stock / Closing Qty", "group": "Metric", "entity": "Inventory", "kind": "num"},
    "daily_burn_rate": {"label": "Daily Usage / Burn Rate", "group": "Metric", "entity": "Material", "kind": "num"},
    "reorder_point": {"label": "Reorder Point", "group": "Metric", "entity": "Inventory", "kind": "num"},
    "days_of_cover": {"label": "Days of Inventory Cover", "group": "Metric", "entity": "Inventory", "kind": "num"},
    "capacity_per_day": {"label": "Daily Machine Capacity", "group": "Metric", "entity": "Machine", "kind": "num"},
    "utilization_pct": {"label": "Machine Utilization (%)", "group": "Metric", "entity": "Machine", "kind": "num"},
    "downtime_hours": {"label": "Downtime (hours)", "group": "Metric", "entity": "Machine", "kind": "num"},
    "daily_output": {"label": "Daily Production Output", "group": "Metric", "entity": "Production", "kind": "num"},
    "defect_rate_pct": {"label": "Defect Rate (%)", "group": "Metric", "entity": "Production", "kind": "num"},
    "quantity": {"label": "Order / Shipped Quantity", "group": "Metric", "entity": "Order", "kind": "num"},
    "revenue": {"label": "Revenue / Deal Value", "group": "Metric", "entity": "Order", "kind": "num"},
    "amount": {"label": "Bill / Invoice / Payment Amount", "group": "Metric", "entity": "Payment", "kind": "num"},
    "aging_days": {"label": "Overdue / Aging Days", "group": "Metric", "entity": "Payment", "kind": "num"},
    "status": {"label": "Status / Settlement State", "group": "Attribute", "entity": "Order", "kind": "str"},
    "stage": {"label": "Pipeline Stage", "group": "Attribute", "entity": "Order", "kind": "str"},
    "email": {"label": "Email", "group": "Attribute", "entity": "Customer", "kind": "str"},
    "location": {"label": "City / Location", "group": "Attribute", "entity": "Supplier", "kind": "str"},
    "industry": {"label": "Industry / Segment", "group": "Attribute", "entity": "Customer", "kind": "str"},
    "category": {"label": "Category", "group": "Attribute", "entity": "Supplier", "kind": "str"},
    "role_title": {"label": "Job Role / Title", "group": "Attribute", "entity": "Employee", "kind": "str"},
    "shift": {"label": "Shift", "group": "Attribute", "entity": "Employee", "kind": "str"},
    "sku": {"label": "SKU / Item Code", "group": "Attribute", "entity": "Product", "kind": "str"},
    "ignore": {"label": "Ignore / Extra Metadata", "group": "Other", "entity": "", "kind": "str"},
}

ENTITY_ROLE_TO_TYPE = {
    "supplier_id": "Supplier",
    "material_id": "Material",
    "machine_id": "Machine",
    "production_line": "Production",
    "product_id": "Product",
    "warehouse": "Inventory",
    "customer_id": "Customer",
    "order_id": "Order",
    "payment_id": "Payment",
    "employee_name": "Employee",
}

# Ordered regex rules matching real-world ERP / Tally / WMS / Bank / Excel headers
_HEADER_RULES: list[tuple[str, str, float, str]] = [
    (r"(party|vendor|supplier|mill|manufacturer)[_.\s-]*(name|id|code|party)?$", "supplier_id", 0.94, "Matches supplier/vendor naming"),
    (r"^(v_nm|vend|sup_nm|supplier)$", "supplier_id", 0.88, "Abbreviated vendor column"),
    (r"(raw[_.\s-]*mat|rm[_.\s-]*(desc|name|id|item)|input[_.\s-]*mat|component|material)[_.\s-]*(name|desc|id)?$", "material_id", 0.94, "Matches raw material / input component"),
    (r"(equip(?:ment)?|machine|press|cnc|asset|rig)[_.\s-]*(tag|id|name|code)?$", "machine_id", 0.93, "Matches shop-floor equipment / machine"),
    (r"(prod[_.\s-]*line|line[_.\s-]*(code|name|id)|assembly[_.\s-]*line|plant[_.\s-]*unit|work[_.\s-]*center)$", "production_line", 0.93, "Matches production line / plant unit"),
    (r"(finished[_.\s-]*sku|product[_.\s-]*(title|name|id)|sku[_.\s-]*(title|name)|item[_.\s-]*(title|name|desc)|goods[_.\s-]*name)$", "product_id", 0.93, "Matches finished product / SKU"),
    (r"(origin[_.\s-]*hub|dispatched[_.\s-]*from|warehouse|wh[_.\s-]*(code|name)|godown|depot|fulfillment[_.\s-]*center)$", "warehouse", 0.93, "Matches warehouse / dispatch hub"),
    (r"(debtor|client|buyer|customer|account|consignee)[_.\s-]*(legal[_.\s-]*name|org[_.\s-]*name|company|name|id)?$", "customer_id", 0.94, "Matches customer / buyer / debtor account"),
    (r"(consignment|dispatch|shipment|linked[_.\s-]*po|po[_.\s-]*no|order|deal)[_.\s-]*(no|num|id|ref|name)?$", "order_id", 0.93, "Matches order / consignment / PO reference"),
    (r"(txn|inv|invoice|receipt|utr|voucher|payment|bill)[_.\s-]*(ref|no|num|id)$", "payment_id", 0.94, "Matches invoice / payment transaction reference"),
    (r"(supervisor|operator|employee|shift[_.\s-]*lead|manager|assignee)[_.\s-]*(name|id)?$", "employee_name", 0.92, "Matches employee / shift supervisor"),
    (r"(lead[_.\s-]*time|lead)[_.\s-]*(days?|wks?|weeks?)?$", "lead_time_days", 0.93, "Matches supplier lead time"),
    (r"(rate|unit[_.\s-]*cost|purchase[_.\s-]*price|cost)[_.\s-]*(inr|usd|rs|eur)?$", "unit_cost", 0.90, "Matches unit cost / rate"),
    (r"(sell|unit)[_.\s-]*(price)[_.\s-]*(inr|usd|rs)?$", "unit_price", 0.90, "Matches selling price"),
    (r"(reliab|on[_.\s-]*time[_.\s-]*pct|otif)", "reliability", 0.90, "Matches supplier reliability"),
    (r"(closing[_.\s-]*(qty|stock)|stock[_.\s-]*(units|qty)|on[_.\s-]*hand|qty[_.\s-]*avail)", "stock_units", 0.92, "Matches closing stock quantity"),
    (r"(daily[_.\s-]*(usage|issue|burn|consumption))", "daily_burn_rate", 0.92, "Matches daily material consumption"),
    (r"(reorder|min[_.\s-]*stock|safety[_.\s-]*stock)", "reorder_point", 0.90, "Matches reorder threshold"),
    (r"(days[_.\s-]*of[_.\s-]*cover|cover[_.\s-]*days|stock[_.\s-]*days)", "days_of_cover", 0.93, "Matches days of inventory cover"),
    (r"(cap|capacity)[_.\s-]*(per[_.\s-]*day|daily)?$", "capacity_per_day", 0.90, "Matches daily capacity"),
    (r"(util|utilization)[_.\s-]*(pct|percent|rate)?$", "utilization_pct", 0.92, "Matches machine utilization %"),
    (r"(downtime|breakdown)[_.\s-]*(hrs|hours)?$", "downtime_hours", 0.90, "Matches downtime hours"),
    (r"(daily[_.\s-]*output|output[_.\s-]*per[_.\s-]*day|throughput)", "daily_output", 0.92, "Matches daily production output"),
    (r"(defect|scrap|reject)[_.\s-]*(rate|pct)?$", "defect_rate_pct", 0.90, "Matches defect/scrap rate"),
    (r"(shipped[_.\s-]*units|dispatch[_.\s-]*qty|order[_.\s-]*qty|^qty$|item\.qty|quantity)$", "quantity", 0.90, "Matches order/shipped quantity"),
    (r"(bill[_.\s-]*amt|invoice[_.\s-]*val|invoice[_.\s-]*amt|amt|amount|total[_.\s-]*amt)[_.\s-]*(inr|usd|rs|eur)?$", "amount", 0.91, "Matches monetary invoice/bill amount"),
    (r"(revenue|deal[_.\s-]*val|sales[_.\s-]*val|gmv)[_.\s-]*(inr|usd|rs)?$", "revenue", 0.91, "Matches revenue / deal value"),
    (r"(aging|overdue)[_.\s-]*(days?)?$", "aging_days", 0.93, "Matches receivables aging / overdue days"),
    (r"(settlement[_.\s-]*state|freight[_.\s-]*status|paid[_.\s-]*status|pay[_.\s-]*status|status|state)$", "status", 0.91, "Matches operational or settlement status"),
    (r"(stage|deal[_.\s-]*stage|pipeline[_.\s-]*stage)$", "stage", 0.90, "Matches CRM pipeline stage"),
    (r"(email|mail)$", "email", 0.92, "Matches email address"),
    (r"(city|location|region|state_name|plant[_.\s-]*loc)$", "location", 0.85, "Matches location / city"),
    (r"(industry|sector|vertical)$", "industry", 0.88, "Matches industry"),
    (r"(category|dept|group)$", "category", 0.84, "Matches category"),
    (r"(role[_.\s-]*title|designation|job[_.\s-]*title)$", "role_title", 0.88, "Matches employee role"),
    (r"(shift)$", "shift", 0.88, "Matches shift"),
    (r"(sku[_.\s-]*code|^sku$|item[_.\s-]*code)$", "sku", 0.90, "Matches SKU code"),
]


# --------------------------------------------------------------------------- Flattening & Parsing

def flatten_record(obj: Any, prefix: str = "") -> dict[str, Any]:
    """Flatten nested JSON dicts (`buyer.org_name`, `item.title`) cleanly."""
    out: dict[str, Any] = {}
    if not isinstance(obj, dict):
        return {"value": obj}
    for k, v in obj.items():
        key = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict):
            out.update(flatten_record(v, key))
        elif isinstance(v, list):
            if v and all(isinstance(x, (str, int, float, bool)) for x in v):
                out[key] = ", ".join(str(x) for x in v[:10])
            elif v and isinstance(v[0], dict):
                out.update(flatten_record(v[0], key))
            else:
                out[key] = json.dumps(v)[:200]
        else:
            out[key] = v
    return out


def clean_number(val: Any) -> float | None:
    """Parse messy currency/unit strings: '₹3,60,000', '$14,500.50', '94%', '14 days'."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s:
        return None
    # Remove currency symbols, commas, spaces, and common unit suffixes
    cleaned = re.sub(r"[₹$€£,\s]", "", s)
    cleaned = re.sub(r"(inr|usd|rs\.?|eur|%|days?|hrs?|hours?|units?|pcs)$", "", cleaned, flags=re.IGNORECASE)
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_raw_payload(
    *,
    filename: str | None = None,
    raw_bytes: bytes | None = None,
    raw_text: str | None = None,
    records: list[dict] | None = None,
) -> tuple[list[str], list[dict[str, Any]], list[str]]:
    """Parse ANY uploaded file, pasted CSV/TSV/JSON text, or JSON record array."""
    warnings: list[str] = []
    parsed_rows: list[dict[str, Any]] = []

    if records is not None:
        parsed_rows = [flatten_record(r) for r in records if isinstance(r, dict)]
    elif raw_bytes is not None:
        fname = (filename or "upload.csv").lower()
        if fname.endswith(".json") or fname.endswith(".ndjson"):
            raw_text = raw_bytes.decode("utf-8", errors="replace")
        else:
            cols, rows = ing.parse(filename or "upload.csv", raw_bytes)
            parsed_rows = [flatten_record(r) for r in rows]

    if raw_text is not None and not parsed_rows:
        txt = raw_text.strip()
        if not txt:
            raise ValueError("Empty input payload")
        # Try JSON first (array, wrapped dict, or NDJSON)
        if txt[0] in ("{", "["):
            try:
                obj = json.loads(txt)
                if isinstance(obj, list):
                    parsed_rows = [flatten_record(r) for r in obj if isinstance(r, dict)]
                elif isinstance(obj, dict):
                    # Unwrap common API envelope keys: data, records, items, rows, results
                    unwrapped = None
                    for env_key in ("data", "records", "items", "rows", "results", "entries", "orders", "invoices"):
                        if isinstance(obj.get(env_key), list):
                            unwrapped = obj[env_key]
                            warnings.append(f"Unwrapped nested JSON envelope key '{env_key}'.")
                            break
                    if unwrapped is not None:
                        parsed_rows = [flatten_record(r) for r in unwrapped if isinstance(r, dict)]
                    else:
                        parsed_rows = [flatten_record(obj)]
            except json.JSONDecodeError:
                # Try NDJSON (one JSON object per line)
                nd_rows = []
                for line in txt.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        nd_rows.append(flatten_record(json.loads(line)))
                    except Exception:
                        pass
                if nd_rows:
                    parsed_rows = nd_rows
                    warnings.append("Parsed newline-delimited JSON (NDJSON).")
        if not parsed_rows:
            # Parse CSV / TSV / semicolon-delimited text
            sample_head = txt[:2000]
            delim = "\t" if "\t" in sample_head.splitlines()[0] else (";" if sample_head.splitlines()[0].count(";") > sample_head.splitlines()[0].count(",") else ",")
            reader = csv.DictReader(io.StringIO(txt), delimiter=delim)
            for row in reader:
                clean_row = {str(k).strip(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k is not None}
                if any(v not in (None, "") for v in clean_row.values()):
                    parsed_rows.append(clean_row)

    if not parsed_rows:
        raise ValueError("Could not parse any structured rows from input.")

    cols: list[str] = []
    seen = set()
    for r in parsed_rows[:50]:
        for k in r.keys():
            if k not in seen:
                seen.add(k)
                cols.append(k)
    return cols, parsed_rows[:500], warnings


# --------------------------------------------------------------------------- Fuzzy Alias Detection

_CORP_SUFFIX = re.compile(
    r"\b(pvt\.?|private|limited|ltd\.?|inc\.?|llc|llp|corp\.?|corporation|co\.?|company|group|exports|enterprises|engg\.?|engineering|solutions|systems|industries)\b",
    re.IGNORECASE,
)


def _norm_entity_name(name: str) -> str:
    s = _CORP_SUFFIX.sub(" ", str(name or "").lower())
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def detect_entity_aliases(
    rows: list[dict[str, Any]],
    column_map: dict[str, str],
    existing_nodes: list[dict],
) -> list[dict]:
    """Find incoming entity names that fuzzy-match existing graph nodes across apps
    (e.g. 'Apollo MedCare' <-> 'Apollo MedCare Ltd', 'Kaveri Engg.' <-> 'Kaveri Engineering')."""
    by_type: dict[str, list[tuple[str, str]]] = {}
    for n in existing_nodes:
        et = str(n.get("type") or "")
        nm = str(n.get("name") or "").strip()
        if et and nm:
            by_type.setdefault(et, []).append((nm, _norm_entity_name(nm)))

    proposals: list[dict] = []
    seen_pairs: set[tuple[str, str]] = set()

    for src_col, target in column_map.items():
        etype = ENTITY_ROLE_TO_TYPE.get(target)
        if not etype or etype not in by_type:
            continue
        candidates = by_type[etype]
        vals = sorted({str(r.get(src_col) or "").strip() for r in rows if r.get(src_col)})
        for raw_val in vals:
            low = raw_val.lower()
            # Skip exact case-insensitive matches (already deduplicated automatically)
            if any(c_name.lower() == low for c_name, _ in candidates):
                continue
            nv = _norm_entity_name(raw_val)
            if len(nv) < 3:
                continue
            best_match = None
            best_score = 0.0
            for c_name, c_norm in candidates:
                if not c_norm:
                    continue
                if nv == c_norm:
                    score = 0.97
                elif nv in c_norm or c_norm in nv:
                    ratio = min(len(nv), len(c_norm)) / max(len(nv), len(c_norm))
                    score = 0.86 + 0.1 * ratio if ratio >= 0.6 else 0.0
                else:
                    score = difflib.SequenceMatcher(None, nv, c_norm).ratio()
                if score > best_score:
                    best_score = score
                    best_match = c_name
            if best_match and best_score >= 0.80 and (raw_val, best_match) not in seen_pairs:
                seen_pairs.add((raw_val, best_match))
                proposals.append({
                    "incoming": raw_val,
                    "canonical": best_match,
                    "entity_type": etype,
                    "source_column": src_col,
                    "confidence": round(best_score, 2),
                    "reason": f"Normalized name '{nv}' matches existing {etype} '{best_match}'",
                    "approved": best_score >= 0.85,
                })
    return proposals


# --------------------------------------------------------------------------- Hybrid AI + Deterministic Analysis

def _deterministic_map_column(col: str, samples: list[Any]) -> tuple[str, float, str]:
    c = col.strip().lower()
    # Direct canonical match
    if c in CANONICAL_FIELDS:
        return c, 0.99, "Exact canonical B-X field match"
    for pattern, target, conf, reason in _HEADER_RULES:
        if re.search(pattern, c):
            return target, conf, reason
    # Value-based heuristics when header is cryptic (e.g. col_a, f1, amt_rs)
    str_vals = [str(v).strip() for v in samples if v is not None and str(v).strip()]
    if str_vals:
        if all("@" in v and "." in v for v in str_vals):
            return "email", 0.88, "Sample values look like email addresses"
        if any(v.startswith(("₹", "$", "€", "£")) for v in str_vals):
            return "amount", 0.78, "Sample values contain currency formatting"
        if all(re.match(r"^(settled|paid|pending|overdue|open|delivered|in_transit|shipped|processing)$", v, re.I) for v in str_vals):
            return "status", 0.85, "Sample values match operational/payment status vocabulary"
        if all(re.match(r"^(INV|RZP|TXN|PAY|REC)[-_]?\d+", v, re.I) for v in str_vals):
            return "payment_id", 0.82, "Sample values look like invoice/payment references"
        if all(re.match(r"^(PO|ORD|DSP|SHP|SO)[-_]?\d+", v, re.I) for v in str_vals):
            return "order_id", 0.82, "Sample values look like order/dispatch IDs"
    return "ignore", 0.40, "Unrecognized column — review manually or keep as metadata"


def _llm_refine_mappings(
    source_name: str,
    columns: list[str],
    rows: list[dict[str, Any]],
    current: dict[str, dict],
) -> tuple[dict[str, dict], str, str | None]:
    """Use live configured LLM (Gemini/OpenAI) to refine ambiguous/cryptic headers.
    Strictly validates output against CANONICAL_FIELDS; falls back cleanly if unavailable."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return current, "deterministic", None
    ambiguous = [c for c in columns if current[c]["target"] == "ignore" or current[c]["confidence"] < 0.85]
    if not ambiguous:
        return current, "deterministic", None

    client = llm_factory.build_client()
    if getattr(client, "name", "deterministic") == "deterministic":
        return current, "deterministic", None

    sample_preview = [{c: r.get(c) for c in columns} for r in rows[:3]]
    allowed = sorted(CANONICAL_FIELDS.keys())
    prompt = (
        f"Source dataset: {source_name}\n"
        f"Columns to map (focus especially on ambiguous columns {ambiguous}): {columns}\n"
        f"Sample rows: {json.dumps(sample_preview, default=str)[:1800]}\n"
        f"Allowed B-X target fields: {allowed}\n"
        "Return ONLY valid JSON object mapping column_name -> {\"target\": <allowed_field>, \"confidence\": 0.0-1.0, \"reason\": \"short reason\"}. "
        "Do not include markdown fences or extra text."
    )
    try:
        resp = client.generate(
            [{"role": "user", "content": prompt}],
            tools=[],
            system="You are a strict enterprise data-onboarding schema mapper. Output valid JSON only.",
        )
        if not resp.ok or not resp.text:
            note = f"Live AI ({client.model}) temporarily unavailable — deterministic + graph-matching mapper used."
            return current, "deterministic", note
        raw = resp.text.strip()
        m = re.search(r"\{[\s\S]*\}", raw)
        if not m:
            return current, "deterministic", None
        parsed = json.loads(m.group(0))
        if isinstance(parsed, dict):
            for col, spec in parsed.items():
                if col not in current or not isinstance(spec, dict):
                    continue
                tgt = str(spec.get("target") or "").strip()
                if tgt in CANONICAL_FIELDS and tgt != "ignore":
                    conf = max(0.5, min(0.95, float(spec.get("confidence") or 0.82)))
                    if current[col]["target"] == "ignore" or conf > current[col]["confidence"]:
                        current[col] = {
                            "source_column": col,
                            "target": tgt,
                            "confidence": round(conf, 2),
                            "reason": str(spec.get("reason") or "AI schema inference")[:140],
                            "samples": current[col]["samples"],
                            "method": f"ai:{client.model}",
                        }
            return current, f"hybrid:{client.name}/{client.model}", None
    except Exception:
        return current, "deterministic", f"Live AI ({client.model}) error — deterministic mapper used."
    return current, "deterministic", None


def _graph_value_refine(
    columns: list[str],
    rows: list[dict[str, Any]],
    current: dict[str, dict],
    existing_nodes: list[dict],
) -> None:
    """When a column header is cryptic (e.g. 'cust_str', 'col_b'), match its sample
    values against existing graph entities to infer its true entity role."""
    type_to_role = {v: k for k, v in ENTITY_ROLE_TO_TYPE.items()}
    by_type: dict[str, list[tuple[str, str]]] = {}
    for n in existing_nodes:
        et = str(n.get("type") or "")
        nm = str(n.get("name") or "").strip()
        if et in type_to_role and nm:
            by_type.setdefault(et, []).append((nm, _norm_entity_name(nm)))
    if not by_type:
        return

    for col in columns:
        if current[col]["target"] != "ignore":
            continue
        vals = [str(r.get(col) or "").strip() for r in rows[:10] if r.get(col)]
        if not vals:
            continue
        best_role, best_score, best_hit = None, 0.0, ""
        for et, candidates in by_type.items():
            for raw_val in vals:
                nv = _norm_entity_name(raw_val)
                if len(nv) < 3:
                    continue
                for c_name, c_norm in candidates:
                    if not c_norm:
                        continue
                    score = 0.96 if nv == c_norm else (0.90 if (nv in c_norm or c_norm in nv) and min(len(nv), len(c_norm)) / max(len(nv), len(c_norm)) >= 0.6 else difflib.SequenceMatcher(None, nv, c_norm).ratio())
                    if score > best_score:
                        best_score = score
                        best_role = type_to_role[et]
                        best_hit = c_name
        if best_role and best_score >= 0.84:
            current[col] = {
                "source_column": col,
                "target": best_role,
                "confidence": round(min(0.93, best_score), 2),
                "reason": f"Values match existing graph entity '{best_hit}'",
                "samples": current[col]["samples"],
                "method": "graph_match",
            }


def _infer_relationships(targets: set[str]) -> list[dict]:
    rels = []
    pairs = [
        ("supplier_id", "material_id", "Supplier", "Material", "supplies"),
        ("supplier_id", "product_id", "Supplier", "Product", "supplies"),
        ("material_id", "machine_id", "Material", "Machine", "feeds"),
        ("machine_id", "production_line", "Machine", "Production", "runs"),
        ("material_id", "production_line", "Material", "Production", "feeds"),
        ("employee_name", "production_line", "Employee", "Production", "operates"),
        ("production_line", "product_id", "Production", "Product", "produces"),
        ("warehouse", "product_id", "Inventory", "Product", "stocks"),
        ("customer_id", "order_id", "Customer", "Order", "places"),
        ("order_id", "product_id", "Order", "Product", "includes"),
        ("customer_id", "payment_id", "Customer", "Payment", "pays"),
        ("order_id", "payment_id", "Order", "Payment", "settles"),
    ]
    for a, b, ta, tb, rel in pairs:
        if a in targets and b in targets:
            rels.append({"from_type": ta, "relation": rel, "to_type": tb})
    return rels


def analyze_payload(
    *,
    source_name: str,
    existing_nodes: list[dict],
    filename: str | None = None,
    raw_bytes: bytes | None = None,
    raw_text: str | None = None,
    records: list[dict] | None = None,
    use_ai: bool = True,
) -> dict:
    """Read-only analysis: parse messy data, infer column mappings, detect fuzzy
    cross-app entity merges, preview graph links, and flag quality warnings."""
    cols, rows, warnings = parse_raw_payload(
        filename=filename, raw_bytes=raw_bytes, raw_text=raw_text, records=records
    )

    col_plans: dict[str, dict] = {}
    currency_detected = False
    for col in cols:
        samples = [r.get(col) for r in rows[:5] if r.get(col) not in (None, "")]
        if any(isinstance(v, str) and any(sym in v for sym in ("₹", "$", "€", "£")) for v in samples):
            currency_detected = True
        tgt, conf, reason = _deterministic_map_column(col, samples)
        col_plans[col] = {
            "source_column": col,
            "target": tgt,
            "confidence": round(conf, 2),
            "reason": reason,
            "samples": [str(s)[:60] for s in samples[:3]],
            "method": "rules",
        }

    # Match cryptic/unmapped columns against existing graph entities even when AI is offline
    _graph_value_refine(cols, rows, col_plans, existing_nodes)

    engine_used = "deterministic"
    if use_ai:
        col_plans, engine_used, ai_note = _llm_refine_mappings(source_name, cols, rows, col_plans)
        if ai_note:
            warnings.append(ai_note)

    # Deduplicate entity roles if two columns mapped to the exact same entity role (keep higher confidence)
    used_roles: dict[str, str] = {}
    for col in cols:
        t = col_plans[col]["target"]
        if t == "ignore":
            continue
        if t in used_roles:
            prev_col = used_roles[t]
            if col_plans[col]["confidence"] > col_plans[prev_col]["confidence"]:
                col_plans[prev_col]["target"] = "ignore"
                col_plans[prev_col]["reason"] = f"Duplicate target '{t}'; kept '{col}'"
                used_roles[t] = col
            else:
                col_plans[col]["target"] = "ignore"
                col_plans[col]["reason"] = f"Duplicate target '{t}'; kept '{prev_col}'"
        else:
            used_roles[t] = col

    column_map = {c: p["target"] for c, p in col_plans.items()}
    mapped_targets = {t for t in column_map.values() if t != "ignore"}

    if currency_detected:
        warnings.append("Formatted currency strings (e.g. ₹ / $ / commas) detected — will be normalized to numeric scalars automatically.")
    if "stock_units" in mapped_targets and "daily_burn_rate" in mapped_targets and "days_of_cover" not in mapped_targets:
        warnings.append("Derived metric enabled: days_of_cover will be calculated automatically as stock_units / daily_burn_rate.")
    unmapped = [c for c, t in column_map.items() if t == "ignore"]
    if unmapped:
        warnings.append(f"{len(unmapped)} column(s) left unmapped ({', '.join(unmapped[:4])}) — you can assign them before applying.")

    aliases = detect_entity_aliases(rows, column_map, existing_nodes)
    if aliases:
        warnings.append(f"Found {len(aliases)} cross-system fuzzy entity match(es) — review merges below to prevent duplicates.")

    inferred_links = _infer_relationships(mapped_targets)
    entities_detected = sorted({ENTITY_ROLE_TO_TYPE[t] for t in mapped_targets if t in ENTITY_ROLE_TO_TYPE})

    return {
        "source_name": source_name,
        "engine": engine_used,
        "row_count": len(rows),
        "columns": [col_plans[c] for c in cols],
        "entities_detected": entities_detected,
        "inferred_relationships": inferred_links,
        "alias_merges": aliases,
        "warnings": warnings,
        "sample_rows": rows[:5],
        "canonical_fields": CANONICAL_FIELDS,
    }


def transform_rows_with_plan(
    rows: list[dict[str, Any]],
    column_map: dict[str, str],
    alias_map: dict[str, str] | None = None,
    source_system: str = "custom_app",
) -> list[dict[str, Any]]:
    """Apply user-approved column mapping, numeric/currency cleanup, derived
    metrics, and approved fuzzy alias merges to produce clean canonical records."""
    aliases_ci = {k.strip().lower(): v.strip() for k, v in (alias_map or {}).items() if k and v}
    out_rows: list[dict[str, Any]] = []

    for r in rows:
        flat = flatten_record(r)
        nr: dict[str, Any] = {"source_system": source_system}
        for src_col, target in column_map.items():
            if not target or target == "ignore" or target not in CANONICAL_FIELDS:
                continue
            val = flat.get(src_col)
            if val is None or val == "":
                continue
            spec = CANONICAL_FIELDS[target]
            if spec["kind"] == "num":
                num = clean_number(val)
                if num is not None:
                    # Convert lead_time_weeks -> lead_time_days automatically if header mentions wks/weeks
                    if target == "lead_time_days" and re.search(r"wk|week", src_col, re.I):
                        num = round(num * 7, 1)
                    nr[target] = int(num) if num.is_integer() else round(num, 2)
            else:
                sval = str(val).strip()
                if target in ENTITY_ROLE_TO_TYPE and sval.lower() in aliases_ci:
                    sval = aliases_ci[sval.lower()]
                nr[target] = sval

        # Auto-derive days_of_cover if stock_units & daily_burn_rate present
        if "stock_units" in nr and "daily_burn_rate" in nr and "days_of_cover" not in nr:
            burn = float(nr["daily_burn_rate"] or 0)
            if burn > 0:
                nr["days_of_cover"] = round(float(nr["stock_units"]) / burn, 1)

        if len(nr) > 1:
            out_rows.append(nr)

    return out_rows
