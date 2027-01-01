"""System endpoints: health, readiness, metrics, compliance audit export, sync."""
from __future__ import annotations

import csv
import hmac
import io
import json
from fastapi import APIRouter, Depends, HTTPException, Header, Query, Request
from fastapi.responses import Response as _Resp

from ..core.config import settings
from ..core.tenant import get_ctx, get_user_record
from ..core import audit as auditlog
from ..core import http_cache as hc
from ..core import roles as RBAC
from ..core import versions as ver
from ..core import observability as obs
from ..core.store import backend, list_all

router = APIRouter(tags=["system"])


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def _require_metrics_auth(request: Request, authorization: str = Header(default=""), x_api_key: str = Header(default="")) -> None:
    """Protect /metrics & /metrics/prometheus with either METRICS_TOKEN or Admin/Owner auth."""
    tok = (settings.METRICS_TOKEN or "").strip()
    if tok and authorization.startswith("Bearer ") and hmac.compare_digest(authorization[7:].strip(), tok):
        return
    ctx = get_ctx(request, authorization=authorization, x_api_key=x_api_key)
    u = get_user_record(ctx)
    RBAC.require(u, "admin.write")


def _humanized_audit_rows(ctx: dict, limit: int, offset: int) -> list[dict]:
    rows = auditlog.list_for_tenant(ctx, limit + offset)[offset:offset + limit]
    scenarios = {s["id"]: s.get("name", s["id"][:8]) for s in list_all("scenarios", ctx)}
    workflows = {w["id"]: w.get("title", w["id"][:8]) for w in list_all("workflows", ctx)}
    tasks = {t["id"]: t.get("title", t["id"][:8]) for t in list_all("tasks", ctx)}
    nodes = {n["id"]: f"{n.get('name')} ({n.get('type')})" for n in list_all("nodes", ctx)}
    integrations = {c["id"]: c.get("name", c.get("provider_name", c["id"][:8])) for c in list_all("integrations", ctx)}
    formulas = {f["id"]: f.get("target", f["id"][:8]) for f in list_all("formulas", ctx)}
    out = []
    for a in rows:
        res = str(a.get("resource") or "")
        if ":" in res:
            p, rid = res.split(":", 1)
            if p == "scenario":
                res = f"scenario '{scenarios.get(rid, rid[:8])}'"
            elif p == "workflow":
                res = f"workflow '{workflows.get(rid, rid[:8])}'"
            elif p == "task":
                res = f"task '{tasks.get(rid, rid[:8])}'"
            elif p == "node":
                res = nodes.get(rid, f"node {rid[:8]}")
            elif p == "integration":
                res = f"connector '{integrations.get(rid, rid[:8])}'"
            elif p == "formula":
                res = f"formula '{formulas.get(rid, rid[:8])}'"
        out.append({**a, "resource": res})
    return out


@router.get("/audit")
def audit(ctx: dict = Depends(get_ctx), limit: int = 100, offset: int = 0):
    u = get_user_record(ctx)
    RBAC.require(u, "admin.write")
    limit = max(1, min(int(limit or 100), 500))
    offset = max(0, int(offset or 0))
    return _humanized_audit_rows(ctx, limit, offset)


@router.get("/audit/export")
def audit_export(format: str = Query("csv"), limit: int = Query(1000), ctx: dict = Depends(get_ctx)):
    """SOC2 / enterprise compliance export of tenant audit log (Owner/Admin only)."""
    u = get_user_record(ctx)
    RBAC.require(u, "admin.write")
    limit = max(1, min(int(limit or 1000), 5000))
    rows = _humanized_audit_rows(ctx, limit, 0)
    fmt = (format or "csv").strip().lower()
    if fmt == "json":
        payload = json.dumps({"tenant_id": ctx["tenant_id"], "count": len(rows), "events": rows}, indent=2, default=str)
        return _Resp(
            content=payload,
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="bx-nexus-audit-log.json"'},
        )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["timestamp", "email", "user_id", "action", "resource", "before", "after", "metadata"])
    for r in rows:
        writer.writerow([
            r.get("timestamp", ""),
            r.get("email", ""),
            r.get("user_id", ""),
            r.get("action", ""),
            r.get("resource", ""),
            json.dumps(r.get("before"), default=str) if r.get("before") is not None else "",
            json.dumps(r.get("after"), default=str) if r.get("after") is not None else "",
            json.dumps(r.get("metadata"), default=str) if r.get("metadata") is not None else "",
        ])
    return _Resp(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="bx-nexus-audit-log.csv"'},
    )


