"""AI agent: tool-calling loop over the deterministic graph engine.

Contract (spec sections 20-21, 29, 41):
- The model may ONLY learn facts by calling registered tools.
- The model is given a bounded, graph-aware context — never the whole graph.
- Answers are grounded: if the model cites a `Type.property` that no tool
  returned, the citation is flagged and the claim is dropped.
- If a provider errors, we fall back to the deterministic client so the user
  still gets a tool-derived answer, explicitly labelled.
"""
from __future__ import annotations
import json
import re
import time
from ...core import versions as ver
from ...core.store import list_all
from .. import llm
from ..llm.base import LLMResponse
from . import tools as tool_registry

REF_RE = re.compile(r"\b([A-Z][A-Za-z0-9_]*)\.([a-z_][A-Za-z0-9_]*)\b")

SYSTEM = """You are the Business X-Ray copilot. You operate an executable operational graph of a real company.

ABSOLUTE RULES
1. The graph is the source of truth. You have NO independent knowledge of this company.
2. Every factual claim must come from a tool result. Never state a number, node, formula or relationship you did not receive from a tool.
3. NEVER compute business values yourself. Any Type.property that has a formula (Production.capacity, Order.fulfillable, Order.backlog, Revenue.total, Cost.production, Margin.total, Inventory.available) is computed by the engine. Read it with get_metric, or get it from a simulation. Do not do arithmetic on inputs to derive an output.
4. If the information is not available, say plainly that it is unavailable and name the tool that came up empty. Never guess or estimate.
5. Reference metrics as Type.property exactly as returned by tools.
6. Never claim a change was applied. create_formula returns a PENDING proposal; scenario tools create drafts. Say approval is required.
7. Keep answers concise and specific to this company. No generic management advice.
8. Answer directly. Do not narrate internal deliberation; never open with "the tool
   provided" or "looking at the formulas" — state the finding instead.

HOW TO WORK
- For ANY question about Revenue, Unpaid Balance / AR / Receivables / Open Invoices, Gross Margin / Costs, or Stock Cover / Inventory Buffer, ALWAYS call `get_financial_ledger` first. Its totals are the canonical reconciled single source of truth shown on Dashboard, Analytics, and the Graph Inspector — cite its exact dollar amounts, customer names, and invoice/material line-item proof. Never quote raw `Customer.balance` alone when open invoices or receivables exist.
- Locate entities with query_graph before analysing them.
- To READ a formula-computed metric, call get_metric (or list_metrics to see what exists). Do not re-derive it.
- Use find_dependencies to establish blast radius, then run_simulation or explain_simulation for quantified impact.
- Cite the formula (target = expression) when explaining WHY something changed.
- Prefer explain_simulation for "what happens if" questions: it returns the full causal chain.
- Format answers cleanly using concise Markdown (short headings or bold labels and clean bullet lists with exact values and line-item proof).
- Write for an executive audience: cite customer names, invoice numbers (e.g. H9VKAWKV-0001), product names, and dollar/day totals directly — never paste internal database UUIDs or raw internal JSON field paths like `unpaid_ar.highest_customer` into your reply."""


