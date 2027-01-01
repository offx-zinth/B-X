import Link from "next/link";
import BrandLogo from "../../components/BrandLogo";

export default function TermsOfServicePage() {
  return (
    <div className="min-h-[100dvh] bg-[#F8F7F4] text-[#1E293B]">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex h-14 max-w-4xl items-center justify-between px-6">
          <Link href="/" className="flex items-center gap-2.5">
            <span className="grid h-8 w-8 place-items-center rounded-lg bg-[#0D9488] text-white">
              <BrandLogo className="h-5 w-5" />
            </span>
            <span className="font-display text-[15px] font-semibold text-[#1E293B]">B-X Nexus</span>
          </Link>
          <div className="flex items-center gap-4 text-[12.5px] font-semibold text-[#475569]">
            <Link href="/privacy" className="hover:text-[#0F766E]">Privacy Policy</Link>
            <Link href="/login" className="hover:text-[#0F766E]">Sign in</Link>
            <Link href="/signup" className="rounded-md bg-[#0F766E] px-3 py-1.5 text-white hover:bg-[#115E59]">
              Start Free
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-4xl space-y-6 px-6 py-10">
        <div>
          <p className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.12em] text-[#0F766E]">
            Legal &amp; Commercial Terms
          </p>
          <h1 className="mt-1 font-display text-[28px] font-semibold tracking-tight text-[#0F172A]">
            Terms of Service, Refund &amp; Cancellation Policy
          </h1>
          <p className="mt-1 text-[13px] text-[#475569]">Effective &amp; Last Updated: December 28, 2026</p>
        </div>

        <section className="space-y-5 rounded-xl border border-slate-200 bg-white p-6 text-[13.5px] leading-relaxed text-[#475569] shadow-[0_1px_2px_rgba(15,23,42,0.04)]">
          <div>
            <h2 className="font-display text-[16px] font-semibold text-[#1E293B]">
              1. Acceptance of Terms &amp; Service Scope
            </h2>
            <p className="mt-1.5">
              By creating a B-X Nexus workspace or clicking &ldquo;I agree&rdquo; during registration, you bind your organization (&ldquo;Customer&rdquo;) to these Terms of Service. B-X Nexus provides cloud-hosted Decision Intelligence, Causal Operating Graph unification, Non-Destructive What-If Simulation, and Approval-Gated Workflow software. Customer retains 100% ownership and title to all business records, financial data, and files ingested into its workspace.
            </p>
          </div>

          <div>
            <h2 className="font-display text-[16px] font-semibold text-[#1E293B]">
              2. Subscription Plans, Billing Cycles &amp; Payment Gateway
            </h2>
            <p className="mt-1.5">
              B-X Nexus offers three monthly subscription tiers: <strong className="text-[#1E293B]">Starter (₹0/mo · $0/mo)</strong>, <strong className="text-[#1E293B]">Growth (₹14,999/mo · $299/mo)</strong>, and <strong className="text-[#1E293B]">Enterprise (₹49,999/mo · $1,200/mo)</strong>. Paid subscriptions are billed on a recurring monthly cycle in advance via <strong className="text-[#1E293B]">Cashfree Subscriptions</strong> supporting UPI AutoPay, eNACH, and Credit/Debit Cards. Displayed prices exclude applicable GST or statutory indirect taxes, which are itemized at checkout or invoicing where required.
            </p>
          </div>

          <div className="rounded-lg border border-teal-200 bg-[#F0FDFA] p-4">
            <h2 className="font-display text-[16px] font-semibold text-[#0F766E]">
              3. Refund &amp; Cancellation Policy (Cashfree-Compliant)
            </h2>
            <ul className="mt-2 list-disc space-y-1.5 pl-5 text-[#1E293B]">
              <li>
                <strong>Self-Serve Cancellation:</strong> Workspace Owners may cancel any paid subscription at any time from <strong>Settings → Billing &amp; Usage</strong>. Cancellation immediately terminates the recurring Cashfree auto-debit mandate, prevents all future charges, and reverts the workspace to the free Starter tier.
              </li>
              <li>
                <strong>7-Day Initial Purchase Refund Window:</strong> First-time subscribers to Growth or Enterprise may request a full refund within 7 calendar days of initial payment if the platform fails to operate materially as documented or cannot connect supported systems due to a platform defect.
              </li>
              <li>
                <strong>Duplicate or Erroneous Charges:</strong> Any verified duplicate charge, failed mandate reversal, or unauthorized transaction will be refunded 100%.
              </li>
              <li>
                <strong>Refund Processing Timeline:</strong> Approved refunds are issued exclusively back to the original payment instrument via Cashfree Payments within <strong>5 to 7 business days</strong>. Partial-month refunds do not apply after the 7-day initial window except where mandated by applicable law.
              </li>
              <li>
                <strong>Billing Support:</strong> Submit cancellation disputes or refund requests with your workspace Tenant ID and Cashfree Subscription ID to <span className="font-mono text-[#0F766E]">billing@bxnexus.com</span>.
              </li>
            </ul>
          </div>

          <div>
            <h2 className="font-display text-[16px] font-semibold text-[#1E293B]">
              4. Service Level Agreement (SLA) &amp; Availability
            </h2>
            <p className="mt-1.5">
              For Growth and Enterprise workspaces, B-X Nexus targets 99.9% monthly platform uptime excluding scheduled maintenance windows (announced at least 24 hours in advance) and force majeure events. Enterprise customers receive dedicated onboarding and priority incident response SLAs as specified in their order form.
            </p>
          </div>

          <div>
            <h2 className="font-display text-[16px] font-semibold text-[#1E293B]">
              5. Human-in-the-Loop Governance &amp; Acceptable Use
            </h2>
            <p className="mt-1.5">
              Simulations and AI intelligence outputs are decision-support tools grounded in your connected data. Consequential operational actions and external system write-backs require explicit human review and approval by an authorized Admin or Owner. You agree to connect only systems you are legally authorized to access, protect workspace credentials and API keys, and refrain from reverse engineering, automated scraping, or multi-tenant probing.
            </p>
          </div>

          <div>
            <h2 className="font-display text-[16px] font-semibold text-[#1E293B]">
              6. Limitation of Liability &amp; Indemnification
            </h2>
            <p className="mt-1.5">
              To the maximum extent permitted by applicable law, neither party shall be liable for indirect, incidental, consequential, or lost-profit damages arising from use of simulation estimates. B-X Nexus&apos;s aggregate cumulative liability arising out of or related to these Terms shall not exceed the total subscription fees actually paid by Customer to B-X Nexus during the twelve (12) months immediately preceding the event giving rise to liability.
            </p>
          </div>

          <div>
            <h2 className="font-display text-[16px] font-semibold text-[#1E293B]">
              7. Termination &amp; Data Deletion
            </h2>
            <p className="mt-1.5">
              Either party may terminate for uncured material breach upon 15 days&apos; written notice. Workspace Owners may export workspace audit logs and permanently delete their workspace and all tenant records at any time from Settings.
            </p>
          </div>

          <div>
            <h2 className="font-display text-[16px] font-semibold text-[#1E293B]">
              8. Governing Law &amp; Dispute Resolution
            </h2>
            <p className="mt-1.5">
              These Terms are governed by and construed in accordance with the laws of India, without regard to conflict-of-law principles. Subject to mandatory consumer protection laws, the courts in Bengaluru, Karnataka, India shall have exclusive jurisdiction over any dispute arising out of these Terms.
            </p>
          </div>
        </section>
      </main>
    </div>
  );
}
