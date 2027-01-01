"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { apiFetch, emitShellRefresh, formatDate, humanize } from "../../lib/api";
import { cleanExecutiveText, formatAuditAction, formatChangeSummary, formatMoney, formatRelativeSync, metricLabel } from "../../lib/executive";
import { useAuth } from "../../lib/auth";
import { can, ROLE_BLURB } from "../../lib/permissions";
import { query } from "../../lib/query";
import { Badge, Btn, Card, ErrorNote, SectionTitle, Skeleton, SuccessNote } from "../../components/ui";
import LedgerProofDrawer, { LedgerProofKind } from "../../components/LedgerProofDrawer";

function sevTone(s: string): "bad" | "warn" | "good" | "neutral" {
  return s === "HIGH" ? "bad" : s === "MEDIUM" ? "warn" : s === "LOW" ? "good" : "neutral";
}

function VerifyLink({ sim }: { sim?: { target?: string; value?: number | string } }) {
  if (!sim?.target || sim.value == null) return null;
  const num = typeof sim.value === "number" ? sim.value : Number(String(sim.value).replace(/,/g, ""));
  if (!Number.isFinite(num)) return null;
  const q = new URLSearchParams({ target: sim.target, value: String(num), name: `Test ${metricLabel(sim.target)}` }).toString();
  return <Link href={`/simulations?${q}`} className="shrink-0 whitespace-nowrap font-mono text-[11px] font-semibold text-[#0F766E] hover:underline">Simulate →</Link>;
}

function formatEvidence(r: any): string | null {
  const ev = r?.evidence || {};
  if (r?.kind === "single_supplier_per_material" || r?.kind === "single_supplier") {
    const names = ev.supplier_names?.length
      ? ev.supplier_names.join(", ")
      : ev.node_names?.length
        ? ev.node_names.join(", ")
        : (ev.supplier_ids || []).map((s: string) => s.slice(0, 8)).join(", ");
    return names ? `Suppliers: ${names}` : null;
  }
  if (r?.kind === "low_inventory_cover" && ev.days_of_cover != null) {
    return `Cover: ${ev.days_of_cover}d (buffer < 5d)`;
  }
  if (r?.kind === "disconnected") {
    const names = ev.node_names?.length ? ev.node_names.join(" · ") : (ev.node_ids || []).map((s: string) => s.slice(0, 8)).join(", ");
    return names ? `${ev.count ?? ""} unlinked: ${names}`.trim() : null;
  }
  if (ev.ref && ev.value != null) return `${metricLabel(ev.ref)}: ${ev.value}`;
  return null;
}

function RadialGauge({ value, label, sub, color }: { value: number; label: string; sub: string; color: string }) {
  const pct = Math.max(0, Math.min(100, Math.round(value)));
  const r = 34;
  const c = 2 * Math.PI * r;
  const offset = c * (1 - pct / 100);
  return (
    <div className="flex items-center gap-3.5">
      <svg width="84" height="84" viewBox="0 0 84 84" className="shrink-0">
        <circle cx="42" cy="42" r={r} fill="none" stroke="#E2E8F0" strokeWidth="7" />
        <circle
          cx="42" cy="42" r={r} fill="none" stroke={color} strokeWidth="7"
          strokeLinecap="round" strokeDasharray={c} strokeDashoffset={offset}
          transform="rotate(-90 42 42)"
        />
        <text x="42" y="45" textAnchor="middle" fontSize="16" fontWeight="700" fontFamily="var(--font-mono), monospace" fill="#1E293B">
          {pct}
        </text>
      </svg>
      <div className="min-w-0">
        <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">{label}</p>
        <p className="mt-0.5 truncate font-display text-[15px] font-semibold text-[#1E293B]">{sub}</p>
      </div>
    </div>
  );
}

