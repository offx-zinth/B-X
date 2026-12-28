from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from ..core.tenant import get_ctx
from ..core.store import delete as sdelete, insert, list_all, get, update
from ..core import audit as auditlog
from ..core import roles as RBAC
from ..core import versions as ver
from ..core import http_cache as hc
from ..services import compiler as comp
from ..services import provenance as prov

router = APIRouter(prefix="/graph", tags=["graph"])

class NodeIn(BaseModel):
    type: str; name: str; properties: dict = {}; state: str = "active"; confidence: float = 1.0
class EdgeIn(BaseModel):
    source_node: str; target_node: str; type: str; properties: dict = {}; formula: str | None = None
class NodePatch(BaseModel):
    name: str | None = None; properties: dict | None = None; state: str | None = None


def _user(ctx: dict) -> dict:
    from ..core.store import get_user
    from fastapi import HTTPException
    u = get_user(ctx.get("tenant_id", ""), ctx.get("user_id", ""))
    if not u:
        raise HTTPException(401, "unknown user")
    return u


@router.post("/nodes")
def create_node(b: NodeIn, ctx: dict = Depends(get_ctx)):
    RBAC.require(_user(ctx), "graph.write")
    if not b.type.strip() or not b.name.strip():
        raise HTTPException(400, "type and name required")
    try:
        from ..core.ontology import normalize_kind
        kind = normalize_kind((b.properties or {}).get("kind", "Entity"))
    except Exception:
        kind = "Entity"
    props = dict(b.properties or {}); props["kind"] = kind
    rec = insert("nodes", ctx, {**b.model_dump(), "properties": props, "level": "USER_DEFINED",
                                "provenance": [prov.attach("console", method="manual", level="USER_DEFINED")]})
    auditlog.record(ctx, "graph.node.create", f"node:{rec['id']}", after={"type": b.type, "name": b.name})
    try:
        from ..services import graph_mirror as _mirror
        _mirror.mirror_node(ctx.get("tenant_id", ""), rec)
    except Exception:
        pass
    return rec

@router.get("/nodes")
def nodes(request: Request, ctx: dict = Depends(get_ctx), limit: int = 500, offset: int = 0):
    rows = list_all("nodes", ctx)
    limit = max(1, min(int(limit or 500), 2500)); offset = max(0, int(offset or 0))
    payload = rows[offset:offset + limit]
    return hc.json_response(request, ctx["tenant_id"], ver.current_version(ctx), payload)

@router.get("/nodes/{node_id}")
def get_node(node_id: str, ctx: dict = Depends(get_ctx)):
    n = get("nodes", ctx, node_id)
    if not n: raise HTTPException(404, "node not found")
    edges = [e for e in list_all("edges", ctx) if e["source_node"] == node_id or e["target_node"] == node_id]
    formulas = [f for f in list_all("formulas", ctx) if n["type"] in f.get("target", "")]
    return {"node": n, "provenance": prov.explain(n), "edges": edges,
            "formulas": formulas}

@router.patch("/nodes/{node_id}")
def update_node(node_id: str, b: NodePatch, ctx: dict = Depends(get_ctx)):
    RBAC.require(_user(ctx), "graph.write")
    before = get("nodes", ctx, node_id)
    if not before: raise HTTPException(404, "node not found")
    patch = {k: v for k, v in b.model_dump().items() if v is not None}
    after = update("nodes", ctx, node_id, patch)
    auditlog.record(ctx, "graph.node.update", f"node:{node_id}", before=before, after=patch)
    ver.snapshot(ctx, source="graph.node.update")
    return after


@router.delete("/nodes/{node_id}")
def delete_node(node_id: str, ctx: dict = Depends(get_ctx)):
    RBAC.require(_user(ctx), "graph.write")
    before = get("nodes", ctx, node_id)
    if not before:
        raise HTTPException(404, "node not found")
    removed_edges = 0
    for e in list_all("edges", ctx):
        if e.get("source_node") == node_id or e.get("target_node") == node_id:
            if sdelete("edges", ctx, e["id"]):
                removed_edges += 1
    sdelete("nodes", ctx, node_id)
    auditlog.record(ctx, "graph.node.delete", f"node:{node_id}", before={"type": before.get("type"), "name": before.get("name"), "removed_edges": removed_edges})
    ver.snapshot(ctx, source="graph.node.delete")
    return {"deleted": True, "id": node_id, "removed_edges": removed_edges}


@router.delete("/edges/{edge_id}")
def delete_edge(edge_id: str, ctx: dict = Depends(get_ctx)):
    RBAC.require(_user(ctx), "graph.write")
    before = get("edges", ctx, edge_id)
    if not before:
        raise HTTPException(404, "edge not found")
    sdelete("edges", ctx, edge_id)
    auditlog.record(ctx, "graph.edge.delete", f"edge:{edge_id}", before={"source": before.get("source_node"), "target": before.get("target_node"), "type": before.get("type")})
    ver.snapshot(ctx, source="graph.edge.delete")
    return {"deleted": True, "id": edge_id}

