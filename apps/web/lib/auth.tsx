"use client";
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { API, emitShellRefresh } from "./api";
import { clearQueryCache } from "./query";

export type Session = {
  tenant_id: string;
  email: string;
  role: string;
  org?: string;
  mfa_enabled?: boolean;
  email_verified?: boolean;
};

type AuthCtx = {
  session: Session | null;
  loading: boolean;
  error: string;
  login: (email: string, password: string, totpCode?: string) => Promise<void>;
  signup: (org: string, email: string, password: string) => Promise<void>;
  switchOrg: (tenantId: string) => Promise<void>;
  logout: () => void;
  refresh: () => Promise<void>;
};

const Ctx = createContext<AuthCtx | null>(null);
const META_KEY = "bx_session_meta";

function readMeta(): Session | null {
  if (typeof window === "undefined") return null;
  try {
    // Scrub any legacy localStorage JWT artifacts left from pre-hardening sessions.
    localStorage.removeItem("xray_session");
    localStorage.removeItem("xray_token");
    const raw = sessionStorage.getItem(META_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (parsed && parsed.tenant_id && parsed.email) return parsed;
    return null;
  } catch {
    return null;
  }
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const router = useRouter();

  const persist = (s: Session | null) => {
    setSession(s);
    if (typeof window !== "undefined") {
      try {
        localStorage.removeItem("xray_session");
        localStorage.removeItem("xray_token");
        document.cookie = "xray_session=; path=/; Max-Age=0";
        if (s) {
          sessionStorage.setItem(META_KEY, JSON.stringify(s));
        } else {
          sessionStorage.removeItem(META_KEY);
          clearQueryCache();
        }
      } catch {}
    }
  };

  const refresh = useCallback(async () => {
    const cached = readMeta();
    if (cached) setSession(cached);
    try {
      let r = await fetch(`${API}/auth/me`, { credentials: "include" });
      if (r.status === 401) {
        const ref = await fetch(`${API}/auth/refresh`, { method: "POST", credentials: "include" });
        if (ref.ok) {
          r = await fetch(`${API}/auth/me`, { credentials: "include" });
        }
      }
      if (!r.ok) throw new Error("no active cookie session");
      const me = await r.json();
      const tenant = await fetch(`${API}/auth/tenant`, { credentials: "include" })
        .then(t => (t.ok ? t.json() : null))
        .catch(() => null);
      persist({
        tenant_id: me.tenant_id,
        email: me.email,
        role: me.role,
        org: tenant?.name,
        mfa_enabled: Boolean(me.mfa_enabled),
        email_verified: Boolean(me.email_verified),
      });
    } catch {
      persist(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { refresh(); }, [refresh]);

  const login = useCallback(async (email: string, password: string, totpCode?: string) => {
    setError("");
    const payload: Record<string, string> = { email, password };
    if (totpCode?.trim()) payload.totp_code = totpCode.trim();
    const r = await fetch(`${API}/auth/login`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!r.ok) {
      const txt = await r.text();
      let detail = txt;
      try { detail = JSON.parse(txt).detail || txt; } catch {}
      const err: any = new Error(r.status === 401 ? "Invalid email or password." : detail || "Login failed.");
      err.status = r.status;
      err.mfaRequired = String(detail).toLowerCase().includes("mfa") || String(detail).toLowerCase().includes("totp");
      throw err;
    }
    const j = await r.json();
    const tenant = await fetch(`${API}/auth/tenant`, { credentials: "include" })
      .then(x => (x.ok ? x.json() : null))
      .catch(() => null);
    persist({
      tenant_id: j.tenant_id,
      email,
      role: j.role || "Viewer",
      org: tenant?.name,
      mfa_enabled: Boolean(j.mfa_enabled),
      email_verified: Boolean(j.email_verified),
    });
    const nextParam = typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("next") : null;
    const safeNext = nextParam && nextParam.startsWith("/") && !nextParam.startsWith("//") ? nextParam : "/dashboard";
    router.push(safeNext);
  }, [router]);

  const signup = useCallback(async (org: string, email: string, password: string) => {
    setError("");
    const r = await fetch(`${API}/auth/signup`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ org, email, password }),
    });
    if (!r.ok) {
      const txt = await r.text();
      let detail = txt;
      try { detail = JSON.parse(txt).detail || txt; } catch {}
      throw new Error(r.status === 409 ? "Email already registered. Try logging in." : detail || "Signup failed.");
    }
    const j = await r.json();
    persist({ tenant_id: j.tenant_id, email, role: "Owner", org, mfa_enabled: false, email_verified: false });
    const nextParam = typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("next") : null;
    const safeNext = nextParam && nextParam.startsWith("/") && !nextParam.startsWith("//") ? nextParam : "/onboarding";
    router.push(safeNext);
  }, [router]);

  const switchOrg = useCallback(async (tenantId: string) => {
    const r = await fetch(`${API}/auth/switch-org`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tenant_id: tenantId }),
    });
    if (!r.ok) throw new Error(await r.text());
    clearQueryCache();
    await refresh();
    emitShellRefresh();
    router.refresh();
  }, [refresh, router]);

  const logout = useCallback(() => {
    fetch(`${API}/auth/logout`, { method: "POST", credentials: "include" }).catch(() => null);
    persist(null);
    router.push("/login");
  }, [router]);

  const v = useMemo(
    () => ({ session, loading, error, login, signup, switchOrg, logout, refresh }),
    [session, loading, error, login, signup, switchOrg, logout, refresh]
  );
  return <Ctx.Provider value={v}>{children}</Ctx.Provider>;
}

export function useAuth() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}

export function authHeaders(_session: Session | null): Record<string, string> {
  return {};
}
