"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowsInSimple,
  ArrowsOut,
  MagnifyingGlassMinus,
  MagnifyingGlassPlus,
  Tag,
} from "@phosphor-icons/react";
import type { XNode } from "../lib/api";

type Edge = { id: string; source_node: string; target_node: string; type: string };
type LayoutMode = "flow" | "radial" | "grid";

const NODE_W = 216;
const NODE_H = 78;

const TYPE_META: Record<string, { color: string; bg: string; glyph: string }> = {
  Supplier: { color: "#D97706", bg: "#FFFBEB", glyph: "S" },
  Material: { color: "#64748B", bg: "#F1F5F9", glyph: "M" },
  Machine: { color: "#475569", bg: "#F1F5F9", glyph: "X" },
  Production: { color: "#0D9488", bg: "#F0FDFA", glyph: "P" },
  Product: { color: "#0F766E", bg: "#F0FDFA", glyph: "G" },
  Inventory: { color: "#0284C7", bg: "#F0F9FF", glyph: "I" },
  Customer: { color: "#1E293B", bg: "#F1F5F9", glyph: "C" },
  Employee: { color: "#475569", bg: "#F1F5F9", glyph: "E" },
  Demand: { color: "#0D9488", bg: "#F0FDFA", glyph: "D" },
  Order: { color: "#1E293B", bg: "#F1F5F9", glyph: "O" },
  Revenue: { color: "#059669", bg: "#ECFDF5", glyph: "$" },
  Cost: { color: "#DC2626", bg: "#FEF2F2", glyph: "−" },
  Margin: { color: "#0D9488", bg: "#F0FDFA", glyph: "%" },
  Payment: { color: "#0F766E", bg: "#F0FDFA", glyph: "¥" },
};
const DEFAULT_META = { color: "#475569", bg: "#F1F5F9", glyph: "N" };

function computePositions(nodes: XNode[], edges: Edge[], mode: LayoutMode) {
  const pos = new Map<string, { x: number; y: number }>();
  if (!nodes.length) return pos;

  if (mode === "grid") {
    const sorted = [...nodes].sort((a, b) => a.type.localeCompare(b.type) || a.name.localeCompare(b.name));
    const cols = Math.max(2, Math.ceil(Math.sqrt(sorted.length * 1.4)));
    sorted.forEach((n, i) => {
      const col = i % cols;
      const row = Math.floor(i / cols);
      pos.set(n.id, { x: col * (NODE_W + 56), y: row * (NODE_H + 54) });
    });
    return pos;
  }

  if (mode === "radial") {
    const deg = new Map(nodes.map(n => [n.id, 0]));
    edges.forEach(e => {
      deg.set(e.source_node, (deg.get(e.source_node) || 0) + 1);
      deg.set(e.target_node, (deg.get(e.target_node) || 0) + 1);
    });
    const sorted = [...nodes].sort((a, b) => (deg.get(b.id) || 0) - (deg.get(a.id) || 0));
    pos.set(sorted[0].id, { x: 0, y: 0 });
    const rest = sorted.slice(1);
    const r1Count = Math.min(6, rest.length);
    const r1 = rest.slice(0, r1Count);
    const r2 = rest.slice(r1Count);
    r1.forEach((n, i) => {
      const a = (i / Math.max(1, r1.length)) * Math.PI * 2 - Math.PI / 2;
      pos.set(n.id, { x: Math.cos(a) * 320, y: Math.sin(a) * 230 });
    });
    r2.forEach((n, i) => {
      const a = (i / Math.max(1, r2.length)) * Math.PI * 2 - Math.PI / 2;
      pos.set(n.id, { x: Math.cos(a) * 580, y: Math.sin(a) * 410 });
    });
    return pos;
  }

  // Flow DAG layout with barycenter vertical centering
  const ids = new Set(nodes.map(n => n.id));
  const indeg = new Map(nodes.map(n => [n.id, 0]));
  const adj = new Map<string, string[]>();
  const rev = new Map<string, string[]>();
  for (const e of edges) {
    if (!ids.has(e.source_node) || !ids.has(e.target_node)) continue;
    adj.set(e.source_node, [...(adj.get(e.source_node) || []), e.target_node]);
    rev.set(e.target_node, [...(rev.get(e.target_node) || []), e.source_node]);
    indeg.set(e.target_node, (indeg.get(e.target_node) || 0) + 1);
  }
  const depth = new Map<string, number>();
  const roots = nodes.filter(n => (indeg.get(n.id) || 0) === 0).map(n => n.id);
  if (!roots.length) roots.push(nodes[0].id);
  roots.forEach(id => depth.set(id, 0));
  const q = [...roots];
  let guard = 0;
  while (q.length && guard++ < nodes.length * 12) {
    const cur = q.shift()!;
    for (const nxt of adj.get(cur) || []) {
      const d = (depth.get(cur) || 0) + 1;
      if (d > (depth.get(nxt) ?? -1) && d < nodes.length) {
        depth.set(nxt, d);
        q.push(nxt);
      }
    }
  }
  nodes.forEach(n => { if (!depth.has(n.id)) depth.set(n.id, 0); });
  const layers = new Map<number, XNode[]>();
  for (const n of nodes) {
    const d = depth.get(n.id) || 0;
    layers.set(d, [...(layers.get(d) || []), n]);
  }
  const sortedLayers = [...layers.entries()].sort((a, b) => a[0] - b[0]);
  const maxLayerLen = Math.max(1, ...sortedLayers.map(([, arr]) => arr.length));
  const colGap = NODE_W + 96;
  const rowGap = NODE_H + 50;
  const totalH = maxLayerLen * rowGap;

  // Assign positions with parent-average ordering
  const yIndex = new Map<string, number>();
  for (const [d, arr] of sortedLayers) {
    arr.sort((a, b) => {
      const pa = (rev.get(a.id) || []).map(id => yIndex.get(id)).filter((v): v is number => v != null);
      const pb = (rev.get(b.id) || []).map(id => yIndex.get(id)).filter((v): v is number => v != null);
      const ba = pa.length ? pa.reduce((s, v) => s + v, 0) / pa.length : 0;
      const bb = pb.length ? pb.reduce((s, v) => s + v, 0) / pb.length : 0;
      return ba - bb || a.name.localeCompare(b.name);
    });
    const layerH = arr.length * rowGap;
    const offsetY = (totalH - layerH) / 2;
    arr.forEach((n, i) => {
      const y = offsetY + i * rowGap;
      yIndex.set(n.id, y);
      pos.set(n.id, { x: d * colGap, y });
    });
  }
  return pos;
}

