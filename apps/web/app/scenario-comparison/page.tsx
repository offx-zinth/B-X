"use client";
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apiFetch, formatDate } from "../../lib/api";
import { formatMetricValue, formatMoney, metricLabel } from "../../lib/executive";
import { useAuth } from "../../lib/auth";
import { Badge, Card, EmptyState, ErrorNote, PageHeader, SectionTitle, Skeleton } from "../../components/ui";

const SERIES_COLORS = ["#0D9488", "#1E293B", "#D97706"];

export default function ScenarioComparisonPage() {
  const { session, loading } = useAuth();
  const [runs, setRuns] = useState<any[]>([]);
  const [scenarios, setScenarios] = useState<any[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (loading || !session) return;
    let dead = false;
    (async () => {
      try {
        const [rRes, sRes] = await Promise.all([
          apiFetch("/simulations/?limit=30"),
          apiFetch("/simulations/scenarios"),
        ]);
        if (!dead) {
          const rList = rRes.ok ? await rRes.json() : [];
          const sList = sRes.ok ? await sRes.json() : [];
          setRuns(Array.isArray(rList) ? rList : []);
          setScenarios(Array.isArray(sList) ? sList : []);
          setSelected((Array.isArray(rList) ? rList : []).slice(0, 3).map((x: any) => x.id));
          setLoaded(true);
        }
      } catch (e: any) {
        if (!dead) setErr(e?.message || "Failed to load scenarios");
      }
    })();
    return () => { dead = true; };
  }, [loading, session]);

  function toggle(id: string) {
    setSelected(prev =>
      prev.includes(id)
        ? prev.filter(x => x !== id)
        : prev.length >= 3
          ? [...prev.slice(1), id]
          : [...prev, id],
    );
  }

  const chosen = useMemo(() => runs.filter(r => selected.includes(r.id)), [runs, selected]);

  // Union of all metric keys across selected runs
  const metricKeys = useMemo(() => {
    const set = new Set<string>();
    for (const r of chosen) {
      const deltas = r.results?.deltas || r.results?.comparison?.metrics || {};
      Object.keys(deltas).forEach(k => set.add(k));
    }
    return Array.from(set).sort();
  }, [chosen]);

  const chartData = useMemo(() => {
    return metricKeys.slice(0, 8).map(metric => {
      const row: Record<string, any> = { metric: metricLabel(metric) };
      chosen.forEach((r, idx) => {
        const d = (r.results?.deltas || r.results?.comparison?.metrics || {})[metric];
        row[`run_${idx}`] = d?.percentage_change != null ? Number(Number(d.percentage_change).toFixed(1)) : 0;
      });
      return row;
    });
  }, [metricKeys, chosen]);

  return (
    <main className="mx-auto max-w-[1440px] space-y-5 px-6 py-5">
      <PageHeader
        kicker="Decide"
        title="Compare Simulation Runs"
        subtitle="Compare up to 3 deterministic simulation runs side by side against baseline without mutating live operations."
        actions={
          <Link href="/simulations" className="btn rounded-md bg-[#0F766E] px-3.5 py-1.5 text-[12.5px] font-semibold text-white hover:bg-[#115E59]">
            Run new simulation
          </Link>
        }
      />

      {err && <ErrorNote msg={err} />}

      {!loading && !session ? (
        <EmptyState
          title="Sign in to compare scenarios"
          body="Simulation runs and saved scenarios are isolated per organization."
          action={<Link href="/login" className="btn inline-block rounded-md bg-[#0F766E] px-4 py-2 text-[12.5px] font-semibold text-white">Sign in</Link>}
        />
      ) : !loaded ? (
        <Skeleton className="h-64" />
      ) : runs.length === 0 ? (
        <EmptyState
          title="No simulation runs yet"
          body="Run two or more scenarios in Simulations to compare their downstream impacts side by side."
          action={<Link href="/simulations" className="btn inline-block rounded-md bg-[#0F766E] px-4 py-2 text-[12.5px] font-semibold text-white">Open Simulations</Link>}
        />
      ) : (
        <div className="space-y-5">
          <Card className="p-5">
            <SectionTitle kicker="Select up to 3 runs" title={`Completed runs (${runs.length}) · Saved scenarios (${scenarios.length})`} />
            <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
              {runs.slice(0, 12).map(r => {
                const active = selected.includes(r.id);
                const idx = selected.indexOf(r.id);
                const rfi = r.financial_impact;
                const revHit = rfi?.revenue_impact_usd;
                return (
                  <button
                    key={r.id}
                    type="button"
                    onClick={() => toggle(r.id)}
                    className={`rounded-md border px-3 py-2 text-left text-[12px] transition-colors ${
                      active
                        ? "border-[#0D9488] bg-[#F0FDFA] text-[#115E59]"
                        : "border-slate-200 bg-[#F8F7F4] text-[#475569] hover:border-slate-300"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-semibold text-[#1E293B]">{r.scenario_name || "Scenario"}</span>
                      {active && (
                        <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ backgroundColor: SERIES_COLORS[idx % SERIES_COLORS.length] }} />
                      )}
                    </div>
                    <p className="tnum mt-1 flex items-center justify-between gap-2 text-[11px]">
                      <span className={Number(revHit || 0) < 0 ? "font-mono font-semibold text-red-600" : Number(revHit || 0) > 0 ? "font-mono font-semibold text-[#0F766E]" : ""}>
                        {revHit != null && revHit !== 0 ? formatMoney(revHit, { signed: true }) : `${r.delta_fields ?? 0} impacts`}
                      </span>
                      <span className="truncate">{rfi?.horizon_label || `${r.duration_days ?? 14}d · ${formatDate(r.created_at)}`}</span>
                    </p>
                  </button>
                );
              })}
            </div>
          </Card>

          {chosen.length > 0 && chartData.length > 0 && (
            <Card className="p-5">
              <SectionTitle kicker="Visual comparison" title="% Change vs Baseline across selected runs" hint="Negative percentages indicate contractions; positive indicate expansion or delay spikes." />
              <div className="mt-4 h-64 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={chartData} margin={{ top: 8, right: 16, left: -8, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                    <XAxis dataKey="metric" tick={{ fontSize: 10.5, fill: "#475569" }} />
                    <YAxis tick={{ fontSize: 11, fill: "#475569" }} unit="%" />
                    <Tooltip formatter={(val: any) => `${val}%`} contentStyle={{ fontSize: 12, borderRadius: 8, borderColor: "#CBD5E1" }} />
                    <Legend wrapperStyle={{ fontSize: 12 }} />
                    {chosen.map((r, idx) => (
                      <Bar
                        key={r.id}
                        dataKey={`run_${idx}`}
                        name={r.scenario_name || `Scenario ${idx + 1}`}
                        fill={SERIES_COLORS[idx % SERIES_COLORS.length]}
                        radius={[4, 4, 0, 0]}
                      />
                    ))}
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </Card>
          )}

          {chosen.length > 0 && (
            <Card className="overflow-hidden">
              <div className="border-b border-slate-200 px-5 py-3.5">
                <SectionTitle kicker="Aligned KPI matrix" title="Side-by-side metric comparison" hint="All numbers formatted cleanly against baseline." />
              </div>
              {metricKeys.length === 0 ? (
                <p className="px-5 py-6 text-[13px] text-[#475569]">None of the selected runs produced downstream metric changes.</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-[12.5px]">
                    <thead className="border-b border-slate-200 bg-[#F8F7F4] font-mono text-[10.5px] uppercase tracking-[0.08em] text-[#475569]">
                      <tr>
                        <th className="px-5 py-2.5">Metric</th>
                        <th className="px-3 py-2.5 text-right">Baseline</th>
                        {chosen.map((r, idx) => (
                          <th key={r.id} className="px-4 py-2.5 text-right">
                            <span className="inline-flex items-center gap-1.5">
                              <span className="h-2 w-2 rounded-full" style={{ backgroundColor: SERIES_COLORS[idx % SERIES_COLORS.length] }} />
                              {String(r.scenario_name || "Run").slice(0, 22)}
                            </span>
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="tnum divide-y divide-slate-100 font-mono text-[12px]">
                      {metricKeys.map(metric => {
                        const baseVal = chosen
                          .map(r => (r.results?.deltas || r.results?.comparison?.metrics || {})[metric]?.before)
                          .find(v => v !== undefined);
                        return (
                          <tr key={metric} className="hover:bg-[#F8F7F4]">
                            <td className="px-5 py-2.5 font-sans font-semibold text-[#1E293B]">{metricLabel(metric)}</td>
                            <td className="px-3 py-2.5 text-right text-[#475569]">{formatMetricValue(metric, baseVal)}</td>
                            {chosen.map(r => {
                              const d = (r.results?.deltas || r.results?.comparison?.metrics || {})[metric];
                              if (!d) return <td key={r.id} className="px-4 py-2.5 text-right text-slate-400">—</td>;
                              const pct = Number(d.percentage_change ?? 0);
                              return (
                                <td key={r.id} className="whitespace-nowrap px-4 py-2.5 text-right">
                                  <span className="mr-2 font-semibold text-[#1E293B]">{formatMetricValue(metric, d.after)}</span>
                                  <Badge tone={pct < 0 ? "bad" : pct > 0 ? "good" : "neutral"}>
                                    {pct > 0 ? "+" : ""}{pct.toFixed(1)}%
                                  </Badge>
                                </td>
                              );
                            })}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          )}
        </div>
      )}
    </main>
  );
}
