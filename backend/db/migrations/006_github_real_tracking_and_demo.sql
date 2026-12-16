-- Migration 006: Detailed GitHub file/diff tracking, webhook secret per project repo, and author email matching
BEGIN;

ALTER TABLE collab_projects
  ADD COLUMN IF NOT EXISTS webhook_secret text;

ALTER TABLE project_git_activities
  ADD COLUMN IF NOT EXISTS author_email text,
  ADD COLUMN IF NOT EXISTS files_changed int NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS changed_files jsonb NOT NULL DEFAULT '[]'::jsonb;

CREATE INDEX IF NOT EXISTS pga_user_time_ix
  ON project_git_activities (user_id, occurred_at DESC);

COMMIT;
