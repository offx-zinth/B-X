"""Seed a realistic virtual small manufacturing company into Postgres.

Creates (and replaces) a dedicated schema ``erp_factory`` so the B-X Nexus
app tables in ``public`` are NEVER touched. Uses psycopg v3.

Reads DATABASE_URL from (in order):
  1. environment variable DATABASE_URL
  2. .env file at the repo root (DATABASE_URL=...)
  3. default postgresql://xray:xray@localhost:5432/xray
"""
from __future__ import annotations

import os
import re
from pathlib import Path

DEFAULT_DSN = "postgresql://xray:xray@localhost:5432/xray"
SCHEMA = "erp_factory"

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_env_file() -> None:
    env_path = REPO_ROOT / ".env"
    if not env_path.is_file():
        return
    try:
        for raw in env_path.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except Exception:
        pass


def _get_dsn() -> str:
    _load_env_file()
    return (os.environ.get("DATABASE_URL") or DEFAULT_DSN).strip()


# ---------- Data ----------

SUPPLIERS = [
    ("Jindal Composite Alloys", "Carbon Fiber (single-source)", 14, 45.00, 0.84, "Tiruvallur, Tamil Nadu"),
    ("Precision Resin Works", "Resins & Adhesives", 7, 18.50, 0.92, "Chennai, Tamil Nadu"),
    ("Chennai CNC Tooling", "Tooling & Consumables", 5, 12.00, 0.95, "Chennai, Tamil Nadu"),
    ("Highland Wax Suppliers", "Wax & Coatings", 6, 8.75, 0.90, "Coimbatore, Tamil Nadu"),
    ("Snowboard Vendor", "Finished Goods / Components", 10, 32.00, 0.88, "Manali, Himachal Pradesh"),
]

MATERIALS = [
    ("Carbon Fiber Prepreg", "Jindal Composite Alloys", 120, 15, 40, 8, 45.00),
    ("Epoxy Resin System", "Precision Resin Works", 300, 20, 60, 15, 18.50),
    ("CNC Router Bits", "Chennai CNC Tooling", 500, 8, 25, 62, 12.00),
    ("Paraffin Ski Wax", "Highland Wax Suppliers", 90, 10, 30, 9, 8.75),
    ("Edge Sealant Tape", "Snowboard Vendor", 18, 6, 20, 3, 5.50),  # low cover -> risk lights up
]

MACHINES = [
    ("CNC Router M1", "CNC Router", 400, 94, 2.0, "CNC Router Bits"),
    ("Hydraulic Hot Press P2", "Hydraulic Hot Press", 220, 89, 1.5, "Epoxy Resin System"),
    ("Edge Grinder G3", "Edge Grinder", 380, 76, 0.5, "Edge Sealant Tape"),
    ("Automated Wax Coater W1", "Automated Wax Coater", 300, 68, 1.0, "Paraffin Ski Wax"),
]

PRODUCTION_LINES = [
    ("Snowboard Line A", "CNC Router M1", "Carbon Fiber Prepreg", "The 3p Fulfilled Snowboard", 45, 180.00, 2.5),
    ("Snowboard Line B", "Hydraulic Hot Press P2", "Epoxy Resin System", "The Collection Snowboard: Hydrogen", 30, 210.00, 1.8),
    ("Wax Line C", "Automated Wax Coater W1", "Paraffin Ski Wax", "Selling Plans Ski Wax", 200, 6.50, 0.5),
    ("Gift Card Line D", "Edge Grinder G3", "Edge Sealant Tape", "Gift Card", 500, 1.20, 0.2),
]

EMPLOYEES = [
    ("Ramesh Kumar", "Line Lead - Snowboards", "Morning", "Snowboard Line A"),
    ("Priya Menon", "Line Lead - Composite Press", "Morning", "Snowboard Line B"),
    ("Arjun Das", "Line Lead - Wax Coating", "Evening", "Wax Line C"),
    ("Sneha Iyer", "Line Lead - Gift Cards & Finishing", "Morning", "Gift Card Line D"),
]

WAREHOUSE_INVENTORY = [
    ("North Warehouse", "The 3p Fulfilled Snowboard", 120, 40, 8),
    ("South Warehouse", "The Collection Snowboard: Hydrogen", 60, 25, 5),
    ("Central Warehouse", "Selling Plans Ski Wax", 400, 100, 20),
    ("East Warehouse", "Gift Card", 900, 200, 45),
]


