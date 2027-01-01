"use client";
import { Suspense, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { Play, Plus, Trash } from "@phosphor-icons/react";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apiFetch, emitShellRefresh, formatDate, formatNum } from "../../lib/api";
import {
  addCalendarDaysLabel,
  formatChangeSummary,
  formatMetricValue,
  formatMoney,
  metricLabel,
} from "../../lib/executive";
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

type Tpl = { name: string; changes: any[]; why?: string };
type PropSpec = { target: string; type: string; property: string; current_value: number; sample_nodes: string[] };
type ChangeRow = { target: string; value: string };

function SimsInner() {
  const qp = useSearchParams();
  const { session, loading } = useAuth();
  const role = session?.role || "Viewer";
  const [name, setName] = useState("Supplier Disruption Scenario");
  const [changes, setChanges] = useState<ChangeRow[]>([{ target: "Supplier.capacity", value: "0" }]);
  const [days, setDays] = useState("14");
  const [out, setOut] = useState<any>(null);
  const [chartMetric, setChartMetric] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [notice, setNotice] = useState("");
  const [templates, setTemplates] = useState<Tpl[]>([]);
  const [propsList, setPropsList] = useState<PropSpec[]>([]);
  const [history, setHistory] = useState<any[]>([]);

  useEffect(() => {
    const t = qp.get("target");
    const v = qp.get("value");
    const n = qp.get("name");
    if (t) setChanges([{ target: t, value: v ?? "0" }]);
    if (n) setName(n);
  }, [qp]);

  async function refreshLists() {
    const [tRes, pRes, hRes] = await Promise.all([
      apiFetch("/simulations/templates/full"),
      apiFetch("/simulations/properties"),
      apiFetch("/simulations/?limit=15"),
    ]);
    if (tRes.ok) {
      const tj = await tRes.json();
      setTemplates(Array.isArray(tj) ? tj : []);
    }
    if (pRes.ok) {
      const pj = await pRes.json();
      if (Array.isArray(pj)) {
        setPropsList(pj);
        if (!qp.get("target") && pj.length > 0) {
          setChanges(prev =>
            prev.length === 1 && prev[0].target === "Supplier.capacity" && !pj.some(x => x.target === "Supplier.capacity")
              ? [{ target: pj[0].target, value: String(Math.round(pj[0].current_value * 0.5)) }]
              : prev,
          );
        }
      }
    }
    if (hRes.ok) {
      const hj = await hRes.json();
      setHistory(Array.isArray(hj) ? hj : []);
    }
  }

  useEffect(() => {
    if (!loading && session) refreshLists().catch(() => null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading, session]);

  async function run(overrideChanges?: any[], label?: string) {
    if (!can(role, "simulation.write")) {
      setErr(`Role ${role} cannot run simulations — Analyst or Admin required.`);
      return;
    }
    setBusy(true);
    setErr("");
    setNotice("");
    try {
      const chList = overrideChanges || changes.filter(c => c.target.includes(".")).map(c => ({ target: c.target, value: Number(c.value) }));
      const body = { name: label || name, changes: chList, duration_days: Number(days) || 14 };
      const res = await apiFetch("/simulations/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error((await res.text()).slice(0, 220));
      const data = await res.json();
      setOut(data);
      const dkeys = Object.keys(data?.result?.deltas || {});
      setChartMetric(dkeys.find(k => !chList.some((c: any) => c.target === k)) || dkeys[0] || "");
      refreshLists().catch(() => null);
    } catch (e: any) {
      setErr(e?.message || "Simulation failed");
    } finally {
      setBusy(false);
    }
  }

  async function inspectHistoricalRun(runItem: any) {
    setErr("");
    const res = await apiFetch(`/simulations/${encodeURIComponent(runItem.id)}`);
    if (!res.ok) return;
    const full = await res.json();
    setOut({
      scenario: { name: runItem.scenario_name, base_graph_version: runItem.base_graph_version },
      run: full,
      result: {
        deltas: full.results?.deltas || {},
        comparison: full.results?.comparison || {},
        timeline: [],
        baseline_timeline: [],
      },
    });
  }

  async function proposeMitigationWorkflow() {
    if (!out?.scenario) return;
    setErr("");
    setNotice("");
    const deltas = out?.result?.deltas || {};
    const topStr = Object.entries(deltas)
      .slice(0, 3)
      .map(([k, v]: any) => `${metricLabel(k)} ${v.percentage_change > 0 ? "+" : ""}${v.percentage_change}%`)
      .join(", ");
    const res = await apiFetch("/operations/workflows", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: `Mitigate: ${out.scenario.name}`,
        description: `Proposed mitigation workflow following ${days}-day simulation (${topStr || "scenario shock"}).`,
        workflow_type: "operational_change",
        linked_scenario_id: out.scenario.id,
        expected_impact: topStr || "Risk mitigation",
        submit: true,
      }),
    });
    if (!res.ok) {
      setErr((await res.text()).slice(0, 180));
      return;
    }
    emitShellRefresh();
    setNotice("Mitigation workflow submitted to Approvals queue.");
  }

  const deltas = out?.result?.deltas ? Object.entries(out.result.deltas) : [];
  const comp = out?.result?.comparison || {};
  const fi = out?.result?.financial_impact || comp?.financial_impact || null;
  const chartData = useMemo(() => {
    const tl: any[] = out?.result?.timeline || [];
    const btl: any[] = out?.result?.baseline_timeline || [];
    if (!chartMetric || !tl.length) return [];
    return tl.map((row, idx) => ({
      day: row.date_label || addCalendarDaysLabel(fi?.start_date, row._day ?? idx),
      baseline: Number((btl[idx]?.[chartMetric] ?? out?.result?.baseline?.[chartMetric] ?? 0).toFixed?.(2) ?? 0),
      scenario: Number((row[chartMetric] ?? 0).toFixed?.(2) ?? 0),
    }));
  }, [out, chartMetric, fi]);

  const inputCls = "w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-2.5 py-1.5 text-[12.5px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white";

  return (
    <main className="mx-auto max-w-[1440px] space-y-5 px-6 py-5">
      <PageHeader
        kicker="Decide"
        title="Business Scenario Simulator"
        subtitle="Test operational disruptions and pricing or capacity shifts safely before acting. Shows projected dollar impact and exact impact dates."
        actions={
          <Link href="/scenario-comparison" className="btn rounded-md border border-slate-200 bg-white px-3 py-1.5 text-[12.5px] font-semibold text-[#1E293B] hover:border-teal-300">
            Compare runs →
          </Link>
        }
      />

      {!can(role, "simulation.write") && (
        <p className="rounded-md border border-amber-200 bg-amber-50 px-3.5 py-2 text-[12.5px] text-amber-800">
          Viewing in read-only mode ({role}). Running new simulations requires Analyst or Admin privileges.
        </p>
      )}
      {err && <ErrorNote msg={err} />}
      {notice && <SuccessNote msg={notice} />}

      <div className="grid gap-5 lg:grid-cols-[380px_minmax(0,1fr)]">
        <div className="space-y-5">
          <Card className="p-5">
            <SectionTitle kicker="Scenario builder" title="Configure what-if assumptions" hint="Select any live business driver from your connected systems." />
            <div className="mt-3.5 space-y-3">
              <label className="block text-[11.5px] font-semibold text-[#1E293B]">
                Scenario name
                <input value={name} onChange={e => setName(e.target.value)} className={`${inputCls} mt-1`} disabled={!can(role, "simulation.write")} />
              </label>

              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-[11.5px] font-semibold text-[#1E293B]">Business drivers to adjust</span>
                  {can(role, "simulation.write") && (
                    <button
                      type="button"
                      onClick={() => setChanges(c => [...c, { target: propsList[0]?.target || "Supplier.capacity", value: "0" }])}
                      className="inline-flex items-center gap-1 font-mono text-[10.5px] font-semibold text-[#0F766E] hover:underline"
                    >
                      <Plus size={11} weight="bold" /> Add driver
                    </button>
                  )}
                </div>
                {changes.map((ch, idx) => (
                  <div key={idx} className="grid grid-cols-[1fr_82px_auto] items-center gap-1.5">
                    {propsList.length > 0 ? (
                      <select
                        value={ch.target}
                        onChange={e => setChanges(arr => arr.map((x, i) => (i === idx ? { ...x, target: e.target.value } : x)))}
                        disabled={!can(role, "simulation.write")}
                        className={`${inputCls} text-[12px]`}
                      >
                        {!propsList.some(p => p.target === ch.target) && <option value={ch.target}>{metricLabel(ch.target)}</option>}
                        {propsList.map(p => (
                          <option key={p.target} value={p.target}>
                            {metricLabel(p.target)} (now {formatMetricValue(p.target, p.current_value)})
                          </option>
                        ))}
                      </select>
                    ) : (
                      <input
                        value={ch.target}
                        onChange={e => setChanges(arr => arr.map((x, i) => (i === idx ? { ...x, target: e.target.value } : x)))}
                        placeholder="Supplier supply capacity"
                        className={`${inputCls} text-[12px]`}
                        disabled={!can(role, "simulation.write")}
                      />
                    )}
                    <input
                      value={ch.value}
                      onChange={e => setChanges(arr => arr.map((x, i) => (i === idx ? { ...x, value: e.target.value } : x)))}
                      placeholder="0"
                      className={`${inputCls} tnum font-mono text-[11.5px]`}
                      disabled={!can(role, "simulation.write")}
                    />
                    {changes.length > 1 && (
                      <button type="button" onClick={() => setChanges(arr => arr.filter((_, i) => i !== idx))} className="p-1 text-slate-400 hover:text-red-600">
                        <Trash size={13} />
                      </button>
                    )}
                  </div>
                ))}
              </div>

              <label className="block text-[11.5px] font-semibold text-[#1E293B]">
                Forecast window (days)
                <input value={days} onChange={e => setDays(e.target.value)} type="number" min={1} max={365} className={`${inputCls} tnum mt-1 font-mono`} disabled={!can(role, "simulation.write")} />
              </label>

              <Btn onClick={() => run()} disabled={busy || !can(role, "simulation.write")} className="w-full py-2">
                <Play size={13} weight="fill" /> {busy ? "Simulating…" : "Run scenario forecast"}
              </Btn>
            </div>

            <div className="mt-5 border-t border-slate-200 pt-4">
              <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Quick stress tests</p>
              <div className="mt-2 space-y-1.5">
                {templates.map(t => (
                  <button
                    key={t.name}
                    type="button"
                    onClick={() => run(t.changes, t.name)}
                    disabled={!can(role, "simulation.write") || busy}
                    className="w-full rounded-md border border-slate-200 bg-[#F8F7F4] px-3 py-2 text-left text-[12px] transition-colors hover:border-teal-300 hover:bg-[#F0FDFA] disabled:opacity-40"
                  >
                    <span className="font-semibold text-[#1E293B]">{t.name}</span>
                    {t.changes?.[0] && (
                      <span className="mt-0.5 block text-[11px] text-[#475569]">
                        {formatChangeSummary(t.changes)}
                      </span>
                    )}
                  </button>
                ))}
                {templates.length === 0 && (
                  <p className="text-[12px] text-[#475569]">Pick any live business driver above to run a forecast.</p>
                )}
              </div>
            </div>
          </Card>

          <Card className="p-5">
            <SectionTitle kicker="History" title="Recent scenarios" hint="Select any saved forecast to review its dollar and timeline impact." />
            <div className="mt-3 max-h-72 space-y-1.5 overflow-y-auto">
              {history.map((h: any) => {
                const hfi = h.financial_impact;
                const hRev = hfi?.revenue_impact_usd;
                return (
                  <button
                    key={h.id}
                    type="button"
                    onClick={() => inspectHistoricalRun(h)}
                    className="w-full rounded-md border border-slate-200 bg-[#F8F7F4] px-3 py-2 text-left text-[12px] hover:border-teal-300"
                  >
                    <div className="flex items-center gap-2">
                      <Badge tone={h.status === "done" ? "good" : "bad"}>{h.status === "done" ? "Done" : h.status}</Badge>
                      <span className="truncate font-semibold text-[#1E293B]">{h.scenario_name || "Scenario"}</span>
                      <span className={`tnum ml-auto shrink-0 font-mono text-[11px] font-semibold ${Number(hRev || 0) < 0 ? "text-red-600" : Number(hRev || 0) > 0 ? "text-[#0F766E]" : "text-[#475569]"}`}>
                        {hRev != null && hRev !== 0 ? formatMoney(hRev, { signed: true }) : `${h.delta_fields ?? 0} impacts`}
                      </span>
                    </div>
                    <p className="mt-1 flex justify-between text-[11px] text-[#475569]">
                      <span className="truncate">{formatChangeSummary(h.changes)}</span>
                      <span className="ml-2 shrink-0">{hfi?.horizon_label || formatDate(h.created_at)}</span>
                    </p>
                  </button>
                );
              })}
              {history.length === 0 && <p className="text-[12px] text-[#475569]">No scenario runs recorded yet.</p>}
            </div>
          </Card>
        </div>

        <section className="min-w-0 space-y-5">
          {busy && <div className="space-y-3"><Skeleton className="h-56" /><Skeleton className="h-56" /></div>}
          {!busy && !out && (
            <EmptyState
              title="Ready to simulate"
              body="Pick a workspace template or configure variable overrides on the left, then click Run to observe day-by-day downstream impact."
            />
          )}

          {!busy && out && (
            <>
              {/* Executive Dollar Impact & Calendar Dates Summary Strip */}
              {fi && (
                <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                  <Card className="p-4">
                    <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Projected Revenue Impact</p>
                    <p className={`tnum mt-1.5 font-display text-[22px] font-semibold leading-none ${Number(fi.revenue_impact_usd || 0) < 0 ? "text-red-600" : Number(fi.revenue_impact_usd || 0) > 0 ? "text-[#0F766E]" : "text-[#1E293B]"}`}>
                      {formatMoney(fi.revenue_impact_usd, { signed: true })}
                    </p>
                    <p className="tnum mt-1 text-[11px] text-[#475569]">
                      {formatMoney(fi.daily_revenue_impact_usd, { signed: true })}/day over {fi.horizon_days} days
                    </p>
                  </Card>
                  <Card className="p-4">
                    <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Projected Margin Impact</p>
                    <p className={`tnum mt-1.5 font-display text-[22px] font-semibold leading-none ${Number(fi.margin_impact_usd || 0) < 0 ? "text-red-600" : Number(fi.margin_impact_usd || 0) > 0 ? "text-[#0F766E]" : "text-[#1E293B]"}`}>
                      {formatMoney(fi.margin_impact_usd, { signed: true })}
                    </p>
                    <p className="mt-1 text-[11px] text-[#475569]">
                      {fi.baseline_margin_pct ? `At ${fi.baseline_margin_pct}% baseline margin` : "Estimated net profit shift"}
                    </p>
                  </Card>
                  <Card className="p-4">
                    <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Forecast Window</p>
                    <p className="tnum mt-1.5 font-display text-[20px] font-semibold leading-none text-[#1E293B]">
                      {fi.horizon_label || `${comp.horizon_days ?? days} days`}
                    </p>
                    <p className="mt-1 text-[11px] text-[#475569]">
                      {fi.first_impact_label ? `First impact: ${fi.first_impact_label}` : `${comp.horizon_days ?? days}-day projection`}
                    </p>
                  </Card>
                  <Card className="p-4">
                    <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">
                      {fi.stockout_label ? "Projected Stockout Date" : "Peak Impact Date"}
                    </p>
                    <p className={`tnum mt-1.5 font-display text-[20px] font-semibold leading-none ${fi.stockout_label ? "text-red-600" : "text-[#1E293B]"}`}>
                      {fi.stockout_label || fi.peak_impact_label || "No disruption"}
                    </p>
                    <p className="mt-1 truncate text-[11px] text-[#475569]" title={fi.basis}>
                      {fi.stockout_label ? "Inventory depleted to 0" : `${deltas.length} impacted ${deltas.length === 1 ? "metric" : "metrics"}`}
                    </p>
                  </Card>
                </div>
              )}

              <Card className="overflow-hidden">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-5 py-3.5">
                  <div className="flex items-center gap-2">
                    <h2 className="font-display text-[15px] font-semibold text-[#1E293B]">{out.scenario?.name || "Scenario Result"}</h2>
                    <Badge tone={out.run?.status === "failed" ? "bad" : "good"}>{out.run?.status === "failed" ? "Failed" : "Completed"}</Badge>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="tnum text-[11.5px] text-[#475569]">
                      {fi?.horizon_label || `${comp.horizon_days ?? days}-day forecast`} · {deltas.length} affected {deltas.length === 1 ? "metric" : "metrics"}
                    </span>
                    {can(role, "workflow.write") && (
                      <Btn variant="ghost" onClick={proposeMitigationWorkflow}>Propose mitigation</Btn>
                    )}
                  </div>
                </div>

                {chartData.length > 0 && (
                  <div className="border-b border-slate-200 bg-[#F8F7F4]/60 p-5">
                    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                      <p className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.1em] text-[#0F766E]">
                        Baseline vs Scenario Forecast ({fi?.horizon_label || `${comp.horizon_days ?? days} days`})
                      </p>
                      <select
                        value={chartMetric}
                        onChange={e => setChartMetric(e.target.value)}
                        className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-[12px] font-medium text-[#1E293B]"
                      >
                        {deltas.map(([k]) => <option key={k} value={k}>{metricLabel(k)}</option>)}
                      </select>
                    </div>
                    <div className="h-56 w-full">
                      <ResponsiveContainer width="100%" height="100%">
                        <LineChart data={chartData} margin={{ top: 6, right: 16, left: 0, bottom: 4 }}>
                          <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                          <XAxis dataKey="day" tick={{ fontSize: 11, fill: "#475569" }} />
                          <YAxis tick={{ fontSize: 11, fill: "#475569" }} />
                          <Tooltip
                            formatter={(val: any) => formatMetricValue(chartMetric, val)}
                            contentStyle={{ fontSize: 12, borderRadius: 8, borderColor: "#CBD5E1" }}
                          />
                          <Legend wrapperStyle={{ fontSize: 12 }} />
                          <Line type="monotone" dataKey="baseline" name="Current Baseline" stroke="#64748B" strokeWidth={2} strokeDasharray="5 5" dot={false} />
                          <Line type="monotone" dataKey="scenario" name="Simulated Scenario" stroke="#0D9488" strokeWidth={2.5} dot={{ r: 2.5 }} />
                        </LineChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                )}

                {deltas.length === 0 ? (
                  <p className="px-5 py-6 text-[13px] text-[#475569]">No downstream metrics changed under these assumptions.</p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-[12.5px]">
                      <thead className="border-b border-slate-200 bg-[#F8F7F4] font-mono text-[10.5px] uppercase tracking-[0.08em] text-[#475569]">
                        <tr>
                          <th className="px-5 py-2.5">Business Metric</th>
                          <th className="px-3 py-2.5 text-right">Current Baseline</th>
                          <th className="px-3 py-2.5 text-right">Projected</th>
                          <th className="px-3 py-2.5 text-right">Net Change</th>
                          <th className="px-5 py-2.5 text-right">% Shift</th>
                        </tr>
                      </thead>
                      <tbody className="tnum divide-y divide-slate-100 text-[12.5px]">
                        {deltas.map(([k, v]: any) => {
                          const pct = Number(v.percentage_change ?? 0);
                          return (
                            <tr key={k} className="hover:bg-[#F8F7F4]">
                              <td className="px-5 py-2.5 font-semibold text-[#1E293B]">{metricLabel(k)}</td>
                              <td className="px-3 py-2.5 text-right font-mono text-[12px] text-[#475569]">{formatMetricValue(k, v.before)}</td>
                              <td className="px-3 py-2.5 text-right font-mono text-[12px] font-semibold text-[#1E293B]">{formatMetricValue(k, v.after)}</td>
                              <td className={`px-3 py-2.5 text-right font-mono text-[12px] ${(v.absolute_change ?? 0) < 0 ? "text-red-600" : "text-[#0F766E]"}`}>
                                {formatMetricValue(k, v.absolute_change, true)}
                              </td>
                              <td className="px-5 py-2.5 text-right">
                                <Badge tone={pct < 0 ? "bad" : pct > 0 ? "good" : "neutral"}>
                                  {pct > 0 ? "+" : ""}{pct.toFixed(1)}%
                                </Badge>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </Card>

              {comp.time_to_impact_days && Object.keys(comp.time_to_impact_days).length > 0 && (
                <Card className="p-5">
                  <SectionTitle kicker="Impact timeline" title="When each area is hit" hint="First calendar date each operational metric diverges from baseline and peak shift." />
                  <div className="mt-3 grid gap-2 sm:grid-cols-2">
                    {Object.entries(comp.time_to_impact_days).slice(0, 10).map(([k, day]: any) => {
                      const dtLabel = comp.impact_dates?.[k]?.date_label || addCalendarDaysLabel(fi?.start_date, Number(day || 0));
                      return (
                        <div key={k} className="flex items-center justify-between rounded-md border border-slate-200 bg-[#F8F7F4] px-3 py-2 text-[12px]">
                          <span className="truncate font-semibold text-[#1E293B]">{metricLabel(k)}</span>
                          <span className="tnum ml-2 shrink-0 font-mono text-[11.5px] text-[#0F766E]">
                            {dtLabel} · peak {formatMetricValue(k, (comp.maximum_impact || {})[k])}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                </Card>
              )}
            </>
          )}
        </section>
      </div>
    </main>
  );
}

export default function Sims() {
  return (
    <Suspense fallback={<main className="mx-auto max-w-[1440px] px-6 py-5"><Skeleton className="h-64" /></main>}>
      <SimsInner />
    </Suspense>
  );
}
