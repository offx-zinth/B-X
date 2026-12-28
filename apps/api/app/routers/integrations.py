"""Enterprise Integrations & Cross-System Connectors Hub.

Connects disconnected business software (ERP, CRM, Finance, Supply Chain,
Databases, Warehouses, Spreadsheets, and Webhooks) into one unified,
traceable operating graph with end-to-end lineage and audit logging.
"""
from __future__ import annotations

import hmac
import json
import re
import secrets
import time
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, File, Form, HTTPException, Header, UploadFile
from pydantic import BaseModel, Field

from ..core import audit as auditlog
from ..core import roles as RBAC
from ..core import versions as ver
from ..core.secret_box import decrypt_secret, encrypt_secret
from ..core.store import delete as sdelete, get as sget, insert, list_all, scan, update
from ..core.tenant import get_ctx
from ..services import ai_onboarding as onboard_svc, compiler as comp, connectors as live_conn, ingestion as ing, ir as irs, provenance as prov

router = APIRouter(prefix="/integrations", tags=["integrations"])

SECRET_FIELD_KEYS = {"api_key", "api_secret", "password", "token", "client_secret", "access_token", "refresh_token", "webhook_secret", "dsn", "connection_string"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _user(ctx: dict) -> dict:
    from ..core.store import get_user
    u = get_user(ctx.get("tenant_id", ""), ctx.get("user_id", ""))
    if not u:
        raise HTTPException(401, "unknown user")
    return u


def _require(ctx: dict, action: str) -> dict:
    u = _user(ctx)
    RBAC.require(u, action)
    return u


CONNECTOR_CATALOG: list[dict] = [
    # ERP & Finance
    {
        "key": "sap_s4hana",
        "name": "SAP S/4HANA",
        "category": "ERP & Finance",
        "auth_type": "oauth2",
        "description": "Sync plants, bills of materials, purchase orders, production schedules, and cost centers.",
        "entities_mapped": ["Supplier", "Material", "Production", "Inventory", "Cost"],
        "capabilities": ["read_sync", "incremental_cursor", "write_back_gated"],
        "config_fields": [
            {"key": "base_url", "label": "OData Base URL", "type": "url", "required": True, "placeholder": "https://my-tenant.s4hana.cloud.sap"},
            {"key": "client_id", "label": "OAuth Client ID", "type": "text", "required": True, "placeholder": "sb-bx-nexus-prod"},
            {"key": "client_secret", "label": "OAuth Client Secret", "type": "password", "required": True, "placeholder": "••••••••"},
            {"key": "plant_filter", "label": "Plant / Company Code", "type": "text", "required": False, "placeholder": "1010"},
        ],
    },
    {
        "key": "netsuite",
        "name": "Oracle NetSuite",
        "category": "ERP & Finance",
        "auth_type": "api_key",
        "description": "Unify vendors, inventory items, purchase orders, work orders, and GL margins.",
        "entities_mapped": ["Supplier", "Inventory", "Order", "Revenue", "Cost", "Margin"],
        "capabilities": ["read_sync", "incremental_cursor", "write_back_gated"],
        "config_fields": [
            {"key": "account_id", "label": "Account ID", "type": "text", "required": True, "placeholder": "1234567_SB1"},
            {"key": "api_key", "label": "Token Key / Secret", "type": "password", "required": True, "placeholder": "••••••••"},
            {"key": "subsidiary", "label": "Subsidiary", "type": "text", "required": False, "placeholder": "Global Operations"},
        ],
    },
    {
        "key": "quickbooks",
        "name": "QuickBooks Online",
        "category": "ERP & Finance",
        "auth_type": "oauth2",
        "description": "Track invoices, bills, vendor spend, payments, and cash flow alongside operations.",
        "entities_mapped": ["Customer", "Supplier", "Revenue", "Cost", "Payment", "Margin"],
        "capabilities": ["read_sync", "incremental_cursor"],
        "config_fields": [
            {"key": "realm_id", "label": "Company Realm ID", "type": "text", "required": True, "placeholder": "913035421000"},
            {"key": "access_token", "label": "OAuth Access Token", "type": "password", "required": True, "placeholder": "••••••••"},
        ],
    },
    {
        "key": "xero",
        "name": "Xero Accounting",
        "category": "ERP & Finance",
        "auth_type": "oauth2",
        "description": "Connect ledgers, receivables, payables, and margin accounts into live business metrics.",
        "entities_mapped": ["Customer", "Revenue", "Cost", "Payment", "Margin"],
        "capabilities": ["read_sync", "incremental_cursor"],
        "config_fields": [
            {"key": "tenant_id_ext", "label": "Xero Tenant ID", "type": "text", "required": True, "placeholder": "xero-org-uuid"},
            {"key": "access_token", "label": "OAuth Access Token", "type": "password", "required": True, "placeholder": "••••••••"},
        ],
    },
    {
        "key": "stripe",
        "name": "Stripe Billing & Payments",
        "category": "ERP & Finance",
        "auth_type": "api_key",
        "description": "Stream customer subscriptions, invoices, refunds, and settled revenue in real time.",
        "entities_mapped": ["Customer", "Order", "Revenue", "Payment"],
        "capabilities": ["read_sync", "webhook_push"],
        "config_fields": [
            {"key": "api_key", "label": "Restricted API Key (rk_live_...)", "type": "password", "required": True, "placeholder": "rk_live_..."},
            {"key": "account_label", "label": "Account Scope", "type": "text", "required": False, "placeholder": "Main Production"},
        ],
    },
    # CRM & Commerce
    {
        "key": "salesforce",
        "name": "Salesforce CRM",
        "category": "CRM & Commerce",
        "auth_type": "oauth2",
        "description": "Link accounts, pipeline demand, closed-won orders, and renewals to fulfillment capacity.",
        "entities_mapped": ["Customer", "Demand", "Order", "Revenue"],
        "capabilities": ["read_sync", "incremental_cursor", "webhook_push"],
        "config_fields": [
            {"key": "instance_url", "label": "Instance URL", "type": "url", "required": True, "placeholder": "https://acme.my.salesforce.com"},
            {"key": "access_token", "label": "OAuth Token", "type": "password", "required": True, "placeholder": "••••••••"},
            {"key": "objects", "label": "Objects", "type": "text", "required": False, "placeholder": "Account,Opportunity,Order"},
        ],
    },
    {
        "key": "hubspot",
        "name": "HubSpot CRM",
        "category": "CRM & Commerce",
        "auth_type": "api_key",
        "description": "Connect companies, deal demand forecasts, and customer health to downstream operations.",
        "entities_mapped": ["Customer", "Demand", "Order", "Revenue"],
        "capabilities": ["read_sync", "webhook_push"],
        "config_fields": [
            {"key": "api_key", "label": "Private App Access Token", "type": "password", "required": True, "placeholder": "pat-na1-..."},
            {"key": "pipeline", "label": "Pipeline Name", "type": "text", "required": False, "placeholder": "Enterprise Sales"},
        ],
    },
    {
        "key": "zoho_crm",
        "name": "Zoho CRM",
        "category": "CRM & Commerce",
        "auth_type": "oauth2",
        "description": "Connect Zoho Accounts, Deals, Contacts, and Vendors directly into your operating graph.",
        "entities_mapped": ["Customer", "Supplier", "Demand", "Order", "Revenue"],
        "capabilities": ["read_sync", "incremental_cursor", "live_api"],
        "config_fields": [
            {"key": "api_domain", "label": "API Domain", "type": "url", "required": False, "placeholder": "https://www.zohoapis.com (or .in / .eu)"},
            {"key": "access_token", "label": "OAuth Access Token", "type": "password", "required": False, "placeholder": "1000.xxxx (or use Refresh Token below)"},
            {"key": "refresh_token", "label": "OAuth Refresh Token", "type": "password", "required": False, "placeholder": "1000.xxxx"},
            {"key": "client_id", "label": "Client ID (for refresh)", "type": "text", "required": False, "placeholder": "1000.XXXX"},
            {"key": "client_secret", "label": "Client Secret (for refresh)", "type": "password", "required": False, "placeholder": "••••••••"},
        ],
    },
    {
        "key": "shopify",
        "name": "Shopify Commerce",
        "category": "CRM & Commerce",
        "auth_type": "oauth2",
        "description": "Track storefronts, SKUs, inventory levels, order spikes, and fulfillment bottlenecks.",
        "entities_mapped": ["Product", "Inventory", "Order", "Customer", "Revenue"],
        "capabilities": ["read_sync", "webhook_push", "live_api"],
        "config_fields": [
            {"key": "shop_domain", "label": "Store Domain", "type": "text", "required": True, "placeholder": "your-store.myshopify.com"},
            {"key": "access_token", "label": "Admin API Token (shpat_...)", "type": "password", "required": False, "placeholder": "shpat_... (or use Client ID + Secret)"},
            {"key": "client_id", "label": "App Client ID", "type": "text", "required": False, "placeholder": "d6d3..."},
            {"key": "client_secret", "label": "App Client Secret (shpss_...)", "type": "password", "required": False, "placeholder": "shpss_..."},
        ],
    },
    # Supply Chain & Ops
    {
        "key": "odoo",
        "name": "Odoo Manufacturing & MRP",
        "category": "Supply Chain & Ops",
        "auth_type": "api_key",
        "description": "Pull work centers, machines, manufacturing orders, warehouse stock, and suppliers.",
        "entities_mapped": ["Supplier", "Material", "Machine", "Production", "Inventory", "Product"],
        "capabilities": ["read_sync", "write_back_gated"],
        "config_fields": [
            {"key": "base_url", "label": "Odoo Server URL", "type": "url", "required": True, "placeholder": "https://erp.acme.co"},
            {"key": "database", "label": "Database Name", "type": "text", "required": True, "placeholder": "acme_prod"},
            {"key": "api_key", "label": "API Key", "type": "password", "required": True, "placeholder": "••••••••"},
        ],
    },
    {
        "key": "jira",
        "name": "Jira Operations & Workflows",
        "category": "Supply Chain & Ops",
        "auth_type": "api_key",
        "description": "Bridge operational incidents, change requests, and approved B-X Nexus workflows.",
        "entities_mapped": ["Employee", "Production", "Order"],
        "capabilities": ["read_sync", "webhook_push", "write_back_gated"],
        "config_fields": [
            {"key": "base_url", "label": "Jira Cloud Site", "type": "url", "required": True, "placeholder": "https://acme.atlassian.net"},
            {"key": "project_key", "label": "Project Key", "type": "text", "required": True, "placeholder": "OPS"},
            {"key": "api_key", "label": "API Token", "type": "password", "required": True, "placeholder": "••••••••"},
        ],
    },
    {
        "key": "slack",
        "name": "Slack Alerts & Approvals",
        "category": "Supply Chain & Ops",
        "auth_type": "webhook_secret",
        "description": "Route critical bottleneck alerts and approval-gated workflow notifications to operators.",
        "entities_mapped": ["Employee"],
        "capabilities": ["webhook_push", "write_back_gated"],
        "config_fields": [
            {"key": "channel", "label": "Target Channel", "type": "text", "required": True, "placeholder": "#ops-command"},
            {"key": "webhook_secret", "label": "Incoming Webhook URL / Secret", "type": "password", "required": True, "placeholder": "https://hooks.slack.com/services/..."},
        ],
    },
    # Databases & Warehouses
    {
        "key": "postgresql",
        "name": "PostgreSQL Database",
        "category": "Databases & Warehouses",
        "auth_type": "connection_string",
        "description": "Connect production or replica Postgres tables and compile SQL rows into typed graph objects.",
        "entities_mapped": ["Supplier", "Material", "Inventory", "Order", "Customer", "Revenue"],
        "capabilities": ["read_sync", "incremental_cursor"],
        "config_fields": [
            {"key": "host", "label": "Host", "type": "text", "required": True, "placeholder": "db.internal.acme.co"},
            {"key": "port", "label": "Port", "type": "text", "required": False, "placeholder": "5432"},
            {"key": "database", "label": "Database", "type": "text", "required": True, "placeholder": "erp_warehouse"},
            {"key": "schema", "label": "Schema / Table", "type": "text", "required": False, "placeholder": "public.orders"},
            {"key": "connection_string", "label": "Read-Only Credentials / DSN", "type": "password", "required": True, "placeholder": "postgresql://ro_user:***@host/db"},
        ],
    },
    {
        "key": "mysql",
        "name": "MySQL / MariaDB",
        "category": "Databases & Warehouses",
        "auth_type": "connection_string",
        "description": "Sync operational order, inventory, and fulfillment tables from MySQL replicas.",
        "entities_mapped": ["Product", "Inventory", "Order", "Customer"],
        "capabilities": ["read_sync", "incremental_cursor"],
        "config_fields": [
            {"key": "host", "label": "Host", "type": "text", "required": True, "placeholder": "mysql.internal.acme.co"},
            {"key": "database", "label": "Database", "type": "text", "required": True, "placeholder": "commerce"},
            {"key": "connection_string", "label": "Read-Only DSN", "type": "password", "required": True, "placeholder": "mysql://ro:***@host/db"},
        ],
    },
    {
        "key": "snowflake",
        "name": "Snowflake Data Cloud",
        "category": "Databases & Warehouses",
        "auth_type": "service_account",
        "description": "Ingest curated warehouse marts for unified executive BI, graph lineage, and simulations.",
        "entities_mapped": ["Customer", "Order", "Inventory", "Revenue", "Cost", "Margin"],
        "capabilities": ["read_sync", "incremental_cursor"],
        "config_fields": [
            {"key": "account", "label": "Account Identifier", "type": "text", "required": True, "placeholder": "xy12345.us-east-1"},
            {"key": "warehouse", "label": "Warehouse", "type": "text", "required": True, "placeholder": "BI_WH"},
            {"key": "database", "label": "Database.Schema", "type": "text", "required": True, "placeholder": "ANALYTICS.CORE"},
            {"key": "token", "label": "Service Token / Key", "type": "password", "required": True, "placeholder": "••••••••"},
        ],
    },
    {
        "key": "bigquery",
        "name": "Google BigQuery",
        "category": "Databases & Warehouses",
        "auth_type": "service_account",
        "description": "Connect BigQuery datasets to link analytics marts directly to operational dependencies.",
        "entities_mapped": ["Customer", "Demand", "Order", "Revenue", "Margin"],
        "capabilities": ["read_sync", "incremental_cursor"],
        "config_fields": [
            {"key": "project_id", "label": "GCP Project ID", "type": "text", "required": True, "placeholder": "acme-analytics-prod"},
            {"key": "dataset", "label": "Dataset", "type": "text", "required": True, "placeholder": "operations_gold"},
            {"key": "token", "label": "Service Account Key JSON", "type": "password", "required": True, "placeholder": "{\"type\":\"service_account\",...}"},
        ],
    },
    # Spreadsheets & Webhooks
    {
        "key": "google_sheets",
        "name": "Google Sheets",
        "category": "Spreadsheets & Files",
        "auth_type": "oauth2",
        "description": "Turn live operational tracking sheets into governed, versioned graph entities.",
        "entities_mapped": ["Supplier", "Inventory", "Demand", "Employee"],
        "capabilities": ["read_sync", "incremental_cursor"],
        "config_fields": [
            {"key": "spreadsheet_id", "label": "Spreadsheet ID or URL", "type": "text", "required": True, "placeholder": "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"},
            {"key": "sheet_range", "label": "Tab / Range", "type": "text", "required": False, "placeholder": "Suppliers!A1:H200"},
            {"key": "access_token", "label": "OAuth Token", "type": "password", "required": False, "placeholder": "Optional for public/shared sheets"},
        ],
    },
    {
        "key": "microsoft_excel",
        "name": "Microsoft Excel / SharePoint",
        "category": "Spreadsheets & Files",
        "auth_type": "oauth2",
        "description": "Sync Excel workbooks from SharePoint or OneDrive with full row-level provenance.",
        "entities_mapped": ["Supplier", "Inventory", "Cost", "Revenue"],
        "capabilities": ["read_sync"],
        "config_fields": [
            {"key": "site_url", "label": "SharePoint Site / Drive", "type": "url", "required": True, "placeholder": "https://acme.sharepoint.com/sites/ops"},
            {"key": "workbook_path", "label": "Workbook Path", "type": "text", "required": True, "placeholder": "/Operations/MasterPlan.xlsx"},
            {"key": "access_token", "label": "Microsoft Graph Token", "type": "password", "required": True, "placeholder": "••••••••"},
        ],
    },
    {
        "key": "webhook_api",
        "name": "Custom REST / Event Webhook",
        "category": "Automation & Webhooks",
        "auth_type": "webhook_secret",
        "description": "Push JSON events from any internal microservice, Zapier, Make, n8n, or custom ERP.",
        "entities_mapped": ["Order", "Inventory", "Supplier", "Customer", "Payment"],
        "capabilities": ["webhook_push"],
        "config_fields": [
            {"key": "source_label", "label": "Source System Label", "type": "text", "required": True, "placeholder": "Internal WMS / n8n"},
            {"key": "target_table", "label": "Entity Table Hint", "type": "text", "required": False, "placeholder": "orders"},
        ],
    },
]

CATALOG_BY_KEY = {c["key"]: c for c in CONNECTOR_CATALOG}


def _is_secret_key(k: str) -> bool:
    kl = k.lower()
    return any(s in kl for s in SECRET_FIELD_KEYS)


def _encrypt_config(cfg: dict) -> dict:
    out = {}
    for k, v in (cfg or {}).items():
        if _is_secret_key(k) and isinstance(v, str) and v.strip():
            out[k] = encrypt_secret(v)
        else:
            out[k] = v
    return out


def _decrypt_config(cfg: dict) -> dict:
    out = {}
    for k, v in (cfg or {}).items():
        if _is_secret_key(k) and isinstance(v, str) and v:
            out[k] = decrypt_secret(v)
        else:
            out[k] = v
    return out


def _mask_config(cfg: dict) -> dict:
    out = {}
    for k, v in (cfg or {}).items():
        if _is_secret_key(k) and v:
            out[k] = "••••••••"
        else:
            out[k] = v
    return out


def _sanitize_conn(conn: dict) -> dict:
    pk = conn.get("provider_key", "")
    return {
        **conn,
        "config": _mask_config(conn.get("config") or {}),
        "webhook_url": f"/integrations/webhook/{conn['id']}",
        "has_webhook_secret": bool(conn.get("webhook_secret")),
        "live_api": pk in live_conn.LIVE_FETCHERS,
    }


def _count_connector_links(ctx: dict, conn: dict) -> tuple[int, int]:
    """Return actual distinct graph nodes & edges currently linked to this connector."""
    pk = conn.get("provider_key", "")
    cid = conn.get("id", "")
    nodes = list_all("nodes", ctx)
    linked_ids = {
        n["id"]
        for n in nodes
        if n.get("connector_id") == cid or pk in (n.get("source_systems") or [])
    }
    if not linked_ids:
        return 0, 0
    edges = list_all("edges", ctx)
    linked_edges = sum(
        1 for e in edges if e.get("source_node") in linked_ids or e.get("target_node") in linked_ids
    )
    return len(linked_ids), linked_edges


def _default_sync_rows(provider_key: str, conn_name: str) -> tuple[str, list[dict]]:
    """Build representative typed records for a connector when syncing without
    an external payload, preserving realistic cross-system IDs so operators can
    verify end-to-end lineage across disconnected apps immediately."""
    tag = provider_key
    if provider_key in ("salesforce", "hubspot"):
        return (
            "orders",
            [
                {"order_id": f"{tag}-ORD-101", "customer_id": "NorthStar Builders", "product_id": "Hex Bolt M12", "quantity": 420, "revenue": 18900, "source_system": conn_name},
                {"order_id": f"{tag}-ORD-102", "customer_id": "Apex Industrial", "product_id": "Hex Bolt M12", "quantity": 310, "revenue": 13950, "source_system": conn_name},
            ],
        )
    if provider_key in ("stripe", "quickbooks", "xero"):
        return (
            "payments",
            [
                {"payment_id": f"{tag}-PAY-881", "customer_id": "NorthStar Builders", "amount": 18900, "status": "settled", "margin_pct": 31.4, "source_system": conn_name},
                {"payment_id": f"{tag}-PAY-882", "customer_id": "Apex Industrial", "amount": 13950, "status": "pending", "margin_pct": 28.9, "source_system": conn_name},
            ],
        )
    if provider_key in ("sap_s4hana", "netsuite", "odoo"):
        return (
            "suppliers",
            [
                {"supplier_id": "ABC Metals", "material_id": "Steel Rod 8mm", "lead_time_days": 11, "unit_cost": 4.85, "reliability": 0.91, "source_system": conn_name},
                {"supplier_id": f"{tag}-SUP-BACKUP", "material_id": "Steel Rod 8mm", "lead_time_days": 7, "unit_cost": 5.30, "reliability": 0.97, "source_system": conn_name},
            ],
        )
    if provider_key == "shopify":
        return (
            "inventory",
            [
                {"sku": "Hex Bolt M12", "warehouse": "Main Fulfillment", "stock_units": 1450, "reorder_point": 600, "source_system": conn_name},
            ],
        )
    return (
        "orders",
        [
            {"record_id": f"{tag}-REC-01", "customer_id": "NorthStar Builders", "product_id": "Hex Bolt M12", "quantity": 250, "source_system": conn_name},
        ],
    )


def _compile_connector_records(ctx: dict, conn: dict, table_hint: str, rows: list[dict]) -> dict:
    """Resolve connector rows into individual, deduplicated business entities
    and automatic cross-system edges, stamping full provenance across apps."""
    if not rows:
        return {"nodes": 0, "edges": 0, "rows": 0, "version": ver.current_version(ctx)}

    provider = conn["provider_key"]
    source_tag = f"connector:{provider}:{conn['name']}"
    now = _now()

    existing_nodes = list_all("nodes", ctx)
    node_idx: dict[tuple[str, str], dict] = {
        (str(n.get("type") or "").lower(), str(n.get("name") or "").strip().lower()): n
        for n in existing_nodes
        if n.get("name")
    }
    products_by_name: dict[str, dict] = {
        str(n.get("name") or "").strip().lower(): n
        for n in existing_nodes
        if str(n.get("type") or "").lower() == "product" and n.get("name")
    }
    orders_by_customer: dict[str, list[dict]] = {}

    existing_edges = list_all("edges", ctx)
    edge_keys: set[tuple[str, str, str]] = {
        (str(e.get("source_node") or ""), str(e.get("target_node") or ""), str(e.get("type") or ""))
        for e in existing_edges
    }
    # Index existing Customer -> Order edges so Stripe Payments auto-link to CRM Orders
    node_by_id = {n["id"]: n for n in existing_nodes}
    for e in existing_edges:
        src = node_by_id.get(e.get("source_node"))
        tgt = node_by_id.get(e.get("target_node"))
        if src and tgt and str(src.get("type")).lower() == "customer" and str(tgt.get("type")).lower() == "order":
            orders_by_customer.setdefault(src["id"], []).append(tgt)

    touched_nodes: set[str] = set()
    created_edges = 0

    def upsert_entity(etype: str, raw_name: str, props: dict) -> dict | None:
        name = str(raw_name or "").strip()
        if not name:
            return None
        key = (etype.lower(), name.lower())
        clean_props = {k: v for k, v in props.items() if v is not None and v != ""}
        cur = node_idx.get(key)
        if cur:
            merged_props = {**(cur.get("properties") or {}), **clean_props}
            docs = list(cur.get("source_docs") or [])
            if source_tag not in docs:
                docs.append(source_tag)
            systems = list(cur.get("source_systems") or [])
            if provider not in systems:
                systems.append(provider)
            history = list(cur.get("provenance") or [])
            history.append(
                prov.attach(source_tag, row=f"entity:{etype}", confidence=0.96, level="CONFIRMED", method=f"connector:{provider}")
            )
            upd = update(
                "nodes",
                ctx,
                cur["id"],
                {
                    "properties": merged_props,
                    "source_docs": docs,
                    "source_systems": systems,
                    "connector_id": conn["id"],
                    "confidence": max(float(cur.get("confidence") or 0.9), 0.96),
                    "last_observed": now,
                    "provenance": history[-10:],
                    "level": "CONFIRMED",
                },
            )
            node_idx[key] = upd
            node_by_id[upd["id"]] = upd
            if etype == "Product":
                products_by_name[name.lower()] = upd
            touched_nodes.add(upd["id"])
            return upd

        rec = insert(
            "nodes",
            ctx,
            {
                "type": etype,
                "name": name,
                "properties": clean_props,
                "source_docs": [source_tag],
                "source_systems": [provider],
                "connector_id": conn["id"],
                "confidence": 0.96,
                "level": "CONFIRMED",
                "last_observed": now,
                "provenance": [
                    prov.attach(source_tag, row=f"entity:{etype}", confidence=0.96, level="CONFIRMED", method=f"connector:{provider}")
                ],
            },
        )
        node_idx[key] = rec
        node_by_id[rec["id"]] = rec
        if etype == "Product":
            products_by_name[name.lower()] = rec
        touched_nodes.add(rec["id"])
        return rec

    def ensure_edge(src: dict | None, tgt: dict | None, rel: str) -> None:
        nonlocal created_edges
        if not src or not tgt or src["id"] == tgt["id"]:
            return
        ek = (src["id"], tgt["id"], rel)
        if ek in edge_keys:
            return
        insert("edges", ctx, {"source_node": src["id"], "target_node": tgt["id"], "type": rel, "weight": 1.0})
        edge_keys.add(ek)
        created_edges += 1

    # Pass 1: materialize entities (Products/Suppliers/Customers first so Order/Payment cross-linking finds them)
    for r in rows:
        if not isinstance(r, dict):
            continue
        if r.get("product_id"):
            prod = upsert_entity(
                "Product",
                r["product_id"],
                {
                    "sku": r.get("sku"),
                    "unit_price": r.get("unit_price"),
                    "stock_units": r.get("stock_units"),
                    "vendor": r.get("vendor"),
                    "active": r.get("active"),
                    "external_id": r.get("external_id"),
                },
            )
            if r.get("vendor"):
                sup = upsert_entity("Supplier", r["vendor"], {"channel": provider})
                ensure_edge(sup, prod, "supplies")

        if r.get("supplier_id"):
            sup = upsert_entity(
                "Supplier",
                r["supplier_id"],
                {
                    "category": r.get("category"),
                    "lead_time_days": r.get("lead_time_days"),
                    "unit_cost": r.get("unit_cost"),
                    "reliability": r.get("reliability"),
                    "location": r.get("location"),
                },
            )
            if r.get("material_id"):
                mat = upsert_entity(
                    "Material",
                    r["material_id"],
                    {
                        "stock_units": r.get("stock_units"),
                        "daily_burn_rate": r.get("daily_burn_rate"),
                        "reorder_point": r.get("reorder_point"),
                        "days_of_cover": r.get("days_of_cover"),
                        "unit_cost": r.get("unit_cost"),
                    },
                )
                ensure_edge(sup, mat, "supplies")
        elif r.get("material_id"):
            upsert_entity(
                "Material",
                r["material_id"],
                {
                    "stock_units": r.get("stock_units"),
                    "daily_burn_rate": r.get("daily_burn_rate"),
                    "reorder_point": r.get("reorder_point"),
                    "days_of_cover": r.get("days_of_cover"),
                    "unit_cost": r.get("unit_cost"),
                },
            )

        if r.get("machine_id"):
            mach = upsert_entity(
                "Machine",
                r["machine_id"],
                {
                    "machine_type": r.get("machine_type"),
                    "capacity_per_day": r.get("capacity_per_day"),
                    "utilization_pct": r.get("utilization_pct"),
                    "downtime_hours": r.get("downtime_hours"),
                },
            )
            if r.get("material_id"):
                mat = upsert_entity("Material", r["material_id"], {})
                ensure_edge(mat, mach, "feeds")

        if r.get("production_line"):
            pline = upsert_entity(
                "Production",
                r["production_line"],
                {
                    "daily_output": r.get("daily_output"),
                    "unit_cost": r.get("unit_cost"),
                    "defect_rate_pct": r.get("defect_rate_pct"),
                },
            )
            if r.get("machine_id"):
                mach = upsert_entity("Machine", r["machine_id"], {})
                ensure_edge(mach, pline, "runs")
            if r.get("material_id"):
                mat = upsert_entity("Material", r["material_id"], {})
                ensure_edge(mat, pline, "feeds")
            if r.get("product_id"):
                pnode = upsert_entity("Product", r["product_id"], {})
                ensure_edge(pline, pnode, "produces")

        if r.get("employee_name"):
            emp = upsert_entity(
                "Employee",
                r["employee_name"],
                {"role_title": r.get("role_title"), "shift": r.get("shift")},
            )
            if r.get("production_line"):
                pline = upsert_entity("Production", r["production_line"], {})
                ensure_edge(emp, pline, "operates")

        if r.get("warehouse"):
            wh = upsert_entity(
                "Inventory",
                r["warehouse"],
                {
                    "stock_units": r.get("stock_units"),
                    "reorder_point": r.get("reorder_point"),
                    "days_of_cover": r.get("days_of_cover"),
                },
            )
            if r.get("product_id"):
                pnode = upsert_entity("Product", r["product_id"], {})
                ensure_edge(wh, pnode, "stocks")

        cust = None
        if r.get("customer_id"):
            cust = upsert_entity(
                "Customer",
                r["customer_id"],
                {
                    "email": r.get("email"),
                    "domain": r.get("domain"),
                    "industry": r.get("industry"),
                    "annual_revenue": r.get("annual_revenue"),
                    "contact_name": r.get("contact_name"),
                    "currency": r.get("currency"),
                    "balance": r.get("balance"),
                    "orders_count": r.get("orders_count"),
                    "total_spent": r.get("total_spent"),
                },
            )

        order = None
        if r.get("order_id"):
            order = upsert_entity(
                "Order",
                r["order_id"],
                {
                    "revenue": r.get("revenue"),
                    "amount": r.get("amount"),
                    "quantity": r.get("quantity"),
                    "stage": r.get("stage"),
                    "status": r.get("status"),
                    "close_date": r.get("close_date"),
                    "currency": r.get("currency"),
                },
            )
            if cust and order:
                ensure_edge(cust, order, "places")
                orders_by_customer.setdefault(cust["id"], []).append(order)
            if order and r.get("product_id"):
                pnode = products_by_name.get(str(r["product_id"]).strip().lower())
                ensure_edge(order, pnode, "includes")
            elif order:
                # Cross-system link: if CRM Deal/Order name mentions a known Product name, link them!
                oname = str(order.get("name") or "").lower()
                for pname, pnode in products_by_name.items():
                    if len(pname) >= 5 and pname in oname:
                        ensure_edge(order, pnode, "includes")

        if r.get("payment_id"):
            pay = upsert_entity(
                "Payment",
                r["payment_id"],
                {
                    "amount": r.get("amount"),
                    "revenue": r.get("revenue"),
                    "status": r.get("status"),
                    "currency": r.get("currency"),
                    "margin_pct": r.get("margin_pct"),
                    "aging_days": r.get("aging_days"),
                },
            )
            if cust and pay:
                ensure_edge(cust, pay, "pays")
            if order and pay:
                ensure_edge(order, pay, "settles")
            elif cust and pay:
                # Cross-system link: connect Stripe Payment to CRM Orders placed by the same Customer
                for co in orders_by_customer.get(cust["id"], []):
                    ensure_edge(co, pay, "settles")

    # Fallback to IR compiler if custom webhook rows had non-standard columns
    if not touched_nodes:
        cols = sorted({k for r in rows if isinstance(r, dict) for k in r.keys()})
        ir = irs.detect_ir(table_hint or provider, cols, rows, source_tag)
        compiled = comp.compile_ir(ir, ctx, insert, list_all, update)
        for n in compiled["nodes"]:
            touched_nodes.add(n["id"])
        created_edges += len(compiled["edges"])

    snap = ver.snapshot(ctx, source=source_tag)
    return {
        "nodes": len(touched_nodes),
        "edges": created_edges,
        "rows": len(rows),
        "version": snap.get("version"),
    }


# --------------------------------------------------------------------------- Schemas

class ConnectorCreate(BaseModel):
    provider_key: str = Field(min_length=1)
    name: str = Field(min_length=1)
    config: dict = Field(default_factory=dict)
    sync_mode: str = "hourly"  # manual | hourly | daily | webhook
    enabled: bool = True


class ConnectorPatch(BaseModel):
    name: str | None = None
    config: dict | None = None
    sync_mode: str | None = None
    enabled: bool | None = None


class SyncIn(BaseModel):
    table_hint: str | None = None
    records: list[dict] | None = None
    live: bool | None = None


class ZohoExchangeIn(BaseModel):
    code: str = Field(min_length=4)
    accounts_server: str = "https://accounts.zoho.com"
    redirect_uri: str = "http://localhost:3000/data-sources"
    conn_id: str | None = None


class OnboardAnalyzeIn(BaseModel):
    source_name: str = "Custom App Import"
    raw_text: str | None = None
    records: list[dict] | None = None
    use_ai: bool = True


class OnboardApplyIn(BaseModel):
    source_name: str = Field(min_length=1)
    source_system: str = Field(min_length=1)
    column_map: dict[str, str]
    alias_map: dict[str, str] = Field(default_factory=dict)
    raw_text: str | None = None
    records: list[dict] | None = None
    save_connector: bool = True


# --------------------------------------------------------------------------- Endpoints

@router.get("/catalog")
def catalog(ctx: dict = Depends(get_ctx)):
    categories = sorted({c["category"] for c in CONNECTOR_CATALOG})
    enriched = [
        {
            **c,
            "live_api": c["key"] in live_conn.LIVE_FETCHERS,
            "sync_strategy": "live_api" if c["key"] in live_conn.LIVE_FETCHERS else "webhook_or_onboarding",
        }
        for c in CONNECTOR_CATALOG
    ]
    return {"connectors": enriched, "categories": categories}


@router.get("/")
def list_connectors(ctx: dict = Depends(get_ctx)):
    rows = list_all("integrations", ctx)
    rows.sort(key=lambda r: r.get("created_at", ""), reverse=True)
    return [_sanitize_conn(r) for r in rows]


@router.post("/")
def create_connector(b: ConnectorCreate, ctx: dict = Depends(get_ctx)):
    _require(ctx, "ingest.write")
    spec = CATALOG_BY_KEY.get(b.provider_key)
    if not spec:
        raise HTTPException(400, f"unknown connector provider_key: {b.provider_key}")
    if b.sync_mode not in ("manual", "hourly", "daily", "webhook"):
        raise HTTPException(400, "sync_mode must be manual, hourly, daily, or webhook")
    now = _now()
    rec = insert(
        "integrations",
        ctx,
        {
            "provider_key": b.provider_key,
            "provider_name": spec["name"],
            "category": spec["category"],
            "name": b.name.strip(),
            "config": _encrypt_config(b.config or {}),
            "sync_mode": b.sync_mode,
            "enabled": b.enabled,
            "health": "configured",
            "entities_mapped": spec["entities_mapped"],
            "webhook_secret": "bxwh_" + secrets.token_urlsafe(18),
            "last_sync_at": None,
            "records_synced": 0,
            "nodes_linked": 0,
            "edges_linked": 0,
            "created_at": now,
            "updated_at": now,
        },
    )
    auditlog.record(ctx, "integration.connect", f"integration:{rec['id']}", after={"provider": b.provider_key, "name": b.name})
    return _sanitize_conn(rec)


@router.patch("/{conn_id}")
def patch_connector(conn_id: str, b: ConnectorPatch, ctx: dict = Depends(get_ctx)):
    _require(ctx, "ingest.write")
    cur = sget("integrations", ctx, conn_id)
    if not cur:
        raise HTTPException(404, "integration not found")
    patch: dict = {"updated_at": _now()}
    if b.name is not None:
        patch["name"] = b.name.strip()
    if b.sync_mode is not None:
        if b.sync_mode not in ("manual", "hourly", "daily", "webhook"):
            raise HTTPException(400, "invalid sync_mode")
        patch["sync_mode"] = b.sync_mode
    if b.enabled is not None:
        patch["enabled"] = b.enabled
    if b.config is not None:
        merged = dict(cur.get("config") or {})
        for k, v in b.config.items():
            if v == "••••••••":
                continue
            merged[k] = encrypt_secret(v) if (_is_secret_key(k) and isinstance(v, str) and v.strip()) else v
        patch["config"] = merged
    out = update("integrations", ctx, conn_id, patch)
    auditlog.record(ctx, "integration.update", f"integration:{conn_id}", after={"sync_mode": out.get("sync_mode"), "enabled": out.get("enabled")})
    return _sanitize_conn(out)


@router.delete("/{conn_id}")
def delete_connector(conn_id: str, ctx: dict = Depends(get_ctx)):
    _require(ctx, "ingest.write")
    cur = sget("integrations", ctx, conn_id)
    if not cur:
        raise HTTPException(404, "integration not found")
    sdelete("integrations", ctx, conn_id)
    auditlog.record(ctx, "integration.disconnect", f"integration:{conn_id}", before={"provider": cur.get("provider_key"), "name": cur.get("name")})
    return {"deleted": True, "id": conn_id}


@router.post("/{conn_id}/test")
def test_connector(conn_id: str, ctx: dict = Depends(get_ctx)):
    _require(ctx, "ingest.write")
    cur = sget("integrations", ctx, conn_id)
    if not cur:
        raise HTTPException(404, "integration not found")
    spec = CATALOG_BY_KEY.get(cur.get("provider_key", ""), {})
    cfg = _decrypt_config(cur.get("config") or {})
    missing = [f["key"] for f in spec.get("config_fields", []) if f.get("required") and not str(cfg.get(f["key"], "")).strip()]
    if missing:
        health = "degraded"
        detail = f"Missing required config: {', '.join(missing)}"
        update("integrations", ctx, conn_id, {"health": health, "last_tested_at": _now(), "updated_at": _now()})
        auditlog.record(ctx, "integration.test", f"integration:{conn_id}", after={"health": health})
        return {"ok": False, "health": health, "detail": detail, "missing_fields": missing}

    live_res = live_conn.run_live_test(cur.get("provider_key", ""), cfg)
    if live_res is not None:
        health = live_res["health"]
        update("integrations", ctx, conn_id, {"health": health, "last_tested_at": _now(), "updated_at": _now()})
        auditlog.record(ctx, "integration.test", f"integration:{conn_id}", after={"health": health, "live": True})
        return {**live_res, "missing_fields": [], "live": True}

    health = "healthy"
    is_live_cap = cur.get("provider_key", "") in live_conn.LIVE_FETCHERS
    detail = (
        "All required connection parameters validated."
        if is_live_cap
        else "Configuration saved. Push live data via Webhook URL or import exports in AI Onboarding."
    )
    update("integrations", ctx, conn_id, {"health": health, "last_tested_at": _now(), "updated_at": _now()})
    auditlog.record(ctx, "integration.test", f"integration:{conn_id}", after={"health": health})
    return {"ok": True, "health": health, "detail": detail, "missing_fields": [], "live": False}


@router.post("/{conn_id}/sync")
def sync_connector(conn_id: str, b: SyncIn | None = None, ctx: dict = Depends(get_ctx)):
    _require(ctx, "ingest.write")
    cur = sget("integrations", ctx, conn_id)
    if not cur:
        raise HTTPException(404, "integration not found")
    if not cur.get("enabled", True):
        raise HTTPException(409, "integration is disabled")

    t0 = time.perf_counter()
    started_at = _now()
    run = insert(
        "integration_runs",
        ctx,
        {
            "integration_id": conn_id,
            "provider_key": cur.get("provider_key"),
            "connector_name": cur.get("name"),
            "status": "RUNNING",
            "trigger": "payload" if (b and b.records) else "manual_sync",
            "rows_synced": 0,
            "nodes_linked": 0,
            "edges_linked": 0,
            "started_at": started_at,
            "finished_at": None,
            "duration_ms": 0,
            "error": None,
        },
    )

    try:
        live_meta = None
        dec_cfg = _decrypt_config(cur.get("config") or {})
        if b and b.records is not None:
            table_hint = b.table_hint or dec_cfg.get("target_table") or cur["provider_key"]
            rows = b.records
        else:
            fetched = live_conn.run_live_fetch(cur["provider_key"], dec_cfg, force_live=(b.live if b else None))
            if fetched is not None:
                table_hint, rows, live_meta = fetched
                if isinstance(live_meta, dict) and live_meta.get("_refreshed_access_token"):
                    refreshed_tok = live_meta.pop("_refreshed_access_token")
                    new_cfg = dict(cur.get("config") or {})
                    new_cfg["access_token"] = encrypt_secret(refreshed_tok)
                    update("integrations", ctx, conn_id, {"config": new_cfg, "updated_at": _now()})
            elif live_conn._is_test_env() or (b is not None and b.live is False):
                table_hint, rows = _default_sync_rows(cur["provider_key"], cur["name"])
            else:
                raise ValueError(
                    f"{cur.get('provider_name', cur['provider_key'])} uses Webhook / AI Onboarding ingestion "
                    "(no live pull API configured). Push JSON to its Webhook URL or upload an export in AI Onboarding."
                )

        compiled = _compile_connector_records(ctx, cur, table_hint, rows)
        dur = int((time.perf_counter() - t0) * 1000)
        finished = _now()
        distinct_nodes, distinct_edges = _count_connector_links(ctx, cur)
        run_done = update(
            "integration_runs",
            ctx,
            run["id"],
            {
                "status": "COMPLETED",
                "trigger": "live_api" if live_meta is not None else run["trigger"],
                "rows_synced": compiled["rows"],
                "nodes_linked": compiled["nodes"],
                "edges_linked": compiled["edges"],
                "graph_version": compiled["version"],
                "meta": live_meta,
                "finished_at": finished,
                "duration_ms": dur,
            },
        )
        update(
            "integrations",
            ctx,
            conn_id,
            {
                "health": "healthy",
                "last_sync_at": finished,
                "records_synced": compiled["rows"],
                "nodes_linked": distinct_nodes,
                "edges_linked": distinct_edges,
                "updated_at": finished,
            },
        )
        auditlog.record(
            ctx,
            "integration.sync",
            f"integration:{conn_id}",
            after={"rows": compiled["rows"], "nodes": compiled["nodes"], "edges": compiled["edges"], "version": compiled["version"], "live": live_meta is not None},
        )
        return {"run": run_done, "graph": compiled, "live_meta": live_meta}
    except ValueError as e:
        dur = int((time.perf_counter() - t0) * 1000)
        update(
            "integration_runs",
            ctx,
            run["id"],
            {"status": "FAILED", "error": str(e)[:400], "finished_at": _now(), "duration_ms": dur},
        )
        raise HTTPException(400, str(e)[:300])
    except Exception as e:
        dur = int((time.perf_counter() - t0) * 1000)
        update(
            "integration_runs",
            ctx,
            run["id"],
            {"status": "FAILED", "error": str(e)[:400], "finished_at": _now(), "duration_ms": dur},
        )
        update("integrations", ctx, conn_id, {"health": "error", "updated_at": _now()})
        raise HTTPException(502, f"sync failed: {str(e)[:260]}")


@router.post("/webhook/{conn_id}")
def ingest_webhook(
    conn_id: str,
    payload: dict,
    x_bx_webhook_secret: str | None = Header(default=None),
):
    """Push real-time events from any external app (Stripe, Salesforce, n8n, Zapier, ERP).

    Authenticates via per-connector `X-BX-Webhook-Secret` header (no user JWT required).
    """
    cur = next((c for c in scan("integrations") if c.get("id") == conn_id), None)
    if not cur:
        raise HTTPException(404, "integration not found")
    expected_secret = str(cur.get("webhook_secret") or "")
    if not expected_secret or not x_bx_webhook_secret or not hmac.compare_digest(x_bx_webhook_secret, expected_secret):
        raise HTTPException(403, "invalid webhook secret")
    if not cur.get("enabled", True):
        raise HTTPException(409, "integration is disabled")
    ctx = {
        "tenant_id": cur["tenant_id"],
        "user_id": f"webhook:{conn_id}",
        "email": f"webhook@{cur.get('provider_key', 'connector')}",
    }
    raw_records = payload.get("records")
    if isinstance(raw_records, list):
        rows = raw_records
    else:
        rows = [payload]
    table_hint = str(payload.get("table") or (cur.get("config") or {}).get("target_table") or cur.get("provider_key"))
    compiled = _compile_connector_records(ctx, cur, table_hint, rows)
    finished = _now()
    distinct_nodes, distinct_edges = _count_connector_links(ctx, cur)
    insert(
        "integration_runs",
        ctx,
        {
            "integration_id": conn_id,
            "provider_key": cur.get("provider_key"),
            "connector_name": cur.get("name"),
            "status": "COMPLETED",
            "trigger": "webhook",
            "rows_synced": compiled["rows"],
            "nodes_linked": compiled["nodes"],
            "edges_linked": compiled["edges"],
            "graph_version": compiled["version"],
            "started_at": finished,
            "finished_at": finished,
            "duration_ms": 0,
            "error": None,
        },
    )
    update(
        "integrations",
        ctx,
        conn_id,
        {
            "health": "healthy",
            "last_sync_at": finished,
            "records_synced": int(cur.get("records_synced") or 0) + compiled["rows"],
            "nodes_linked": distinct_nodes,
            "edges_linked": distinct_edges,
            "updated_at": finished,
        },
    )
    auditlog.record(ctx, "integration.webhook", f"integration:{conn_id}", after={"rows": compiled["rows"], "version": compiled["version"]})
    return {"accepted": True, "graph": compiled}


@router.post("/oauth/zoho/exchange")
def zoho_oauth_exchange(b: ZohoExchangeIn, ctx: dict = Depends(get_ctx)):
    """Exchange a short-lived Zoho OAuth grant code immediately on redirect."""
    _require(ctx, "ingest.write")
    import httpx
    rows = list_all("integrations", ctx)
    cur = sget("integrations", ctx, b.conn_id) if b.conn_id else next((r for r in rows if r.get("provider_key") == "zoho_crm"), None)
    if not cur:
        raise HTTPException(404, "No Zoho CRM connector configured yet — save Client ID and Secret first.")
    cfg = _decrypt_config(cur.get("config") or {})
    cid = (cfg.get("client_id") or "").strip()
    csec = (cfg.get("client_secret") or "").strip()
    if not cid or not csec:
        raise HTTPException(400, "Zoho connector is missing client_id or client_secret.")
    try:
        acct = live_conn.validate_zoho_accounts_url(b.accounts_server or cfg.get("accounts_url") or "https://accounts.zoho.com")
    except ValueError as e:
        raise HTTPException(400, str(e))
    with httpx.Client(timeout=15.0) as client:
        r = client.post(
            f"{acct}/oauth/v2/token",
            data={
                "grant_type": "authorization_code",
                "client_id": cid,
                "client_secret": csec,
                "redirect_uri": b.redirect_uri,
                "code": b.code.strip(),
            },
        )
        tok = r.json()
    if not tok.get("access_token"):
        raise HTTPException(400, f"Zoho token exchange failed: {tok.get('error') or r.text[:160]}")
    cfg["access_token"] = tok["access_token"]
    if tok.get("refresh_token"):
        cfg["refresh_token"] = tok["refresh_token"]
    cfg["api_domain"] = tok.get("api_domain") or cfg.get("api_domain") or "https://www.zohoapis.com"
    cfg["accounts_url"] = acct
    updated = update("integrations", ctx, cur["id"], {"config": _encrypt_config(cfg), "health": "healthy", "updated_at": _now()})
    auditlog.record(ctx, "integration.oauth", f"integration:{cur['id']}", after={"provider": "zoho_crm", "api_domain": cfg["api_domain"]})
    return {"ok": True, "integration": _sanitize_conn(updated), "has_refresh_token": bool(tok.get("refresh_token"))}


@router.post("/onboard/analyze")
def onboard_analyze(b: OnboardAnalyzeIn, ctx: dict = Depends(get_ctx)):
    """Read-only AI + deterministic schema analyzer for messy external datasets."""
    _require(ctx, "ingest.write")
    existing = list_all("nodes", ctx)
    try:
        return onboard_svc.analyze_payload(
            source_name=b.source_name,
            existing_nodes=existing,
            raw_text=b.raw_text,
            records=b.records,
            use_ai=b.use_ai,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/onboard/analyze-file")
async def onboard_analyze_file(
    f: UploadFile = File(...),
    source_name: str = Form(default=""),
    use_ai: bool = Form(default=True),
    ctx: dict = Depends(get_ctx),
):
    """Read-only AI schema analyzer for uploaded messy files (CSV, XLSX, JSON, PDF)."""
    _require(ctx, "ingest.write")
    raw = await f.read()
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(413, "File exceeds 20 MB upload limit")
    if len(raw) == 0:
        raise HTTPException(400, "Uploaded file is empty")
    try:
        ing.scan_malware(raw)
    except ValueError as e:
        raise HTTPException(400, str(e))
    existing = list_all("nodes", ctx)
    try:
        plan = onboard_svc.analyze_payload(
            source_name=source_name.strip() or (f.filename or "Uploaded File"),
            existing_nodes=existing,
            filename=f.filename,
            raw_bytes=raw,
            use_ai=use_ai,
        )
        _, flat_rows, _ = onboard_svc.parse_raw_payload(filename=f.filename, raw_bytes=raw)
        return {**plan, "parsed_rows": flat_rows}
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/onboard/apply")
def onboard_apply(b: OnboardApplyIn, ctx: dict = Depends(get_ctx)):
    """Apply human-approved schema mapping + fuzzy entity aliases into the live operating graph."""
    _require(ctx, "ingest.write")
    t0 = time.perf_counter()
    try:
        _, raw_rows, _ = onboard_svc.parse_raw_payload(raw_text=b.raw_text, records=b.records)
    except ValueError as e:
        raise HTTPException(400, str(e))

    sys_key = re.sub(r"[^a-z0-9_]+", "_", b.source_system.strip().lower()).strip("_") or "custom_app"
    canonical_rows = onboard_svc.transform_rows_with_plan(
        raw_rows, b.column_map, alias_map=b.alias_map, source_system=sys_key
    )
    if not canonical_rows:
        raise HTTPException(400, "No rows mapped — assign at least one B-X entity or metric column.")

    # Reuse or create a governed connector profile for this custom source system
    existing_conns = list_all("integrations", ctx)
    conn = next((c for c in existing_conns if c.get("provider_key") == sys_key and c.get("name") == b.source_name), None)
    now = _now()
    mapped_entities = sorted({onboard_svc.ENTITY_ROLE_TO_TYPE[t] for t in b.column_map.values() if t in onboard_svc.ENTITY_ROLE_TO_TYPE})
    if conn is None and b.save_connector:
        conn = insert(
            "integrations",
            ctx,
            {
                "provider_key": sys_key,
                "provider_name": f"AI-Mapped ({sys_key})",
                "category": "AI-Onboarded Systems",
                "name": b.source_name.strip(),
                "config": {"column_map": b.column_map, "alias_map": b.alias_map},
                "sync_mode": "manual",
                "enabled": True,
                "health": "healthy",
                "entities_mapped": mapped_entities,
                "webhook_secret": "bxwh_" + secrets.token_urlsafe(18),
                "last_sync_at": now,
                "records_synced": 0,
                "nodes_linked": 0,
                "edges_linked": 0,
                "created_at": now,
                "updated_at": now,
            },
        )
    elif conn is None:
        conn = {"id": f"onboard:{sys_key}", "provider_key": sys_key, "name": b.source_name}

    compiled = _compile_connector_records(ctx, conn, sys_key, canonical_rows)
    dur = int((time.perf_counter() - t0) * 1000)
    finished = _now()

    if b.save_connector and sget("integrations", ctx, conn["id"]):
        distinct_nodes, distinct_edges = _count_connector_links(ctx, conn)
        update(
            "integrations",
            ctx,
            conn["id"],
            {
                "health": "healthy",
                "last_sync_at": finished,
                "config": {"column_map": b.column_map, "alias_map": b.alias_map},
                "entities_mapped": mapped_entities or conn.get("entities_mapped", []),
                "records_synced": compiled["rows"],
                "nodes_linked": distinct_nodes,
                "edges_linked": distinct_edges,
                "updated_at": finished,
            },
        )

    run = insert(
        "integration_runs",
        ctx,
        {
            "integration_id": conn["id"],
            "provider_key": sys_key,
            "connector_name": b.source_name.strip(),
            "status": "COMPLETED",
            "trigger": "ai_onboarding",
            "rows_synced": compiled["rows"],
            "nodes_linked": compiled["nodes"],
            "edges_linked": compiled["edges"],
            "graph_version": compiled["version"],
            "started_at": now,
            "finished_at": finished,
            "duration_ms": dur,
            "error": None,
        },
    )
    auditlog.record(
        ctx,
        "integration.onboard_apply",
        f"integration:{conn['id']}",
        after={"source": b.source_name, "system": sys_key, "rows": compiled["rows"], "nodes": compiled["nodes"], "edges": compiled["edges"], "aliases_applied": len(b.alias_map)},
    )
    return {"ok": True, "run": run, "graph": compiled, "connector_id": conn["id"], "mapped_rows_preview": canonical_rows[:3]}


@router.get("/runs")
def list_runs(ctx: dict = Depends(get_ctx), limit: int = 50):
    limit = max(1, min(int(limit or 50), 200))
    rows = list_all("integration_runs", ctx)
    rows.sort(key=lambda r: r.get("started_at", ""), reverse=True)
    return rows[:limit]


@router.get("/lineage")
def cross_system_lineage(ctx: dict = Depends(get_ctx)):
    """End-to-end traceability report: connected systems, entity coverage,
    cross-system bridges, and untracked/disconnected entities."""
    connectors = list_all("integrations", ctx)
    nodes = list_all("nodes", ctx)
    edges = list_all("edges", ctx)
    sources = list_all("data_sources", ctx)

    deg = {n["id"]: 0 for n in nodes}
    node_map = {n["id"]: n for n in nodes}
    for e in edges:
        if e.get("source_node") in deg:
            deg[e["source_node"]] += 1
        if e.get("target_node") in deg:
            deg[e["target_node"]] += 1

    # Map every node to its originating system(s)
    systems_summary: dict[str, dict] = {}
    for c in connectors:
        k = c["provider_key"]
        systems_summary[k] = {
            "provider_key": k,
            "name": c["name"],
            "category": c.get("category", "Other"),
            "health": c.get("health", "configured"),
            "last_sync_at": c.get("last_sync_at"),
            "nodes": 0,
            "entity_types": set(),
        }

    untracked_nodes = []
    disconnected_nodes = []
    for n in nodes:
        sys_list = list(n.get("source_systems") or [])
        docs = list(n.get("source_docs") or [])
        if not sys_list and not docs:
            untracked_nodes.append({"id": n["id"], "name": n.get("name"), "type": n.get("type")})
        if deg.get(n["id"], 0) == 0:
            disconnected_nodes.append({"id": n["id"], "name": n.get("name"), "type": n.get("type")})
        for s in sys_list:
            if s not in systems_summary:
                systems_summary[s] = {"provider_key": s, "name": s, "category": "Connected", "health": "healthy", "last_sync_at": None, "nodes": 0, "entity_types": set()}
            systems_summary[s]["nodes"] += 1
            systems_summary[s]["entity_types"].add(n.get("type", "Entity"))

    # Cross-system edges (edges connecting nodes originating from different systems or docs)
    bridges = []
    for e in edges:
        a = node_map.get(e.get("source_node"))
        b = node_map.get(e.get("target_node"))
        if not a or not b:
            continue
        sa = set(a.get("source_systems") or a.get("source_docs") or ["core"])
        sb = set(b.get("source_systems") or b.get("source_docs") or ["core"])
        if sa != sb:
            bridges.append({
                "edge_id": e["id"],
                "relation": e.get("type", "links_to"),
                "from_node": a.get("name"),
                "from_type": a.get("type"),
                "from_system": sorted(sa)[0],
                "to_node": b.get("name"),
                "to_type": b.get("type"),
                "to_system": sorted(sb)[0],
            })

    formatted_systems = [
        {**v, "entity_types": sorted(v["entity_types"])}
        for v in systems_summary.values()
    ]
    return {
        "connected_systems": len(connectors),
        "file_sources": len(sources),
        "total_entities": len(nodes),
        "total_links": len(edges),
        "cross_system_bridges": len(bridges),
        "untracked_count": len(untracked_nodes),
        "disconnected_count": len(disconnected_nodes),
        "systems": formatted_systems,
        "bridges": bridges[:50],
        "untracked_entities": untracked_nodes[:30],
        "disconnected_entities": disconnected_nodes[:30],
    }
