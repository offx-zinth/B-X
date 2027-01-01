"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  ArrowClockwise,
  CheckCircle,
  Database,
  GitBranch,
  Plug,
  PlugsConnected,
  Plus,
  Trash,
  UploadSimple,
  WarningCircle,
  X,
} from "@phosphor-icons/react";
import { API, apiFetch, apiForm, emitShellRefresh, formatDate } from "../lib/api";
import { useAuth } from "../lib/auth";
import { can } from "../lib/permissions";
import { Badge, Btn, Card, ConfirmModal, EmptyState, ErrorNote, SectionTitle, Skeleton } from "./ui";
import AiOnboardingPanel from "./AiOnboardingPanel";

type ConnectorField = { key: string; label: string; type: string; required?: boolean; placeholder?: string };
type CatalogConnector = {
  key: string;
  name: string;
  category: string;
  auth_type: string;
  description: string;
  entities_mapped: string[];
  capabilities: string[];
  config_fields: ConnectorField[];
  live_api?: boolean;
  oauth_1click?: boolean;
  oauth_platform_configured?: boolean;
  sync_strategy?: string;
};
type Connection = {
  id: string;
  provider_key: string;
  provider_name: string;
  category: string;
  name: string;
  config: Record<string, string>;
  sync_mode: string;
  next_sync_at?: string | null;
  enabled: boolean;
  health: string;
  entities_mapped: string[];
  webhook_url: string;
  webhook_secret?: string;
  last_sync_at?: string | null;
  records_synced: number;
  nodes_linked: number;
  edges_linked: number;
  live_api?: boolean;
  coming_soon?: boolean;
};
type SyncRun = {
  id: string;
  connector_name: string;
  provider_key: string;
  status: string;
  trigger: string;
  rows_synced: number;
  nodes_linked: number;
  edges_linked: number;
  graph_version?: number;
  duration_ms: number;
  started_at: string;
  error?: string | null;
};
type FileSource = { id: string; filename: string; row_count: number; status: string; kind?: string; error?: string };
type Biz = { key: string; label: string; description: string; files: string[]; nodes: number; formulas: number };

const HEALTH_TONE: Record<string, "good" | "warn" | "bad" | "neutral"> = {
  healthy: "good",
  configured: "neutral",
  degraded: "warn",
  error: "bad",
};

