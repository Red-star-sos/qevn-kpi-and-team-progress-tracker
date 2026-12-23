-- 013: CSV/PDF report uploads (staged rows + analytics) and tenant-scoped export jobs.
CREATE TABLE IF NOT EXISTS report_uploads (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  uploaded_by uuid NOT NULL REFERENCES users(id),
  filename text NOT NULL,
  file_type text NOT NULL CHECK (file_type IN ('csv','pdf')),
  mime_type text NOT NULL,
  size_bytes bigint NOT NULL,
  storage_key text NOT NULL,
  sha256 text NOT NULL,
  status text NOT NULL CHECK (status IN ('previewed','processing','completed','failed')),
  schema_summary jsonb NOT NULL DEFAULT '{}',
  validation_errors jsonb NOT NULL DEFAULT '[]',
  duplicate_rows integer NOT NULL DEFAULT 0,
  row_count integer NOT NULL DEFAULT 0,
  extracted_text text,
  analytics_summary jsonb NOT NULL DEFAULT '{}',
  ocr_used boolean NOT NULL DEFAULT false,
  error_message text,
  created_at timestamptz NOT NULL DEFAULT now(),
  confirmed_at timestamptz
);
CREATE INDEX IF NOT EXISTS report_uploads_org_idx ON report_uploads (org_id, created_at DESC);
CREATE TABLE IF NOT EXISTS report_upload_rows (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  upload_id uuid NOT NULL REFERENCES report_uploads(id) ON DELETE CASCADE,
  org_id uuid NOT NULL,
  row_index integer NOT NULL,
  row_hash text NOT NULL,
  data jsonb NOT NULL,
  is_duplicate boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS report_upload_rows_idx ON report_upload_rows (upload_id, row_index);
CREATE INDEX IF NOT EXISTS report_upload_rows_hash_idx ON report_upload_rows (upload_id, row_hash);
CREATE INDEX IF NOT EXISTS report_upload_rows_org_idx ON report_upload_rows (org_id, created_at DESC);
CREATE INDEX IF NOT EXISTS report_upload_rows_orghash_idx ON report_upload_rows (org_id, row_hash);
ALTER TABLE export_jobs ADD COLUMN IF NOT EXISTS org_id uuid REFERENCES organizations(id) ON DELETE CASCADE;
UPDATE export_jobs j SET org_id = u.org_id FROM users u WHERE u.id = j.requested_by AND j.org_id IS NULL;
CREATE INDEX IF NOT EXISTS export_jobs_org_idx ON export_jobs (org_id, created_at DESC);
