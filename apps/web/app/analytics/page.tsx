"use client";
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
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
import { apiFetch, downloadFile, formatDate, humanize } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { can } from "../../lib/permissions";
import {
  Badge,
  Btn,
  Card,
  EmptyState,
  ErrorNote,
  MetricStrip,
  PageHeader,
  SectionTitle,
  Skeleton,
  SuccessNote,
} from "../../components/ui";

const RISK_COLORS: Record<string, string> = {
  HIGH: "#DC2626",
  MEDIUM: "#D97706",
  LOW: "#0D9488",
};

export default function AnalyticsPage() {
  const { session, loading } = useAuth();
  const role = session?.role || "Viewer";
  const [dash, setDash] = useState<any>(null);
  const [report, setReport] = useState<any>(null);
  const [nodes, setNodes] = useState<any[]>([]);
  const [lineage, setLineage] = useState<any>(null);
  const [history, setHistory] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");

  async function load() {
    setErr("");
    try {
      const [dRes, rRes, hRes, nRes, lRes] = await Promise.all([
        apiFetch("/dashboard/"),
        apiFetch("/reports/"),
        apiFetch("/reports/history"),
        apiFetch("/graph/nodes?limit=500"),
        apiFetch("/integrations/lineage"),
      ]);
      if (dRes.ok) setDash(await dRes.json());
      if (rRes.ok) setReport(await rRes.json());
      if (nRes.ok) setNodes(await nRes.json());
      if (lRes.ok) setLineage(await lRes.json());
      if (hRes.ok) {
        const hj = await hRes.json();
        setHistory(Array.isArray(hj) ? hj : hj.reports || []);
      }
    } catch (e: any) {
      setErr(e?.message || "Failed to load analytics");
    }
  }

  useEffect(() => {
    if (!loading && session) load();
  }, [loading, session]);

  async function generateSnapshot() {
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const r = await apiFetch("/reports/generate", { method: "POST" });
      if (!r.ok) throw new Error((await r.text()).slice(0, 180) || "Snapshot failed");
      const j = await r.json();
      setMsg(`Snapshot saved · v${j.graph_version ?? "?"} · sha ${String(j.content_hash || "").slice(0, 10)}`);
      await load();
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

  const typeData = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const n of nodes) {
      const t = String(n?.type || "Unknown");
      counts[t] = (counts[t] || 0) + 1;
    }
    return Object.entries(counts)
      .map(([name, count]) => ({ name, count }))
      .sort((a, b) => b.count - a.count)
      .slice(0, 12);
  }, [nodes]);

  const risks: any[] = dash?.risk_hotspots || report?.risks || [];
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

  const systemData = useMemo(() => {
    const sys: any[] = lineage?.systems || [];
    return sys
      .map(s => ({
        name: String(s.name || s.provider_key || "System").slice(0, 18),
        entities: Number(s.nodes || 0),
      }))
      .sort((a, b) => b.entities - a.entities)
      .slice(0, 8);
  }, [lineage]);

  const conf = dash?.confidence_breakdown || report?.confidence_breakdown || null;
  const bottleneckCount = (dash?.current_bottlenecks || report?.top_bottlenecks || []).length;

  return (
    <main className="mx-auto max-w-[1440px] space-y-5 px-6 py-5">
      <PageHeader
        kicker="Analyze"
        title="Analytics"
        subtitle="Entity distribution, risk composition, cross-system coverage, and version-stamped analytical snapshots."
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
      ) : !dash && !report ? (
        <div className="grid gap-4">
          <Skeleton className="h-24" />
          <Skeleton className="h-72" />
        </div>
      ) : (
        <>
          <MetricStrip
            items={[
              {
                label: "Graph version",
                value: `v${report?.graph_version ?? dash?.data_freshness?.graph_version ?? 0}`,
                sub: report?.content_hash ? `sha ${String(report.content_hash).slice(0, 10)}` : "live state",
              },
              {
                label: "Entities & Links",
                value: String(dash?.business_state?.nodes ?? nodes.length),
                sub: `${dash?.business_state?.edges ?? 0} relationships · ${lineage?.cross_system_bridges ?? 0} bridges`,
              },
              {
                label: "Connected systems",
                value: String(lineage?.connected_systems ?? dash?.data_freshness?.connected_systems ?? 0),
                sub: `${dash?.data_freshness?.file_sources ?? 0} file uploads`,
              },
              {
                label: "Active risks",
                value: String(risks.length),
                sub: `${bottleneckCount} bottlenecks · ${Math.round((dash?.model_confidence || 0) * 100)}% conf`,
              },
            ]}
          />

          <div className="grid gap-5 lg:grid-cols-[1.5fr_1fr]">
            <Card className="p-5">
              <SectionTitle kicker="Composition" title="Entities by object type" hint="Active object inventory across your unified business graph." />
              {typeData.length === 0 ? (
                <p className="mt-6 text-[12.5px] text-[#475569]">No entities loaded yet. Connect systems in Data Sources.</p>
              ) : (
                <div className="mt-4 h-80 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={typeData} layout="vertical" margin={{ top: 4, right: 20, left: 16, bottom: 4 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" horizontal={false} />
                      <XAxis type="number" tick={{ fontSize: 11, fill: "#475569" }} allowDecimals={false} />
                      <YAxis type="category" dataKey="name" width={92} interval={0} tick={{ fontSize: 11, fill: "#1E293B" }} />
                      <Tooltip contentStyle={{ fontSize: 12, borderRadius: 8, borderColor: "#CBD5E1" }} />
                      <Bar dataKey="count" name="Objects" fill="#0D9488" radius={[0, 4, 4, 0]} barSize={16} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </Card>

            <Card className="p-5">
              <SectionTitle kicker="Risk posture" title="Findings by severity" hint="Deterministic operational risk distribution." />
              {riskData.length === 0 ? (
                <p className="mt-6 text-[12.5px] text-[#475569]">No risk findings recorded.</p>
              ) : (
                <div className="mt-3 flex flex-col items-center">
                  <div className="h-52 w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <PieChart>
                        <Pie data={riskData} dataKey="value" nameKey="name" innerRadius={52} outerRadius={80} paddingAngle={3}>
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

          <div className="grid gap-5 lg:grid-cols-[1.35fr_1fr]">
            <Card className="p-5">
              <SectionTitle kicker="Cross-system coverage" title="Entities by connected system" hint="How your operating graph unifies records across ERP, CRM, billing, and commerce." />
              {systemData.length === 0 ? (
                <p className="mt-6 text-[12.5px] text-[#475569]">No external systems connected yet.</p>
              ) : (
                <div className="mt-4 h-60 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={systemData} margin={{ top: 8, right: 16, left: -10, bottom: 8 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                      <XAxis dataKey="name" tick={{ fontSize: 10.5, fill: "#475569" }} />
                      <YAxis tick={{ fontSize: 11, fill: "#475569" }} allowDecimals={false} />
                      <Tooltip contentStyle={{ fontSize: 12, borderRadius: 8, borderColor: "#CBD5E1" }} />
                      <Bar dataKey="entities" name="Linked objects" fill="#1E293B" radius={[4, 4, 0, 0]} barSize={32} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </Card>

            <Card className="p-5">
              <div className="flex items-start justify-between gap-2">
                <SectionTitle kicker="Integrity" title="Snapshot history" hint="Version-stamped reports with SHA-256 fingerprint." />
                <Link href="/reports" className="text-[12px] font-semibold text-[#0F766E] hover:underline">
                  Full reports →
                </Link>
              </div>
              {conf && (
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {conf.by_level &&
                    Object.entries(conf.by_level).map(([lvl, cnt]) => (
                      <Badge key={lvl} tone="good">
                        {humanize(lvl)}: <span className="tnum font-mono">{String(cnt)}</span>
                      </Badge>
                    ))}
                  <Badge tone={Number(conf.stale_nodes || 0) > 0 ? "warn" : "neutral"}>
                    Stale: <span className="tnum font-mono">{String(conf.stale_nodes ?? 0)}</span>
                  </Badge>
                </div>
              )}
              <div className="mt-3 max-h-56 divide-y divide-slate-100 overflow-y-auto">
                {history.length === 0 ? (
                  <p className="py-5 text-[12.5px] text-[#475569]">No saved snapshots yet. Click Save snapshot above.</p>
                ) : (
                  history.slice(0, 10).map((h: any) => (
                    <div key={h.id} className="flex items-center justify-between gap-2 py-2.5 text-[12.5px]">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="font-mono font-semibold text-[#1E293B]">v{h.graph_version ?? 0}</span>
                          {h.business_health && <Badge tone={h.business_health === "OPERATIONAL" ? "good" : "warn"}>{humanize(h.business_health)}</Badge>}
                        </div>
                        <p className="mt-0.5 font-mono text-[10.5px] text-[#475569]">{formatDate(h.generated_at || h.created_at)}</p>
                      </div>
                      <span className="tnum shrink-0 font-mono text-[11px] text-[#0F766E]">
                        {h.content_hash ? String(h.content_hash).slice(0, 10) : "—"}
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
