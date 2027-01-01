"use client";
import Link from "next/link";
import { ArrowSquareOut } from "@phosphor-icons/react";
import { formatNum, humanize } from "../lib/api";
import { Badge, SlideDrawer } from "./ui";

export type LedgerProofKind = "revenue" | "unpaid_ar" | "margin" | "stock_cover" | null;

function usd(v: any): string {
  const n = Number(v || 0);
  const sign = n < 0 ? "-" : "";
  return `${sign}$${Math.abs(n).toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
}

export default function LedgerProofDrawer({
  kind,
  ledger,
  onClose,
}: {
  kind: LedgerProofKind;
  ledger: any;
  onClose: () => void;
}) {
  if (!kind || !ledger) return null;

  const titles: Record<Exclude<LedgerProofKind, null>, { title: string; subtitle: string }> = {
    revenue: {
      title: "Booked & Collected Revenue Proof",
      subtitle: "Deduplicated across connected orders and settling payments — single source of truth.",
    },
    unpaid_ar: {
      title: "Open / Unpaid Receivables Proof",
      subtitle: "Reconciled per customer across open invoices, receivables ledgers, and account balances.",
    },
    margin: {
      title: "Gross Margin & Cost Basis Proof",
      subtitle: "Booked revenue minus observed production/cost line items.",
    },
    stock_cover: {
      title: "Inventory & Material Stock Cover Proof",
      subtitle: "Ordered from lowest days of cover & critical buffer items first.",
    },
  };

  const meta = titles[kind];
  const rev = ledger.revenue || {};
  const ar = ledger.unpaid_ar || {};
  const mg = ledger.margin || {};
  const sc = ledger.stock_cover || {};

  return (
    <SlideDrawer open={Boolean(kind)} title={meta.title} subtitle={meta.subtitle} onClose={onClose}>
      <div className="space-y-4">
        {kind === "revenue" && (
          <>
            <div className="grid grid-cols-3 gap-2 rounded-lg border border-slate-200 bg-[#F8F7F4] p-3 text-center">
              <div>
                <p className="font-mono text-[9.5px] uppercase text-[#475569]">Booked</p>
                <p className="tnum mt-0.5 font-mono text-[14px] font-bold text-[#1E293B]">{usd(rev.total)}</p>
              </div>
              <div>
                <p className="font-mono text-[9.5px] uppercase text-[#475569]">Collected</p>
                <p className="tnum mt-0.5 font-mono text-[14px] font-bold text-[#0F766E]">{usd(rev.collected)}</p>
              </div>
              <div>
                <p className="font-mono text-[9.5px] uppercase text-[#475569]">Open Billed</p>
                <p className="tnum mt-0.5 font-mono text-[14px] font-bold text-amber-700">{usd(rev.open)}</p>
              </div>
            </div>
            <div className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
              {(rev.line_items || []).length === 0 ? (
                <p className="p-4 text-[12.5px] text-[#475569]">No revenue transactions recorded yet.</p>
              ) : (
                (rev.line_items || []).map((it: any) => (
                  <Link
                    key={it.id}
                    href={`/workspace?node=${encodeURIComponent(it.node_id)}`}
                    onClick={onClose}
                    className="flex items-start justify-between gap-3 px-3.5 py-2.5 text-[12px] hover:bg-[#F8F7F4]"
                  >
                    <div className="min-w-0">
                      <p className="truncate font-semibold text-[#1E293B]">{it.customer_name}</p>
                      <p className="mt-0.5 font-mono text-[10.5px] text-[#475569]">
                        {it.ref} · {(it.systems || []).join(", ")}
                      </p>
                    </div>
                    <div className="shrink-0 text-right">
                      <p className="tnum font-mono font-semibold text-[#1E293B]">{usd(it.amount)}</p>
                      <Badge tone={it.paid_amount > 0 ? "good" : "warn"}>{humanize(it.status)}</Badge>
                    </div>
                  </Link>
                ))
              )}
            </div>
          </>
        )}

        {kind === "unpaid_ar" && (
          <>
            <div className="grid grid-cols-3 gap-2 rounded-lg border border-slate-200 bg-[#F8F7F4] p-3 text-center">
              <div>
                <p className="font-mono text-[9.5px] uppercase text-[#475569]">Total Unpaid</p>
                <p className="tnum mt-0.5 font-mono text-[14px] font-bold text-amber-700">{usd(ar.total)}</p>
              </div>
              <div>
                <p className="font-mono text-[9.5px] uppercase text-[#475569]">Overdue</p>
                <p className="tnum mt-0.5 font-mono text-[14px] font-bold text-red-600">{usd(ar.overdue)}</p>
              </div>
              <div>
                <p className="font-mono text-[9.5px] uppercase text-[#475569]">Accounts</p>
                <p className="tnum mt-0.5 font-mono text-[14px] font-bold text-[#1E293B]">{ar.account_count ?? 0}</p>
              </div>
            </div>
            <div className="space-y-2.5">
              {(ar.by_customer || []).length === 0 ? (
                <p className="rounded-lg border border-slate-200 p-4 text-[12.5px] text-[#475569]">Zero unpaid receivables.</p>
              ) : (
                (ar.by_customer || []).map((c: any, idx: number) => (
                  <div key={c.customer_id || idx} className="rounded-lg border border-slate-200 bg-white p-3">
                    <div className="flex items-center justify-between gap-2">
                      <div className="min-w-0">
                        <p className="truncate text-[13px] font-semibold text-[#1E293B]">
                          {idx + 1}. {c.customer_name}
                        </p>
                        <p className="font-mono text-[10px] text-[#475569]">
                          {c.invoice_count} open item{c.invoice_count === 1 ? "" : "s"} · {(c.systems || []).join(", ")}
                        </p>
                      </div>
                      <div className="shrink-0 text-right">
                        <p className="tnum font-mono text-[13px] font-bold text-amber-700">{usd(c.total_unpaid)}</p>
                        {c.overdue > 0 && (
                          <span className="font-mono text-[10px] font-semibold text-red-600">{usd(c.overdue)} overdue</span>
                        )}
                      </div>
                    </div>
                    <div className="mt-2 space-y-1 border-t border-slate-100 pt-2">
                      {(c.items || []).map((it: any, j: number) => (
                        <Link
                          key={j}
                          href={`/workspace?node=${encodeURIComponent(it.node_id)}`}
                          onClick={onClose}
                          className="flex items-center justify-between gap-2 rounded bg-[#F8F7F4] px-2 py-1 font-mono text-[11px] text-[#475569] hover:text-[#0F766E]"
                        >
                          <span className="flex items-center gap-1 truncate">
                            <ArrowSquareOut size={11} className="shrink-0" /> {it.ref}
                          </span>
                          <span className="tnum shrink-0 font-semibold text-[#1E293B]">{usd(it.amount)}</span>
                        </Link>
                      ))}
                    </div>
                  </div>
                ))
              )}
            </div>
          </>
        )}

        {kind === "margin" && (
          <>
            <div className="grid grid-cols-3 gap-2 rounded-lg border border-slate-200 bg-[#F8F7F4] p-3 text-center">
              <div>
                <p className="font-mono text-[9.5px] uppercase text-[#475569]">Revenue</p>
                <p className="tnum mt-0.5 font-mono text-[13.5px] font-bold text-[#1E293B]">{usd(mg.revenue_total)}</p>
              </div>
              <div>
                <p className="font-mono text-[9.5px] uppercase text-[#475569]">Cost Basis</p>
                <p className="tnum mt-0.5 font-mono text-[13.5px] font-bold text-red-600">{usd(mg.cost_total)}</p>
              </div>
              <div>
                <p className="font-mono text-[9.5px] uppercase text-[#475569]">Gross Margin</p>
                <p className="tnum mt-0.5 font-mono text-[13.5px] font-bold text-[#0F766E]">
                  {usd(mg.gross_margin)} ({mg.margin_pct ?? 0}%)
                </p>
              </div>
            </div>
            <p className="font-mono text-[10.5px] text-[#475569]">
              Basis: <b className="text-[#1E293B]">{humanize(mg.cost_basis || "production_run_rate")}</b>
            </p>
            <div className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
              {(mg.line_items || []).length === 0 ? (
                <p className="p-4 text-[12.5px] text-[#475569]">No cost line items linked yet.</p>
              ) : (
                (mg.line_items || []).map((it: any) => (
                  <Link
                    key={it.node_id}
                    href={`/workspace?node=${encodeURIComponent(it.node_id)}`}
                    onClick={onClose}
                    className="flex items-start justify-between gap-3 px-3.5 py-2.5 text-[12px] hover:bg-[#F8F7F4]"
                  >
                    <div className="min-w-0">
                      <p className="truncate font-semibold text-[#1E293B]">{it.name}</p>
                      <p className="mt-0.5 font-mono text-[10.5px] text-[#475569]">
                        {it.detail} · {(it.systems || []).join(", ")}
                      </p>
                    </div>
                    <span className="tnum shrink-0 font-mono font-semibold text-red-600">{usd(it.amount)}</span>
                  </Link>
                ))
              )}
            </div>
          </>
        )}

        {kind === "stock_cover" && (
          <>
            <div className="grid grid-cols-3 gap-2 rounded-lg border border-slate-200 bg-[#F8F7F4] p-3 text-center">
              <div>
                <p className="font-mono text-[9.5px] uppercase text-[#475569]">Total Units</p>
                <p className="tnum mt-0.5 font-mono text-[14px] font-bold text-[#1E293B]">{formatNum(sc.total_units, 0)}</p>
              </div>
              <div>
                <p className="font-mono text-[9.5px] uppercase text-[#475569]">Min Cover</p>
                <p className="tnum mt-0.5 font-mono text-[14px] font-bold text-red-600">
                  {sc.min_days_cover != null ? `${sc.min_days_cover}d` : "—"}
                </p>
              </div>
              <div>
                <p className="font-mono text-[9.5px] uppercase text-[#475569]">Avg Cover</p>
                <p className="tnum mt-0.5 font-mono text-[14px] font-bold text-[#0F766E]">
                  {sc.avg_days_cover != null ? `${sc.avg_days_cover}d` : "—"}
                </p>
              </div>
            </div>
            <div className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
              {(sc.line_items || []).map((it: any) => (
                <Link
                  key={it.node_id}
                  href={`/workspace?node=${encodeURIComponent(it.node_id)}`}
                  onClick={onClose}
                  className="flex items-start justify-between gap-3 px-3.5 py-2.5 text-[12px] hover:bg-[#F8F7F4]"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <p className="truncate font-semibold text-[#1E293B]">{it.name}</p>
                      <Badge tone={it.status === "critical" ? "bad" : it.status === "low" ? "warn" : "good"}>
                        {it.status}
                      </Badge>
                    </div>
                    <p className="mt-0.5 font-mono text-[10.5px] text-[#475569]">
                      {it.type} · {formatNum(it.stock_units, 0)} units
                      {it.daily_burn_rate ? ` · ${formatNum(it.daily_burn_rate, 0)}/day` : ""}
                      {it.reorder_point ? ` · reorder ${formatNum(it.reorder_point, 0)}` : ""}
                    </p>
                  </div>
                  <span className={`tnum shrink-0 font-mono text-[12px] font-bold ${
                    it.status === "critical" ? "text-red-600" : it.status === "low" ? "text-amber-700" : "text-[#0F766E]"
                  }`}>
                    {it.days_of_cover != null ? `${it.days_of_cover}d` : `${formatNum(it.stock_units, 0)}u`}
                  </span>
                </Link>
              ))}
            </div>
          </>
        )}
      </div>
    </SlideDrawer>
  );
}
