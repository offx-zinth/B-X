"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import {
  ArrowClockwise,
  Copy,
  DownloadSimple,
  MagnifyingGlass,
  Plus,
  Robot,
  SidebarSimple,
  SlidersHorizontal,
  Trash,
} from "@phosphor-icons/react";
import { XNode, apiFetch, emitShellRefresh, formatNum } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { can } from "../../lib/permissions";
import GraphCanvas from "../../components/GraphCanvas";
import GraphCanvasCanvas from "../../components/GraphCanvasCanvas";
import CopilotPanel from "../../components/CopilotPanel";
import { Badge, Btn, ConfirmModal, ErrorNote, Skeleton, SlideDrawer } from "../../components/ui";

const GraphSigma = dynamic(() => import("../../components/GraphSigma"), {
  ssr: false,
  loading: () => <div className="grid h-full place-items-center text-[12.5px] text-[#475569]">Preparing WebGL renderer…</div>,
});

const TYPE_DOT: Record<string, string> = {
  Supplier: "bg-amber-600",
  Production: "bg-[#0D9488]",
  Product: "bg-[#0F766E]",
  Material: "bg-slate-400",
  Order: "bg-[#1E293B]",
  Inventory: "bg-sky-600",
  Machine: "bg-slate-500",
  Customer: "bg-[#1E293B]",
  Employee: "bg-slate-500",
  Revenue: "bg-emerald-600",
  Cost: "bg-red-600",
  Margin: "bg-[#0D9488]",
  Payment: "bg-[#0F766E]",
};

const ENTITY_TYPES = ["Supplier", "Material", "Machine", "Production", "Product", "Inventory", "Customer", "Order", "Payment", "Employee", "Demand"];

function SimulateFromNode({ node, role }: { node: XNode; role: string }) {
  const numericProps = Object.entries(node.properties || {}).filter(([, v]) => typeof v === "number");
  const firstProp = numericProps[0]?.[0] || "capacity";
  const [prop, setProp] = useState(firstProp);
  const [val, setVal] = useState("0");
  const [out, setOut] = useState("");
  const [busy, setBusy] = useState(false);
  const allowed = can(role, "simulation.write");

  useEffect(() => {
    setProp(firstProp);
    setOut("");
  }, [node.id, firstProp]);

  async function run() {
    setBusy(true);
    setOut("");
    const target = `${node.type}.${prop || firstProp}`;
    try {
      const res = await apiFetch("/simulations/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: `Override ${node.name} (${target} → ${val})`,
          changes: [{ target, value: Number(val), node_id: node.id }],
          duration_days: 14,
        }),
      });
      const r = await res.json();
      if (res.ok && r?.result?.deltas) {
        const n = Object.keys(r.result.deltas).length;
        setOut(`${n} metric${n === 1 ? "" : "s"} shifted over 14d.`);
      } else {
        setOut(r?.detail || "Simulation failed — open Simulations lab.");
      }
    } catch {
      setOut("Simulation request failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2 rounded-md border border-slate-200 bg-[#F8F7F4] p-3">
      <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">What-if override</p>
      <div className="grid grid-cols-[1fr_84px] gap-1.5">
        {numericProps.length > 0 ? (
          <select
            value={prop}
            onChange={e => setProp(e.target.value)}
            disabled={!allowed}
            aria-label="Property"
            className="tnum rounded border border-slate-300 bg-white px-2 py-1 font-mono text-[11.5px] text-[#1E293B] disabled:opacity-40"
          >
            {numericProps.map(([k]) => (
              <option key={k} value={k}>{k}</option>
            ))}
          </select>
        ) : (
          <input
            value={prop}
            onChange={e => setProp(e.target.value)}
            placeholder={firstProp}
            aria-label="Property"
            disabled={!allowed}
            className="tnum rounded border border-slate-300 bg-white px-2 py-1 font-mono text-[11.5px] text-[#1E293B] disabled:opacity-40"
          />
        )}
        <input
          value={val}
          onChange={e => setVal(e.target.value)}
          placeholder="0"
          aria-label="New value"
          disabled={!allowed}
          className="tnum rounded border border-slate-300 bg-white px-2 py-1 font-mono text-[11.5px] text-[#1E293B] disabled:opacity-40"
        />
      </div>
      <div className="flex items-center justify-between gap-2">
        <Btn onClick={run} disabled={!allowed || busy}>
          {!allowed ? `${role} read-only` : busy ? "Running…" : "Run 14d sim"}
        </Btn>
        <Link href={`/simulations?target=${encodeURIComponent(`${node.type}.${prop || firstProp}`)}`} className="text-[11px] font-semibold text-[#0F766E] hover:underline">
          Full lab →
        </Link>
      </div>
      {out && <p className="font-mono text-[11px] text-[#0F766E]">{out}</p>}
    </div>
  );
}