export default function Dashboard() {
  const { session } = useAuth();
  const [d, setD] = useState<any>(null);
  const [alerts, setAlerts] = useState<any[]>([]);
  const [draftingId, setDraftingId] = useState("");
  const [alertNotice, setAlertNotice] = useState("");
  const [proofKind, setProofKind] = useState<LedgerProofKind>(null);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!session) return;
    query(
      `dashboard:${session.email}`,
      async () => {
        const r = await apiFetch("/dashboard/");
        if (!r.ok) throw new Error("Dashboard load failed");
        return r.json();
      },
      20_000,
    )
      .then(setD)
      .catch((e: any) => setErr(e.message))
      .finally(() => setLoading(false));

    apiFetch("/operations/alerts")
      .then(r => (r.ok ? r.json() : null))
      .then(j => { if (j?.alerts) setAlerts(j.alerts); })
      .catch(() => null);
  }, [session]);

  async function draftAlertWorkflow(al: any) {
    const rec = al?.recommended_action;
    if (!rec) return;
    setDraftingId(al.id);
    setAlertNotice("");
    try {
      const r = await apiFetch("/operations/alerts/draft-workflow", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          alert_id: al.id,
          title: rec.title,
          description: rec.description,
          workflow_type: rec.workflow_type,
          expected_impact: rec.expected_impact,
          linked_node_id: al.node_id || null,
          payload: rec.payload || {},
        }),
      });
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        throw new Error(j.detail || "Could not draft workflow");
      }
      emitShellRefresh();
      setAlertNotice(`Drafted "${rec.title}" for Owner/Admin approval in Approvals queue.`);
    } catch (e: any) {
      setErr(e?.message || "Failed to draft workflow");
    } finally {
      setDraftingId("");
    }
  }

  if (loading) {
    return (
      <main className="mx-auto max-w-[1600px] space-y-4 px-5 py-5">
        <Skeleton className="h-14" />
        <div className="grid gap-3 md:grid-cols-4"><Skeleton className="h-24" /><Skeleton className="h-24" /><Skeleton className="h-24" /><Skeleton className="h-24" /></div>
        <div className="grid gap-3 lg:grid-cols-2"><Skeleton className="h-72" /><Skeleton className="h-72" /></div>
      </main>
    );
  }
  if (err) {
    return (
      <main className="mx-auto max-w-[1600px] px-5 py-8">
        <ErrorNote msg={err} />
        <p className="mt-3 text-[13px] text-[#475569]"><Link href="/login" className="font-semibold text-[#0F766E] hover:underline">Go to login →</Link></p>
      </main>
    );
  }

  const bs = d.business_state || {};
  const ek = d.executive_kpis || {};
  const ledger = d.ledger || null;
  const role = d.tenant?.role || session?.role || "Viewer";
  const isEmpty = bs.is_empty || bs.nodes === 0;
  const cb = d.confidence_breakdown || {};
  const recs: any[] = d.recommended_actions || [];
  const bottlenecks: any[] = d.current_bottlenecks || [];
  const risks: any[] = d.risk_hotspots || [];
  const changes: any[] = d.recent_changes || [];
  const sims: any[] = d.active_simulations || [];
  const confPct = Math.round((d.model_confidence || 0) * 100);
  const riskScore = Number(d.operational_risk_score ?? 0);
  const healthScore = Math.max(0, Math.min(100, 100 - riskScore));
  const maxBottleneck = Math.max(1, ...bottlenecks.map(b => Number(b.score || 0)));

  const riskBySev = risks.reduce((acc: Record<string, number>, r: any) => {
    const s = String(r.severity || "LOW").toUpperCase();
    acc[s] = (acc[s] || 0) + 1;
    return acc;
  }, {});

  return (
    <main className="mx-auto max-w-[1600px] space-y-4 px-5 py-4">
      {/* Compact enterprise command header */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white px-4 py-3 shadow-[0_1px_2px_rgba(15,23,42,0.04)]">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="font-display text-[18px] font-semibold tracking-tight text-[#1E293B]">
              {d.tenant?.name || "Workspace"} — Executive Overview
            </h1>
            <Badge tone="good">{formatRelativeSync(d.data_freshness?.last_observed)}</Badge>
            <Badge tone={d.operational_risk === "HIGH" ? "bad" : d.operational_risk === "MEDIUM" ? "warn" : "good"}>
              Risk: {humanize(d.operational_risk || "Low")}
            </Badge>
          </div>
          <p className="mt-0.5 truncate text-[12px] text-[#475569]">
            Health: {humanize(d.business_health)} · {d.data_freshness?.connected_systems ?? 0} connected systems · Updated {formatDate(d.data_freshness?.last_observed)}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Link href="/analytics"><Btn variant="ghost">Analytics</Btn></Link>
          <Link href="/simulations"><Btn variant="ghost">Simulate</Btn></Link>
          <Link href="/workspace"><Btn>Open Graph Workbench</Btn></Link>
        </div>
      </div>

      {!can(role, "simulation.write") && (
        <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-[12px] text-amber-800">
          Signed in as <b>{role}</b> — {ROLE_BLURB[role]} Write actions enforced server-side.
        </p>
      )}

      {isEmpty ? (
        <Card className="p-8 text-center">
          <p className="font-display text-[17px] font-semibold text-[#1E293B]">Connect your business tools in 3 quick steps</p>
          <p className="mx-auto mt-1.5 max-w-[58ch] text-[13px] text-[#475569]">
            Link Shopify, Stripe, HubSpot, Zoho CRM, QuickBooks, or Xero with 1-click authorization — or drop a spreadsheet — to populate your reconciled revenue, receivables, and risk overview.
          </p>
          <div className="mt-4 flex justify-center gap-2">
            <Link href="/onboarding"><Btn>Start 3-Step Setup Wizard →</Btn></Link>
            <Link href="/data-sources"><Btn variant="ghost">Browse All Connectors</Btn></Link>
          </div>
        </Card>
      ) : (
        <>
          {/* Single-Source-of-Truth Executive Financial & Operational KPI Strip (click any card for line-item proof) */}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <button
              type="button"
              onClick={() => setProofKind("revenue")}
              className="rounded-lg border border-slate-200 bg-white p-3.5 text-left shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition-colors hover:border-[#0D9488]"
            >
              <div className="flex items-center justify-between">
                <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Booked Revenue</p>
                <span className="font-mono text-[9.5px] font-semibold text-[#0F766E]">Proof →</span>
              </div>
              <p className="tnum mt-1 font-display text-[22px] font-semibold leading-none text-[#1E293B]">
                ${Number(ek.total_revenue || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}
              </p>
              <p className="tnum mt-1.5 font-mono text-[10.5px] text-[#0F766E]">
                ${Number(ek.paid_revenue || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })} collected · {ek.active_orders ?? 0} invoices
              </p>
            </button>
            <button
              type="button"
              onClick={() => setProofKind("unpaid_ar")}
              className="rounded-lg border border-slate-200 bg-white p-3.5 text-left shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition-colors hover:border-[#0D9488]"
            >
              <div className="flex items-center justify-between">
                <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Open / Unpaid AR</p>
                <span className="font-mono text-[9.5px] font-semibold text-[#0F766E]">Proof →</span>
              </div>
              <p className={`tnum mt-1 font-display text-[22px] font-semibold leading-none ${Number(ek.unpaid_ar || 0) > 0 ? "text-amber-700" : "text-[#1E293B]"}`}>
                ${Number(ek.unpaid_ar || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}
              </p>
              <p className="tnum mt-1.5 font-mono text-[10.5px] text-[#475569]">
                {ek.unpaid_accounts ?? 0} account{ek.unpaid_accounts === 1 ? "" : "s"}
                {Number(ek.overdue_ar || 0) > 0 ? ` · $${Number(ek.overdue_ar).toLocaleString(undefined, { maximumFractionDigits: 0 })} overdue` : ""}
              </p>
            </button>
            <button
              type="button"
              onClick={() => setProofKind("margin")}
              className="rounded-lg border border-slate-200 bg-white p-3.5 text-left shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition-colors hover:border-[#0D9488]"
            >
              <div className="flex items-center justify-between">
                <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Gross Margin</p>
                <span className="font-mono text-[9.5px] font-semibold text-[#0F766E]">Proof →</span>
              </div>
              <p className="tnum mt-1 font-display text-[22px] font-semibold leading-none text-[#1E293B]">
                ${Number(ek.gross_margin || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}
              </p>
              <p className="tnum mt-1.5 font-mono text-[10.5px] text-[#0F766E]">
                {ek.margin_pct ?? 0}% · Cost ${Number(ek.total_cost || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}
              </p>
            </button>
            <button
              type="button"
              onClick={() => setProofKind("stock_cover")}
              className="rounded-lg border border-slate-200 bg-white p-3.5 text-left shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition-colors hover:border-[#0D9488]"
            >
              <div className="flex items-center justify-between">
                <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Stock Cover</p>
                <span className="font-mono text-[9.5px] font-semibold text-[#0F766E]">Proof →</span>
              </div>
              <p className="tnum mt-1 font-display text-[22px] font-semibold leading-none text-[#1E293B]">
                {ek.min_stock_cover_days != null ? `${ek.min_stock_cover_days}d min` : `${Number(ek.inventory_units || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}u`}
              </p>
              <p className="tnum mt-1.5 font-mono text-[10.5px] text-[#475569]">
                {ek.avg_stock_cover_days != null ? `Avg ${ek.avg_stock_cover_days}d · ` : ""}
                {ek.low_stock_items > 0 ? <span className="text-red-600">{ek.low_stock_items} low buffer</span> : `${Number(ek.inventory_units || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })} units`}
              </p>
            </button>
            <Card className="p-3.5">
              <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Governance Queue</p>
              <p className="tnum mt-1 font-display text-[22px] font-semibold leading-none text-[#1E293B]">
                {bs.pending_approvals ?? 0}
              </p>
              <p className="tnum mt-1.5 font-mono text-[10.5px] text-[#475569]">
                Pending approvals · {bs.open_tasks ?? 0} open tasks
              </p>
            </Card>
          </div>

          <LedgerProofDrawer kind={proofKind} ledger={ledger} onClose={() => setProofKind(null)} />

          {alertNotice && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-teal-200 bg-[#F0FDFA] px-3.5 py-2 text-[12.5px] font-medium text-[#0F766E]">
              <span>{alertNotice}</span>
              <Link href="/approvals" className="font-semibold underline">Review in Approvals →</Link>
            </div>
          )}

          {/* Proactive Closed-Loop Action Alerts */}
          {alerts.length > 0 && (
            <Card className="p-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <SectionTitle
                  kicker="Proactive Monitor"
                  title="Actionable cash & inventory alerts"
                  hint="Detected from your reconciled ledger. Every outbound action requires human approval before execution."
                />
                <Link href="/approvals" className="shrink-0 font-mono text-[11px] font-semibold text-[#0F766E] hover:underline">
                  Approvals Queue →
                </Link>
              </div>
              <div className="mt-3 grid gap-2.5 md:grid-cols-2 xl:grid-cols-3">
                {alerts.slice(0, 3).map((al: any) => (
                  <div key={al.id} className="flex flex-col justify-between gap-2.5 rounded-md border border-slate-200 bg-[#F8F7F4] p-3">
                    <div>
                      <div className="flex items-center justify-between gap-2">
                        <Badge tone={sevTone(al.severity)}>{al.severity}</Badge>
                        {al.recommended_action?.payload?.target_app && (
                          <Badge tone="good">{humanize(al.recommended_action.payload.target_app)}</Badge>
                        )}
                      </div>
                      <p className="mt-1.5 text-[12.5px] font-semibold text-[#1E293B]">{al.title}</p>
                      <p className="mt-0.5 text-[11.5px] text-[#475569]">{al.detail}</p>
                    </div>
                    {al.recommended_action && can(role, "workflow.write") && (
                      <div className="flex items-center justify-between gap-2 border-t border-slate-200/70 pt-2">
                        <span className="truncate text-[11px] font-medium text-[#0F766E]">
                          {al.recommended_action.expected_impact}
                        </span>
                        <Btn
                          variant="ghost"
                          disabled={draftingId === al.id}
                          onClick={() => draftAlertWorkflow(al)}
                        >
                          {draftingId === al.id ? "Drafting…" : al.recommended_action.label}
                        </Btn>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </Card>
          )}

          {/* Power BI KPI + Radial Gauges row */}
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
            <Card className="flex items-center justify-between p-4">
              <div>
                <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Connected Records</p>
                <p className="tnum mt-1 font-display text-[26px] font-semibold leading-none text-[#1E293B]">{bs.nodes ?? 0}</p>
                <p className="tnum mt-1.5 font-mono text-[11px] text-[#475569]">{bs.edges ?? 0} relationships · {bs.active_formulas ?? 0} active rules</p>
              </div>
              <div className="flex flex-col items-end gap-1">
                <Badge tone="good">Active</Badge>
                <span className="tnum font-mono text-[10px] text-slate-400">{bs.connected_systems ?? 0} systems</span>
              </div>
            </Card>

            <Card className="flex items-center p-4">
              <RadialGauge
                value={healthScore}
                label="Operational Health"
                sub={d.business_health || "Nominal"}
                color={healthScore >= 70 ? "#0D9488" : healthScore >= 40 ? "#D97706" : "#DC2626"}
              />
            </Card>

            <Card className="flex items-center p-4">
              <RadialGauge
                value={confPct}
                label="Model Confidence"
                sub={`${cb.by_level?.CONFIRMED || 0} confirmed`}
                color="#0F766E"
              />
            </Card>

            <Card className="flex flex-col justify-between p-4">
              <div className="flex items-center justify-between">
                <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Risk Exposure</p>
                <span className="tnum font-mono text-[11px] font-semibold text-[#1E293B]">{riskScore}/100</span>
              </div>
              <div className="mt-2.5 flex h-3 w-full overflow-hidden rounded-full bg-slate-100">
                {(riskBySev.HIGH || 0) > 0 && <div className="bg-red-600" style={{ width: `${((riskBySev.HIGH || 0) / Math.max(1, risks.length)) * 100}%` }} />}
                {(riskBySev.MEDIUM || 0) > 0 && <div className="bg-amber-500" style={{ width: `${((riskBySev.MEDIUM || 0) / Math.max(1, risks.length)) * 100}%` }} />}
                {(riskBySev.LOW || 0) > 0 && <div className="bg-[#0D9488]" style={{ width: `${((riskBySev.LOW || 0) / Math.max(1, risks.length)) * 100}%` }} />}
              </div>
              <div className="tnum mt-2 flex items-center gap-3 font-mono text-[10.5px] text-[#475569]">
                <span><b className="text-red-600">{riskBySev.HIGH || 0}</b> HIGH</span>
                <span><b className="text-amber-600">{riskBySev.MEDIUM || 0}</b> MED</span>
                <span><b className="text-[#0F766E]">{riskBySev.LOW || 0}</b> LOW</span>
              </div>
            </Card>
          </div>

          {/* Middle row: Bottleneck bar chart + Risk table */}
          <div className="grid gap-3 lg:grid-cols-2">
            <Card className="p-4">
              <div className="flex items-start justify-between gap-2">
                <SectionTitle kicker="Operational Constraints" title="Top bottlenecks & downstream impact" hint="Ranked by operational dependencies, downstream reach, and capacity limits." />
                <Link href="/dependencies" className="shrink-0 font-mono text-[11px] font-semibold text-[#0F766E] hover:underline">Explore →</Link>
              </div>
              <div className="mt-3.5 space-y-2.5">
                {bottlenecks.length === 0 ? (
                  <p className="py-4 text-[12.5px] text-[#475569]">No bottlenecks detected.</p>
                ) : (
                  bottlenecks.map((b: any, i: number) => {
                    const pct = Math.max(6, Math.round((Number(b.score || 0) / maxBottleneck) * 100));
                    return (
                      <div key={i} className="rounded-md border border-slate-200/80 bg-[#F8F7F4] p-2.5">
                        <div className="flex items-center justify-between gap-2 text-[12.5px]">
                          <span className="truncate font-semibold text-[#1E293B]">
                            <span className="mr-1.5 font-mono text-[11px] text-slate-400">{i + 1}.</span>
                            {b.node?.name}
                            <span className="ml-1.5 rounded bg-white px-1.5 py-0.5 text-[10.5px] font-medium text-[#475569] ring-1 ring-slate-200">{b.node?.type}</span>
                          </span>
                          <span className="tnum shrink-0 text-[11.5px] font-semibold text-[#0F766E]">
                            {b.downstream} impacted {b.downstream === 1 ? "area" : "areas"}
                          </span>
                        </div>
                        <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
                          <div className="h-full rounded-full bg-[#0D9488]" style={{ width: `${pct}%` }} />
                        </div>
                        <p className="mt-1 text-[11.5px] text-[#475569]">{cleanExecutiveText(b.reason)}</p>
                      </div>
                    );
                  })
                )}
              </div>
            </Card>

            <Card className="p-4">
              <div className="flex items-start justify-between gap-2">
                <SectionTitle kicker="Risk Scan" title="Active hotspots & verification" hint="Deterministic findings linked directly to what-if simulations." />
                <Link href="/optimization" className="shrink-0 font-mono text-[11px] font-semibold text-[#0F766E] hover:underline">Optimize →</Link>
              </div>
              <div className="mt-3 overflow-x-auto">
                <table className="w-full text-left text-[12px]">
                  <thead className="border-b border-slate-200 font-mono text-[10px] uppercase tracking-[0.08em] text-[#475569]">
                    <tr>
                      <th className="py-1.5 pr-2">Sev</th>
                      <th className="py-1.5 pr-2">Finding</th>
                      <th className="py-1.5 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {risks.map((r: any, i: number) => (
                      <tr key={i} className="align-top hover:bg-slate-50/70">
                        <td className="py-2 pr-2"><Badge tone={sevTone(r.severity)}>{r.severity}</Badge></td>
                        <td className="py-2 pr-2">
                          <p className="font-medium text-[#1E293B]">{cleanExecutiveText(r.detail)}</p>
                          {formatEvidence(r) && <p className="tnum mt-0.5 font-mono text-[10.5px] text-[#475569]">{formatEvidence(r)}</p>}
                        </td>
                        <td className="whitespace-nowrap py-2 text-right">
                          {r.verify?.target && can(role, "simulation.write") ? <VerifyLink sim={r.verify} /> : <span className="font-mono text-[10.5px] text-slate-400">—</span>}
                        </td>
                      </tr>
                    ))}
                    {!risks.length && (
                      <tr><td colSpan={3} className="py-4 text-[#475569]">No active risk hotspots detected.</td></tr>
                    )}
                  </tbody>
                </table>
              </div>
            </Card>
          </div>

          {/* Bottom row: Recommendations + Simulations + Audit table */}
          <div className="grid gap-3 xl:grid-cols-3">
            <Card className="p-4">
              <SectionTitle kicker="Decision Queue" title="Recommended actions" />
              <ul className="mt-3 divide-y divide-slate-100">
                  {recs.map((a: any, i: number) => (
                  <li key={i} className="py-2.5 text-[12px]">
                    <div className="flex items-start justify-between gap-2">
                      <p className="font-semibold text-[#1E293B]">{cleanExecutiveText(a.action)}</p>
                      {a.simulation?.target && can(role, "simulation.write") && <VerifyLink sim={a.simulation} />}
                    </div>
                    <p className="mt-0.5 text-[11.5px] text-[#475569]">{cleanExecutiveText(a.why)}</p>
                  </li>
                ))}
                {!recs.length && <li className="py-3 text-[12px] text-[#475569]">No actions required right now.</li>}
              </ul>
            </Card>

            <Card className="p-4">
              <div className="flex items-center justify-between">
                <SectionTitle kicker="Decision Lab" title="Recent simulations" />
                <Link href="/scenario-comparison" className="font-mono text-[11px] font-semibold text-[#0F766E] hover:underline">Compare →</Link>
              </div>
              <ul className="mt-3 divide-y divide-slate-100">
                {sims.slice(0, 5).map((s: any) => {
                  const fi = s.financial_impact;
                  const revHit = fi?.revenue_impact_usd;
                  return (
                    <li key={s.id} className="py-2 text-[12px]">
                      <div className="flex items-center gap-2">
                        <Badge tone={s.status === "done" ? "good" : "bad"}>{s.status === "done" ? "Completed" : humanize(s.status)}</Badge>
                        <span className="truncate font-semibold text-[#1E293B]">{s.scenario_name}</span>
                        <span className={`tnum ml-auto shrink-0 font-mono text-[11px] font-semibold ${Number(revHit || 0) < 0 ? "text-red-600" : Number(revHit || 0) > 0 ? "text-[#0F766E]" : "text-[#475569]"}`}>
                          {revHit != null && revHit !== 0 ? formatMoney(revHit, { signed: true }) : `${s.delta_fields ?? 0} impacts`}
                        </span>
                      </div>
                      <p className="mt-0.5 truncate text-[11px] text-[#475569]">
                        {formatChangeSummary(s.changes)} · {fi?.horizon_label || `${s.duration_days ?? 14}-day window`}
                      </p>
                    </li>
                  );
                })}
                {!sims.length && <li className="py-3 text-[12px] text-[#475569]">No simulations run yet.</li>}
              </ul>
            </Card>

            <Card className="p-4">
              <SectionTitle kicker="Governance" title="Recent activity" />
              <ul className="tnum mt-3 divide-y divide-slate-100 text-[11.5px]">
                {changes.slice(0, 6).map((a: any) => (
                  <li key={a.id} className="flex items-center gap-2 py-2">
                    <span className="shrink-0 font-mono text-[10.5px] text-slate-400">{String(a.timestamp).slice(11, 16)}</span>
                    <span className="shrink-0 font-semibold text-[#0F766E]">{formatAuditAction(a.action)}</span>
                    <span className="truncate text-[#475569]">{a.resource}</span>
                  </li>
                ))}
                {!changes.length && <li className="py-3 text-[12px] text-[#475569]">No workspace activity recorded yet.</li>}
              </ul>
            </Card>
          </div>
        </>
      )}
    </main>
  );
}
