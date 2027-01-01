"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useAuth } from "../../lib/auth";
import { API } from "../../lib/api";
import BrandLogo from "../../components/BrandLogo";
import { Btn, ErrorNote } from "../../components/ui";

export default function Signup() {
  const { signup, session, loading, refresh } = useAuth();
  const router = useRouter();
  const [inviteToken, setInviteToken] = useState("");
  const [org, setOrg] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [acceptedLegal, setAcceptedLegal] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (typeof window !== "undefined") {
      const inv = new URLSearchParams(window.location.search).get("invite") || "";
      if (inv) setInviteToken(inv);
    }
  }, []);

  useEffect(() => {
    if (!loading && session) router.replace("/dashboard");
  }, [loading, session, router]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!acceptedLegal) {
      setErr("Please agree to the Terms of Service and Privacy Policy to continue.");
      return;
    }
    setBusy(true);
    setErr("");
    try {
      if (inviteToken) {
        const r = await fetch(`${API}/auth/invites/accept`, {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ token: inviteToken, password }),
        });
        if (!r.ok) {
          const j = await r.json().catch(() => ({}));
          throw new Error(j.detail || "Invite acceptance failed");
        }
        await refresh();
        router.push("/dashboard");
      } else {
        await signup(org.trim(), email.trim(), password);
      }
    } catch (e: any) {
      setErr(e.message || "Signup failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid min-h-[100dvh] lg:grid-cols-[1.05fr_1fr]">
      <aside className="hidden flex-col justify-between bg-[#1E293B] p-10 text-slate-100 lg:flex">
        <div className="flex items-center gap-3">
          <span className="grid h-9 w-9 place-items-center rounded-lg bg-[#0D9488] text-white">
            <BrandLogo className="h-6 w-6" />
          </span>
          <div>
            <p className="font-display text-[17px] font-semibold tracking-tight text-white">B-X Nexus</p>
            <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-teal-300/80">Operating Platform</p>
          </div>
        </div>

        <div className="max-w-md space-y-5">
          <h1 className="font-display text-[36px] font-semibold leading-[1.08] tracking-tight text-white">
            Connect your entire operation.
          </h1>
          <p className="text-[14px] leading-relaxed text-slate-300">
            Create an isolated tenant workspace to unify ERP, CRM, commerce, billing, and custom spreadsheets into one executable business graph.
          </p>
          <ul className="space-y-2.5 border-t border-slate-700/80 pt-5 font-mono text-[12px] text-slate-300">
            <li className="flex items-center gap-2.5"><span className="h-1.5 w-1.5 rounded-full bg-[#0D9488]" /> Row-level tenant isolation out of the box</li>
            <li className="flex items-center gap-2.5"><span className="h-1.5 w-1.5 rounded-full bg-[#0D9488]" /> AI-assisted schema onboarding for any app export</li>
            <li className="flex items-center gap-2.5"><span className="h-1.5 w-1.5 rounded-full bg-[#0D9488]" /> Governed simulations, formulas &amp; workflow approvals</li>
          </ul>
        </div>

        <p className="font-mono text-[11px] text-slate-400">B-X Nexus Cloud Platform · Private Enterprise Workspace</p>
      </aside>

      <main className="grid place-items-center bg-[#F8F7F4] p-6">
        <div className="w-full max-w-sm">
          <div className="mb-6 flex items-center gap-2.5 lg:hidden">
            <span className="grid h-8 w-8 place-items-center rounded-lg bg-[#0D9488] text-white">
              <BrandLogo className="h-5 w-5" />
            </span>
            <span className="font-display text-[16px] font-semibold text-[#1E293B]">B-X Nexus</span>
          </div>

          <h2 className="font-display text-[22px] font-semibold tracking-tight text-[#1E293B]">
            {inviteToken ? "Accept workspace invite" : "Create organization"}
          </h2>
          <p className="mt-1 text-[13px] text-[#475569]">
            {inviteToken ? "Set your password to join your team's workspace." : "Provision your private workspace as Owner."}
          </p>

          <form onSubmit={submit} className="mt-6 space-y-3.5 rounded-lg border border-slate-200 bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.04)]">
            {!inviteToken && (
              <>
                <label className="block text-[12px] font-semibold text-[#1E293B]">
                  Organization name
                  <input
                    value={org}
                    onChange={e => setOrg(e.target.value)}
                    placeholder="Acme Manufacturing"
                    required
                    className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13.5px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white"
                  />
                </label>
                <label className="block text-[12px] font-semibold text-[#1E293B]">
                  Work email
                  <input
                    value={email}
                    onChange={e => setEmail(e.target.value)}
                    type="email"
                    autoComplete="email"
                    placeholder="owner@company.com"
                    required
                    className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13.5px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white"
                  />
                </label>
              </>
            )}
            <label className="block text-[12px] font-semibold text-[#1E293B]">
              Password
              <input
                value={password}
                onChange={e => setPassword(e.target.value)}
                type="password"
                autoComplete="new-password"
                placeholder="At least 8 characters"
                required
                minLength={8}
                className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13.5px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white"
              />
            </label>
            <label className="flex items-start gap-2.5 rounded-md border border-slate-200 bg-[#F8F7F4] px-3 py-2.5 text-[12px] leading-snug text-[#475569]">
              <input
                type="checkbox"
                checked={acceptedLegal}
                onChange={e => setAcceptedLegal(e.target.checked)}
                required
                className="mt-0.5 h-4 w-4 shrink-0 rounded border-slate-300 accent-[#0D9488]"
              />
              <span>
                I agree to the{" "}
                <Link href="/terms" target="_blank" className="font-semibold text-[#0F766E] underline hover:text-[#115E59]">
                  Terms of Service
                </Link>{" "}
                and{" "}
                <Link href="/privacy" target="_blank" className="font-semibold text-[#0F766E] underline hover:text-[#115E59]">
                  Privacy Policy
                </Link>
                .
              </span>
            </label>
            {err && <ErrorNote msg={err} />}
            <Btn type="submit" disabled={busy} className="w-full py-2">
              {busy ? "Setting up…" : inviteToken ? "Join workspace" : "Create workspace"}
            </Btn>
          </form>

          <p className="mt-4 text-center text-[12.5px] text-[#475569]">
            Already have an account? <Link href="/login" className="font-semibold text-[#0F766E] hover:underline">Sign in</Link>
          </p>
        </div>
      </main>
    </div>
  );
}