function cubicMidpoint(x0: number, y0: number, x1: number, y1: number, x2: number, y2: number, x3: number, y3: number) {
  const t = 0.5;
  const mt = 1 - t;
  return {
    x: mt ** 3 * x0 + 3 * mt ** 2 * t * x1 + 3 * mt * t ** 2 * x2 + t ** 3 * x3,
    y: mt ** 3 * y0 + 3 * mt ** 2 * t * y1 + 3 * mt * t ** 2 * y2 + t ** 3 * y3,
  };
}

export default function GraphCanvas({
  nodes,
  edges,
  selected,
  impact,
  onSelect,
  focusTrigger,
}: {
  nodes: XNode[];
  edges: Edge[];
  selected: XNode | null;
  impact: { direct?: string[]; downstream?: string[] } | null;
  onSelect: (n: XNode) => void;
  focusTrigger?: number;
}) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const [mode, setMode] = useState<LayoutMode>("flow");
  const [showLabels, setShowLabels] = useState(true);
  const [offsets, setOffsets] = useState<Record<string, { x: number; y: number }>>({});
  const [view, setView] = useState({ x: 40, y: 40, k: 1 });
  const [draggingNode, setDraggingNode] = useState<{ id: string; sx: number; sy: number; ox: number; oy: number; moved: boolean } | null>(null);
  const [panning, setPanning] = useState<{ sx: number; sy: number; vx: number; vy: number } | null>(null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);

  const basePos = useMemo(() => computePositions(nodes, edges, mode), [nodes, edges, mode]);

  const pos = useMemo(() => {
    const m = new Map<string, { x: number; y: number }>();
    for (const n of nodes) {
      const b = basePos.get(n.id) || { x: 0, y: 0 };
      const o = offsets[n.id];
      m.set(n.id, o ? { x: b.x + o.x, y: b.y + o.y } : b);
    }
    return m;
  }, [nodes, basePos, offsets]);

  const bounds = useMemo(() => {
    if (!nodes.length) return { minX: 0, minY: 0, maxX: 600, maxY: 400 };
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const p of pos.values()) {
      minX = Math.min(minX, p.x);
      minY = Math.min(minY, p.y);
      maxX = Math.max(maxX, p.x + NODE_W);
      maxY = Math.max(maxY, p.y + NODE_H);
    }
    return { minX: minX - 40, minY: minY - 40, maxX: maxX + 40, maxY: maxY + 40 };
  }, [nodes.length, pos]);

  const fitView = useCallback(() => {
    const el = wrapRef.current;
    if (!el || !nodes.length) return;
    const cw = el.clientWidth || 800;
    const ch = el.clientHeight || 500;
    const bw = Math.max(100, bounds.maxX - bounds.minX);
    const bh = Math.max(100, bounds.maxY - bounds.minY);
    const k = Math.max(0.28, Math.min(1.15, Math.min((cw - 64) / bw, (ch - 88) / bh)));
    const x = (cw - bw * k) / 2 - bounds.minX * k;
    const y = (ch - bh * k) / 2 - bounds.minY * k + 8;
    setView({ x, y, k });
  }, [bounds, nodes.length]);

  useEffect(() => {
    fitView();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes.length, mode]);

  // Center on explicitly selected node from explorer
  useEffect(() => {
    if (!focusTrigger || !selected || !wrapRef.current) return;
    const p = pos.get(selected.id);
    if (!p) return;
    const cw = wrapRef.current.clientWidth || 800;
    const ch = wrapRef.current.clientHeight || 500;
    const k = Math.max(0.85, view.k);
    setView({
      x: cw / 2 - (p.x + NODE_W / 2) * k,
      y: ch / 2 - (p.y + NODE_H / 2) * k,
      k,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusTrigger]);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const handleWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const factor = e.deltaY < 0 ? 1.1 : 0.91;
      setView(v => {
        const nk = Math.max(0.25, Math.min(2.4, v.k * factor));
        const wx = (mx - v.x) / v.k;
        const wy = (my - v.y) / v.k;
        return { x: mx - wx * nk, y: my - wy * nk, k: nk };
      });
    };
    el.addEventListener("wheel", handleWheel, { passive: false });
    return () => el.removeEventListener("wheel", handleWheel);
  }, []);

  function onCanvasPointerDown(e: React.PointerEvent<SVGSVGElement>) {
    if ((e.target as HTMLElement).closest?.("[data-node='1']")) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setPanning({ sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y });
  }

  function onCanvasPointerMove(e: React.PointerEvent<SVGSVGElement>) {
    if (draggingNode) {
      const dx = (e.clientX - draggingNode.sx) / view.k;
      const dy = (e.clientY - draggingNode.sy) / view.k;
      const moved = draggingNode.moved || Math.hypot(dx, dy) > 4;
      setDraggingNode({ ...draggingNode, moved });
      setOffsets(prev => ({ ...prev, [draggingNode.id]: { x: draggingNode.ox + dx, y: draggingNode.oy + dy } }));
      return;
    }
    if (panning) {
      setView(v => ({ ...v, x: panning.vx + (e.clientX - panning.sx), y: panning.vy + (e.clientY - panning.sy) }));
    }
  }

  function onCanvasPointerUp(e: React.PointerEvent<SVGSVGElement>) {
    if (draggingNode) {
      if (!draggingNode.moved) {
        const hit = nodes.find(n => n.id === draggingNode.id);
        if (hit) onSelect(hit);
      }
      setDraggingNode(null);
    }
    if (panning) {
      try { e.currentTarget.releasePointerCapture(e.pointerId); } catch { /* ignore */ }
      setPanning(null);
    }
  }

  function zoomBy(factor: number) {
    const el = wrapRef.current;
    const cw = el?.clientWidth || 800;
    const ch = el?.clientHeight || 500;
    const mx = cw / 2;
    const my = ch / 2;
    setView(v => {
      const nk = Math.max(0.25, Math.min(2.4, v.k * factor));
      const wx = (mx - v.x) / v.k;
      const wy = (my - v.y) / v.k;
      return { x: mx - wx * nk, y: my - wy * nk, k: nk };
    });
  }

  const direct = useMemo(() => new Set(impact?.direct || []), [impact]);
  const down = useMemo(() => new Set(impact?.downstream || []), [impact]);
  const hasFocus = Boolean(selected || hoveredId);
  const focusId = selected?.id || hoveredId;

  function isEdgeHot(e: Edge) {
    if (!focusId) return false;
    return e.source_node === focusId || e.target_node === focusId || (selected ? direct.has(e.source_node) : false);
  }

  // Minimap geometry
  const mmW = 152, mmH = 92;
  const bw = Math.max(100, bounds.maxX - bounds.minX);
  const bh = Math.max(100, bounds.maxY - bounds.minY);
  const mmScale = Math.min((mmW - 16) / bw, (mmH - 16) / bh);
  const mmOX = (mmW - bw * mmScale) / 2 - bounds.minX * mmScale;
  const mmOY = (mmH - bh * mmScale) / 2 - bounds.minY * mmScale;

  return (
    <div ref={wrapRef} className="relative h-full w-full overflow-hidden bg-[#F4F3EF] select-none">
      {/* Subtle architectural dot grid background */}
      <div
        className="pointer-events-none absolute inset-0"
        style={{
          backgroundImage: "radial-gradient(#CBD5E1 1px, transparent 1px)",
          backgroundSize: `${Math.max(14, 24 * view.k)}px ${Math.max(14, 24 * view.k)}px`,
          backgroundPosition: `${view.x}px ${view.y}px`,
        }}
      />

      {/* Floating top-left toolbar */}
      <div className="absolute left-3 top-3 z-20 flex flex-wrap items-center gap-1.5 rounded-lg border border-slate-300/80 bg-white/95 p-1 shadow-[0_4px_16px_-6px_rgba(15,23,42,0.16)] backdrop-blur">
        {(["flow", "radial", "grid"] as LayoutMode[]).map(m => (
          <button
            key={m}
            type="button"
            onClick={() => { setMode(m); setOffsets({}); }}
            className={`rounded px-2.5 py-1 font-mono text-[10.5px] font-semibold uppercase tracking-wider transition-colors ${
              mode === m ? "bg-[#1E293B] text-white" : "text-[#475569] hover:bg-slate-100"
            }`}
          >
            {m}
          </button>
        ))}
        <span className="mx-0.5 h-4 w-px bg-slate-200" />
        <button
          type="button"
          onClick={() => setShowLabels(s => !s)}
          title="Toggle relationship labels"
          className={`flex items-center gap-1 rounded px-2 py-1 text-[11px] font-semibold transition-colors ${
            showLabels ? "bg-[#F0FDFA] text-[#0F766E]" : "text-[#475569] hover:bg-slate-100"
          }`}
        >
          <Tag size={12} weight="bold" /> Links
        </button>
        <button
          type="button"
          onClick={() => { setOffsets({}); fitView(); }}
          title="Reset layout and fit view"
          className="flex items-center gap-1 rounded px-2 py-1 text-[11px] font-semibold text-[#475569] hover:bg-slate-100"
        >
          <ArrowsInSimple size={12} weight="bold" /> Reset
        </button>
        <span className="mx-0.5 h-4 w-px bg-slate-200" />
        <button type="button" onClick={() => zoomBy(0.84)} aria-label="Zoom out" className="rounded p-1 text-[#475569] hover:bg-slate-100">
          <MagnifyingGlassMinus size={14} weight="bold" />
        </button>
        <span className="tnum w-10 text-center font-mono text-[10.5px] font-semibold text-[#1E293B]">
          {Math.round(view.k * 100)}%
        </span>
        <button type="button" onClick={() => zoomBy(1.19)} aria-label="Zoom in" className="rounded p-1 text-[#475569] hover:bg-slate-100">
          <MagnifyingGlassPlus size={14} weight="bold" />
        </button>
        <button type="button" onClick={fitView} aria-label="Fit to screen" title="Fit all objects" className="rounded p-1 text-[#475569] hover:bg-slate-100">
          <ArrowsOut size={14} weight="bold" />
        </button>
      </div>

      {/* Main interactive SVG viewport */}
      <svg
        className={`h-full w-full ${panning ? "cursor-grabbing" : "cursor-grab"}`}
        onPointerDown={onCanvasPointerDown}
        onPointerMove={onCanvasPointerMove}
        onPointerUp={onCanvasPointerUp}
        onPointerLeave={onCanvasPointerUp}
        role="img"
        aria-label="Interactive business operating graph"
      >
        <defs>
          <filter id="node-shadow" x="-15%" y="-15%" width="130%" height="145%">
            <feDropShadow dx="0" dy="2" stdDeviation="3" floodColor="#0F172A" floodOpacity="0.08" />
          </filter>
          <filter id="node-shadow-sel" x="-20%" y="-20%" width="140%" height="155%">
            <feDropShadow dx="0" dy="4" stdDeviation="7" floodColor="#0D9488" floodOpacity="0.28" />
          </filter>
          <marker id="arr-idle" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="#94A3B8" />
          </marker>
          <marker id="arr-teal" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
            <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="#0D9488" />
          </marker>
          <marker id="arr-red" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
            <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="#DC2626" />
          </marker>
          <marker id="arr-amber" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
            <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="#D97706" />
          </marker>
        </defs>

        <g transform={`translate(${view.x},${view.y}) scale(${view.k})`}>
          {/* Edges layer */}
          {edges.map(e => {
            const a = pos.get(e.source_node);
            const b = pos.get(e.target_node);
            if (!a || !b) return null;

            const leftToRight = b.x >= a.x;
            const x0 = leftToRight ? a.x + NODE_W : a.x;
            const y0 = a.y + NODE_H / 2;
            const x3 = leftToRight ? b.x : b.x + NODE_W;
            const y3 = b.y + NODE_H / 2;
            const dist = Math.max(48, Math.abs(x3 - x0) * 0.48);
            const c1x = leftToRight ? x0 + dist : x0 - dist;
            const c2x = leftToRight ? x3 - dist : x3 + dist;
            const d = `M ${x0} ${y0} C ${c1x} ${y0}, ${c2x} ${y3}, ${x3} ${y3}`;

            const hot = isEdgeHot(e);
            const isRed = Boolean(selected && (e.target_node === selected.id ? false : direct.has(e.target_node) && e.source_node === selected.id));
            const isAmber = Boolean(selected && down.has(e.target_node) && !isRed);
            const stroke = isRed ? "#DC2626" : isAmber ? "#D97706" : hot ? "#0D9488" : "#94A3B8";
            const marker = isRed ? "url(#arr-red)" : isAmber ? "url(#arr-amber)" : hot ? "url(#arr-teal)" : "url(#arr-idle)";
            const op = hasFocus && !hot && !isRed && !isAmber ? 0.22 : 1;
            const mid = cubicMidpoint(x0, y0, c1x, y0, c2x, y3, x3, y3);
            const pillW = Math.max(44, e.type.length * 6.4 + 14);

            return (
              <g key={e.id} opacity={op} style={{ transition: "opacity 160ms ease" }}>
                <path
                  d={d}
                  fill="none"
                  stroke={stroke}
                  strokeWidth={hot || isRed || isAmber ? 2.1 : 1.4}
                  markerEnd={marker}
                />
                {(hot || isRed) && (
                  <path
                    d={d}
                    fill="none"
                    stroke={isRed ? "#FCA5A5" : "#5EEAD4"}
                    strokeWidth={1.6}
                    strokeDasharray="6 6"
                  >
                    <animate attributeName="stroke-dashoffset" from="24" to="0" dur="1.1s" repeatCount="indefinite" />
                  </path>
                )}
                {showLabels && (
                  <g transform={`translate(${mid.x},${mid.y})`}>
                    <rect
                      x={-pillW / 2}
                      y={-9}
                      width={pillW}
                      height={18}
                      rx={9}
                      fill={hot || isRed || isAmber ? "#1E293B" : "#FFFFFF"}
                      stroke={hot || isRed || isAmber ? stroke : "#CBD5E1"}
                      strokeWidth={1}
                    />
                    <text
                      textAnchor="middle"
                      y={3.5}
                      fontSize="9.5"
                      fontWeight="600"
                      fontFamily="var(--font-mono), monospace"
                      fill={hot || isRed || isAmber ? "#F8FAFC" : "#475569"}
                    >
                      {e.type}
                    </text>
                  </g>
                )}
              </g>
            );
          })}

          {/* Nodes layer */}
          {nodes.map(n => {
            const p = pos.get(n.id);
            if (!p) return null;
            const meta = TYPE_META[n.type] || DEFAULT_META;
            const isSel = selected?.id === n.id;
            const isDirect = direct.has(n.id);
            const isDown = down.has(n.id) && !isDirect;
            const isHov = hoveredId === n.id;
            const dimmed = selected && !isSel && !isDirect && !isDown && !edges.some(e => (e.source_node === selected.id && e.target_node === n.id) || (e.target_node === selected.id && e.source_node === n.id));
            const border = isSel ? "#0D9488" : isDirect ? "#DC2626" : isDown ? "#D97706" : isHov ? "#64748B" : "#CBD5E1";
            const conf = Math.round(((n.confidence ?? 1) as number) * 100);
            const confColor = conf >= 85 ? "#0D9488" : conf >= 60 ? "#D97706" : "#DC2626";
            const propEntries = Object.entries(n.properties || {})
              .filter(([, v]) => typeof v !== "object" && v !== null && v !== "")
              .slice(0, 2);

            return (
              <g
                key={n.id}
                data-node="1"
                transform={`translate(${p.x},${p.y})`}
                opacity={dimmed ? 0.34 : 1}
                style={{ cursor: draggingNode?.id === n.id ? "grabbing" : "pointer", transition: "opacity 160ms ease" }}
                filter={isSel ? "url(#node-shadow-sel)" : "url(#node-shadow)"}
                onMouseEnter={() => setHoveredId(n.id)}
                onMouseLeave={() => setHoveredId(h => (h === n.id ? null : h))}
                onPointerDown={e => {
                  e.stopPropagation();
                  const o = offsets[n.id] || { x: 0, y: 0 };
                  setDraggingNode({ id: n.id, sx: e.clientX, sy: e.clientY, ox: o.x, oy: o.y, moved: false });
                }}
                tabIndex={0}
                role="button"
                aria-label={`${n.type} ${n.name}`}
                onKeyDown={ev => { if (ev.key === "Enter") onSelect(n); }}
              >
                {/* Main card body */}
                <rect
                  width={NODE_W}
                  height={NODE_H}
                  rx={8}
                  fill={isSel ? "#F0FDFA" : isDirect ? "#FEF2F2" : isDown ? "#FFFBEB" : "#FFFFFF"}
                  stroke={border}
                  strokeWidth={isSel ? 2 : isDirect || isDown ? 1.8 : 1.1}
                />
                {/* Left class stripe */}
                <path
                  d={`M 0 8 Q 0 0 8 0 L 4 0 L 4 ${NODE_H} L 8 ${NODE_H} Q 0 ${NODE_H} 0 ${NODE_H - 8} Z`}
                  fill={isSel ? "#0D9488" : isDirect ? "#DC2626" : meta.color}
                />
                {/* Ports */}
                <circle cx={0} cy={NODE_H / 2} r={3.5} fill="#FFFFFF" stroke={border} strokeWidth={1.3} />
                <circle cx={NODE_W} cy={NODE_H / 2} r={3.5} fill="#FFFFFF" stroke={border} strokeWidth={1.3} />

                {/* Type icon badge */}
                <rect x={14} y={11} width={20} height={20} rx={5} fill={meta.bg} stroke={meta.color} strokeOpacity={0.3} strokeWidth={1} />
                <text x={24} y={24.5} textAnchor="middle" fontSize="10" fontWeight="700" fontFamily="var(--font-mono), monospace" fill={meta.color}>
                  {meta.glyph}
                </text>

                {/* Type eyebrow + compact multi-source badge + confidence */}
                <text x={41} y={20} fontSize="9.2" fontWeight="700" letterSpacing="0.05em" fill="#475569">
                  {(() => {
                    const ABBR: Record<string, string> = {
                      postgresql: "PG",
                      shopify: "SHOP",
                      zoho_crm: "ZOHO",
                      stripe: "STRIPE",
                      hubspot: "HS",
                      salesforce: "SFDC",
                    };
                    const sys = ((n as any).source_systems || []).map((s: string) => ABBR[s] || s.toUpperCase());
                    const label = sys.length ? `${n.type} · ${sys.join("+")}` : n.type;
                    return label.toUpperCase().slice(0, 23);
                  })()}
                </text>
                <circle cx={NODE_W - 38} cy={17} r={3} fill={confColor} />
                <text x={NODE_W - 31} y={20} fontSize="9.5" fontWeight="600" fontFamily="var(--font-mono), monospace" fill="#475569">
                  {conf}%
                </text>

                {/* Entity name */}
                <text x={14} y={44} fontSize="13" fontWeight="600" fill="#1E293B">
                  {n.name.length > 22 ? n.name.slice(0, 21) + "…" : n.name}
                </text>

                {/* Hairline divider + live KPI strip */}
                <line x1={12} y1={52} x2={NODE_W - 12} y2={52} stroke="#E2E8F0" strokeWidth={1} />
                {propEntries.length > 0 ? (
                  <text x={14} y={67} fontSize="10" fontFamily="var(--font-mono), monospace" fill="#475569">
                    {propEntries
                      .map(([k, v]) => `${k.replace(/_/g, " ")} ${typeof v === "number" ? v.toLocaleString() : String(v)}`)
                      .join(" · ")
                      .slice(0, 31)}
                  </text>
                ) : (
                  <text x={14} y={67} fontSize="9.5" fontFamily="var(--font-mono), monospace" fill="#94A3B8">
                    {(n as any).level || "INFERRED"} · id {n.id.slice(0, 8)}
                  </text>
                )}

                {/* Blast radius pill */}
                {isDirect && (
                  <g transform={`translate(${NODE_W - 56}, -9)`}>
                    <rect width={50} height={16} rx={8} fill="#DC2626" />
                    <text x={25} y={11} textAnchor="middle" fontSize="8.5" fontWeight="700" fill="#FFFFFF">
                      DIRECT
                    </text>
                  </g>
                )}
                {isDown && (
                  <g transform={`translate(${NODE_W - 62}, -9)`}>
                    <rect width={56} height={16} rx={8} fill="#D97706" />
                    <text x={28} y={11} textAnchor="middle" fontSize="8.5" fontWeight="700" fill="#FFFFFF">
                      RIPPLE
                    </text>
                  </g>
                )}
              </g>
            );
          })}
        </g>
      </svg>

      {/* Corner Minimap */}
      <div className="pointer-events-none absolute bottom-10 right-3 hidden overflow-hidden rounded-lg border border-slate-300/80 bg-white/90 shadow-md backdrop-blur sm:block" style={{ width: mmW, height: mmH }}>
        <svg width={mmW} height={mmH}>
          {edges.map(e => {
            const a = pos.get(e.source_node);
            const b = pos.get(e.target_node);
            if (!a || !b) return null;
            return (
              <line
                key={e.id}
                x1={(a.x + NODE_W / 2) * mmScale + mmOX}
                y1={(a.y + NODE_H / 2) * mmScale + mmOY}
                x2={(b.x + NODE_W / 2) * mmScale + mmOX}
                y2={(b.y + NODE_H / 2) * mmScale + mmOY}
                stroke="#CBD5E1"
                strokeWidth={0.8}
              />
            );
          })}
          {nodes.map(n => {
            const p = pos.get(n.id);
            if (!p) return null;
            const meta = TYPE_META[n.type] || DEFAULT_META;
            return (
              <rect
                key={n.id}
                x={p.x * mmScale + mmOX}
                y={p.y * mmScale + mmOY}
                width={Math.max(4, NODE_W * mmScale)}
                height={Math.max(3, NODE_H * mmScale)}
                rx={1}
                fill={selected?.id === n.id ? "#0D9488" : direct.has(n.id) ? "#DC2626" : meta.color}
              />
            );
          })}
        </svg>
      </div>

      {/* Bottom telemetry bar */}
      <div className="absolute inset-x-0 bottom-0 flex h-7 items-center justify-between border-t border-slate-200 bg-white/95 px-3 font-mono text-[10.5px] text-[#475569] backdrop-blur">
        <div className="flex items-center gap-3">
          <span><b className="text-[#1E293B]">{nodes.length}</b> objects</span>
          <span><b className="text-[#1E293B]">{edges.length}</b> links</span>
          <span className="hidden sm:inline">layout: <b className="uppercase text-[#1E293B]">{mode}</b></span>
        </div>
        <div className="truncate">
          {selected ? (
            <span>Selected: <b className="text-[#0F766E]">{selected.name}</b> ({selected.type})</span>
          ) : (
            <span>Drag canvas to pan · Scroll to zoom · Drag any object to reposition</span>
          )}
        </div>
      </div>
    </div>
  );
}
