"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { Plus, Trash } from "@phosphor-icons/react";
import { apiFetch, emitShellRefresh, formatDate, humanize } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { can } from "../../lib/permissions";
import {
  Badge,
  Btn,
  Card,
  ConfirmModal,
  EmptyState,
  ErrorNote,
  PageHeader,
  SectionTitle,
  Skeleton,
  SlideDrawer,
} from "../../components/ui";

const STATUS_TONE: Record<string, "neutral" | "good" | "warn" | "bad"> = {
  open: "warn",
  in_progress: "neutral",
  done: "good",
  blocked: "bad",
};

const PRIO_TONE: Record<string, "neutral" | "good" | "warn" | "bad"> = {
  critical: "bad",
  high: "warn",
  medium: "neutral",
  low: "good",
};

export default function OperationsPage() {
  const { session, loading } = useAuth();
  const [feed, setFeed] = useState<any[]>([]);
  const [tasks, setTasks] = useState<any[]>([]);
  const [assignees, setAssignees] = useState<{ id: string; email: string; role: string }[]>([]);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [priority, setPriority] = useState("medium");
  const [assignee, setAssignee] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<any>(null);
  const [deleting, setDeleting] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [err, setErr] = useState("");

  const canWrite = can(session?.role, "workflow.write");

  async function load() {
    setErr("");
    try {
      const [fRes, tRes, aRes] = await Promise.all([
        apiFetch("/operations/feed?limit=40"),
        apiFetch("/operations/tasks"),
        apiFetch("/operations/assignees"),
      ]);
      if (fRes.ok) setFeed(await fRes.json());
      if (tRes.ok) setTasks(await tRes.json());
      if (aRes.ok) setAssignees(await aRes.json());
      setLoaded(true);
    } catch (e: any) {
      setErr(e?.message || "Failed to load operations");
    }
  }

  useEffect(() => {
    if (!loading && session) load();
  }, [loading, session]);

  async function createTask(e: React.FormEvent) {
    e.preventDefault();
    if (!title.trim()) return;
    setBusy(true);
    setErr("");
    try {
      const r = await apiFetch("/operations/tasks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: title.trim(),
          description: description.trim(),
          priority,
          assignee: assignee.trim() || null,
        }),
      });
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        throw new Error(j.detail || "Could not create task");
      }
      setTitle("");
      setDescription("");
      setAssignee("");
      setDrawerOpen(false);
      emitShellRefresh();
      await load();
    } catch (e: any) {
      setErr(e?.message || "Task creation failed");
    } finally {
      setBusy(false);
    }
  }

  async function setStatus(id: string, status: string) {
    setErr("");
    try {
      const r = await apiFetch(`/operations/tasks/${encodeURIComponent(id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status }),
      });
      if (!r.ok) throw new Error("Failed to update task");
      await load();
    } catch (e: any) {
      setErr(e?.message || "Update failed");
    }
  }

  async function confirmDeleteTask() {
    if (!deleteTarget) return;
    setDeleting(true);
    setErr("");
    try {
      const r = await apiFetch(`/operations/tasks/${encodeURIComponent(deleteTarget.id)}`, { method: "DELETE" });
      if (!r.ok) throw new Error("Could not delete task");
      setDeleteTarget(null);
      await load();
    } catch (e: any) {
      setErr(e?.message || "Delete failed");
    } finally {
      setDeleting(false);
    }
  }

  return (
    <main className="mx-auto max-w-[1440px] space-y-5 px-6 py-5">
      <PageHeader
        kicker="Execute"
        title="Operations Command"
        subtitle="Manage assigned operational tasks and track live activity across workflows, simulations, reports, and audits."
        actions={
          <>
            <Link href="/workflows" className="btn rounded-md border border-slate-200 bg-white px-3 py-1.5 text-[12.5px] font-semibold text-[#1E293B] hover:border-teal-300">
              Workflows
            </Link>
            <Link href="/approvals" className="btn rounded-md border border-slate-200 bg-white px-3 py-1.5 text-[12.5px] font-semibold text-[#1E293B] hover:border-teal-300">
              Approvals
            </Link>
            {canWrite && (
              <Btn onClick={() => setDrawerOpen(true)}>
                <Plus size={13} weight="bold" /> New Task
              </Btn>
            )}
          </>
        }
      />

      {err && <ErrorNote msg={err} />}

      {!loading && !session ? (
        <EmptyState
          title="Sign in to view Operations"
          body="Operational tasks and activity feeds are strictly isolated per tenant."
          action={<Link href="/login" className="btn inline-block rounded-md bg-[#0F766E] px-4 py-2 text-[12.5px] font-semibold text-white">Sign in</Link>}
        />
      ) : !loaded ? (
        <Skeleton className="h-64" />
      ) : (
        <div className="grid gap-5 lg:grid-cols-[1.4fr_1fr]">
          <Card className="p-5">
            <SectionTitle kicker="Execution queue" title={`Operational tasks (${tasks.length})`} hint="Assign, track, and resolve actions arising from risks and approved workflows." />
            <div className="mt-4 divide-y divide-slate-100">
              {tasks.length === 0 ? (
                <p className="py-6 text-[12.5px] text-[#475569]">No operational tasks yet. Click New Task to create one.</p>
              ) : (
                tasks.map((t: any) => (
                  <div key={t.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <p className="text-[13px] font-semibold text-[#1E293B]">{t.title}</p>
                        <Badge tone={STATUS_TONE[t.status] || "neutral"}>{humanize(t.status)}</Badge>
                        <Badge tone={PRIO_TONE[t.priority] || "neutral"}>{humanize(t.priority || "medium")}</Badge>
                      </div>
                      {t.description && <p className="mt-1 text-[12px] text-[#475569]">{t.description}</p>}
                      <p className="mt-1 font-mono text-[10.5px] text-slate-400">
                        {t.assignee ? `Assigned: ${t.assignee} · ` : ""}Created {formatDate(t.created_at)}
                      </p>
                    </div>
                    {canWrite && (
                      <div className="flex shrink-0 items-center gap-2">
                        <select
                          value={t.status}
                          onChange={e => setStatus(t.id, e.target.value)}
                          className="rounded-md border border-slate-300 bg-[#F8F7F4] px-2.5 py-1 text-[12px] text-[#1E293B]"
                        >
                          <option value="open">Open</option>
                          <option value="in_progress">In Progress</option>
                          <option value="blocked">Blocked</option>
                          <option value="done">Done</option>
                        </select>
                        <button
                          type="button"
                          onClick={() => setDeleteTarget(t)}
                          title="Delete task"
                          className="rounded p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600"
                        >
                          <Trash size={14} />
                        </button>
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          </Card>

          <Card className="p-5">
            <SectionTitle kicker="Unified feed" title="Recent operational activity" hint="Workflows, tasks, simulations, reports, and governed changes." />
            <div className="mt-4 max-h-[65vh] divide-y divide-slate-100 overflow-y-auto">
              {feed.length === 0 ? (
                <p className="py-6 text-[12.5px] text-[#475569]">No recent events recorded.</p>
              ) : (
                feed.slice(0, 30).map((ev: any, idx: number) => (
                  <div key={ev.id || idx} className="py-2.5 text-[12.5px]">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-semibold text-[#1E293B]">{ev.title || ev.summary || ev.kind}</span>
                      <Badge>{humanize(ev.kind || "event")}</Badge>
                    </div>
                    {ev.summary && ev.summary !== ev.title && (
                      <p className="mt-0.5 truncate text-[11.5px] text-[#475569]">{ev.summary}</p>
                    )}
                    <p className="tnum mt-0.5 font-mono text-[10.5px] text-slate-400">
                      {formatDate(ev.timestamp || ev.created_at)}{ev.actor ? ` · ${ev.actor}` : ""}
                    </p>
                  </div>
                ))
              )}
            </div>
          </Card>
        </div>
      )}

      <SlideDrawer open={drawerOpen} title="New Operational Task" subtitle="Assign an operational follow-up tracked in the audit feed." onClose={() => setDrawerOpen(false)}>
        <form onSubmit={createTask} className="space-y-4">
          <label className="block text-[12px] font-semibold text-[#1E293B]">
            Task title
            <input value={title} onChange={e => setTitle(e.target.value)} required placeholder="e.g. Expedite replenishment for Supplier A" className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B]" />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="block text-[12px] font-semibold text-[#1E293B]">
              Priority
              <select value={priority} onChange={e => setPriority(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B]">
                <option value="low">Low</option>
                <option value="medium">Medium</option>
                <option value="high">High</option>
                <option value="critical">Critical</option>
              </select>
            </label>
            <label className="block text-[12px] font-semibold text-[#1E293B]">
              Assignee
              {assignees.length > 0 ? (
                <select value={assignee} onChange={e => setAssignee(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B]">
                  <option value="">Unassigned</option>
                  {assignees.map(m => (
                    <option key={m.id} value={m.email}>{m.email} ({m.role})</option>
                  ))}
                </select>
              ) : (
                <input value={assignee} onChange={e => setAssignee(e.target.value)} placeholder="ops@company.com" className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B]" />
              )}
            </label>
          </div>
          <label className="block text-[12px] font-semibold text-[#1E293B]">
            Context / notes
            <textarea rows={3} value={description} onChange={e => setDescription(e.target.value)} placeholder="Link to risk finding or simulation rationale…" className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13px] text-[#1E293B]" />
          </label>
          <div className="flex justify-end gap-2 pt-2">
            <Btn variant="ghost" onClick={() => setDrawerOpen(false)}>Cancel</Btn>
            <Btn type="submit" disabled={busy || !title.trim()}>{busy ? "Creating…" : "Create task"}</Btn>
          </div>
        </form>
      </SlideDrawer>

      <ConfirmModal
        open={Boolean(deleteTarget)}
        title="Delete task?"
        body={`Remove "${deleteTarget?.title || "this task"}" from the operations queue?`}
        confirmLabel="Delete task"
        busy={deleting}
        onConfirm={confirmDeleteTask}
        onClose={() => setDeleteTarget(null)}
      />
    </main>
  );
}
