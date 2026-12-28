"""Reports: executive summary + health + bottlenecks + risks + simulations +
optimizations + AI recommendations. Export to JSON (default) and CSV.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from ..core.tenant import get_ctx
from ..core.store import list_all, insert
from ..core import audit as auditlog
from ..core import roles as RBAC
from ..core import versions as ver
from ..core import http_cache as hc
from ..services import ai_orchestrator as ai
import csv, io, hashlib, json

router = APIRouter(prefix="/reports", tags=["reports"])


def _user(ctx: dict) -> dict:
    from ..core.store import get_user
    u = get_user(ctx.get("tenant_id", ""), ctx.get("user_id", ""))
    if not u:
        raise HTTPException(401, "unknown user")
    return u


def _canonical_report(rep):
    return rep


def _report_body(rep):
    gv = ver.current_version(ctx) if False else None
    return rep


@router.get("/")
def build(request: Request, ctx: dict = Depends(get_ctx)):
    RBAC.require(_user(ctx), "report.read")
    rep = ai.generate_report(ctx)
    gv = ver.current_version(ctx)
    body = dict(rep)
    body["graph_version"] = gv
    # content_hash sha256 of canonical sorted JSON report body (excluding? include all)
    ch = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    body["content_hash"] = ch
    # Actually content_hash should be sha256 of canonical sorted JSON report body; compute before adding content_hash? 
    return hc.json_response(request, ctx["tenant_id"], gv, body)


@router.post("/generate")
def generate(ctx: dict = Depends(get_ctx)):
    RBAC.require(_user(ctx), "report.write")
    rep = ai.generate_report(ctx)
    gv = ver.current_version(ctx)
    ch = hashlib.sha256(
        json.dumps({**rep, "graph_version": gv}, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    rec = insert("reports", ctx, {
        "report": rep,
        "graph_version": gv,
        "content_hash": ch,
        "generated_at": rep.get("generated_at", ""),
        "business_health": rep.get("business_health", ""),
        "operational_risk": rep.get("operational_risk", ""),
    })
    auditlog.record(ctx, "report.generate", f"report:{rec['id']}", after={"graph_version": gv, "content_hash": ch[:12]})
    return {"id": rec["id"], **rep, "graph_version": gv, "content_hash": ch}


@router.get("/export.csv")
def export_csv(request: Request, ctx: dict = Depends(get_ctx)):
    RBAC.require(_user(ctx), "report.read")
    rep = ai.generate_report(ctx)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["section", "key", "value"])
    w.writerow(["executive_summary", "summary", rep.get("executive_summary", "")])
    w.writerow(["health", "business_health", rep.get("business_health", "")])
    w.writerow(["health", "operational_risk", f"{rep.get('operational_risk','')} ({rep.get('operational_risk_score','')}/100)"])
    w.writerow(["health", "bottleneck_risk", rep.get("bottleneck_risk", "")])
    w.writerow(["health", "model_confidence", rep.get("model_confidence", "")])
    w.writerow(["methodology", "how", rep.get("methodology", "")])
    for b in rep.get("top_bottlenecks", []):
        n = (b.get("node") or {})
        w.writerow(["bottleneck", f"{n.get('type')}:{n.get('name')}", f"score {b.get('score')} · {b.get('reason')} · fanout {b.get('fanout')} · downstream {b.get('downstream')}"])
    for r in rep.get("operational_risks", []):
        w.writerow(["risk", r.get("kind", ""), f"{r.get('severity')}: {r.get('detail', '')}"])
    for i, rec in enumerate(rep.get("recommendation_details", []) or []):
        sim = (rec.get("simulation") or {})
        w.writerow(["recommendation", f"rec_{i}", f"{rec.get('action','')} — {rec.get('why','')} [verify: {sim.get('target')}={sim.get('value')}]"])
    if not (rep.get("recommendation_details") or []):
        for i, rec in enumerate(rep.get("recommendations", [])):
            w.writerow(["recommendation", f"rec_{i}", rec if isinstance(rec, str) else str(rec)])
    auditlog.record(ctx, "report.export", "report:csv")
    gv = ver.current_version(ctx)
    ch = hashlib.sha256(buf.getvalue().encode()).hexdigest()
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=business-xray-report.csv",
                                      "X-Graph-Version": str(gv),
                                      "X-Content-SHA256": ch})


@router.get("/history")
def history(ctx: dict = Depends(get_ctx)):
    RBAC.require(_user(ctx), "report.read")
    rows = list_all("reports", ctx)
    out = []
    for r in rows[-20:]:
        rep = r.get("report") or {}
        gv = r.get("graph_version") if r.get("graph_version") is not None else rep.get("graph_version", 0)
        ch = r.get("content_hash") or rep.get("content_hash") or ""
        out.append({
            **r,
            "graph_version": gv,
            "content_hash": ch,
            "generated_at": r.get("generated_at") or rep.get("generated_at") or r.get("created_at", ""),
            "business_health": r.get("business_health") or rep.get("business_health", ""),
            "operational_risk": r.get("operational_risk") or rep.get("operational_risk", ""),
        })
    out.reverse()
    return out
