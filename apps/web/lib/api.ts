export const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export function headers(): Record<string, string> {
  // Browser requests authenticate strictly via HttpOnly cookies (`credentials: "include"`).
  // Zero JWTs are stored in localStorage to eliminate XSS token theft.
  return {};
}

let refreshPromise: Promise<boolean> | null = null;

async function tryRefreshSession(): Promise<boolean> {
  if (typeof window === "undefined") return false;
  if (!refreshPromise) {
    refreshPromise = fetch(`${API}/auth/refresh`, { method: "POST", credentials: "include" })
      .then(r => r.ok)
      .catch(() => false)
      .finally(() => { refreshPromise = null; });
  }
  return refreshPromise;
}

function redirectToLogin() {
  if (typeof window === "undefined") return;
  if (window.location.pathname.startsWith("/login") || window.location.pathname.startsWith("/signup")) return;
  try {
    sessionStorage.removeItem("bx_session_meta");
    localStorage.removeItem("xray_session");
    localStorage.removeItem("xray_token");
  } catch {}
  const next = encodeURIComponent(window.location.pathname + window.location.search);
  window.location.href = `/login?next=${next}`;
}

export async function apiFetch(path: string, opts: RequestInit = {}): Promise<Response> {
  const doFetch = () =>
    fetch(`${API}${path}`, {
      ...opts,
      credentials: "include",
      headers: { ...((opts.headers as Record<string, string>) || {}) },
    });
  let r = await doFetch();
  if (r.status === 401) {
    const ok = await tryRefreshSession();
    if (ok) r = await doFetch();
    if (r.status === 401) redirectToLogin();
  }
  return r;
}

export async function api(path: string, opts: RequestInit = {}) {
  const r = await apiFetch(path, {
    ...opts,
    headers: { "Content-Type": "application/json", ...((opts.headers as Record<string, string>) || {}) },
  });
  if (!r.ok) {
    const txt = await r.text();
    try {
      const parsed = JSON.parse(txt);
      throw new Error(parsed.detail || txt);
    } catch (e: any) {
      if (e?.message && e.message !== txt && !txt.startsWith("{")) throw e;
      throw new Error(txt || `HTTP ${r.status}`);
    }
  }
  return r.json();
}

export async function apiForm(path: string, file: File) {
  const fd = new FormData();
  fd.append("f", file);
  const r = await apiFetch(path, { method: "POST", body: fd });
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}

export async function downloadFile(path: string, fallbackName: string) {
  const r = await apiFetch(path);
  if (!r.ok) throw new Error(`Export failed (${r.status})`);
  const blob = await r.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fallbackName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function emitShellRefresh() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("bx:refresh-shell"));
  }
}

export function formatNum(v: any, maxDec = 2): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v);
  return n.toLocaleString(undefined, { maximumFractionDigits: maxDec });
}

export function formatDate(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso).slice(0, 16);
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function humanize(s?: string | null): string {
  if (!s) return "—";
  return s.replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase());
}

export type XNode = {
  id: string;
  type: string;
  name: string;
  properties: Record<string, any>;
  state?: string;
  confidence?: number;
  level?: string;
  last_observed?: string;
  source_docs?: string[];
  source_systems?: string[];
};
