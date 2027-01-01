"use client";
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  ArrowRight,
  Check,
  CheckCircle,
  Cube,
  Factory,
  Moon,
  Receipt,
  ShoppingCart,
  Sparkle,
  Sun,
  User,
  Warning,
} from "@phosphor-icons/react";
import BrandLogo from "../components/BrandLogo";
import { useAuth } from "../lib/auth";

const SAFETY_BUFFER_DAYS = 4;
const DAILY_ORDERS = 3.5;
const AVG_ORDER_VALUE = 1420;
const BASE_MARGIN_RATE = 0.31;

const CONNECTORS = [
  { name: "Shopify", tag: "Storefront" },
  { name: "Stripe", tag: "Billing" },
  { name: "HubSpot", tag: "CRM" },
  { name: "Zoho CRM", tag: "CRM" },
  { name: "QuickBooks", tag: "Accounting" },
  { name: "Xero", tag: "Accounting" },
];

const ERP_COMPARE = [
  {
    name: "B-X Nexus",
    highlight: true,
    sandbox: "Yes (1-click, zero live edits)",
    stockout: "Yes (Order & SKU pegging)",
    margin: "Yes (Exact $ cash & margin hit)",
    setup: "5 minutes (OAuth overlay)",
  },
  {
    name: "Katana",
    highlight: false,
    sandbox: "No (Live recalculation only)",
    stockout: "Yes (Expected delivery dates)",
    margin: "No (SKU margin only)",
    setup: "Weeks (Migrate ops)",
  },
  {
    name: "Cin7 Core",
    highlight: false,
    sandbox: "No (Live editing only)",
    stockout: "Partial (Reorder reports)",
    margin: "No",
    setup: "Multi-week setup",
  },
  {
    name: "Zoho One",
    highlight: false,
    sandbox: "No (Edit PO + custom SQL)",
    stockout: "Partial (Backorder views)",
    margin: "Partial (Manual Analytics)",
    setup: "Suite lock-in",
  },
  {
    name: "Odoo Enterprise",
    highlight: false,
    sandbox: "Partial (Duplicate staging DB)",
    stockout: "Yes (MPS forecast)",
    margin: "No (Units only)",
    setup: "Months + partner",
  },
  {
    name: "Dynamics 365 BC",
    highlight: false,
    sandbox: "Yes (Planning Worksheet)",
    stockout: "Yes (Order pegging)",
    margin: "Partial (Needs Power BI)",
    setup: "Consultants required",
  },
];

const PLANS = [
  {
    key: "starter",
    name: "Starter",
    priceInr: "Free",
    priceSub: "₹0 / month · Up to 5 seats",
    tagline: "Essential operating graph & read-only connections for small ops teams.",
    cta: "Get Started",
    href: "/signup",
    popular: false,
    features: [
      "Up to 8 connected apps & CSV imports",
      "Unified financial ledger & 1,000 entities",
      "250 AI Analyst queries / month",
      "Scheduled sync & audit export",
    ],
  },
  {
    key: "growth",
    name: "Growth",
    priceInr: "₹14,999",
    priceSub: "/mo · $299/mo · Up to 25 seats",
    tagline: "Full bidirectional What-If simulation sandbox & approval-gated write-backs.",
    cta: "Start 14-Day Trial",
    href: "/signup?plan=growth",
    popular: true,
    features: [
      "25 connected apps & 25,000 graph entities",
      "Full deterministic What-If simulation sandbox",
      "Approval-gated write-backs (Stripe, HubSpot, Zoho, Slack)",
      "3,000 AI Analyst queries / month",
    ],
  },
  {
    key: "enterprise",
    name: "Enterprise",
    priceInr: "₹49,999",
    priceSub: "/mo · $1,200/mo · Up to 500 seats",
    tagline: "Dedicated isolation, 200+ connectors, custom SLA, and compliance controls.",
    cta: "Contact Sales",
    href: "/signup?plan=enterprise",
    popular: false,
    features: [
      "200+ connectors & 250,000 graph entities",
      "50,000 AI Analyst queries / month",
      "SSO/MFA enforcement & Postgres RLS isolation",
      "Dedicated onboarding & 99.9% SLA",
    ],
  },
];

function fmtUsd(n: number) {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  }).format(Math.round(n));
}

