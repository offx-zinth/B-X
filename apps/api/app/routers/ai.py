from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from ..core.tenant import get_ctx, get_user_record
from ..core.store import delete as sdelete, get as sget, insert, list_all, update
from ..core import audit as auditlog
from ..core import roles as RBAC
from ..services import ai_orchestrator as ai
from ..services.ai import agent as ai_agent
from ..services.ai import tools as ai_tools
from ..services import llm as llm

router = APIRouter(prefix="/ai", tags=["ai"])


def _user(ctx: dict) -> dict:
    return get_user_record(ctx)


def _can_write_formula(ctx: dict) -> bool:
    try:
        u = get_user_record(ctx)
        return bool(u and RBAC.can(u.get("role", "Viewer"), "formula.write"))
    except Exception:
        return False


class Ask(BaseModel):
    question: str
    selected_node_id: str = ""
    use_llm: bool = True
    conversation_id: str = ""


class ConversationCreate(BaseModel):
    title: str = "New Investigation"


class ToolArgs(BaseModel):
    args: dict = {}


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


@router.get("/conversations")
def list_conversations(ctx: dict = Depends(get_ctx), limit: int = 30):
    rows = list_all("conversations", ctx)
    rows.sort(key=lambda r: r.get("updated_at") or r.get("created_at") or "", reverse=True)
    out = []
    for c in rows[:max(1, min(int(limit or 30), 100))]:
        msgs = c.get("messages") or []
        out.append({
            "id": c["id"],
            "title": c.get("title") or "Investigation",
            "message_count": len(msgs),
            "last_message": (msgs[-1].get("content", "")[:120] if msgs else ""),
            "created_at": c.get("created_at"),
            "updated_at": c.get("updated_at"),
        })
    return out


@router.post("/conversations")
def create_conversation(b: ConversationCreate, ctx: dict = Depends(get_ctx)):
    now = _now_iso()
    rec = insert("conversations", ctx, {
        "title": (b.title or "New Investigation").strip()[:120],
        "user_id": ctx.get("user_id", ""),
        "messages": [],
        "created_at": now,
        "updated_at": now,
    })
    return rec


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: str, ctx: dict = Depends(get_ctx)):
    c = sget("conversations", ctx, conv_id)
    if not c:
        raise HTTPException(404, "conversation not found")
    return c


@router.delete("/conversations/{conv_id}")
def delete_conversation(conv_id: str, ctx: dict = Depends(get_ctx)):
    c = sget("conversations", ctx, conv_id)
    if not c:
        raise HTTPException(404, "conversation not found")
    u = _user(ctx)
    if c.get("user_id") != ctx.get("user_id") and not RBAC.can(RBAC.role_of(u), "admin.write"):
        raise HTTPException(403, "only the conversation owner or an Admin/Owner can delete this conversation")
    sdelete("conversations", ctx, conv_id)
    return {"deleted": True, "id": conv_id}


@router.get("/tools")
def tools(ctx: dict = Depends(get_ctx)):
    """Registered AI tools with their JSON schemas."""
    return [{"name": t.name, "description": t.description, "parameters": t.parameters}
            for t in ai_tools.registry()]


@router.get("/status")
def status(
    request: Request,
    authorization: str = Header(default=""),
    x_api_key: str = Header(default=""),
):
    """Which provider/model is active, and whether it is live or deterministic."""
    st = llm.status()
    authed = False
    if authorization or x_api_key or request.cookies.get("access_token"):
        try:
            get_ctx(request, authorization, x_api_key)
            authed = True
        except Exception:
            authed = False
    if authed:
        return st
    return {
        "provider": st.get("provider"),
        "model": st.get("model"),
        "live": st.get("live"),
        "deterministic_fallback": st.get("deterministic_fallback"),
    }


@router.get("/models")
def models(ctx: dict = Depends(get_ctx)):
    """Models exposed by the active provider (empty for the offline client)."""
    return {"provider": llm.status()["provider"], "models": llm.list_models()}


