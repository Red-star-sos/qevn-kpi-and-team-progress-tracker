-- Migration 004: Break reason tracking, auto-start default alignment, and Team Collaboration workspace (chat, milestones, files, ideas, linked tasks).

ALTER TABLE attendance_segments
  ADD COLUMN IF NOT EXISTS start_reason text;

UPDATE attendance_policies
   SET auto_start = true
 WHERE group_key = 'default' AND auto_start = false;

-- ───────── Team Collaboration Hub ─────────
CREATE TABLE IF NOT EXISTS collab_projects (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations,
  name text NOT NULL,
  description text,
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('planning','active','at_risk','completed','archived')),
  progress_pct int NOT NULL DEFAULT 0 CHECK (progress_pct BETWEEN 0 AND 100),
  cycle_id uuid REFERENCES goal_cycles,
  team_id uuid REFERENCES teams,
  lead_id uuid REFERENCES users,
  due_date date,
  created_by uuid NOT NULL REFERENCES users,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS collab_projects_org_ix ON collab_projects (org_id, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS collab_milestones (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES collab_projects ON DELETE CASCADE,
  org_id uuid NOT NULL REFERENCES organizations,
  title text NOT NULL,
  description text,
  phase text NOT NULL DEFAULT 'plan' CHECK (phase IN ('plan','build','review','launch')),
  status text NOT NULL DEFAULT 'todo' CHECK (status IN ('todo','in_progress','done','blocked')),
  owner_id uuid REFERENCES users,
  due_date date,
  position int NOT NULL DEFAULT 0,
  created_by uuid NOT NULL REFERENCES users,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS collab_milestones_proj_ix ON collab_milestones (project_id, position, created_at);

CREATE TABLE IF NOT EXISTS collab_project_tasks (
  project_id uuid NOT NULL REFERENCES collab_projects ON DELETE CASCADE,
  task_id uuid NOT NULL REFERENCES tasks ON DELETE CASCADE,
  added_by uuid REFERENCES users,
  added_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (project_id, task_id)
);

CREATE TABLE IF NOT EXISTS collab_files (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES collab_projects ON DELETE CASCADE,
  org_id uuid NOT NULL REFERENCES organizations,
  uploader_id uuid NOT NULL REFERENCES users,
  filename text NOT NULL,
  content_type text NOT NULL,
  size_bytes bigint NOT NULL DEFAULT 0,
  storage_key text NOT NULL,
  note text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS collab_files_proj_ix ON collab_files (project_id, created_at DESC);

CREATE TABLE IF NOT EXISTS collab_messages (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES collab_projects ON DELETE CASCADE,
  org_id uuid NOT NULL REFERENCES organizations,
  author_id uuid NOT NULL REFERENCES users,
  channel text NOT NULL DEFAULT 'general' CHECK (channel IN ('general','planning','decisions','files')),
  body text NOT NULL,
  attachments jsonb NOT NULL DEFAULT '[]'::jsonb,
  is_pinned boolean NOT NULL DEFAULT false,
  reply_to_id uuid REFERENCES collab_messages,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS collab_messages_proj_ix ON collab_messages (project_id, created_at ASC);

CREATE TABLE IF NOT EXISTS collab_ideas (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES collab_projects ON DELETE CASCADE,
  org_id uuid NOT NULL REFERENCES organizations,
  author_id uuid NOT NULL REFERENCES users,
  title text NOT NULL,
  description text,
  category text NOT NULL DEFAULT 'feature' CHECK (category IN ('feature','workflow','design','optimization')),
  status text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','discussing','approved','in_build','parked')),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS collab_ideas_proj_ix ON collab_ideas (project_id, created_at DESC);

CREATE TABLE IF NOT EXISTS collab_idea_votes (
  idea_id uuid NOT NULL REFERENCES collab_ideas ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (idea_id, user_id)
);
