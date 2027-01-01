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
  const [nodes, setNodes] = useState<any[]>([]);
  const [filter, setFilter] = useState<string>("all");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [wType, setWType] = useState("inventory_replenishment");
  const [actionMode, setActionMode] = useState<"task" | "app_writeback" | "graph_update" | "webhook">("task");
  const [targetApp, setTargetApp] = useState<"stripe" | "hubspot" | "zoho_crm" | "slack">("hubspot");
  const [invoiceId, setInvoiceId] = useState("");
  const [targetNodeId, setTargetNodeId] = useState("");
  const [targetProp, setTargetProp] = useState("stock_units");
  const [targetVal, setTargetVal] = useState("");
  const [webhookUrl, setWebhookUrl] = useState("");
  const [description, setDescription] = useState("");
  const [impact, setImpact] = useState("");
  const [reviewNotes, setReviewNotes] = useState<Record<string, string>>({});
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
      const [wRes, nRes] = await Promise.all([
        apiFetch("/operations/workflows"),
        apiFetch("/graph/nodes?limit=200"),
      ]);
      if (wRes.ok) setItems(await wRes.json());
      if (nRes.ok) setNodes(await nRes.json());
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
    const payload: Record<string, any> = {};
    if (actionMode === "app_writeback") {
      payload.target_app = targetApp;
      if (targetApp === "stripe" && invoiceId.trim()) payload.invoice_id = invoiceId.trim();
    } else if (actionMode === "graph_update" && targetNodeId && targetProp.trim() && targetVal.trim() !== "") {
      payload.node_id = targetNodeId;
      payload.property = targetProp.trim();
      payload.value = targetVal.trim();
    } else if (actionMode === "webhook" && webhookUrl.trim()) {
      payload.webhook_url = webhookUrl.trim();
    }
    try {
      const r = await apiFetch("/operations/workflows", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: title.trim(),
          description: description.trim(),
          workflow_type: actionMode === "webhook" ? "webhook_dispatch" : wType,
          linked_node_id: actionMode === "graph_update" && targetNodeId ? targetNodeId : null,
          payload,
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
      setTargetVal("");
      setWebhookUrl("");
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
        body: JSON.stringify({ action, note: (reviewNotes[id] || "").trim() || null }),
      });
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        throw new Error(j.detail || `Action ${action} failed`);
      }
      const updated = await r.json();
      emitShellRefresh();
      if (action === "execute" && updated?.execution_result?.effects?.length) {
        setNotice(`Executed: ${updated.execution_result.effects.join(" · ")}`);
      } else {
        setNotice(`Workflow marked ${humanize(updated.status)}.`);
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
        subtitle="Governed operational write-backs: draft → submit → approve (with segregation of duties) → execute into graph, tasks, or external webhooks."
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
                      {w.payload?.target_app && <Badge tone="good">{humanize(w.payload.target_app)} Write-Back</Badge>}
                      {w.payload?.webhook_url && <Badge tone="good">Outbound Webhook</Badge>}
                      {w.payload?.property && <Badge tone="good">Graph Write-Back</Badge>}
                    </div>
                    {w.description && <p className="mt-1 text-[12.5px] text-[#475569]">{w.description}</p>}
                    {w.expected_impact && <p className="tnum mt-1 font-mono text-[11.5px] text-[#0F766E]">Expected impact: {w.expected_impact}</p>}
                    {w.note && <p className="mt-1 text-[11.5px] text-[#475569]">Reviewer note: <b>{w.note}</b></p>}
                    {w.execution_result?.effects?.length > 0 && (
                      <p className="mt-1.5 rounded border border-teal-200 bg-[#F0FDFA] px-2.5 py-1 font-mono text-[11px] text-[#0F766E]">
                        Executed ({formatDate(w.executed_at)}): {w.execution_result.effects.join(" · ")}
                      </p>
                    )}
                    <p className="mt-1 font-mono text-[10.5px] text-slate-400">
                      {w.requested_by_email ? `Requested by ${w.requested_by_email} · ` : ""}
                      {w.reviewed_by ? `Reviewed by ${w.reviewed_by} · ` : ""}
                      Updated {formatDate(w.updated_at || w.created_at)}
                    </p>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-2">
                    {w.status === "pending_approval" && canApprove && (
                      <input
                        value={reviewNotes[w.id] || ""}
                        onChange={e => setReviewNotes(p => ({ ...p, [w.id]: e.target.value }))}
                        placeholder="Optional approval/rejection note…"
                        className="w-56 rounded border border-slate-300 bg-[#F8F7F4] px-2.5 py-1 text-[11.5px] text-[#1E293B]"
                      />
                    )}
                    <div className="flex flex-wrap gap-2">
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
                </div>
              ))
            )}
          </div>
        </Card>
      )}

      <SlideDrawer open={drawerOpen} title="Propose Controlled Workflow" subtitle="Draft or submit an operational action with explicit write-back target." onClose={() => setDrawerOpen(false)}>
        <div className="space-y-4">
          <label className="block text-[12px] font-semibold text-[#1E293B]">
            Workflow title
            <input value={title} onChange={e => setTitle(e.target.value)} placeholder="e.g. Increase safety stock +15%" className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B]" />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="block text-[12px] font-semibold text-[#1E293B]">
              Workflow category
              <select value={wType} onChange={e => setWType(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B]">
                <option value="inventory_replenishment">Inventory Replenishment</option>
                <option value="supplier_approval">Supplier Approval</option>
                <option value="operational_change">Operational Change</option>
                <option value="budget_reallocation">Budget Reallocation</option>
                <option value="custom">Custom</option>
              </select>
            </label>
            <label className="block text-[12px] font-semibold text-[#1E293B]">
              Execution write-back
              <select value={actionMode} onChange={e => setActionMode(e.target.value as any)} className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B]">
                <option value="task">Dispatch Operational Task</option>
                <option value="app_writeback">Connected App Write-Back (Stripe / CRM / Slack)</option>
                <option value="graph_update">Update Live Record Property</option>
                <option value="webhook">Slack / Outbound Webhook POST</option>
              </select>
            </label>
          </div>

          {actionMode === "app_writeback" && (
            <div className="space-y-2.5 rounded-md border border-teal-200 bg-[#F0FDFA] p-3">
              <label className="block text-[11.5px] font-semibold text-[#1E293B]">
                Target connected app
                <select value={targetApp} onChange={e => setTargetApp(e.target.value as any)} className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-[12px]">
                  <option value="hubspot">HubSpot CRM — Create Follow-Up Task</option>
                  <option value="zoho_crm">Zoho CRM — Create Follow-Up Task</option>
                  <option value="stripe">Stripe — Send Open Invoice Reminder</option>
                  <option value="slack">Slack — Post Operational Alert</option>
                </select>
              </label>
              {targetApp === "stripe" && (
                <label className="block text-[11.5px] font-semibold text-[#1E293B]">
                  Stripe Invoice ID
                  <input value={invoiceId} onChange={e => setInvoiceId(e.target.value)} placeholder="in_1Ur..." className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-[12px]" />
                </label>
              )}
            </div>
          )}

          {actionMode === "graph_update" && (
            <div className="space-y-2.5 rounded-md border border-teal-200 bg-[#F0FDFA] p-3">
              <label className="block text-[11.5px] font-semibold text-[#1E293B]">
                Target graph object
                <select value={targetNodeId} onChange={e => setTargetNodeId(e.target.value)} className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-[12px]">
                  <option value="">Select object…</option>
                  {nodes.map(n => <option key={n.id} value={n.id}>{n.name} ({n.type})</option>)}
                </select>
              </label>
              <div className="grid grid-cols-2 gap-2">
                <label className="block text-[11.5px] font-semibold text-[#1E293B]">
                  Property
                  <input value={targetProp} onChange={e => setTargetProp(e.target.value)} placeholder="stock_units" className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-[12px]" />
                </label>
                <label className="block text-[11.5px] font-semibold text-[#1E293B]">
                  Approved value
                  <input value={targetVal} onChange={e => setTargetVal(e.target.value)} placeholder="1800" className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-[12px]" />
                </label>
              </div>
            </div>
          )}

          {actionMode === "webhook" && (
            <div className="rounded-md border border-teal-200 bg-[#F0FDFA] p-3">
              <label className="block text-[11.5px] font-semibold text-[#1E293B]">
                HTTPS Slack / ERP / n8n Webhook URL
                <input
                  value={webhookUrl}
                  onChange={e => setWebhookUrl(e.target.value)}
                  type="url"
                  placeholder="https://hooks.slack.com/services/..."
                  className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-[12px]"
                />
              </label>
            </div>
          )}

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
