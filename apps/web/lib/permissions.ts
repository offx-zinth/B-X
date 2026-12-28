const RANK: Record<string, number> = { Viewer: 0, Analyst: 1, Admin: 2, Owner: 3 };

export function roleRank(role?: string): number {
  return RANK[role || "Viewer"] ?? 0;
}

export function can(role: string | undefined, action: string): boolean {
  // Mirrors apps/api/app/core/roles.py POLICY — frontend gating only (API enforces).
  const need: Record<string, string> = {
    "graph.read": "Viewer",
    "graph.write": "Analyst",
    "ingest.write": "Analyst",
    "formula.write": "Analyst",
    "formula.approve": "Admin",
    "simulation.write": "Analyst",
    "report.read": "Viewer",
    "report.write": "Analyst",
    "admin.write": "Admin",
    "owner.write": "Owner",
    "workflow.write": "Analyst",
    "workflow.approve": "Admin",
    "workflow.execute": "Admin",
  };
  const needRole = need[action] || "Admin";
  return roleRank(role) >= roleRank(needRole);
}

export const ROLE_BLURB: Record<string, string> = {
  Owner: "Full control — users, roles, approvals, data, simulations.",
  Admin: "Manage users (except Owners), approve formulas, all data + simulations.",
  Analyst: "Upload, edit graph, propose formulas, run simulations. Cannot approve or manage users.",
  Viewer: "Read-only — dashboards, graph, reports. No uploads, edits, or simulations.",
};

export function roleTone(role?: string): "neutral" | "good" | "warn" | "bad" {
  if (role === "Owner") return "good";
  if (role === "Admin") return "good";
  if (role === "Analyst") return "warn";
  return "neutral";
}