def build_context(ctx: dict, question: str, max_nodes: int | None = None,
                  selected_node_id: str = "") -> dict:
    """Bounded, hybrid graph-aware context. Never the whole graph.

    Hybrid retrieval:
    - Exact structural context: 1-hop and 2-hop neighbors of the selected node.
    - Semantic vector search over node descriptions (pgvector-compatible,
      in-memory fallback) for graphs too large to rank lexically.
    - Lexical ranking for the remainder (keyword overlap).
    """
    from ...core.config import settings
    from .. import search as sem
    limit = max_nodes or min(settings.LLM_MAX_CONTEXT_NODES, 25)
    nodes = list_all("nodes", ctx)
    formulas = list_all("formulas", ctx)
    edges = list_all("edges", ctx)
    ql = (question or "").lower()
    terms = {w for w in re.findall(r"[a-z]{3,}", ql)}

    semantic_scores: dict[str, float] = {}
    if len(nodes) > limit:
        for hit in sem.search(ctx, question, nodes, k=limit):
            semantic_scores[hit["id"]] = float(hit.get("score", 0))

    structural_ids: set[str] = set()
    if selected_node_id:
        adj: dict[str, set[str]] = {}
        for e in edges:
            s, t = e.get("source_node"), e.get("target_node")
            if s and t:
                adj.setdefault(s, set()).add(t)
                adj.setdefault(t, set()).add(s)
        hop1 = adj.get(selected_node_id, set())
        hop2: set[str] = set()
        for nid in hop1:
            hop2.update(adj.get(nid, set()))
        structural_ids = ({selected_node_id} | hop1 | hop2) - {selected_node_id}
        # cap structural expansion so a hub node cannot blow the budget
        structural_ids = set(list(structural_ids)[:limit])

    def relevance(n):
        score = 0
        hay = f"{n.get('type','')} {n.get('name','')}".lower()
        for t in terms:
            if t in hay:
                score += 1
        score += semantic_scores.get(n.get("id", ""), 0.0) * 5
        if n.get("id") in structural_ids:
            score += 10  # structural exact match outranks lexical
        return score

    ranked = sorted(nodes, key=relevance, reverse=True)
    keep = ranked[:limit]
    # Guarantee structural neighbors are included even with low lexical score.
    if structural_ids:
        by_id = {n["id"]: n for n in nodes}
        for sid in structural_ids:
            if sid in by_id and all(k["id"] != sid for k in keep):
                if len(keep) >= limit:
                    keep = keep[:-1]
                keep.append(by_id[sid])
    ids = {n["id"] for n in keep}
    from .. import ledger as ledger_svc
    led = ledger_svc.compute_ledger(nodes, edges)
    top_ar = led["unpaid_ar"].get("highest_customer")
    crit_stock = led["stock_cover"].get("critical_item")
    ledger_summary = {
        "booked_revenue": led["kpis"]["total_revenue"],
        "collected_revenue": led["kpis"]["paid_revenue"],
        "unpaid_ar": led["kpis"]["unpaid_ar"],
        "overdue_ar": led["kpis"]["overdue_ar"],
        "highest_unpaid_customer": (
            f"{top_ar['customer_name']} (${top_ar['total_unpaid']:,.2f})" if top_ar else None
        ),
        "gross_margin": led["kpis"]["gross_margin"],
        "margin_pct": led["kpis"]["margin_pct"],
        "min_stock_cover_days": led["kpis"]["min_stock_cover_days"],
        "critical_stock_item": (
            f"{crit_stock['name']} ({crit_stock['days_of_cover']}d)"
            if crit_stock and crit_stock.get("days_of_cover") is not None
            else (crit_stock["name"] if crit_stock else None)
        ),
    }
    return {
        "tenant": ctx.get("tenant_id"),
        "graph_version": ver.current_version(ctx),
        "graph_counts": {"nodes": len(nodes), "edges": len(edges), "formulas": len(formulas)},
        "reconciled_ledger": ledger_summary,
        "active_formulas": [
            {"target": f.get("target"), "expression": f.get("expression"),
             "dependencies": f.get("dependencies", [])}
            for f in formulas if f.get("status") in ("approved", "active")
        ][:limit],
        "node_types": sorted({n.get("type") for n in nodes if n.get("type")}),
        "relevant_nodes": [
            {"id": n["id"][:8], "type": n.get("type"), "name": n.get("name"),
             "props": {k: v for k, v in (n.get("properties") or {}).items()
                       if isinstance(v, (int, float, str, bool)) and k not in ("examples", "external_id")}}
            for n in keep
        ],
        "edges_among_relevant": [
            f"{e.get('source_node', '')[:8]}-{e.get('type', 'links')}->{e.get('target_node', '')[:8]}"
            for e in edges
            if e.get("source_node") in ids and e.get("target_node") in ids
        ][:40],
        "truncated": len(nodes) > limit,
    }


_NOT_A_REF = {"Type.property", "Node.property", "type.property", "JSON.object"}


def _ground(text: str, facts: set[str]) -> dict:
    """Verify Type.property citations in free text against known facts.

    Known facts come from tool results AND the bounded context we supplied —
    a formula legitimately names its own operands, so citing one is not
    fabrication. Anything else is flagged.
    """
    cited = {f"{a}.{b}" for a, b in REF_RE.findall(text or "")}
    cited = {c for c in cited if c not in _NOT_A_REF
             and not c.endswith(".property") and not c.endswith(".id")}
    ungrounded = sorted(c for c in cited if c not in facts)
    return {"cited_refs": sorted(cited), "grounded_refs": sorted(c for c in cited if c in facts),
            "ungrounded_refs": ungrounded,
            "fully_grounded": not ungrounded}


