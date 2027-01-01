"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { apiFetch, downloadFile, formatDate, formatNum, humanize } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { can } from "../../lib/permissions";
import {
  Badge,
  Btn,
  Card,
  EmptyState,
  ErrorNote,
  PageHeader,
  SectionTitle,
  Skeleton,
  SuccessNote,
} from "../../components/ui";
import LedgerProofDrawer, { LedgerProofKind } from "../../components/LedgerProofDrawer";

const RISK_COLORS: Record<string, string> = {
  HIGH: "#DC2626",
  MEDIUM: "#D97706",
  LOW: "#0D9488",
};

export default function AnalyticsPage() {
  const { session, loading } = useAuth();
  const role = session?.role || "Viewer";

  // Interactive BI filters
  const [days, setDays] = useState<number>(30);
  const [sysFilter, setSysFilter] = useState<string>("all");
  const [typeFilter, setTypeFilter] = useState<string>("all");
  const [trendMetric, setTrendMetric] = useState<"revenue" | "unpaid_ar" | "gross_margin" | "inventory_units">("revenue");
  const [proofKind, setProofKind] = useState<LedgerProofKind>(null);

  // Custom chart builder state
  const [groupBy, setGroupBy] = useState<"type" | "source_system" | "status" | "industry">("type");
  const [metricKey, setMetricKey] = useState<string>("count");
  const [aggFn, setAggFn] = useState<"sum" | "avg" | "count" | "max">("sum");
  const [customSeries, setCustomSeries] = useState<any[]>([]);
  const [drillBucket, setDrillBucket] = useState<any>(null);

  const [summary, setSummary] = useState<any>(null);
  const [dash, setDash] = useState<any>(null);
  const [history, setHistory] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");

  const loadSummary = useCallback(async () => {
    setErr("");
    try {
      const qs = new URLSearchParams({
        days: String(days),
        system: sysFilter,
        entity_type: typeFilter,
      }).toString();
      const [sRes, dRes, hRes] = await Promise.all([
        apiFetch(`/analytics/summary?${qs}`),
        apiFetch("/dashboard/"),
        apiFetch("/reports/history"),
      ]);
      if (sRes.ok) setSummary(await sRes.json());
      if (dRes.ok) setDash(await dRes.json());
      if (hRes.ok) {
        const hj = await hRes.json();
        setHistory(Array.isArray(hj) ? hj : hj.reports || []);
      }
    } catch (e: any) {
      setErr(e?.message || "Failed to load analytics");
    }
  }, [days, sysFilter, typeFilter]);

  const runCustomQuery = useCallback(async () => {
    try {
      const r = await apiFetch("/analytics/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          group_by: groupBy,
          metric: metricKey,
          agg: aggFn,
          system: sysFilter,
          entity_type: typeFilter,
        }),
      });
      if (r.ok) {
        const j = await r.json();
        setCustomSeries(j.series || []);
        setDrillBucket(null);
      }
    } catch {
      /* ignore */
    }
  }, [groupBy, metricKey, aggFn, sysFilter, typeFilter]);

  useEffect(() => {
    if (!loading && session) {
      loadSummary();
    }
  }, [loading, session, loadSummary]);

  useEffect(() => {
    if (!loading && session) {
      runCustomQuery();
    }
  }, [loading, session, runCustomQuery]);

  async function generateSnapshot() {
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const r = await apiFetch("/reports/generate", { method: "POST" });
      if (!r.ok) throw new Error((await r.text()).slice(0, 180) || "Snapshot failed");
      const j = await r.json();
      setMsg(`Executive snapshot archived (${formatDate(j.generated_at || new Date().toISOString())}).`);
      await loadSummary();
    } catch (e: any) {
      setErr(e?.message || "Snapshot failed");
    } finally {
      setBusy(false);
    }
  }

  async function exportCsv() {
    setErr("");
    try {
      await downloadFile("/reports/export.csv", "bx-nexus-analytics.csv");
    } catch (e: any) {
      setErr(e?.message || "CSV export failed");
    }
  }

  const kpis = summary?.kpis || {};
  const deltas = summary?.period_deltas_pct || {};
  const timeSeries: any[] = summary?.time_series || [];
  const risks: any[] = dash?.risk_hotspots || [];
  const riskData = useMemo(() => {
    const map: Record<string, number> = { HIGH: 0, MEDIUM: 0, LOW: 0 };
    for (const r of risks) {
      const sev = String(r?.severity || "LOW").toUpperCase();
      map[sev] = (map[sev] || 0) + 1;
    }
    return Object.entries(map)
      .filter(([, v]) => v > 0)
      .map(([name, value]) => ({ name, value }));
  }, [risks]);

  const inputCls = "rounded-md border border-slate-300 bg-[#F8F7F4] px-2.5 py-1.5 text-[12px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white";

  return (
    <main className="mx-auto max-w-[1440px] space-y-5 px-6 py-5">
      <PageHeader
        kicker="Analyze"
        title="Business Intelligence & Explorer"
        subtitle="Filtered time-series KPIs, interactive custom chart builder, entity drill-down, and versioned snapshots."
        actions={
          <>
            <Btn variant="ghost" onClick={exportCsv} disabled={!session}>Export CSV</Btn>
            <Btn onClick={generateSnapshot} disabled={busy || !session || !can(role, "report.write")}>
              {busy ? "Saving…" : "Save snapshot"}
            </Btn>
          </>
        }
      />

      {err && <ErrorNote msg={err} />}
      {msg && <SuccessNote msg={msg} />}

      {!loading && !session ? (
        <EmptyState
          title="Sign in to view analytics"
          body="Analytics are scoped to your organization's operating graph."
          action={<Link href="/login" className="btn inline-block rounded-md bg-[#0F766E] px-4 py-2 text-[12.5px] font-semibold text-white">Sign in</Link>}
        />
      ) : !summary ? (
        <div className="grid gap-4">
          <Skeleton className="h-24" />
          <Skeleton className="h-72" />
        </div>
      ) : (
        <>
          {/* Interactive BI Filter Ribbon */}
          <Card className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.12em] text-[#475569]">Window</span>
              {[7, 30, 90].map(d => (
                <button
                  key={d}
                  type="button"
                  onClick={() => setDays(d)}
                  className={`rounded px-2.5 py-1 font-mono text-[11.5px] font-semibold transition-colors ${
                    days === d ? "bg-[#1E293B] text-white" : "bg-slate-100 text-[#475569] hover:bg-slate-200"
                  }`}
                >
                  {d}d
                </button>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-2.5">
              <label className="flex items-center gap-1.5 text-[12px] text-[#475569]">
                System
                <select value={sysFilter} onChange={e => setSysFilter(e.target.value)} className={inputCls}>
                  <option value="all">All connected systems</option>
                  {(summary.available_systems || []).map((s: string) => (
                    <option key={s} value={s}>{humanize(s)}</option>
                  ))}
                </select>
              </label>
              <label className="flex items-center gap-1.5 text-[12px] text-[#475569]">
                Entity
                <select value={typeFilter} onChange={e => setTypeFilter(e.target.value)} className={inputCls}>
                  <option value="all">All entity types</option>
                  {(summary.available_types || []).map((t: string) => (
                    <option key={t} value={t}>{t}</option>
                  ))}
                </select>
              </label>
              {(sysFilter !== "all" || typeFilter !== "all") && (
                <Btn variant="ghost" onClick={() => { setSysFilter("all"); setTypeFilter("all"); }}>Reset</Btn>
              )}
            </div>
          </Card>

          {/* Reconciled Financial & Stock Cover KPIs (identical to Dashboard — click any card for line-item proof) */}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <button
              type="button"
              onClick={() => setProofKind("revenue")}
              className="rounded-lg border border-slate-200 bg-white p-4 text-left shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition-colors hover:border-[#0D9488]"
            >
              <div className="flex items-center justify-between">
                <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Booked Revenue</span>
                <span className="font-mono text-[10px] font-semibold text-[#0F766E]">Proof →</span>
              </div>
              <p className="tnum mt-1.5 font-display text-[24px] font-semibold leading-none text-[#1E293B]">
                ${Number(kpis.total_revenue || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}
              </p>
              <p className="tnum mt-1.5 font-mono text-[11px] text-[#0F766E]">
                ${Number(kpis.paid_revenue || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })} collected · {kpis.active_orders ?? 0} invoices
              </p>
            </button>
            <button
              type="button"
              onClick={() => setProofKind("unpaid_ar")}
              className="rounded-lg border border-slate-200 bg-white p-4 text-left shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition-colors hover:border-[#0D9488]"
            >
              <div className="flex items-center justify-between">
                <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Open / Unpaid AR</span>
                <span className="font-mono text-[10px] font-semibold text-[#0F766E]">Proof →</span>
              </div>
              <p className={`tnum mt-1.5 font-display text-[24px] font-semibold leading-none ${Number(kpis.unpaid_ar || 0) > 0 ? "text-amber-700" : "text-[#1E293B]"}`}>
                ${Number(kpis.unpaid_ar || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}
              </p>
              <p className="tnum mt-1.5 font-mono text-[11px] text-[#475569]">
                {kpis.unpaid_accounts ?? 0} account{kpis.unpaid_accounts === 1 ? "" : "s"}
                {Number(kpis.overdue_ar || 0) > 0 ? ` · $${Number(kpis.overdue_ar).toLocaleString(undefined, { maximumFractionDigits: 0 })} overdue` : ""}
              </p>
            </button>
            <button
              type="button"
              onClick={() => setProofKind("margin")}
              className="rounded-lg border border-slate-200 bg-white p-4 text-left shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition-colors hover:border-[#0D9488]"
            >
              <div className="flex items-center justify-between">
                <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Gross Margin</span>
                <span className="font-mono text-[10px] font-semibold text-[#0F766E]">Proof →</span>
              </div>
              <p className="tnum mt-1.5 font-display text-[24px] font-semibold leading-none text-[#1E293B]">
                ${Number(kpis.gross_margin || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}
              </p>
              <p className="tnum mt-1.5 font-mono text-[11px] text-[#0F766E]">
                {kpis.margin_pct ?? 0}% · Cost ${Number(kpis.total_cost || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}
              </p>
            </button>
            <button
              type="button"
              onClick={() => setProofKind("stock_cover")}
              className="rounded-lg border border-slate-200 bg-white p-4 text-left shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition-colors hover:border-[#0D9488]"
            >
              <div className="flex items-center justify-between">
                <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Stock Cover</span>
                <span className="font-mono text-[10px] font-semibold text-[#0F766E]">Proof →</span>
              </div>
              <p className="tnum mt-1.5 font-display text-[24px] font-semibold leading-none text-[#1E293B]">
                {kpis.min_stock_cover_days != null ? `${kpis.min_stock_cover_days}d min` : `${formatNum(kpis.inventory_units || 0, 0)}u`}
              </p>
              <p className="tnum mt-1.5 font-mono text-[11px] text-[#475569]">
                {kpis.avg_stock_cover_days != null ? `Avg ${kpis.avg_stock_cover_days}d · ` : ""}{kpis.low_stock_items ?? 0} low buffer
              </p>
            </button>
          </div>
          <LedgerProofDrawer kind={proofKind} ledger={summary.ledger} onClose={() => setProofKind(null)} />

          {/* Time-Series Trend Chart + Risk Posture */}
          <div className="grid gap-5 lg:grid-cols-[1.6fr_1fr]">
            <Card className="p-5">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <SectionTitle
                  kicker="Time Series"
                  title="Historical KPI observations"
                  hint="Recorded automatically across connector syncs and ingestion runs."
                />
                <div className="flex gap-1">
                  {([
                    ["revenue", "Revenue"],
                    ["unpaid_ar", "Unpaid AR"],
                    ["gross_margin", "Margin"],
                    ["inventory_units", "Inventory"],
                  ] as const).map(([k, lbl]) => (
                    <button
                      key={k}
                      type="button"
                      onClick={() => setTrendMetric(k)}
                      className={`rounded px-2 py-1 font-mono text-[10.5px] font-semibold ${
                        trendMetric === k ? "bg-[#0F766E] text-white" : "bg-slate-100 text-[#475569] hover:bg-slate-200"
                      }`}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
              </div>
              <div className="mt-4 h-64 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={timeSeries} margin={{ top: 8, right: 16, left: 0, bottom: 4 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                    <XAxis dataKey="date" tick={{ fontSize: 11, fill: "#475569" }} />
                    <YAxis tick={{ fontSize: 11, fill: "#475569" }} />
                    <Tooltip contentStyle={{ fontSize: 12, borderRadius: 8, borderColor: "#CBD5E1" }} />
                    <Area
                      type="monotone"
                      dataKey={trendMetric}
                      stroke="#0D9488"
                      fill="#CCFBF1"
                      strokeWidth={2}
                      isAnimationActive={false}
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            </Card>

            <Card className="p-5">
              <SectionTitle kicker="Risk posture" title="Findings by severity" hint="Deterministic operational risk distribution." />
              {riskData.length === 0 ? (
                <p className="mt-6 text-[12.5px] text-[#475569]">No risk findings recorded.</p>
              ) : (
                <div className="mt-3 flex flex-col items-center">
                  <div className="h-48 w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <PieChart>
                        <Pie
                          data={riskData}
                          dataKey="value"
                          nameKey="name"
                          innerRadius={48}
                          outerRadius={76}
                          paddingAngle={3}
                          isAnimationActive={false}
                        >
                          {riskData.map(entry => (
                            <Cell key={entry.name} fill={RISK_COLORS[entry.name] || "#475569"} />
                          ))}
                        </Pie>
                        <Tooltip contentStyle={{ fontSize: 12, borderRadius: 8, borderColor: "#CBD5E1" }} />
                      </PieChart>
                    </ResponsiveContainer>
                  </div>
                  <div className="mt-2 flex flex-wrap justify-center gap-3">
                    {riskData.map(r => (
                      <div key={r.name} className="flex items-center gap-1.5 font-mono text-[11.5px] text-[#1E293B]">
                        <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: RISK_COLORS[r.name] || "#475569" }} />
                        <span>{r.name}: <b>{r.value}</b></span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </Card>
          </div>

          {/* Interactive Custom Chart Builder + Click Drill-Down */}
          <Card className="p-5">
            <div className="flex flex-wrap items-end justify-between gap-3 border-b border-slate-200 pb-4">
              <SectionTitle
                kicker="Custom Chart Builder"
                title="Slice & drill down into operating entities"
                hint="Pick any dimension, metric, and aggregation — click any bar to inspect underlying graph records."
              />
              <div className="flex flex-wrap items-center gap-2">
                <label className="text-[11.5px] font-semibold text-[#475569]">
                  Group by
                  <select value={groupBy} onChange={e => setGroupBy(e.target.value as any)} className={`ml-1.5 ${inputCls}`}>
                    <option value="type">Entity Type</option>
                    <option value="source_system">Connected System</option>
                    <option value="status">Status / Stage</option>
                    <option value="industry">Industry / Category</option>
                  </select>
                </label>
                <label className="text-[11.5px] font-semibold text-[#475569]">
                  Metric
                  <select value={metricKey} onChange={e => setMetricKey(e.target.value)} className={`ml-1.5 ${inputCls}`}>
                    <option value="count">Record Count</option>
                    <option value="revenue">Revenue / Amount</option>
                    <option value="balance">Unpaid Balance</option>
                    <option value="stock_units">Inventory Stock</option>
                    <option value="lead_time_days">Lead Time (days)</option>
                    <option value="annual_revenue">Annual Revenue</option>
                  </select>
                </label>
                <label className="text-[11.5px] font-semibold text-[#475569]">
                  Agg
                  <select value={aggFn} onChange={e => setAggFn(e.target.value as any)} className={`ml-1.5 ${inputCls}`}>
                    <option value="sum">SUM</option>
                    <option value="avg">AVG</option>
                    <option value="count">COUNT</option>
                    <option value="max">MAX</option>
                  </select>
                </label>
              </div>
            </div>

            {customSeries.length === 0 ? (
              <p className="py-8 text-center text-[12.5px] text-[#475569]">No matching numeric observations for this slice. Try Record Count or adjust filters.</p>
            ) : (
              <div className="mt-4 grid gap-5 lg:grid-cols-[1.45fr_1fr]">
                <div className="h-72 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={customSeries} layout="vertical" margin={{ top: 4, right: 20, left: 16, bottom: 4 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" horizontal={false} />
                      <XAxis type="number" tick={{ fontSize: 11, fill: "#475569" }} />
                      <YAxis type="category" dataKey="label" width={104} interval={0} tick={{ fontSize: 11, fill: "#1E293B" }} />
                      <Tooltip contentStyle={{ fontSize: 12, borderRadius: 8, borderColor: "#CBD5E1" }} />
                      <Bar
                        dataKey="value"
                        name={`${aggFn.toUpperCase()}(${metricKey})`}
                        fill="#0D9488"
                        radius={[0, 4, 4, 0]}
                        barSize={18}
                        isAnimationActive={false}
                        onClick={(data: any) => setDrillBucket(data?.payload || data)}
                        className="cursor-pointer"
                      />
                    </BarChart>
                  </ResponsiveContainer>
                </div>

                <div className="rounded-lg border border-slate-200 bg-[#F8F7F4] p-3.5">
                  <div className="flex items-center justify-between">
                    <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#0F766E]">
                      {drillBucket ? `Drill-down · ${drillBucket.label}` : "Click a bar to drill down"}
                    </p>
                    {drillBucket && (
                      <Badge tone="good">{drillBucket.count} records</Badge>
                    )}
                  </div>
                  <div className="mt-2.5 max-h-56 divide-y divide-slate-200/80 overflow-y-auto">
                    {(drillBucket?.entities || customSeries[0]?.entities || []).map((ent: any) => (
                      <Link
                        key={ent.id}
                        href={`/workspace?node=${encodeURIComponent(ent.id)}`}
                        className="flex items-center justify-between gap-2 py-2 text-[12px] hover:text-[#0F766E]"
                      >
                        <div className="min-w-0">
                          <p className="truncate font-semibold text-[#1E293B]">{ent.name}</p>
                          <p className="font-mono text-[10px] text-[#475569]">
                            {ent.type} · {(ent.systems || []).join(", ")}
                          </p>
                        </div>
                        <span className="tnum shrink-0 font-mono text-[11.5px] font-semibold text-[#0F766E]">
                          {formatNum(ent.value)}
                        </span>
                      </Link>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </Card>

          {/* Reconciled Receivables & Stock Cover Proof Tables + Snapshot History */}
          <div className="grid gap-5 lg:grid-cols-3">
            <Card className="p-5">
              <div className="flex items-start justify-between gap-2">
                <SectionTitle kicker="Receivables" title="Unpaid AR by account" hint="Reconciled across open invoices & ledgers." />
                <button type="button" onClick={() => setProofKind("unpaid_ar")} className="shrink-0 font-mono text-[11px] font-semibold text-[#0F766E] hover:underline">
                  Line items →
                </button>
              </div>
              <div className="mt-3 divide-y divide-slate-100">
                {(summary.top_unpaid_ar || []).length === 0 ? (
                  <p className="py-5 text-[12.5px] text-[#475569]">No unpaid receivables in this filter.</p>
                ) : (
                  (summary.top_unpaid_ar || []).map((c: any) => (
                    <Link
                      key={c.id || c.name}
                      href={c.id ? `/workspace?node=${encodeURIComponent(c.id)}` : "/workspace"}
                      className="flex items-center justify-between gap-2 py-2.5 text-[12.5px] hover:bg-slate-50"
                    >
                      <div className="min-w-0">
                        <p className="truncate font-semibold text-[#1E293B]">{c.name}</p>
                        <p className="font-mono text-[10.5px] text-[#475569]">
                          {c.invoice_count || 1} open · {(c.systems || []).join(" · ")}
                        </p>
                      </div>
                      <div className="shrink-0 text-right">
                        <span className="tnum block font-mono font-semibold text-amber-700">${formatNum(c.balance)}</span>
                        {c.overdue > 0 && <span className="font-mono text-[10px] text-red-600">${formatNum(c.overdue)} overdue</span>}
                      </div>
                    </Link>
                  ))
                )}
              </div>
            </Card>

            <Card className="p-5">
              <div className="flex items-start justify-between gap-2">
                <SectionTitle kicker="Stock Cover" title="Lowest buffer items" hint="Critical & low-cover materials and SKUs." />
                <button type="button" onClick={() => setProofKind("stock_cover")} className="shrink-0 font-mono text-[11px] font-semibold text-[#0F766E] hover:underline">
                  All stock →
                </button>
              </div>
              <div className="mt-3 divide-y divide-slate-100">
                {(summary.ledger?.stock_cover?.line_items || []).slice(0, 6).map((s: any) => (
                  <Link
                    key={s.node_id}
                    href={`/workspace?node=${encodeURIComponent(s.node_id)}`}
                    className="flex items-center justify-between gap-2 py-2.5 text-[12.5px] hover:bg-slate-50"
                  >
                    <div className="min-w-0">
                      <p className="truncate font-semibold text-[#1E293B]">{s.name}</p>
                      <p className="font-mono text-[10.5px] text-[#475569]">
                        {s.type} · {formatNum(s.stock_units, 0)} units
                      </p>
                    </div>
                    <Badge tone={s.status === "critical" ? "bad" : s.status === "low" ? "warn" : "good"}>
                      {s.days_of_cover != null ? `${s.days_of_cover}d` : s.status}
                    </Badge>
                  </Link>
                ))}
              </div>
            </Card>

            <Card className="p-5">
              <div className="flex items-start justify-between gap-2">
                <SectionTitle kicker="Archive" title="Saved report snapshots" hint="Verified historical checkpoints of workspace health." />
                <Link href="/reports" className="shrink-0 text-[12px] font-semibold text-[#0F766E] hover:underline">
                  Reports →
                </Link>
              </div>
              <div className="mt-3 max-h-56 divide-y divide-slate-100 overflow-y-auto">
                {history.length === 0 ? (
                  <p className="py-5 text-[12.5px] text-[#475569]">No saved snapshots yet. Click Save snapshot above.</p>
                ) : (
                  history.slice(0, 8).map((h: any) => (
                    <div key={h.id} className="flex items-center justify-between gap-2 py-2.5 text-[12.5px]">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-[#1E293B]">{formatDate(h.generated_at || h.created_at)}</span>
                          {h.business_health && <Badge tone={h.business_health === "OPERATIONAL" ? "good" : "warn"}>{humanize(h.business_health)}</Badge>}
                        </div>
                        <p className="mt-0.5 text-[11px] text-[#475569]">
                          Risk: {humanize(h.operational_risk || "Low")}
                        </p>
                      </div>
                      <span className="shrink-0 text-[11px] font-semibold text-[#0F766E]" title={h.content_hash ? `Digest ${h.content_hash}` : ""}>
                        Verified
                      </span>
                    </div>
                  ))
                )}
              </div>
            </Card>
          </div>
        </>
      )}
    </main>
  );
}
