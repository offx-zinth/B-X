"use client";
import { useEffect, useState } from "react";
import { apiFetch, formatDate } from "../../lib/api";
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

function genPassword() {
  const chars = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789!@#";
  let s = "";
  const buf = new Uint32Array(12);
  crypto.getRandomValues(buf);
  for (const b of buf) s += chars[b % chars.length];
  return s;
}

export default function Settings() {
  const { session } = useAuth();
  const [tab, setTab] = useState<"workspace" | "team" | "versions" | "audit">("workspace");
  const [me, setMe] = useState<any>(null);
  const [users, setUsers] = useState<any[]>([]);
  const [audit, setAudit] = useState<any[]>([]);
  const [versions, setVersions] = useState<any[]>([]);
  const [matrix, setMatrix] = useState<any>(null);
  const [tenant, setTenant] = useState<any>(null);
  const [connectorsCount, setConnectorsCount] = useState(0);
  const [err, setErr] = useState("");
  const [ok, setOk] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("Viewer");
  const [newPw, setNewPw] = useState("");
  const [removeTarget, setRemoveTarget] = useState<any>(null);
  const [removing, setRemoving] = useState(false);

  async function load() {
    try {
      const [meR, tR, uR, mR, aR, vR, cR] = await Promise.all([
        apiFetch("/auth/me"),
        apiFetch("/auth/tenant"),
        apiFetch("/auth/users"),
        apiFetch("/auth/roles"),
        apiFetch("/audit?limit=40"),
        apiFetch("/graph/versions"),
        apiFetch("/integrations/"),
      ]);
      if (meR.ok) setMe(await meR.json());
      if (tR.ok) setTenant(await tR.json());
      if (uR.ok) setUsers(await uR.json());
      if (mR.ok) setMatrix(await mR.json());
      if (aR.ok) setAudit(await aR.json());
      if (vR.ok) setVersions(await vR.json());
      if (cR.ok) {
        const cl = await cR.json();
        setConnectorsCount(Array.isArray(cl) ? cl.length : 0);
      }
    } catch (e: any) {
      setErr(e?.message || "Failed to load settings");
    }
  }

  useEffect(() => { load(); }, []);

  async function invite(e: React.FormEvent) {
    e.preventDefault();
    if (!email.trim()) return;
    setErr("");
    setOk("");
    const pw = genPassword();
    const r = await apiFetch("/auth/users", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: email.trim(), password: pw, role }),
    });
    if (!r.ok) {
      setErr((await r.text()).slice(0, 200));
      return;
    }
    setNewPw(`${email.trim()} / ${pw}`);
    setOk(`Invited ${email.trim()} as ${role}. Share the temporary credentials once.`);
    setEmail("");
    load();
  }

  async function changeRole(uid: string, nr: string) {
    setErr("");
    setOk("");
    const r = await apiFetch(`/auth/users/${uid}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role: nr }),
    });
    if (!r.ok) {
      setErr((await r.text()).slice(0, 200));
      return;
    }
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
      setOk("Member removed.");
      await load();
    } catch (e: any) {
      setErr(e?.message || "Remove failed");
    } finally {
      setRemoving(false);
    }
  }

  const myRole = me?.role || session?.role || "Viewer";
  const canManage = can(myRole, "admin.write");
  const totalSources = (tenant?.sources ?? 0) + connectorsCount;
  const userCount = tenant?.users ?? users.length;
  const inputCls = "rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-1.5 text-[12.5px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white";

  return (
    <main className="mx-auto max-w-[1440px] space-y-5 px-6 py-5">
      <PageHeader
        kicker="Platform"
        title="Workspace Settings"
        subtitle={`${tenant?.name || "Organization"} · Signed in as ${myRole} — ${ROLE_BLURB[myRole] || ""}`}
        actions={
          <div className="flex flex-wrap gap-1 rounded-md border border-slate-200 bg-white p-0.5">
            {([
              ["workspace", "Workspace"],
              ["team", "Team & Access"],
              ["versions", "Graph Versions"],
              ["audit", "Audit Log"],
            ] as const).map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                onClick={() => setTab(k)}
                className={`rounded px-3 py-1 text-[12px] font-semibold transition-colors ${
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
      {newPw && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-4 py-2.5 font-mono text-[12px] text-[#1E293B]">
          <span>Temporary credentials: <b>{newPw}</b></span>
          <Btn variant="ghost" onClick={() => navigator.clipboard?.writeText(newPw)}>Copy</Btn>
        </div>
      )}

      {tenant && (
        <MetricStrip
          items={[
            { label: "Organization", value: tenant.name || "Workspace", sub: `tenant #${String(me?.tenant_id || "").slice(0, 8)}` },
            { label: "Members", value: `${userCount} ${userCount === 1 ? "user" : "users"}`, sub: `Your role: ${myRole}` },
            { label: "Operating Graph", value: `${tenant.nodes ?? 0} objects`, sub: `${tenant.edges ?? 0} links · ${tenant.formulas ?? 0} formulas` },
            { label: "Connected Sources", value: String(totalSources), sub: `${connectorsCount} apps · ${tenant.sources ?? 0} files` },
          ]}
        />
      )}

      {tab === "workspace" && (
        <div className="grid gap-5 lg:grid-cols-2">
          <Card className="p-5">
            <SectionTitle kicker="Session" title="Account & tenant isolation" hint="Every API query is isolated per tenant via JWT authentication and Postgres Row Level Security." />
            {me && (
              <div className="mt-4 divide-y divide-slate-100 rounded-md border border-slate-200 font-mono text-[12px]">
                <div className="flex justify-between px-3.5 py-2"><span className="text-[#475569]">Email</span><span className="font-semibold text-[#1E293B]">{me.email}</span></div>
                <div className="flex justify-between px-3.5 py-2"><span className="text-[#475569]">Role</span><Badge tone={roleTone(me.role)}>{me.role}</Badge></div>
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
      )}

      {tab === "team" && (
        <Card className="p-5">
          <SectionTitle kicker="Access control" title="Team members & roles" hint={canManage ? "Invite teammates, change roles, or revoke access." : "Ask an Admin or Owner to manage workspace members."} />
          <div className="mt-4 divide-y divide-slate-100">
            {Array.isArray(users) && users.length > 0 ? users.map((u: any) => (
              <div key={u.id} className="flex flex-wrap items-center justify-between gap-3 py-2.5 text-[13px]">
                <div className="flex items-center gap-2.5">
                  <span className="font-medium text-[#1E293B]">{u.email}</span>
                  <Badge tone={roleTone(u.role)}>{u.role}</Badge>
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
            <form onSubmit={invite} className="mt-5 flex flex-wrap gap-2 border-t border-slate-200 pt-4">
              <input value={email} onChange={e => setEmail(e.target.value)} type="email" required placeholder="teammate@company.com" aria-label="Invite email" className={`min-w-[240px] flex-1 ${inputCls}`} />
              <select value={role} onChange={e => setRole(e.target.value)} aria-label="Role" className={inputCls}>
                <option>Viewer</option><option>Analyst</option><option>Admin</option><option>Owner</option>
              </select>
              <Btn type="submit">Invite member</Btn>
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
          <div className="border-b border-slate-200 px-5 py-3.5">
            <SectionTitle kicker="Compliance" title="Workspace audit log" hint="Immutable record of who modified data, formulas, workflows, or access." />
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
        body="They will immediately lose access to this tenant workspace."
        confirmLabel="Remove member"
        busy={removing}
        onConfirm={confirmRemove}
        onClose={() => setRemoveTarget(null)}
      />
    </main>
  );
}