export default function LandingPage() {
  const { session } = useAuth();
  const [dark, setDark] = useState(true);
  const [delayDays, setDelayDays] = useState(12);
  const [freightPct, setFreightPct] = useState(10);
  const [writeBackApproved, setWriteBackApproved] = useState(true);
  const [opsApproved, setOpsApproved] = useState(false);
  const [activeGraphNode, setActiveGraphNode] = useState<"customer" | "order" | "invoice" | "product" | "supplier">("order");
  const [aiRan, setAiRan] = useState(false);

  useEffect(() => {
    try {
      const saved = localStorage.getItem("bx_landing_theme");
      if (saved === "light") setDark(false);
      else if (saved === "dark") setDark(true);
    } catch {
      // ignore storage errors
    }
  }, []);

  function toggleTheme(nextDark: boolean) {
    setDark(nextDark);
    try {
      localStorage.setItem("bx_landing_theme", nextDark ? "dark" : "light");
    } catch {
      // ignore
    }
  }

  const sim = useMemo(() => {
    const exposedDays = Math.max(0, delayDays - SAFETY_BUFFER_DAYS);
    const affectedOrders = delayDays === 0 ? 0 : Math.max(1, Math.round(delayDays * DAILY_ORDERS));
    const revenueAtRisk = affectedOrders * AVG_ORDER_VALUE;
    const delayMarginHit = exposedDays * DAILY_ORDERS * AVG_ORDER_VALUE * BASE_MARGIN_RATE * 0.85;
    const freightPenalty = affectedOrders * 95 * (freightPct / 100);
    const marginImpact = Math.round(delayMarginHit + freightPenalty);

    const baseDate = new Date();
    const daysToStockout = Math.max(2, 16 - Math.round(delayDays * 0.65));
    const stockoutDt = new Date(baseDate.getTime() + daysToStockout * 86400000);
    const stockoutLabel =
      delayDays <= SAFETY_BUFFER_DAYS
        ? "No stockout"
        : stockoutDt.toLocaleDateString("en-US", { month: "short", day: "numeric" });

    return {
      affectedOrders,
      revenueAtRisk,
      marginImpact,
      stockoutLabel,
      exposedDays,
    };
  }, [delayDays, freightPct]);

  // Dynamic SVG curve points for Deterministic What-If Sandbox card
  const curvePaths = useMemo(() => {
    const drop = Math.min(46, Math.round(delayDays * 1.9 + freightPct * 0.35));
    const baseline = "M 8 86 C 55 82, 95 72, 145 52 C 185 38, 225 28, 272 20";
    const shocked = `M 8 86 C 55 84, 95 ${76 + Math.round(drop * 0.25)}, 145 ${56 + Math.round(drop * 0.65)} C 185 ${44 + drop}, 225 ${36 + Math.round(drop * 0.92)}, 272 ${28 + Math.round(drop * 0.78)}`;
    const band = `${baseline} L 272 ${28 + Math.round(drop * 0.78)} C 225 ${36 + Math.round(drop * 0.92)}, 185 ${44 + drop}, 145 ${56 + Math.round(drop * 0.65)} C 95 ${76 + Math.round(drop * 0.25)}, 55 84, 8 86 Z`;
    return { baseline, shocked, band };
  }, [delayDays, freightPct]);

  // Theme tokens strictly locked to Teal (#0D9488 / #0F766E / #14B8A6), Slate (#0B1220 / #111A2B / #1E293B / #475569), Off-White (#F8F7F4 / #FFFFFF)
  const t = dark
    ? {
        pageBg: "bg-[#0B1220] text-[#F8F7F4]",
        navBg: "bg-[#0B1220]/90 border-slate-800/80",
        sectionDivider: "border-slate-800/80",
        bandBg: "bg-[#0F172A]/70",
        card: "bg-[#111A2B] border-slate-800/90 shadow-[0_12px_40px_-16px_rgba(0,0,0,0.6)]",
        cardInner: "bg-[#0C1423] border-slate-800/80",
        pill: "bg-[#0D9488]/15 border-[#14B8A6]/30 text-[#5EEAD4]",
        textPrimary: "text-[#F8F7F4]",
        textSecondary: "text-slate-300",
        textMuted: "text-slate-400",
        btnGhost: "bg-slate-900/90 border-slate-700 text-slate-200 hover:bg-slate-800",
        nodeBg: "bg-[#132035] border-slate-700/90 text-slate-100",
        nodeActive: "bg-[#0F2A33] border-[#14B8A6] text-[#F8F7F4] shadow-[0_0_0_1px_rgba(20,184,166,0.45)]",
        tealText: "text-[#2DD4BF]",
        tealBtn: "bg-[#0D9488] hover:bg-[#0F766E] text-white",
        popularCard: "bg-[#111E30] border-[#14B8A6] shadow-[0_0_0_1px_rgba(20,184,166,0.4),0_20px_50px_-20px_rgba(13,148,136,0.35)]",
        tableHeader: "bg-[#0F172A] text-slate-400",
        tableRow: "border-slate-800/80",
      }
    : {
        pageBg: "bg-[#F8F7F4] text-[#1E293B]",
        navBg: "bg-[#F8F7F4]/90 border-slate-200/90",
        sectionDivider: "border-slate-200/90",
        bandBg: "bg-[#F1EFE9]/80",
        card: "bg-white border-slate-200/90 shadow-[0_12px_36px_-18px_rgba(15,23,42,0.14)]",
        cardInner: "bg-[#F8F7F4] border-slate-200/80",
        pill: "bg-[#0D9488]/10 border-[#0D9488]/25 text-[#0F766E]",
        textPrimary: "text-[#0F172A]",
        textSecondary: "text-slate-600",
        textMuted: "text-slate-500",
        btnGhost: "bg-white border-slate-300 text-[#1E293B] hover:bg-slate-50",
        nodeBg: "bg-[#F8F7F4] border-slate-200 text-[#1E293B]",
        nodeActive: "bg-[#F0FDFA] border-[#0D9488] text-[#0F172A] shadow-[0_0_0_1px_rgba(13,148,136,0.28)]",
        tealText: "text-[#0F766E]",
        tealBtn: "bg-[#0F766E] hover:bg-[#0D9488] text-white",
        popularCard: "bg-white border-[#0D9488] shadow-[0_0_0_1px_rgba(13,148,136,0.35),0_20px_50px_-24px_rgba(15,118,110,0.22)]",
        tableHeader: "bg-[#F8F7F4] text-slate-500",
        tableRow: "border-slate-200/80",
      };

  return (
    <div className={`min-h-screen transition-colors duration-200 ${t.pageBg}`}>
      {/* Top Navbar */}
      <header className={`sticky top-0 z-40 border-b backdrop-blur-md ${t.navBg}`}>
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-5 py-3.5 sm:px-8">
          <Link href="/" className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#0D9488] p-1 text-white">
              <BrandLogo className="h-6 w-6" />
            </div>
            <div className="leading-tight">
              <div className={`text-[14px] font-bold tracking-tight ${t.textPrimary}`}>B-X Nexus</div>
              <div className={`text-[9px] font-semibold uppercase tracking-[0.14em] ${t.textMuted}`}>
                Operational Intelligence
              </div>
            </div>
          </Link>

          <nav className={`hidden items-center gap-6 text-[13px] font-medium md:flex ${t.textSecondary}`}>
            <a href="#platform" className="transition hover:text-[#0D9488]">Platform</a>
            <a href="#hero-graph" className="transition hover:text-[#0D9488]">Business Graph</a>
            <a href="#sandbox" className="transition hover:text-[#0D9488]">What-If Sandbox</a>
            <a href="#compare" className="transition hover:text-[#0D9488]">Compare</a>
            <a href="#pricing" className="transition hover:text-[#0D9488]">Pricing</a>
          </nav>

          <div className="flex items-center gap-2.5">
            {/* Light / Dark Toggle */}
            <div
              className={`flex items-center rounded-lg border p-0.5 text-[11px] font-medium ${
                dark ? "border-slate-700 bg-slate-900" : "border-slate-200 bg-white"
              }`}
              role="group"
              aria-label="Color theme"
            >
              <button
                type="button"
                onClick={() => toggleTheme(false)}
                className={`flex items-center gap-1 rounded-md px-2 py-1 transition ${
                  !dark ? "bg-[#0F766E] text-white" : "text-slate-400 hover:text-slate-200"
                }`}
                title="Warm Off-White Light Mode"
              >
                <Sun size={12} weight="bold" />
                <span className="hidden sm:inline">Light</span>
              </button>
              <button
                type="button"
                onClick={() => toggleTheme(true)}
                className={`flex items-center gap-1 rounded-md px-2 py-1 transition ${
                  dark ? "bg-[#0D9488] text-white" : "text-slate-500 hover:text-slate-800"
                }`}
                title="Deep Slate Dark Mode"
              >
                <Moon size={12} weight="bold" />
                <span className="hidden sm:inline">Dark</span>
              </button>
            </div>

            {session ? (
              <Link
                href="/dashboard"
                className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-[12.5px] font-semibold transition ${t.tealBtn}`}
              >
                Open Workspace <ArrowRight size={14} weight="bold" />
              </Link>
            ) : (
              <>
                <Link
                  href="/login"
                  className={`hidden rounded-lg px-3 py-2 text-[12.5px] font-medium transition sm:inline-flex ${t.textSecondary} hover:text-[#0D9488]`}
                >
                  Sign In
                </Link>
                <Link
                  href="/signup"
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-[12.5px] font-semibold transition ${t.tealBtn}`}
                >
                  Connect Your Stack <ArrowRight size={14} weight="bold" />
                </Link>
              </>
            )}
          </div>
        </div>
      </header>

      {/* Hero Section — 2-Column Executive Bento */}
      <section id="hero-graph" className="mx-auto max-w-6xl px-5 pb-14 pt-12 sm:px-8 sm:pt-16">
        <div className="grid grid-cols-1 items-start gap-10 lg:grid-cols-12">
          {/* Left Copy Column */}
          <div className="lg:col-span-5 lg:pt-4">
            <div className={`inline-flex items-center gap-2 rounded-full border px-3 py-1 text-[11.5px] font-medium ${t.pill}`}>
              <span className="h-1.5 w-1.5 rounded-full bg-[#14B8A6]" />
              B-X Nexus · Operational Intelligence Platform
            </div>

            <h1 className={`mt-5 text-4xl font-bold tracking-tight sm:text-[46px] sm:leading-[1.08] ${t.textPrimary}`}>
              Insight, connected.
            </h1>
            <p className={`mt-3 text-lg font-semibold leading-snug sm:text-[21px] ${t.textSecondary}`}>
              Operational intelligence without the ERP rip-and-replace.
            </p>
            <p className={`mt-4 text-[14.5px] leading-relaxed ${t.textMuted}`}>
              Unify Shopify, Stripe, HubSpot, Zoho CRM, QuickBooks, and Xero into a live deterministic
              operational graph. Predict, simulate, and execute with zero migration downtime.
            </p>

            <div className="mt-7 flex flex-wrap items-center gap-3">
              <Link
                href="/signup"
                className={`inline-flex items-center gap-2 rounded-lg px-5 py-2.5 text-[13.5px] font-semibold shadow-sm transition ${t.tealBtn}`}
              >
                Start Free Trial
              </Link>
              <a
                href="#sandbox"
                className={`inline-flex items-center gap-2 rounded-lg border px-5 py-2.5 text-[13.5px] font-semibold transition ${t.btnGhost}`}
              >
                Try Live Sandbox
              </a>
            </div>

            <p className={`mt-4 text-[12px] ${t.textMuted}`}>
              No ERP replacement required · 5-minute OAuth integration
            </p>
          </div>

          {/* Right 3-Card Interactive Bento */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-12 lg:col-span-7">
            {/* Left Tall Card: Live Business Graph */}
            <div className={`rounded-2xl border p-4 sm:col-span-6 ${t.card}`}>
              <div className="mb-3 flex items-center justify-between">
                <div className="flex items-center gap-1.5">
                  <span className={`text-[11.5px] font-semibold ${t.textPrimary}`}>Business Graph</span>
                </div>
                <span className={`font-mono text-[10px] ${t.tealText}`}>LIVE ONTOLOGY</span>
              </div>

              <div className={`relative rounded-xl border p-3.5 ${t.cardInner}`}>
                {/* Graph SVG Connectors */}
                <svg
                  viewBox="0 0 240 248"
                  className="h-[248px] w-full"
                  role="img"
                  aria-label="Interactive operational business graph"
                >
                  <defs>
                    <marker id="bxArrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                      <path d="M 0 1 L 10 5 L 0 9 z" fill="#14B8A6" />
                    </marker>
                  </defs>
                  {/* Customer -> Order */}
                  <path d="M 120 42 L 120 74" stroke="#14B8A6" strokeWidth="1.6" fill="none" markerEnd="url(#bxArrow)" />
                  {/* Order -> Invoice */}
                  <path d="M 100 108 C 72 118, 56 130, 56 146" stroke="#14B8A6" strokeWidth="1.6" fill="none" markerEnd="url(#bxArrow)" />
                  {/* Order -> Product */}
                  <path d="M 140 108 C 168 118, 184 130, 184 146" stroke="#14B8A6" strokeWidth="1.6" fill="none" markerEnd="url(#bxArrow)" />
                  {/* Invoice -> Supplier */}
                  <path d="M 56 184 C 56 206, 84 214, 100 218" stroke={dark ? "#475569" : "#94A3B8"} strokeWidth="1.4" strokeDasharray="3 3" fill="none" />
                  {/* Product -> Supplier */}
                  <path d="M 184 184 C 184 206, 156 214, 140 218" stroke="#14B8A6" strokeWidth="1.6" fill="none" markerEnd="url(#bxArrow)" />

                  {/* Edge labels */}
                  <text x="48" y="131" fontSize="8.5" fill={dark ? "#94A3B8" : "#64748B"} textAnchor="middle">Stripe Invoice</text>
                  <text x="192" y="131" fontSize="8.5" fill={dark ? "#94A3B8" : "#64748B"} textAnchor="middle">Shopify Fulfill</text>
                </svg>

                {/* Interactive HTML Node Overlays */}
                <button
                  type="button"
                  onClick={() => setActiveGraphNode("customer")}
                  className={`absolute left-1/2 top-4 flex -translate-x-1/2 items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[11.5px] font-semibold transition ${
                    activeGraphNode === "customer" ? t.nodeActive : t.nodeBg
                  }`}
                >
                  <User size={13} className={t.tealText} /> Customer
                </button>

                <button
                  type="button"
                  onClick={() => setActiveGraphNode("order")}
                  className={`absolute left-1/2 top-[88px] flex -translate-x-1/2 items-center gap-1.5 rounded-lg border px-3.5 py-1.5 text-[11.5px] font-semibold transition ${
                    activeGraphNode === "order" ? t.nodeActive : t.nodeBg
                  }`}
                >
                  <ShoppingCart size={13} className={t.tealText} /> Order
                </button>

                <button
                  type="button"
                  onClick={() => setActiveGraphNode("invoice")}
                  className={`absolute left-3 top-[160px] flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11px] font-semibold transition ${
                    activeGraphNode === "invoice" ? t.nodeActive : t.nodeBg
                  }`}
                >
                  <Receipt size={12} className={t.tealText} /> Invoice
                </button>

                <button
                  type="button"
                  onClick={() => setActiveGraphNode("product")}
                  className={`absolute right-3 top-[160px] flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11px] font-semibold transition ${
                    activeGraphNode === "product" ? t.nodeActive : t.nodeBg
                  }`}
                >
                  <Cube size={12} className={t.tealText} /> Product
                </button>

                <button
                  type="button"
                  onClick={() => setActiveGraphNode("supplier")}
                  className={`absolute bottom-3 left-1/2 flex -translate-x-1/2 items-center gap-1.5 rounded-lg border px-3.5 py-1.5 text-[11.5px] font-semibold transition ${
                    activeGraphNode === "supplier" ? t.nodeActive : t.nodeBg
                  }`}
                >
                  <Factory size={13} className={t.tealText} /> Supplier
                </button>
              </div>

              <div className={`mt-2.5 flex items-center justify-between text-[11px] ${t.textMuted}`}>
                <span>
                  Selected: <strong className={t.textPrimary}>{activeGraphNode.toUpperCase()}</strong>
                </span>
                <span className={t.tealText}>
                  {activeGraphNode === "supplier"
                    ? `${delayDays}d delay → ${sim.affectedOrders} orders`
                    : activeGraphNode === "invoice"
                    ? "Stripe ↔ CRM synced"
                    : "Cross-app lineage linked"}
                </span>
              </div>
            </div>

            {/* Right Stacked Cards: What-If Sandbox + AI Analyst */}
            <div className="flex flex-col gap-4 sm:col-span-6">
              {/* Top Right: What-If Simulation Sandbox */}
              <div id="sandbox" className={`rounded-2xl border p-4 ${t.card}`}>
                <div className="flex items-center justify-between">
                  <span className={`text-[11.5px] font-semibold ${t.textPrimary}`}>What-If Simulation Sandbox</span>
                  <span className={`font-mono text-[10px] ${t.tealText}`}>+{delayDays}d DELAY</span>
                </div>
                <p className={`mt-1 text-[11.5px] font-medium ${t.textSecondary}`}>
                  Simulation: Q4 Supply Chain Shock
                </p>

                <div className="mt-3 grid grid-cols-3 gap-2">
                  <div className={`rounded-lg border p-2 ${t.cardInner}`}>
                    <div className={`text-[9.5px] ${t.textMuted}`}>Stockout Date</div>
                    <div className={`mt-0.5 flex items-center gap-1 font-mono text-[12px] font-bold ${dark ? "text-amber-300" : "text-amber-700"}`}>
                      <Warning size={11} weight="fill" /> {sim.stockoutLabel}
                    </div>
                  </div>
                  <div className={`rounded-lg border p-2 ${t.cardInner}`}>
                    <div className={`text-[9.5px] ${t.textMuted}`}>Affected Orders</div>
                    <div className={`mt-0.5 font-mono text-[12.5px] font-bold ${t.textPrimary}`}>
                      {sim.affectedOrders}
                    </div>
                  </div>
                  <div className={`rounded-lg border p-2 ${t.cardInner}`}>
                    <div className={`text-[9.5px] ${t.textMuted}`}>Margin Impact</div>
                    <div className={`mt-0.5 font-mono text-[12px] font-bold ${dark ? "text-rose-400" : "text-rose-600"}`}>
                      -{fmtUsd(sim.marginImpact)}
                    </div>
                  </div>
                </div>

                {/* Live Interactive Sliders */}
                <div className="mt-3 space-y-2">
                  <label className="block">
                    <div className={`flex justify-between text-[10.5px] ${t.textMuted}`}>
                      <span>Supplier Delay</span>
                      <span className={`font-mono font-semibold ${t.textPrimary}`}>{delayDays} days</span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={21}
                      value={delayDays}
                      onChange={(e) => {
                        setDelayDays(Number(e.target.value));
                        setAiRan(false);
                      }}
                      className="mt-1 h-1.5 w-full cursor-pointer accent-[#0D9488]"
                    />
                  </label>
                  <label className="block">
                    <div className={`flex justify-between text-[10.5px] ${t.textMuted}`}>
                      <span>Freight Cost Surge</span>
                      <span className={`font-mono font-semibold ${t.textPrimary}`}>+{freightPct}%</span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={30}
                      value={freightPct}
                      onChange={(e) => setFreightPct(Number(e.target.value))}
                      className="mt-1 h-1.5 w-full cursor-pointer accent-[#0D9488]"
                    />
                  </label>
                </div>

                <div className={`mt-3 flex items-center justify-between rounded-lg border px-2.5 py-1.5 ${t.cardInner}`}>
                  <span className={`text-[11px] font-medium ${t.textSecondary}`}>Approve Write-Back</span>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={writeBackApproved}
                    onClick={() => setWriteBackApproved((v) => !v)}
                    className={`relative h-5 w-9 rounded-full transition ${
                      writeBackApproved ? "bg-[#0D9488]" : dark ? "bg-slate-700" : "bg-slate-300"
                    }`}
                  >
                    <span
                      className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition ${
                        writeBackApproved ? "left-[18px]" : "left-0.5"
                      }`}
                    />
                  </button>
                </div>
              </div>

              {/* Bottom Right: AI Business Analyst */}
              <div className={`rounded-2xl border p-4 ${t.card}`}>
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-1.5">
                    <Sparkle size={13} weight="fill" className={t.tealText} />
                    <span className={`text-[11.5px] font-semibold ${t.textPrimary}`}>AI Business Analyst</span>
                  </div>
                  <span className={`font-mono text-[10px] ${t.textMuted}`}>GROUNDED LEDGER</span>
                </div>

                <div className={`mt-2.5 rounded-lg border p-2.5 text-[12px] leading-snug ${t.cardInner} ${t.textSecondary}`}>
                  &ldquo;How will delaying Supplier #04 order by 14 days impact cash flow?&rdquo;
                </div>

                <div className="mt-2.5 flex items-center justify-between gap-2">
                  <span className={`text-[11px] ${t.textMuted}`}>
                    {aiRan
                      ? `Simulated: ${sim.affectedOrders} orders · -${fmtUsd(sim.marginImpact)} margin`
                      : "Deterministic engine preview"}
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      setDelayDays(14);
                      setFreightPct(15);
                      setActiveGraphNode("supplier");
                      setAiRan(true);
                    }}
                    className={`shrink-0 rounded-md px-2.5 py-1 text-[11px] font-semibold transition ${t.tealBtn}`}
                  >
                    Run Simulation
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Native Zero-Code Connections Strip */}
      <section className={`border-y py-8 ${t.sectionDivider} ${t.bandBg}`}>
        <div className="mx-auto max-w-6xl px-5 sm:px-8">
          <p className={`text-center text-[10.5px] font-semibold uppercase tracking-[0.18em] ${t.textMuted}`}>
            Native Zero-Code Connections
          </p>
          <div className="mt-5 flex flex-wrap items-center justify-center gap-x-9 gap-y-4">
            {CONNECTORS.map((c) => (
              <div key={c.name} className="flex items-center gap-2 opacity-80 transition hover:opacity-100">
                <span className="h-2 w-2 rounded-full bg-[#0D9488]" />
                <span className={`text-[15px] font-semibold tracking-tight ${t.textSecondary}`}>{c.name}</span>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* 3-Column Visual Proof Bento */}
      <section id="platform" className="mx-auto max-w-6xl px-5 py-16 sm:px-8">
        <div className="grid grid-cols-1 gap-5 md:grid-cols-3">
          {/* Card 1: Single-Source Financial Reconciliation */}
          <div className={`flex flex-col justify-between rounded-2xl border p-5 ${t.card}`}>
            <div>
              <h2 className={`text-[15.5px] font-bold tracking-tight ${t.textPrimary}`}>
                Single-Source Financial Reconciliation
              </h2>
              <p className={`mt-1.5 text-[12.5px] leading-relaxed ${t.textMuted}`}>
                Auto-match Stripe invoices, Shopify orders, and CRM deals with zero double-counting or multi-currency drift.
              </p>
            </div>

            <div className={`mt-5 rounded-xl border p-4 ${t.cardInner}`}>
              <div className="flex items-center justify-between gap-2">
                <div className="space-y-2">
                  {["Stripe", "Shopify", "Xero"].map((src) => (
                    <div
                      key={src}
                      className={`flex items-center gap-2 rounded-md border px-2.5 py-1 text-[11px] font-semibold ${t.nodeBg}`}
                    >
                      <span className="h-1.5 w-1.5 rounded-full bg-[#14B8A6]" />
                      {src}
                    </div>
                  ))}
                </div>
                <svg viewBox="0 0 64 90" className="h-[88px] w-14 shrink-0" aria-hidden="true">
                  <path d="M 2 14 C 28 14, 34 45, 62 45" stroke="#14B8A6" strokeWidth="1.5" fill="none" />
                  <path d="M 2 45 L 62 45" stroke="#14B8A6" strokeWidth="1.5" fill="none" />
                  <path d="M 2 76 C 28 76, 34 45, 62 45" stroke="#14B8A6" strokeWidth="1.5" fill="none" />
                </svg>
                <div className={`flex items-center gap-1.5 rounded-lg border px-2.5 py-2 text-[11px] font-semibold ${t.pill}`}>
                  <CheckCircle size={14} weight="fill" /> 100% Reconciled
                </div>
              </div>
            </div>
          </div>

          {/* Card 2: Deterministic What-If Sandbox Curve */}
          <div className={`flex flex-col justify-between rounded-2xl border p-5 ${t.card}`}>
            <div>
              <h2 className={`text-[15.5px] font-bold tracking-tight ${t.textPrimary}`}>
                Deterministic What-If Sandbox
              </h2>
              <p className={`mt-1.5 text-[12.5px] leading-relaxed ${t.textMuted}`}>
                Non-destructive scenario modeling for supplier delays, freight spikes, and stockout dates—without editing live POs.
              </p>
            </div>

            <div className={`mt-5 rounded-xl border p-3.5 ${t.cardInner}`}>
              <div className="mb-1 flex items-center justify-between text-[10px]">
                <span className={t.textMuted}>14-Day Margin Trajectory</span>
                <span className={`font-mono font-semibold ${t.tealText}`}>Baseline vs +{delayDays}d</span>
              </div>
              <svg viewBox="0 0 280 102" className="h-[96px] w-full" role="img" aria-label="Deterministic simulation curve">
                {[22, 46, 70, 94].map((y) => (
                  <line key={y} x1="8" y1={y} x2="272" y2={y} stroke={dark ? "#1E293B" : "#E2E8F0"} strokeWidth="1" />
                ))}
                <path d={curvePaths.band} fill="#0D9488" fillOpacity={dark ? "0.22" : "0.14"} />
                <path d={curvePaths.baseline} stroke="#14B8A6" strokeWidth="2" fill="none" />
                <path d={curvePaths.shocked} stroke={dark ? "#5EEAD4" : "#0F766E"} strokeWidth="2" strokeDasharray="4 3" fill="none" />
              </svg>
            </div>
          </div>

          {/* Card 3: Approval-Gated Write-Backs */}
          <div className={`flex flex-col justify-between rounded-2xl border p-5 ${t.card}`}>
            <div>
              <h2 className={`text-[15.5px] font-bold tracking-tight ${t.textPrimary}`}>
                Approval-Gated Write-Backs
              </h2>
              <p className={`mt-1.5 text-[12.5px] leading-relaxed ${t.textMuted}`}>
                Turn AI recommendations into audited actions with multi-role approval gates before touching Stripe, HubSpot, or Zoho.
              </p>
            </div>

            <div className={`mt-5 space-y-2 rounded-xl border p-3.5 ${t.cardInner}`}>
              <div className={`flex items-center justify-between rounded-lg border px-3 py-2 text-[11.5px] ${t.nodeBg}`}>
                <span className="font-medium">Finance Lead</span>
                <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${t.pill}`}>Approved</span>
              </div>
              <div className={`flex items-center justify-between rounded-lg border px-3 py-2 text-[11.5px] ${t.nodeBg}`}>
                <span className="font-medium">Operations</span>
                <button
                  type="button"
                  onClick={() => setOpsApproved((v) => !v)}
                  className={`rounded-full px-2 py-0.5 text-[10px] font-semibold transition ${
                    opsApproved
                      ? t.pill
                      : dark
                      ? "bg-amber-500/15 text-amber-300 border border-amber-500/30"
                      : "bg-amber-50 text-amber-700 border border-amber-200"
                  }`}
                >
                  {opsApproved ? "Approved" : "Pending · Click"}
                </button>
              </div>
              <Link
                href="/signup"
                className={`block w-full rounded-lg border py-1.5 text-center text-[11px] font-semibold transition ${
                  opsApproved ? t.tealBtn + " border-transparent" : t.btnGhost
                }`}
              >
                {opsApproved ? "Ready: Execute Write-Back to Stripe & Zoho" : "Execute Write-Back to QuickBooks & Shopify"}
              </Link>
            </div>
          </div>
        </div>
      </section>

      {/* Why B-X Nexus vs ERPs Comparison */}
      <section id="compare" className={`border-t py-14 ${t.sectionDivider}`}>
        <div className="mx-auto max-w-6xl px-5 sm:px-8">
          <div className="max-w-2xl">
            <p className={`text-[11px] font-semibold uppercase tracking-[0.16em] ${t.tealText}`}>
              Built to sit above your ERP
            </p>
            <h2 className={`mt-2 text-2xl font-bold tracking-tight sm:text-3xl ${t.textPrimary}`}>
              How B-X Nexus handles What-If simulations vs. legacy ERPs
            </h2>
          </div>

          <div className={`mt-7 overflow-x-auto rounded-2xl border ${t.card}`}>
            <table className="w-full min-w-[680px] text-left text-[12.5px]">
              <thead>
                <tr className={`border-b text-[11px] font-semibold uppercase tracking-wider ${t.tableHeader} ${t.tableRow}`}>
                  <th className="px-4 py-3">Platform</th>
                  <th className="px-4 py-3">Non-Destructive Sandbox</th>
                  <th className="px-4 py-3">Exact Orders & Stockout Dates</th>
                  <th className="px-4 py-3">Exact $ Margin Hit</th>
                  <th className="px-4 py-3">Time to Value</th>
                </tr>
              </thead>
              <tbody>
                {ERP_COMPARE.map((row) => (
                  <tr
                    key={row.name}
                    className={`border-b last:border-b-0 ${t.tableRow} ${
                      row.highlight ? (dark ? "bg-[#0D9488]/10" : "bg-[#F0FDFA]/80") : ""
                    }`}
                  >
                    <td className={`px-4 py-3 font-semibold ${row.highlight ? t.tealText : t.textPrimary}`}>
                      {row.name}
                    </td>
                    <td className={`px-4 py-3 ${row.highlight ? "font-semibold " + t.textPrimary : t.textSecondary}`}>
                      {row.sandbox}
                    </td>
                    <td className={`px-4 py-3 ${t.textSecondary}`}>{row.stockout}</td>
                    <td className={`px-4 py-3 ${row.highlight ? "font-semibold " + t.tealText : t.textSecondary}`}>
                      {row.margin}
                    </td>
                    <td className={`px-4 py-3 ${t.textMuted}`}>{row.setup}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      {/* Predictable Plans Pricing Section */}
      <section id="pricing" className={`border-t py-16 ${t.sectionDivider}`}>
        <div className="mx-auto max-w-6xl px-5 sm:px-8">
          <div className="grid grid-cols-1 items-start gap-8 lg:grid-cols-12">
            {/* Left Heading */}
            <div className="lg:col-span-3 lg:pt-4">
              <h2 className={`text-2xl font-bold leading-tight tracking-tight sm:text-[26px] ${t.textPrimary}`}>
                Predictable plans for growing enterprises
              </h2>
              <p className={`mt-3 text-[13px] leading-relaxed ${t.textMuted}`}>
                Start free on your real data. Upgrade anytime via Cashfree (UPI AutoPay, eNACH &amp; Cards) with zero lock-in.
              </p>
            </div>

            {/* Right 3 Pricing Cards */}
            <div className="grid grid-cols-1 gap-4 md:grid-cols-3 lg:col-span-9">
              {PLANS.map((plan) => (
                <div
                  key={plan.key}
                  className={`flex flex-col justify-between rounded-2xl border p-5 ${
                    plan.popular ? t.popularCard : t.card
                  }`}
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <h3 className={`text-[15px] font-bold ${t.textPrimary}`}>{plan.name}</h3>
                      {plan.popular && (
                        <span className="rounded-full bg-[#0D9488] px-2.5 py-0.5 text-[9.5px] font-bold uppercase tracking-wider text-white">
                          Most Popular
                        </span>
                      )}
                    </div>
                    <div className="mt-3 flex items-baseline gap-1">
                      <span className={`text-3xl font-bold tracking-tight ${t.textPrimary}`}>{plan.priceInr}</span>
                      {plan.key !== "starter" && (
                        <span className={`text-[12px] font-medium ${t.textMuted}`}>/mo</span>
                      )}
                    </div>
                    <p className={`mt-1 text-[11px] ${t.textMuted}`}>{plan.priceSub}</p>
                    <p className={`mt-3 text-[12px] leading-relaxed ${t.textSecondary}`}>{plan.tagline}</p>

                    <ul className="mt-4 space-y-2">
                      {plan.features.map((f) => (
                        <li key={f} className={`flex items-start gap-2 text-[12px] ${t.textSecondary}`}>
                          <Check size={14} weight="bold" className={`mt-0.5 shrink-0 ${t.tealText}`} />
                          <span>{f}</span>
                        </li>
                      ))}
                    </ul>
                  </div>

                  <Link
                    href={plan.href}
                    className={`mt-6 block w-full rounded-lg border py-2.5 text-center text-[12.5px] font-semibold transition ${
                      plan.popular ? t.tealBtn + " border-transparent" : t.btnGhost
                    }`}
                  >
                    {plan.cta}
                  </Link>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>

      {/* Footer */}
      <footer className={`border-t py-8 ${t.sectionDivider}`}>
        <div className="mx-auto flex max-w-6xl flex-col items-center justify-between gap-4 px-5 text-[12px] sm:flex-row sm:px-8">
          <div className="flex items-center gap-2">
            <div className="flex h-6 w-6 items-center justify-center rounded-md bg-[#0D9488] p-0.5 text-white">
              <BrandLogo className="h-4 w-4" />
            </div>
            <span className={`font-semibold ${t.textPrimary}`}>B-X Nexus</span>
            <span className={t.textMuted}>· Insight, connected.</span>
          </div>
          <div className={`flex items-center gap-5 ${t.textMuted}`}>
            <Link href="/privacy" className="hover:text-[#0D9488]">Privacy Policy</Link>
            <Link href="/terms" className="hover:text-[#0D9488]">Terms &amp; Refunds</Link>
            <Link href="/login" className="hover:text-[#0D9488]">Sign In</Link>
            <Link href="/signup" className="hover:text-[#0D9488]">Start Free</Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