@router.post("/edges")
def create_edge(b: EdgeIn, ctx: dict = Depends(get_ctx)):
    RBAC.require(_user(ctx), "graph.write")
    if not get("nodes", ctx, b.source_node) or not get("nodes", ctx, b.target_node): raise HTTPException(400, "unknown node")
    try:
        from ..core.ontology import validate_edge_type, classify_edge
        etype = validate_edge_type(b.type)
        family = classify_edge(etype)
    except ValueError as e:
        raise HTTPException(400, str(e))
    rec = insert("edges", ctx, {**b.model_dump(), "type": etype, "level": "USER_DEFINED",
                                "properties": {**(b.properties or {}), "family": family}})
    auditlog.record(ctx, "graph.edge.create", f"edge:{rec['id']}",
                     after={"source": b.source_node, "target": b.target_node, "type": etype})
    ver.snapshot(ctx, source="graph.edge.create")
    try:
        from ..services import graph_mirror as _mirror
        _mirror.mirror_edge(ctx.get("tenant_id", ""), rec)
    except Exception:
        pass
    return rec

@router.get("/edges")
def edges(request: Request, ctx: dict = Depends(get_ctx), limit: int = 1000, offset: int = 0):
    rows = list_all("edges", ctx)
    limit = max(1, min(int(limit or 1000), 5000)); offset = max(0, int(offset or 0))
    payload = rows[offset:offset + limit]
    return hc.json_response(request, ctx["tenant_id"], ver.current_version(ctx), payload)

@router.get("/impact/{node_id}")
def impact(node_id: str, ctx: dict = Depends(get_ctx)):
    if not get("nodes", ctx, node_id): raise HTTPException(404, "node not found")
    from ..services import traversal as trav
    return trav.full_impact(node_id, ctx.get("tenant_id", ""), list_all("edges", ctx))

@router.get("/neighbors/{node_id}")
def neighbors(node_id: str, ctx: dict = Depends(get_ctx)):
    if not get("nodes", ctx, node_id): raise HTTPException(404, "node not found")
    return comp.get_neighbors(node_id, list_all("edges", ctx))

@router.get("/trace")
def trace(source: str, target: str, ctx: dict = Depends(get_ctx)):
    if not get("nodes", ctx, source) or not get("nodes", ctx, target):
        raise HTTPException(404, "unknown node")
    return comp.trace_path(source, target, list_all("edges", ctx))


@router.get("/ontology")
def ontology(ctx: dict = Depends(get_ctx)):
    from ..core.ontology import describe
    return describe()

@router.get("/export")
def export_graph(request: Request, version: int | None = None, ctx: dict = Depends(get_ctx)):
    from ..core import versions as _ver
    vrow = _ver.get_version(ctx, version) if version is not None else None
    if version is not None and vrow is None:
        raise HTTPException(404, "version not found")
    if vrow is None:
        # current version
        cur = _ver.current_version(ctx)
        if cur:
            vrow = _ver.get_version(ctx, cur)
    if vrow is not None:
        gv = vrow.get("version", 0)
        snap = vrow.get("snapshot") or {}
        nodes = sorted(snap.get("nodes", []), key=lambda x: str(x.get("id", "")))
        edges = sorted(snap.get("edges", []), key=lambda x: str(x.get("id", "")))
        formulas = sorted(snap.get("formulas", []), key=lambda x: str(x.get("id", "")))
        exported_at = vrow.get("created_at")
    else:
        gv = 0
        nodes = sorted(list_all("nodes", ctx), key=lambda x: str(x.get("id", "")))
        edges = sorted(list_all("edges", ctx), key=lambda x: str(x.get("id", "")))
        formulas = sorted(list_all("formulas", ctx), key=lambda x: str(x.get("id", "")))
        exported_at = None
    stable = {"version": gv, "nodes": nodes, "edges": edges, "formulas": formulas}
    ch = hc.content_hash(stable)
    etag = hc.compute_etag(ctx["tenant_id"], gv, stable)
    nm = hc.maybe_not_modified(request, etag)
    if nm is not None:
        return nm
    body = {
        "tenant_id": ctx["tenant_id"],
        "graph_version": gv,
        "exported_at": exported_at,
        "content_hash": ch,
        "nodes": nodes,
        "edges": edges,
        "formulas": formulas,
    }
    return hc.json_response(request, ctx["tenant_id"], gv, body, etag_payload=stable)


@router.get("/versions")
def versions(ctx: dict = Depends(get_ctx)): return ver.list_versions(ctx)

@router.get("/versions/{v}")
def version_one(v: int, ctx: dict = Depends(get_ctx)):
    r = ver.get_version(ctx, v)
    if not r: raise HTTPException(404, "version not found")
    return r
