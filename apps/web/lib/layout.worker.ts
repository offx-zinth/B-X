// Web Worker: offloads layered DAG layout so pan/zoom never drops frames.
// Inlined (no imports) so Next.js bundles it standalone.
type LayoutNode = { id: string };
type LayoutEdge = { source_node: string; target_node: string };

function computeLayout(nodes: LayoutNode[], edges: LayoutEdge[]) {
  const ids = new Set(nodes.map(n => n.id));
  const indeg = new Map(nodes.map(n => [n.id, 0]));
  const adj = new Map<string, string[]>();
  for (const e of edges) {
    if (!ids.has(e.source_node) || !ids.has(e.target_node)) continue;
    adj.set(e.source_node, [...(adj.get(e.source_node) || []), e.target_node]);
    indeg.set(e.target_node, (indeg.get(e.target_node) || 0) + 1);
  }
  const depth = new Map<string, number>();
  const seeds = nodes.filter(n => (indeg.get(n.id) || 0) === 0).map(n => n.id);
  if (seeds.length === 0 && nodes.length) seeds.push(nodes[0].id);
  seeds.forEach(id => depth.set(id, 0));
  const q = [...seeds];
  let guard = 0;
  const maxOps = Math.max(256, nodes.length * 12);
  while (q.length && guard < maxOps) {
    guard += 1;
    const cur = q.shift()!;
    const curD = depth.get(cur) || 0;
    if (curD >= nodes.length) continue;
    for (const nxt of adj.get(cur) || []) {
      const d = curD + 1;
      if (d > (depth.get(nxt) ?? -1) && d < nodes.length) {
        depth.set(nxt, d);
        q.push(nxt);
      }
    }
  }
  nodes.forEach(n => { if (!depth.has(n.id)) depth.set(n.id, 0); });
  const layers = new Map<number, string[]>();
  for (const n of nodes) {
    const d = depth.get(n.id) || 0;
    layers.set(d, [...(layers.get(d) || []), n.id]);
  }
  const W = 220, H = 120, X0 = 60, Y0 = 60;
  const pos: Record<string, { x: number; y: number }> = {};
  let maxX = 640, maxY = 320;
  for (const [d, arr] of [...layers.entries()].sort((a, b) => a[0] - b[0])) {
    arr.forEach((id, i) => {
      const p = { x: X0 + d * W, y: Y0 + i * H };
      pos[id] = p;
      if (p.x + 220 > maxX) maxX = p.x + 220;
      if (p.y + 120 > maxY) maxY = p.y + 120;
    });
  }
  return { pos, w: maxX, h: maxY };
}

self.onmessage = (ev: MessageEvent) => {
  const { nodes, edges, seq } = ev.data || {};
  try {
    const layout = computeLayout(nodes || [], edges || []);
    (self as any).postMessage({ seq, layout });
  } catch (e) {
    (self as any).postMessage({ seq, error: String(e) });
  }
};
