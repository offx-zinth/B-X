"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useAuth } from "../../lib/auth";
import BrandLogo from "../../components/BrandLogo";
import { Btn, ErrorNote } from "../../components/ui";

export default function Login() {
  const { login, session, loading } = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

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
    try {
      await login(email.trim(), password);
    } catch (e: any) {
      setErr(e.message || "Login failed");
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
            <li className="flex items-center gap-2.5"><span className="h-1.5 w-1.5 rounded-full bg-[#0D9488]" /> Isolated tenant workspaces with server-side RBAC</li>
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

          <h2 className="font-display text-[22px] font-semibold tracking-tight text-[#1E293B]">Sign in to workspace</h2>
          <p className="mt-1 text-[13px] text-[#475569]">Enter your organization credentials to continue.</p>

          <form onSubmit={submit} className="mt-6 space-y-3.5 rounded-lg border border-slate-200 bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.04)]">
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
              Password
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
            {err && <ErrorNote msg={err} />}
            <Btn type="submit" disabled={busy} className="w-full py-2">
              {busy ? "Signing in…" : "Sign in"}
            </Btn>
            <div className="border-t border-slate-100 pt-2.5 text-center">
              <button
                type="button"
                onClick={() => { setEmail("demo@acme.co"); setPassword("secret123"); setErr(""); }}
                className="font-mono text-[11px] text-[#0F766E] hover:underline"
              >
                Use local sandbox account
              </button>
            </div>
          </form>

          <p className="mt-4 text-center text-[12.5px] text-[#475569]">
            Need a workspace? <Link href="/signup" className="font-semibold text-[#0F766E] hover:underline">Create organization</Link>
          </p>
        </div>
      </main>
    </div>
  );
}
