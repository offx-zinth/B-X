"use client";
import { useState } from "react";
import Link from "next/link";
import {
  CheckCircle,
  GitMerge,
  Sparkle,
  UploadSimple,
  WarningCircle,
} from "@phosphor-icons/react";
import { apiFetch, emitShellRefresh } from "../lib/api";
import { Badge, Btn, Card, ErrorNote, SectionTitle } from "./ui";

type ColumnPlan = {
  source_column: string;
  target: string;
  confidence: number;
  reason: string;
  samples: string[];
  method: string;
};

type AliasProposal = {
  incoming: string;
  canonical: string;
  entity_type: string;
  source_column: string;
  confidence: number;
  reason: string;
  approved: boolean;
};

type Plan = {
  source_name: string;
  engine: string;
  row_count: number;
  columns: ColumnPlan[];
  entities_detected: string[];
  inferred_relationships: { from_type: string; relation: string; to_type: string }[];
  alias_merges: AliasProposal[];
  warnings: string[];
  sample_rows: Record<string, any>[];
  canonical_fields: Record<string, { label: string; group: string; entity: string; kind: string }>;
  parsed_rows?: Record<string, any>[];
};

const MESSY_PRESETS: Record<string, { name: string; sys: string; text: string }> = {
  tally: {
    name: "Tally Vendor & Raw Stock",
    sys: "tally_erp",
    text: `Party_Name,Rm_Desc,Lead_Time_Days,Rate_INR,Closing_Qty,Daily_Usage
Shree Polymer Exports,Medical Grade PVC,18,"₹1,250",240,80
Deccan Foil Pvt Ltd,Blister Alu Foil,12,"₹890",900,90`,
  },
  wms: {
    name: "Custom WMS Dispatch JSON",
    sys: "custom_wms",
    text: JSON.stringify(
      {
        data: [
          {
            consignment_no: "DSP-901",
            buyer: { org_name: "Kaveri Engg. Pvt Ltd", city: "Chennai" },
            item: { title: "Precision Valve Assembly V4", qty: 45 },
            origin_hub: "WH-Chennai Main",
            bill_amt_inr: "₹3,60,000",
            freight_status: "in_transit",
          },
          {
            consignment_no: "DSP-902",
            buyer: { org_name: "Deccan Retail", city: "Bengaluru" },
            item: { title: "Hydraulic Coupling HC-12", qty: 180 },
            origin_hub: "WH-Bengaluru Hub",
            bill_amt_inr: "₹1,45,000",
            freight_status: "delivered",
          },
        ],
      },
      null,
      2,
    ),
  },
  cryptic: {
    name: "Legacy Billing Export",
    sys: "legacy_billing",
    text: `Txn_Ref,Debtor_Company,Invoice_Value,Paid_Status,Overdue_Days
RZP-7781,Kaveri Engg.,"₹3,60,000",pending,24
RZP-7782,Apex Industrial Works,"₹5,20,000",settled,0`,
  },
};

