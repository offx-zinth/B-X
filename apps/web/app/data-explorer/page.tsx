"use client";
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { apiFetch, formatDate, formatNum } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import {
  Badge,
  Btn,
  Card,
  EmptyState,
  ErrorNote,
  PageHeader,
  Skeleton,
  SlideDrawer,
  SuccessNote,
} from "../../components/ui";

const PAGE_SIZE = 25;

export default function DataExplorerPage() {
  const { session, loading } = useAuth();
  const [tab, setTab] = useState<"nodes" | "edges" | "sources">("nodes");
  const [nodes, setNodes] = useState<any[]>([]);
  const [edges, setEdges] = useState<any[]>([]);
  const [fileSources, setFileSources] = useState<any[]>([]);
  const [connectors, setConnectors] = useState<any[]>([]);
  const [q, setQ] = useState("");
  const [typeFilter, setTypeFilter] = useState("all");
  const [sortBy, setSortBy] = useState<"name" | "type" | "confidence">("name");
  const [sortAsc, setSortAsc] = useState(true);
  const [page, setPage] = useState(0);
  const [inspectNode, setInspectNode] = useState<any>(null);
  const [loaded, setLoaded] = useState(false);
  const [err, setErr] = useState("");
  const [exportHash, setExportHash] = useState("");

  useEffect(() => {
    if (loading || !session) return;
    let dead = false;
    (async () => {
      try {
        const [nR, eR, sR, cR] = await Promise.all([
          apiFetch("/graph/nodes?limit=500"),
          apiFetch("/graph/edges?limit=1000"),
          apiFetch("/ingest/sources"),
          apiFetch("/integrations/"),
        ]);
        if (!dead) {
          if (nR.ok) setNodes(await nR.json());
          if (eR.ok) setEdges(await eR.json());
          if (sR.ok) setFileSources(await sR.json());
          if (cR.ok) setConnectors(await cR.json());
          setLoaded(true);
        }
      } catch (e: any) {
        if (!dead) setErr(e?.message || "Failed to load explorer data");
      }
    })();
    return () => { dead = true; };
  }, [loading, session]);

  useEffect(() => { setPage(0); }, [tab, q, typeFilter, sortBy, sortAsc]);

  async function downloadExport() {
    setErr("");
    try {
      const r = await apiFetch("/graph/export");
      if (!r.ok) throw new Error("Export failed");
      const data = await r.json();
      setExportHash(String(data.content_hash || ""));
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `bx-nexus-graph-v${data.graph_version ?? 0}.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e: any) {
      setErr(e?.message || "Export failed");
    }
  }

  const nodeById = useMemo(() => new Map(nodes.map(n => [n.id, n])), [nodes]);
  const types = useMemo(() => ["all", ...Array.from(new Set(nodes.map(n => n.type).filter(Boolean))).sort()], [nodes]);
  const ql = q.trim().toLowerCase();

  const filteredNodes = useMemo(() => {
    const arr = nodes.filter(n => {
      if (typeFilter !== "all" && n.type !== typeFilter) return false;
      if (!ql) return true;
      return `${n.name} ${n.type} ${(n.source_systems || []).join(" ")} ${JSON.stringify(n.properties || {})}`.toLowerCase().includes(ql);
    });
    arr.sort((a, b) => {
      const mul = sortAsc ? 1 : -1;
      if (sortBy === "confidence") return ((a.confidence ?? 1) - (b.confidence ?? 1)) * mul;
      return String(a[sortBy] || "").localeCompare(String(b[sortBy] || "")) * mul;
    });
    return arr;
  }, [nodes, typeFilter, ql, sortBy, sortAsc]);

  const filteredEdges = useMemo(() => {
    return edges.filter(e => {
      if (!ql) return true;
      const src = nodeById.get(e.source_node)?.name || e.source_node || "";
      const tgt = nodeById.get(e.target_node)?.name || e.target_node || "";
      return `${src} ${tgt} ${e.type || ""}`.toLowerCase().includes(ql);
    });
  }, [edges, ql, nodeById]);

  const totalSourcesCount = connectors.length + fileSources.length;

  function toggleSort(col: "name" | "type" | "confidence") {
    if (sortBy === col) setSortAsc(a => !a);
    else { setSortBy(col); setSortAsc(true); }
  }

  const pagedNodes = filteredNodes.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
  const pagedEdges = filteredEdges.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
  const activeTotal = tab === "nodes" ? filteredNodes.length : tab === "edges" ? filteredEdges.length : totalSourcesCount;
  const maxPage = Math.max(0, Math.ceil(activeTotal / PAGE_SIZE) - 1);

  return (
    <main className="mx-auto max-w-[1440px] space-y-5 px-6 py-5">
      <PageHeader
        kicker="Analyze"
        title="Data Explorer"
        subtitle="Inspect every normalized business object, directed relationship, connected system, and uploaded dataset."
        actions={
          <Btn onClick={downloadExport} disabled={!session}>Export graph JSON</Btn>
        }
      />

      {err && <ErrorNote msg={err} />}
      {exportHash && <SuccessNote msg={`Deterministic export ready · sha256 ${exportHash.slice(0, 16)}`} />}

      {!loading && !session ? (
        <EmptyState
          title="Sign in to explore your data"
          body="Graph entities and source schemas are isolated per organization."
          action={<Link href="/login" className="btn inline-block rounded-md bg-[#0F766E] px-4 py-2 text-[12.5px] font-semibold text-white">Sign in</Link>}
        />
      ) : !loaded ? (
        <Skeleton className="h-72" />
      ) : (
        <Card className="overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
            <div className="flex flex-wrap gap-1.5">
              {(["nodes", "edges", "sources"] as const).map(t => (
                <button
                  key={t}
                  type="button"
                  onClick={() => setTab(t)}
                  className={`rounded-md px-3 py-1.5 text-[12.5px] font-semibold capitalize transition-colors ${
                    tab === t ? "bg-[#1E293B] text-white" : "text-[#475569] hover:bg-slate-100"
                  }`}
                >
                  {t} ({t === "nodes" ? nodes.length : t === "edges" ? edges.length : totalSourcesCount})
                </button>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {tab === "nodes" && (
                <select
                  value={typeFilter}
                  onChange={e => setTypeFilter(e.target.value)}
                  className="rounded-md border border-slate-300 bg-[#F8F7F4] px-2.5 py-1.5 text-[12.5px] text-[#1E293B]"
                >
                  {types.map(t => (
                    <option key={t} value={t}>{t === "all" ? "All types" : t}</option>
                  ))}
                </select>
              )}
              <input
                value={q}
                onChange={e => setQ(e.target.value)}
                placeholder="Search objects, links, systems…"
                className="w-60 rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-1.5 text-[12.5px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white"
              />
            </div>
          </div>

          <div className="overflow-x-auto">
            {tab === "nodes" && (
              <table className="w-full text-left text-[12.5px]">
                <thead className="border-b border-slate-200 bg-[#F8F7F4] font-mono text-[10.5px] uppercase tracking-[0.08em] text-[#475569]">
                  <tr>
                    <th className="px-5 py-2.5">
                      <button type="button" onClick={() => toggleSort("name")} className="hover:text-[#1E293B]">
                        Object {sortBy === "name" ? (sortAsc ? "↑" : "↓") : ""}
                      </button>
                    </th>
                    <th className="px-3 py-2.5">
                      <button type="button" onClick={() => toggleSort("type")} className="hover:text-[#1E293B]">
                        Type {sortBy === "type" ? (sortAsc ? "↑" : "↓") : ""}
                      </button>
                    </th>
                    <th className="px-3 py-2.5">Systems</th>
                    <th className="px-3 py-2.5">Key metrics</th>
                    <th className="px-3 py-2.5 text-right">
                      <button type="button" onClick={() => toggleSort("confidence")} className="hover:text-[#1E293B]">
                        Conf {sortBy === "confidence" ? (sortAsc ? "↑" : "↓") : ""}
                      </button>
                    </th>
                    <th className="px-5 py-2.5 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {pagedNodes.map((n: any) => (
                    <tr key={n.id} className="hover:bg-[#F8F7F4]">
                      <td className="max-w-[240px] truncate px-5 py-2.5 font-semibold text-[#1E293B]">
                        <button type="button" onClick={() => setInspectNode(n)} className="text-left hover:text-[#0F766E] hover:underline">
                          {n.name || n.id}
                        </button>
                      </td>
                      <td className="px-3 py-2.5"><Badge tone="good">{n.type}</Badge></td>
                      <td className="px-3 py-2.5">
                        <div className="flex flex-wrap gap-1">
                          {(n.source_systems || []).length > 0
                            ? (n.source_systems || []).map((s: string) => <Badge key={s}>{s.replace(/_/g, " ")}</Badge>)
                            : <span className="font-mono text-[11px] text-slate-400">core</span>}
                        </div>
                      </td>
                      <td className="tnum max-w-[300px] truncate px-3 py-2.5 font-mono text-[11.5px] text-[#475569]">
                        {Object.entries(n.properties || {})
                          .filter(([, v]) => typeof v !== "object" && v !== null && v !== "")
                          .slice(0, 3)
                          .map(([k, v]) => `${k}=${typeof v === "number" ? formatNum(v) : v}`)
                          .join(" · ") || "—"}
                      </td>
                      <td className="tnum px-3 py-2.5 text-right font-mono text-[11.5px] text-[#475569]">
                        {Math.round((n.confidence ?? 1) * 100)}%
                      </td>
                      <td className="whitespace-nowrap px-5 py-2.5 text-right">
                        <div className="inline-flex items-center gap-3">
                          <button type="button" onClick={() => setInspectNode(n)} className="text-[12px] font-semibold text-[#475569] hover:text-[#1E293B]">
                            Inspect
                          </button>
                          <Link href={`/dependencies?node=${encodeURIComponent(n.id)}`} className="text-[12px] font-semibold text-[#0F766E] hover:underline">
                            Trace →
                          </Link>
                        </div>
                      </td>
                    </tr>
                  ))}
                  {pagedNodes.length === 0 && (
                    <tr><td colSpan={6} className="px-5 py-8 text-center text-[#475569]">No matching objects.</td></tr>
                  )}
                </tbody>
              </table>
            )}

            {tab === "edges" && (
              <table className="w-full text-left text-[12.5px]">
                <thead className="border-b border-slate-200 bg-[#F8F7F4] font-mono text-[10.5px] uppercase tracking-[0.08em] text-[#475569]">
                  <tr>
                    <th className="px-5 py-2.5">Source entity</th>
                    <th className="px-3 py-2.5">Relationship</th>
                    <th className="px-3 py-2.5">Target entity</th>
                    <th className="px-5 py-2.5 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {pagedEdges.map((e: any) => {
                    const srcId = e.source_node || e.source_id || e.source;
                    const tgtId = e.target_node || e.target_id || e.target;
                    const src = nodeById.get(srcId);
                    const tgt = nodeById.get(tgtId);
                    return (
                      <tr key={e.id} className="hover:bg-[#F8F7F4]">
                        <td className="px-5 py-2.5">
                          <div className="flex items-center gap-2">
                            <span className="font-semibold text-[#1E293B]">{src?.name || String(srcId || "").slice(0, 10)}</span>
                            {src?.type && <Badge>{src.type}</Badge>}
                          </div>
                        </td>
                        <td className="px-3 py-2.5"><Badge tone="good">{e.type || e.relation || "links_to"}</Badge></td>
                        <td className="px-3 py-2.5">
                          <div className="flex items-center gap-2">
                            <span className="font-semibold text-[#1E293B]">{tgt?.name || String(tgtId || "").slice(0, 10)}</span>
                            {tgt?.type && <Badge>{tgt.type}</Badge>}
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-5 py-2.5 text-right">
                          {src && (
                            <Link href={`/dependencies?node=${encodeURIComponent(src.id)}`} className="text-[12px] font-semibold text-[#0F766E] hover:underline">
                              Trace →
                            </Link>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                  {pagedEdges.length === 0 && (
                    <tr><td colSpan={4} className="px-5 py-8 text-center text-[#475569]">No matching relationships.</td></tr>
                  )}
                </tbody>
              </table>
            )}

            {tab === "sources" && (
              <div className="space-y-4 p-5">
                {connectors.length > 0 && (
                  <div>
                    <p className="mb-2 font-mono text-[10.5px] font-semibold uppercase tracking-[0.1em] text-[#0F766E]">
                      Connected enterprise systems ({connectors.length})
                    </p>
                    <div className="grid gap-3 md:grid-cols-2">
                      {connectors.map((c: any) => (
                        <div key={c.id} className="rounded-md border border-slate-200 bg-[#F8F7F4] p-3.5">
                          <div className="flex items-center justify-between gap-2">
                            <p className="font-semibold text-[#1E293B]">{c.name}</p>
                            <Badge tone={c.health === "healthy" ? "good" : c.health === "error" ? "bad" : "warn"}>{c.health}</Badge>
                          </div>
                          <p className="mt-1 font-mono text-[11px] text-[#475569]">
                            {c.provider_name} · {c.nodes_linked ?? 0} objects · last sync {formatDate(c.last_sync_at)}
                          </p>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
                {fileSources.length > 0 && (
                  <div>
                    <p className="mb-2 font-mono text-[10.5px] font-semibold uppercase tracking-[0.1em] text-[#475569]">
                      Uploaded file sources ({fileSources.length})
                    </p>
                    <div className="space-y-2">
                      {fileSources.map((s: any) => (
                        <div key={s.id} className="rounded-md border border-slate-200 bg-[#F8F7F4] p-3.5">
                          <div className="flex items-center justify-between gap-2">
                            <p className="font-semibold text-[#1E293B]">{s.filename || s.name || s.id}</p>
                            <Badge tone="good"><span className="tnum font-mono">{s.row_count ?? 0}</span> rows</Badge>
                          </div>
                          <p className="mt-1 font-mono text-[11px] text-[#475569]">
                            {(s.columns || []).join(", ") || "no column metadata"}
                          </p>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
                {totalSourcesCount === 0 && (
                  <EmptyState
                    title="No data sources connected yet"
                    body="Connect an ERP, CRM, billing system, database, or upload a dataset in Data Sources."
                    action={<Link href="/data-sources" className="btn inline-block rounded-md bg-[#0F766E] px-3.5 py-1.5 text-[12.5px] font-semibold text-white">Open Data Sources</Link>}
                  />
                )}
              </div>
            )}
          </div>

          {tab !== "sources" && activeTotal > PAGE_SIZE && (
            <div className="flex items-center justify-between border-t border-slate-200 bg-[#F8F7F4] px-5 py-2.5 text-[12px] text-[#475569]">
              <span className="font-mono">
                Showing {page * PAGE_SIZE + 1}–{Math.min(activeTotal, (page + 1) * PAGE_SIZE)} of {activeTotal}
              </span>
              <div className="flex gap-1.5">
                <Btn variant="ghost" disabled={page === 0} onClick={() => setPage(p => Math.max(0, p - 1))}>Previous</Btn>
                <Btn variant="ghost" disabled={page >= maxPage} onClick={() => setPage(p => Math.min(maxPage, p + 1))}>Next</Btn>
              </div>
            </div>
          )}
        </Card>
      )}

      <SlideDrawer
        open={Boolean(inspectNode)}
        title={inspectNode?.name || "Object"}
        subtitle={`${inspectNode?.type || "Entity"} · confidence ${Math.round((inspectNode?.confidence ?? 1) * 100)}%`}
        onClose={() => setInspectNode(null)}
      >
        {inspectNode && (
          <div className="space-y-4">
            <div className="flex flex-wrap gap-1.5">
              <Badge tone="good">{inspectNode.type}</Badge>
              {(inspectNode.source_systems || []).map((s: string) => <Badge key={s}>{s.replace(/_/g, " ")}</Badge>)}
              {inspectNode.level && <Badge>{inspectNode.level}</Badge>}
            </div>
            <div>
              <p className="mb-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Properties</p>
              <div className="divide-y divide-slate-100 rounded-md border border-slate-200">
                {Object.entries(inspectNode.properties || {}).filter(([, v]) => typeof v !== "object").map(([k, v]) => (
                  <div key={k} className="flex justify-between gap-2 px-3 py-1.5 font-mono text-[12px]">
                    <span className="text-[#475569]">{k}</span>
                    <span className="font-semibold text-[#1E293B]">{typeof v === "number" ? formatNum(v) : String(v)}</span>
                  </div>
                ))}
              </div>
            </div>
            <div className="flex gap-2 pt-2">
              <Link href={`/workspace?node=${encodeURIComponent(inspectNode.id)}`} className="btn flex-1 rounded-md bg-[#0F766E] px-3 py-1.5 text-center text-[12.5px] font-semibold text-white">
                Open in Graph
              </Link>
              <Link href={`/dependencies?node=${encodeURIComponent(inspectNode.id)}`} className="btn flex-1 rounded-md border border-slate-200 bg-white px-3 py-1.5 text-center text-[12.5px] font-semibold text-[#1E293B]">
                Blast Radius
              </Link>
            </div>
          </div>
        )}
      </SlideDrawer>
    </main>
  );
}
