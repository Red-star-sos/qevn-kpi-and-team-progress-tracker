-- Migration 009: Real cryptographic OTP verification for GitHub signup/login, Google email OTP, and session memory.
-- Idempotent: safe to re-run via python -m app.migrate.

CREATE TABLE IF NOT EXISTS auth_otp_codes (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid REFERENCES organizations ON DELETE CASCADE,
  email text NOT NULL,
  github_username text,
  purpose text NOT NULL CHECK (purpose IN ('github_signup','github_login','google_login','email_otp')),
  code_hash text NOT NULL,
  salt text NOT NULL,
  attempts int NOT NULL DEFAULT 0,
  max_attempts int NOT NULL DEFAULT 5,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  expires_at timestamptz NOT NULL,
  consumed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS auth_otp_codes_lookup_ix
  ON auth_otp_codes (lower(email), purpose, created_at DESC);