@router.get("/metrics")
def metrics(request: Request, authorization: str = Header(default=""), x_api_key: str = Header(default="")):
    _require_metrics_auth(request, authorization, x_api_key)
    try:
        from ..services import graph_mirror as _mirror
        neo = _mirror.status()
    except Exception:
        neo = {"enabled": False}
    return {"store_backend": backend(), "neo4j_mirror": neo, **obs.snapshot()}


@router.get("/metrics/prometheus")
def metrics_prometheus(request: Request, authorization: str = Header(default=""), x_api_key: str = Header(default="")):
    _require_metrics_auth(request, authorization, x_api_key)
    data, ctype = obs.prometheus_bytes()
    return _Resp(content=data, media_type=ctype)


@router.get("/ontology")
def ontology():
    from ..core.ontology import describe
    return describe()


@router.get("/sync")
def sync(request: Request, since_version: int = Query(0), limit: int = Query(50), ctx: dict = Depends(get_ctx)):
    cur = ver.current_version(ctx)
    versions_list = ver.list_versions(ctx)
    new_versions = [v for v in versions_list if v.get("version", 0) > since_version]
    limit = max(1, min(int(limit or 50), 200))
    delta = {"full_sync_required": True}
    since_snap = ver.get_version(ctx, since_version) if since_version > 0 else None
    cur_snap = None
    if since_snap is not None:
        cur_row = ver.get_version(ctx, cur)
        cur_snap = (cur_row or {}).get("snapshot", {}) if cur_row else {}
    if since_snap is not None and cur_snap is not None:
        old_snap = since_snap.get("snapshot", {})
        old_nodes = {n.get("id") for n in old_snap.get("nodes", []) if n.get("id")}
        cur_nodes = {n.get("id") for n in cur_snap.get("nodes", []) if n.get("id")}
        old_edges = {e.get("id") for e in old_snap.get("edges", []) if e.get("id")}
        cur_edges = {e.get("id") for e in cur_snap.get("edges", []) if e.get("id")}
        old_by_id = {n.get("id"): n for n in old_snap.get("nodes", []) if n.get("id")}
        cur_by_id = {n.get("id"): n for n in cur_snap.get("nodes", []) if n.get("id")}
        nodes_modified = sum(
            1 for nid in (old_nodes & cur_nodes)
            if _canonical(old_by_id[nid]) != _canonical(cur_by_id[nid])
        )
        old_by_id_e = {e.get("id"): e for e in old_snap.get("edges", []) if e.get("id")}
        cur_by_id_e = {e.get("id"): e for e in cur_snap.get("edges", []) if e.get("id")}
        edges_modified = sum(
            1 for eid in (old_edges & cur_edges)
            if _canonical(old_by_id_e[eid]) != _canonical(cur_by_id_e[eid])
        )
        delta = {
            "nodes": {"added": len(cur_nodes - old_nodes), "removed": len(old_nodes - cur_nodes), "modified": nodes_modified},
            "edges": {"added": len(cur_edges - old_edges), "removed": len(old_edges - cur_edges), "modified": edges_modified},
        }
    # Security fix: only Owner/Admin may receive tenant audit trail inside /sync
    u = get_user_record(ctx)
    recent = auditlog.list_for_tenant(ctx, limit) if RBAC.can(u.get("role", "Viewer"), "admin.write") else []
    body = {
        "tenant_id": ctx["tenant_id"],
        "current_graph_version": cur,
        "since_version": since_version,
        "up_to_date": since_version >= cur,
        "versions": new_versions,
        "delta": delta,
        "recent_audit": recent,
    }
    return hc.json_response(request, ctx["tenant_id"], cur, body)