export default function IntegrationsHub() {
  const { session, loading: authLoading } = useAuth();
  const [tab, setTab] = useState<"connected" | "onboard" | "catalog" | "lineage" | "runs">("connected");
  const [catalog, setCatalog] = useState<CatalogConnector[]>([]);
  const [categories, setCategories] = useState<string[]>([]);
  const [connections, setConnections] = useState<Connection[]>([]);
  const [runs, setRuns] = useState<SyncRun[]>([]);
  const [lineage, setLineage] = useState<any>(null);
  const [sources, setSources] = useState<FileSource[]>([]);
  const [samples, setSamples] = useState<Biz[]>([]);
  const [catFilter, setCatFilter] = useState("All");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  // Connect modal state
  const [modalSpec, setModalSpec] = useState<CatalogConnector | null>(null);
  const [connName, setConnName] = useState("");
  const [syncMode, setSyncMode] = useState("hourly");
  const [cfgVals, setCfgVals] = useState<Record<string, string>>({});
  const [showAdvancedCreds, setShowAdvancedCreds] = useState(false);
  const [oauthShop, setOauthShop] = useState("");
  const [saving, setSaving] = useState(false);
  const [disconnectTarget, setDisconnectTarget] = useState<Connection | null>(null);
  const [copiedWh, setCopiedWh] = useState("");
  const [oneTimeSecret, setOneTimeSecret] = useState<{ name: string; secret: string; url: string } | null>(null);

  const canWrite = can(session?.role, "ingest.write");

  const load = useCallback(async () => {
    if (!session) { setLoading(false); return; }
    setErr("");
    try {
      const [cRes, lRes, rRes, linRes, sRes, bRes] = await Promise.all([
        apiFetch("/integrations/catalog"),
        apiFetch("/integrations/"),
        apiFetch("/integrations/runs?limit=50"),
        apiFetch("/integrations/lineage"),
        apiFetch("/ingest/sources"),
        apiFetch("/ingest/sample-catalog"),
      ]);
      if (cRes.ok) {
        const cj = await cRes.json();
        setCatalog(cj.connectors || []);
        setCategories(["All", ...(cj.categories || [])]);
      }
      if (lRes.ok) setConnections(await lRes.json());
      if (rRes.ok) setRuns(await rRes.json());
      if (linRes.ok) setLineage(await linRes.json());
      if (sRes.ok) setSources(await sRes.json());
      if (bRes.ok) {
        const bj = await bRes.json();
        setSamples(bj.businesses || []);
      }
    } catch (e: any) {
      setErr(e?.message || "Failed to load integrations hub");
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    if (!authLoading) load();
  }, [authLoading, load]);

  // Automatic OAuth callback handler (Composio Connect Link + direct platform OAuth + legacy Zoho redirect)
  useEffect(() => {
    if (authLoading || !session || typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const composioState = params.get("composio_state");
    if (composioState) {
      let pending: any = null;
      try {
        pending = JSON.parse(sessionStorage.getItem("bx_composio_pending") || "null");
        sessionStorage.removeItem("bx_composio_pending");
      } catch {}
      let providerKey = String(pending?.provider || "");
      if (!providerKey) {
        try {
          const raw = composioState.split(".")[0].replace(/-/g, "+").replace(/_/g, "/");
          const parsed = JSON.parse(atob(raw + "=".repeat((4 - (raw.length % 4)) % 4)));
          providerKey = String(parsed.provider_key || "");
        } catch {}
      }
      const caId = params.get("connected_account_id") || params.get("connectedAccountId") || String(pending?.connected_account_id || "");
      window.history.replaceState({}, "", window.location.pathname);
      if (providerKey && caId) {
        setMsg(`Completing ${providerKey} 1-click OAuth and syncing live records…`);
        setErr("");
        apiFetch(`/integrations/oauth/${encodeURIComponent(providerKey)}/composio-complete`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ state: composioState, connected_account_id: caId }),
        })
          .then(async r => {
            const j = await r.json().catch(() => ({}));
            if (!r.ok) throw new Error(j.detail || "OAuth authorization failed");
            emitShellRefresh();
            await load();
            setMsg(`${j.integration?.provider_name || providerKey} connected and synced live!`);
          })
          .catch((e: any) => {
            setErr(e?.message || "OAuth authorization failed");
            setMsg("");
          });
      }
      return;
    }

    const code = params.get("code");
    if (!code) return;
    const state = params.get("state") || "";
    const redirectUri = `${window.location.origin}${window.location.pathname}`;
    const accountsServer = params.get("accounts-server") || "https://accounts.zoho.com";
    const shop = params.get("shop") || "";
    const realmId = params.get("realmId") || "";
    window.history.replaceState({}, "", window.location.pathname);

    let platformProvider = "";
    if (state.includes(".")) {
      try {
        const raw = state.split(".")[0].replace(/-/g, "+").replace(/_/g, "/");
        const parsed = JSON.parse(atob(raw + "=".repeat((4 - (raw.length % 4)) % 4)));
        platformProvider = String(parsed.provider_key || "");
      } catch {}
    }

    if (platformProvider) {
      setMsg(`Completing ${platformProvider} authorization and syncing live records…`);
      setErr("");
      apiFetch(`/integrations/oauth/${encodeURIComponent(platformProvider)}/exchange`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code, state, redirect_uri: redirectUri, shop_domain: shop, realm_id: realmId, accounts_server: accountsServer }),
      })
        .then(async r => {
          const j = await r.json().catch(() => ({}));
          if (!r.ok) throw new Error(j.detail || "OAuth exchange failed");
          emitShellRefresh();
          await load();
          setMsg(`${j.integration?.provider_name || platformProvider} connected and synced live!`);
        })
        .catch((e: any) => {
          setErr(e?.message || "OAuth authorization failed");
          setMsg("");
        });
      return;
    }

    setMsg("Completing Zoho OAuth authorization…");
    setErr("");
    apiFetch("/integrations/oauth/zoho/exchange", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, accounts_server: accountsServer, redirect_uri: redirectUri }),
    })
      .then(async r => {
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(j.detail || "OAuth exchange failed");
        const cid = j.integration?.id;
        setMsg("Zoho CRM authorized! Syncing live CRM records…");
        if (cid) {
          await apiFetch(`/integrations/${encodeURIComponent(cid)}/sync`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ live: true }),
          });
        }
        emitShellRefresh();
        await load();
        setMsg("Zoho CRM connected and synced live!");
      })
      .catch((e: any) => {
        setErr(e?.message || "Zoho OAuth failed");
        setMsg("");
      });
  }, [authLoading, session, load]);

  function openConnect(spec: CatalogConnector) {
    setModalSpec(spec);
    setConnName(`${spec.name} — Prod`);
    setSyncMode("hourly");
    setCfgVals({});
    setOauthShop("");
    setShowAdvancedCreds(!spec.oauth_1click);
    setErr("");
  }

  async function startOneClickOAuth(spec: CatalogConnector) {
    setSaving(true);
    setErr("");
    setMsg("");
    try {
      const r = await apiFetch(`/integrations/oauth/${encodeURIComponent(spec.key)}/start`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ return_to: "/data-sources", shop_domain: oauthShop }),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.detail || `Could not authorize ${spec.name}`);
      if (j.mode === "redirect" && j.authorize_url) {
        if (j.connected_account_id) {
          try {
            sessionStorage.setItem(
              "bx_composio_pending",
              JSON.stringify({
                provider: spec.key,
                state: j.state,
                connected_account_id: j.connected_account_id,
              }),
            );
          } catch {}
        }
        window.location.href = j.authorize_url;
        return;
      }
      setShowAdvancedCreds(true);
      setErr(`Live 1-click OAuth is not configured for ${spec.name} yet on this server. Enter your ${spec.name} credentials below to connect a real account.`);
    } catch (e: any) {
      setErr(e?.message || "1-click OAuth failed");
    } finally {
      setSaving(false);
    }
  }

  async function saveConnection(e: React.FormEvent) {
    e.preventDefault();
    if (!modalSpec) return;
    setSaving(true); setErr(""); setMsg("");
    try {
      const r = await apiFetch("/integrations/", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider_key: modalSpec.key,
          name: connName.trim() || modalSpec.name,
          config: cfgVals,
          sync_mode: syncMode,
        }),
      });
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        throw new Error(j.detail || "Failed to save integration");
      }
      const created = await r.json();
      setModalSpec(null);
      setTab("connected");
      emitShellRefresh();
      if (created.webhook_secret) {
        setOneTimeSecret({
          name: created.name,
          secret: created.webhook_secret,
          url: `${API}${created.webhook_url}`,
        });
      }
      setMsg(`Connected ${created.name}. ${modalSpec.live_api ? "Click Sync to pull live records." : "Push JSON to its Webhook URL or import via AI Onboarding."}`);
      await load();
    } catch (e: any) {
      setErr(e?.message || "Connection failed");
    } finally {
      setSaving(false);
    }
  }

  async function rotateSecret(id: string) {
    setBusyId(`rot:${id}`); setErr(""); setMsg("");
    try {
      const r = await apiFetch(`/integrations/${encodeURIComponent(id)}/rotate-webhook-secret`, { method: "POST" });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "Rotate failed");
      if (j.webhook_secret) {
        setOneTimeSecret({ name: j.name, secret: j.webhook_secret, url: `${API}${j.webhook_url}` });
      }
      setMsg(`Rotated webhook signing secret for ${j.name}. Copy it now — it will not be shown again.`);
    } catch (e: any) {
      setErr(e?.message || "Rotate failed");
    } finally {
      setBusyId("");
    }
  }

  async function testConn(id: string) {
    setBusyId(`test:${id}`); setErr(""); setMsg("");
    try {
      const r = await apiFetch(`/integrations/${encodeURIComponent(id)}/test`, { method: "POST" });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "Test failed");
      setMsg(j.ok ? `Connection healthy — ${j.detail}` : `Connection degraded — ${j.detail}`);
      await load();
    } catch (e: any) {
      setErr(e?.message || "Test failed");
    } finally {
      setBusyId("");
    }
  }

  async function syncConn(id: string, name: string) {
    setBusyId(`sync:${id}`); setErr(""); setMsg("");
    try {
      const r = await apiFetch(`/integrations/${encodeURIComponent(id)}/sync`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "Sync failed");
      emitShellRefresh();
      setMsg(
        `Synced ${name}: ${j.graph?.rows ?? 0} records → ${j.graph?.nodes ?? 0} entities, ${j.graph?.edges ?? 0} links (graph v${j.graph?.version ?? "?"}).`,
      );
      await load();
    } catch (e: any) {
      setErr(e?.message || "Sync failed");
    } finally {
      setBusyId("");
    }
  }

  async function confirmDisconnect() {
    if (!disconnectTarget) return;
    const id = disconnectTarget.id;
    setBusyId(`del:${id}`); setErr(""); setMsg("");
    try {
      const r = await apiFetch(`/integrations/${encodeURIComponent(id)}`, { method: "DELETE" });
      if (!r.ok) throw new Error("Disconnect failed");
      setDisconnectTarget(null);
      emitShellRefresh();
      setMsg("Integration disconnected.");
      await load();
    } catch (e: any) {
      setErr(e?.message || "Disconnect failed");
    } finally {
      setBusyId("");
    }
  }

  async function uploadFile(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (!f) return;
    setErr(""); setMsg(`Ingesting ${f.name}…`);
    try {
      const r = await apiForm("/ingest/upload", f);
      emitShellRefresh();
      setMsg((r.stats || `Ingested ${f.name}`) + (r.warning ? ` · Note: ${r.warning}` : ""));
      await load();
    } catch (ex: any) {
      setErr(ex?.message || "File import failed");
      setMsg("");
    }
  }

  async function loadSample(key: string) {
    setBusyId(`sample:${key}`); setErr(""); setMsg("");
    try {
      const r = await apiFetch(`/ingest/seed/${encodeURIComponent(key)}`, { method: "POST" });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "Sample load failed");
      emitShellRefresh();
      setMsg(`Loaded ${key}: ${j.nodes ?? 0} entities, ${j.edges ?? 0} links.`);
      await load();
    } catch (e: any) {
      setErr(e?.message || "Sample load failed");
    } finally {
      setBusyId("");
    }
  }

  const filteredCatalog = useMemo(() => {
    const ql = search.trim().toLowerCase();
    return catalog.filter(c => {
      if (catFilter !== "All" && c.category !== catFilter) return false;
      if (!ql) return true;
      return `${c.name} ${c.category} ${c.description} ${c.entities_mapped.join(" ")}`.toLowerCase().includes(ql);
    });
  }, [catalog, catFilter, search]);

  return (
    <main className="mx-auto max-w-[1600px] space-y-4 px-5 py-4">
      {/* Compact Enterprise Command Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white px-4 py-3 shadow-[0_1px_2px_rgba(15,23,42,0.04)]">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="font-display text-[18px] font-semibold tracking-tight text-[#1E293B]">
              Integrations & Data Pipelines
            </h1>
            <Badge tone="good">{connections.length} connected</Badge>
            <Badge>{catalog.length} connectors</Badge>
          </div>
          <p className="mt-0.5 text-[12px] text-[#475569]">
            Connect disconnected ERPs, CRMs, finance apps, databases, and webhooks into one end-to-end traceable operating graph.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link href="/onboarding">
            <Btn variant="ghost">3-Step Setup Wizard</Btn>
          </Link>
          <label className={`btn inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-slate-200 bg-white px-3 py-1.5 text-[12.5px] font-semibold text-[#1E293B] hover:bg-slate-50 ${!canWrite ? "pointer-events-none opacity-40" : ""}`}>
            <UploadSimple size={14} weight="bold" /> Import file
            <input type="file" className="sr-only" onChange={uploadFile} disabled={!canWrite} />
          </label>
          <Btn variant="ghost" onClick={() => setTab("onboard")} disabled={!canWrite}>
            AI Onboard any format
          </Btn>
          <Btn onClick={() => setTab("catalog")} disabled={!canWrite}>
            <Plus size={14} weight="bold" /> Connect app / DB
          </Btn>
        </div>
      </div>

      {/* Live End-to-End Telemetry Strip */}
      <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-4">
        <Card className="px-4 py-3">
          <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Connected Systems</p>
          <p className="tnum mt-1 font-display text-[22px] font-semibold text-[#1E293B]">{connections.length}</p>
          <p className="tnum font-mono text-[11px] text-[#475569]">{sources.length} file imports · {runs.length} sync runs</p>
        </Card>
        <Card className="px-4 py-3">
          <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Unified Graph Objects</p>
          <p className="tnum mt-1 font-display text-[22px] font-semibold text-[#1E293B]">{lineage?.total_entities ?? 0}</p>
          <p className="tnum font-mono text-[11px] text-[#475569]">{lineage?.total_links ?? 0} tracked relationships</p>
        </Card>
        <Card className="px-4 py-3">
          <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Cross-System Bridges</p>
          <p className="tnum mt-1 font-display text-[22px] font-semibold text-[#0F766E]">{lineage?.cross_system_bridges ?? 0}</p>
          <p className="font-mono text-[11px] text-[#475569]">links spanning distinct apps</p>
        </Card>
        <Card className="px-4 py-3">
          <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Disconnected / Blind Spots</p>
          <p className="tnum mt-1 font-display text-[22px] font-semibold text-amber-600">{lineage?.disconnected_count ?? 0}</p>
          <p className="tnum font-mono text-[11px] text-[#475569]">{lineage?.untracked_count ?? 0} missing provenance</p>
        </Card>
      </div>

      {msg && (
        <div className="flex items-center gap-2 rounded-md border border-teal-200 bg-[#F0FDFA] px-3 py-2 text-[12.5px] font-medium text-[#0F766E]">
          <CheckCircle size={15} weight="fill" /> {msg}
        </div>
      )}
      {oneTimeSecret && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-[12px] text-[#1E293B]">
          <div className="min-w-0">
            <p className="font-semibold">One-time Webhook Signing Secret for {oneTimeSecret.name} (stored AES-256-GCM encrypted; never shown again)</p>
            <p className="mt-0.5 truncate font-mono text-[11px] text-[#0F766E]">
              Secret: <b>{oneTimeSecret.secret}</b> · Endpoint: {oneTimeSecret.url}
            </p>
          </div>
          <div className="flex shrink-0 gap-1.5">
            <Btn variant="ghost" onClick={() => navigator.clipboard?.writeText(oneTimeSecret.secret)}>Copy secret</Btn>
            <Btn variant="ghost" onClick={() => setOneTimeSecret(null)}>Dismiss</Btn>
          </div>
        </div>
      )}
      {err && <ErrorNote msg={err} />}

      {/* Software Tabs */}
      <div className="flex items-center gap-1 overflow-x-auto border-b border-slate-200">
        {[
          { id: "connected", label: `Connected (${connections.length})` },
          { id: "onboard", label: "AI Onboarding" },
          { id: "catalog", label: `Catalog (${catalog.length})` },
          { id: "lineage", label: "Lineage & Bridges" },
          { id: "runs", label: `Sync Runs (${runs.length + sources.length})` },
        ].map(t => (
          <button
            key={t.id}
            type="button"
            onClick={() => setTab(t.id as any)}
            className={`whitespace-nowrap border-b-2 px-3.5 py-2 text-[12.5px] font-semibold transition-colors ${
              tab === t.id
                ? "border-[#0D9488] text-[#1E293B]"
                : "border-transparent text-[#475569] hover:text-[#1E293B]"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="space-y-3"><Skeleton className="h-32" /><Skeleton className="h-48" /></div>
      ) : tab === "onboard" ? (
        <AiOnboardingPanel canWrite={canWrite} onApplied={load} />
      ) : tab === "connected" ? (
        connections.length === 0 ? (
          <EmptyState
            title="No external systems connected yet"
            body="Connect your ERP, CRM, billing, database, or webhook pipelines so B-X Nexus can unify scattered business data into one end-to-end tracked operating graph."
            action={
              <div className="flex flex-wrap justify-center gap-2">
                <Btn onClick={() => setTab("catalog")}><Plug size={14} weight="bold" /> Browse {catalog.length} connectors</Btn>
                <Link href="/workspace"><Btn variant="ghost">Open Operating Graph</Btn></Link>
              </div>
            }
          />
        ) : (
          <Card className="overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-[12px]">
                <thead className="border-b border-slate-200 bg-[#F8F7F4] font-mono text-[10px] uppercase tracking-[0.08em] text-[#475569]">
                  <tr>
                    <th className="px-3 py-2">Connection</th>
                    <th className="px-3 py-2">Health</th>
                    <th className="px-3 py-2">Schedule</th>
                    <th className="px-3 py-2">Graph Impact</th>
                    <th className="hidden px-3 py-2 xl:table-cell">Entities</th>
                    <th className="px-3 py-2 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {connections.map(c => (
                    <tr key={c.id} className="hover:bg-slate-50/70">
                      <td className="px-3 py-2.5">
                        <p className="font-semibold text-[#1E293B]">{c.name}</p>
                        <p className="font-mono text-[10px] text-[#475569]">{c.provider_name} · {c.category}</p>
                        <button
                          type="button"
                          onClick={() => {
                            navigator.clipboard?.writeText(`${API}${c.webhook_url}`);
                            setCopiedWh(c.id);
                            setTimeout(() => setCopiedWh(""), 1400);
                          }}
                          className="mt-0.5 font-mono text-[9.5px] text-[#0F766E] hover:underline"
                          title={`Copy webhook endpoint: ${API}${c.webhook_url}`}
                        >
                          {copiedWh === c.id ? "Webhook URL copied" : "Copy webhook URL"}
                        </button>
                      </td>
                      <td className="px-3 py-2.5">
                        <Badge tone={HEALTH_TONE[c.health] || "neutral"}>{c.health}</Badge>
                      </td>
                      <td className="px-3 py-2.5 font-mono text-[10.5px] text-[#475569]">
                        <span className="uppercase">{c.sync_mode}</span>
                        {c.next_sync_at && (c.sync_mode === "hourly" || c.sync_mode === "daily") && (
                          <span className="block text-[9.5px] text-[#0F766E]">Next: {formatDate(c.next_sync_at)}</span>
                        )}
                      </td>
                      <td className="tnum px-3 py-2.5 text-[11.5px] text-[#1E293B]">
                        {c.records_synced} records · <span className="font-semibold text-[#0F766E]">{c.nodes_linked} linked</span>
                        {c.last_sync_at && <span className="block text-[10px] text-slate-400">{formatDate(c.last_sync_at)}</span>}
                      </td>
                      <td className="hidden px-3 py-2.5 xl:table-cell">
                        <div className="flex flex-wrap gap-1">
                          {(c.entities_mapped || []).slice(0, 3).map(e => <Badge key={e}>{e}</Badge>)}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-1">
                          {can(session?.role, "admin.write") && (
                            <Btn variant="ghost" disabled={!!busyId} onClick={() => rotateSecret(c.id)} title="Rotate webhook secret">
                              {busyId === `rot:${c.id}` ? "…" : "Rotate"}
                            </Btn>
                          )}
                          <Btn variant="ghost" disabled={!canWrite || !!busyId} onClick={() => testConn(c.id)}>
                            {busyId === `test:${c.id}` ? "…" : "Test"}
                          </Btn>
                          <Btn disabled={!canWrite || !!busyId} onClick={() => syncConn(c.id, c.name)}>
                            <ArrowClockwise size={12} weight="bold" /> {busyId === `sync:${c.id}` ? "…" : "Sync"}
                          </Btn>
                          <button
                            type="button"
                            disabled={!canWrite || !!busyId}
                            onClick={() => setDisconnectTarget(c)}
                            title="Disconnect"
                            className="rounded border border-slate-200 p-1.5 text-slate-400 hover:border-red-200 hover:bg-red-50 hover:text-red-600 disabled:opacity-40"
                          >
                            <Trash size={13} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        )
      ) : tab === "catalog" ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap gap-1.5">
              {categories.map(cat => (
                <button
                  key={cat}
                  type="button"
                  onClick={() => setCatFilter(cat)}
                  className={`rounded-md px-2.5 py-1 text-[12px] font-semibold transition-colors ${
                    catFilter === cat ? "bg-[#1E293B] text-white" : "border border-slate-200 bg-white text-[#475569] hover:bg-slate-50"
                  }`}
                >
                  {cat}
                </button>
              ))}
            </div>
            <input
              value={search}
              onChange={e => setSearch(e.target.value)}
              placeholder="Filter SAP, Salesforce, Postgres, Stripe…"
              className="w-64 rounded-md border border-slate-200 bg-white px-3 py-1.5 text-[12.5px] text-[#1E293B]"
            />
          </div>

          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {filteredCatalog.map(spec => {
              const existing = connections.filter(c => c.provider_key === spec.key).length;
              return (
                <Card key={spec.key} className="flex flex-col justify-between p-4">
                  <div>
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.08em] text-[#0F766E]">{spec.category}</p>
                        <h3 className="mt-0.5 font-display text-[15px] font-semibold text-[#1E293B]">{spec.name}</h3>
                      </div>
                      <div className="flex shrink-0 flex-col items-end gap-1">
                        {existing > 0 ? <Badge tone="good">{existing} active</Badge> : null}
                        <Badge tone={spec.oauth_1click || spec.live_api ? "good" : spec.key === "webhook_api" ? "neutral" : "warn"}>
                          {spec.oauth_1click ? "1-Click OAuth" : spec.live_api ? "Live Pull API" : spec.key === "webhook_api" ? "Webhook Push" : "Webhook / File"}
                        </Badge>
                      </div>
                    </div>
                    <p className="mt-1.5 text-[12px] leading-relaxed text-[#475569]">{spec.description}</p>
                    <div className="mt-3 flex flex-wrap gap-1">
                      {spec.entities_mapped.map(e => (
                        <span key={e} className="rounded bg-[#F8F7F4] px-1.5 py-0.5 font-mono text-[10px] text-[#475569] ring-1 ring-slate-200">
                          {e}
                        </span>
                      ))}
                    </div>
                  </div>
                  <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-3">
                    <span className="font-mono text-[10px] text-slate-400">{spec.capabilities.join(" · ")}</span>
                    <Btn disabled={!canWrite} onClick={() => openConnect(spec)}>
                      <PlugsConnected size={13} weight="bold" /> Connect
                    </Btn>
                  </div>
                </Card>
              );
            })}
          </div>
        </div>
      ) : tab === "lineage" ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card className="p-4">
            <SectionTitle kicker="Cross-System Bridges" title="Connected data flows across apps" hint="Relationships linking entities ingested from different systems or sources." />
            <div className="mt-3 space-y-2">
              {(lineage?.bridges || []).length === 0 ? (
                <p className="py-4 text-[12.5px] text-[#475569]">
                  Connect and sync two or more systems (e.g. Salesforce + SAP + Stripe) to trace cross-system bridges here.
                </p>
              ) : (
                (lineage.bridges as any[]).map((b, i) => (
                  <div key={b.edge_id || i} className="flex flex-wrap items-center gap-2 rounded-md border border-slate-200 bg-[#F8F7F4] px-3 py-2 text-[12px]">
                    <Badge tone="good">{b.from_system}</Badge>
                    <span className="font-semibold text-[#1E293B]">{b.from_node}</span>
                    <span className="font-mono text-[11px] text-[#0F766E]">—{b.relation}→</span>
                    <span className="font-semibold text-[#1E293B]">{b.to_node}</span>
                    <Badge>{b.to_system}</Badge>
                  </div>
                ))
              )}
            </div>
          </Card>

          <Card className="p-4">
            <div className="flex items-start justify-between gap-2">
              <SectionTitle kicker="Blind Spot Detector" title="Disconnected & untracked entities" hint="Objects with zero links or missing system provenance." />
              <Link href="/workspace" className="font-mono text-[11px] font-semibold text-[#0F766E] hover:underline">Inspect in Graph →</Link>
            </div>
            <div className="mt-3 space-y-2">
              {(lineage?.disconnected_entities || []).length === 0 ? (
                <p className="flex items-center gap-1.5 py-4 text-[12.5px] text-[#0F766E]">
                  <CheckCircle size={15} weight="fill" /> Every entity in the graph is connected end-to-end.
                </p>
              ) : (
                (lineage.disconnected_entities as any[]).map((d: any) => (
                  <div key={d.id} className="flex items-center justify-between rounded-md border border-amber-200 bg-amber-50/50 px-3 py-2 text-[12px]">
                    <span className="flex items-center gap-2 font-medium text-[#1E293B]">
                      <WarningCircle size={14} className="text-amber-600" /> {d.name}
                    </span>
                    <Badge tone="warn">{d.type}</Badge>
                  </div>
                ))
              )}
            </div>
          </Card>
        </div>
      ) : (
        <div className="space-y-4">
          <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
            <Card className="overflow-hidden">
              <div className="border-b border-slate-200 px-4 py-3">
                <SectionTitle kicker="Execution Log" title="Integration sync runs" />
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-[12px]">
                  <thead className="border-b border-slate-200 bg-[#F8F7F4] font-mono text-[10px] uppercase text-[#475569]">
                    <tr>
                      <th className="px-4 py-2">Connector</th>
                      <th className="px-4 py-2">Status</th>
                      <th className="px-4 py-2">Trigger</th>
                      <th className="px-4 py-2">Synced</th>
                      <th className="px-4 py-2">Duration</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {runs.length === 0 ? (
                      <tr><td colSpan={5} className="px-4 py-5 text-[#475569]">No connector sync runs yet.</td></tr>
                    ) : (
                      runs.map(r => (
                        <tr key={r.id}>
                          <td className="px-4 py-2.5">
                            <p className="font-semibold text-[#1E293B]">{r.connector_name}</p>
                            {r.error && <p className="mt-0.5 max-w-md truncate font-mono text-[10.5px] text-red-600" title={r.error}>{r.error}</p>}
                          </td>
                          <td className="px-4 py-2.5"><Badge tone={r.status === "COMPLETED" ? "good" : r.status === "FAILED" ? "bad" : "warn"}>{r.status}</Badge></td>
                          <td className="px-4 py-2.5 font-mono text-[11px] text-[#475569]">{r.trigger}</td>
                          <td className="tnum px-4 py-2.5 text-[11.5px]">{r.rows_synced} rows · {r.nodes_linked} linked</td>
                          <td className="tnum px-4 py-2.5 font-mono text-[11px] text-[#475569]">{r.duration_ms}ms</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </Card>

            <Card className="p-4 space-y-4">
              <SectionTitle kicker="Direct Imports" title="File & batch uploads" hint="CSV, XLSX, PDF, or JSON exports normalized into typed objects." />
              <label className={`grid cursor-pointer place-items-center rounded-lg border border-dashed border-slate-300 bg-[#F8F7F4] px-4 py-6 text-center text-[12.5px] text-[#475569] hover:border-[#0D9488] ${!canWrite ? "pointer-events-none opacity-40" : ""}`}>
                <UploadSimple size={18} className="mb-1 text-[#0F766E]" />
                Drop CSV / XLSX / PDF / JSON or browse
                <input type="file" className="sr-only" onChange={uploadFile} disabled={!canWrite} />
              </label>

              {sources.length > 0 && (
                <div className="divide-y divide-slate-100 border-t border-slate-200 pt-2">
                  {sources.slice(0, 6).map(s => (
                    <div key={s.id} className="flex items-center justify-between py-2 text-[12px]">
                      <span className="truncate font-medium text-[#1E293B]">{s.filename}</span>
                      <span className="tnum shrink-0 font-mono text-[10.5px] text-[#475569]">{s.row_count} rows</span>
                    </div>
                  ))}
                </div>
              )}

              {samples.length > 0 && (
                <div className="border-t border-slate-200 pt-3">
                  <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Reference datasets</p>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {samples.map(b => (
                      <button
                        key={b.key}
                        type="button"
                        disabled={!canWrite || !!busyId}
                        onClick={() => loadSample(b.key)}
                        className="rounded border border-slate-200 bg-[#F8F7F4] px-2 py-1 text-[11px] font-semibold text-[#1E293B] hover:border-teal-300 disabled:opacity-40"
                      >
                        {busyId === `sample:${b.key}` ? "Loading…" : b.label}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </Card>
          </div>
        </div>
      )}

      {/* Connect App / Database Modal */}
      {modalSpec && (
        <div role="dialog" aria-modal="true" className="fixed inset-0 z-[70] flex items-start justify-center bg-slate-900/50 pt-[10vh] backdrop-blur-[1px]" onClick={() => setModalSpec(null)}>
          <div className="w-full max-w-lg overflow-hidden rounded-xl border border-slate-300 bg-white shadow-2xl" onClick={e => e.stopPropagation()}>
            <div className="flex items-center justify-between border-b border-slate-200 bg-[#1E293B] px-5 py-3.5 text-white">
              <div className="flex items-center gap-2.5">
                <Database size={18} className="text-[#14B8A6]" />
                <div>
                  <h2 className="font-display text-[15px] font-semibold">Connect {modalSpec.name}</h2>
                  <p className="font-mono text-[10px] uppercase tracking-[0.1em] text-teal-300/80">{modalSpec.category}</p>
                </div>
              </div>
              <button type="button" onClick={() => setModalSpec(null)} className="rounded p-1 text-slate-300 hover:bg-slate-700 hover:text-white">
                <X size={16} />
              </button>
            </div>

            <form onSubmit={saveConnection} className="space-y-3.5 p-5">
              {modalSpec.oauth_1click && (
                <div className="space-y-3 rounded-lg border border-teal-200 bg-[#F0FDFA] p-4">
                  <div>
                    <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#0F766E]">
                      Recommended · Zero API-Key Setup
                    </p>
                    <p className="mt-1 text-[13px] font-semibold text-[#1E293B]">
                      Authorize {modalSpec.name} in one click
                    </p>
                    <p className="mt-0.5 text-[12px] text-[#475569]">
                      Read-only OAuth access handled by B-X Nexus. No client secrets, developer apps, or manual tokens required.
                    </p>
                  </div>
                  {modalSpec.key === "shopify" && (
                    <label className="block text-[12px] font-semibold text-[#1E293B]">
                      Shopify Store Domain
                      <input
                        value={oauthShop}
                        onChange={e => setOauthShop(e.target.value)}
                        placeholder="your-store.myshopify.com"
                        className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-[12.5px]"
                      />
                    </label>
                  )}
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <Btn
                      type="button"
                      disabled={saving}
                      onClick={() => startOneClickOAuth(modalSpec)}
                      className="px-4 py-2"
                    >
                      <PlugsConnected size={14} weight="bold" />
                      {saving ? "Authorizing…" : `Connect with ${modalSpec.name}`}
                    </Btn>
                    <button
                      type="button"
                      onClick={() => setShowAdvancedCreds(v => !v)}
                      className="text-[11.5px] font-semibold text-[#475569] underline hover:text-[#1E293B]"
                    >
                      {showAdvancedCreds ? "Hide custom API keys" : "Advanced: use custom API keys"}
                    </button>
                  </div>
                </div>
              )}

              {showAdvancedCreds && (
                <>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className="block text-[12px] font-semibold text-[#1E293B]">
                      Connection name
                      <input
                        required
                        value={connName}
                        onChange={e => setConnName(e.target.value)}
                        className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-2.5 py-1.5 text-[13px]"
                      />
                    </label>
                    <label className="block text-[12px] font-semibold text-[#1E293B]">
                      Sync schedule
                      <select
                        value={syncMode}
                        onChange={e => setSyncMode(e.target.value)}
                        className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-2.5 py-1.5 text-[13px]"
                      >
                        <option value="hourly">Hourly incremental</option>
                        <option value="daily">Daily snapshot</option>
                        <option value="webhook">Real-time webhook</option>
                        <option value="manual">Manual on-demand</option>
                      </select>
                    </label>
                  </div>

                  <div className="space-y-2.5 border-t border-slate-200 pt-3">
                    {modalSpec.config_fields.map(f => (
                      <label key={f.key} className="block text-[12px] font-semibold text-[#1E293B]">
                        {f.label} {f.required && <span className="text-red-600">*</span>}
                        <input
                          type={f.type === "password" ? "password" : "text"}
                          required={f.required}
                          placeholder={f.placeholder || ""}
                          value={cfgVals[f.key] || ""}
                          onChange={e => setCfgVals(prev => ({ ...prev, [f.key]: e.target.value }))}
                          className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-2.5 py-1.5 font-mono text-[12px]"
                        />
                      </label>
                    ))}
                  </div>
                </>
              )}

              <div className="rounded-md border border-slate-200 bg-[#F8F7F4] px-3 py-2 text-[11.5px] text-[#475569]">
                <span className="inline-flex items-center gap-1 font-semibold text-[#1E293B]"><GitBranch size={13} className="text-[#0F766E]" /> Entities unified:</span>{" "}
                {modalSpec.entities_mapped.join(" · ")}
              </div>

              <div className="flex justify-end gap-2 border-t border-slate-200 pt-3">
                <Btn variant="ghost" onClick={() => setModalSpec(null)}>Cancel</Btn>
                {showAdvancedCreds && (
                  <Btn type="submit" disabled={saving}>{saving ? "Connecting…" : "Save custom credentials"}</Btn>
                )}
              </div>
            </form>
          </div>
        </div>
      )}

      <ConfirmModal
        open={Boolean(disconnectTarget)}
        title={`Disconnect ${disconnectTarget?.name || "connector"}?`}
        body="Stored credentials will be removed and scheduled syncs stopped. Existing graph entities remain intact."
        confirmLabel="Disconnect"
        busy={Boolean(disconnectTarget && busyId === `del:${disconnectTarget.id}`)}
        onConfirm={confirmDisconnect}
        onClose={() => setDisconnectTarget(null)}
      />
    </main>
  );
}
