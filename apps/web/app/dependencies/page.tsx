"use client";
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { MagnifyingGlass } from "@phosphor-icons/react";
import { apiFetch } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { Badge, Card, EmptyState, ErrorNote, PageHeader, SectionTitle, Skeleton } from "../../components/ui";

export default function DependenciesPage() {
  const { session, loading } = useAuth();
  const [nodes, setNodes] = useState<any[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [search, setSearch] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const [targetId, setTargetId] = useState("");
  const [impact, setImpact] = useState<any>(null);
  const [neighbors, setNeighbors] = useState<any>(null);
  const [trace, setTrace] = useState<any>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (loading || !session) return;
    apiFetch("/graph/nodes?limit=500")
      .then(r => (r.ok ? r.json() : []))
      .then(list => {
        setNodes(list);
        const params = typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
        const fromUrl = params?.get("node");
        if (fromUrl && list.some((n: any) => n.id === fromUrl)) setSelectedId(fromUrl);
        else if (list[0]?.id) setSelectedId(list[0].id);
        if (list[1]?.id) setTargetId(list[1].id);
      })
      .catch(e => setErr(e?.message || "Failed to load nodes"))
      .finally(() => setLoaded(true));
  }, [loading, session]);

  useEffect(() => {
    if (!session || !selectedId) return;
    let dead = false;
    (async () => {
      try {
        const reqs: Promise<Response>[] = [
          apiFetch(`/graph/impact/${encodeURIComponent(selectedId)}`),
          apiFetch(`/graph/neighbors/${encodeURIComponent(selectedId)}`),
        ];
        if (targetId && targetId !== selectedId) {
          reqs.push(apiFetch(`/graph/trace?source=${encodeURIComponent(selectedId)}&target=${encodeURIComponent(targetId)}`));
        }
        const [iR, nR, tR] = await Promise.all(reqs);
        if (!dead) {
          setImpact(iR.ok ? await iR.json() : null);
          setNeighbors(nR.ok ? await nR.json() : null);
          setTrace(tR && tR.ok ? await tR.json() : null);
        }
      } catch (e: any) {
        if (!dead) setErr(e?.message || "Dependency lookup failed");
      }
    })();
    return () => { dead = true; };
  }, [session, selectedId, targetId]);

  const nodeById = useMemo(() => new Map(nodes.map(n => [n.id, n])), [nodes]);
  const selectedNode = nodeById.get(selectedId);
  const filteredNodes = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return nodes;
    return nodes.filter(n => `${n.name} ${n.type}`.toLowerCase().includes(q));
  }, [nodes, search]);

  const directIds: string[] = impact?.direct || [];
  const directSet = new Set(directIds);
  const downstreamIds: string[] = (impact?.downstream || []).filter((id: string) => !directSet.has(id) && id !== selectedId);
  const upstreamIds: string[] = impact?.upstream || [];

  const rawNeighbors: any[] = Array.isArray(neighbors)
    ? neighbors
    : neighbors?.neighbors || [...(neighbors?.incoming || []), ...(neighbors?.outgoing || [])];
  const neighborList = rawNeighbors.map((nb: any) => {
    if (typeof nb === "string") {
      const n = nodeById.get(nb);
      return { id: nb, name: n?.name || nb, type: n?.type || "", relation: "linked" };
    }
    const peerId = nb.source_node === selectedId ? nb.target_node : nb.target_node === selectedId ? nb.source_node : nb.id;
    const peer = nodeById.get(peerId);
    return {
      id: peerId || nb.id,
      name: peer?.name || nb.name || peerId,
      type: peer?.type || "",
      relation: nb.type || nb.relation || "linked",
      dir: nb.source_node === selectedId ? "→" : "←",
    };
  });

  // Build valid Type.property target for Simulate CTA
  const simTarget = useMemo(() => {
    if (!selectedNode) return "";
    const props = selectedNode.properties || {};
    const numKey = Object.keys(props).find(k => typeof props[k] === "number") || "capacity";
    return `${selectedNode.type}.${numKey}`;
  }, [selectedNode]);

  // Extract visual causal path hops from trace response
  const traceEdges: any[] = Array.isArray(trace?.edges)
    ? trace.edges
    : Array.isArray(trace?.path) && trace.path.length && typeof trace.path[0] === "object"
    ? trace.path
    : [];
  const traceNodeIds: string[] = Array.isArray(trace?.nodes)
    ? trace.nodes
    : Array.isArray(trace?.path) && trace.path.length && typeof trace.path[0] === "string"
    ? trace.path
    : traceEdges.length
    ? [traceEdges[0].source_node, ...traceEdges.map(e => e.target_node)]
    : [];

  return (
    <main className="mx-auto max-w-[1440px] space-y-5 px-6 py-5">
      <PageHeader
        kicker="Understand"
        title="Dependencies & Blast Radius"
        subtitle="Inspect direct and multi-hop downstream impact, upstream suppliers, and causal paths across connected systems."
        actions={
          <Link href={selectedId ? `/workspace?node=${encodeURIComponent(selectedId)}` : "/workspace"} className="btn rounded-md border border-slate-200 bg-white px-3 py-1.5 text-[12.5px] font-semibold text-[#1E293B] hover:border-teal-300">
            Open in Graph →
          </Link>
        }
      />

      {err && <ErrorNote msg={err} />}

      {!loading && !session ? (
        <EmptyState
          title="Sign in to inspect dependencies"
          body="Dependency analysis runs against your tenant's operating graph."
          action={<Link href="/login" className="btn inline-block rounded-md bg-[#0F766E] px-4 py-2 text-[12.5px] font-semibold text-white">Sign in</Link>}
        />
      ) : !loaded ? (
        <Skeleton className="h-64" />
      ) : nodes.length === 0 ? (
        <EmptyState
          title="No entities in operating graph yet"
          body="Connect an app or import a file in Data Sources to map cross-system dependencies."
          action={<Link href="/data-sources" className="btn inline-block rounded-md bg-[#0F766E] px-4 py-2 text-[12.5px] font-semibold text-white">Open Data Sources</Link>}
        />
      ) : (
        <div className="grid gap-5 lg:grid-cols-[272px_minmax(0,1fr)]">
          <Card className="flex max-h-[76vh] flex-col overflow-hidden lg:sticky lg:top-4">
            <div className="border-b border-slate-200 p-2.5">
              <div className="relative">
                <MagnifyingGlass size={13} className="pointer-events-none absolute left-2.5 top-2 text-slate-400" />
                <input
                  value={search}
                  onChange={e => setSearch(e.target.value)}
                  placeholder="Filter entities…"
                  className="w-full rounded-md border border-slate-200 bg-[#F8F7F4] py-1.5 pl-8 pr-2 text-[12px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white"
                />
              </div>
              <p className="mt-2 px-1 font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">
                Entities ({filteredNodes.length})
              </p>
            </div>
            <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto p-2">
              {filteredNodes.map(n => (
                <button
                  key={n.id}
                  type="button"
                  onClick={() => setSelectedId(n.id)}
                  className={`w-full rounded-md px-2.5 py-1.5 text-left text-[12.5px] transition-colors ${
                    n.id === selectedId
                      ? "bg-[#1E293B] text-white"
                      : "text-[#1E293B] hover:bg-slate-100"
                  }`}
                >
                  <p className="truncate font-medium">{n.name || n.id}</p>
                  <p className={`font-mono text-[10px] ${n.id === selectedId ? "text-teal-300" : "text-[#475569]"}`}>{n.type}</p>
                </button>
              ))}
            </div>
          </Card>

          <div className="min-w-0 space-y-5">
            <Card className="p-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <SectionTitle
                  kicker={selectedNode?.type || "Entity"}
                  title={selectedNode?.name || selectedId}
                  hint="Blast radius calculated deterministically from directed graph relationships."
                />
                {simTarget && (
                  <Link
                    href={`/simulations?target=${encodeURIComponent(simTarget)}`}
                    className="btn rounded-md bg-[#0F766E] px-3.5 py-1.5 text-[12.5px] font-semibold text-white hover:bg-[#115E59]"
                  >
                    Simulate {simTarget} →
                  </Link>
                )}
              </div>

              <div className="mt-4 grid gap-3 sm:grid-cols-4">
                <div className="rounded-md border border-slate-200 bg-[#F8F7F4] p-3">
                  <p className="font-mono text-[10px] uppercase tracking-[0.1em] text-[#475569]">Direct impact</p>
                  <p className="tnum mt-1 font-display text-[22px] font-semibold text-red-600">{directIds.length}</p>
                </div>
                <div className="rounded-md border border-slate-200 bg-[#F8F7F4] p-3">
                  <p className="font-mono text-[10px] uppercase tracking-[0.1em] text-[#475569]">Ripple (multi-hop)</p>
                  <p className="tnum mt-1 font-display text-[22px] font-semibold text-amber-600">{downstreamIds.length}</p>
                </div>
                <div className="rounded-md border border-slate-200 bg-[#F8F7F4] p-3">
                  <p className="font-mono text-[10px] uppercase tracking-[0.1em] text-[#475569]">Upstream sources</p>
                  <p className="tnum mt-1 font-display text-[22px] font-semibold text-[#0F766E]">{upstreamIds.length}</p>
                </div>
                <div className="rounded-md border border-slate-200 bg-[#F8F7F4] p-3">
                  <p className="font-mono text-[10px] uppercase tracking-[0.1em] text-[#475569]">Total links</p>
                  <p className="tnum mt-1 font-display text-[22px] font-semibold text-[#1E293B]">{neighborList.length}</p>
                </div>
              </div>

              {(directIds.length > 0 || downstreamIds.length > 0) && (
                <div className="mt-4 space-y-2.5 border-t border-slate-100 pt-3.5">
                  {directIds.length > 0 && (
                    <div>
                      <p className="mb-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-red-600">Directly affected</p>
                      <div className="flex flex-wrap gap-1.5">
                        {directIds.slice(0, 14).map(id => {
                          const n = nodeById.get(id);
                          return (
                            <button
                              key={id}
                              type="button"
                              onClick={() => setSelectedId(id)}
                              className="rounded border border-red-200 bg-red-50 px-2 py-0.5 text-[11.5px] font-medium text-red-800 hover:bg-red-100"
                            >
                              {n?.name || id.slice(0, 8)} <span className="font-mono text-[10px] opacity-75">· {n?.type}</span>
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}
                  {downstreamIds.length > 0 && (
                    <div>
                      <p className="mb-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-amber-700">Secondary downstream ripple</p>
                      <div className="flex flex-wrap gap-1.5">
                        {downstreamIds.slice(0, 14).map(id => {
                          const n = nodeById.get(id);
                          return (
                            <button
                              key={id}
                              type="button"
                              onClick={() => setSelectedId(id)}
                              className="rounded border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11.5px] font-medium text-amber-900 hover:bg-amber-100"
                            >
                              {n?.name || id.slice(0, 8)} <span className="font-mono text-[10px] opacity-75">· {n?.type}</span>
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </Card>

            <div className="grid gap-5 md:grid-cols-2">
              <Card className="p-5">
                <SectionTitle kicker="Neighbors" title="Connected entities" />
                <div className="mt-3 max-h-72 space-y-1.5 overflow-y-auto">
                  {neighborList.length === 0 ? (
                    <p className="text-[12.5px] text-[#475569]">No direct links on this entity.</p>
                  ) : (
                    neighborList.slice(0, 25).map((nb: any, i: number) => (
                      <button
                        key={`${nb.id}-${i}`}
                        type="button"
                        onClick={() => nb.id && nodeById.has(nb.id) && setSelectedId(nb.id)}
                        className="flex w-full items-center justify-between gap-2 rounded-md border border-slate-200 bg-[#F8F7F4] px-3 py-1.5 text-left text-[12.5px] hover:border-teal-300"
                      >
                        <span className="flex min-w-0 items-center gap-1.5">
                          <span className="font-mono text-[#0F766E]">{nb.dir || "↔"}</span>
                          <span className="truncate font-medium text-[#1E293B]">{nb.name}</span>
                        </span>
                        <Badge tone="good">{nb.relation}</Badge>
                      </button>
                    ))
                  )}
                </div>
              </Card>

              <Card className="p-5">
                <SectionTitle kicker="Causal trace" title="Shortest causal path" hint="Pick a target entity to trace the directed link chain from the selected source." />
                <div className="mt-3">
                  <select
                    value={targetId}
                    onChange={e => setTargetId(e.target.value)}
                    className="w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-1.5 text-[12.5px] text-[#1E293B]"
                  >
                    {nodes.map(n => (
                      <option key={n.id} value={n.id}>{n.name || n.id} ({n.type})</option>
                    ))}
                  </select>
                </div>

                <div className="mt-4">
                  {!trace || selectedId === targetId ? (
                    <p className="text-[12.5px] text-[#475569]">Pick two different entities to trace their causal chain.</p>
                  ) : trace.found === false || traceNodeIds.length === 0 ? (
                    <div className="rounded-md border border-dashed border-slate-300 bg-[#F8F7F4] p-4 text-[12.5px] text-[#475569]">
                      No directed causal path from <b className="text-[#1E293B]">{selectedNode?.name}</b> to <b className="text-[#1E293B]">{nodeById.get(targetId)?.name}</b>.
                    </div>
                  ) : (
                    <div className="space-y-2">
                      <div className="flex items-center gap-2">
                        <Badge tone="good">Path found · {trace.hops ?? Math.max(0, traceNodeIds.length - 1)} hop(s)</Badge>
                      </div>
                      <ol className="space-y-1.5 pt-1">
                        {traceNodeIds.map((nid, idx) => {
                          const nd = nodeById.get(nid);
                          const edge = traceEdges[idx];
                          return (
                            <li key={`${nid}-${idx}`}>
                              <button
                                type="button"
                                onClick={() => setSelectedId(nid)}
                                className="flex w-full items-center justify-between rounded-md border border-slate-200 bg-[#F8F7F4] px-3 py-2 text-left hover:border-teal-300"
                              >
                                <span className="flex items-center gap-2 truncate">
                                  <span className="grid h-5 w-5 shrink-0 place-items-center rounded bg-[#1E293B] font-mono text-[10px] font-bold text-white">
                                    {idx + 1}
                                  </span>
                                  <span className="truncate text-[12.5px] font-semibold text-[#1E293B]">{nd?.name || nid.slice(0, 8)}</span>
                                </span>
                                <Badge>{nd?.type || "Entity"}</Badge>
                              </button>
                              {idx < traceNodeIds.length - 1 && (
                                <div className="ml-4 flex items-center gap-2 py-1 font-mono text-[10.5px] text-[#0F766E]">
                                  <span>↓</span>
                                  <span className="rounded bg-[#F0FDFA] px-1.5 py-0.5 ring-1 ring-teal-200">
                                    {edge?.type || "links_to"}
                                  </span>
                                </div>
                              )}
                            </li>
                          );
                        })}
                      </ol>
                    </div>
                  )}
                </div>
              </Card>
            </div>
          </div>
        </div>
      )}
    </main>
  );
}
