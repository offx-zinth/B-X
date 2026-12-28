"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { apiFetch, downloadFile, formatDate, humanize } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { can } from "../../lib/permissions";
import {
  Badge,
  Btn,
  Card,
  ErrorNote,
  MetricStrip,
  PageHeader,
  SectionTitle,
  Skeleton,
  SuccessNote,
} from "../../components/ui";

export default function Reports() {
  const { session, loading } = useAuth();
  const role = session?.role || "Viewer";
  const [r, setR] = useState<any>(null);
  const [history, setHistory] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState("");
  const [notice, setNotice] = useState("");

  async function load() {
    setBusy(true);
    setErr("");
    try {
      const [repRes, histRes] = await Promise.all([
        apiFetch("/reports/"),
        apiFetch("/reports/history"),
      ]);
      if (!repRes.ok) throw new Error("Failed to load live report");
      setR(await repRes.json());
      if (histRes.ok) {
        const hj = await histRes.json();
        setHistory(Array.isArray(hj) ? hj : hj.reports || []);
      }
    } catch (e: any) {
      setErr(e?.message || "Report load failed");
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (!loading && session) load();
  }, [loading, session]);

  async function saveSnapshot() {
    setSaving(true);
    setErr("");
    setNotice("");
    try {
      const res = await apiFetch("/reports/generate", { method: "POST" });
      if (!res.ok) throw new Error((await res.text()).slice(0, 180));
      const snap = await res.json();
      setNotice(`Report snapshot saved · v${snap.graph_version ?? 0} · sha ${String(snap.content_hash || "").slice(0, 10)}`);
      await load();
    } catch (e: any) {
      setErr(e?.message || "Snapshot failed");
    } finally {
      setSaving(false);
    }
  }

  async function exportCSV() {
    setErr("");
    try {
      await downloadFile("/reports/export.csv", `bx-nexus-report-v${r?.graph_version ?? 0}.csv`);
    } catch (e: any) {
      setErr(e?.message || "CSV export failed");
    }
  }

  const tone = (v: string) => (v === "HIGH" ? "bad" : v === "MEDIUM" ? "warn" : "good");
  const recs: any[] = r?.recommendation_details || r?.recommended_actions || [];

  return (
    <main className="mx-auto max-w-[1440px] space-y-5 px-6 py-5">
      <PageHeader
        kicker="Analyze"
        title="Executive Health Reports"
        subtitle="Evidence-backed operational risk, bottleneck, and recommendation reports stamped with graph version and SHA-256 hash."
        actions={
          <>
            <Btn variant="ghost" onClick={load} disabled={busy}>{busy ? "Refreshing…" : "Refresh"}</Btn>
            <Btn variant="ghost" onClick={exportCSV} disabled={!r}>Export CSV</Btn>
            <Btn onClick={saveSnapshot} disabled={saving || !can(role, "report.write")}>
              {saving ? "Saving…" : "Save snapshot"}
            </Btn>
          </>
        }
      />

      {err && <ErrorNote msg={err} />}
      {notice && <SuccessNote msg={notice} />}

      {busy && !r ? (
        <div className="space-y-4">
          <Skeleton className="h-24" />
          <Skeleton className="h-64" />
        </div>
      ) : r && (
        <>
          <MetricStrip
            items={[
              {
                label: `Operational risk (${r.operational_risk_score ?? 0}/100)`,
                value: r.operational_risk || "—",
                sub: humanize(r.business_health),
              },
              {
                label: "Bottleneck risk",
                value: r.bottleneck_risk || "—",
                sub: `${r.top_bottlenecks?.length ?? 0} scored bottlenecks`,
              },
              {
                label: "Model confidence",
                value: `${Math.round((r.model_confidence || 0) * 100)}%`,
                sub: `confirmed ${r.confidence_breakdown?.by_level?.CONFIRMED || 0} · stale ${r.confidence_breakdown?.stale_nodes ?? 0}`,
              },
              {
                label: "Graph snapshot",
                value: `v${r.graph_version ?? 0}`,
                sub: r.content_hash ? `sha ${String(r.content_hash).slice(0, 10)}` : "live",
              },
            ]}
          />

          <Card className="border-l-4 border-l-[#0D9488] px-5 py-3.5">
            <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#0F766E]">Executive summary</p>
            <p className="mt-1 text-[13px] leading-relaxed text-[#1E293B]">{r.executive_summary}</p>
          </Card>

          <div className="grid gap-5 lg:grid-cols-2">
            <Card className="p-5">
              <SectionTitle kicker="Constraints" title="Top bottlenecks" hint="Ranked by fan-out, downstream blast radius, binding formulas, and utilization." />
              <div className="mt-3.5 space-y-2">
                {(r.top_bottlenecks || []).map((b: any, i: number) => (
                  <div key={i} className="flex items-center gap-3 rounded-md border border-slate-200 bg-[#F8F7F4] px-3.5 py-2.5">
                    <span className="grid h-5 w-5 shrink-0 place-items-center rounded bg-[#1E293B] font-mono text-[10px] font-bold text-white">{i + 1}</span>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-[13px] font-semibold text-[#1E293B]">
                        {b.node?.name} <span className="font-normal text-[#475569]">· {b.node?.type}</span>
                      </p>
                      <p className="text-[11.5px] text-[#475569]">{b.reason}</p>
                    </div>
                    <span className="tnum shrink-0 font-mono text-[11px] font-semibold text-[#0F766E]">score {b.score}</span>
                  </div>
                ))}
                {!(r.top_bottlenecks || []).length && <p className="text-[12.5px] text-[#475569]">No bottlenecks detected.</p>}
              </div>

              <div className="mt-5 border-t border-slate-200 pt-4">
                <SectionTitle kicker="Findings" title="Risks with evidence" />
                <ul className="mt-2.5 space-y-2 text-[12.5px]">
                  {(r.operational_risks || r.risks || []).map((x: any, i: number) => (
                    <li key={i} className="flex items-start gap-2">
                      <Badge tone={tone(x.severity)}>{x.severity}</Badge>
                      <span className="text-[#1E293B]">{x.detail}</span>
                    </li>
                  ))}
                </ul>
              </div>
            </Card>

            <Card className="p-5">
              <SectionTitle kicker="Actions" title="Verifiable recommendations" hint="Each action links directly to a simulation you can run before approving execution." />
              <div className="mt-3.5 space-y-2.5">
                {recs.map((rec: any, i: number) => {
                  const action = typeof rec === "string" ? rec : rec.action;
                  const why = typeof rec === "string" ? "" : rec.why;
                  const sim = typeof rec === "string" ? null : rec.simulation;
                  const q = sim?.target ? new URLSearchParams({ target: sim.target, value: String(typeof sim.value === "number" ? sim.value : 0), name: action }).toString() : "";
                  return (
                    <div key={i} className="rounded-md border border-slate-200 bg-[#F8F7F4] p-3.5">
                      <p className="text-[13px] font-semibold text-[#1E293B]">
                        <span className="text-[#0F766E]">→ </span>{action}
                      </p>
                      {why && <p className="mt-1 text-[12px] text-[#475569]">{why}</p>}
                      {sim?.target && (
                        <div className="mt-2 flex items-center justify-between font-mono text-[11px]">
                          <span className="text-[#475569]">verify: {sim.target} = {String(sim.value)}</span>
                          {can(role, "simulation.write") && q && (
                            <Link href={`/simulations?${q}`} className="font-sans font-semibold text-[#0F766E] hover:underline">
                              Simulate →
                            </Link>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
                {!recs.length && <p className="text-[12.5px] text-[#475569]">No structural actions required right now.</p>}
              </div>
            </Card>
          </div>

          <Card className="overflow-hidden">
            <div className="border-b border-slate-200 px-5 py-3.5">
              <SectionTitle kicker="Audit archive" title={`Saved report snapshots (${history.length})`} />
            </div>
            {history.length === 0 ? (
              <p className="px-5 py-6 text-[12.5px] text-[#475569]">No snapshots saved yet. Click Save snapshot to archive the current report.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-[12.5px]">
                  <thead className="border-b border-slate-200 bg-[#F8F7F4] font-mono text-[10.5px] uppercase tracking-[0.08em] text-[#475569]">
                    <tr>
                      <th className="px-5 py-2.5">Graph Version</th>
                      <th className="px-3 py-2.5">Health</th>
                      <th className="px-3 py-2.5">Risk</th>
                      <th className="px-3 py-2.5">Generated</th>
                      <th className="px-5 py-2.5 text-right">SHA-256</th>
                    </tr>
                  </thead>
                  <tbody className="tnum divide-y divide-slate-100">
                    {history.slice(0, 12).map((h: any) => (
                      <tr key={h.id} className="hover:bg-[#F8F7F4]">
                        <td className="px-5 py-2.5 font-mono font-semibold text-[#1E293B]">v{h.graph_version ?? 0}</td>
                        <td className="px-3 py-2.5"><Badge tone={h.business_health === "OPERATIONAL" ? "good" : "warn"}>{humanize(h.business_health || "recorded")}</Badge></td>
                        <td className="px-3 py-2.5"><Badge tone={tone(h.operational_risk || "LOW")}>{h.operational_risk || "—"}</Badge></td>
                        <td className="px-3 py-2.5 font-mono text-[11.5px] text-[#475569]">{formatDate(h.generated_at || h.created_at)}</td>
                        <td className="px-5 py-2.5 text-right font-mono text-[11.5px] text-[#0F766E]">{h.content_hash ? String(h.content_hash).slice(0, 12) : "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      )}
    </main>
  );
}
