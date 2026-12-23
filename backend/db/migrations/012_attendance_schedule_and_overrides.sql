-- 012: configured working hours (default 10:00-18:00), admin break notifications, per-user schedule overrides.
ALTER TABLE attendance_policies ADD COLUMN IF NOT EXISTS work_start_time time NOT NULL DEFAULT '10:00:00';
ALTER TABLE attendance_policies ADD COLUMN IF NOT EXISTS work_end_time time NOT NULL DEFAULT '18:00:00';
ALTER TABLE attendance_policies ADD COLUMN IF NOT EXISTS notify_admin_on_break boolean NOT NULL DEFAULT true;

CREATE TABLE IF NOT EXISTS user_attendance_schedules (
  user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  work_start_time time NOT NULL DEFAULT '10:00:00',
  work_end_time time NOT NULL DEFAULT '18:00:00',
  target_seconds integer NOT NULL DEFAULT 21600 CHECK (target_seconds BETWEEN 1800 AND 57600),
  workdays smallint[] NOT NULL DEFAULT '{1,2,3,4,5}',
  updated_by uuid REFERENCES users(id),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK (work_end_time > work_start_time)
);
CREATE INDEX IF NOT EXISTS user_attendance_schedules_org_ix ON user_attendance_schedules (org_id);