@router.post("/ask")
def ask(b: Ask, ctx: dict = Depends(get_ctx)):
    """Copilot entry point.

    Uses the configured LLM (Gemini/Gemma by default) with real tool calling.
    Deterministic engine results are attached so the UI keeps rendering the
    causal explanation. If no LLM is configured the deterministic path runs —
    the product never depends on the model being present.
    """
    from ..core import ratelimit as _rl
    import os as _os
    if b.use_llm and not _rl.allow(ctx.get("tenant_id", "")):
        # Over budget: deterministic fallback cascade instead of a 429.
        return {**_deterministic_answer(b.question, ctx), "degraded": True,
                "rate_limited": True,
                "note": "LLM budget exceeded for this tenant; deterministic answer returned."}
    if b.use_llm and (not _os.environ.get("PYTEST_CURRENT_TEST") or _os.environ.get("XRAY_ENFORCE_QUOTA") == "1"):
        from . import billing as _billing
        _billing.record_ai_usage(ctx)
    if not b.use_llm or not b.question.strip():
        return _deterministic_answer(b.question, ctx)

    # Load persisted multi-turn conversation history when conversation_id is provided
    conv = sget("conversations", ctx, b.conversation_id) if b.conversation_id else None
    history = list((conv or {}).get("messages") or [])

    res = ai_agent.ask(ctx, b.question, selected_node_id=b.selected_node_id, history=history)
    auditlog.record(ctx, "ai.ask", "ai:copilot",
                    after={"provider": res["provider"], "tools": res["steps"][:8],
                           "grounded": res["grounding"]["fully_grounded"]})

    # Attach the rich deterministic payload the frontend renders.
    extra = _enrich(b.question, ctx)
    extra.update({"answer": res["answer"], "provider": res["provider"],
                  "model": res["model"], "llm_status": res["llm_status"],
                  "tool_calls": res["tool_calls"], "grounding": res["grounding"],
                  "context": res["context"], "error": res["error"],
                  "degraded": res.get("degraded", False)})
    if res["recovered_error"]:
        extra["recovered_error"] = str(res["recovered_error"])[:200]
    if res["steps"]:
        extra.setdefault("steps", res["steps"])

    # Persist turn into conversation thread (auto-creates if conversation_id was "new")
    now = _now_iso()
    if conv is None and b.conversation_id == "new":
        conv = insert("conversations", ctx, {
            "title": b.question.strip()[:72],
            "user_id": ctx.get("user_id", ""),
            "messages": [],
            "created_at": now,
            "updated_at": now,
        })
    if conv is not None:
        msgs = list(conv.get("messages") or [])
        msgs.append({"role": "user", "content": b.question, "timestamp": now})
        msgs.append({
            "role": "assistant",
            "content": res["answer"],
            "provider": res["provider"],
            "model": res["model"],
            "tool_calls": res["tool_calls"],
            "grounding": res["grounding"],
            "timestamp": _now_iso(),
        })
        title = conv.get("title") or b.question.strip()[:72]
        if title == "New Investigation" and b.question.strip():
            title = b.question.strip()[:72]
        update("conversations", ctx, conv["id"], {"title": title, "messages": msgs[-50:], "updated_at": _now_iso()})
        extra["conversation_id"] = conv["id"]

    return extra


def _deterministic_answer(question: str, ctx: dict) -> dict:
    """Tool-derived answer with no LLM involved (LLM removed => still works)."""
    q = (question or "").lower()
    if "supplier" in q and any(w in q for w in ("lose", "disappear", "largest", "fail", "stop")):
        sups = [n for n in list_all("nodes", ctx) if n["type"].lower() == "supplier"]
        target = max(sups, key=lambda n: float((n.get("properties") or {}).get("capacity", 0))) if sups else None
        if not target:
            return {"answer": "No Supplier nodes yet. Upload supplier data first.",
                    "steps": [], "provider": "deterministic"}
        dep = ai.find_dependencies(ctx, target["id"])
        changes = [{"target": "Supplier.capacity", "value": 0}]
        res = ai.run_simulation(ctx, changes, duration_days=14)
        expl = ai.explain_simulation(ctx, changes, res, subject=target.get("name", "supplier"))
        return {"steps": ["query_graph: largest supplier", "find_dependencies",
                          "run_simulation cap=0", "compare vs baseline"],
                "supplier": target, "impact": dep, "simulation": res,
                "explanation": expl, "answer": ai.narrate(expl),
                "provider": "deterministic", "grounding": {"fully_grounded": True,
                                                            "ungrounded_refs": []}}
    if "bottleneck" in q:
        return {"answer": "Top bottlenecks by dependency fan-out.",
                "provider": "deterministic", **ai.find_bottlenecks(ctx)}
    if "risk" in q:
        return {"answer": "Structural risks from deterministic scan.",
                "provider": "deterministic", **ai.find_risks(ctx)}
    if "optim" in q:
        return {"answer": "Ranked interventions (proposals only).",
                "provider": "deterministic", **ai.optimize(ctx, question)}
    if "formula" in q or "fulfill" in q or "revenue" in q or "backlog" in q or "capacity" in q:
        p = ai.propose_formula(ctx, question)
        if _can_write_formula(ctx):
            saved = insert("formulas", ctx, {**p, "created_by": "ai", "level": "AI_SUGGESTED"})
            auditlog.record(ctx, "ai.propose_formula", f"formula:{saved['id']}", after={"target": saved["target"]})
        else:
            saved = {**p, "created_by": "ai", "level": "AI_SUGGESTED", "read_only": True}
        return {"answer": "AI GENERATED FORMULA — review [Apply/Edit/Reject].",
                "proposal": saved, "provider": "deterministic"}
    hits = ai.query_graph(ctx, question)
    if not hits["hits"]:
        return {"answer": "That information is unavailable in the current graph.",
                "provider": "deterministic", **hits}
    return {"answer": f"Found {len(hits['hits'])} matching nodes.",
            "provider": "deterministic", **hits}


