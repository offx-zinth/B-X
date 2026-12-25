# B-X production audit and roadmap

## Audit snapshot

B-X is Business X-Ray: users import operational data, compile it into a
tenant-scoped executable business graph, inspect causal dependencies, simulate
scenarios, and get grounded explanations. The graph and deterministic
simulation engine are the source of business state; an LLM is an optional
tool-using interpretation layer.

The repository is already a working web/SaaS-oriented prototype, not a blank
React demo. The current product stack is a Next.js 14/TypeScript web client,
FastAPI/Python modular monolith, PostgreSQL JSONB store with a normalized
mirror, optional Redis/Celery workers and Neo4j traversal mirror, and provider-
abstracted Gemini/OpenAI-compatible AI. PostgreSQL is intended to be
authoritative; a process-local store exists for hermetic tests and offline
development.

### Screen and workflow inventory

| Screen | Intended workflow | Current integration |
| --- | --- | --- |
| Data (`/`) | Create/login to an organization; load a sample graph or ingest files; inspect source status | `/auth`, `/ingest`; CSV/XLSX/JSON/PDF/DOCX pipeline |
| Dashboard (`/dashboard`) | Inspect graph counts, bottlenecks, risks, audit changes and simulation activity | `/dashboard/` |
| Workspace (`/workspace`) | Browse/filter graph, inspect a node's properties and impact, simulate edits, review formulas, ask Copilot | `/graph`, `/formulas`, `/simulations`, `/ai` |
| Simulations (`/simulations`) | Run a named scenario or template and inspect baseline deltas | `/simulations` |
| Optimization (`/optimization`) | Rank simulated interventions against an objective | `/ai/optimize` |
| Reports (`/reports`) | Generate a graph-derived report and export CSV | `/reports` |
| Settings (`/settings`) | Inspect account, roles, graph versions and audit entries; add a tenant user | `/auth`, `/graph/versions`, `/audit` |
| Login/signup | Authenticate or provision an Owner tenant | `/auth/login`, `/auth/signup` |

The React client has real API workflows for these screens. Source integrations,
payment collection/subscriptions, account recovery, native desktop packaging,
cloud synchronization, and end-user API credentials are not implemented.
Settings' “Invite” currently creates a user using a client-side hardcoded
password; it is account provisioning, not a secure invitation workflow. Web
sessions currently persist a legacy bearer token in local storage. These are
release blockers, not completed SaaS features.

The Helm chart is not yet wired to the new production guard: it does not set
`ENV=production`, its default database URL uses the superuser, and its
readiness probe targets `/health` rather than `/ready`. Do not deploy that
chart as production until database credentials are provisioned from a secret
using a least-privilege role and the chart is updated accordingly.

### Architecture decision

- **Desktop:** choose Tauri 2 with Rust for the Windows-first native shell;
  retain React/TypeScript for the existing complex graph UI. Qt/C++ would add
  a second frontend rewrite without a product requirement for C++-specific
  native capabilities. Rust is a better fit for a small secure shell and
  cross-platform packaging. The shell must provide native lifecycle, OS
  credential storage, file/notification integration where needed, diagnostics,
  signing, installer generation and a signed update path; it must not simply
  embed an unauthenticated public web page.
- **Product logic/API:** retain the existing Python/FastAPI modular monolith
  initially. The graph compiler, formula evaluator, ingestion and simulation
  are already implemented and tested in Python; replacing them with a Rust or
  C++ service would add migration risk without improving a measured bottleneck.
  Keep a versioned HTTP API so web and desktop clients remain presentation
  layers. Extract services only when operational evidence justifies it.
- **Persistence and SaaS:** PostgreSQL remains authoritative with migrations,
  per-tenant authorization and database RLS. Keep Redis/workers and object
  storage optional until durable async ingest or workload requires them.
  Subscription/billing scope is deferred until product plans are defined;
  never ship simulated checkout or entitlements.
- **AI:** retain the provider-neutral interface and grounded graph tools.
  Preserve visible deterministic operation when AI is unavailable, but label
  it as non-LLM behavior; never describe a deterministic answer as model
  inference. Add persistent conversation/usage state only with an explicit
  retention and privacy design.

## Delivery milestones

1. **Audit and safe runtime (in progress):** map workflows, record architecture
   choices, require secure production config, and prevent a production
   deployment from declaring volatile storage ready.
2. **Identity and data safety:** remove browser local-storage bearer tokens;
   implement cookie-only or native secure credential storage, safe user
   invitation/activation and password recovery, email uniqueness constraints,
   session revocation, CSRF protections for cookie-authenticated mutations,
   and tenant-isolation integration tests. Keep memory storage test-only.
3. **Desktop foundation:** add a Tauri 2 Windows installer, Rust command
   boundary, secure token vault, deep links/file chooser and diagnostics;
   keep the API independently deployable and the web client functional.
4. **Core workflows:** persist and test complete ingest → graph → simulation
   → report workflows, fix all UI error handling and replace any action that
   does not fulfill its label. Add job cancellation/retry and durable
   conversation or run history where users need it.
5. **SaaS operations:** production migrations and backups/restore drills,
   object-storage lifecycle and malware-scan fail-closed policy, rate/usage
   quotas, privacy-aware telemetry, operational alerting and deployment
   secrets. Implement billing only after plans and entitlements are specified.
6. **Release hardening:** signed Windows installer/update channel first,
   Linux/macOS packaging, full API/web/desktop end-to-end tests, dependency and
   security scans, disaster-recovery runbooks, and release/deployment docs.

## Immediate milestone implemented

Production startup now rejects missing/weak JWT configuration, insecure
cookies, non-HTTPS CORS origins, and PostgreSQL URLs using known superuser
roles. Production `/ready` returns HTTP 503 while the API is using its
in-memory fallback; development and hermetic tests retain the fallback. This
is a guardrail, not a claim that the remaining release milestones are complete.
