"use client";
import { useEffect, useState } from "react";
import { apiFetch, downloadFile, formatDate } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { can, ROLE_BLURB, roleTone } from "../../lib/permissions";
import {
  Badge,
  Btn,
  Card,
  ConfirmModal,
  ErrorNote,
  MetricStrip,
  PageHeader,
  SectionTitle,
  SuccessNote,
} from "../../components/ui";

type TabKey = "workspace" | "billing" | "security" | "api_keys" | "team" | "versions" | "audit";

export default function Settings() {
  const { session, refresh } = useAuth();
  const [tab, setTab] = useState<TabKey>("workspace");
  const [me, setMe] = useState<any>(null);
  const [users, setUsers] = useState<any[]>([]);
  const [audit, setAudit] = useState<any[]>([]);
  const [versions, setVersions] = useState<any[]>([]);
  const [matrix, setMatrix] = useState<any>(null);
  const [tenant, setTenant] = useState<any>(null);
  const [billing, setBilling] = useState<any>(null);
  const [apiKeys, setApiKeys] = useState<any[]>([]);
  const [connectorsCount, setConnectorsCount] = useState(0);
  const [err, setErr] = useState("");
  const [ok, setOk] = useState("");

  // Team invite link state (zero plaintext password in browser)
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("Viewer");
  const [inviteLink, setInviteLink] = useState("");
  const [removeTarget, setRemoveTarget] = useState<any>(null);
  const [removing, setRemoving] = useState(false);

  // MFA + Email verification state
  const [mfaSetup, setMfaSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [mfaCode, setMfaCode] = useState("");
  const [verifyTok, setVerifyTok] = useState("");

  // API key creation state
  const [keyName, setKeyName] = useState("");
  const [keyRole, setKeyRole] = useState("Analyst");
  const [newApiKey, setNewApiKey] = useState("");
  const [billingPhone, setBillingPhone] = useState("");
  const [billingBusy, setBillingBusy] = useState("");
  const [deleteModalOpen, setDeleteModalOpen] = useState(false);
  const [deletingWorkspace, setDeletingWorkspace] = useState(false);

  async function load() {
    try {
      const [meR, tR, uR, mR, aR, vR, cR, bR, kR] = await Promise.all([
        apiFetch("/auth/me"),
        apiFetch("/auth/tenant"),
        apiFetch("/auth/users"),
        apiFetch("/auth/roles"),
        apiFetch("/audit?limit=50"),
        apiFetch("/graph/versions"),
        apiFetch("/integrations/"),
        apiFetch("/billing/plan"),
        apiFetch("/auth/api-keys"),
      ]);
      if (meR.ok) setMe(await meR.json());
      if (tR.ok) setTenant(await tR.json());
      if (uR.ok) setUsers(await uR.json());
      if (mR.ok) setMatrix(await mR.json());
      if (aR.ok) setAudit(await aR.json());
      if (vR.ok) setVersions(await vR.json());
      if (bR.ok) setBilling(await bR.json());
      if (kR.ok) setApiKeys(await kR.json());
      if (cR.ok) {
        const cl = await cR.json();
        setConnectorsCount(Array.isArray(cl) ? cl.length : 0);
      }
    } catch (e: any) {
      setErr(e?.message || "Failed to load settings");
    }
  }

  useEffect(() => { load(); }, []);

  async function createInviteLink(e: React.FormEvent) {
    e.preventDefault();
    if (!email.trim()) return;
    setErr("");
    setOk("");
    const r = await apiFetch("/auth/invites", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: email.trim(), role }),
    });
    if (!r.ok) {
      setErr((await r.text()).slice(0, 200));
      return;
    }
    const j = await r.json();
    setInviteLink(j.invite_url || "");
    setOk(`Invite link generated for ${email.trim()} (${role}). Share once — expires in 7 days.`);
    setEmail("");
  }

  async function changeRole(uid: string, nr: string) {
    setErr("");
    setOk("");
    const r = await apiFetch(`/auth/users/${uid}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role: nr }),
    });
    if (!r.ok) { setErr((await r.text()).slice(0, 200)); return; }
    setOk("Role updated.");
    load();
  }

  async function confirmRemove() {
    if (!removeTarget) return;
    setRemoving(true);
    setErr("");
    setOk("");
    try {
      const r = await apiFetch(`/auth/users/${removeTarget.id}`, { method: "DELETE" });
      if (!r.ok) throw new Error((await r.text()).slice(0, 200));
      setRemoveTarget(null);
      setOk("Member removed and active sessions revoked immediately.");
      await load();
    } catch (e: any) {
      setErr(e?.message || "Remove failed");
    } finally {
      setRemoving(false);
    }
  }

  async function loadCashfreeSdk(): Promise<any> {
    if (typeof window === "undefined") return null;
    if ((window as any).Cashfree) return (window as any).Cashfree;
    await new Promise<void>((resolve, reject) => {
      const s = document.createElement("script");
      s.src = "https://sdk.cashfree.com/js/v3/cashfree.js";
      s.async = true;
      s.onload = () => resolve();
      s.onerror = () => reject(new Error("Could not load Cashfree Checkout SDK"));
      document.head.appendChild(s);
    });
    return (window as any).Cashfree;
  }

  async function upgradePlan(planKey: string) {
    setErr("");
    setOk("");
    setBillingBusy(planKey);
    try {
      const r = await apiFetch("/billing/checkout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          plan_key: planKey,
          customer_phone: billingPhone.trim() || "9999999999",
          customer_name: session?.org || session?.email || "Workspace Owner",
        }),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) {
        setErr(j.detail || "Could not start Cashfree subscription checkout");
        return;
      }
      if (j.mode === "cashfree" && j.subscription_session_id) {
        const CashfreeCtor = await loadCashfreeSdk();
        if (!CashfreeCtor) throw new Error("Cashfree Checkout SDK unavailable");
        const cfEnv = String(j.env || "").toLowerCase();
        const cashfree = CashfreeCtor({ mode: cfEnv === "production" || cfEnv === "prod" ? "production" : "sandbox" });
        const result = await cashfree.subscriptionsCheckout({
          subsSessionId: j.subscription_session_id,
          redirectTarget: "_self",
        });
        if (result?.error) {
          setErr(result.error.message || "Cashfree authorization was cancelled or failed.");
          return;
        }
        return;
      }
      if (j.mode === "cashfree" && j.authorization_url) {
        window.location.href = j.authorization_url;
        return;
      }
      setOk(`Workspace plan updated to ${j.plan?.name || planKey}.`);
      await load();
    } catch (e: any) {
      setErr(e?.message || "Cashfree checkout failed");
    } finally {
      setBillingBusy("");
    }
  }

  async function verifyCashfreeSubscription(cfSubId: string) {
    setErr("");
    setBillingBusy("verify");
    setOk("Verifying Cashfree subscription mandate…");
    try {
      const r = await apiFetch("/billing/verify-return", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ subscription_id: cfSubId }),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.detail || "Could not verify Cashfree subscription");
      setOk(
        j.activated
          ? "Cashfree subscription active! Your upgraded plan limits are now live."
          : `Cashfree mandate status: ${j.cashfree_status || "Pending"}.`,
      );
      await load();
    } catch (e: any) {
      setErr(e?.message || "Verification failed");
    } finally {
      setBillingBusy("");
    }
  }

  async function cancelSubscription() {
    setErr("");
    setOk("");
    setBillingBusy("cancel");
    try {
      const r = await apiFetch("/billing/cancel", { method: "POST" });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) { setErr(j.detail || "Cancellation failed"); return; }
      setOk("Subscription cancelled. Your workspace has reverted to the free Starter plan.");
      await load();
    } finally {
      setBillingBusy("");
    }
  }

  async function verifyEmailWithToken(token: string) {
    const tok = token.trim();
    if (!tok) return;
    setErr("");
    setOk("Verifying email address…");
    try {
      let r = await apiFetch("/auth/verify-email/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: tok }),
      });
      if (r.status === 404 || r.status === 405) {
        r = await apiFetch("/auth/verify-email", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ token: tok }),
        });
      }
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.detail || "Verification failed");
      setVerifyTok("");
      setOk("Email verified.");
      await refresh();
      await load();
    } catch (e: any) {
      setOk("");
      setErr(e?.message || "Verification failed");
    }
  }

  // Handle Cashfree return URL (?tab=billing&cf_sub_id=...) and email verification (?verify_token=...)
  useEffect(() => {
    if (!session || typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const t = params.get("tab");
    if (t === "billing" || t === "security" || t === "workspace" || t === "api_keys" || t === "team" || t === "versions" || t === "audit") {
      setTab(t);
    }

    const verifyToken = params.get("verify_token");
    if (verifyToken) {
      setTab("security");
      setVerifyTok(verifyToken);
      window.history.replaceState({}, "", "/settings?tab=security");
      verifyEmailWithToken(verifyToken);
      return;
    }

    const cfSubId = params.get("cf_sub_id") || params.get("sub_id");
    if (!cfSubId) return;
    window.history.replaceState({}, "", "/settings?tab=billing");
    setOk("Verifying Cashfree subscription mandate…");
    apiFetch("/billing/verify-return", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ subscription_id: cfSubId }),
    })
      .then(async r => {
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(j.detail || "Could not verify Cashfree subscription");
        setOk(j.activated ? "Cashfree subscription active! Your upgraded plan limits are now live." : `Cashfree status: ${j.cashfree_status || "Pending"}.`);
        await load();
      })
      .catch((e: any) => setErr(e?.message || "Verification failed"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session]);

  async function startMfaSetup() {
    setErr("");
    setOk("");
    const r = await apiFetch("/auth/mfa/setup", { method: "POST" });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { setErr(j.detail || "MFA setup failed"); return; }
    setMfaSetup({ secret: j.secret, otpauth_uri: j.otpauth_uri });
  }

  async function enableMfa(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    setOk("");
    const r = await apiFetch("/auth/mfa/enable", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: mfaCode }),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { setErr(j.detail || "Invalid 6-digit code"); return; }
    setMfaSetup(null);
    setMfaCode("");
    setOk("Two-factor authentication (TOTP) enabled on your account.");
    await refresh();
    load();
  }

  async function disableMfa(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    setOk("");
    const r = await apiFetch("/auth/mfa/disable", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: mfaCode }),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { setErr(j.detail || "Invalid 6-digit code"); return; }
    setMfaCode("");
    setOk("Two-factor authentication disabled.");
    await refresh();
    load();
  }

  async function requestEmailVerify() {
    setErr("");
    setOk("");
    const r = await apiFetch("/auth/verify-email/request", { method: "POST" });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { setErr(j.detail || "Failed"); return; }
    if (j.dev_verify_token) {
      setVerifyTok(j.dev_verify_token);
      setOk("Verification token issued (development mode). Click Verify below.");
    } else {
      setOk("Verification instructions sent to your email.");
    }
  }

  async function confirmEmailVerify(e: React.FormEvent) {
    e.preventDefault();
    await verifyEmailWithToken(verifyTok);
  }

  async function confirmDeleteWorkspace() {
    setDeletingWorkspace(true);
    setErr("");
    setOk("");
    try {
      const r = await apiFetch("/auth/workspace", { method: "DELETE" });
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        throw new Error(j.detail || "Failed to delete workspace");
      }
      setDeleteModalOpen(false);
      if (typeof window !== "undefined") {
        try {
          sessionStorage.removeItem("bx_session_meta");
          localStorage.removeItem("xray_session");
          localStorage.removeItem("xray_token");
        } catch {}
        window.location.href = "/";
      }
    } catch (e: any) {
      setErr(e?.message || "Workspace deletion failed");
    } finally {
      setDeletingWorkspace(false);
    }
  }

  async function createApiKey(e: React.FormEvent) {
    e.preventDefault();
    if (!keyName.trim()) return;
    setErr("");
    setOk("");
    const r = await apiFetch("/auth/api-keys", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: keyName.trim(), role: keyRole }),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { setErr(j.detail || "API key creation failed"); return; }
    setNewApiKey(j.api_key || "");
    setKeyName("");
    setOk(`API key '${j.name}' created. Copy it now — it will never be displayed again.`);
    load();
  }

  async function revokeKey(id: string) {
    setErr("");
    setOk("");
    const r = await apiFetch(`/auth/api-keys/${encodeURIComponent(id)}`, { method: "DELETE" });
    if (!r.ok) { setErr("Revoke failed"); return; }
    setOk("API key revoked immediately.");
    load();
  }

  const myRole = me?.role || session?.role || "Viewer";
  const canManage = can(myRole, "admin.write");
  const totalSources = (tenant?.sources ?? 0) + connectorsCount;
  const userCount = tenant?.users ?? users.length;
  const inputCls = "rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-1.5 text-[12.5px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white";

  const meterRow = (label: string, used: number, max: number) => {
    const pct = Math.min(100, Math.round((used / Math.max(1, max)) * 100));
    return (
      <div key={label} className="space-y-1">
        <div className="flex justify-between font-mono text-[11.5px]">
          <span className="text-[#475569]">{label}</span>
          <span className="tnum font-semibold text-[#1E293B]">{used.toLocaleString()} / {max.toLocaleString()} ({pct}%)</span>
        </div>
        <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200">
          <div className={`h-full rounded-full ${pct >= 90 ? "bg-red-600" : pct >= 70 ? "bg-amber-500" : "bg-[#0D9488]"}`} style={{ width: `${pct}%` }} />
        </div>
      </div>
    );
  };

  return (
    <main className="mx-auto max-w-[1440px] space-y-5 px-6 py-5">
      <PageHeader
        kicker="Platform"
        title="Workspace Settings & Governance"
        subtitle={`${tenant?.name || "Organization"} · Signed in as ${myRole} — ${ROLE_BLURB[myRole] || ""}`}
        actions={
          <div className="flex flex-wrap gap-1 rounded-md border border-slate-200 bg-white p-0.5">
            {([
              ["workspace", "Workspace"],
              ["billing", "Billing & Usage"],
              ["security", "Security & 2FA"],
              ["api_keys", "API Keys"],
              ["team", "Team"],
              ["versions", "Versions"],
              ["audit", "Audit Log"],
            ] as const).map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                onClick={() => setTab(k)}
                className={`rounded px-2.5 py-1 text-[12px] font-semibold transition-colors ${
                  tab === k ? "bg-[#1E293B] text-white" : "text-[#475569] hover:bg-slate-100"
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>
        }
      />

      {err && <ErrorNote msg={err} />}
      {ok && <SuccessNote msg={ok} />}

      {inviteLink && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-teal-200 bg-[#F0FDFA] px-4 py-2.5 font-mono text-[12px] text-[#1E293B]">
          <span className="truncate">One-time invite link: <b className="text-[#0F766E]">{inviteLink}</b></span>
          <div className="flex gap-1.5">
            <Btn variant="ghost" onClick={() => navigator.clipboard?.writeText(inviteLink)}>Copy link</Btn>
            <Btn variant="ghost" onClick={() => setInviteLink("")}>Dismiss</Btn>
          </div>
        </div>
      )}

      {newApiKey && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-amber-300 bg-amber-50 px-4 py-2.5 font-mono text-[12px] text-[#1E293B]">
          <span className="truncate">New API Key (shown once): <b>{newApiKey}</b></span>
          <div className="flex gap-1.5">
            <Btn variant="ghost" onClick={() => navigator.clipboard?.writeText(newApiKey)}>Copy key</Btn>
            <Btn variant="ghost" onClick={() => setNewApiKey("")}>Dismiss</Btn>
          </div>
        </div>
      )}

      {tenant && (
        <MetricStrip
          items={[
            { label: "Organization", value: tenant.name || "Workspace", sub: `Plan: ${billing?.subscription?.plan_name || "Starter"}` },
            { label: "Members", value: `${userCount} ${userCount === 1 ? "user" : "users"}`, sub: `Role: ${myRole}` },
            { label: "Operating Graph", value: `${tenant.nodes ?? 0} objects`, sub: `${tenant.edges ?? 0} links · ${tenant.formulas ?? 0} formulas` },
            { label: "Connected Sources", value: String(totalSources), sub: `${connectorsCount} apps · ${tenant.sources ?? 0} files` },
          ]}
        />
      )}

      {tab === "workspace" && (
        <div className="space-y-5">
          <div className="grid gap-5 lg:grid-cols-2">
            <Card className="p-5 space-y-4">
              <SectionTitle kicker="Session" title="Account & tenant isolation" hint="Every API request is isolated via HttpOnly JWT cookies + Postgres Row Level Security." />
              {me && (
                <div className="divide-y divide-slate-100 rounded-md border border-slate-200 font-mono text-[12px]">
                  <div className="flex justify-between px-3.5 py-2"><span className="text-[#475569]">Email</span><span className="font-semibold text-[#1E293B]">{me.email}</span></div>
                  <div className="flex justify-between px-3.5 py-2"><span className="text-[#475569]">Role</span><Badge tone={roleTone(me.role)}>{me.role}</Badge></div>
                  <div className="flex justify-between px-3.5 py-2"><span className="text-[#475569]">Email Verified</span><Badge tone={me.email_verified ? "good" : "warn"}>{me.email_verified ? "Verified" : "Unverified"}</Badge></div>
                  <div className="flex justify-between px-3.5 py-2"><span className="text-[#475569]">2FA / TOTP MFA</span><Badge tone={me.mfa_enabled ? "good" : "neutral"}>{me.mfa_enabled ? "Enabled" : "Not set"}</Badge></div>
                  <div className="flex justify-between px-3.5 py-2"><span className="text-[#475569]">Tenant ID</span><span className="text-[#1E293B]">#{String(me.tenant_id || "").slice(0, 12)}</span></div>
                </div>
              )}
            </Card>

            {matrix && (
              <Card className="p-5">
                <SectionTitle kicker="RBAC" title="Server-enforced permission matrix" hint="Enforced on every backend mutation." />
                <div className="mt-3 max-h-72 overflow-y-auto">
                  <table className="tnum w-full font-mono text-[11.5px]">
                    <thead className="border-b border-slate-200 text-left text-[10px] uppercase text-[#475569]">
                      <tr><th className="py-1.5">Action</th><th>Required</th><th className="text-right">Your Access</th></tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {Object.entries(matrix.policy || {}).map(([a, need]: any) => (
                        <tr key={a}>
                          <td className="py-1.5 text-[#1E293B]">{a}</td>
                          <td className="text-[#475569]">{need}</td>
                          <td className="py-1.5 text-right">{matrix.capabilities?.[a] ? <Badge tone="good">Allow</Badge> : <Badge>Deny</Badge>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Card>
            )}
          </div>

          {myRole === "Owner" && (
            <Card className="border-red-200 p-5">
              <div className="flex flex-wrap items-center justify-between gap-4">
                <SectionTitle
                  kicker="Danger Zone"
                  title="Delete Workspace"
                  hint={`Permanently delete ${tenant?.name || "this workspace"}, including all members, connected credentials, operating graph entities, simulations, and audit logs. This action cannot be undone.`}
                />
                <Btn variant="danger" onClick={() => setDeleteModalOpen(true)}>
                  Delete Workspace
                </Btn>
              </div>
            </Card>
          )}
        </div>
      )}

      {tab === "billing" && billing && (
        <div className="space-y-5">
          <Card className="p-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <SectionTitle
                kicker="Cashfree Subscriptions · UPI AutoPay · eNACH · Cards"
                title={`${billing.subscription?.plan_name} Plan (${billing.subscription?.price_monthly_inr ? `₹${Number(billing.subscription.price_monthly_inr).toLocaleString()}/mo` : "Free"})`}
                hint={billing.cashfree?.detail || "Real-time metered workspace entitlements across seats, connectors, records, and monthly AI calls."}
              />
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone={billing.cashfree?.configured ? "good" : "warn"}>
                  {billing.cashfree?.configured ? `Cashfree ${billing.cashfree.env}` : "Cashfree Secret Needed"}
                </Badge>
                {billing.subscription?.pending_plan_key && billing.subscription?.cashfree_subscription_id && canManage && (
                  <Btn
                    disabled={billingBusy === "verify"}
                    onClick={() => verifyCashfreeSubscription(billing.subscription.cashfree_subscription_id)}
                  >
                    {billingBusy === "verify" ? "Verifying…" : `Verify ${billing.subscription.pending_plan_key} payment`}
                  </Btn>
                )}
                {billing.subscription?.plan_key !== "starter" && canManage && (
                  <Btn variant="ghost" disabled={billingBusy === "cancel"} onClick={cancelSubscription}>
                    {billingBusy === "cancel" ? "Cancelling…" : "Cancel subscription"}
                  </Btn>
                )}
              </div>
            </div>
            <div className="mt-4 grid gap-4 md:grid-cols-2">
              {meterRow("Workspace Seats", billing.usage?.users ?? 0, billing.limits?.max_users ?? 5)}
              {meterRow("Connected Systems", billing.usage?.connectors ?? 0, billing.limits?.max_connectors ?? 8)}
              {meterRow("Unified Records", billing.usage?.entities ?? 0, billing.limits?.max_entities ?? 1000)}
              {meterRow("Monthly AI Calls", billing.usage?.ai_calls_monthly ?? 0, billing.limits?.max_ai_calls_monthly ?? 250)}
            </div>
            {canManage && (
              <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-slate-100 pt-3.5 text-[12px] text-[#475569]">
                <label className="flex items-center gap-2">
                  <span className="font-semibold text-[#1E293B]">Billing mobile (for UPI AutoPay / eNACH):</span>
                  <input
                    value={billingPhone}
                    onChange={e => setBillingPhone(e.target.value)}
                    placeholder="10-digit mobile number"
                    maxLength={15}
                    className={`w-48 ${inputCls}`}
                  />
                </label>
                <span className="ml-auto flex gap-3 text-[11.5px]">
                  <a href="/privacy" target="_blank" rel="noreferrer" className="font-semibold text-[#0F766E] hover:underline">Privacy Policy</a>
                  <a href="/terms" target="_blank" rel="noreferrer" className="font-semibold text-[#0F766E] hover:underline">Terms of Service</a>
                </span>
              </div>
            )}
          </Card>

          <div className="grid gap-4 md:grid-cols-3">
            {(billing.catalog || []).map((p: any) => {
              const active = billing.subscription?.plan_key === p.key;
              return (
                <Card key={p.key} className={`flex flex-col justify-between p-5 ${active ? "ring-2 ring-[#0D9488]" : ""}`}>
                  <div>
                    <div className="flex items-center justify-between">
                      <h3 className="font-display text-[17px] font-semibold text-[#1E293B]">{p.name}</h3>
                      {active && <Badge tone="good">Current</Badge>}
                    </div>
                    <p className="tnum mt-1 font-display text-[24px] font-semibold text-[#0F766E]">
                      {p.price_monthly_inr > 0 ? `₹${Number(p.price_monthly_inr).toLocaleString()}` : "₹0"}
                      <span className="font-sans text-[12px] font-normal text-[#475569]">/mo</span>
                      {p.price_monthly_usd > 0 && (
                        <span className="ml-2 font-mono text-[11px] font-normal text-slate-400">(${p.price_monthly_usd} USD)</span>
                      )}
                    </p>
                    <p className="mt-1.5 text-[12px] text-[#475569]">{p.tagline}</p>
                    <ul className="mt-3 space-y-1.5 border-t border-slate-100 pt-3 font-mono text-[11px] text-[#475569]">
                      <li>Up to {p.limits.max_users} workspace seats</li>
                      <li>Up to {p.limits.max_connectors} connected apps &amp; DBs</li>
                      <li>Up to {p.limits.max_entities.toLocaleString()} unified records</li>
                      <li>{p.limits.max_ai_calls_monthly.toLocaleString()} grounded AI calls / mo</li>
                    </ul>
                  </div>
                  <div className="mt-4 pt-2">
                    <Btn
                      variant={active ? "ghost" : "primary"}
                      disabled={active || !canManage || billingBusy === p.key}
                      onClick={() => upgradePlan(p.key)}
                      className="w-full"
                    >
                      {active
                        ? "Active plan"
                        : billingBusy === p.key
                          ? "Launching Cashfree…"
                          : p.price_monthly_inr > 0
                            ? `Subscribe via Cashfree (${p.name})`
                            : "Switch to Free Starter"}
                    </Btn>
                  </div>
                </Card>
              );
            })}
          </div>
        </div>
      )}

      {tab === "security" && (
        <div className="grid gap-5 lg:grid-cols-2">
          <Card className="p-5 space-y-4">
            <SectionTitle
              kicker="Two-Factor Auth"
              title="Authenticator App (RFC 6238 TOTP)"
              hint="Protect your workspace login with Google Authenticator, 1Password, or Authy."
            />
            {me?.mfa_enabled ? (
              <form onSubmit={disableMfa} className="space-y-3">
                <Badge tone="good">2FA is currently active on {me.email}</Badge>
                <div className="flex gap-2">
                  <input value={mfaCode} onChange={e => setMfaCode(e.target.value)} placeholder="6-digit code to disable" maxLength={6} required className={inputCls} />
                  <Btn type="submit" variant="danger">Disable 2FA</Btn>
                </div>
              </form>
            ) : !mfaSetup ? (
              <div>
                <Btn onClick={startMfaSetup}>Enroll Authenticator App</Btn>
              </div>
            ) : (
              <form onSubmit={enableMfa} className="space-y-3 rounded-md border border-teal-200 bg-[#F0FDFA] p-4">
                <p className="text-[12px] text-[#1E293B]">Add this secret key to your authenticator app, then enter the 6-digit code to verify:</p>
                <p className="rounded bg-white px-3 py-2 font-mono text-[13px] font-bold tracking-wider text-[#0F766E]">{mfaSetup.secret}</p>
                <p className="break-all font-mono text-[10px] text-[#475569]">{mfaSetup.otpauth_uri}</p>
                <div className="flex gap-2">
                  <input value={mfaCode} onChange={e => setMfaCode(e.target.value)} placeholder="123456" maxLength={6} required className={inputCls} />
                  <Btn type="submit">Verify &amp; Enable 2FA</Btn>
                </div>
              </form>
            )}
          </Card>

          <Card className="p-5 space-y-4">
            <SectionTitle kicker="Identity Verification" title="Email address verification" hint="Confirm email ownership for audit and password recovery." />
            {me?.email_verified ? (
              <Badge tone="good">Verified: {me.email}</Badge>
            ) : (
              <div className="space-y-3">
                <Btn variant="ghost" onClick={requestEmailVerify}>Send verification token</Btn>
                <form onSubmit={confirmEmailVerify} className="flex gap-2">
                  <input value={verifyTok} onChange={e => setVerifyTok(e.target.value)} placeholder="Paste verification token" required className={`flex-1 ${inputCls}`} />
                  <Btn type="submit">Verify email</Btn>
                </form>
              </div>
            )}
          </Card>
        </div>
      )}

      {tab === "api_keys" && (
        <Card className="p-5 space-y-4">
          <SectionTitle
            kicker="Programmatic Access"
            title="Scoped Tenant API Keys (X-API-Key)"
            hint="Use bxk_live_... keys for CI/CD, ETL pipelines, and custom scripts. Keys are SHA-256 hashed at rest and revocable instantly."
          />
          {canManage && (
            <form onSubmit={createApiKey} className="flex flex-wrap gap-2 border-b border-slate-200 pb-4">
              <input value={keyName} onChange={e => setKeyName(e.target.value)} required placeholder="e.g. Airflow ERP Sync" className={`min-w-[220px] flex-1 ${inputCls}`} />
              <select value={keyRole} onChange={e => setKeyRole(e.target.value)} className={inputCls}>
                <option value="Viewer">Viewer</option>
                <option value="Analyst">Analyst</option>
                <option value="Admin">Admin</option>
              </select>
              <Btn type="submit">Generate API Key</Btn>
            </form>
          )}
          <div className="divide-y divide-slate-100">
            {apiKeys.length === 0 ? (
              <p className="py-4 text-[12.5px] text-[#475569]">No API keys created yet.</p>
            ) : (
              apiKeys.map((k: any) => (
                <div key={k.id} className="flex flex-wrap items-center justify-between gap-3 py-2.5 text-[12.5px]">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-[#1E293B]">{k.name}</span>
                      <span className="font-mono text-[11px] text-[#475569]">{k.prefix}</span>
                      <Badge tone={roleTone(k.role)}>{k.role}</Badge>
                      {k.revoked && <Badge tone="bad">Revoked</Badge>}
                    </div>
                    <p className="mt-0.5 font-mono text-[10.5px] text-slate-400">
                      Created {formatDate(k.created_at)} · Last used {k.last_used_at ? formatDate(k.last_used_at) : "never"}
                    </p>
                  </div>
                  {canManage && !k.revoked && (
                    <Btn variant="danger" onClick={() => revokeKey(k.id)}>Revoke</Btn>
                  )}
                </div>
              ))
            )}
          </div>
        </Card>
      )}

      {tab === "team" && (
        <Card className="p-5">
          <SectionTitle kicker="Access control" title="Team members & invite links" hint={canManage ? "Generate secure invite links (no plaintext passwords) or update member roles." : "Ask an Admin or Owner to manage workspace members."} />
          <div className="mt-4 divide-y divide-slate-100">
            {Array.isArray(users) && users.length > 0 ? users.map((u: any) => (
              <div key={u.id} className="flex flex-wrap items-center justify-between gap-3 py-2.5 text-[13px]">
                <div className="flex items-center gap-2.5">
                  <span className="font-medium text-[#1E293B]">{u.email}</span>
                  <Badge tone={roleTone(u.role)}>{u.role}</Badge>
                  {u.mfa_enabled && <Badge tone="good">2FA</Badge>}
                </div>
                {canManage && u.id !== me?.user_id && (
                  <div className="flex items-center gap-2">
                    <select value={u.role} onChange={e => changeRole(u.id, e.target.value)} aria-label={`Role for ${u.email}`} className={inputCls}>
                      <option>Viewer</option><option>Analyst</option><option>Admin</option><option>Owner</option>
                    </select>
                    <Btn variant="danger" onClick={() => setRemoveTarget(u)}>Remove</Btn>
                  </div>
                )}
              </div>
            )) : (
              <p className="py-4 text-[12.5px] text-[#475569]">User directory requires Admin or Owner role.</p>
            )}
          </div>

          {canManage && (
            <form onSubmit={createInviteLink} className="mt-5 flex flex-wrap gap-2 border-t border-slate-200 pt-4">
              <input value={email} onChange={e => setEmail(e.target.value)} type="email" required placeholder="teammate@company.com" aria-label="Invite email" className={`min-w-[240px] flex-1 ${inputCls}`} />
              <select value={role} onChange={e => setRole(e.target.value)} aria-label="Role" className={inputCls}>
                <option>Viewer</option><option>Analyst</option><option>Admin</option><option>Owner</option>
              </select>
              <Btn type="submit">Create invite link</Btn>
            </form>
          )}
        </Card>
      )}

      {tab === "versions" && (
        <Card className="overflow-hidden">
          <div className="border-b border-slate-200 px-5 py-3.5">
            <SectionTitle kicker="History" title="Immutable graph versions" hint="Every sync, edit, and formula approval snapshots a reproducible version." />
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[12.5px]">
              <thead className="border-b border-slate-200 bg-[#F8F7F4] font-mono text-[10.5px] uppercase tracking-[0.08em] text-[#475569]">
                <tr>
                  <th className="px-5 py-2.5">Version</th>
                  <th className="px-3 py-2.5">Objects / Links / Formulas</th>
                  <th className="px-3 py-2.5">Source</th>
                  <th className="px-5 py-2.5 text-right">Created</th>
                </tr>
              </thead>
              <tbody className="tnum divide-y divide-slate-100 font-mono text-[12px]">
                {versions.slice().reverse().map((v: any) => (
                  <tr key={v.id} className="hover:bg-[#F8F7F4]">
                    <td className="px-5 py-2.5 font-semibold text-[#0F766E]">v{v.version}</td>
                    <td className="px-3 py-2.5 text-[#1E293B]">{v.node_count}n · {v.edge_count}e · {v.formula_count}f</td>
                    <td className="px-3 py-2.5 text-[#475569]">{v.source || "snapshot"}</td>
                    <td className="px-5 py-2.5 text-right text-[#475569]">{formatDate(v.created_at)}</td>
                  </tr>
                ))}
                {!versions.length && (
                  <tr><td colSpan={4} className="px-5 py-6 text-center font-sans text-[#475569]">No versions recorded yet.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {tab === "audit" && (
        <Card className="overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
            <SectionTitle kicker="Compliance" title="Workspace audit log" hint="Immutable record of who modified data, formulas, workflows, or access." />
            {canManage && (
              <div className="flex gap-2">
                <Btn variant="ghost" onClick={() => downloadFile("/audit/export?format=csv", "bx-nexus-audit-log.csv")}>Export CSV</Btn>
                <Btn variant="ghost" onClick={() => downloadFile("/audit/export?format=json", "bx-nexus-audit-log.json")}>Export JSON</Btn>
              </div>
            )}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[12px]">
              <thead className="border-b border-slate-200 bg-[#F8F7F4] font-mono text-[10.5px] uppercase tracking-[0.08em] text-[#475569]">
                <tr>
                  <th className="px-5 py-2.5">Time</th>
                  <th className="px-3 py-2.5">Actor</th>
                  <th className="px-3 py-2.5">Action</th>
                  <th className="px-5 py-2.5">Resource</th>
                </tr>
              </thead>
              <tbody className="tnum divide-y divide-slate-100 font-mono text-[11.5px]">
                {Array.isArray(audit) && audit.length > 0 ? audit.map((a: any) => (
                  <tr key={a.id} className="hover:bg-[#F8F7F4]">
                    <td className="whitespace-nowrap px-5 py-2 text-[#475569]">{formatDate(a.timestamp)}</td>
                    <td className="px-3 py-2 text-[#1E293B]">{a.email || a.user_id?.slice(0, 8) || "system"}</td>
                    <td className="px-3 py-2 font-semibold text-[#0F766E]">{a.action}</td>
                    <td className="max-w-xs truncate px-5 py-2 text-[#475569]">{a.resource}</td>
                  </tr>
                )) : (
                  <tr><td colSpan={4} className="px-5 py-6 text-center font-sans text-[#475569]">Audit log requires Admin or Owner permissions.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      <ConfirmModal
        open={Boolean(removeTarget)}
        title={`Remove ${removeTarget?.email || "member"}?`}
        body="They will immediately lose access to this tenant workspace and all active sessions will be invalidated."
        confirmLabel="Remove member"
        busy={removing}
        onConfirm={confirmRemove}
        onClose={() => setRemoveTarget(null)}
      />

      <ConfirmModal
        open={deleteModalOpen}
        title={`Delete workspace "${tenant?.name || "Organization"}"?`}
        body="This permanently erases all tenant graph objects, connected integrations, encrypted credentials, simulations, team memberships, and billing state. Export your audit log first if required."
        confirmLabel="Permanently Delete Workspace"
        busy={deletingWorkspace}
        onConfirm={confirmDeleteWorkspace}
        onClose={() => setDeleteModalOpen(false)}
      />
    </main>
  );
}
