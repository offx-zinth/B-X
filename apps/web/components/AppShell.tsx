"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowsLeftRight,
  CaretUpDown,
  ChartBar,
  Check,
  CheckSquareOffset,
  Database,
  FileText,
  FlowArrow,
  GearSix,
  GitBranch,
  House,
  Lightning,
  List,
  ListChecks,
  MagnifyingGlass,
  Play,
  Plus,
  Robot,
  ShareNetwork,
  SidebarSimple,
  SignOut,
  Table,
  Target,
} from "@phosphor-icons/react";
import { useAuth } from "../lib/auth";
import { apiFetch } from "../lib/api";
import { formatRelativeSync } from "../lib/executive";
import { roleTone } from "../lib/permissions";
import { invalidate, query } from "../lib/query";
import BrandLogo from "./BrandLogo";
import { Badge } from "./ui";

type NavItem = { href: string; label: string; icon: any; group: string; badgeKey?: "approvals" };

const SECTIONS: { label: string; items: NavItem[] }[] = [
  {
    label: "Home",
    items: [{ href: "/dashboard", label: "Overview", icon: House, group: "Home" }],
  },
  {
    label: "Analyze",
    items: [
      { href: "/analytics", label: "Analytics", icon: ChartBar, group: "Analyze" },
      { href: "/reports", label: "Reports", icon: FileText, group: "Analyze" },
      { href: "/data-explorer", label: "Data Explorer", icon: Table, group: "Analyze" },
    ],
  },
  {
    label: "Understand",
    items: [
      { href: "/workspace", label: "Business Graph", icon: ShareNetwork, group: "Understand" },
      { href: "/intelligence", label: "Intelligence", icon: Robot, group: "Understand" },
      { href: "/dependencies", label: "Dependencies", icon: GitBranch, group: "Understand" },
    ],
  },
  {
    label: "Decide",
    items: [
      { href: "/simulations", label: "Simulations", icon: Play, group: "Decide" },
      { href: "/optimization", label: "Optimization", icon: Target, group: "Decide" },
      { href: "/scenario-comparison", label: "Compare Runs", icon: ArrowsLeftRight, group: "Decide" },
    ],
  },
  {
    label: "Execute",
    items: [
      { href: "/operations", label: "Operations", icon: ListChecks, group: "Execute" },
      { href: "/workflows", label: "Workflows", icon: FlowArrow, group: "Execute" },
      { href: "/approvals", label: "Approvals", icon: CheckSquareOffset, group: "Execute", badgeKey: "approvals" },
    ],
  },
  {
    label: "Platform",
    items: [
      { href: "/data-sources", label: "Data Sources", icon: Database, group: "Platform" },
      { href: "/settings", label: "Settings", icon: GearSix, group: "Platform" },
    ],
  },
];

const ALL_ITEMS = SECTIONS.flatMap(s => s.items);
const AUTH_PATHS = new Set(["/", "/login", "/signup", "/onboarding", "/privacy", "/terms"]);

type DashStatus = { graph_status?: string; data_freshness?: any; business_state?: any } | null;

