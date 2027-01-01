/**
 * Plain-English Executive Formatters for B-X Nexus.
 *
 * Ensures zero raw engineering tokens (`Production.capacity`, `v6 · 71n`,
 * `fan-out`, `binding MIN()`, `get_financial_ledger`, or raw database UUIDs)
 * leak into executive views.
 */

const EXACT_METRIC_LABELS: Record<string, string> = {
  "Production.capacity": "Production Capacity",
  "Production.daily_output": "Daily Production Output",
  "Production.daily_capacity": "Daily Production Capacity",
  "Production.unit_cost": "Production Unit Cost",
  "Production.defect_rate_pct": "Production Defect Rate",
  "Order.fulfillable": "Fulfillable Orders",
  "Order.backlog": "Unfulfilled Order Backlog",
  "Order.avg_value": "Average Order Value",
  "Order.revenue": "Order Revenue",
  "Order.amount": "Order Value",
  "Order.quantity": "Order Volume",
  "Revenue.total": "Total Revenue",
  "Cost.production": "Production Cost",
  "Cost.total": "Total Operating Cost",
  "Margin.total": "Gross Margin",
  "Margin.pct": "Gross Margin %",
  "Supplier.capacity": "Supplier Supply Capacity",
  "Supplier.lead_time": "Supplier Delivery Lead Time",
  "Supplier.lead_time_days": "Supplier Delivery Lead Time",
  "Machine.capacity": "Equipment Capacity",
  "Machine.capacity_per_day": "Daily Equipment Capacity",
  "Machine.utilization": "Equipment Utilization",
  "Machine.utilization_pct": "Equipment Utilization",
  "Machine.downtime_hours": "Equipment Downtime",
  "Material.available": "Raw Material Stock",
  "Material.stock_units": "Raw Material Stock",
  "Material.required": "Material Required per Unit",
  "Material.days_of_cover": "Material Days of Cover",
  "Material.daily_burn_rate": "Daily Material Usage",
  "Material.reorder_point": "Material Reorder Threshold",
  "Material.unit_cost": "Material Unit Cost",
  "Inventory.available": "Warehouse Stock",
  "Inventory.stock_units": "Warehouse Stock",
  "Inventory.days_of_cover": "Warehouse Days of Cover",
  "Inventory.reorder_level": "Inventory Reorder Level",
  "Inventory.reorder_point": "Inventory Reorder Point",
  "Product.stock_units": "Finished Goods Stock",
  "Product.unit_price": "Product Selling Price",
  "Product.avg_value": "Average Product Value",
  "Demand.quantity": "Customer Demand",
  "Employee.daily_capacity": "Workforce Daily Capacity",
  "Payment.outstanding": "Open Receivables",
  "Payment.overdue": "Overdue Receivables",
  "Payment.amount": "Invoice Amount",
  "Payment.amount_due": "Invoice Balance Due",
  "Customer.balance": "Customer Balance",
  "Customer.annual_revenue": "Customer Annual Revenue",
  "Customer.total_spent": "Customer Total Spend",
};

const TOOL_LABELS: Record<string, string> = {
  get_financial_ledger: "Financial Ledger",
  query_graph: "Business Directory",
  get_metric: "Live KPI Engine",
  list_metrics: "KPI Catalog",
  find_dependencies: "Impact Analysis",
  find_bottlenecks: "Constraint Analysis",
  find_risks: "Risk Scan",
  run_simulation: "Scenario Engine",
  explain_simulation: "Scenario Impact Analysis",
  suggest_optimization: "Optimization Engine",
  create_formula: "KPI Rule Draft",
  generate_report: "Executive Health Report",
};

const AUDIT_LABELS: Record<string, string> = {
  "graph.node.create": "Added Record",
  "graph.node.update": "Updated Record",
  "graph.node.delete": "Removed Record",
  "graph.edge.create": "Linked Entities",
  "simulation.run": "Ran Simulation",
  "scenario.create": "Saved Scenario",
  "integration.create": "Connected App",
  "integration.sync": "Synced App",
  "integration.oauth": "Authorized App",
  "integration.oauth_quick_connect": "Connected Sandbox",
  "integration.webhook": "Webhook Update",
  "integration.onboard_apply": "Imported Data",
  "workflow.create": "Created Workflow",
  "workflow.approve": "Approved Action",
  "workflow.execute": "Executed Action",
  "formula.approve": "Approved Rule",
  "report.generate": "Saved Report",
};

export function metricLabel(ref?: string | null): string {
  if (!ref) return "Metric";
  const clean = String(ref).trim();
  if (EXACT_METRIC_LABELS[clean]) return EXACT_METRIC_LABELS[clean];
  if (clean.includes(".")) {
    const [entity, prop] = clean.split(".", 2);
    const eLabel = entity.replace(/_/g, " ");
    const pLabel = prop
      .replace(/_pct$/i, " %")
      .replace(/_days$/i, " (Days)")
      .replace(/_usd$/i, " ($)")
      .replace(/_/g, " ")
      .replace(/\b\w/g, c => c.toUpperCase());
    return `${eLabel} ${pLabel}`.trim();
  }
  return clean.replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase());
}

