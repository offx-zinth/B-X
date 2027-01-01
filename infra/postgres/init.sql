-- Business X-Ray schema. Postgres is the system of record for the graph.
-- The application also runs against an in-process store with the same
-- interface (app/core/store.py); this file is the durable production schema.
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- ---------- Identity / tenancy ----------
CREATE TABLE IF NOT EXISTS tenants (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  name TEXT NOT NULL,
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS users (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  email TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'Viewer'
    CHECK (role IN ('Owner','Admin','Analyst','Viewer')),
  created_at TIMESTAMPTZ DEFAULT now(),
  UNIQUE(tenant_id, email)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_global ON users(lower(email));

-- ---------- Ingestion ----------
CREATE TABLE IF NOT EXISTS data_sources (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  filename TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'file',
  status TEXT NOT NULL DEFAULT 'QUEUED'
    CHECK (status IN ('QUEUED','PROCESSING','parsed','COMPLETED','FAILED','PARTIAL')),
  row_count INT DEFAULT 0,
  columns JSONB DEFAULT '[]',
  error TEXT,
  object_key TEXT,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_sources_tenant ON data_sources(tenant_id);

-- ---------- Graph ----------
CREATE TABLE IF NOT EXISTS nodes (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  type TEXT NOT NULL,
  name TEXT NOT NULL,
  properties JSONB NOT NULL DEFAULT '{}',
  state TEXT DEFAULT 'active',
  level TEXT NOT NULL DEFAULT 'INFERRED'
    CHECK (level IN ('CONFIRMED','INFERRED','USER_DEFINED','AI_SUGGESTED')),
  provenance JSONB NOT NULL DEFAULT '[]',
  source_docs JSONB NOT NULL DEFAULT '[]',
  confidence DOUBLE PRECISION DEFAULT 1.0,
  last_observed TIMESTAMPTZ,
  created_at TIMESTAMPTZ DEFAULT now(),
  updated_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_nodes_tenant ON nodes(tenant_id);
CREATE INDEX IF NOT EXISTS idx_nodes_type ON nodes(tenant_id, type);

CREATE TABLE IF NOT EXISTS edges (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  source_node UUID NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
  target_node UUID NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
  type TEXT NOT NULL,
  properties JSONB NOT NULL DEFAULT '{}',
  conditions JSONB NOT NULL DEFAULT '{}',
  formula TEXT,
  level TEXT NOT NULL DEFAULT 'INFERRED'
    CHECK (level IN ('CONFIRMED','INFERRED','USER_DEFINED','AI_SUGGESTED')),
  provenance JSONB NOT NULL DEFAULT '[]',
  source_docs JSONB NOT NULL DEFAULT '[]',
  confidence DOUBLE PRECISION DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS idx_edges_tenant ON edges(tenant_id);
CREATE INDEX IF NOT EXISTS idx_edges_source ON edges(tenant_id, source_node);
CREATE INDEX IF NOT EXISTS idx_edges_target ON edges(tenant_id, target_node);

CREATE TABLE IF NOT EXISTS node_states (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  node_id UUID NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
  graph_version INT,
  state TEXT NOT NULL,
  state_data JSONB NOT NULL DEFAULT '{}',
  recorded_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_node_states ON node_states(tenant_id, node_id);

-- ---------- Formulas ----------
CREATE TABLE IF NOT EXISTS formulas (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  target TEXT NOT NULL,
  expression TEXT NOT NULL,
  dependencies JSONB NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','approved','rejected','active')),
  level TEXT NOT NULL DEFAULT 'USER_DEFINED'
    CHECK (level IN ('CONFIRMED','INFERRED','USER_DEFINED','AI_SUGGESTED')),
  created_by TEXT DEFAULT 'user',
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_formulas_tenant ON formulas(tenant_id, status);

-- ---------- Versioning (immutable snapshots) ----------
CREATE TABLE IF NOT EXISTS graph_versions (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  version INT NOT NULL,
  node_count INT DEFAULT 0,
  edge_count INT DEFAULT 0,
  formula_count INT DEFAULT 0,
  source TEXT,
  snapshot JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ DEFAULT now(),
  UNIQUE(tenant_id, version)
);

-- ---------- Simulation ----------
CREATE TABLE IF NOT EXISTS scenarios (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  base_graph_version INT,
  changes JSONB NOT NULL DEFAULT '[]',
  formula_overrides JSONB NOT NULL DEFAULT '[]',
  duration_days INT DEFAULT 14,
  status TEXT DEFAULT 'draft',
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS simulation_runs (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  scenario_id UUID REFERENCES scenarios(id) ON DELETE CASCADE,
  base_graph_version INT,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','running','done','failed')),
  duration_ms INT DEFAULT 0,
  results JSONB NOT NULL DEFAULT '{}',
  error TEXT,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_runs_tenant ON simulation_runs(tenant_id, created_at DESC);

-- ---------- Audit ----------
CREATE TABLE IF NOT EXISTS audit_log (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  user_id TEXT,
  email TEXT,
  action TEXT NOT NULL,
  resource TEXT,
  before JSONB DEFAULT '{}',
  after JSONB DEFAULT '{}',
  metadata JSONB DEFAULT '{}',
  timestamp TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_audit_tenant ON audit_log(tenant_id, timestamp DESC);

CREATE TABLE IF NOT EXISTS reports (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  report JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ DEFAULT now()
);

-- Durable job records (mirror of the compat ingest_jobs collection).
CREATE TABLE IF NOT EXISTS ingest_jobs (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  kind TEXT,
  filename TEXT,
  size BIGINT,
  status TEXT,
  queue TEXT,
  progress INT DEFAULT 0,
  error TEXT,
  result JSONB,
  created_at TIMESTAMPTZ DEFAULT now(),
  updated_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_ingest_jobs_tenant ON ingest_jobs(tenant_id, created_at DESC);

-- ---------- Outbox (Neo4j mirror worker) ----------
-- Defined before the role/RLS loops: every table must exist before it is
-- handed to xray_app and covered by row-level security.
CREATE TABLE IF NOT EXISTS outbox_events (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  tenant_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  payload JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ DEFAULT now(),
  claimed_at TIMESTAMPTZ,
  done_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_outbox_claim ON outbox_events (claimed_at, done_at, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_formulas_tenant_target ON formulas (tenant_id, target)
  WHERE status = 'approved';

-- ---------- Compat store (migration window) ----------
-- Kept in sync with the application's DDL (app/core/store.py
-- _ensure_schema) so a fresh database is fully initialised by this file
-- alone; the app is still the source of truth for enabling RLS on it.
CREATE TABLE IF NOT EXISTS xray_store (
  collection TEXT NOT NULL,
  id TEXT NOT NULL,
  tenant_id TEXT NOT NULL,
  data JSONB NOT NULL,
  updated_at TIMESTAMPTZ DEFAULT now(),
  PRIMARY KEY (collection, id)
);
CREATE INDEX IF NOT EXISTS idx_xray_tenant ON xray_store (collection, tenant_id);

-- Transitional indexes while xray_store is the compat backend:
CREATE INDEX IF NOT EXISTS idx_xray_users_email ON xray_store ((lower(data->>'email')))
  WHERE collection = 'users';
CREATE INDEX IF NOT EXISTS idx_xray_api_keys_hash ON xray_store ((data->>'key_hash'))
  WHERE collection = 'api_keys';
CREATE INDEX IF NOT EXISTS idx_xray_graph_versions_ver ON xray_store (tenant_id, ((data->>'version')::int))
  WHERE collection = 'graph_versions';

-- ---------- Normalized Operational & SaaS Platform Tables ----------
CREATE TABLE IF NOT EXISTS integrations (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  provider_key TEXT NOT NULL,
  name TEXT NOT NULL,
  config JSONB NOT NULL DEFAULT '{}',
  sync_mode TEXT DEFAULT 'manual',
  enabled BOOLEAN DEFAULT TRUE,
  health TEXT DEFAULT 'configured',
  next_sync_at TIMESTAMPTZ,
  last_sync_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_integrations_tenant ON integrations(tenant_id);

CREATE TABLE IF NOT EXISTS integration_runs (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  integration_id TEXT NOT NULL,
  status TEXT NOT NULL,
  trigger TEXT,
  rows_synced INT DEFAULT 0,
  started_at TIMESTAMPTZ DEFAULT now(),
  finished_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_int_runs_tenant ON integration_runs(tenant_id, started_at DESC);

CREATE TABLE IF NOT EXISTS workflows (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  title TEXT NOT NULL,
  workflow_type TEXT DEFAULT 'custom',
  status TEXT NOT NULL DEFAULT 'draft',
  payload JSONB NOT NULL DEFAULT '{}',
  requested_by TEXT,
  execution_result JSONB,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_workflows_tenant ON workflows(tenant_id, status);

CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  title TEXT NOT NULL,
  priority TEXT DEFAULT 'medium',
  assignee TEXT,
  status TEXT NOT NULL DEFAULT 'open',
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_tasks_tenant ON tasks(tenant_id, status);

CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  user_id TEXT,
  title TEXT,
  messages JSONB NOT NULL DEFAULT '[]',
  updated_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_conversations_tenant ON conversations(tenant_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS metric_observations (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  recorded_at TIMESTAMPTZ DEFAULT now(),
  source TEXT,
  kpis JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_metric_obs_tenant ON metric_observations(tenant_id, recorded_at DESC);

CREATE TABLE IF NOT EXISTS api_keys (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  name TEXT NOT NULL,
  key_hash TEXT NOT NULL UNIQUE,
  role TEXT NOT NULL DEFAULT 'Analyst',
  revoked BOOLEAN DEFAULT FALSE,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_api_keys_tenant ON api_keys(tenant_id);

CREATE TABLE IF NOT EXISTS subscriptions (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL UNIQUE,
  plan_key TEXT NOT NULL DEFAULT 'starter',
  status TEXT NOT NULL DEFAULT 'active',
  ai_calls_month INT DEFAULT 0,
  usage_month TEXT,
  updated_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS revoked_tokens (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  exp DOUBLE PRECISION NOT NULL,
  revoked_at TIMESTAMPTZ DEFAULT now()
);

-- ---------- Semantic index (pgvector) ----------
-- Best effort: managed databases without the extension skip this block; the
-- app then uses its in-memory embedding index (app/services/search.py).
DO $$
BEGIN
  CREATE EXTENSION IF NOT EXISTS vector;
  CREATE TABLE IF NOT EXISTS node_embeddings (
    tenant_id TEXT NOT NULL,
    node_id UUID NOT NULL,
    content_hash TEXT NOT NULL,
    embedding vector(256) NOT NULL,
    PRIMARY KEY (tenant_id, node_id)
  );
  BEGIN
    CREATE INDEX IF NOT EXISTS idx_node_embeddings_ivfflat
      ON node_embeddings USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);
  EXCEPTION WHEN OTHERS THEN
    RAISE NOTICE 'ivfflat index skipped (pgvector too old?): %', SQLERRM;
  END;
EXCEPTION WHEN OTHERS THEN
  RAISE NOTICE 'pgvector unavailable, semantic search falls back to in-memory index';
END $$;

-- ---------- Application role ----------
-- The POSTGRES_USER is a SUPERUSER, and superusers bypass RLS even with
-- FORCE. The API therefore connects as a dedicated non-superuser role so
-- Row Level Security is genuinely enforced, not merely declared.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xray_app') THEN
    CREATE ROLE xray_app LOGIN PASSWORD 'xrayapp'
      NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
  END IF;
END $$;

GRANT CONNECT ON DATABASE xray TO xray_app;
GRANT USAGE ON SCHEMA public TO xray_app;
-- Security invariant: tables remain owned by the bootstrap admin role (`xray`), NOT `xray_app`,
-- so the runtime app role (`xray_app` with NOBYPASSRLS) can NEVER disable or alter RLS policies!
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO xray_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO xray_app;

-- ---------- Row Level Security ----------
-- The API already filters on tenant_id from the JWT (app/core/tenant.py).
-- RLS is defence in depth: the app sets app.tenant_id per transaction so a
-- missed filter cannot leak another tenant's graph.
DO $$
DECLARE t TEXT;
BEGIN
  FOREACH t IN ARRAY ARRAY['nodes','edges','formulas','data_sources','graph_versions',
                           'scenarios','simulation_runs','audit_log','reports',
                           'node_states','users','ingest_jobs','outbox_events','xray_store',
                           'integrations','integration_runs','workflows','tasks',
                           'conversations','metric_observations','api_keys',
                           'subscriptions','revoked_tokens']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I '
      'USING (current_setting(''app.tenant_id'', true) = ''all'' '
      'OR (NULLIF(current_setting(''app.tenant_id'', true), '''') IS NOT NULL '
      'AND tenant_id::text = current_setting(''app.tenant_id'', true)))', t);
  END LOOP;
END $$;