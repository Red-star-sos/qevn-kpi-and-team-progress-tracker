-- QEVN Migration 001: additive tables, columns, and indexes for complete P0/P1 workflows.
-- Safe and idempotent on existing PostgreSQL 16 volumes.

ALTER TABLE users
  ADD COLUMN IF NOT EXISTS preferences jsonb NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE tasks
  ADD COLUMN IF NOT EXISTS parent_task_id uuid REFERENCES tasks,
  ADD COLUMN IF NOT EXISTS recurrence jsonb,
  ADD COLUMN IF NOT EXISTS rating_required boolean NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS check_ins (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations,
  subject_user_id uuid NOT NULL REFERENCES users,
  manager_id uuid NOT NULL REFERENCES users,
  cadence text NOT NULL DEFAULT 'weekly' CHECK (cadence IN ('daily','weekly','monthly','adhoc')),
  scheduled_for date NOT NULL,
  notes text NOT NULL,
  action_items jsonb NOT NULL DEFAULT '[]'::jsonb,
  visibility text NOT NULL DEFAULT 'shared' CHECK (visibility IN ('shared','private')),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS saved_views (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES users,
  kind text NOT NULL CHECK (kind IN ('tasks','reports')),
  name text NOT NULL,
  filters jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS tasks_org_status_due_ix ON tasks (org_id, status, due_at) WHERE archived_at IS NULL;
CREATE INDEX IF NOT EXISTS tasks_parent_ix ON tasks (parent_task_id) WHERE parent_task_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS audit_org_occurred_ix ON audit_logs (org_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS notifications_rec_created_ix ON notifications (recipient_id, created_at DESC);
CREATE INDEX IF NOT EXISTS check_ins_subject_ix ON check_ins (org_id, subject_user_id, scheduled_for DESC);
CREATE INDEX IF NOT EXISTS saved_views_user_ix ON saved_views (user_id, kind);
