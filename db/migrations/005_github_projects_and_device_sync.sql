-- Migration 005: GitHub user profile linking, public GitHub repository tracking on projects, process status (working/stopped), and git activity analytics.

ALTER TABLE users
  ADD COLUMN IF NOT EXISTS github_username text,
  ADD COLUMN IF NOT EXISTS github_avatar_url text,
  ADD COLUMN IF NOT EXISTS github_profile_url text,
  ADD COLUMN IF NOT EXISTS github_connected_at timestamptz;

ALTER TABLE collab_projects
  ADD COLUMN IF NOT EXISTS github_repo_url text,
  ADD COLUMN IF NOT EXISTS github_owner text,
  ADD COLUMN IF NOT EXISTS github_repo text,
  ADD COLUMN IF NOT EXISTS process_status text NOT NULL DEFAULT 'working',
  ADD COLUMN IF NOT EXISTS last_synced_at timestamptz,
  ADD COLUMN IF NOT EXISTS github_meta jsonb NOT NULL DEFAULT '{}'::jsonb;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'collab_projects_process_status_check'
  ) THEN
    ALTER TABLE collab_projects
      ADD CONSTRAINT collab_projects_process_status_check
      CHECK (process_status IN ('working','paused','stopped'));
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS project_git_activities (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES collab_projects ON DELETE CASCADE,
  org_id uuid NOT NULL REFERENCES organizations,
  event_type text NOT NULL CHECK (event_type IN ('commit','push','pull_request')),
  external_id text NOT NULL,
  sha text,
  title text NOT NULL,
  author_login text,
  author_name text,
  user_id uuid REFERENCES users,
  branch text,
  html_url text,
  state text,
  commits_count int NOT NULL DEFAULT 1,
  additions int NOT NULL DEFAULT 0,
  deletions int NOT NULL DEFAULT 0,
  occurred_at timestamptz NOT NULL DEFAULT now(),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (project_id, event_type, external_id)
);

CREATE INDEX IF NOT EXISTS pga_proj_time_ix ON project_git_activities (project_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS pga_org_time_ix ON project_git_activities (org_id, occurred_at DESC);