export function metricUnit(ref?: string | null): "usd" | "days" | "pct" | "units" {
  const s = String(ref || "").toLowerCase();
  if (
    s.includes("revenue") ||
    s.includes("margin") ||
    s.includes("cost") ||
    s.includes("price") ||
    s.includes("amount") ||
    s.includes("balance") ||
    s.includes("outstanding") ||
    s.includes("overdue") ||
    s.includes("spent") ||
    s.includes("avg_value")
  ) {
    return "usd";
  }
  if (s.includes("lead_time") || s.includes("days_of_cover") || s.includes("aging")) return "days";
  if (s.includes("pct") || s.includes("utilization") || s.includes("rate")) return "pct";
  return "units";
}

export function formatMoney(v?: number | string | null, opts?: { signed?: boolean; decimals?: number }): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  const dec = opts?.decimals ?? (Math.abs(n) >= 100 ? 0 : 2);
  const absStr = Math.abs(n).toLocaleString(undefined, { minimumFractionDigits: dec, maximumFractionDigits: dec });
  if (n < 0) return `-$${absStr}`;
  if (opts?.signed && n > 0) return `+$${absStr}`;
  return `$${absStr}`;
}

export function formatMetricValue(ref: string, v: any, signed = false): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v);
  const unit = metricUnit(ref);
  if (unit === "usd") return formatMoney(n, { signed });
  const prefix = signed && n > 0 ? "+" : "";
  if (unit === "days") return `${prefix}${n.toLocaleString(undefined, { maximumFractionDigits: 1 })}d`;
  if (unit === "pct") return `${prefix}${n.toLocaleString(undefined, { maximumFractionDigits: 1 })}%`;
  return `${prefix}${n.toLocaleString(undefined, { maximumFractionDigits: 1 })}`;
}

export function formatChangeSummary(changes?: any[]): string {
  if (!Array.isArray(changes) || changes.length === 0) return "Baseline assumptions";
  return changes
    .map(c => `${metricLabel(c.target)} → ${formatMetricValue(c.target, c.value)}`)
    .join(" · ");
}

export function formatCalendarDate(isoOrDate?: string | Date | null): string {
  if (!isoOrDate) return "—";
  const d = typeof isoOrDate === "string"
    ? new Date(isoOrDate.length === 10 ? `${isoOrDate}T12:00:00` : isoOrDate)
    : isoOrDate;
  if (Number.isNaN(d.getTime())) return String(isoOrDate);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function addCalendarDaysLabel(baseIso?: string | null, offsetDays = 0): string {
  const base = baseIso
    ? new Date(baseIso.length === 10 ? `${baseIso}T12:00:00` : baseIso)
    : new Date();
  if (Number.isNaN(base.getTime())) return `Day ${offsetDays + 1}`;
  const dt = new Date(base.getTime() + offsetDays * 86_400_000);
  return dt.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function formatRelativeSync(iso?: string | null): string {
  if (!iso) return "Live";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Live";
  const diffMin = Math.max(0, Math.round((Date.now() - d.getTime()) / 60_000));
  if (diffMin < 2) return "Synced just now";
  if (diffMin < 60) return `Synced ${diffMin}m ago`;
  const diffHr = Math.round(diffMin / 60);
  if (diffHr < 24) return `Synced ${diffHr}h ago`;
  return `Synced ${d.toLocaleDateString(undefined, { month: "short", day: "numeric" })}`;
}

export function formatToolLabel(toolName: string): string {
  return TOOL_LABELS[toolName] || toolName.replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase());
}

export function formatAuditAction(action?: string | null): string {
  if (!action) return "Activity";
  if (AUDIT_LABELS[action]) return AUDIT_LABELS[action];
  return action.replace(/[._]/g, " ").replace(/\b\w/g, c => c.toUpperCase());
}

/** Replace any leftover backend jargon or raw Type.property tokens in prose strings. */
export function cleanExecutiveText(text?: string | null): string {
  if (!text) return "";
  let s = String(text);
  // Replace known Type.property tokens cleanly
  s = s.replace(/\b([A-Z][A-Za-z0-9_]*)\.([a-z_][A-Za-z0-9_]*)\b/g, (m) => metricLabel(m));
  // Replace raw fan-out / binding MIN() phrases if cached from older runs
  s = s.replace(/binding\s+MIN\(\)\s*input/gi, "limits throughput capacity");
  s = s.replace(/fan-out\s+(\d+)/gi, "$1 direct dependencies");
  s = s.replace(/;\s*/g, " · ");
  return s;
}