export default function AppShell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const router = useRouter();
  const { session, loading, logout, switchOrg } = useAuth();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [cmdOpen, setCmdOpen] = useState(false);
  const [cmdQuery, setCmdQuery] = useState("");
  const [cmdIdx, setCmdIdx] = useState(0);
  const [st, setSt] = useState<DashStatus>(null);
  const [pendingApprovals, setPendingApprovals] = useState(0);
  const [entities, setEntities] = useState<{ id: string; name: string; type: string }[]>([]);
  const [workspaces, setWorkspaces] = useState<{ tenant_id: string; name: string; role: string; active: boolean }[]>([]);
  const [wsOpen, setWsOpen] = useState(false);
  const [newOrgName, setNewOrgName] = useState("");
  const [creatingOrg, setCreatingOrg] = useState(false);

  const isAuthPage = AUTH_PATHS.has(path);

  const loadShellStatus = useCallback((force = false) => {
    if (!session || isAuthPage) return;
    if (force) invalidate(`dashboard:${session.email}`);
    query<DashStatus>(
      `dashboard:${session.email}`,
      async () => {
        const r = await apiFetch("/dashboard/");
        return r.ok ? r.json() : null;
      },
      force ? 0 : 20_000,
    ).then(j => { if (j) setSt(j); }).catch(() => null);

    apiFetch("/operations/approvals")
      .then(r => (r.ok ? r.json() : []))
      .then(list => { if (Array.isArray(list)) setPendingApprovals(list.length); })
      .catch(() => null);

    apiFetch("/auth/workspaces")
      .then(r => (r.ok ? r.json() : []))
      .then(list => { if (Array.isArray(list)) setWorkspaces(list); })
      .catch(() => null);
  }, [session, isAuthPage]);

  async function handleCreateOrg(e: React.FormEvent) {
    e.preventDefault();
    if (!newOrgName.trim() || creatingOrg) return;
    setCreatingOrg(true);
    try {
      const r = await apiFetch("/auth/workspaces", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ org: newOrgName.trim() }),
      });
      if (r.ok) {
        const j = await r.json();
        setNewOrgName("");
        setWsOpen(false);
        await switchOrg(j.tenant_id);
      }
    } finally {
      setCreatingOrg(false);
    }
  }

  useEffect(() => {
    loadShellStatus(false);
  }, [loadShellStatus, path]);

  useEffect(() => {
    const handler = () => loadShellStatus(true);
    window.addEventListener("bx:refresh-shell", handler);
    return () => window.removeEventListener("bx:refresh-shell", handler);
  }, [loadShellStatus]);

  useEffect(() => {
    setMobileOpen(false);
  }, [path]);

  useEffect(() => {
    if (!cmdOpen || !session) return;
    apiFetch("/graph/nodes?limit=500")
      .then(r => (r.ok ? r.json() : []))
      .then(list => { if (Array.isArray(list)) setEntities(list); })
      .catch(() => null);
  }, [cmdOpen, session]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdQuery("");
        setCmdIdx(0);
        setCmdOpen(o => !o);
      }
      if (e.key === "Escape") {
        setCmdOpen(false);
        setMobileOpen(false);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const currentItem = ALL_ITEMS.find(i => path === i.href);
  const ql = cmdQuery.trim().toLowerCase();
  const cmdRoutes = useMemo(
    () => ALL_ITEMS.filter(i => !ql || `${i.label} ${i.group}`.toLowerCase().includes(ql)),
    [ql],
  );
  const cmdEntities = useMemo(
    () => (ql ? entities.filter(e => `${e.name} ${e.type}`.toLowerCase().includes(ql)).slice(0, 8) : []),
    [entities, ql],
  );

  const flatCmd = useMemo(() => {
    const items: { kind: "route" | "entity"; id: string; label: string; meta: string; href: string; icon?: any }[] = [];
    for (const r of cmdRoutes) {
      items.push({ kind: "route", id: `r:${r.href}`, label: r.label, meta: r.group, href: r.href, icon: r.icon });
    }
    for (const e of cmdEntities) {
      items.push({ kind: "entity", id: `e:${e.id}`, label: e.name, meta: e.type, href: `/dependencies?node=${encodeURIComponent(e.id)}` });
    }
    return items;
  }, [cmdRoutes, cmdEntities]);

  useEffect(() => {
    setCmdIdx(0);
  }, [ql, cmdOpen]);

  function onCmdKeyDown(e: React.KeyboardEvent) {
    if (!flatCmd.length) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setCmdIdx(i => (i + 1) % flatCmd.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setCmdIdx(i => (i - 1 + flatCmd.length) % flatCmd.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      const target = flatCmd[cmdIdx] || flatCmd[0];
      if (target) {
        setCmdOpen(false);
        router.push(target.href);
      }
    }
  }

  if (isAuthPage) {
    return <div className="min-h-[100dvh] bg-[#F8F7F4]">{children}</div>;
  }

  const gs = st?.graph_status;
  const connectedCount = st?.business_state?.connected_systems ?? st?.data_freshness?.connected_systems ?? 0;
  const syncLabel = formatRelativeSync(st?.data_freshness?.last_observed);
  const dot = gs === "live" ? "bg-[#0D9488]" : gs === "stale" ? "bg-amber-500" : "bg-slate-400";
  const initials = (session?.email || "BX").slice(0, 2).toUpperCase();
  const fullBleed = path === "/workspace";

  const sidebarContent = (isCollapsed: boolean) => (
    <>
      <div className="relative flex h-12 shrink-0 items-center justify-between border-b border-slate-800 px-3">
        <button
          type="button"
          onClick={() => !isCollapsed && setWsOpen(o => !o)}
          className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
          title="Switch or create organization workspace"
        >
          <span className="grid h-7 w-7 shrink-0 place-items-center rounded-md bg-[#0D9488] text-white">
            <BrandLogo className="h-[18px] w-[18px]" />
          </span>
          {!isCollapsed && (
            <div className="min-w-0 flex-1 leading-none">
              <p className="truncate font-display text-[13.5px] font-semibold tracking-tight text-white">B-X Nexus</p>
              <p className="mt-0.5 flex items-center gap-1 truncate font-mono text-[9.5px] text-teal-300/80">
                <span className="truncate">{session?.org || "Workspace"}</span>
                <CaretUpDown size={10} className="shrink-0 text-slate-400" />
              </p>
            </div>
          )}
        </button>
        {!isCollapsed && (
          <button
            type="button"
            onClick={() => setCollapsed(true)}
            aria-label="Collapse sidebar"
            title="Collapse sidebar"
            className="hidden rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white md:inline-flex"
          >
            <SidebarSimple size={15} />
          </button>
        )}
        {wsOpen && !isCollapsed && (
          <div className="absolute left-2 right-2 top-12 z-50 rounded-lg border border-slate-700 bg-[#0F172A] p-2 shadow-2xl">
            <p className="px-2 pb-1 font-mono text-[9.5px] uppercase tracking-[0.12em] text-slate-400">Organizations</p>
            <div className="max-h-40 space-y-0.5 overflow-y-auto">
              {workspaces.map(w => (
                <button
                  key={w.tenant_id}
                  type="button"
                  onClick={async () => {
                    setWsOpen(false);
                    if (!w.active) await switchOrg(w.tenant_id);
                  }}
                  className={`flex w-full items-center justify-between gap-2 rounded px-2 py-1.5 text-left text-[12px] ${
                    w.active ? "bg-[#0D9488]/20 text-white" : "text-slate-300 hover:bg-slate-800"
                  }`}
                >
                  <span className="truncate font-medium">{w.name}</span>
                  {w.active ? <Check size={12} className="shrink-0 text-[#14B8A6]" /> : <span className="font-mono text-[9.5px] text-slate-400">{w.role}</span>}
                </button>
              ))}
            </div>
            <form onSubmit={handleCreateOrg} className="mt-2 flex gap-1 border-t border-slate-800 pt-2">
              <input
                value={newOrgName}
                onChange={e => setNewOrgName(e.target.value)}
                placeholder="New org name…"
                className="min-w-0 flex-1 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-white outline-none focus:border-[#0D9488]"
              />
              <button
                type="submit"
                disabled={creatingOrg || !newOrgName.trim()}
                className="inline-flex items-center rounded bg-[#0D9488] px-2 py-1 text-[11px] font-semibold text-white disabled:opacity-40"
                title="Create new organization"
              >
                <Plus size={12} weight="bold" />
              </button>
            </form>
          </div>
        )}
      </div>

      <nav className="min-h-0 flex-1 overflow-y-auto px-2 py-2" aria-label="Application">
        {isCollapsed && (
          <button
            type="button"
            onClick={() => setCollapsed(false)}
            aria-label="Expand sidebar"
            title="Expand sidebar"
            className="mb-2 flex w-full justify-center rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <SidebarSimple size={16} />
          </button>
        )}

        {SECTIONS.map(sec => (
          <div key={sec.label} className="mb-3 last:mb-0">
            {!isCollapsed && (
              <p className="px-2 pb-1 font-mono text-[9.5px] font-semibold uppercase tracking-[0.12em] text-slate-500">
                {sec.label}
              </p>
            )}
            <div className="space-y-0.5">
              {sec.items.map(item => {
                const active = path === item.href;
                const Icon = item.icon;
                const showCount = item.badgeKey === "approvals" && pendingApprovals > 0;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    title={isCollapsed ? item.label : undefined}
                    aria-current={active ? "page" : undefined}
                    className={`relative flex items-center gap-2.5 rounded-md px-2 py-1.5 text-[12.5px] font-medium transition-colors ${
                      active
                        ? "bg-[#0D9488]/20 text-white"
                        : "text-slate-300 hover:bg-slate-800/80 hover:text-white"
                    }`}
                  >
                    {active && <span className="absolute inset-y-1 left-0 w-[2.5px] rounded-r bg-[#0D9488]" />}
                    <Icon size={16} weight={active ? "fill" : "regular"} className={`shrink-0 ${active ? "text-[#14B8A6]" : "text-slate-400"}`} />
                    {!isCollapsed && (
                      <>
                        <span className="truncate">{item.label}</span>
                        {showCount && (
                          <span className="tnum ml-auto rounded bg-[#0D9488] px-1.5 py-0 font-mono text-[10px] font-semibold text-white">
                            {pendingApprovals}
                          </span>
                        )}
                      </>
                    )}
                  </Link>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      <div className="shrink-0 border-t border-slate-800 bg-slate-900/50 p-2.5">
        {!loading && session ? (
          <div className={`flex items-center gap-2 ${isCollapsed ? "justify-center" : ""}`}>
            <span className="grid h-7 w-7 shrink-0 place-items-center rounded-md bg-slate-700 font-mono text-[10.5px] font-bold text-white">
              {initials}
            </span>
            {!isCollapsed && (
              <>
                <div className="min-w-0 flex-1 leading-tight">
                  <p className="truncate text-[11.5px] font-semibold text-white">{session.email}</p>
                  <p className="font-mono text-[9.5px] text-teal-300">{session.role}</p>
                </div>
                <button
                  type="button"
                  onClick={logout}
                  title="Sign out"
                  aria-label="Sign out"
                  className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
                >
                  <SignOut size={15} />
                </button>
              </>
            )}
          </div>
        ) : (
          <Link href="/login" className="block rounded-md bg-[#0D9488] px-2 py-1 text-center text-[12px] font-semibold text-white">
            {isCollapsed ? "→" : "Sign in"}
          </Link>
        )}
      </div>
    </>
  );

  return (
    <div className="flex h-[100dvh] w-full overflow-hidden bg-[#F8F7F4] text-[#1E293B]">
      {/* Desktop Sidebar */}
      <aside
        className={`hidden shrink-0 flex-col border-r border-slate-800 bg-[#1E293B] text-slate-200 transition-[width] duration-150 md:flex ${
          collapsed ? "w-[56px]" : "w-[220px]"
        }`}
      >
        {sidebarContent(collapsed)}
      </aside>

      {/* Mobile Sidebar Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-[75] flex md:hidden" onClick={() => setMobileOpen(false)}>
          <aside
            className="flex w-[240px] flex-col border-r border-slate-800 bg-[#1E293B] text-slate-200 shadow-2xl"
            onClick={e => e.stopPropagation()}
          >
            {sidebarContent(false)}
          </aside>
          <div className="flex-1 bg-slate-900/40" />
        </div>
      )}

      {/* Right Main Application Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-10 shrink-0 items-center justify-between gap-3 border-b border-slate-200 bg-white px-3 md:px-4">
          <div className="flex min-w-0 items-center gap-2 text-[12px]">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation"
              className="rounded p-1 text-[#475569] hover:bg-slate-100 md:hidden"
            >
              <List size={16} />
            </button>
            <span className="hidden truncate text-[#475569] sm:inline">{session?.org || "Workspace"}</span>
            <span className="hidden text-slate-300 sm:inline">/</span>
            <span className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.08em] text-[#0F766E]">
              {currentItem?.group || "App"}
            </span>
            <span className="text-slate-300">/</span>
            <span className="truncate font-semibold text-[#1E293B]">{currentItem?.label || "B-X Nexus"}</span>
          </div>

          <button
            type="button"
            onClick={() => { setCmdQuery(""); setCmdIdx(0); setCmdOpen(true); }}
            className="hidden w-72 items-center justify-between rounded-md border border-slate-200 bg-[#F8F7F4] px-2.5 py-1 text-[11.5px] text-[#475569] hover:border-slate-300 md:flex"
          >
            <span className="flex items-center gap-1.5">
              <MagnifyingGlass size={13} />
              Search views or objects…
            </span>
            <kbd className="rounded border border-slate-200 bg-white px-1 font-mono text-[10px] text-slate-500">⌘K</kbd>
          </button>

          <div className="flex shrink-0 items-center gap-2">
            {pendingApprovals > 0 && (
              <Link href="/approvals">
                <Badge tone="warn">
                  <Lightning size={11} weight="fill" /> {pendingApprovals} pending
                </Badge>
              </Link>
            )}
            <Link
              href="/data-sources"
              title={`${connectedCount} connected ${connectedCount === 1 ? "app" : "apps"} · ${st?.business_state?.nodes ?? 0} tracked business records · ${syncLabel}`}
              className="flex items-center gap-1.5 rounded-md border border-slate-200 bg-[#F8F7F4] px-2.5 py-0.5 text-[11px] font-medium text-[#475569] transition-colors hover:border-teal-300 hover:text-[#1E293B]"
            >
              <span className={`h-1.5 w-1.5 rounded-full ${dot}`} />
              {gs === "stale" ? "Sync needed" : connectedCount > 0 ? `Live · ${connectedCount} ${connectedCount === 1 ? "app" : "apps"}` : "Live"}
            </Link>
            {session && <Badge tone={roleTone(session.role)}>{session.role}</Badge>}
          </div>
        </header>

        <div id="content" className={`min-h-0 flex-1 ${fullBleed ? "overflow-hidden" : "overflow-y-auto"}`}>
          {children}
        </div>
      </div>

      {/* ⌘K Command Palette */}
      {cmdOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Command palette"
          className="fixed inset-0 z-[70] flex items-start justify-center bg-slate-900/40 px-4 pt-[14vh] backdrop-blur-[1px]"
          onClick={() => setCmdOpen(false)}
        >
          <div className="w-full max-w-lg overflow-hidden rounded-xl border border-slate-300 bg-white shadow-2xl" onClick={e => e.stopPropagation()}>
            <div className="flex items-center gap-2 border-b border-slate-200 px-3.5 py-2.5">
              <MagnifyingGlass size={15} className="text-[#475569]" />
              <input
                autoFocus
                value={cmdQuery}
                onChange={e => setCmdQuery(e.target.value)}
                onKeyDown={onCmdKeyDown}
                placeholder="Jump to module, view, or business object…"
                className="flex-1 bg-transparent text-[13.5px] text-[#1E293B] outline-none placeholder:text-slate-400"
              />
              <kbd className="rounded border border-slate-200 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">↑↓ ↵</kbd>
            </div>
            <div className="max-h-80 overflow-y-auto p-2">
              {cmdRoutes.length > 0 && (
                <p className="px-2 pb-1 font-mono text-[9.5px] font-semibold uppercase tracking-[0.12em] text-slate-400">Views</p>
              )}
              {cmdRoutes.map((item, idx) => {
                const Icon = item.icon;
                const active = idx === cmdIdx;
                return (
                  <button
                    key={item.href}
                    type="button"
                    onMouseEnter={() => setCmdIdx(idx)}
                    onClick={() => { setCmdOpen(false); router.push(item.href); }}
                    className={`flex w-full items-center gap-2.5 rounded-md px-2.5 py-1.5 text-left text-[13px] ${
                      active ? "bg-[#F0FDFA] text-[#0F766E]" : "text-[#1E293B] hover:bg-slate-50"
                    }`}
                  >
                    <Icon size={15} className={active ? "text-[#0F766E]" : "text-[#475569]"} />
                    <span className="font-medium">{item.label}</span>
                    <span className="ml-auto font-mono text-[10px] text-slate-400">{item.group}</span>
                  </button>
                );
              })}
              {cmdEntities.length > 0 && (
                <>
                  <p className="mt-2 px-2 pb-1 font-mono text-[9.5px] font-semibold uppercase tracking-[0.12em] text-slate-400">Objects</p>
                  {cmdEntities.map((ent, j) => {
                    const globalIdx = cmdRoutes.length + j;
                    const active = globalIdx === cmdIdx;
                    return (
                      <button
                        key={ent.id}
                        type="button"
                        onMouseEnter={() => setCmdIdx(globalIdx)}
                        onClick={() => { setCmdOpen(false); router.push(`/dependencies?node=${encodeURIComponent(ent.id)}`); }}
                        className={`flex w-full items-center justify-between rounded-md px-2.5 py-1.5 text-left text-[13px] ${
                          active ? "bg-[#F0FDFA] text-[#0F766E]" : "text-[#1E293B] hover:bg-slate-50"
                        }`}
                      >
                        <span className="truncate font-medium">{ent.name}</span>
                        <span className="ml-2 shrink-0 font-mono text-[10px] text-slate-400">{ent.type}</span>
                      </button>
                    );
                  })}
                </>
              )}
              {flatCmd.length === 0 && (
                <p className="px-3 py-6 text-center text-[12.5px] text-[#475569]">No matching views or objects.</p>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
