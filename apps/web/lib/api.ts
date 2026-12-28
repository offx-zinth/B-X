export const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

function storedToken(): string {
  if (typeof window === "undefined") return "";
  const raw = localStorage.getItem("xray_session") || localStorage.getItem("xray_token") || "";
  const token = raw.startsWith("{")
    ? (() => { try { return JSON.parse(raw).token || ""; } catch { return ""; } })()
    : raw;
  return token || "";
}

export function headers(): Record<string, string> {
  const token = storedToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

let refreshPromise: Promise<boolean> | null = null;

async function tryRefreshSession(): Promise<boolean> {
  if (typeof window === "undefined") return false;
  if (!refreshPromise) {
    refreshPromise = fetch(`${API}/auth/refresh`, { method: "POST", credentials: "include" })
      .then(async r => {
        if (!r.ok) return false;
        const j = await r.json().catch(() => null);
        if (j?.access_token) {
          try {
            const raw = localStorage.getItem("xray_session");
            const prev = raw && raw.startsWith("{") ? JSON.parse(raw) : {};
            const next = { ...prev, token: j.access_token };
            localStorage.setItem("xray_session", JSON.stringify(next));
            localStorage.setItem("xray_token", j.access_token);
          } catch {}
        }
        return true;
      })
      .catch(() => false)
      .finally(() => { refreshPromise = null; });
  }
  return refreshPromise;
}

function redirectToLogin() {
  if (typeof window === "undefined") return;
  if (window.location.pathname.startsWith("/login") || window.location.pathname.startsWith("/signup")) return;
  localStorage.removeItem("xray_session");
  localStorage.removeItem("xray_token");
  document.cookie = "xray_session=; path=/; Max-Age=0";
  const next = encodeURIComponent(window.location.pathname + window.location.search);
  window.location.href = `/login?next=${next}`;
}

export async function apiFetch(path: string, opts: RequestInit = {}): Promise<Response> {
  const doFetch = () =>
    fetch(`${API}${path}`, {
      ...opts,
      credentials: "include",
      headers: { ...headers(), ...((opts.headers as Record<string, string>) || {}) },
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