DDL = {
    "suppliers": """
        CREATE TABLE erp_factory.suppliers (
            supplier_id TEXT PRIMARY KEY,
            category TEXT NOT NULL,
            lead_time_days INT NOT NULL,
            unit_cost NUMERIC(10,2) NOT NULL,
            reliability NUMERIC(4,3) NOT NULL,
            location TEXT NOT NULL
        );
    """,
    "materials": """
        CREATE TABLE erp_factory.materials (
            material_id TEXT PRIMARY KEY,
            supplier_id TEXT NOT NULL REFERENCES erp_factory.suppliers(supplier_id),
            stock_units INT NOT NULL,
            daily_burn_rate INT NOT NULL,
            reorder_point INT NOT NULL,
            days_of_cover INT NOT NULL,
            unit_cost NUMERIC(10,2) NOT NULL
        );
    """,
    "machines": """
        CREATE TABLE erp_factory.machines (
            machine_id TEXT PRIMARY KEY,
            machine_type TEXT NOT NULL,
            capacity_per_day INT NOT NULL,
            utilization_pct INT NOT NULL,
            downtime_hours NUMERIC(4,2) NOT NULL,
            material_id TEXT NOT NULL REFERENCES erp_factory.materials(material_id)
        );
    """,
    "production_lines": """
        CREATE TABLE erp_factory.production_lines (
            production_line TEXT PRIMARY KEY,
            machine_id TEXT NOT NULL REFERENCES erp_factory.machines(machine_id),
            material_id TEXT NOT NULL REFERENCES erp_factory.materials(material_id),
            product_id TEXT NOT NULL,
            daily_output INT NOT NULL,
            unit_cost NUMERIC(10,2) NOT NULL,
            defect_rate_pct NUMERIC(4,2) NOT NULL
        );
    """,
    "employees": """
        CREATE TABLE erp_factory.employees (
            employee_name TEXT PRIMARY KEY,
            role_title TEXT NOT NULL,
            shift TEXT NOT NULL,
            production_line TEXT NOT NULL REFERENCES erp_factory.production_lines(production_line)
        );
    """,
    "warehouse_inventory": """
        CREATE TABLE erp_factory.warehouse_inventory (
            warehouse TEXT PRIMARY KEY,
            product_id TEXT NOT NULL,
            stock_units INT NOT NULL,
            reorder_point INT NOT NULL,
            days_of_cover INT NOT NULL
        );
    """,
}


def main() -> None:
    dsn = _get_dsn()
    import psycopg

    with psycopg.connect(dsn, connect_timeout=8, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("DROP SCHEMA IF EXISTS erp_factory CASCADE;")
            cur.execute("CREATE SCHEMA erp_factory;")

            for name, ddl in DDL.items():
                cur.execute(ddl)

            # suppliers
            for sid, cat, lt, uc, rel, loc in SUPPLIERS:
                cur.execute(
                    "INSERT INTO erp_factory.suppliers (supplier_id, category, lead_time_days, unit_cost, reliability, location) VALUES (%s,%s,%s,%s,%s,%s)",
                    (sid, cat, lt, uc, rel, loc),
                )

            # materials
            for mid, sid, su, dbr, rp, doc, uc in MATERIALS:
                cur.execute(
                    "INSERT INTO erp_factory.materials (material_id, supplier_id, stock_units, daily_burn_rate, reorder_point, days_of_cover, unit_cost) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (mid, sid, su, dbr, rp, doc, uc),
                )

            # machines
            for mid, mt, cpd, up, dh, matid in MACHINES:
                cur.execute(
                    "INSERT INTO erp_factory.machines (machine_id, machine_type, capacity_per_day, utilization_pct, downtime_hours, material_id) VALUES (%s,%s,%s,%s,%s,%s)",
                    (mid, mt, cpd, up, dh, matid),
                )

            # production_lines
            for pl, mid, matid, pid, do, uc, dr in PRODUCTION_LINES:
                cur.execute(
                    "INSERT INTO erp_factory.production_lines (production_line, machine_id, material_id, product_id, daily_output, unit_cost, defect_rate_pct) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (pl, mid, matid, pid, do, uc, dr),
                )

            # employees
            for en, rt, sh, pl in EMPLOYEES:
                cur.execute(
                    "INSERT INTO erp_factory.employees (employee_name, role_title, shift, production_line) VALUES (%s,%s,%s,%s)",
                    (en, rt, sh, pl),
                )

            # warehouse_inventory
            for wh, pid, su, rp, doc in WAREHOUSE_INVENTORY:
                cur.execute(
                    "INSERT INTO erp_factory.warehouse_inventory (warehouse, product_id, stock_units, reorder_point, days_of_cover) VALUES (%s,%s,%s,%s,%s)",
                    (wh, pid, su, rp, doc),
                )

            # Grant app role read access (best-effort)
            try:
                cur.execute("GRANT USAGE ON SCHEMA erp_factory TO xray_app;")
                cur.execute("GRANT SELECT ON ALL TABLES IN SCHEMA erp_factory TO xray_app;")
                cur.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA erp_factory GRANT SELECT ON TABLES TO xray_app;")
            except Exception:
                pass

            # Print row counts
            tables = list(DDL.keys())
            print(f"Seeded schema: {SCHEMA}")
            total = 0
            for t in tables:
                cur.execute(f"SELECT COUNT(*) FROM erp_factory.{t}")
                n = cur.fetchone()[0]
                total += n
                print(f"  erp_factory.{t}: {n} rows")
            print(f"  TOTAL: {total} rows")


if __name__ == "__main__":
    main()