export default function Workspace() {
  const { session } = useAuth();
  const role = session?.role || "Viewer";
  const [nodes, setNodes] = useState<XNode[]>([]);
  const [edges, setEdges] = useState<any[]>([]);
  const [formulas, setFormulas] = useState<any[]>([]);
  const [sel, setSel] = useState<XNode | null>(null);
  const [impact, setImpact] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [filter, setFilter] = useState<string>("All");
  const [search, setSearch] = useState("");
  const [includeNeighbors, setIncludeNeighbors] = useState(true);
  const [rightTab, setRightTab] = useState<"inspector" | "copilot">("inspector");
  const [showRight, setShowRight] = useState(true);
  const [focusTrigger, setFocusTrigger] = useState(0);
  const [editing, setEditing] = useState<string | null>(null);
  const [editExpr, setEditExpr] = useState("");
  const [copiedId, setCopiedId] = useState(false);

  // Add Object drawer + Delete modal
  const [addOpen, setAddOpen] = useState(false);
  const [newType, setNewType] = useState("Supplier");
  const [newName, setNewName] = useState("");
  const [newPropKey, setNewPropKey] = useState("capacity");
  const [newPropVal, setNewPropVal] = useState("1000");
  const [savingNode, setSavingNode] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<XNode | null>(null);
  const [deleting, setDeleting] = useState(false);

  const fetchImpact = useCallback(async (nodeId: string) => {
    try {
      const r = await apiFetch(`/graph/impact/${encodeURIComponent(nodeId)}`);
      if (r.ok) setImpact(await r.json());
    } catch { /* ignore */ }
  }, []);

  const load = useCallback(async () => {
    setErr("");
    try {
      const [nr, er, fr] = await Promise.all([
        apiFetch("/graph/nodes?limit=500"),
        apiFetch("/graph/edges?limit=1000"),
        apiFetch("/formulas/"),
      ]);
      if (!nr.ok) throw new Error("Graph load failed");
      const [n, e, f] = await Promise.all([
        nr.json(),
        er.ok ? er.json() : [],
        fr.ok ? fr.json() : [],
      ]);
      setNodes(n);
      setEdges(e);
      setFormulas(f);
      const urlNodeId = typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("node") : null;
      setSel(prev => {
        if (urlNodeId) {
          const hit = n.find((x: XNode) => x.id === urlNodeId);
          if (hit) return hit;
        }
        if (prev) {
          const same = n.find((x: XNode) => x.id === prev.id);
          if (same) return same;
        }
        return n[0] || null;
      });
    } catch (e: any) {
      setErr((e?.message || "Failed to load graph") + ". Connect or import data in Data Sources.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    if (sel?.id) fetchImpact(sel.id);
    else setImpact(null);
  }, [sel?.id, fetchImpact]);

  const select = useCallback((n: XNode, shouldCenter = false) => {
    setSel(n);
    setRightTab("inspector");
    setShowRight(true);
    if (shouldCenter) setFocusTrigger(t => t + 1);
  }, []);

  async function setFormula(id: string, action: "approve" | "reject") {
    setErr("");
    const r = await apiFetch(`/formulas/${id}/${action}`, { method: "POST" });
    if (!r.ok) setErr(`${action} rejected (${r.status}): ` + (await r.text()).slice(0, 180));
    else emitShellRefresh();
    load();
  }

  async function saveFormula(id: string) {
    if (!can(role, "formula.write")) { setErr(`Role ${role} cannot edit formulas.`); return; }
    const r = await apiFetch(`/formulas/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ expression: editExpr }),
    });
    if (!r.ok) { setErr("Edit rejected: " + (await r.text())); return; }
    setEditing(null);
    load();
  }

  async function createObject(e: React.FormEvent) {
    e.preventDefault();
    if (!newName.trim()) return;
    setSavingNode(true);
    setErr("");
    try {
      const props: Record<string, any> = {};
      if (newPropKey.trim() && newPropVal.trim() !== "") {
        const num = Number(newPropVal);
        props[newPropKey.trim()] = Number.isFinite(num) ? num : newPropVal.trim();
      }
      const r = await apiFetch("/graph/nodes", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ type: newType, name: newName.trim(), properties: props }),
      });
      if (!r.ok) throw new Error(await r.text());
      const created = await r.json();
      setAddOpen(false);
      setNewName("");
      emitShellRefresh();
      await load();
      if (created?.id) select(created, true);
    } catch (e: any) {
      setErr(e?.message || "Could not create object");
    } finally {
      setSavingNode(false);
    }
  }

  async function confirmDeleteObject() {
    if (!deleteTarget) return;
    setDeleting(true);
    setErr("");
    try {
      const r = await apiFetch(`/graph/nodes/${encodeURIComponent(deleteTarget.id)}`, { method: "DELETE" });
      if (!r.ok) throw new Error(await r.text());
      setDeleteTarget(null);
      setSel(null);
      emitShellRefresh();
      await load();
    } catch (e: any) {
      setErr(e?.message || "Delete failed");
    } finally {
      setDeleting(false);
    }
  }

  async function exportGraph() {
    const r = await apiFetch("/graph/export");
    if (!r.ok) return;
    const data = await r.json();
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `bx-nexus-graph-v${data.graph_version ?? 0}.json`;
    a.click();
    URL.revokeObjectURL(url);
  }

  function copyId(id: string) {
    navigator.clipboard?.writeText(id).catch(() => null);
    setCopiedId(true);
    setTimeout(() => setCopiedId(false), 1200);
  }

  const types = useMemo(() => ["All", ...Array.from(new Set(nodes.map(n => n.type))).sort()], [nodes]);
  const nodeById = useMemo(() => new Map(nodes.map(n => [n.id, n])), [nodes]);
  const ql = search.trim().toLowerCase();

  const explorerList = useMemo(
    () =>
      nodes.filter(n => {
        if (filter !== "All" && n.type !== filter) return false;
        if (!ql) return true;
        return `${n.name} ${n.type} ${((n as any).source_systems || []).join(" ")}`.toLowerCase().includes(ql);
      }),
    [nodes, filter, ql],
  );

  const shown = useMemo(() => {
    if (!includeNeighbors || (filter === "All" && !ql)) return explorerList;
    const ids = new Set(explorerList.map(n => n.id));
    for (let hop = 0; hop < 4; hop++) {
      const next = new Set(ids);
      for (const e of edges) {
        if (ids.has(e.source_node)) next.add(e.target_node);
        if (ids.has(e.target_node)) next.add(e.source_node);
      }
      next.forEach(id => ids.add(id));
    }
    return nodes.filter(n => ids.has(n.id));
  }, [explorerList, includeNeighbors, filter, ql, edges, nodes]);

  const relatedEdges = useMemo(() => {
    if (!sel) return { incoming: [], outgoing: [] };
    return {
      incoming: edges.filter(e => e.target_node === sel.id),
      outgoing: edges.filter(e => e.source_node === sel.id),
    };
  }, [sel, edges]);

  const activeFormulaCount = formulas.filter((f: any) => f.status === "approved").length;

  return (
    <div className="flex h-full flex-col overflow-hidden bg-[#F8F7F4]">
      {/* Thin enterprise workbench command bar */}
      <div className="flex h-11 shrink-0 items-center justify-between gap-3 border-b border-slate-200 bg-white px-4">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="shrink-0 font-mono text-[10px] font-semibold uppercase tracking-[0.12em] text-[#0F766E]">Understand</span>
          <span className="h-3.5 w-px shrink-0 bg-slate-200" />
          <h1 className="whitespace-nowrap font-display text-[14px] font-semibold text-[#1E293B]">Operating Graph Workbench</h1>
          <div className="hidden items-center gap-1.5 font-mono text-[10.5px] text-[#475569] xl:flex">
            <span className="rounded border border-slate-200 bg-[#F8F7F4] px-1.5 py-0.5"><b className="text-[#1E293B]">{nodes.length}</b> objects</span>
            <span className="rounded border border-slate-200 bg-[#F8F7F4] px-1.5 py-0.5"><b className="text-[#1E293B]">{edges.length}</b> links</span>
            <span className="rounded border border-teal-200 bg-[#F0FDFA] px-1.5 py-0.5 text-[#0F766E]"><b>{activeFormulaCount}</b> formulas</span>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {can(role, "graph.write") && (
            <Btn onClick={() => setAddOpen(true)}><Plus size={13} weight="bold" /> Add Object</Btn>
          )}
          <Btn variant="ghost" onClick={load}><ArrowClockwise size={13} weight="bold" /> Refresh</Btn>
          <Btn variant="ghost" onClick={exportGraph}><DownloadSimple size={13} weight="bold" /> Export</Btn>
          <button
            type="button"
            onClick={() => setShowRight(s => !s)}
            className={`btn inline-flex items-center gap-1 whitespace-nowrap rounded-md border px-2.5 py-1.5 text-[12px] font-semibold ${
              showRight ? "border-[#1E293B] bg-[#1E293B] text-white" : "border-slate-200 bg-white text-[#1E293B]"
            }`}
          >
            <SidebarSimple size={13} weight="bold" /> Panel
          </button>
        </div>
      </div>

      {err && <div className="border-b border-red-200 bg-red-50 px-4 py-1.5"><ErrorNote msg={err} /></div>}

      {/* Main 3-pane Foundry workbench using flex so desktop never collapses */}
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        {/* Left: Object Explorer */}
        <aside className="flex max-h-56 shrink-0 flex-col border-b border-slate-200 bg-white lg:max-h-none lg:w-[244px] lg:border-b-0 lg:border-r">
          <div className="border-b border-slate-200 p-2.5">
            <div className="relative">
              <MagnifyingGlass size={13} className="pointer-events-none absolute left-2.5 top-2 text-slate-400" />
              <input
                value={search}
                onChange={e => setSearch(e.target.value)}
                placeholder="Search objects…"
                className="w-full rounded-md border border-slate-200 bg-[#F8F7F4] py-1.5 pl-8 pr-2 text-[12px] text-[#1E293B] outline-none placeholder:text-slate-400 focus:border-[#0D9488] focus:bg-white"
              />
            </div>
            <div className="mt-2 flex flex-wrap gap-1">
              {types.slice(0, 10).map(t => (
                <button
                  key={t}
                  type="button"
                  onClick={() => setFilter(t)}
                  className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold transition-colors ${
                    filter === t ? "bg-[#1E293B] text-white" : "bg-slate-100 text-[#475569] hover:bg-slate-200"
                  }`}
                >
                  {t}
                </button>
              ))}
            </div>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto p-2">
            <div className="flex items-center justify-between px-1.5 pb-1">
              <p className="font-mono text-[9.5px] font-semibold uppercase tracking-[0.12em] text-[#475569]">
                Objects ({explorerList.length})
              </p>
              {(ql || filter !== "All") && (
                <button
                  type="button"
                  onClick={() => setIncludeNeighbors(v => !v)}
                  className={`rounded px-1.5 py-0.5 font-mono text-[9px] font-semibold transition-colors ${
                    includeNeighbors ? "bg-[#F0FDFA] text-[#0F766E] ring-1 ring-teal-200" : "bg-slate-100 text-slate-500"
                  }`}
                  title="Show connected upstream & downstream entities on canvas"
                >
                  {includeNeighbors ? "+Chain ON" : "+Chain OFF"}
                </button>
              )}
            </div>
            <div className="space-y-0.5">
              {explorerList.map(n => {
                const active = sel?.id === n.id;
                return (
                  <button
                    key={n.id}
                    type="button"
                    onClick={() => select(n, true)}
                    className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left transition-colors ${
                      active ? "bg-[#F0FDFA] text-[#0F766E] ring-1 ring-teal-200" : "text-[#1E293B] hover:bg-slate-100"
                    }`}
                  >
                    <span className={`h-2 w-2 shrink-0 rounded-full ${TYPE_DOT[n.type] || "bg-slate-400"}`} />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[12px] font-semibold">{n.name}</span>
                      <span className="block font-mono text-[9.5px] text-[#475569]">{n.type}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="border-t border-slate-200 bg-[#F8F7F4] px-3 py-2 font-mono text-[10px] text-[#475569]">
            <div className="flex items-center gap-3">
              <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-red-600" /> Direct</span>
              <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-amber-500" /> Ripple</span>
              <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-[#0D9488]" /> Active</span>
            </div>
          </div>
        </aside>

        {/* Center: Interactive graph canvas */}
        <section className="relative min-h-[420px] min-w-0 flex-1">
          {loading ? (
            <div className="space-y-3 p-6"><Skeleton className="h-10 w-64" /><Skeleton className="h-[60vh]" /></div>
          ) : nodes.length === 0 ? (
            <div className="grid h-full place-items-center p-8 text-center">
              <div className="max-w-sm rounded-lg border border-dashed border-slate-300 bg-white p-6">
                <p className="font-display text-[14px] font-semibold text-[#1E293B]">Operating graph is empty</p>
                <p className="mt-1.5 text-[12.5px] text-[#475569]">Connect a business system, upload a file, or add an object to begin modeling your operations.</p>
                <Link href="/data-sources" className="mt-4 inline-block rounded-md bg-[#0F766E] px-3 py-1.5 text-[12.5px] font-semibold text-white">
                  Open Data Sources
                </Link>
              </div>
            </div>
          ) : shown.length > 2000 ? (
            <GraphSigma nodes={shown} edges={edges} selected={sel} onSelect={n => select(n, false)} />
          ) : shown.length > 300 ? (
            <GraphCanvasCanvas nodes={shown} edges={edges} selected={sel} onSelect={n => select(n, false)} />
          ) : (
            <GraphCanvas
              nodes={shown}
              edges={edges}
              selected={sel}
              impact={impact}
              onSelect={n => select(n, false)}
              focusTrigger={focusTrigger}
            />
          )}
        </section>

        {/* Right: Tabbed Inspector & Intelligence dock */}
        {showRight && (
          <aside className="flex max-h-[50vh] shrink-0 flex-col border-t border-slate-200 bg-white lg:max-h-none lg:w-[356px] lg:border-l lg:border-t-0">
            <div className="flex h-10 shrink-0 border-b border-slate-200 bg-[#F8F7F4]">
              <button
                type="button"
                onClick={() => setRightTab("inspector")}
                className={`flex flex-1 items-center justify-center gap-1.5 border-b-2 text-[12px] font-semibold transition-colors ${
                  rightTab === "inspector" ? "border-[#0D9488] bg-white text-[#1E293B]" : "border-transparent text-[#475569] hover:text-[#1E293B]"
                }`}
              >
                <SlidersHorizontal size={13} weight="bold" /> Inspector
              </button>
              <button
                type="button"
                onClick={() => setRightTab("copilot")}
                className={`flex flex-1 items-center justify-center gap-1.5 border-b-2 text-[12px] font-semibold transition-colors ${
                  rightTab === "copilot" ? "border-[#0D9488] bg-white text-[#1E293B]" : "border-transparent text-[#475569] hover:text-[#1E293B]"
                }`}
              >
                <Robot size={13} weight="bold" /> Intelligence
              </button>
            </div>

            {rightTab === "copilot" ? (
              <div className="min-h-0 flex-1 overflow-hidden">
                <CopilotPanel selectedNodeId={sel?.id} onGraphRefresh={load} />
              </div>
            ) : (
              <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
                {!sel ? (
                  <p className="text-[12.5px] text-[#475569]">Select any object on the canvas or in the explorer to inspect properties, links, blast radius, and formulas.</p>
                ) : (
                  <>
                    {/* Header */}
                    <div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge tone="good">{sel.type}</Badge>
                        {((sel as any).source_systems || []).map((sys: string) => (
                          <Badge key={sys}>{sys.replace(/_/g, " ")}</Badge>
                        ))}
                        <span className="tnum ml-auto font-mono text-[10.5px] text-[#475569]">
                          conf {Math.round((sel.confidence ?? 1) * 100)}%
                        </span>
                      </div>
                      <div className="mt-1.5 flex items-start justify-between gap-2">
                        <h2 className="font-display text-[17px] font-semibold leading-snug text-[#1E293B]">{sel.name}</h2>
                        {can(role, "graph.write") && (
                          <button
                            type="button"
                            onClick={() => setDeleteTarget(sel)}
                            title="Delete object"
                            className="shrink-0 rounded p-1 text-slate-400 hover:bg-red-50 hover:text-red-600"
                          >
                            <Trash size={14} />
                          </button>
                        )}
                      </div>
                      <div className="mt-1 flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => copyId(sel.id)}
                          className="inline-flex items-center gap-1 rounded border border-slate-200 bg-[#F8F7F4] px-1.5 py-0.5 font-mono text-[10px] text-[#475569] hover:border-teal-300"
                          title="Copy object ID"
                        >
                          <Copy size={10} /> {copiedId ? "Copied" : `#${sel.id.slice(0, 8)}`}
                        </button>
                        <Link href={`/dependencies?node=${encodeURIComponent(sel.id)}`} className="font-mono text-[10.5px] font-semibold text-[#0F766E] hover:underline">
                          Trace impact →
                        </Link>
                      </div>
                    </div>

                    {/* 4-cell impact strip */}
                    <div className="grid grid-cols-4 divide-x divide-slate-200 rounded-md border border-slate-200 bg-[#F8F7F4] text-center">
                      <div className="py-2">
                        <p className="text-[9.5px] uppercase text-[#475569]">Links</p>
                        <p className="tnum font-mono text-[14px] font-semibold text-[#1E293B]">{relatedEdges.incoming.length + relatedEdges.outgoing.length}</p>
                      </div>
                      <div className="py-2">
                        <p className="text-[9.5px] uppercase text-[#475569]">Direct</p>
                        <p className="tnum font-mono text-[14px] font-semibold text-red-600">{impact?.direct?.length ?? "—"}</p>
                      </div>
                      <div className="py-2">
                        <p className="text-[9.5px] uppercase text-[#475569]">Ripple</p>
                        <p className="tnum font-mono text-[14px] font-semibold text-amber-600">{impact?.affected_count ?? "—"}</p>
                      </div>
                      <div className="py-2">
                        <p className="text-[9.5px] uppercase text-[#475569]">Up</p>
                        <p className="tnum font-mono text-[14px] font-semibold text-[#0F766E]">{impact?.upstream_count ?? "—"}</p>
                      </div>
                    </div>

                    {/* Properties table */}
                    <div>
                      <p className="mb-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Properties</p>
                      <div className="divide-y divide-slate-100 rounded-md border border-slate-200">
                        {Object.entries(sel.properties || {}).filter(([, v]) => typeof v !== "object").length === 0 ? (
                          <p className="px-3 py-2 text-[12px] text-[#475569]">No scalar properties.</p>
                        ) : (
                          Object.entries(sel.properties || {})
                            .filter(([, v]) => typeof v !== "object")
                            .map(([k, v]) => (
                              <div key={k} className="flex items-center justify-between gap-2 px-2.5 py-1.5 font-mono text-[11.5px]">
                                <span className="text-[#475569]">{k}</span>
                                <span className="tnum truncate font-semibold text-[#1E293B]">
                                  {typeof v === "number" ? formatNum(v) : String(v)}
                                </span>
                              </div>
                            ))
                        )}
                      </div>
                    </div>

                    {/* Relationships jump-list */}
                    <div>
                      <p className="mb-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Relationships</p>
                      <div className="space-y-1">
                        {[...relatedEdges.outgoing.map(e => ({ e, dir: "→", other: nodeById.get(e.target_node) })),
                          ...relatedEdges.incoming.map(e => ({ e, dir: "←", other: nodeById.get(e.source_node) }))].map(({ e, dir, other }) => (
                          <button
                            key={e.id}
                            type="button"
                            onClick={() => other && select(other, true)}
                            className="flex w-full items-center justify-between rounded border border-slate-200 bg-[#F8F7F4] px-2.5 py-1.5 text-left text-[11.5px] hover:border-teal-300"
                          >
                            <span className="flex items-center gap-1.5 truncate">
                              <span className="font-mono text-[#0F766E]">{dir}</span>
                              <span className="truncate font-medium text-[#1E293B]">{other?.name || "Unknown"}</span>
                            </span>
                            <span className="ml-2 shrink-0 font-mono text-[10px] text-[#475569]">{e.type}</span>
                          </button>
                        ))}
                        {relatedEdges.incoming.length + relatedEdges.outgoing.length === 0 && (
                          <p className="text-[12px] text-[#475569]">Isolated object — no links.</p>
                        )}
                      </div>
                    </div>

                    {/* Inline simulator */}
                    <SimulateFromNode node={sel} role={role} />

                    {/* Formulas */}
                    <div>
                      <p className="mb-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">
                        Active formulas ({formulas.length})
                      </p>
                      <div className="space-y-1.5">
                        {formulas.length === 0 ? (
                          <p className="text-[12px] text-[#475569]">No formulas yet.</p>
                        ) : (
                          formulas.slice(0, 10).map((f: any) => (
                            <div key={f.id} className="rounded-md border border-slate-200 bg-[#F8F7F4] p-2 font-mono text-[11px]">
                              {editing === f.id ? (
                                <div className="space-y-1.5">
                                  <input
                                    value={editExpr}
                                    onChange={e => setEditExpr(e.target.value)}
                                    className="w-full rounded border border-slate-300 bg-white px-2 py-1 text-[11px]"
                                  />
                                  <div className="flex gap-2 font-sans text-[11px] font-semibold">
                                    <button onClick={() => saveFormula(f.id)} className="text-[#0F766E]">Save</button>
                                    <button onClick={() => setEditing(null)} className="text-[#475569]">Cancel</button>
                                  </div>
                                </div>
                              ) : (
                                <>
                                  <p className="break-all text-[#0F766E]">{f.target} = {f.expression}</p>
                                  <div className="mt-1 flex items-center justify-between font-sans text-[10.5px]">
                                    <Badge tone={f.status === "approved" ? "good" : f.status === "rejected" ? "bad" : "warn"}>{f.status}</Badge>
                                    <span className="flex gap-2 font-semibold">
                                      {f.status === "pending" && (
                                        <>
                                          <button disabled={!can(role, "formula.approve")} onClick={() => setFormula(f.id, "approve")} className="text-[#0F766E] disabled:opacity-40">Approve</button>
                                          <button disabled={!can(role, "formula.write")} onClick={() => setFormula(f.id, "reject")} className="text-red-600 disabled:opacity-40">Reject</button>
                                        </>
                                      )}
                                      <button disabled={!can(role, "formula.write")} onClick={() => { setEditing(f.id); setEditExpr(f.expression); }} className="text-[#475569] disabled:opacity-40">Edit</button>
                                    </span>
                                  </div>
                                </>
                              )}
                            </div>
                          ))
                        )}
                      </div>
                    </div>
                  </>
                )}
              </div>
            )}
          </aside>
        )}
      </div>

      {/* Add Object Slide-Over Drawer */}
      <SlideDrawer open={addOpen} title="Add Business Object" subtitle="Create a typed entity node directly in the operating graph." onClose={() => setAddOpen(false)}>
        <form onSubmit={createObject} className="space-y-4">
          <label className="block text-[12px] font-semibold text-[#1E293B]">
            Entity type
            <select value={newType} onChange={e => setNewType(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B]">
              {ENTITY_TYPES.map(t => <option key={t} value={t}>{t}</option>)}
            </select>
          </label>
          <label className="block text-[12px] font-semibold text-[#1E293B]">
            Object name
            <input value={newName} onChange={e => setNewName(e.target.value)} required placeholder="e.g. Backup Steel Vendor" className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B]" />
          </label>
          <div className="grid grid-cols-2 gap-2.5">
            <label className="block text-[12px] font-semibold text-[#1E293B]">
              Initial metric key
              <input value={newPropKey} onChange={e => setNewPropKey(e.target.value)} placeholder="capacity" className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 font-mono text-[12px] text-[#1E293B]" />
            </label>
            <label className="block text-[12px] font-semibold text-[#1E293B]">
              Initial value
              <input value={newPropVal} onChange={e => setNewPropVal(e.target.value)} placeholder="1000" className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 font-mono text-[12px] text-[#1E293B]" />
            </label>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Btn variant="ghost" onClick={() => setAddOpen(false)}>Cancel</Btn>
            <Btn type="submit" disabled={savingNode}>{savingNode ? "Creating…" : "Create object"}</Btn>
          </div>
        </form>
      </SlideDrawer>

      {/* Delete Object Confirm Modal */}
      <ConfirmModal
        open={Boolean(deleteTarget)}
        title={`Delete ${deleteTarget?.name || "object"}?`}
        body="This removes the object and its incident relationships from the live operating graph and snapshots a new graph version."
        confirmLabel="Delete object"
        busy={deleting}
        onConfirm={confirmDeleteObject}
        onClose={() => setDeleteTarget(null)}
      />
    </div>
  );
}
