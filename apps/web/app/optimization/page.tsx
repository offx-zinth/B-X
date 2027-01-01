"use client";
import { useState } from "react";
import Link from "next/link";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apiFetch, emitShellRefresh, formatNum } from "../../lib/api";
import { cleanExecutiveText, formatChangeSummary, metricLabel } from "../../lib/executive";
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
  SuccessNote,
} from "../../components/ui";

export default function Optimization() {
  const { session } = useAuth();
  const role = session?.role || "Viewer";
  const [goal, setGoal] = useState("Reduce delivery delays and relieve supply bottlenecks while keeping cost increase below 5%.");
  const [out, setOut] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [notice, setNotice] = useState("");

  async function run() {
    if (!can(role, "simulation.write")) {
      setErr(`Role ${role} cannot run optimization scoring — Analyst or Admin required.`);
      return;
    }
    setBusy(true);
    setErr("");
    setNotice("");
    try {
      const r = await apiFetch("/ai/optimize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: goal }),
      });
      if (!r.ok) throw new Error((await r.text()).slice(0, 200));
      setOut(await r.json());
    } catch (e: any) {
      setErr(e?.message || "Optimization failed");
    } finally {
      setBusy(false);
    }
  }

  async function proposeWorkflow(o: any) {
    setErr("");
    setNotice("");
    const ch = o.changes?.[0];
    const r = await apiFetch("/operations/workflows", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: o.name,
        description: `${o.reasoning} (${o.expected_benefit}; ${o.expected_cost}).`,
        workflow_type: "operational_change",
        payload: ch ? { target: ch.target, value: ch.value } : {},
        expected_impact: `${o.expected_benefit} at ${o.expected_cost}`,
        submit: true,
      }),
    });
    if (!r.ok) {
      setErr((await r.text()).slice(0, 180));
      return;
    }
    emitShellRefresh();
    setNotice(`Workflow "${o.name}" submitted to Approvals for human review.`);
  }

  const options: any[] = out?.options || [];
  const chartData = options.map(o => ({
    name: o.changes?.[0]?.target ? metricLabel(o.changes[0].target) : cleanExecutiveText(o.name || "Option"),
    score: Number(o.score || 0),
    costPct: Number(o.cost_increase_pct || 0),
  }));

  return (
    <main className="mx-auto max-w-[1440px] space-y-5 px-6 py-5">
      <PageHeader
        kicker="Decide"
        title="Decision Optimization"
        subtitle="Discover high-leverage operational interventions scored deterministically against your live graph. Proposals require approval before execution."
      />

      <Card className="p-5">
        <label className="block font-mono text-[10.5px] font-semibold uppercase tracking-[0.1em] text-[#475569]">
          Optimization objective
        </label>
        <div className="mt-2 flex flex-wrap items-center gap-2.5">
          <input
            value={goal}
            onChange={e => setGoal(e.target.value)}
            aria-label="Optimization goal"
            className="min-w-[280px] flex-1 rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white"
          />
          <Btn onClick={run} disabled={busy || !can(role, "simulation.write")}>
            {busy ? "Evaluating candidates…" : "Evaluate interventions"}
          </Btn>
        </div>
      </Card>

      {err && <ErrorNote msg={err} />}
      {notice && <SuccessNote msg={notice} />}

      {!out && !busy && (
        <EmptyState
          title="No candidates evaluated yet"
          body="Enter a business objective above. B-X identifies controllable levers in your graph, simulates each option against baseline, and ranks trade-offs."
        />
      )}

      {out && options.length === 0 && (
        <EmptyState title="No controllable levers found" body={out.note || "Connect operational systems or upload metrics to evaluate optimization levers."} />
      )}

      {options.length > 0 && (
        <>
          <Card className="p-5">
            <SectionTitle kicker="Trade-off ranking" title="Impact score by candidate intervention" hint="Higher score indicates stronger simulated operational gain per % cost increase." />
            <div className="mt-4 h-56 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData} margin={{ top: 8, right: 16, left: -8, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                  <XAxis dataKey="name" tick={{ fontSize: 11, fill: "#475569" }} />
                  <YAxis tick={{ fontSize: 11, fill: "#475569" }} />
                  <Tooltip contentStyle={{ fontSize: 12, borderRadius: 8, borderColor: "#CBD5E1" }} />
                  <Bar dataKey="score" name="Impact / Cost Score" fill="#0D9488" radius={[4, 4, 0, 0]} barSize={36} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </Card>

          <div className="grid gap-3.5">
            {options.map((o: any, i: number) => {
              const ch0 = o.changes?.[0];
              const q = ch0?.target ? new URLSearchParams({ target: ch0.target, value: String(ch0.value), name: o.name }).toString() : "";
              return (
                <Card key={i} className="p-5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="grid h-6 w-6 place-items-center rounded bg-[#1E293B] font-mono text-[11px] font-bold text-white">{i + 1}</span>
                      <h3 className="font-display text-[15px] font-semibold text-[#1E293B]">{o.name}</h3>
                      {out.recommended?.name === o.name && <Badge tone="good">Recommended</Badge>}
                      <Badge tone={o.risk === "HIGH" ? "bad" : o.risk === "MEDIUM" ? "warn" : "neutral"}>Risk: {o.risk}</Badge>
                    </div>
                    <span className="tnum font-mono text-[12px] font-semibold text-[#0F766E]">
                      Score {formatNum(o.score)} · {Math.round((o.confidence || 0) * 100)}% confidence
                    </span>
                  </div>

                  <p className="mt-2 text-[13px] text-[#475569]">{cleanExecutiveText(o.reasoning)}</p>

                  <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3">
                    <div className="tnum flex flex-wrap gap-3 text-[12px]">
                      <span className="font-semibold text-[#0F766E]">{cleanExecutiveText(o.expected_benefit)}</span>
                      <span className="text-amber-700">{cleanExecutiveText(o.expected_cost)}</span>
                      <span className="text-[#475569]">
                        {formatChangeSummary(o.changes)}
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      {q && can(role, "simulation.write") && (
                        <Link href={`/simulations?${q}`} className="btn rounded-md border border-slate-200 bg-white px-3 py-1.5 text-[12px] font-semibold text-[#1E293B] hover:border-teal-300">
                          Verify in Simulations →
                        </Link>
                      )}
                      {can(role, "workflow.write") && (
                        <Btn onClick={() => proposeWorkflow(o)}>Propose workflow</Btn>
                      )}
                    </div>
                  </div>
                </Card>
              );
            })}
          </div>
        </>
      )}
    </main>
  );
}
