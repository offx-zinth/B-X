"use client";
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Plus } from "@phosphor-icons/react";
import { apiFetch, emitShellRefresh, formatDate, humanize } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { can } from "../../lib/permissions";
import {
  Badge,
  Btn,
  Card,
  EmptyState,
  ErrorNote,
  PageHeader,
  SectionTitle,
  Skeleton,
  SlideDrawer,
  SuccessNote,
} from "../../components/ui";

const TONE: Record<string, "neutral" | "good" | "warn" | "bad"> = {
  draft: "neutral",
  pending_approval: "warn",
  approved: "good",
  executed: "good",
  rejected: "bad",
  cancelled: "neutral",
};

export default function WorkflowsPage() {
  const { session, loading } = useAuth();
  const [items, setItems] = useState<any[]>([]);
  const [filter, setFilter] = useState<string>("all");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [wType, setWType] = useState("inventory_replenishment");
  const [description, setDescription] = useState("");
  const [impact, setImpact] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [notice, setNotice] = useState("");

  const canWrite = can(session?.role, "workflow.write");
  const canApprove = can(session?.role, "workflow.approve");
  const canExecute = can(session?.role, "workflow.execute");

  async function load() {
    setErr("");
    try {
      const r = await apiFetch("/operations/workflows");
      if (r.ok) setItems(await r.json());
      setLoaded(true);
    } catch (e: any) {
      setErr(e?.message || "Failed to load workflows");
    }
  }

  useEffect(() => {
    if (!loading && session) load();
  }, [loading, session]);

  async function create(submit: boolean) {
    if (!title.trim()) return;
    setBusy(true);
    setErr("");
    setNotice("");
    try {
      const r = await apiFetch("/operations/workflows", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: title.trim(),
          description: description.trim(),
          workflow_type: wType,
          expected_impact: impact.trim() || null,
          submit,
        }),
      });
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        throw new Error(j.detail || "Could not create workflow");
      }
      setTitle("");
      setDescription("");
      setImpact("");
      setDrawerOpen(false);
      emitShellRefresh();
      setNotice(submit ? "Workflow submitted for approval." : "Workflow draft saved.");
      await load();
    } catch (e: any) {
      setErr(e?.message || "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function act(id: string, action: string) {
    setErr("");
    setNotice("");
    try {
      const r = await apiFetch(`/operations/workflows/${encodeURIComponent(id)}/transition`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action }),
      });
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        throw new Error(j.detail || `Action ${action} failed`);
      }
      const updated = await r.json();
      emitShellRefresh();
      if (action === "execute" && updated?.execution_result?.effects?.length) {
        setNotice(`Executed: ${updated.execution_result.effects.join(" · ")}`);
      }
      await load();
    } catch (e: any) {
      setErr(e?.message || "Transition failed");
    }
  }

  const filtered = useMemo(
    () => (filter === "all" ? items : items.filter(w => w.status === filter)),
    [items, filter],
  );

  return (
    <main className="mx-auto max-w-[1440px] space-y-5 px-6 py-5">
      <PageHeader
        kicker="Execute"
        title="Controlled Workflows"
        subtitle="Governed operational changes: draft → submit → approve → execute. Every transition is role-gated and audited."
        actions={
          canWrite && (
            <Btn onClick={() => setDrawerOpen(true)}>
              <Plus size={13} weight="bold" /> New Workflow
            </Btn>
          )
        }
      />

      {err && <ErrorNote msg={err} />}
      {notice && <SuccessNote msg={notice} />}

      {!loading && !session ? (
        <EmptyState
          title="Sign in to manage workflows"
          body="Workflow approvals and execution are role-gated and audited per tenant."
          action={<Link href="/login" className="btn inline-block rounded-md bg-[#0F766E] px-4 py-2 text-[12.5px] font-semibold text-white">Sign in</Link>}
        />
      ) : !loaded ? (
        <Skeleton className="h-64" />
      ) : (
        <Card className="overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
            <SectionTitle kicker="Registry" title={`Workflows (${filtered.length})`} />
            <div className="flex flex-wrap gap-1.5">
              {(["all", "draft", "pending_approval", "approved", "executed", "rejected"] as const).map(st => (
                <button
                  key={st}
                  type="button"
                  onClick={() => setFilter(st)}
                  className={`rounded-md px-2.5 py-1 text-[12px] font-semibold transition-colors ${
                    filter === st ? "bg-[#1E293B] text-white" : "text-[#475569] hover:bg-slate-100"
                  }`}
                >
                  {st === "all" ? "All" : humanize(st)}
                </button>
              ))}
            </div>
          </div>

          <div className="divide-y divide-slate-100 px-5">
            {filtered.length === 0 ? (
              <p className="py-8 text-center text-[13px] text-[#475569]">No workflows match this status.</p>
            ) : (
              filtered.map((w: any) => (
                <div key={w.id} className="flex flex-wrap items-start justify-between gap-4 py-4">
                  <div className="min-w-0 max-w-2xl flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="text-[14px] font-semibold text-[#1E293B]">{w.title}</p>
                      <Badge tone={TONE[w.status] || "neutral"}>{humanize(w.status)}</Badge>
                      <Badge>{humanize(w.workflow_type)}</Badge>
                    </div>
                    {w.description && <p className="mt-1 text-[12.5px] text-[#475569]">{w.description}</p>}
                    {w.expected_impact && <p className="tnum mt-1 font-mono text-[11.5px] text-[#0F766E]">Expected impact: {w.expected_impact}</p>}
                    {w.execution_result?.effects?.length > 0 && (
                      <p className="mt-1.5 rounded border border-teal-200 bg-[#F0FDFA] px-2.5 py-1 font-mono text-[11px] text-[#0F766E]">
                        Executed ({formatDate(w.executed_at)}): {w.execution_result.effects.join(" · ")}
                      </p>
                    )}
                    <p className="mt-1 font-mono text-[10.5px] text-slate-400">
                      Updated {formatDate(w.updated_at || w.created_at)}
                    </p>
                  </div>
                  <div className="flex shrink-0 flex-wrap gap-2">
                    {w.status === "draft" && canWrite && (
                      <Btn onClick={() => act(w.id, "submit")}>Submit</Btn>
                    )}
                    {w.status === "pending_approval" && canApprove && (
                      <>
                        <Btn onClick={() => act(w.id, "approve")}>Approve</Btn>
                        <Btn variant="danger" onClick={() => act(w.id, "reject")}>Reject</Btn>
                      </>
                    )}
                    {w.status === "approved" && canExecute && (
                      <Btn onClick={() => act(w.id, "execute")}>Execute</Btn>
                    )}
                    {["draft", "pending_approval", "approved"].includes(w.status) && canWrite && (
                      <Btn variant="ghost" onClick={() => act(w.id, "cancel")}>Cancel</Btn>
                    )}
                  </div>
                </div>
              ))
            )}
          </div>
        </Card>
      )}

      <SlideDrawer open={drawerOpen} title="Propose Controlled Workflow" subtitle="Draft or submit an operational action for human approval." onClose={() => setDrawerOpen(false)}>
        <div className="space-y-4">
          <label className="block text-[12px] font-semibold text-[#1E293B]">
            Workflow title
            <input value={title} onChange={e => setTitle(e.target.value)} placeholder="e.g. Increase safety stock +15%" className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B]" />
          </label>
          <label className="block text-[12px] font-semibold text-[#1E293B]">
            Workflow category
            <select value={wType} onChange={e => setWType(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B]">
              <option value="inventory_replenishment">Inventory Replenishment</option>
              <option value="supplier_approval">Supplier Approval</option>
              <option value="operational_change">Operational Change</option>
              <option value="custom">Custom</option>
            </select>
          </label>
          <label className="block text-[12px] font-semibold text-[#1E293B]">
            Evidence & rationale
            <textarea rows={3} value={description} onChange={e => setDescription(e.target.value)} placeholder="Cite simulation result, risk scan, or supplier constraint…" className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B]" />
          </label>
          <label className="block text-[12px] font-semibold text-[#1E293B]">
            Expected impact
            <input value={impact} onChange={e => setImpact(e.target.value)} placeholder="e.g. -2.4 days lead-time risk" className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B]" />
          </label>
          <div className="flex justify-end gap-2 pt-2">
            <Btn variant="ghost" disabled={busy || !title.trim()} onClick={() => create(false)}>Save draft</Btn>
            <Btn disabled={busy || !title.trim()} onClick={() => create(true)}>Submit for approval</Btn>
          </div>
        </div>
      </SlideDrawer>
    </main>
  );
}
