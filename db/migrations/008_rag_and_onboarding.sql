-- Migration 008: Profile onboarding, pgvector (optional), and hybrid RAG knowledge store.
-- Idempotent — safe to re-run. Applied inside a transaction by app/migrate.py.

-- ───────── Profile onboarding columns ─────────
ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_completed BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS bio TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS skills TEXT[] DEFAULT '{}';
ALTER TABLE users ADD COLUMN IF NOT EXISTS profile_completed_at TIMESTAMPTZ;

-- Mark existing seeded users (non-Google, non-empty role_title) as onboarding complete so they don't hit the wizard.
UPDATE users
   SET onboarding_completed = TRUE,
       profile_completed_at = COALESCE(profile_completed_at, created_at)
 WHERE auth_provider IN ('local','email','scrypt')
   AND role_title IS NOT NULL
   AND role_title <> ''
   AND role_title <> 'Team Member'
   AND onboarding_completed = FALSE;

-- Google OAuth users whose name == email haven't set up their profile yet — leave onboarding_completed=FALSE.

-- ───────── pgvector extension (optional — only if the DB image ships it) ─────────
DO $$
BEGIN
  CREATE EXTENSION IF NOT EXISTS vector;
EXCEPTION
  WHEN undefined_file THEN
    RAISE NOTICE 'pgvector extension not installed in this DB image; knowledge_chunks will use tsvector-only search.';
END;
$$;

-- ───────── knowledge_chunks: hybrid RAG store (tsvector always; embedding column only if pgvector loaded) ─────────
CREATE TABLE IF NOT EXISTS knowledge_chunks (
  id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id          uuid        NOT NULL REFERENCES organizations ON DELETE CASCADE,
  source_type     text        NOT NULL CHECK (source_type IN (
                                'task','task_comment','eod_update','collab_message','collab_idea',
                                'milestone','kpi_assignment','manager_note','policy_doc','git_activity')),
  source_id       uuid,
  owner_user_id   uuid        REFERENCES users ON DELETE SET NULL,
  team_id         uuid        REFERENCES teams ON DELETE SET NULL,
  visibility      text        NOT NULL DEFAULT 'self'
                              CHECK (visibility IN ('self','team','manager','org_wide')),
  title           text        NOT NULL DEFAULT '',
  content         text        NOT NULL,
  metadata        jsonb       NOT NULL DEFAULT '{}',
  tsv             tsvector    GENERATED ALWAYS AS (
                                to_tsvector('english', coalesce(title,'') || ' ' || coalesce(content,''))
                              ) STORED,
  indexed_at      timestamptz NOT NULL DEFAULT now(),
  created_at      timestamptz NOT NULL DEFAULT now()
);

-- Add embedding column if pgvector is available (may already exist if re-running after first successful vector install)
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
    ALTER TABLE knowledge_chunks ADD COLUMN IF NOT EXISTS embedding vector(384);
  END IF;
END;
$$;

CREATE INDEX IF NOT EXISTS knowledge_chunks_org_ix   ON knowledge_chunks (org_id, source_type, created_at DESC);
CREATE INDEX IF NOT EXISTS knowledge_chunks_owner_ix  ON knowledge_chunks (owner_user_id);
CREATE INDEX IF NOT EXISTS knowledge_chunks_tsv_ix    ON knowledge_chunks USING GIN (tsv);
-- HNSW index created separately only when pgvector is loaded
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')
     AND EXISTS (SELECT 1 FROM information_schema.columns
                  WHERE table_name = 'knowledge_chunks' AND column_name = 'embedding') THEN
    EXECUTE 'CREATE INDEX IF NOT EXISTS knowledge_chunks_hnsw_ix ON knowledge_chunks USING hnsw (embedding vector_cosine_ops) WITH (m=16, ef_construction=64)';
  END IF;
END;
$$;

-- ───────── RAG worker tracking ─────────
CREATE TABLE IF NOT EXISTS rag_index_jobs (
  id         uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id     uuid        NOT NULL REFERENCES organizations ON DELETE CASCADE,
  status     text        NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','running','done','failed')),
  chunks_upserted int   NOT NULL DEFAULT 0,
  error      text,
  started_at timestamptz,
  finished_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