def _enrich(question: str, ctx: dict) -> dict:
    """Deterministic extras the UI renders (explanation, deltas, impact)."""
    q = (question or "").lower()
    out: dict = {}
    if "supplier" in q and any(w in q for w in ("lose", "disappear", "largest", "fail", "stop")):
        sups = [n for n in list_all("nodes", ctx) if n["type"].lower() == "supplier"]
        if sups:
            target = max(sups, key=lambda n: float((n.get("properties") or {}).get("capacity", 0)))
            changes = [{"target": "Supplier.capacity", "value": 0}]
            res = ai.run_simulation(ctx, changes, duration_days=14)
            out["supplier"] = target
            out["impact"] = ai.find_dependencies(ctx, target["id"])
            out["simulation"] = res
            out["explanation"] = ai.explain_simulation(ctx, changes, res,
                                                       subject=target.get("name", "supplier"))
    if "bottleneck" in q:
        out.update(ai.find_bottlenecks(ctx))
    if "risk" in q:
        out.update(ai.find_risks(ctx))
    if "optim" in q:
        out.update(ai.optimize(ctx, question))
    if "formula" in q and any(w in q for w in ("create", "propose", "add", "build", "draft", "define", "write", "suggest")):
        p = ai.propose_formula(ctx, question)
        if _can_write_formula(ctx):
            saved = insert("formulas", ctx, {**p, "created_by": "ai", "level": "AI_SUGGESTED"})
            auditlog.record(ctx, "ai.propose_formula", f"formula:{saved['id']}", after={"target": saved["target"]})
            out["proposal"] = saved
        else:
            out["proposal"] = {**p, "created_by": "ai", "level": "AI_SUGGESTED", "read_only": True}
    return out


@router.get("/search/semantic")
def search_semantic(q: str, k: int = 10, ctx: dict = Depends(get_ctx)):
    """Semantic node search: pgvector when available, in-memory fallback.

    Deterministic hash embeddings (no network) rank nodes by cosine distance
    to the query. Content-addressed index refresh keeps repeat queries cheap.
    """
    from ..services import search as sem
    nodes = list_all("nodes", ctx)
    return {"query": q, "hits": sem.search(ctx, q, nodes, k=max(1, min(k, 50)))}


@router.post("/optimize")
def optimize(b: Ask, ctx: dict = Depends(get_ctx)):
    RBAC.require(_user(ctx), "simulation.write")
    out = ai.optimize(ctx, b.question)
    auditlog.record(ctx, "ai.optimize", "ai:optimize", after={"goal": b.question})
    return out


@router.post("/ask/stream")
def ask_stream(b: Ask, ctx: dict = Depends(get_ctx)):
    """Server-Sent Events: streams reasoning steps, tool calls, answer deltas."""
    from fastapi.responses import StreamingResponse
    from ..core import ratelimit as _rl
    import json as _json

    if not _rl.allow(ctx.get("tenant_id", "")):
        raise HTTPException(429, "LLM rate limit exceeded for this tenant; retry shortly.")
    import os as _os
    if not _os.environ.get("PYTEST_CURRENT_TEST") or _os.environ.get("XRAY_ENFORCE_QUOTA") == "1":
        from . import billing as _billing
        _billing.record_ai_usage(ctx)

    conv = sget("conversations", ctx, b.conversation_id) if b.conversation_id and b.conversation_id != "new" else None
    history = list((conv or {}).get("messages") or [])

    def _gen():
        for ev in ai_agent.ask_stream(ctx, b.question, selected_node_id=b.selected_node_id, history=history):
            if ev.get("type") == "done" and conv is not None:
                now = _now_iso()
                msgs = list(conv.get("messages") or [])
                msgs.append({"role": "user", "content": b.question, "timestamp": now})
                msgs.append({
                    "role": "assistant",
                    "content": ev.get("answer", ""),
                    "provider": ev.get("provider"),
                    "model": ev.get("model"),
                    "tool_calls": ev.get("tool_calls", []),
                    "timestamp": now,
                })
                update("conversations", ctx, conv["id"], {"messages": msgs[-50:], "updated_at": now})
            yield f"data: {_json.dumps(ev, default=str)}\n\n"
    auditlog.record(ctx, "ai.ask.stream", "ai:copilot", after={"question": b.question[:200]})
    return StreamingResponse(_gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/report")
def report(ctx: dict = Depends(get_ctx)):
    return ai.generate_report(ctx)


@router.post("/tools/{name}")
def call_tool(name: str, b: ToolArgs, ctx: dict = Depends(get_ctx)):
    if name not in ai_tools.tool_names():
        return {"error": f"unknown tool {name}", "tools": ai_tools.tool_names()}
    return ai_tools.invoke(name, b.args, ctx)


@router.get("/forecast-models")
def forecast_models(ctx: dict = Depends(get_ctx)):
    from ..services import forecast as fc
    return {"models": fc.list_models()}
