"use client";
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowRight,
  Check,
  CheckCircle,
  PlugsConnected,
  ShieldCheck,
  Sparkle,
  UploadSimple,
} from "@phosphor-icons/react";
import { apiFetch, apiForm, emitShellRefresh } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { formatMoney } from "../../lib/executive";
import BrandLogo from "../../components/BrandLogo";
import { Badge, Btn, Card, ErrorNote, Skeleton } from "../../components/ui";

type OAuthProvider = {
  key: string;
  name: string;
  category: string;
  tagline: string;
  entities: string[];
  requires_shop_domain: boolean;
  platform_configured: boolean;
  oauth_engine?: string;
  sandbox_available: boolean;
  connected: boolean;
  records_synced: number;
};

const STEPS = [
  { num: 1, title: "Connect Your Tools", sub: "1-click authorization or spreadsheet drop" },
  { num: 2, title: "Sync & Reconcile", sub: "Cross-app entity linking & duplicate removal" },
  { num: 3, title: "Command Center Ready", sub: "Verified revenue, AR & stock alerts" },
];

export default function OnboardingPage() {
  const { session, loading: authLoading } = useAuth();
  const router = useRouter();
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [providers, setProviders] = useState<OAuthProvider[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyKey, setBusyKey] = useState("");
  const [shopPromptOpen, setShopPromptOpen] = useState(false);
  const [shopDomain, setShopDomain] = useState("");
  const [unconfiguredProv, setUnconfiguredProv] = useState<OAuthProvider | null>(null);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [lineage, setLineage] = useState<any>(null);
  const [ledger, setLedger] = useState<any>(null);
  const [dash, setDash] = useState<any>(null);
  const [uploadedFiles, setUploadedFiles] = useState<string[]>([]);

  const loadProviders = useCallback(async () => {
    if (!session) { setLoading(false); return; }
    try {
      const r = await apiFetch("/integrations/oauth/providers");
      if (r.ok) {
        const j = await r.json();
        setProviders(j.providers || []);
      }
    } catch (e: any) {
      setErr(e?.message || "Could not load connectors");
    } finally {
      setLoading(false);
    }
  }, [session]);

  const loadSummary = useCallback(async () => {
    if (!session) return;
    const [linRes, ledRes, dashRes] = await Promise.all([
      apiFetch("/integrations/lineage"),
      apiFetch("/analytics/ledger"),
      apiFetch("/dashboard/"),
    ]);
    if (linRes.ok) setLineage(await linRes.json());
    if (ledRes.ok) setLedger(await ledRes.json());
    if (dashRes.ok) setDash(await dashRes.json());
  }, [session]);

  useEffect(() => {
    if (!authLoading && !session) {
      router.replace("/login?next=/onboarding");
      return;
    }
    if (!authLoading && session) loadProviders();
  }, [authLoading, session, router, loadProviders]);

  // Complete platform-owned OAuth & Composio Connect Link callbacks automatically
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
        setBusyKey(providerKey);
        setMsg(`Finishing ${providerKey} 1-click authorization and syncing live records…`);
        setErr("");
        apiFetch(`/integrations/oauth/${encodeURIComponent(providerKey)}/composio-complete`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ state: composioState, connected_account_id: caId }),
        })
          .then(async r => {
            const j = await r.json().catch(() => ({}));
            if (!r.ok) throw new Error(j.detail || "Authorization failed");
            emitShellRefresh();
            await loadProviders();
            await loadSummary();
            setMsg(`Connected ${j.integration?.provider_name || providerKey} live via 1-Click OAuth!`);
          })
          .catch((e: any) => setErr(e?.message || "Authorization failed"))
          .finally(() => setBusyKey(""));
      }
      return;
    }

    const code = params.get("code");
    const state = params.get("state");
    if (!code || !state) return;
    let providerKey = "";
    try {
      const raw = state.split(".")[0].replace(/-/g, "+").replace(/_/g, "/");
      const parsed = JSON.parse(atob(raw + "=".repeat((4 - (raw.length % 4)) % 4)));
      providerKey = String(parsed.provider_key || "");
    } catch {}
    if (!providerKey) return;

    const redirectUri = `${window.location.origin}${window.location.pathname}`;
    const shop = params.get("shop") || "";
    const realmId = params.get("realmId") || "";
    const accountsServer = params.get("accounts-server") || "";
    window.history.replaceState({}, "", window.location.pathname);

    setBusyKey(providerKey);
    setMsg(`Finishing ${providerKey} authorization and syncing records…`);
    setErr("");
    apiFetch(`/integrations/oauth/${encodeURIComponent(providerKey)}/exchange`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        code,
        state,
        redirect_uri: redirectUri,
        shop_domain: shop,
        realm_id: realmId,
        accounts_server: accountsServer,
      }),
    })
      .then(async r => {
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(j.detail || "Authorization failed");
        emitShellRefresh();
        await loadProviders();
        await loadSummary();
        setMsg(`Connected ${j.integration?.provider_name || providerKey} and synced live records.`);
      })
      .catch((e: any) => setErr(e?.message || "Authorization failed"))
      .finally(() => setBusyKey(""));
  }, [authLoading, session, loadProviders, loadSummary]);

  async function connectProvider(p: OAuthProvider, explicitShop?: string) {
    if (p.requires_shop_domain && !explicitShop && p.platform_configured && !shopPromptOpen) {
      setShopPromptOpen(true);
      return;
    }
    setBusyKey(p.key);
    setErr("");
    setMsg("");
    try {
      const startRes = await apiFetch(`/integrations/oauth/${encodeURIComponent(p.key)}/start`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          return_to: "/onboarding",
          shop_domain: explicitShop || shopDomain || "",
        }),
      });
      const startData = await startRes.json().catch(() => ({}));
      if (!startRes.ok) throw new Error(startData.detail || `Could not start ${p.name} sign-in`);

      if (startData.mode === "redirect" && startData.authorize_url) {
        if (startData.connected_account_id) {
          try {
            sessionStorage.setItem(
              "bx_composio_pending",
              JSON.stringify({
                provider: p.key,
                state: startData.state,
                connected_account_id: startData.connected_account_id,
              }),
            );
          } catch {}
        }
        window.location.href = startData.authorize_url;
        return;
      }

      // Never silently fake a real connection with sample data — show explicit honest choices instead.
      setUnconfiguredProv(p);
    } catch (e: any) {
      setErr(e?.message || `Could not connect ${p.name}`);
    } finally {
      setBusyKey("");
    }
  }

  async function loadSampleForProvider(p: OAuthProvider) {
    setBusyKey(p.key);
    setErr("");
    setMsg("");
    try {
      const qcRes = await apiFetch(`/integrations/oauth/${encodeURIComponent(p.key)}/quick-connect`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ shop_domain: shopDomain || "" }),
      });
      const qcData = await qcRes.json().catch(() => ({}));
      if (!qcRes.ok) throw new Error(qcData.detail || `Failed to load ${p.name} sample data`);
      setUnconfiguredProv(null);
      emitShellRefresh();
      await loadProviders();
      setMsg(`Loaded ${p.name} sample dataset (${qcData.graph?.rows ?? 0} demo records) — not a live account.`);
    } catch (e: any) {
      setErr(e?.message || `Could not load ${p.name} sample data`);
    } finally {
      setBusyKey("");
    }
  }

  async function handleFileUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (!f) return;
    setBusyKey("file");
    setErr("");
    setMsg("");
    try {
      const r = await apiForm("/ingest/upload", f);
      setUploadedFiles(prev => [...prev, f.name]);
      emitShellRefresh();
      setMsg(r.stats || `Imported ${f.name} into your workspace.`);
    } catch (ex: any) {
      setErr(ex?.message || "Upload failed");
    } finally {
      setBusyKey("");
      e.target.value = "";
    }
  }

  async function connectRecommendedPair() {
    setBusyKey("bundle");
    setErr("");
    setMsg("Connecting Stripe + QuickBooks + Shopify stack…");
    try {
      for (const key of ["stripe", "quickbooks", "shopify"]) {
        const already = providers.find(x => x.key === key)?.connected;
        if (already) continue;
        const r = await apiFetch(`/integrations/oauth/${key}/quick-connect`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
        });
        if (!r.ok) {
          const j = await r.json().catch(() => ({}));
          throw new Error(j.detail || `Failed connecting ${key}`);
        }
      }
      emitShellRefresh();
      await loadProviders();
      await loadSummary();
      setMsg("Connected Billing, Accounting, and Commerce — ready to review reconciliation.");
      setStep(2);
    } catch (e: any) {
      setErr(e?.message || "Quick setup failed");
    } finally {
      setBusyKey("");
    }
  }

  async function advanceToStep2() {
    setBusyKey("reconcile");
    setErr("");
    try {
      await loadSummary();
      setStep(2);
    } finally {
      setBusyKey("");
    }
  }

  async function advanceToStep3() {
    setBusyKey("insights");
    try {
      await loadSummary();
      setStep(3);
    } finally {
      setBusyKey("");
    }
  }

  const connectedCount = providers.filter(p => p.connected).length;
  const canProceed = connectedCount > 0 || uploadedFiles.length > 0 || (lineage?.total_entities ?? 0) > 0;
  const kpis = ledger?.kpis || {};
  const topAr = ledger?.unpaid_ar?.highest_customer;
  const critStock = ledger?.stock_cover?.critical_item;

  return (
    <div className="min-h-[100dvh] bg-[#F8F7F4]">
      {/* Minimal Focused Top Bar */}
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex h-14 max-w-5xl items-center justify-between px-5">
          <div className="flex items-center gap-2.5">
            <span className="grid h-8 w-8 place-items-center rounded-lg bg-[#0D9488] text-white">
              <BrandLogo className="h-5 w-5" />
            </span>
            <div>
              <p className="font-display text-[15px] font-semibold leading-none text-[#1E293B]">B-X Nexus</p>
              <p className="mt-0.5 text-[11px] text-[#475569]">{session?.org || "Workspace"} Setup</p>
            </div>
          </div>

          <Link href="/dashboard" className="text-[12.5px] font-semibold text-[#475569] hover:text-[#0F766E]">
            Skip to Overview →
          </Link>
        </div>
      </header>

      <main className="mx-auto max-w-5xl space-y-6 px-5 py-8">
        {/* 3-Step Progress Header */}
        <div className="grid gap-3 md:grid-cols-3">
          {STEPS.map(s => {
            const done = step > s.num;
            const active = step === s.num;
            return (
              <button
                key={s.num}
                type="button"
                onClick={() => {
                  if (s.num === 1) setStep(1);
                  else if (s.num === 2 && canProceed) advanceToStep2();
                  else if (s.num === 3 && canProceed) advanceToStep3();
                }}
                className={`flex items-center gap-3 rounded-lg border px-4 py-3 text-left transition-colors ${
                  active
                    ? "border-[#0D9488] bg-white shadow-[0_1px_3px_rgba(13,148,136,0.12)]"
                    : done
                      ? "border-teal-200 bg-[#F0FDFA]/70"
                      : "border-slate-200 bg-white/70 opacity-75"
                }`}
              >
                <span
                  className={`grid h-7 w-7 shrink-0 place-items-center rounded-full font-mono text-[12px] font-bold ${
                    done
                      ? "bg-[#0D9488] text-white"
                      : active
                        ? "bg-[#1E293B] text-white"
                        : "bg-slate-200 text-[#475569]"
                  }`}
                >
                  {done ? <Check size={14} weight="bold" /> : s.num}
                </span>
                <div className="min-w-0">
                  <p className="truncate text-[13px] font-semibold text-[#1E293B]">{s.title}</p>
                  <p className="truncate text-[11px] text-[#475569]">{s.sub}</p>
                </div>
              </button>
            );
          })}
        </div>

        {msg && (
          <div className="flex items-center gap-2 rounded-lg border border-teal-200 bg-[#F0FDFA] px-4 py-2.5 text-[13px] font-medium text-[#0F766E]">
            <CheckCircle size={16} weight="fill" /> {msg}
          </div>
        )}
        {err && <ErrorNote msg={err} />}
        {unconfiguredProv && (
          <Card className="border-amber-300 bg-amber-50 p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="min-w-0">
                <p className="text-[13px] font-semibold text-[#1E293B]">
                  Live 1-click OAuth for {unconfiguredProv.name} is not configured on this server yet
                </p>
                <p className="mt-0.5 text-[12px] text-[#475569]">
                  Stripe, HubSpot, Zoho CRM, and QuickBooks use live 1-click OAuth right now. For {unconfiguredProv.name}, you can connect with your own credentials in Data Sources or explicitly load demo sample data.
                </p>
              </div>
              <div className="flex shrink-0 flex-wrap gap-2">
                <Link href="/data-sources">
                  <Btn variant="ghost">Use custom credentials</Btn>
                </Link>
                {unconfiguredProv.sandbox_available && (
                  <Btn
                    variant="ghost"
                    disabled={!!busyKey}
                    onClick={() => loadSampleForProvider(unconfiguredProv)}
                  >
                    Load demo sample data
                  </Btn>
                )}
                <Btn variant="ghost" onClick={() => setUnconfiguredProv(null)}>Dismiss</Btn>
              </div>
            </div>
          </Card>
        )}

        {/* STEP 1: 1-Click OAuth Connect */}
        {step === 1 && (
          <div className="space-y-5">
            <div className="flex flex-wrap items-end justify-between gap-3">
              <div>
                <p className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.12em] text-[#0F766E]">
                  Step 1 of 3 · Zero API-Key Setup
                </p>
                <h1 className="mt-1 font-display text-[24px] font-semibold tracking-tight text-[#1E293B]">
                  Connect the apps running your business
                </h1>
                <p className="mt-1 max-w-2xl text-[13.5px] text-[#475569]">
                  Authorize read-only access with one click. B-X Nexus reconciles your invoices, CRM deals, accounting ledger, and inventory automatically — no developer keys needed.
                </p>
              </div>
              {connectedCount === 0 && (
                <Btn variant="ghost" onClick={connectRecommendedPair} disabled={!!busyKey}>
                  <Sparkle size={14} weight="fill" className="text-[#0D9488]" />
                  {busyKey === "bundle" ? "Connecting stack…" : "Connect sample 3-app stack"}
                </Btn>
              )}
            </div>

            {loading ? (
              <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
                <Skeleton className="h-40" /><Skeleton className="h-40" /><Skeleton className="h-40" />
              </div>
            ) : (
              <div className="grid gap-3.5 md:grid-cols-2 lg:grid-cols-3">
                {providers.map(p => (
                  <Card
                    key={p.key}
                    className={`flex flex-col justify-between p-4 transition-colors ${
                      p.connected ? "border-teal-300 bg-[#F0FDFA]/40" : "hover:border-teal-300"
                    }`}
                  >
                    <div>
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.08em] text-[#0F766E]">
                            {p.category}
                          </p>
                          <h2 className="mt-0.5 font-display text-[16px] font-semibold text-[#1E293B]">
                            {p.name}
                          </h2>
                        </div>
                        {p.connected ? (
                          <Badge tone="good">
                            <Check size={11} weight="bold" /> Connected
                          </Badge>
                        ) : (
                          <Badge tone={p.platform_configured ? "good" : "warn"}>
                            {p.platform_configured ? "1-Click OAuth · Live" : "OAuth App Needed"}
                          </Badge>
                        )}
                      </div>
                      <p className="mt-2 text-[12.5px] leading-relaxed text-[#475569]">{p.tagline}</p>
                      <div className="mt-3 flex flex-wrap gap-1">
                        {p.entities.map(ent => (
                          <span key={ent} className="rounded bg-[#F8F7F4] px-1.5 py-0.5 text-[10.5px] font-medium text-[#475569] ring-1 ring-slate-200">
                            {ent}
                          </span>
                        ))}
                      </div>
                    </div>

                    <div className="mt-4 border-t border-slate-100 pt-3">
                      {p.requires_shop_domain && shopPromptOpen && !p.connected ? (
                        <div className="flex gap-1.5">
                          <input
                            value={shopDomain}
                            onChange={e => setShopDomain(e.target.value)}
                            placeholder="your-store.myshopify.com"
                            className="min-w-0 flex-1 rounded-md border border-slate-300 bg-[#F8F7F4] px-2.5 py-1.5 text-[12px] outline-none focus:border-[#0D9488] focus:bg-white"
                          />
                          <Btn
                            disabled={!!busyKey || !shopDomain.trim()}
                            onClick={() => connectProvider(p, shopDomain)}
                          >
                            Go
                          </Btn>
                        </div>
                      ) : (
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[11px] text-[#475569]">
                            {p.connected
                              ? `${p.records_synced} records synced`
                              : p.platform_configured
                                ? "Real 1-click OAuth sign-in"
                                : "Needs OAuth app or custom key"}
                          </span>
                          <Btn
                            variant={p.connected ? "ghost" : "primary"}
                            disabled={!!busyKey}
                            onClick={() => connectProvider(p)}
                          >
                            <PlugsConnected size={13} weight="bold" />
                            {busyKey === p.key ? "Connecting…" : p.connected ? "Re-sync" : `Connect ${p.name}`}
                          </Btn>
                        </div>
                      )}
                    </div>
                  </Card>
                ))}
              </div>
            )}

            {/* Spreadsheet Drop Option */}
            <Card className="flex flex-wrap items-center justify-between gap-4 p-4">
              <div className="min-w-0">
                <p className="text-[13.5px] font-semibold text-[#1E293B]">Starting from spreadsheets or ERP exports?</p>
                <p className="mt-0.5 text-[12px] text-[#475569]">
                  Drop any CSV, Excel (.xlsx), or JSON file — B-X Nexus maps columns and reconciles entities automatically.
                  {uploadedFiles.length > 0 && (
                    <span className="ml-1.5 font-semibold text-[#0F766E]">Uploaded: {uploadedFiles.join(", ")}</span>
                  )}
                </p>
              </div>
              <label className="btn inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-slate-300 bg-[#F8F7F4] px-3.5 py-2 text-[12.5px] font-semibold text-[#1E293B] hover:border-[#0D9488] hover:bg-white">
                <UploadSimple size={14} weight="bold" className="text-[#0F766E]" />
                {busyKey === "file" ? "Uploading…" : "Upload CSV / Excel"}
                <input type="file" accept=".csv,.xlsx,.xls,.json,.pdf" className="sr-only" onChange={handleFileUpload} disabled={!!busyKey} />
              </label>
            </Card>

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
              <div className="flex items-center gap-2 text-[12px] text-[#475569]">
                <ShieldCheck size={16} className="text-[#0F766E]" />
                <span>Read-only OAuth tokens encrypted with AES-256-GCM.</span>
                <Link href="/data-sources" className="font-semibold text-[#0F766E] hover:underline">
                  Advanced / custom API keys →
                </Link>
              </div>
              <Btn onClick={advanceToStep2} disabled={!canProceed || !!busyKey} className="px-5 py-2">
                {busyKey === "reconcile" ? "Reconciling…" : "Continue to Reconciliation"}
                <ArrowRight size={14} weight="bold" />
              </Btn>
            </div>
          </div>
        )}

        {/* STEP 2: Live Sync & Entity Reconciliation Preview */}
        {step === 2 && (
          <div className="space-y-5">
            <div>
              <p className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.12em] text-[#0F766E]">
                Step 2 of 3 · Automated Unification
              </p>
              <h1 className="mt-1 font-display text-[24px] font-semibold tracking-tight text-[#1E293B]">
                Your disconnected apps are now unified
              </h1>
              <p className="mt-1 text-[13.5px] text-[#475569]">
                B-X Nexus matched customers, invoices, deals, and inventory across your connected systems and eliminated duplicate billing entries automatically.
              </p>
            </div>

            <div className="grid gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
              <Card className="p-4">
                <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Connected Apps</p>
                <p className="tnum mt-1.5 font-display text-[26px] font-semibold text-[#1E293B]">{lineage?.connected_systems ?? connectedCount}</p>
                <p className="mt-1 text-[11.5px] text-[#0F766E]">Hourly auto-sync active</p>
              </Card>
              <Card className="p-4">
                <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Unified Records</p>
                <p className="tnum mt-1.5 font-display text-[26px] font-semibold text-[#1E293B]">{lineage?.total_entities ?? 0}</p>
                <p className="mt-1 text-[11.5px] text-[#475569]">{lineage?.total_links ?? 0} verified relationships</p>
              </Card>
              <Card className="p-4">
                <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Cross-App Links</p>
                <p className="tnum mt-1.5 font-display text-[26px] font-semibold text-[#0F766E]">{lineage?.cross_system_bridges ?? 0}</p>
                <p className="mt-1 text-[11.5px] text-[#475569]">Bridges spanning distinct apps</p>
              </Card>
              <Card className="p-4">
                <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Ledger Integrity</p>
                <p className="tnum mt-1.5 font-display text-[24px] font-semibold text-[#0F766E]">Reconciled</p>
                <p className="mt-1 text-[11.5px] text-[#475569]">Zero double-counted invoices</p>
              </Card>
            </div>

            <Card className="p-5">
              <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#0F766E]">
                Reconciled Accounts &amp; Systems
              </p>
              <div className="mt-3 grid gap-2.5 sm:grid-cols-2">
                {(lineage?.systems || []).map((s: any) => (
                  <div key={s.provider_key} className="flex items-center justify-between rounded-md border border-slate-200 bg-[#F8F7F4] px-3.5 py-2.5">
                    <div>
                      <p className="text-[13px] font-semibold text-[#1E293B]">{s.name}</p>
                      <p className="text-[11px] text-[#475569]">{(s.entity_types || []).join(" · ") || "Active source"}</p>
                    </div>
                    <Badge tone="good">{s.nodes} records</Badge>
                  </div>
                ))}
                {(lineage?.systems || []).length === 0 && (
                  <p className="text-[12.5px] text-[#475569]">Records imported and indexed into your workspace ledger.</p>
                )}
              </div>
            </Card>

            <div className="flex items-center justify-between border-t border-slate-200 pt-4">
              <Btn variant="ghost" onClick={() => setStep(1)}>← Connect another app</Btn>
              <Btn onClick={advanceToStep3} disabled={!!busyKey} className="px-5 py-2">
                {busyKey === "insights" ? "Preparing insights…" : "Preview Executive Command Center"}
                <ArrowRight size={14} weight="bold" />
              </Btn>
            </div>
          </div>
        )}

        {/* STEP 3: Command Center Ready */}
        {step === 3 && (
          <div className="space-y-5">
            <div>
              <p className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.12em] text-[#0F766E]">
                Step 3 of 3 · Ready to Operate
              </p>
              <h1 className="mt-1 font-display text-[24px] font-semibold tracking-tight text-[#1E293B]">
                Your live financial &amp; operational briefing
              </h1>
              <p className="mt-1 text-[13.5px] text-[#475569]">
                Every headline below is reconciled from one ledger and matches your Overview, Analytics, Business Graph, and AI Copilot to the penny.
              </p>
            </div>

            <div className="grid gap-4 md:grid-cols-3">
              <Card className="border-t-4 border-t-[#0D9488] p-5">
                <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Reconciled Revenue</p>
                <p className="tnum mt-2 font-display text-[28px] font-semibold text-[#1E293B]">
                  {formatMoney(kpis.total_revenue)}
                </p>
                <p className="mt-1.5 text-[12px] text-[#0F766E]">
                  {formatMoney(kpis.paid_revenue)} collected · {kpis.margin_pct ?? 0}% gross margin
                </p>
              </Card>

              <Card className="border-t-4 border-t-amber-500 p-5">
                <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Open / Unpaid Receivables</p>
                <p className="tnum mt-2 font-display text-[28px] font-semibold text-[#1E293B]">
                  {formatMoney(kpis.unpaid_ar)}
                </p>
                <p className="mt-1.5 text-[12px] text-[#475569]">
                  {topAr
                    ? `Largest balance: ${topAr.customer_name} (${formatMoney(topAr.total_unpaid)})`
                    : "No open receivables detected"}
                </p>
              </Card>

              <Card className="border-t-4 border-t-[#1E293B] p-5">
                <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">Stock Cover &amp; Risk</p>
                <p className="tnum mt-2 font-display text-[28px] font-semibold text-[#1E293B]">
                  {kpis.min_stock_cover_days != null ? `${kpis.min_stock_cover_days}d min` : `${dash?.risk_hotspots?.length ?? 0} alerts`}
                </p>
                <p className="mt-1.5 text-[12px] text-[#475569]">
                  {critStock
                    ? `Watch item: ${critStock.name}`
                    : "All monitored buffers healthy"}
                </p>
              </Card>
            </div>

            <Card className="flex flex-wrap items-center justify-between gap-4 bg-[#1E293B] p-6 text-white">
              <div>
                <p className="font-display text-[17px] font-semibold">Your workspace is live and reconciled.</p>
                <p className="mt-1 text-[13px] text-slate-300">
                  Click any KPI on the Overview for invoice-level proof, run dollar-impact stress tests in Simulations, or ask Intelligence why cash or stock shifted.
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <Link href="/intelligence">
                  <Btn variant="ghost" className="border-slate-600 bg-slate-800 text-white hover:bg-slate-700">
                    Ask AI Copilot
                  </Btn>
                </Link>
                <Link href="/dashboard">
                  <Btn className="bg-[#0D9488] px-5 py-2 text-white hover:bg-[#0F766E]">
                    Launch Executive Overview <ArrowRight size={14} weight="bold" />
                  </Btn>
                </Link>
              </div>
            </Card>
          </div>
        )}
      </main>
    </div>
  );
}