export default function AiOnboardingPanel({
  canWrite,
  onApplied,
}: {
  canWrite: boolean;
  onApplied: () => Promise<void>;
}) {
  const [sourceName, setSourceName] = useState("Custom WMS Dispatch JSON");
  const [sourceSystem, setSourceSystem] = useState("custom_wms");
  const [rawText, setRawText] = useState(MESSY_PRESETS.wms.text);
  const [useAi, setUseAi] = useState(true);
  const [saveConnector, setSaveConnector] = useState(true);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [colMap, setColMap] = useState<Record<string, string>>({});
  const [aliasChecks, setAliasChecks] = useState<Record<string, boolean>>({});
  const [fileRows, setFileRows] = useState<Record<string, any>[] | null>(null);
  const [busy, setBusy] = useState<"analyze" | "apply" | "">("");
  const [err, setErr] = useState("");
  const [result, setResult] = useState<any>(null);

  function hydratePlan(p: Plan) {
    setPlan(p);
    setResult(null);
    const cm: Record<string, string> = {};
    p.columns.forEach(c => { cm[c.source_column] = c.target; });
    setColMap(cm);
    const ac: Record<string, boolean> = {};
    (p.alias_merges || []).forEach(a => { ac[a.incoming] = a.approved; });
    setAliasChecks(ac);
  }

  async function analyzeText() {
    if (!rawText.trim()) return;
    setBusy("analyze"); setErr(""); setFileRows(null);
    try {
      const r = await apiFetch("/integrations/onboard/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source_name: sourceName.trim() || "Custom Import", raw_text: rawText, use_ai: useAi }),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "Analysis failed");
      hydratePlan(j);
    } catch (e: any) {
      setErr(e?.message || "Schema analysis failed");
    } finally {
      setBusy("");
    }
  }

  async function analyzeFile(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (!f) return;
    setBusy("analyze"); setErr("");
    try {
      const fd = new FormData();
      fd.append("f", f);
      fd.append("source_name", sourceName.trim() || f.name);
      fd.append("use_ai", String(useAi));
      const r = await apiFetch("/integrations/onboard/analyze-file", {
        method: "POST",
        body: fd,
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "File analysis failed");
      setSourceName(f.name.replace(/\.[^.]+$/, ""));
      setSourceSystem(f.name.replace(/\.[^.]+$/, "").toLowerCase().replace(/[^a-z0-9]+/g, "_"));
      setFileRows(j.parsed_rows || null);
      hydratePlan(j);
    } catch (ex: any) {
      setErr(ex?.message || "File analysis failed");
    } finally {
      setBusy("");
    }
  }

  async function applyPlan() {
    if (!plan) return;
    setBusy("apply"); setErr("");
    try {
      const aliasMap: Record<string, string> = {};
      (plan.alias_merges || []).forEach(a => {
        if (aliasChecks[a.incoming]) aliasMap[a.incoming] = a.canonical;
      });
      const body: any = {
        source_name: sourceName.trim() || plan.source_name,
        source_system: sourceSystem.trim() || "custom_app",
        column_map: colMap,
        alias_map: aliasMap,
        save_connector: saveConnector,
      };
      if (fileRows) body.records = fileRows;
      else body.raw_text = rawText;

      const r = await apiFetch("/integrations/onboard/apply", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "Apply failed");
      setResult(j);
      emitShellRefresh();
      await onApplied();
    } catch (e: any) {
      setErr(e?.message || "Apply failed");
    } finally {
      setBusy("");
    }
  }

  const canonicalEntries = Object.entries(plan?.canonical_fields || {});

  return (
    <div className="grid gap-4 xl:grid-cols-[1fr_1.35fr]">
      {/* Left: Any Messy Source Input */}
      <Card className="space-y-4 p-4">
        <div className="flex items-start justify-between gap-2">
          <SectionTitle
            kicker="Any App · Any Format"
            title="AI Schema Onboarding"
            hint="Drop a messy Tally/Excel/CSV/XLSX export or paste raw nested JSON from any app not built for B-X Nexus."
          />
          <Badge tone="good"><Sparkle size={11} weight="fill" /> Human-gated</Badge>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block text-[11.5px] font-semibold text-[#1E293B]">
            Source label
            <input
              value={sourceName}
              onChange={e => setSourceName(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-2.5 py-1.5 text-[12.5px]"
            />
          </label>
          <label className="block text-[11.5px] font-semibold text-[#1E293B]">
            System key (lineage tag)
            <input
              value={sourceSystem}
              onChange={e => setSourceSystem(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 bg-[#F8F7F4] px-2.5 py-1.5 font-mono text-[12px]"
            />
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.08em] text-[#475569]">Messy presets:</span>
          {Object.entries(MESSY_PRESETS).map(([k, p]) => (
            <button
              key={k}
              type="button"
              onClick={() => {
                setSourceName(p.name);
                setSourceSystem(p.sys);
                setRawText(p.text);
                setFileRows(null);
                setPlan(null);
                setResult(null);
              }}
              className="rounded border border-slate-200 bg-[#F8F7F4] px-2 py-0.5 text-[11px] font-semibold text-[#1E293B] hover:border-teal-300"
            >
              {p.name}
            </button>
          ))}
        </div>

        <div>
          <div className="mb-1 flex items-center justify-between">
            <span className="text-[11.5px] font-semibold text-[#1E293B]">Paste raw CSV / TSV / Nested JSON</span>
            <label className="inline-flex cursor-pointer items-center gap-1 text-[11.5px] font-semibold text-[#0F766E] hover:underline">
              <UploadSimple size={13} weight="bold" /> Or upload CSV / XLSX / JSON
              <input type="file" className="sr-only" onChange={analyzeFile} />
            </label>
          </div>
          <textarea
            value={rawText}
            onChange={e => { setRawText(e.target.value); setFileRows(null); }}
            rows={11}
            spellCheck={false}
            className="w-full rounded-md border border-slate-300 bg-[#F8F7F4] p-2.5 font-mono text-[11.5px] leading-relaxed text-[#1E293B]"
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 pt-3">
          <label className="inline-flex items-center gap-2 text-[12px] text-[#475569]">
            <input type="checkbox" checked={useAi} onChange={e => setUseAi(e.target.checked)} className="accent-[#0D9488]" />
            Use live AI for ambiguous columns
          </label>
          <Btn onClick={analyzeText} disabled={busy === "analyze" || !rawText.trim()}>
            <Sparkle size={13} weight="fill" /> {busy === "analyze" ? "Analyzing…" : "Analyze schema"}
          </Btn>
        </div>

        {err && <ErrorNote msg={err} />}
      </Card>

      {/* Right: Reviewable AI Mapping Plan + Fuzzy Merges */}
      <Card className="flex flex-col justify-between p-4">
        {!plan ? (
          <div className="grid min-h-[340px] place-items-center text-center">
            <div className="max-w-md space-y-2">
              <p className="font-display text-[15px] font-semibold text-[#1E293B]">Preview & approve before anything touches the graph</p>
              <p className="text-[12.5px] leading-relaxed text-[#475569]">
                Click <b>Analyze schema</b> to flatten nested JSON, detect non-standard column headers, normalize currencies like <span className="font-mono">₹3,60,000</span>, and find fuzzy cross-app entity merges against your live operating graph.
              </p>
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3">
              <div>
                <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.1em] text-[#0F766E]">
                  Proposed Plan · {plan.engine} · {plan.row_count} rows
                </p>
                <h3 className="font-display text-[16px] font-semibold text-[#1E293B]">{plan.source_name}</h3>
              </div>
              <div className="flex flex-wrap gap-1">
                {plan.entities_detected.map(e => <Badge key={e} tone="good">{e}</Badge>)}
              </div>
            </div>

            {/* Warnings */}
            {plan.warnings.length > 0 && (
              <div className="space-y-1 rounded-md border border-amber-200 bg-amber-50/70 p-2.5 text-[11.5px] text-amber-900">
                {plan.warnings.map((w, i) => (
                  <p key={i} className="flex items-start gap-1.5">
                    <WarningCircle size={13} className="mt-0.5 shrink-0 text-amber-600" /> {w}
                  </p>
                ))}
              </div>
            )}

            {/* Editable column mapping table */}
            <div className="max-h-64 overflow-y-auto rounded-md border border-slate-200">
              <table className="w-full text-left text-[11.5px]">
                <thead className="sticky top-0 border-b border-slate-200 bg-[#F8F7F4] font-mono text-[10px] uppercase text-[#475569]">
                  <tr>
                    <th className="px-2.5 py-1.5">Source Column</th>
                    <th className="px-2.5 py-1.5">Samples</th>
                    <th className="px-2.5 py-1.5">B-X Target Role</th>
                    <th className="px-2.5 py-1.5 text-right">Conf</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {plan.columns.map(c => (
                    <tr key={c.source_column}>
                      <td className="px-2.5 py-1.5 font-mono font-semibold text-[#1E293B]">{c.source_column}</td>
                      <td className="max-w-[160px] truncate px-2.5 py-1.5 font-mono text-[10.5px] text-[#475569]">
                        {c.samples.join(" · ") || "—"}
                      </td>
                      <td className="px-2.5 py-1.5">
                        <select
                          value={colMap[c.source_column] || "ignore"}
                          onChange={e => setColMap(prev => ({ ...prev, [c.source_column]: e.target.value }))}
                          className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono text-[11px] text-[#1E293B]"
                        >
                          {canonicalEntries.map(([k, meta]) => (
                            <option key={k} value={k}>
                              [{meta.group}] {meta.label} ({k})
                            </option>
                          ))}
                        </select>
                      </td>
                      <td className="tnum px-2.5 py-1.5 text-right font-mono text-[10.5px] text-[#0F766E]">
                        {Math.round(c.confidence * 100)}%
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* Fuzzy cross-app alias merges */}
            {plan.alias_merges.length > 0 && (
              <div className="space-y-1.5 rounded-md border border-teal-200 bg-[#F0FDFA]/70 p-3">
                <p className="flex items-center gap-1.5 font-mono text-[10.5px] font-semibold uppercase tracking-[0.08em] text-[#0F766E]">
                  <GitMerge size={13} weight="bold" /> Cross-App Fuzzy Entity Merges ({plan.alias_merges.length})
                </p>
                {plan.alias_merges.map(a => (
                  <label key={a.incoming} className="flex items-center justify-between gap-2 rounded bg-white px-2.5 py-1.5 text-[12px] ring-1 ring-teal-200/70">
                    <span className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={!!aliasChecks[a.incoming]}
                        onChange={e => setAliasChecks(prev => ({ ...prev, [a.incoming]: e.target.checked }))}
                        className="accent-[#0D9488]"
                      />
                      <span className="font-mono text-[#475569]">{a.incoming}</span>
                      <span className="font-mono text-[#0F766E]">→</span>
                      <span className="font-semibold text-[#1E293B]">{a.canonical}</span>
                    </span>
                    <Badge tone="good">{a.entity_type} · {Math.round(a.confidence * 100)}%</Badge>
                  </label>
                ))}
              </div>
            )}

            {/* Inferred links */}
            {plan.inferred_relationships.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.08em] text-[#475569]">Links:</span>
                {plan.inferred_relationships.map((rel, i) => (
                  <span key={i} className="rounded bg-[#F8F7F4] px-2 py-0.5 font-mono text-[10.5px] text-[#1E293B] ring-1 ring-slate-200">
                    {rel.from_type} —<b className="text-[#0F766E]">{rel.relation}</b>→ {rel.to_type}
                  </span>
                ))}
              </div>
            )}

            {/* Apply footer */}
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 pt-3">
              <label className="inline-flex items-center gap-2 text-[12px] text-[#475569]">
                <input type="checkbox" checked={saveConnector} onChange={e => setSaveConnector(e.target.checked)} className="accent-[#0D9488]" />
                Save reusable mapping profile
              </label>
              <Btn onClick={applyPlan} disabled={!canWrite || busy === "apply"}>
                {busy === "apply" ? "Compiling…" : "Approve & compile into graph"}
              </Btn>
            </div>

            {result && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-teal-200 bg-[#F0FDFA] px-3 py-2 text-[12px] text-[#0F766E]">
                <span className="flex items-center gap-1.5 font-semibold">
                  <CheckCircle size={15} weight="fill" />
                  Compiled {result.graph?.rows ?? 0} rows → {result.graph?.nodes ?? 0} entities, {result.graph?.edges ?? 0} links (graph v{result.graph?.version ?? "?"})
                </span>
                <Link href="/workspace" className="font-mono text-[11px] font-bold underline">
                  Inspect in Operating Graph →
                </Link>
              </div>
            )}
          </div>
        )}
      </Card>
    </div>
  );
}
