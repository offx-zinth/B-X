# B-X Nexus — Production Deployment Guide

## 1. Architecture
- **Frontend (`apps/web`):** Next.js 14 deployed on **Vercel** (`https://app.yourdomain.com`) with `NEXT_PUBLIC_API_URL=https://api.yourdomain.com`.
- **Backend (`apps/api`):** FastAPI deployed on **Railway / Fly.io / Render / AWS ECS** (`https://api.yourdomain.com`) using `apps/api/Dockerfile`.
- **Database:** Managed **PostgreSQL 16** (Neon / Supabase / RDS / Railway Postgres) with automated daily backups and a non-superuser app role so PostgreSQL RLS enforces tenant isolation.

## 2. Required Production Secrets
Copy `.env.production.example` and configure all secrets in your backend host:
1. Generate two **independent** 64-char hex keys (`openssl rand -hex 32`) for `JWT_SECRET` and `SECRET_ENCRYPTION_KEY`.
2. Set `ENV=production`, `COOKIE_SECURE=true`, `APP_URL=https://app.yourdomain.com`, `ALLOWED_ORIGINS=https://app.yourdomain.com`.
3. Set `COMPOSIO_API_KEY` (rotated production key from `app.composio.dev`).
4. Set `CASHFREE_ENV=production`, `CASHFREE_CLIENT_ID`, and `CASHFREE_CLIENT_SECRET` (`cfsk_ma_prod_...`).
5. Set `RESEND_API_KEY` + verified sender domain in `EMAIL_FROM`.

## 3. Database Bootstrap, Migrations & Backup/Restore
### Bootstrap & Migrations
Run the base schema bootstrap **before** applying Alembic migrations (the app role has RLS enabled and `init.sql` must exist first):

```bash
psql "$DATABASE_URL" -f infra/postgres/init.sql
cd apps/api && alembic upgrade head
```

Run migrations from a single release/migration job before rolling out new API workers; never run schema DDL from runtime workers.

### Backup & Restore
Take encrypted, off-host logical backups on a schedule:

```bash
pg_dump "$DATABASE_URL" --format=custom --file=backup-$(date +%F).dump
```

Restore into a fresh database (verify the target is empty or intended before restoring):

```bash
pg_restore --clean --if-exists --no-owner --dbname="$RESTORE_DATABASE_URL" backup-$(date +%F).dump
```

Periodically verify restores (at least monthly) by restoring the latest dump into a scratch database, running `psql "$RESTORE_DATABASE_URL" -c "SELECT count(*) FROM xray_store"`, and confirming the API boots and `/ready` returns `200` against it.

## 4. Cashfree Webhook Setup
In **Cashfree Developers → Webhooks**, add:
- **Endpoint URL:** `https://api.yourdomain.com/billing/webhooks/cashfree`
- **Events:** `SUBSCRIPTION_STATUS_CHANGED`, `SUBSCRIPTION_AUTH_STATUS`, `SUBSCRIPTION_PAYMENT_SUCCESS`, `SUBSCRIPTION_PAYMENT_FAILED`
- Signature verification uses `x-webhook-timestamp` + raw body HMAC-SHA256 automatically.

## 5. Pre-Launch Verification
1. `GET https://api.yourdomain.com/health` → `{"ok": true, "store": "postgres", "degraded": false}`
2. `GET https://api.yourdomain.com/ready` → HTTP `200`
3. Visit `https://app.yourdomain.com/privacy` and `/terms` (required for Cashfree & OAuth app review).
4. Sign up a fresh test org → complete `/onboarding` 1-click OAuth → test Cashfree Subscription Checkout in Settings → Billing.
