"use client";
import { useCallback, useEffect, useState } from "react";
import { PaperPlaneRight, Plus, Trash } from "@phosphor-icons/react";
import { apiFetch, emitShellRefresh, formatNum } from "../lib/api";
import { formatToolLabel } from "../lib/executive";
import { useAuth } from "../lib/auth";
import { can } from "../lib/permissions";
import { Badge, Btn, ErrorNote } from "./ui";

type Msg = { role: "user" | "ai"; text: string; detail?: any };

const QUICK_PROMPTS = [
  "Which customer has the highest unpaid balance?",
  "Break down our revenue and gross margin with line-item proof.",
  "Which materials or products have the lowest stock cover?",
];

function renderInlineMarkdown(text: string): React.ReactNode[] {
  const parts: React.ReactNode[] = [];
  const tokenRe = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let k = 0;
  while ((match = tokenRe.exec(text)) !== null) {
    if (match.index > last) {
      parts.push(text.slice(last, match.index));
    }
    const tok = match[0];
    if (tok.startsWith("**") && tok.endsWith("**")) {
      parts.push(<strong key={k++} className="font-semibold text-[#1E293B]">{tok.slice(2, -2)}</strong>);
    } else if (tok.startsWith("`") && tok.endsWith("`")) {
      parts.push(
        <code key={k++} className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[11px] text-[#0F766E]">
          {tok.slice(1, -1)}
        </code>,
      );
    } else if (tok.startsWith("*") && tok.endsWith("*")) {
      parts.push(<em key={k++} className="italic">{tok.slice(1, -1)}</em>);
    }
    last = match.index + tok.length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

function FormattedAnswer({ text }: { text: string }) {
  const lines = String(text || "").split("\n");
  const blocks: React.ReactNode[] = [];
  let listBuf: { ordered: boolean; items: string[] } | null = null;
  let key = 0;

  const flushList = () => {
    if (!listBuf) return;
    if (listBuf.ordered) {
      blocks.push(
        <ol key={key++} className="my-1.5 list-decimal space-y-1 pl-5">
          {listBuf.items.map((it, i) => <li key={i}>{renderInlineMarkdown(it)}</li>)}
        </ol>,
      );
    } else {
      blocks.push(
        <ul key={key++} className="my-1.5 list-disc space-y-1 pl-5">
          {listBuf.items.map((it, i) => <li key={i}>{renderInlineMarkdown(it)}</li>)}
        </ul>,
      );
    }
    listBuf = null;
  };

  for (const rawLine of lines) {
    const line = rawLine.trimEnd();
    const trimmed = line.trim();
    if (!trimmed) {
      flushList();
      continue;
    }
    const bulletMatch = trimmed.match(/^[-*•]\s+(.*)$/);
    const numMatch = trimmed.match(/^\d+\.\s+(.*)$/);
    const headMatch = trimmed.match(/^#{1,4}\s+(.*)$/);
    if (bulletMatch) {
      if (!listBuf || listBuf.ordered) { flushList(); listBuf = { ordered: false, items: [] }; }
      listBuf.items.push(bulletMatch[1]);
    } else if (numMatch) {
      if (!listBuf || !listBuf.ordered) { flushList(); listBuf = { ordered: true, items: [] }; }
      listBuf.items.push(numMatch[1]);
    } else if (headMatch) {
      flushList();
      blocks.push(
        <p key={key++} className="mt-2 font-display text-[13px] font-semibold text-[#1E293B]">
          {renderInlineMarkdown(headMatch[1])}
        </p>,
      );
    } else {
      flushList();
      blocks.push(<p key={key++} className="my-1">{renderInlineMarkdown(trimmed)}</p>);
    }
  }
  flushList();
  return <div className="space-y-0.5">{blocks}</div>;
}

function ExplanationBlock({ e }: { e: any }) {
  return (
    <div className="mt-2.5 space-y-2.5 border-t border-slate-200 pt-2.5">
      {e.bottleneck?.reason && (
        <div className="rounded-md border border-slate-200 bg-white px-2.5 py-2">
          <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-amber-700">Bottleneck</p>
          <p className="mt-0.5 text-[12px] text-[#1E293B]">{e.bottleneck.reason}</p>
        </div>
      )}
      {e.metrics_changed?.length > 0 && (
        <div>
          <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Metrics moved</p>
          <ul className="tnum mt-1 space-y-0.5 font-mono text-[11px]">
            {e.metrics_changed.slice(0, 6).map((m: any) => (
              <li key={m.ref} className="flex gap-1.5">
                <span className="text-[#0F766E]">{m.ref}</span>
                <span className="text-[#475569]">{formatNum(m.before)}→{formatNum(m.after)}</span>
                <span className={String(m.change_pct).startsWith("-") ? "ml-auto text-red-600" : "ml-auto text-[#0F766E]"}>{m.change_pct}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {e.why?.length > 0 && (
        <div>
          <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Causal chain</p>
          <ul className="mt-1 space-y-1">
            {e.why.slice(0, 4).map((w: any) => (
              <li key={w.ref} className="text-[11.5px] leading-snug text-[#475569]">
                <span className="font-mono text-[#0F766E]">{w.ref}</span>
                {w.day != null && <span className="text-slate-400"> (day {w.day})</span>} — {w.explanation}
              </li>
            ))}
          </ul>
        </div>
      )}
      {e.interventions?.length > 0 && (
        <div>
          <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Interventions</p>
          <ul className="mt-1 space-y-0.5 text-[11.5px] text-[#475569]">
            {e.interventions.slice(0, 3).map((i: any, j: number) => (
              <li key={j}><span className="text-[#0F766E]">→</span> {i.action} <span className="text-slate-400">— {i.why}</span></li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

export default function CopilotPanel({
  selectedNodeId = "",
  onGraphRefresh,
}: {
  selectedNodeId?: string;
  onGraphRefresh?: () => void;
}) {
  const { session } = useAuth();
  const role = session?.role || "Viewer";
  const [q, setQ] = useState("");
  const [log, setLog] = useState<Msg[]>([]);
  const [threads, setThreads] = useState<any[]>([]);
  const [convId, setConvId] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [ai, setAi] = useState<any>(null);

  const loadThreads = useCallback(async () => {
    try {
      const r = await apiFetch("/ai/conversations?limit=25");
      if (r.ok) {
        const list = await r.json();
        setThreads(Array.isArray(list) ? list : []);
        return list;
      }
    } catch { /* ignore */ }
    return [];
  }, []);

  const openThread = useCallback(async (id: string) => {
    if (!id) {
      setConvId("");
      setLog([]);
      return;
    }
    try {
      const r = await apiFetch(`/ai/conversations/${encodeURIComponent(id)}`);
      if (r.ok) {
        const c = await r.json();
        setConvId(c.id);
        setLog(
          (c.messages || []).map((m: any) => ({
            role: m.role === "user" ? "user" : "ai",
            text: m.content || "",
            detail: m.role === "assistant"
              ? { provider: m.provider, model: m.model, tool_calls: m.tool_calls, grounding: m.grounding }
              : undefined,
          })),
        );
      }
    } catch { /* ignore */ }
  }, []);

  useEffect(() => {
    apiFetch("/ai/status")
      .then(r => (r.ok ? r.json() : null))
      .then(setAi)
      .catch(() => setAi(null));
    loadThreads().then(list => {
      if (Array.isArray(list) && list.length > 0 && !convId) {
        openThread(list[0].id);
      }
    });
  }, [loadThreads, openThread]); // eslint-disable-line react-hooks/exhaustive-deps

  async function startNewThread() {
    setConvId("");
    setLog([]);
    setErr("");
  }

  async function deleteThread() {
    if (!convId) return;
    await apiFetch(`/ai/conversations/${encodeURIComponent(convId)}`, { method: "DELETE" });
    setConvId("");
    setLog([]);
    loadThreads();
  }

  async function ask(override?: string) {
    const question = (override ?? q).trim();
    if (!question || busy) return;
    setBusy(true);
    setErr("");
    setQ("");
    setLog(l => [...l, { role: "user", text: question }]);
    try {
      const r = await apiFetch("/ai/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question,
          selected_node_id: selectedNodeId,
          conversation_id: convId || "new",
        }),
      });
      if (!r.ok) throw new Error(`Copilot request failed (${r.status})`);
      const data = await r.json();
      if (data.conversation_id) {
        setConvId(data.conversation_id);
        loadThreads();
      }
      setLog(l => [...l, { role: "ai", text: data.answer || "Done.", detail: data }]);
    } catch (e: any) {
      setErr(e?.message || "Request failed");
    } finally {
      setBusy(false);
    }
  }

  async function reviewFormula(id: string, action: "approve" | "reject") {
    setErr("");
    try {
      const r = await apiFetch(`/formulas/${id}/${action}`, { method: "POST" });
      if (!r.ok) {
        setErr(`Formula ${action} failed (${r.status}): ${(await r.text()).slice(0, 140)}`);
        return;
      }
      emitShellRefresh();
      onGraphRefresh?.();
      setLog(l => [
        ...l,
        { role: "ai", text: action === "approve" ? "Formula approved and now active in simulations." : "Formula proposal rejected." },
      ]);
    } catch (e: any) {
      setErr(e?.message || "Action failed");
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-white" aria-label="AI copilot">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-2.5">
        <div className="min-w-0">
          <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.12em] text-[#0F766E]">Intelligence Analyst</p>
          <p className="truncate text-[11.5px] text-[#475569]">Multi-turn grounded analysis · Saved to workspace history</p>
        </div>
        <div className="flex items-center gap-1.5">
          {ai && (
            <Badge tone={ai.live ? "good" : "neutral"} >
              <span
                className={`h-1.5 w-1.5 rounded-full ${ai.live ? "bg-[#0D9488]" : "bg-slate-400"}`}
                title={ai.live ? `${ai.provider} / ${ai.model}` : "Offline rule engine"}
              />
              {ai.live ? "Live AI" : "Offline Engine"}
            </Badge>
          )}
        </div>
      </div>

      {/* Persisted Conversation Selector Bar */}
      <div className="flex items-center gap-1.5 border-b border-slate-200 bg-[#F8F7F4] px-3 py-1.5">
        <select
          value={convId}
          onChange={e => openThread(e.target.value)}
          aria-label="Conversation history"
          className="min-w-0 flex-1 truncate rounded border border-slate-300 bg-white px-2 py-1 text-[11.5px] text-[#1E293B] outline-none focus:border-[#0D9488]"
        >
          <option value="">New investigation thread…</option>
          {threads.map(t => (
            <option key={t.id} value={t.id}>
              {t.title} ({t.message_count} msgs)
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={startNewThread}
          title="Start new thread"
          className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-1 text-[11px] font-semibold text-[#1E293B] hover:border-teal-400"
        >
          <Plus size={12} weight="bold" /> New
        </button>
        {convId && (
          <button
            type="button"
            onClick={deleteThread}
            title="Delete thread"
            className="rounded p-1 text-slate-400 hover:bg-red-50 hover:text-red-600"
          >
            <Trash size={13} />
          </button>
        )}
      </div>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto bg-[#F8F7F4] p-3.5">
        {log.length === 0 && (
          <div className="space-y-3 rounded-lg border border-dashed border-slate-300 bg-white p-4">
            <p className="text-[12.5px] leading-relaxed text-[#475569]">
              Investigate root causes, inspect bottlenecks, run what-if scenarios, or draft a validated formula from your connected systems.
            </p>
            <div className="flex flex-wrap gap-1.5">
              {QUICK_PROMPTS.map(p => (
                <button
                  key={p}
                  type="button"
                  onClick={() => ask(p)}
                  className="rounded-md border border-slate-200 bg-[#F8F7F4] px-2.5 py-1 text-left text-[11.5px] font-medium text-[#1E293B] hover:border-teal-300 hover:bg-[#F0FDFA] hover:text-[#0F766E]"
                >
                  {p}
                </button>
              ))}
            </div>
          </div>
        )}

        {log.map((m, i) => (
          <div
            key={i}
            className={`rounded-lg border px-3.5 py-2.5 text-[12.5px] leading-relaxed ${
              m.role === "user"
                ? "border-slate-200 bg-white text-[#1E293B]"
                : "border-teal-200/80 bg-[#F0FDFA]/60 text-[#1E293B]"
            }`}
          >
            {m.role === "ai" ? <FormattedAnswer text={m.text} /> : <p className="whitespace-pre-wrap">{m.text}</p>}

            {(m.detail?.tool_calls?.length > 0 || m.detail?.provider) && (
              <div className="mt-2 flex flex-wrap items-center gap-1.5 border-t border-slate-200/80 pt-2">
                {m.detail?.provider && (
                  <span
                    title={`${m.detail.provider}${m.detail.model ? `/${m.detail.model}` : ""}`}
                    className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-[#475569]"
                  >
                    {m.detail.provider === "deterministic" ? "Rule Engine" : "Live AI"}
                  </span>
                )}
                {Array.from(new Set<string>((m.detail?.tool_calls || []).map((t: any) => t.tool))).map((t: string) => (
                  <span key={t} className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[10.5px] font-medium text-[#475569]">
                    {formatToolLabel(t)}
                  </span>
                ))}
                {m.detail?.grounding && (
                  <span className={`ml-auto text-[10.5px] font-semibold ${m.detail.grounding.fully_grounded ? "text-[#0F766E]" : "text-amber-700"}`}>
                    {m.detail.grounding.fully_grounded ? "Verified against live data" : `${m.detail.grounding.ungrounded_refs.length} unverified`}
                  </span>
                )}
              </div>
            )}

            {m.detail?.explanation && <ExplanationBlock e={m.detail.explanation} />}

            {m.detail?.proposal && (
              <div className="mt-2.5 rounded-md border border-slate-200 bg-white p-2.5">
                <div className="flex items-center gap-2"><Badge tone="warn">Pending approval</Badge></div>
                <p className="tnum mt-1.5 font-mono text-[11.5px] text-[#0F766E]">{m.detail.proposal.target} = {m.detail.proposal.expression}</p>
                {m.detail.proposal.id && (
                  <div className="mt-2 flex items-center gap-2">
                    <Btn disabled={!can(role, "formula.approve")} onClick={() => reviewFormula(m.detail.proposal.id, "approve")}>Approve</Btn>
                    <Btn variant="ghost" disabled={!can(role, "formula.write")} onClick={() => reviewFormula(m.detail.proposal.id, "reject")}>Reject</Btn>
                  </div>
                )}
              </div>
            )}

            {m.detail?.bottlenecks && (
              <ul className="mt-2 space-y-1 border-t border-slate-200 pt-2 text-[11.5px] text-[#475569]">
                {m.detail.bottlenecks.slice(0, 4).map((b: any, j: number) => (
                  <li key={j} className="flex justify-between gap-2">
                    <span className="font-semibold text-[#1E293B]">{b.node?.name}</span>
                    <span className="text-[11px] font-semibold text-[#0F766E]">{b.downstream} impacted areas</span>
                  </li>
                ))}
              </ul>
            )}

            {m.detail?.risks && (
              <ul className="mt-2 space-y-1 border-t border-slate-200 pt-2 text-[11.5px] text-[#475569]">
                {m.detail.risks.slice(0, 4).map((r: any, j: number) => (
                  <li key={j} className="flex items-start gap-2">
                    <Badge tone={r.severity === "HIGH" ? "bad" : r.severity === "MEDIUM" ? "warn" : "good"}>{r.severity}</Badge>
                    <span>{r.detail}</span>
                  </li>
                ))}
              </ul>
            )}

            {m.detail?.simulation?.deltas && !m.detail?.explanation && (
              <div className="tnum mt-2 space-y-0.5 font-mono text-[11px] text-[#475569]">
                {Object.entries(m.detail.simulation.deltas).slice(0, 5).map(([k, v]: any) => (
                  <div key={k} className="flex justify-between">
                    <span className="text-[#0F766E]">{k}</span>
                    <span>{formatNum(v.before)} → {formatNum(v.after)}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        ))}

        {busy && <p className="font-mono text-[11.5px] text-[#0F766E]">Querying operating graph tools…</p>}
        {err && <ErrorNote msg={err} />}
      </div>

      <div className="shrink-0 border-t border-slate-200 bg-white p-3">
        <div className="flex gap-2">
          <input
            value={q}
            onChange={e => setQ(e.target.value)}
            onKeyDown={e => { if (e.key === "Enter") ask(); }}
            placeholder="Ask a question or follow up on this investigation…"
            aria-label="Ask copilot"
            className="min-w-0 flex-1 rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-1.5 text-[13px] text-[#1E293B] outline-none placeholder:text-slate-400 focus:border-[#0D9488] focus:bg-white"
          />
          <Btn onClick={() => ask()} disabled={busy || !q.trim()}>
            <PaperPlaneRight size={13} weight="fill" /> {busy ? "…" : "Ask"}
          </Btn>
        </div>
      </div>
    </div>
  );
}
