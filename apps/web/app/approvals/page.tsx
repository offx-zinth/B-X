"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { apiFetch, emitShellRefresh, formatDate, humanize } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { can } from "../../lib/permissions";
import { Badge, Btn, Card, EmptyState, ErrorNote, PageHeader, SectionTitle, Skeleton, SuccessNote } from "../../components/ui";

export default function ApprovalsPage() {
  const { session, loading } = useAuth();
  const [statusTab, setStatusTab] = useState<"pending" | "approved" | "rejected">("pending");
  const [items, setItems] = useState<any[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [busyId, setBusyId] = useState("");
  const [notice, setNotice] = useState("");
  const [err, setErr] = useState("");

  const canApproveWorkflow = can(session?.role, "workflow.approve");
  const canExecuteWorkflow = can(session?.role, "workflow.execute");
  const canApproveFormula = can(session?.role, "formula.approve");

  async function load(st = statusTab) {
    setErr("");
    try {
      const r = await apiFetch(`/operations/approvals?status=${st}`);
      if (r.ok) setItems(await r.json());
      setLoaded(true);
    } catch (e: any) {
      setErr(e?.message || "Failed to load approvals");
    }
  }

  useEffect(() => {
    if (!loading && session) load(statusTab);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading, session, statusTab]);

  async function decide(item: any, action: "approve" | "reject" | "approve_and_execute" | "execute") {
    setErr("");
    setNotice("");
    setBusyId(item.id);
    try {
      if (item.kind === "formula") {
        const r = await apiFetch(`/formulas/${encodeURIComponent(item.id)}/${action === "reject" ? "reject" : "approve"}`, { method: "POST" });
        if (!r.ok) {
          const j = await r.json().catch(() => ({}));
          throw new Error(j.detail || `Failed to ${action}`);
        }
        setNotice(`Formula ${action === "reject" ? "rejected" : "approved"}.`);
      } else if (action === "approve_and_execute") {
        const r1 = await apiFetch(`/operations/workflows/${encodeURIComponent(item.id)}/transition`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action: "approve" }),
        });
        if (!r1.ok) {
          const j = await r1.json().catch(() => ({}));
          throw new Error(j.detail || "Approval failed");
        }
        const r2 = await apiFetch(`/operations/workflows/${encodeURIComponent(item.id)}/transition`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action: "execute" }),
        });
        const j2 = await r2.json().catch(() => ({}));
        if (!r2.ok) throw new Error(j2.detail || "Execution failed");
        const eff = j2?.execution_result?.effects?.join(" · ") || "Workflow executed.";
        setNotice(`Approved & Executed: ${eff}`);
      } else {
        const r = await apiFetch(`/operations/workflows/${encodeURIComponent(item.id)}/transition`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action }),
        });
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(j.detail || `Failed to ${action}`);
        if (action === "execute" && j?.execution_result?.effects?.length) {
          setNotice(`Executed: ${j.execution_result.effects.join(" · ")}`);
        } else {
          setNotice(`Workflow ${humanize(j.status || action)}.`);
        }
      }
      emitShellRefresh();
      await load(statusTab);
    } catch (e: any) {
      setErr(e?.message || "Action failed");
    } finally {
      setBusyId("");
    }
  }

  return (
    <main className="mx-auto max-w-[1440px] space-y-5 px-6 py-5">
      <PageHeader
        kicker="Execute"
        title="Governance & Approvals"
        subtitle="Review pending operational workflows and AI-proposed graph formulas. Every decision is audit-logged."
        actions={
          <div className="flex gap-1 rounded-md border border-slate-200 bg-white p-0.5">
            {(["pending", "approved", "rejected"] as const).map(st => (
              <button
                key={st}
                type="button"
                onClick={() => setStatusTab(st)}
                className={`rounded px-3 py-1 text-[12px] font-semibold capitalize transition-colors ${
                  statusTab === st ? "bg-[#1E293B] text-white" : "text-[#475569] hover:bg-slate-100"
                }`}
              >
                {st}
              </button>
            ))}
          </div>
        }
      />

      {err && <ErrorNote msg={err} />}
      {notice && <SuccessNote msg={notice} />}

      {!loading && !session ? (
        <EmptyState
          title="Sign in to review approvals"
          body="Approvals require Admin or Owner permissions."
          action={<Link href="/login" className="btn inline-block rounded-md bg-[#0F766E] px-4 py-2 text-[12.5px] font-semibold text-white">Sign in</Link>}
        />
      ) : !loaded ? (
        <Skeleton className="h-56" />
      ) : items.length === 0 ? (
        <EmptyState
          title={statusTab === "pending" ? "Approval inbox clear" : `No ${statusTab} items`}
          body={statusTab === "pending" ? "No workflows or formulas are awaiting review right now." : `No ${statusTab} workflows or formulas found.`}
          action={<Link href="/workflows" className="btn inline-block rounded-md border border-slate-200 bg-white px-3.5 py-1.5 text-[12.5px] font-semibold text-[#1E293B]">Open Workflows</Link>}
        />
      ) : (
        <Card className="p-5">
          <SectionTitle kicker={`${humanize(statusTab)} items`} title={`${items.length} item${items.length === 1 ? "" : "s"}`} />
          <div className="mt-3 divide-y divide-slate-100">
            {items.map((item: any) => {
              const allowed = item.kind === "formula" ? canApproveFormula : canApproveWorkflow;
              const targetApp = item.payload?.payload?.target_app;
              const execRes = item.payload?.execution_result;
              return (
                <div key={`${item.kind}-${item.id}`} className="flex flex-wrap items-center justify-between gap-4 py-3.5">
                  <div className="min-w-0 max-w-2xl flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge tone={item.kind === "formula" ? "good" : "warn"}>{humanize(item.kind)}</Badge>
                      <Badge tone={item.status === "approved" || item.status === "executed" ? "good" : item.status === "rejected" ? "bad" : "neutral"}>
                        {humanize(item.status)}
                      </Badge>
                      {targetApp && <Badge tone="good">{humanize(targetApp)} Write-Back</Badge>}
                      <p className="text-[13.5px] font-semibold text-[#1E293B]">{item.title || item.id}</p>
                    </div>
                    {item.summary && (
                      <p className={`mt-1 text-[12.5px] text-[#475569] ${item.kind === "formula" ? "font-mono text-[#0F766E]" : ""}`}>
                        {item.summary}
                      </p>
                    )}
                    {item.payload?.expected_impact && (
                      <p className="mt-1 text-[11.5px] font-medium text-[#0F766E]">Expected impact: {item.payload.expected_impact}</p>
                    )}
                    {execRes?.effects?.length > 0 && (
                      <p className="mt-1.5 rounded border border-teal-200 bg-[#F0FDFA] px-2.5 py-1 text-[11.5px] text-[#0F766E]">
                        Delivery receipt: {execRes.effects.join(" · ")}
                      </p>
                    )}
                    <p className="tnum mt-1 font-mono text-[10.5px] text-slate-400">
                      {formatDate(item.created_at)}{item.requested_by ? ` · by ${item.requested_by}` : ""}
                    </p>
                  </div>
                  {statusTab === "pending" && (
                    allowed ? (
                      <div className="flex shrink-0 flex-wrap gap-2">
                        {item.kind === "workflow" && canExecuteWorkflow && (
                          <Btn disabled={busyId === item.id} onClick={() => decide(item, "approve_and_execute")}>
                            {busyId === item.id ? "Executing…" : "Approve & Execute"}
                          </Btn>
                        )}
                        <Btn variant="ghost" disabled={busyId === item.id} onClick={() => decide(item, "approve")}>Approve</Btn>
                        <Btn variant="danger" disabled={busyId === item.id} onClick={() => decide(item, "reject")}>Reject</Btn>
                      </div>
                    ) : (
                      <Badge>Admin required</Badge>
                    )
                  )}
                  {statusTab === "approved" && item.kind === "workflow" && item.status === "approved" && canExecuteWorkflow && (
                    <Btn disabled={busyId === item.id} onClick={() => decide(item, "execute")}>
                      {busyId === item.id ? "Executing…" : "Execute Now"}
                    </Btn>
                  )}
                </div>
              );
            })}
          </div>
        </Card>
      )}
    </main>
  );
}