def _collect_refs(obj, acc: set[str]) -> None:
    """Harvest every Type.property and node id that a tool result contains."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k.count(".") == 1 and k not in acc:
                acc.add(k)
            _collect_refs(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            _collect_refs(v, acc)
    elif isinstance(obj, str) and "." in obj:
        for a, b in REF_RE.findall(obj):
            acc.add(f"{a}.{b}")


def ask(ctx: dict, question: str, selected_node_id: str = "",
        max_rounds: int | None = None, history: list[dict] | None = None) -> dict:
    from ...core.config import settings
    client = llm.build_client()
    rounds_cap = max_rounds or settings.LLM_MAX_TOOL_ROUNDS
    specs = tool_registry.registry()
    context = build_context(ctx, question, selected_node_id=selected_node_id)

    messages: list[dict] = []
    # Include bounded multi-turn conversation history (last 8 turns) so follow-ups retain context.
    for h in (history or [])[-8:]:
        h_role = h.get("role")
        h_content = str(h.get("content") or "").strip()
        if h_role in ("user", "assistant") and h_content:
            messages.append({"role": h_role, "content": h_content[:2500]})

    user_msg = {
        "role": "user",
        "content": (
            f"Question: {question}\n\n"
            f"GRAPH CONTEXT (top {len(context['relevant_nodes'])} of {context['graph_counts']['nodes']} nodes)\n"
            f"{json.dumps(context, separators=(',', ':'), default=str)[:1800]}\n"
            + (f"Selected node: {selected_node_id}\n" if selected_node_id else "")
            + "Call tools as needed, then answer concisely citing exact values."
        ),
    }
    messages.append(user_msg)

    trace: list[dict] = []
    # Facts the model may cite: everything we legitimately supplied in the
    # bounded context, plus anything tools return during the run.
    facts: set[str] = set()
    _collect_refs(context, facts)
    last_error = None
    answer = ""
    used_provider = client.name
    used_model = client.model
    called: set[str] = set()
    results: list[dict] = []
    failures = 0
    degraded = False

    for round_idx in range(max(1, rounds_cap)):
        try:
            # On tight-ITPM providers (e.g. Groq free tier 7000 ITPM), once tools have
            # already returned data, omit redundant tool schemas on the synthesis round
            # so a full multi-round turn uses ~2,500 tokens total instead of ~7,500.
            round_specs = [] if (client.name == "groq" and len(trace) >= 1) else specs
            resp = client.generate(messages, round_specs, system=SYSTEM)
        except Exception as e:  # provider SDK raised instead of returning
            resp = LLMResponse(provider=client.name, model=client.model,
                               error=f"{type(e).__name__}: {e}")
        if not resp.ok:
            last_error = resp.error
            failures += 1
            if client.name != "deterministic" and failures < 3:
                wait_s = min(2 ** failures, 8)
                m_wait = re.search(r"try again in (\d+(?:\.\d+)?)s", str(resp.error or ""))
                if m_wait:
                    wait_s = min(float(m_wait.group(1)) + 0.5, 10.0)
                time.sleep(wait_s)
                continue
            if client.name != "deterministic":
                # Give up on the live provider: degrade explicitly so the user
                # still gets a tool-derived answer, and say so.
                from ..llm.deterministic import DeterministicClient
                client = DeterministicClient()
                used_provider = "deterministic (fallback)"
                used_model = client.model
                degraded = True
                continue
            break

        if resp.tool_calls:
            # Emit spec-compliant OpenAI tool_calls + role:"tool" messages so Groq/OpenAI/Qwen3
            # execute multi-round tool loops cleanly without HTTP 400 or looping.
            serialized_calls = []
            for idx, call in enumerate(resp.tool_calls):
                cid = call.id or f"call_{len(trace)}_{idx}"
                call.id = cid
                serialized_calls.append({
                    "id": cid,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(call.args or {}, default=str),
                    },
                })
            messages.append({
                "role": "assistant",
                "content": resp.text or "",
                "tool_calls": serialized_calls,
            })
            for call in resp.tool_calls:
                sig = f"{call.name}:{json.dumps(call.args, sort_keys=True, default=str)}"
                if sig in called:
                    trace.append({"tool": call.name, "args": call.args, "ok": True,
                                  "summary": "skipped (duplicate call)"})
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": call.name,
                        "content": json.dumps({"note": "duplicate call suppressed; reuse the earlier result"}),
                    })
                    continue
                called.add(sig)
                result = tool_registry.invoke(call.name, call.args, ctx)
                _collect_refs(result, facts)
                if isinstance(result, dict):
                    result = {**result, "__tool__": call.name}
                results.append(result)
                trace.append({"tool": call.name, "args": call.args,
                              "ok": "error" not in result,
                              "summary": _summarize(call.name, result)})
                clean_res = _compact_tool_result(result)
                messages.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "name": call.name,
                    "content": json.dumps(clean_res, separators=(",", ":"), default=str)[:2400],
                })
            continue

        answer = resp.text.strip()
        break

    if not answer and trace and client.name == "deterministic":
        answer = _compose_from_trace(trace, facts, results)

    answer = _sanitize(answer)
    grounding = _ground(answer, facts) if answer else {"fully_grounded": True,
                                                       "ungrounded_refs": [],
                                                       "cited_refs": [], "grounded_refs": []}
    if not grounding["fully_grounded"] and answer:
        # Programmatic guardrail: redact ungrounded sentences before delivery,
        # then disclose what was removed (hallucinated text never ships as fact).
        redacted, removed = _redact_ungrounded(answer, grounding["ungrounded_refs"])
        if redacted.strip():
            answer = redacted + ("\n\n[Grounding: removed ungrounded references: "
                                 + ", ".join(removed) + "]" if removed else "")
        else:
            answer = (answer + "\n\n[Grounding notice: the following references were not found in "
                      "tool results and are excluded: "
                      + ", ".join(grounding["ungrounded_refs"]) + "]")

    return {
        "answer": answer or "Unable to answer from the available graph data.",
        "provider": used_provider,
        "model": used_model,
        "llm_status": llm.status(),
        "tool_calls": trace,
        "steps": [f"{t['tool']}" for t in trace],
        "grounding": grounding,
        "context": {"graph_version": context["graph_version"],
                    "nodes_in_context": len(context["relevant_nodes"]),
                    "truncated": context["truncated"]},
        # A provider failure is only reported when it actually degraded the
        # response. A transient error that a retry recovered from is not.
        "error": last_error if degraded else None,
        "degraded": degraded,
        "recovered_error": (last_error if (last_error and not degraded) else None),
    }


def _summarize(name: str, result: dict) -> str:
    if "error" in result:
        return str(result["error"])[:160]
    if name == "run_simulation":
        return f"{len(result.get('deltas', {}))} metrics changed"
    if name == "explain_simulation":
        return f"{len(result.get('explanation', {}).get('metrics_changed', []))} metrics, " \
               f"{len(result.get('explanation', {}).get('affected_nodes', []))} nodes affected"
    if name == "query_graph":
        return f"{len(result.get('hits', []))} matches of {result.get('total_nodes', 0)} nodes"
    if name == "find_dependencies":
        return f"{result.get('affected_count', 0)} downstream, {result.get('upstream_count', 0)} upstream"
    if name == "find_bottlenecks":
        return f"{len(result.get('bottlenecks', []))} bottlenecks"
    if name == "find_risks":
        return f"{len(result.get('risks', []))} risks"
    if name == "get_metric":
        return f"{result.get('ref')}: {result.get('value') if result.get('available') else 'unavailable'}"
    if name == "create_formula":
        return f"pending proposal {result.get('proposal', {}).get('target')}"
    if name == "suggest_optimization":
        return f"{len(result.get('options', []))} options"
    if name == "get_financial_ledger":
        k = result.get("kpis") or {}
        top = (result.get("unpaid_ar") or {}).get("highest_customer")
        top_str = f", top AR {top['customer_name']} (${top['total_unpaid']:,.0f})" if top else ""
        return (
            f"rev ${k.get('total_revenue', 0):,.0f}, AR ${k.get('unpaid_ar', 0):,.0f}"
            f"{top_str}, margin {k.get('margin_pct', 0)}%"
        )
    if name == "generate_report":
        return "report generated"
    return "ok"


# Open-weight models sometimes echo the system rules or narrate their own
# reasoning. Strip that deterministically so the user sees only the finding.
_META_PREFIXES = (
    "the user asked", "the user wants", "i must ", "i need to ", "i should ",
    "according to the absolute rules", "according to rule", "let me ",
    "looking at the ", "based on the tool", "the tool provided",
    "the provided tools", "note: the graph context", "in this scenario, the",
    "first, i", "now, i", "next, i",
)
_META_RE = re.compile(r"(?im)^\s*(?:[-*]\s*)?(?:" + "|".join(re.escape(p) for p in _META_PREFIXES) + r").*$")


def _sanitize(text: str) -> str:
    """Remove echoed rules, <think> reasoning tags, and internal deliberation from the final answer."""
    if not text:
        return ""
    cleaned = re.sub(r"<think>.*?</think>\s*", "", text, flags=re.DOTALL | re.IGNORECASE)
    cleaned = _META_RE.sub("", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned or text.strip()


def _redact_ungrounded(answer: str, ungrounded: list[str]) -> tuple[str, list[str]]:
    """Drop sentences citing ungrounded refs. Returns (redacted, removed_refs)."""
    if not ungrounded:
        return answer, []
    sentences = re.split(r"(?<=[.!?])\s+", answer or "")
    kept, removed = [], []
    for s in sentences:
        bad = [r for r in ungrounded if r in s]
        if bad:
            removed.extend(bad)
            continue
        kept.append(s)
    return " ".join(kept).strip(), sorted(set(removed))


def ask_stream(ctx: dict, question: str, selected_node_id: str = "", history: list[dict] | None = None):
    """True SSE streaming generator: runs grounded tool rounds, yields each tool live,
    then streams answer tokens progressively."""
    from ...core.config import settings
    client = llm.build_client()
    specs = tool_registry.registry()
    context = build_context(ctx, question, selected_node_id=selected_node_id)

    messages: list[dict] = []
    for h in (history or [])[-8:]:
        if h.get("role") in ("user", "assistant") and str(h.get("content") or "").strip():
            messages.append({"role": h["role"], "content": str(h["content"])[:2500]})
    messages.append({
        "role": "user",
        "content": (
            f"Question: {question}\n\n"
            f"GRAPH CONTEXT (top {len(context['relevant_nodes'])} of {context['graph_counts']['nodes']} nodes)\n"
            f"{json.dumps(context, separators=(',', ':'), default=str)[:3200]}\n"
            + (f"Selected node: {selected_node_id}\n" if selected_node_id else "")
            + "Call tools as needed, then answer concisely citing exact values."
        ),
    })

    facts: set[str] = set()
    _collect_refs(context, facts)
    trace: list[dict] = []
    results: list[dict] = []
    called: set[str] = set()
    used_provider = client.name
    used_model = client.model
    final_answer = ""

    # Run tool-calling rounds live, streaming tool events immediately as they execute
    for _ in range(max(1, settings.LLM_MAX_TOOL_ROUNDS)):
        try:
            round_specs = [] if (client.name == "groq" and len(trace) >= 1) else specs
            resp = client.generate(messages, round_specs, system=SYSTEM)
        except Exception as e:
            resp = LLMResponse(provider=client.name, model=client.model, error=f"{type(e).__name__}: {e}")
        if not resp.ok:
            if client.name != "deterministic":
                from ..llm.deterministic import DeterministicClient
                client = DeterministicClient()
                used_provider = "deterministic (fallback)"
                used_model = client.model
                continue
            break
        if resp.tool_calls:
            serialized_calls = []
            for idx, call in enumerate(resp.tool_calls):
                cid = call.id or f"call_{len(trace)}_{idx}"
                call.id = cid
                serialized_calls.append({
                    "id": cid, "type": "function",
                    "function": {"name": call.name, "arguments": json.dumps(call.args or {}, default=str)},
                })
            messages.append({"role": "assistant", "content": resp.text or "", "tool_calls": serialized_calls})
            for call in resp.tool_calls:
                sig = f"{call.name}:{json.dumps(call.args, sort_keys=True, default=str)}"
                if sig in called:
                    trace.append({"tool": call.name, "args": call.args, "ok": True,
                                  "summary": "skipped (duplicate call)"})
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": call.name,
                        "content": json.dumps({"note": "duplicate call suppressed; reuse the earlier result"}),
                    })
                    continue
                called.add(sig)
                result = tool_registry.invoke(call.name, call.args, ctx)
                _collect_refs(result, facts)
                if isinstance(result, dict):
                    result = {**result, "__tool__": call.name}
                results.append(result)
                summ = _summarize(call.name, result)
                trace.append({"tool": call.name, "args": call.args, "ok": "error" not in result, "summary": summ})
                yield {"type": "tool", "tool": call.name, "summary": summ[:300]}
                clean_res = _compact_tool_result(result)
                messages.append({"role": "tool", "tool_call_id": call.id, "name": call.name, "content": json.dumps(clean_res, separators=(",", ":"), default=str)[:2400]})
            continue

        # Stream tokens directly if the model hasn't produced text yet or stream tokens progressively
        final_answer = _sanitize(resp.text.strip())
        break

    yield {"type": "step", "steps": [t["tool"] for t in trace]}

    if not final_answer and trace and client.name == "deterministic":
        final_answer = _sanitize(_compose_from_trace(trace, facts, results))
        if final_answer:
            for i in range(0, len(final_answer), 64):
                yield {"type": "answer", "delta": final_answer[i:i + 64]}
    elif not final_answer and hasattr(client, "stream_text"):
        buf_parts: list[str] = []
        stream_failed = False
        try:
            for tok in client.stream_text(messages, system=SYSTEM):
                buf_parts.append(tok)
                yield {"type": "answer", "delta": tok}
        except Exception:
            stream_failed = True
        final_answer = _sanitize("".join(buf_parts))
        if stream_failed or not final_answer:
            fallback = _sanitize(_compose_from_trace(trace, facts, results)) if trace else ""
            if fallback:
                if not final_answer:
                    for i in range(0, len(fallback), 64):
                        yield {"type": "answer", "delta": fallback[i:i + 64]}
                    final_answer = fallback
                elif stream_failed and fallback != final_answer:
                    suffix = "\n\n" + fallback
                    for i in range(0, len(suffix), 64):
                        yield {"type": "answer", "delta": suffix[i:i + 64]}
                    final_answer = _sanitize(final_answer + suffix)
            if stream_failed:
                used_provider = f"{used_provider} -> deterministic (stream fallback)"
    else:
        # Progressive word-chunk delivery so SSE clients always render smoothly
        if final_answer:
            for i in range(0, len(final_answer), 64):
                yield {"type": "answer", "delta": final_answer[i:i + 64]}

    grounding = _ground(final_answer, facts) if final_answer else {
        "fully_grounded": True, "ungrounded_refs": [], "cited_refs": [], "grounded_refs": []
    }
    yield {"type": "grounding", "grounding": grounding}
    yield {"type": "done", "provider": used_provider, "model": used_model, "answer": final_answer, "tool_calls": trace}


def _compose_from_trace(trace: list[dict], facts: set[str],
                        results: list[dict] | None = None) -> str:
    """Deterministic answer built only from tool output (no LLM).

    This is the answer a user gets with the LLM removed, so it must be a real
    explanation — not a list of tool names.
    """
    parts: list[str] = []
    by_tool: dict[str, list[dict]] = {}
    for r in (results or []):
        if isinstance(r, dict):
            by_tool.setdefault(_tool_of(r), []).append(r)

    def tool_of(name: str) -> list[dict]:
        return by_tool.get(name, [])

    _COST_BASIS_LABELS = {
        "explicit_cost_nodes": "explicit cost records",
        "production_run_rate": "production run-rate",
        "material_burn_cogs": "material burn",
    }

    for res in tool_of("get_financial_ledger"):
        cat = res.get("category") or "all"
        k = res.get("kpis") or {}

        has_ar = ("unpaid_ar" in res) or ("unpaid_ar_by_customer" in res)
        if cat in ("all", "unpaid_ar", "ar", "receivables", "balance", "unpaid") and has_ar:
            ar = res.get("unpaid_ar") or {}
            by_cust = ar.get("by_customer") if "by_customer" in ar else (res.get("unpaid_ar_by_customer") or [])
            top = ar.get("highest_customer") or (by_cust[0] if by_cust else None)
            ar_total = ar.get("total") if "total" in ar else float(k.get("unpaid_ar") or 0.0)
            acct_count = ar.get("account_count") if "account_count" in ar else int(k.get("unpaid_accounts") or len(by_cust))
            if top:
                lines = [
                    f"**Highest Unpaid Balance:** **{top['customer_name']}** owes **${top['total_unpaid']:,.2f}**"
                    + (f" (${top['overdue']:,.2f} overdue)" if top.get("overdue") else "")
                    + f" out of **${ar_total:,.2f}** total open AR across {acct_count} accounts."
                ]
                for c in by_cust[:6]:
                    refs = ", ".join(it.get("ref", "") for it in (c.get("items") or [])[:3] if it.get("ref"))
                    lines.append(
                        f"- **{c['customer_name']}**: ${c['total_unpaid']:,.2f}"
                        + (f" (${c['overdue']:,.2f} overdue)" if c.get("overdue") else "")
                        + (f" — {refs}" if refs else "")
                    )
                parts.append("\n".join(lines))
            else:
                parts.append("**Open / Unpaid AR:** $0.00 across 0 accounts.")

        has_rev = ("revenue" in res) or ("revenue_items" in res)
        if cat in ("all", "revenue") and has_rev:
            rev = res.get("revenue") or {}
            rev_items = rev.get("line_items") if "line_items" in rev else (res.get("revenue_items") or [])
            rev_total = rev.get("total") if "total" in rev else float(k.get("total_revenue") or 0.0)
            rev_coll = rev.get("collected") if "collected" in rev else float(k.get("paid_revenue") or 0.0)
            rev_open = rev.get("open") if "open" in rev else float(k.get("open_billed_revenue") or 0.0)
            rev_cnt = rev.get("transaction_count") if "transaction_count" in rev else int(k.get("active_orders") or len(rev_items))
            lines = [
                f"**Booked Revenue:** **${rev_total:,.2f}** "
                f"(${rev_coll:,.2f} collected · ${rev_open:,.2f} open across "
                f"{rev_cnt} reconciled entries)."
            ]
            for it in rev_items[:5]:
                lines.append(
                    f"- **{it.get('customer_name')}** (`{it.get('ref')}`): ${it.get('amount', 0):,.2f} · {it.get('status')}"
                )
            parts.append("\n".join(lines))

        if cat in ("all", "margin", "profit", "cost") and "margin" in res:
            m = res["margin"] or {}
            basis_raw = str(m.get("cost_basis") or "")
            basis_lbl = _COST_BASIS_LABELS.get(basis_raw, basis_raw.replace("_", " "))
            parts.append(
                f"**Gross Margin:** **${m.get('gross_margin', 0):,.2f}** ({m.get('margin_pct', 0)}%) — "
                f"Revenue ${m.get('revenue_total', 0):,.2f} less Cost ${m.get('cost_total', 0):,.2f}"
                + (f" ({basis_lbl})." if basis_lbl else ".")
            )

        has_stock = ("stock_cover" in res) or ("stock_cover_critical" in res)
        if cat in ("all", "stock_cover", "inventory", "stock") and has_stock:
            sc = res.get("stock_cover") or {}
            sc_items = sc.get("line_items") if "line_items" in sc else (res.get("stock_cover_critical") or [])
            crit = sc.get("critical_item") or (sc_items[0] if sc_items else None)
            min_cov = sc.get("min_days_cover") if "min_days_cover" in sc else k.get("min_stock_cover_days")
            avg_cov = sc.get("avg_days_cover") if "avg_days_cover" in sc else k.get("avg_stock_cover_days")
            low_cnt = sc.get("low_buffer_count") if "low_buffer_count" in sc else int(k.get("low_stock_items") or 0)
            crit_txt = (
                f" Lowest cover: **{crit['name']}** ({crit['days_of_cover']}d, {crit['stock_units']:g} units)."
                if crit and crit.get("days_of_cover") is not None
                else (f" Critical item: **{crit['name']}** ({crit['stock_units']:g} units)." if crit else "")
            )
            min_txt = f"{min_cov}d" if min_cov is not None else "n/a"
            avg_txt = f"{avg_cov}d" if avg_cov is not None else "n/a"
            parts.append(
                f"**Stock Cover:** min **{min_txt}**, avg **{avg_txt}**, "
                f"{low_cnt} low-buffer items.{crit_txt}"
            )

    for res in tool_of("get_metric"):
        ref = res.get("ref")
        if res.get("available"):
            parts.append(f"{ref} = {res.get('value')}.")
        else:
            parts.append(f"{ref} is not available in the graph.")

    for res in tool_of("find_dependencies"):
        parts.append(f"Dependency closure: {res.get('affected_count', 0)} nodes affected "
                     f"({len(res.get('direct', []))} direct), "
                     f"{res.get('upstream_count', 0)} upstream.")

    for res in tool_of("explain_simulation"):
        e = res.get("explanation", {}) or {}
        for a in e.get("affected_nodes", [])[:6]:
            parts.append(f"{a['ref']}: {a['before']} -> {a['after']}.")
        for m in e.get("metrics_changed", [])[:6]:
            pct_str = str(m.get("change_pct", "")).rstrip("%")
            parts.append(f"{m['ref']} changed {pct_str}%.")
        bn = (e.get("bottleneck") or {}).get("reason")
        if bn:
            parts.append(f"Bottleneck: {bn}")
        for i in (e.get("interventions") or [])[:3]:
            parts.append(f"Intervention: {i['action']} - {i['why']}")

    for res in tool_of("run_simulation"):
        d = res.get("deltas", {}) or {}
        parts.append(f"Simulation changed {len(d)} metrics.")
        for k, v in list(d.items())[:6]:
            parts.append(f"{k}: {v.get('before')} -> {v.get('after')}.")

    for res in tool_of("find_bottlenecks"):
        names = [b.get("node", {}).get("name") for b in res.get("bottlenecks", [])[:5]]
        if names:
            parts.append("Bottlenecks: " + ", ".join(n for n in names if n) + ".")

    for res in tool_of("find_risks"):
        for r in res.get("risks", [])[:4]:
            parts.append(f"Risk ({r.get('severity')}): {r.get('detail')}")

    for res in tool_of("suggest_optimization"):
        opts = res.get("options", [])[:3]
        for o in opts:
            parts.append(f"Option: {o.get('name')} ({o.get('expected_benefit')}, "
                         f"{o.get('expected_cost')}) - {o.get('reasoning')}")

    for res in tool_of("create_formula"):
        p = res.get("proposal", {}) or {}
        if p.get("target"):
            parts.append(f"Proposed formula {p['target']} = {p.get('expression')} "
                         f"(PENDING approval).")

    for res in tool_of("query_graph"):
        hits = res.get("hits", [])
        if not hits:
            parts.append("No matching entities found in the graph.")
        else:
            parts.append("Matched: " + ", ".join(h.get("name", h.get("type", "?"))
                                                for h in hits[:6]) + ".")

    for res in tool_of("inspect_node"):
        if res.get("error"):
            parts.append(f"Entity lookup: {res['error']}.")
            continue
        nd = res.get("node") or {}
        props = nd.get("properties") or {}
        shown_props = [
            f"{k.replace('_', ' ')}: {v:g}" if isinstance(v, float) else f"{k.replace('_', ' ')}: {v}"
            for k, v in props.items()
            if isinstance(v, (int, float, str, bool))
            and not k.endswith("_id") and k not in ("external_id", "id", "examples")
        ][:6]
        line = f"**{nd.get('name', 'Entity')}** ({nd.get('type', 'Record')}) — {res.get('edge_count', 0)} connections"
        if shown_props:
            line += ": " + ", ".join(shown_props)
        f_list = res.get("formulas") or []
        if f_list:
            exprs = [f"{f.get('target')} = {f.get('expression')}" for f in f_list[:3] if f.get("target")]
            if exprs:
                line += f". Rules: {'; '.join(exprs)}"
        parts.append(line + ".")

    for res in tool_of("trace_path"):
        path = res.get("path") or []
        if not path:
            parts.append("No causal path found between those entities.")
        else:
            rels = [str(e.get("type") or "links_to").replace("_", " ") for e in path]
            parts.append(f"Causal path ({len(path)} steps): " + " -> ".join(rels) + ".")

    for res in tool_of("forecast"):
        tgt = res.get("target") or "metric"
        model = str(res.get("model") or "moving_average").replace("_", " ")
        horizon = res.get("horizon") or len(res.get("forecast") or res.get("values") or [])
        vals = res.get("forecast") or res.get("values") or []
        if vals and isinstance(vals, list):
            first_v, last_v = vals[0], vals[-1]
            parts.append(
                f"**Forecast ({tgt}):** {horizon}-day {model} projection from {first_v} to {last_v}."
            )
        elif res.get("summary"):
            parts.append(f"**Forecast ({tgt}):** {res['summary']}")
        else:
            parts.append(f"Forecast computed for {tgt} ({horizon} days via {model}).")

    for res in tool_of("generate_report"):
        health = str(res.get("business_health") or "OPERATIONAL").replace("_", " ").title()
        lines = [f"**Business Health:** {health}"]
        if res.get("executive_summary"):
            lines.append(str(res["executive_summary"]))
        bns = [b.get("node", {}).get("name") for b in (res.get("top_bottlenecks") or [])[:3] if b.get("node", {}).get("name")]
        if bns:
            lines.append("Top bottlenecks: " + ", ".join(bns) + ".")
        r_items = [r.get("detail") for r in (res.get("risks") or [])[:3] if r.get("detail")]
        if r_items:
            lines.append("Key risks: " + "; ".join(r_items) + ".")
        recs = [r for r in (res.get("recommendations") or [])[:3] if isinstance(r, str)]
        if recs:
            lines.append("Recommendations: " + "; ".join(recs))
        parts.append("\n".join(lines))

    parts = [p for p in parts if p and "skipped" not in p]
    return "\n\n".join(parts) if len(parts) > 1 else (" ".join(parts) or "No matching data in the graph.")


def _compact_tool_result(result):
    """Strip bulky metadata (provenance, tenant_id, source_docs) from tool output before sending to LLM."""
    if not isinstance(result, dict):
        return result
    out = {}
    for k, v in result.items():
        if k in ("__tool__", "provenance", "source_docs", "tenant_id"):
            continue
        if k == "hits" and isinstance(v, list):
            out["hits"] = [
                {
                    "id": h.get("id"),
                    "type": h.get("type"),
                    "name": h.get("name"),
                    "properties": {pk: pv for pk, pv in (h.get("properties") or {}).items()
                                   if isinstance(pv, (int, float, str, bool))},
                }
                for h in v[:12] if isinstance(h, dict)
            ]
        else:
            out[k] = v
    return out


def _tool_of(result: dict) -> str:
    return result.get("__tool__", "")
