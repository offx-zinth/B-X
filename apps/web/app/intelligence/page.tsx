"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apiFetch, formatNum } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import CopilotPanel from "../../components/CopilotPanel";
import { Badge, Btn, Card, EmptyState, ErrorNote, PageHeader, SectionTitle } from "../../components/ui";

export default function IntelligencePage() {
  const { session, loading } = useAuth();
  const [queryText, setQueryText] = useState("");
  const [hits, setHits] = useState<any[]>([]);
  const [searched, setSearched] = useState(false);
  const [models, setModels] = useState<any[]>([]);
  const [propsList, setPropsList] = useState<any[]>([]);
  const [fcModel, setFcModel] = useState("moving_average");
  const [fcTarget, setFcTarget] = useState("");
  const [fcSeries, setFcSeries] = useState<{ day: string; value: number }[]>([]);
  const [fcBusy, setFcBusy] = useState(false);
  const [searching, setSearching] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (loading || !session) return;
    Promise.all([
      apiFetch("/ai/forecast-models").then(r => (r.ok ? r.json() : null)),
      apiFetch("/simulations/properties").then(r => (r.ok ? r.json() : [])),
    ])
      .then(([mj, pj]) => {
        const ms = Array.isArray(mj) ? mj : mj?.models || [];
        setModels(ms);
        if (ms[0]?.name || ms[0]?.id || typeof ms[0] === "string") {
          setFcModel(typeof ms[0] === "string" ? ms[0] : (ms[0].name || ms[0].id));
        }
        if (Array.isArray(pj) && pj.length) {
          setPropsList(pj);
          setFcTarget(pj[0].target);
        }
      })
      .catch(() => null);
  }, [loading, session]);

  async function runSearch() {
    if (!queryText.trim()) return;
    setSearching(true);
    setSearched(true);
    setErr("");
    try {
      const r = await apiFetch(`/ai/search/semantic?q=${encodeURIComponent(queryText.trim())}&k=8`);
      if (!r.ok) throw new Error(`Semantic search failed (${r.status})`);
      const j = await r.json();
      setHits(Array.isArray(j) ? j : j.hits || j.results || []);
    } catch (e: any) {
      setErr(e?.message || "Search failed");
    } finally {
      setSearching(false);
    }
  }

  async function runForecast() {
    if (!fcTarget) return;
    setFcBusy(true);
    setErr("");
    try {
      const r = await apiFetch("/ai/tools/forecast", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ args: { model: fcModel, target: fcTarget, horizon: 14 } }),
      });
      if (!r.ok) throw new Error("Forecast failed");
      const j = await r.json();
      const arr: number[] = Array.isArray(j?.forecast) ? j.forecast : Array.isArray(j?.predictions) ? j.predictions : [];
      setFcSeries(arr.map((v, i) => ({ day: `D+${i + 1}`, value: Number(Number(v).toFixed(2)) })));
    } catch (e: any) {
      setErr(e?.message || "Forecast failed");
    } finally {
      setFcBusy(false);
    }
  }

  return (
    <main className="mx-auto max-w-[1440px] space-y-5 px-6 py-5">
      <PageHeader
        kicker="Understand"
        title="Intelligence"
        subtitle="Investigate operational drivers with live AI tool-calling, search across connected entities, and preview metric forecasts."
        actions={
          <Link href="/workspace" className="btn rounded-md border border-slate-200 bg-white px-3 py-1.5 text-[12.5px] font-semibold text-[#1E293B] hover:border-teal-300">
            Open Business Graph →
          </Link>
        }
      />

      {err && <ErrorNote msg={err} />}

      {!loading && !session ? (
        <EmptyState
          title="Sign in to use B-X Intelligence"
          body="The AI business analyst runs against your organization's authorized operating graph and deterministic tools."
          action={<Link href="/login" className="btn inline-block rounded-md bg-[#0F766E] px-4 py-2 text-[12.5px] font-semibold text-white">Sign in</Link>}
        />
      ) : (
        <div className="grid gap-5 lg:grid-cols-[1.35fr_1fr]">
          <Card className="flex h-[640px] flex-col overflow-hidden">
            <CopilotPanel />
          </Card>

          <div className="space-y-5">
            <Card className="p-5">
              <SectionTitle kicker="Discovery" title="Semantic entity search" hint="Find entities and operational drivers across all connected systems." />
              <div className="mt-3 flex gap-2">
                <input
                  value={queryText}
                  onChange={e => setQueryText(e.target.value)}
                  onKeyDown={e => e.key === "Enter" && runSearch()}
                  placeholder="e.g. supplier, inventory, titanium, invoice"
                  className="flex-1 rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-1.5 text-[13px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white"
                />
                <Btn onClick={runSearch} disabled={searching || !queryText.trim()}>{searching ? "Searching…" : "Search"}</Btn>
              </div>
              <div className="mt-3 max-h-60 space-y-1.5 overflow-y-auto">
                {hits.length === 0 ? (
                  <p className="text-[12px] text-[#475569]">
                    {searched ? "No entities matched that query." : "Enter a keyword or business concept to locate matching objects."}
                  </p>
                ) : (
                  hits.map((h: any, idx: number) => (
                    <Link
                      key={h.id || idx}
                      href={`/workspace?node=${encodeURIComponent(h.id || "")}`}
                      className="flex items-center justify-between gap-2 rounded-md border border-slate-200 bg-[#F8F7F4] px-3 py-2 transition-colors hover:border-teal-300 hover:bg-[#F0FDFA]"
                    >
                      <div className="min-w-0">
                        <p className="truncate text-[13px] font-semibold text-[#1E293B]">{h.name || h.id}</p>
                        <p className="font-mono text-[10.5px] text-[#475569]">{h.type || "Entity"}</p>
                      </div>
                      {h.score != null && <Badge tone="good"><span className="tnum font-mono">{Number(h.score).toFixed(2)}</span></Badge>}
                    </Link>
                  ))
                )}
              </div>
            </Card>

            <Card className="p-5">
              <SectionTitle kicker="Forecasting" title="Baseline metric forecast" hint="Generate a 14-day baseline projection to feed into What-If Simulations." />
              <div className="mt-3 grid gap-2 sm:grid-cols-2">
                <select
                  value={fcTarget}
                  onChange={e => setFcTarget(e.target.value)}
                  className="rounded-md border border-slate-300 bg-[#F8F7F4] px-2.5 py-1.5 font-mono text-[12px] text-[#1E293B]"
                >
                  {propsList.length === 0 && <option value="">No live metrics</option>}
                  {propsList.map(p => (
                    <option key={p.target} value={p.target}>{p.target} ({formatNum(p.current_value)})</option>
                  ))}
                </select>
                <div className="flex gap-1.5">
                  <select
                    value={fcModel}
                    onChange={e => setFcModel(e.target.value)}
                    className="min-w-0 flex-1 rounded-md border border-slate-300 bg-[#F8F7F4] px-2.5 py-1.5 font-mono text-[12px] text-[#1E293B]"
                  >
                    {models.length === 0 && <option value="moving_average">moving_average</option>}
                    {models.map((m: any, i: number) => {
                      const val = typeof m === "string" ? m : (m.name || m.id);
                      return <option key={val || i} value={val}>{val}</option>;
                    })}
                  </select>
                  <Btn onClick={runForecast} disabled={fcBusy || !fcTarget}>{fcBusy ? "…" : "Plot"}</Btn>
                </div>
              </div>
              {fcSeries.length > 0 ? (
                <div className="mt-3 h-44 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={fcSeries} margin={{ top: 8, right: 8, left: -12, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                      <XAxis dataKey="day" tick={{ fontSize: 10, fill: "#475569" }} />
                      <YAxis tick={{ fontSize: 10, fill: "#475569" }} />
                      <Tooltip contentStyle={{ fontSize: 12, borderRadius: 8, borderColor: "#CBD5E1" }} />
                      <Area type="monotone" dataKey="value" stroke="#0D9488" fill="#CCFBF1" strokeWidth={2} />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              ) : (
                <p className="mt-3 text-[12px] text-[#475569]">Select any live metric and click Plot to visualize its 14-day baseline forecast.</p>
              )}
            </Card>
          </div>
        </div>
      )}
    </main>
  );
}
