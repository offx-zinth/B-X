import { ReactNode } from "react";

export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <div className={`rounded-lg border border-slate-200/90 bg-white shadow-[0_1px_2px_rgba(15,23,42,0.04)] ${className}`}>
      {children}
    </div>
  );
}

export function PageHeader({
  kicker,
  title,
  subtitle,
  actions,
}: {
  kicker?: string;
  title: string;
  subtitle?: string;
  actions?: ReactNode;
}) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-3 border-b border-slate-200 pb-3.5">
      <div className="min-w-0">
        {kicker && (
          <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.12em] text-[#0F766E]">
            {kicker}
          </p>
        )}
        <h1 className="mt-0.5 font-display text-[20px] font-semibold leading-tight tracking-tight text-[#1E293B]">
          {title}
        </h1>
        {subtitle && <p className="mt-0.5 text-[12.5px] text-[#475569]">{subtitle}</p>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}

export function SectionTitle({ kicker, title, hint }: { kicker?: string; title: string; hint?: string }) {
  return (
    <div>
      {kicker && <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#0F766E]">{kicker}</p>}
      <h2 className="mt-0.5 font-display text-[14.5px] font-semibold tracking-tight text-[#1E293B]">{title}</h2>
      {hint && <p className="mt-0.5 max-w-[70ch] text-[12px] leading-snug text-[#475569]">{hint}</p>}
    </div>
  );
}

export function Btn({ children, onClick, variant = "primary", disabled, type = "button", className = "", title }: {
  children: ReactNode; onClick?: () => void; variant?: "primary" | "ghost" | "danger"; disabled?: boolean; type?: "button" | "submit"; className?: string; title?: string;
}) {
  const v = variant === "primary"
    ? "bg-[#0F766E] text-white hover:bg-[#115E59] border border-[#0F766E] disabled:bg-slate-200 disabled:border-slate-200 disabled:text-slate-500 disabled:cursor-not-allowed"
    : variant === "danger"
    ? "border border-red-200 bg-red-50 text-red-700 hover:bg-red-100 disabled:opacity-50 disabled:cursor-not-allowed"
    : "border border-slate-200 bg-white text-[#1E293B] hover:border-slate-300 hover:bg-slate-50 disabled:opacity-50 disabled:cursor-not-allowed";
  return (
    <button type={type} disabled={disabled} onClick={onClick} title={title}
      className={`btn inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-md px-3 py-1.5 text-[12.5px] font-semibold leading-none transition-colors ${v} ${className}`}>
      {children}
    </button>
  );
}

export function Badge({ children, tone = "neutral" }: { children: ReactNode; tone?: "neutral" | "good" | "warn" | "bad" }) {
  const t = tone === "good" ? "border-teal-200/80 bg-[#F0FDFA] text-[#0F766E]"
    : tone === "warn" ? "border-amber-200 bg-amber-50 text-amber-800"
    : tone === "bad" ? "border-red-200 bg-red-50 text-red-700"
    : "border-slate-200 bg-slate-100 text-[#475569]";
  return (
    <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded border px-1.5 py-[2px] text-[10.5px] font-semibold tracking-wide ${t}`}>
      {children}
    </span>
  );
}

export function MetricStrip({ items }: { items: { label: string; value: string; sub?: string }[] }) {
  const cols = items.length >= 4 ? "sm:grid-cols-2 lg:grid-cols-4" : "sm:grid-cols-3";
  return (
    <dl className={`grid grid-cols-1 divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white shadow-[0_1px_2px_rgba(15,23,42,0.04)] ${cols} sm:divide-x sm:divide-y-0`}>
      {items.map(m => (
        <div key={m.label} className="px-4 py-3.5">
          <dt className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#475569]">{m.label}</dt>
          <dd className="tnum mt-1 font-display text-[22px] font-semibold leading-none tracking-tight text-[#1E293B]">{m.value}</dd>
          {m.sub && <dd className="tnum mt-1.5 truncate font-mono text-[11px] text-[#475569]">{m.sub}</dd>}
        </div>
      ))}
    </dl>
  );
}

export function EmptyState({ title, body, action }: { title: string; body: string; action?: ReactNode }) {
  return (
    <div className="grid place-items-center rounded-lg border border-dashed border-slate-300 bg-white px-6 py-10 text-center">
      <div className="max-w-sm">
        <p className="font-display text-[14px] font-semibold text-[#1E293B]">{title}</p>
        <p className="mt-1 text-[12.5px] leading-relaxed text-[#475569]">{body}</p>
        {action && <div className="mt-3.5">{action}</div>}
      </div>
    </div>
  );
}

export function Skeleton({ className = "" }: { className?: string }) {
  return <div className={`animate-pulse rounded-md bg-slate-200/70 ${className}`} />;
}

export function ErrorNote({ msg }: { msg: string }) {
  return (
    <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-[12.5px] font-medium text-red-700">
      {msg}
    </p>
  );
}

export function SuccessNote({ msg }: { msg: string }) {
  return (
    <p role="status" className="rounded-md border border-teal-200 bg-[#F0FDFA] px-3 py-2 text-[12.5px] font-medium text-[#0F766E]">
      {msg}
    </p>
  );
}

export function ConfirmModal({
  open,
  title,
  body,
  confirmLabel = "Confirm",
  danger = true,
  busy = false,
  onConfirm,
  onClose,
}: {
  open: boolean;
  title: string;
  body: string;
  confirmLabel?: string;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  if (!open) return null;
  return (
    <div role="dialog" aria-modal="true" className="fixed inset-0 z-[80] grid place-items-center bg-slate-900/45 p-4 backdrop-blur-[1px]" onClick={onClose}>
      <div className="w-full max-w-md rounded-lg border border-slate-200 bg-white p-5 shadow-2xl" onClick={e => e.stopPropagation()}>
        <h3 className="font-display text-[15px] font-semibold text-[#1E293B]">{title}</h3>
        <p className="mt-1.5 text-[12.5px] leading-relaxed text-[#475569]">{body}</p>
        <div className="mt-5 flex justify-end gap-2">
          <Btn variant="ghost" onClick={onClose} disabled={busy}>Cancel</Btn>
          <Btn variant={danger ? "danger" : "primary"} onClick={onConfirm} disabled={busy}>
            {busy ? "Working…" : confirmLabel}
          </Btn>
        </div>
      </div>
    </div>
  );
}

export function SlideDrawer({
  open,
  title,
  subtitle,
  onClose,
  children,
}: {
  open: boolean;
  title: string;
  subtitle?: string;
  onClose: () => void;
  children: ReactNode;
}) {
  if (!open) return null;
  return (
    <div role="dialog" aria-modal="true" className="fixed inset-0 z-[75] flex justify-end bg-slate-900/35 backdrop-blur-[1px]" onClick={onClose}>
      <div className="flex h-full w-full max-w-md flex-col border-l border-slate-200 bg-white shadow-2xl" onClick={e => e.stopPropagation()}>
        <div className="flex items-start justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
          <div className="min-w-0">
            <h3 className="truncate font-display text-[15px] font-semibold text-[#1E293B]">{title}</h3>
            {subtitle && <p className="mt-0.5 truncate text-[12px] text-[#475569]">{subtitle}</p>}
          </div>
          <button type="button" onClick={onClose} aria-label="Close panel" className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-[#1E293B]">
            ✕
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">{children}</div>
      </div>
    </div>
  );
}
