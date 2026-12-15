-- Migration 007: SaaS foundation — email tokens/verification, workspace invites, assistant threads,
-- plans/subscriptions/usage, encrypted GitHub OAuth tokens, task<->git links, workspace settings.
-- Idempotent: safe to re-run. Applied inside a transaction by app/migrate.py (no explicit BEGIN here).

-- ───────── Identity: email verification + password reset tokens (SHA-256 hashed, single use, expiring) ─────────
ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified_at timestamptz;

CREATE TABLE IF NOT EXISTS email_tokens (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  org_id uuid NOT NULL REFERENCES organizations,
  purpose text NOT NULL CHECK (purpose IN ('verify_email','reset_password')),
  token_hash text NOT NULL UNIQUE,
  expires_at timestamptz NOT NULL,
  used_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS email_tokens_user_ix ON email_tokens (user_id, purpose, created_at DESC);

-- ───────── Workspace invitations ─────────
CREATE TABLE IF NOT EXISTS org_invites (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations,
  email text NOT NULL,
  role_id uuid REFERENCES roles,
  department_id uuid REFERENCES departments,
  team_id uuid REFERENCES teams,
  employment_type text NOT NULL DEFAULT 'employee' CHECK (employment_type IN ('intern','employee')),
  role_title text,
  invited_by uuid NOT NULL REFERENCES users,
  token_hash text NOT NULL UNIQUE,
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted','revoked','expired')),
  expires_at timestamptz NOT NULL,
  accepted_at timestamptz,
  accepted_user_id uuid REFERENCES users,
  created_at timestamptz NOT NULL DEFAULT now());
CREATE UNIQUE INDEX IF NOT EXISTS org_invites_pending_uq ON org_invites (org_id, lower(email)) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS org_invites_org_ix ON org_invites (org_id, status, created_at DESC);

-- ───────── QEVN Assistant conversation threads ─────────
CREATE TABLE IF NOT EXISTS assistant_messages (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations,
  user_id uuid NOT NULL REFERENCES users,
  project_id uuid REFERENCES collab_projects ON DELETE SET NULL,
  role text NOT NULL CHECK (role IN ('user','assistant')),
  body text NOT NULL,
  intent text,
  cards jsonb NOT NULL DEFAULT '[]'::jsonb,
  suggestions jsonb NOT NULL DEFAULT '[]'::jsonb,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE INDEX IF NOT EXISTS assistant_messages_thread_ix ON assistant_messages (user_id, project_id, created_at DESC);

-- ───────── Billing: plans, subscriptions, usage, Stripe event idempotency ─────────
CREATE TABLE IF NOT EXISTS plans (
  key text PRIMARY KEY,
  name text NOT NULL,
  price_cents int NOT NULL DEFAULT 0,
  currency text NOT NULL DEFAULT 'usd',
  stripe_price_id text,
  max_active_seats int NOT NULL,
  max_github_repos int NOT NULL,
  max_storage_mb int NOT NULL,
  sync_interval_seconds int NOT NULL,
  advanced_exports_enabled boolean NOT NULL DEFAULT false,
  custom_roles_enabled boolean NOT NULL DEFAULT false,
  sort_order int NOT NULL DEFAULT 0);

INSERT INTO plans(key,name,price_cents,max_active_seats,max_github_repos,max_storage_mb,sync_interval_seconds,advanced_exports_enabled,custom_roles_enabled,sort_order) VALUES
  ('starter','Starter',0,10,2,1024,900,false,false,1),
  ('growth','Growth',4900,50,10,20480,300,true,true,2),
  ('enterprise','Enterprise',19900,10000,1000,1048576,60,true,true,3)
ON CONFLICT (key) DO NOTHING;

CREATE TABLE IF NOT EXISTS org_subscriptions (
  org_id uuid PRIMARY KEY REFERENCES organizations,
  plan_key text NOT NULL REFERENCES plans,
  status text NOT NULL DEFAULT 'trialing' CHECK (status IN ('trialing','active','past_due','canceled','sandbox')),
  stripe_customer_id text,
  stripe_subscription_id text,
  current_period_end timestamptz,
  trial_ends_at timestamptz,
  updated_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS usage_events (
  id bigserial PRIMARY KEY,
  org_id uuid NOT NULL REFERENCES organizations,
  kind text NOT NULL,
  quantity bigint NOT NULL DEFAULT 1,
  meta jsonb NOT NULL DEFAULT '{}'::jsonb,
  occurred_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS usage_events_org_ix ON usage_events (org_id, kind, occurred_at DESC);

CREATE TABLE IF NOT EXISTS stripe_events (
  stripe_event_id text PRIMARY KEY,
  event_type text NOT NULL,
  org_id uuid REFERENCES organizations,
  processed_at timestamptz NOT NULL DEFAULT now());

-- Existing workspaces keep working: grandfather them on Growth (trialing) so no live tenant is suddenly over quota.
INSERT INTO org_subscriptions(org_id, plan_key, status, trial_ends_at)
  SELECT o.id, 'growth', 'trialing', now() + interval '30 days' FROM organizations o
  ON CONFLICT (org_id) DO NOTHING;

-- ───────── Workspace settings / onboarding ─────────
ALTER TABLE organizations
  ADD COLUMN IF NOT EXISTS logo_url text,
  ADD COLUMN IF NOT EXISTS brand_color text,
  ADD COLUMN IF NOT EXISTS retention_days int NOT NULL DEFAULT 365,
  ADD COLUMN IF NOT EXISTS onboarding_dismissed_at timestamptz;

-- ───────── GitHub OAuth (Fernet-encrypted tokens; never returned by any API) ─────────
CREATE TABLE IF NOT EXISTS github_oauth_tokens (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations,
  user_id uuid REFERENCES users ON DELETE CASCADE,
  scope_kind text NOT NULL DEFAULT 'user' CHECK (scope_kind IN ('user','org')),
  github_login text,
  github_user_id text,
  token_ciphertext text NOT NULL,
  token_scopes text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now());
CREATE UNIQUE INDEX IF NOT EXISTS github_oauth_user_uq ON github_oauth_tokens (org_id, user_id) WHERE scope_kind = 'user';
CREATE UNIQUE INDEX IF NOT EXISTS github_oauth_org_uq ON github_oauth_tokens (org_id) WHERE scope_kind = 'org';

CREATE TABLE IF NOT EXISTS github_oauth_states (
  state text PRIMARY KEY,
  org_id uuid NOT NULL REFERENCES organizations,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  scope_kind text NOT NULL DEFAULT 'user',
  expires_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now());

ALTER TABLE collab_projects
  ADD COLUMN IF NOT EXISTS github_webhook_id bigint,
  ADD COLUMN IF NOT EXISTS github_private boolean NOT NULL DEFAULT false;

-- ───────── Commit / PR → task evidence links ─────────
CREATE TABLE IF NOT EXISTS task_git_links (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations,
  task_id uuid NOT NULL REFERENCES tasks ON DELETE CASCADE,
  project_id uuid NOT NULL REFERENCES collab_projects ON DELETE CASCADE,
  event_type text NOT NULL CHECK (event_type IN ('commit','pull_request')),
  external_id text NOT NULL,
  sha text,
  title text NOT NULL,
  html_url text,
  author_login text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (task_id, project_id, event_type, external_id));
CREATE INDEX IF NOT EXISTS task_git_links_task_ix ON task_git_links (task_id, created_at DESC);

-- ───────── Attendance corrections: self-service listing index ─────────
CREATE INDEX IF NOT EXISTS attendance_corrections_user_ix ON attendance_corrections (user_id, requested_at DESC);

-- ───────── Export queue / storage accounting indexes ─────────
CREATE INDEX IF NOT EXISTS export_jobs_status_ix ON export_jobs (status, created_at);
CREATE INDEX IF NOT EXISTS collab_files_org_ix ON collab_files (org_id);
