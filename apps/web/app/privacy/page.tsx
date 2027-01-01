import Link from "next/link";
import BrandLogo from "../../components/BrandLogo";

export default function PrivacyPolicyPage() {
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
            <Link href="/terms" className="hover:text-[#0F766E]">Terms of Service</Link>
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
            Legal &amp; Data Protection (DPDP Act 2023 &amp; GDPR)
          </p>
          <h1 className="mt-1 font-display text-[28px] font-semibold tracking-tight text-[#0F172A]">
            Privacy Policy &amp; Data Security
          </h1>
          <p className="mt-1 text-[13px] text-[#475569]">Effective &amp; Last Updated: December 28, 2026</p>
        </div>

        <section className="space-y-5 rounded-xl border border-slate-200 bg-white p-6 text-[13.5px] leading-relaxed text-[#475569] shadow-[0_1px_2px_rgba(15,23,42,0.04)]">
          <div>
            <h2 className="font-display text-[16px] font-semibold text-[#1E293B]">
              1. Scope, Data Fiduciary &amp; Controller Role
            </h2>
            <p className="mt-1.5">
              This Privacy Policy governs how B-X Nexus Technologies (&ldquo;B-X Nexus&rdquo;, &ldquo;we&rdquo;, &ldquo;our&rdquo;) collects, processes, stores, and protects personal and operational data in accordance with India&apos;s Digital Personal Data Protection Act, 2023 (&ldquo;DPDP Act&rdquo;) and the EU/UK General Data Protection Regulation (&ldquo;GDPR&rdquo;). For workspace account and billing records, B-X Nexus acts as a Data Fiduciary / Data Controller. For business records synchronized by your organization from connected integrations, B-X Nexus acts strictly as a Data Processor on your organization&apos;s documented instructions.
            </p>
          </div>

          <div>
            <h2 className="font-display text-[16px] font-semibold text-[#1E293B]">
              2. Categories of Data We Process
            </h2>
            <ul className="mt-1.5 list-disc space-y-1.5 pl-5">
              <li>
                <strong className="text-[#1E293B]">Account &amp; Identity Data:</strong> Work email address, organization name, role assignments, password hashes, MFA verification metadata, and email verification status.
              </li>
              <li>
                <strong className="text-[#1E293B]">Connected Integration &amp; File Data:</strong> Operational, order, inventory, CRM, and accounting records explicitly authorized by your workspace via OAuth or API connectors (such as Shopify, Stripe, HubSpot, Zoho CRM, QuickBooks Online, or Xero) or uploaded directly (CSV, Excel, JSON, PDF). We request read-only scopes by default and never execute outbound write-backs without explicit human approval.
              </li>
              <li>
                <strong className="text-[#1E293B]">Security &amp; Audit Telemetry:</strong> Immutable workspace audit logs, API key prefixes, session timestamps, and connector sync status required for tenant governance and incident prevention.
              </li>
            </ul>
          </div>

          <div>
            <h2 className="font-display text-[16px] font-semibold text-[#1E293B]">
              3. Lawful Basis, Purpose Limitation &amp; Zero AI Training
            </h2>
            <p className="mt-1.5">
              Under the DPDP Act (Section 4 &amp; Section 6) and GDPR (Article 6(1)(b) and 6(1)(f)), we process personal data strictly on the basis of explicit clickwrap consent, contractual necessity to deliver the B-X Nexus platform, and legal compliance obligations. When you query B-X Nexus Intelligence, only bounded, relevant context from your tenant graph is sent to the configured inference provider. Your business records are never shared across tenants or used to train foundation AI models.
            </p>
          </div>

          <div>
            <h2 className="font-display text-[16px] font-semibold text-[#1E293B]">
              4. Multi-Tenant Isolation &amp; Cryptographic Safeguards
            </h2>
            <ul className="mt-1.5 list-disc space-y-1.5 pl-5">
              <li>Every organization operates inside a hard tenant boundary enforced at the database layer using PostgreSQL Row-Level Security (RLS).</li>
              <li>Connector OAuth tokens, API keys, and webhook signing secrets are encrypted at rest with authenticated AES-256-GCM encryption using keys isolated from session signing secrets.</li>
              <li>Browser sessions use HttpOnly JWT cookies with refresh rotation and optional RFC 6238 two-factor authentication (TOTP).</li>
            </ul>
          </div>

          <div>
            <h2 className="font-display text-[16px] font-semibold text-[#1E293B]">
              5. Sub-Processors &amp; Cross-Border Transfers
            </h2>
            <p className="mt-1.5">
              We engage vetted sub-processors solely to operate the service under written data processing agreements and appropriate transfer safeguards (including Standard Contractual Clauses where applicable):
            </p>
            <ul className="mt-1.5 list-disc space-y-1.5 pl-5">
              <li><strong className="text-[#1E293B]">Cashfree Payments:</strong> Subscription billing, UPI AutoPay, eNACH mandates, and card processing. B-X Nexus never stores raw card numbers, CVVs, or UPI PINs.</li>
              <li><strong className="text-[#1E293B]">Cloud &amp; PostgreSQL Infrastructure:</strong> Encrypted tenant storage, compute, and automated backups.</li>
              <li><strong className="text-[#1E293B]">Transactional Email Providers (Resend / SMTP):</strong> Delivery of account verification, password reset, and workspace invitation messages.</li>
              <li><strong className="text-[#1E293B]">Configured LLM Inference Providers:</strong> Ephemeral inference under zero-data-retention and zero-training terms.</li>
            </ul>
          </div>

          <div>
            <h2 className="font-display text-[16px] font-semibold text-[#1E293B]">
              6. Data Retention &amp; Deletion
            </h2>
            <p className="mt-1.5">
              We retain workspace data only for as long as your organization maintains an active subscription or as required by statutory tax and accounting laws. Disconnecting an integration immediately purges its stored encrypted credentials. Workspace Owners may export audit logs and execute immediate, permanent tenant erasure at any time via <strong className="text-[#1E293B]">Settings → Workspace → Delete Workspace</strong>, which removes tenant users, graph objects, simulations, integrations, and credentials.
            </p>
          </div>

          <div>
            <h2 className="font-display text-[16px] font-semibold text-[#1E293B]">
              7. Your Rights Under DPDP Act &amp; GDPR
            </h2>
            <p className="mt-1.5">
              Subject to applicable law, Data Principals and Data Subjects have the right to: (a) obtain confirmation and access to personal data processed; (b) request correction or updating of inaccurate data; (c) request erasure or withdraw consent at any time; (d) request data portability in machine-readable format (CSV/JSON); and (e) nominate an individual to exercise rights under the DPDP Act or lodge a complaint with the Data Protection Board of India or your local EU/UK supervisory authority.
            </p>
          </div>

          <div className="rounded-lg border border-slate-200 bg-[#F8F7F4] p-4">
            <h2 className="font-display text-[15px] font-semibold text-[#1E293B]">
              8. Grievance Officer &amp; Data Protection Contact
            </h2>
            <p className="mt-1 text-[13px]">
              In accordance with Section 13 of the DPDP Act, 2023 and GDPR Article 37, you may contact our Grievance Officer and Data Protection Officer for any privacy inquiries, rights requests, or complaints:
            </p>
            <ul className="mt-2 space-y-1 font-mono text-[12px] text-[#1E293B]">
              <li>Grievance Officer: Privacy &amp; Compliance Desk, B-X Nexus Technologies</li>
              <li>Email: grievance@bxnexus.com · privacy@bxnexus.com</li>
              <li>Location: Bengaluru, Karnataka, India</li>
              <li>Response SLA: Acknowledgement within 48 hours; resolution within 7 business days (and no later than 30 days under GDPR).</li>
            </ul>
          </div>
        </section>
      </main>
    </div>
  );
}
