-- Migration 003: Password Login, Self-Service Signup, and Google OAuth Profile Columns
ALTER TABLE users
  ADD COLUMN IF NOT EXISTS password_hash text,
  ADD COLUMN IF NOT EXISTS auth_provider text NOT NULL DEFAULT 'local',
  ADD COLUMN IF NOT EXISTS google_sub text,
  ADD COLUMN IF NOT EXISTS avatar_url text,
  ADD COLUMN IF NOT EXISTS last_login_at timestamptz;

CREATE UNIQUE INDEX IF NOT EXISTS users_google_sub_uq
  ON users (google_sub) WHERE google_sub IS NOT NULL;
