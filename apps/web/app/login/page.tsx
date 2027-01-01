"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useAuth } from "../../lib/auth";
import { API } from "../../lib/api";
import BrandLogo from "../../components/BrandLogo";
import { Btn, ErrorNote } from "../../components/ui";

export default function Login() {
  const { login, session, loading } = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [needsMfa, setNeedsMfa] = useState(false);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const [isLocalhost, setIsLocalhost] = useState(false);
  const [mode, setMode] = useState<"login" | "reset_request" | "reset_confirm">("login");
  const [resetToken, setResetToken] = useState("");
  const [newPassword, setNewPassword] = useState("");

  useEffect(() => {
    if (typeof window !== "undefined") {
      const h = window.location.hostname;
      setIsLocalhost(h === "localhost" || h === "127.0.0.1");
      const params = new URLSearchParams(window.location.search);
      const tok = params.get("reset_token") || params.get("token");
      if (tok && tok.trim()) {
        setResetToken(tok.trim());
        setMode("reset_confirm");
        setErr("");
        setInfo("Enter a new password below to complete your password reset.");
        window.history.replaceState({}, "", "/login");
      }
    }
  }, []);

  useEffect(() => {
    if (!loading && session) {
      const nextParam = new URLSearchParams(window.location.search).get("next");
      const safe = nextParam && nextParam.startsWith("/") && !nextParam.startsWith("//") ? nextParam : "/dashboard";
      router.replace(safe);
    }
  }, [loading, session, router]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr("");
    setInfo("");
    try {
      await login(email.trim(), password, needsMfa ? totpCode : undefined);
    } catch (e: any) {
      if (e?.mfaRequired) {
        setNeedsMfa(true);
        setErr("Enter the 6-digit authenticator code for this account.");
      } else {
        setErr(e.message || "Login failed");
      }
    } finally {
      setBusy(false);
    }
  }

  async function requestReset(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr("");
    setInfo("");
    try {
      const r = await fetch(`${API}/auth/password-reset/request`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.trim() }),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.detail || "Reset request failed");
      if (j.dev_reset_token) {
        setResetToken(j.dev_reset_token);
        setInfo("Reset token issued (development mode). Enter your new password below.");
      } else {
        setInfo("If that email is registered, a password reset token has been sent.");
      }
      setMode("reset_confirm");
    } catch (e: any) {
      setErr(e.message || "Reset request failed");
    } finally {
      setBusy(false);
    }
  }

  async function confirmReset(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr("");
    setInfo("");
    try {
      const r = await fetch(`${API}/auth/password-reset/confirm`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: resetToken.trim(), new_password: newPassword }),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.detail || "Password reset failed");
      setPassword(newPassword);
      setNewPassword("");
      setResetToken("");
      setMode("login");
      setInfo("Password updated and prior sessions revoked. Sign in with your new password.");
    } catch (e: any) {
      setErr(e.message || "Password reset failed");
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
            Insight, connected.
          </h1>
          <p className="text-[14px] leading-relaxed text-slate-300">
            One unified workspace combining business intelligence, an executable operating graph, deterministic simulations, and approval-gated operations.
          </p>
          <ul className="space-y-2.5 border-t border-slate-700/80 pt-5 font-mono text-[12px] text-slate-300">
            <li className="flex items-center gap-2.5"><span className="h-1.5 w-1.5 rounded-full bg-[#0D9488]" /> Isolated tenant workspaces with server-side RBAC & TOTP MFA</li>
            <li className="flex items-center gap-2.5"><span className="h-1.5 w-1.5 rounded-full bg-[#0D9488]" /> Deterministic graph engine & versioned simulations</li>
            <li className="flex items-center gap-2.5"><span className="h-1.5 w-1.5 rounded-full bg-[#0D9488]" /> Controlled workflows with audit trail & approval gates</li>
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
            {mode === "login" ? "Sign in to workspace" : "Reset workspace password"}
          </h2>
          <p className="mt-1 text-[13px] text-[#475569]">
            {mode === "login"
              ? "Enter your organization credentials to continue."
              : "Revoke existing sessions and set a new password."}
          </p>

          {info && (
            <div className="mt-4 rounded-md border border-teal-200 bg-teal-50/70 px-3 py-2 text-[12px] text-[#0F766E]">
              {info}
            </div>
          )}

          {mode === "login" && (
            <form onSubmit={submit} className="mt-5 space-y-3.5 rounded-lg border border-slate-200 bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.04)]">
              <label className="block text-[12px] font-semibold text-[#1E293B]">
                Work email
                <input
                  value={email}
                  onChange={e => setEmail(e.target.value)}
                  type="email"
                  autoComplete="email"
                  placeholder="name@company.com"
                  required
                  className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13.5px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white"
                />
              </label>
              <label className="block text-[12px] font-semibold text-[#1E293B]">
                <span className="flex items-center justify-between">
                  <span>Password</span>
                  <button
                    type="button"
                    onClick={() => { setMode("reset_request"); setErr(""); setInfo(""); }}
                    className="font-normal text-[11.5px] text-[#0F766E] hover:underline"
                  >
                    Forgot password?
                  </button>
                </span>
                <input
                  value={password}
                  onChange={e => setPassword(e.target.value)}
                  type="password"
                  autoComplete="current-password"
                  placeholder="••••••••"
                  required
                  minLength={8}
                  className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13.5px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white"
                />
              </label>
              {needsMfa && (
                <label className="block text-[12px] font-semibold text-[#1E293B]">
                  Authenticator 6-digit code (2FA)
                  <input
                    value={totpCode}
                    onChange={e => setTotpCode(e.target.value)}
                    inputMode="numeric"
                    maxLength={6}
                    placeholder="123456"
                    required
                    className="mt-1 w-full rounded-md border border-teal-400 bg-white px-3 py-2 font-mono text-[14px] tracking-[0.2em] text-[#1E293B] outline-none focus:border-[#0D9488]"
                  />
                </label>
              )}
              {err && <ErrorNote msg={err} />}
              <Btn type="submit" disabled={busy} className="w-full py-2">
                {busy ? "Signing in…" : "Sign in"}
              </Btn>
              {isLocalhost && (
                <div className="border-t border-slate-100 pt-2.5 text-center">
                  <button
                    type="button"
                    onClick={() => { setEmail("demo@acme.co"); setPassword("secret123"); setNeedsMfa(false); setErr(""); }}
                    className="font-mono text-[11px] text-[#0F766E] hover:underline"
                  >
                    Use local sandbox account
                  </button>
                </div>
              )}
            </form>
          )}

          {mode === "reset_request" && (
            <form onSubmit={requestReset} className="mt-5 space-y-3.5 rounded-lg border border-slate-200 bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.04)]">
              <label className="block text-[12px] font-semibold text-[#1E293B]">
                Account email
                <input
                  value={email}
                  onChange={e => setEmail(e.target.value)}
                  type="email"
                  required
                  placeholder="name@company.com"
                  className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13.5px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white"
                />
              </label>
              {err && <ErrorNote msg={err} />}
              <Btn type="submit" disabled={busy} className="w-full py-2">
                {busy ? "Issuing token…" : "Send reset instructions"}
              </Btn>
              <button
                type="button"
                onClick={() => { setMode("login"); setErr(""); }}
                className="w-full text-center text-[12px] text-[#475569] hover:text-[#1E293B]"
              >
                Back to sign in
              </button>
            </form>
          )}

          {mode === "reset_confirm" && (
            <form onSubmit={confirmReset} className="mt-5 space-y-3.5 rounded-lg border border-slate-200 bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.04)]">
              <label className="block text-[12px] font-semibold text-[#1E293B]">
                Reset token
                <input
                  value={resetToken}
                  onChange={e => setResetToken(e.target.value)}
                  required
                  placeholder="Paste reset token"
                  className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 font-mono text-[12px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white"
                />
              </label>
              <label className="block text-[12px] font-semibold text-[#1E293B]">
                New password (min 8 chars)
                <input
                  value={newPassword}
                  onChange={e => setNewPassword(e.target.value)}
                  type="password"
                  minLength={8}
                  required
                  placeholder="••••••••"
                  className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-3 py-2 text-[13.5px] text-[#1E293B] outline-none focus:border-[#0D9488] focus:bg-white"
                />
              </label>
              {err && <ErrorNote msg={err} />}
              <Btn type="submit" disabled={busy} className="w-full py-2">
                {busy ? "Updating password…" : "Set new password"}
              </Btn>
              <button
                type="button"
                onClick={() => { setMode("login"); setErr(""); }}
                className="w-full text-center text-[12px] text-[#475569] hover:text-[#1E293B]"
              >
                Cancel
              </button>
            </form>
          )}

          <p className="mt-4 text-center text-[12.5px] text-[#475569]">
            Need a workspace? <Link href="/signup" className="font-semibold text-[#0F766E] hover:underline">Create organization</Link>
          </p>
        </div>
      </main>
    </div>
  );
}
