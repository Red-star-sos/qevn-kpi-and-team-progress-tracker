-- QEVN KPI & KRA Platform :: PostgreSQL schema (core). All timestamps timestamptz (UTC), durations integer seconds.
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION '% on % is not allowed (append-only)', TG_OP, TG_TABLE_NAME USING ERRCODE='integrity_constraint_violation'; END $$ LANGUAGE plpgsql;

-- ───────── Organization & people (ORG-01..05) ─────────
CREATE TABLE organizations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name text NOT NULL,
  timezone text NOT NULL DEFAULT 'UTC', status text NOT NULL DEFAULT 'active',
  created_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE departments (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), org_id uuid NOT NULL REFERENCES organizations,
  parent_id uuid REFERENCES departments, name text NOT NULL, manager_id uuid,
  status text NOT NULL DEFAULT 'active', created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (org_id, name));

CREATE TABLE teams (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), org_id uuid NOT NULL REFERENCES organizations,
  department_id uuid NOT NULL REFERENCES departments, name text NOT NULL, manager_id uuid,
  status text NOT NULL DEFAULT 'active', created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (department_id, name));

CREATE TABLE users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), org_id uuid NOT NULL REFERENCES organizations,
  auth_subject text NOT NULL UNIQUE,                       -- JWT `sub`
  email text NOT NULL, name text NOT NULL, employee_code text,
  employment_type text NOT NULL CHECK (employment_type IN ('intern','employee','contractor','consultant','other')), -- profile attr, NOT a permission
  role_title text, department_id uuid REFERENCES departments, team_id uuid REFERENCES teams,
  manager_id uuid REFERENCES users, timezone text NOT NULL DEFAULT 'UTC', attendance_group_key text NOT NULL DEFAULT 'default',
  password_hash text, auth_provider text NOT NULL DEFAULT 'local', google_sub text, avatar_url text, last_login_at timestamptz,
  github_username text, github_avatar_url text, github_profile_url text, github_connected_at timestamptz,
  onboarding_completed boolean not null default false, bio text, skills text[] default '{}', profile_completed_at timestamptz,
  status text NOT NULL DEFAULT 'invited' CHECK (status IN ('invited','active','deactivated','archived')),
  start_date date, end_date date, preferences jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now(), archived_at timestamptz,
  CHECK (manager_id IS NULL OR manager_id <> id));
CREATE UNIQUE INDEX users_org_email_uq ON users (org_id, lower(email));
CREATE UNIQUE INDEX users_google_sub_uq ON users (google_sub) WHERE google_sub IS NOT NULL;
CREATE UNIQUE INDEX users_org_empcode_uq ON users (org_id, employee_code) WHERE employee_code IS NOT NULL;
CREATE INDEX users_manager_ix ON users (manager_id); CREATE INDEX users_team_ix ON users (team_id); CREATE INDEX users_dept_ix ON users (department_id);
ALTER TABLE departments ADD FOREIGN KEY (manager_id) REFERENCES users;
ALTER TABLE teams ADD FOREIGN KEY (manager_id) REFERENCES users;

CREATE TABLE user_reviewers (               -- ORG-04 secondary reviewers / project leads
  user_id uuid NOT NULL REFERENCES users, reviewer_id uuid NOT NULL REFERENCES users,
  kind text NOT NULL CHECK (kind IN ('secondary_reviewer','project_lead')), PRIMARY KEY (user_id, reviewer_id, kind));

-- ───────── Calendar / leave (ORG-05, ATT-12) ─────────
CREATE TABLE calendar_days (
  org_id uuid NOT NULL REFERENCES organizations, day date NOT NULL,
  kind text NOT NULL CHECK (kind IN ('holiday','weekly_off','half_day','working_override')),
  expected_fraction numeric(3,2) NOT NULL DEFAULT 0 CHECK (expected_fraction BETWEEN 0 AND 1),
  PRIMARY KEY (org_id, day));
CREATE TABLE leave_intervals (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), user_id uuid NOT NULL REFERENCES users,
  start_day date NOT NULL, end_day date NOT NULL, half_day boolean NOT NULL DEFAULT false,
  status text NOT NULL CHECK (status IN ('pending','approved','rejected','cancelled')), approved_by uuid REFERENCES users,
  CHECK (end_day >= start_day));

-- ───────── Custom RBAC (RBAC-01..08) ─────────
CREATE TABLE roles (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), org_id uuid NOT NULL REFERENCES organizations,
  key text NOT NULL, version int NOT NULL DEFAULT 1, name text NOT NULL, description text,
  is_system boolean NOT NULL DEFAULT false, is_super_admin boolean NOT NULL DEFAULT false,
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive')),
  created_at timestamptz NOT NULL DEFAULT now(), UNIQUE (org_id, key, version));
CREATE TABLE role_permissions (
  role_id uuid NOT NULL REFERENCES roles,
  module text NOT NULL,
  action text NOT NULL CHECK (action IN ('view','create','edit','delete','assign','approve','export')),
  scope text NOT NULL CHECK (scope IN ('org_wide','department','team','direct_reports','assigned','self')),
  PRIMARY KEY (role_id, module, action, scope));
CREATE TABLE user_roles (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), user_id uuid NOT NULL REFERENCES users, role_id uuid NOT NULL REFERENCES roles,
  effective_from timestamptz NOT NULL DEFAULT now(), effective_to timestamptz,
  assigned_by uuid REFERENCES users, revoked_at timestamptz, revoked_by uuid REFERENCES users);
CREATE UNIQUE INDEX user_roles_active_uq ON user_roles (user_id, role_id) WHERE revoked_at IS NULL;

CREATE OR REPLACE FUNCTION assert_super_admin_exists(p_org uuid) RETURNS void AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext('super_admin:' || p_org::text));   -- serialises concurrent removals (RBAC-07)
  IF NOT EXISTS (SELECT 1 FROM user_roles ur JOIN roles r ON r.id = ur.role_id JOIN users u ON u.id = ur.user_id
      WHERE r.org_id = p_org AND r.is_super_admin AND r.status='active' AND u.status='active'
        AND ur.revoked_at IS NULL AND (ur.effective_to IS NULL OR ur.effective_to > now()))
  THEN RAISE EXCEPTION 'LAST_SUPER_ADMIN: organization must keep one active Super Admin' USING ERRCODE='check_violation'; END IF;
END $$ LANGUAGE plpgsql;
CREATE OR REPLACE FUNCTION trg_super_admin_ur() RETURNS trigger AS $$
BEGIN PERFORM assert_super_admin_exists((SELECT org_id FROM roles WHERE id = OLD.role_id)); RETURN NULL; END $$ LANGUAGE plpgsql;
CREATE TRIGGER ur_guard AFTER UPDATE OR DELETE ON user_roles FOR EACH ROW EXECUTE FUNCTION trg_super_admin_ur();
CREATE OR REPLACE FUNCTION trg_super_admin_user() RETURNS trigger AS $$
BEGIN IF OLD.status='active' AND NEW.status<>'active' THEN PERFORM assert_super_admin_exists(OLD.org_id); END IF; RETURN NULL; END $$ LANGUAGE plpgsql;
CREATE TRIGGER user_guard AFTER UPDATE OF status ON users FOR EACH ROW EXECUTE FUNCTION trg_super_admin_user();
CREATE OR REPLACE FUNCTION trg_super_admin_role() RETURNS trigger AS $$
BEGIN IF OLD.is_super_admin AND (NEW.status<>'active' OR NOT NEW.is_super_admin) THEN PERFORM assert_super_admin_exists(OLD.org_id); END IF; RETURN NULL; END $$ LANGUAGE plpgsql;
CREATE TRIGGER role_guard AFTER UPDATE ON roles FOR EACH ROW EXECUTE FUNCTION trg_super_admin_role();

-- ───────── Role templates, KRAs, KPIs (ROLE-01..07) ─────────
CREATE TABLE role_templates (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), org_id uuid NOT NULL REFERENCES organizations,
  key text NOT NULL, name text NOT NULL, status text NOT NULL DEFAULT 'active', UNIQUE (org_id, key));
CREATE TABLE role_template_versions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), template_id uuid NOT NULL REFERENCES role_templates,
  version int NOT NULL, purpose text, responsibilities jsonb NOT NULL DEFAULT '[]', competencies jsonb NOT NULL DEFAULT '[]',
  weighting_mode text NOT NULL DEFAULT 'sum_100' CHECK (weighting_mode IN ('sum_100','custom')),
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','superseded')),
  effective_from date, published_by uuid REFERENCES users, published_at timestamptz,
  created_by uuid REFERENCES users, UNIQUE (template_id, version));
CREATE TABLE kras (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), template_version_id uuid NOT NULL REFERENCES role_template_versions,
  name text NOT NULL, description text, weight numeric(7,4) NOT NULL CHECK (weight >= 0), position int NOT NULL DEFAULT 0);
CREATE TABLE kpis (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), kra_id uuid NOT NULL REFERENCES kras, name text NOT NULL, description text,
  metric_type text NOT NULL CHECK (metric_type IN ('number','percentage','currency','duration','rating','boolean','custom')),
  direction text NOT NULL CHECK (direction IN ('higher_is_better','lower_is_better','within_range','binary_milestone','percentage_ratio')),
  unit text, target numeric(18,4) CHECK (target IS NULL OR target >= 0), baseline numeric(18,4), threshold_min numeric(18,4), stretch numeric(18,4),
  range_low numeric(18,4), range_high numeric(18,4), range_tolerance numeric(18,4),
  cadence text NOT NULL CHECK (cadence IN ('daily','weekly','monthly','quarterly','custom')),
  aggregation text NOT NULL CHECK (aggregation IN ('sum','average','latest','count','ratio')),
  weight numeric(7,4) NOT NULL CHECK (weight >= 0), cap_pct numeric(7,2) NOT NULL DEFAULT 120 CHECK (cap_pct >= 0),
  zero_if_missing boolean NOT NULL DEFAULT false,
  phasing_curve text NOT NULL DEFAULT 'linear' CHECK (phasing_curve IN ('linear','back_loaded','front_loaded')),
  evidence_rule jsonb NOT NULL DEFAULT '{"required":false}', owner_id uuid REFERENCES users);
CREATE TABLE task_templates (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), template_version_id uuid NOT NULL REFERENCES role_template_versions,
  kra_id uuid REFERENCES kras, kpi_id uuid REFERENCES kpis, title text NOT NULL, description text, recurrence jsonb);
-- Published versions are immutable (AC-15): edits must create a new version.
CREATE OR REPLACE FUNCTION forbid_if_published() RETURNS trigger AS $$
DECLARE v uuid; st text;
BEGIN
  IF TG_TABLE_NAME = 'kpis' THEN SELECT template_version_id INTO v FROM kras WHERE id = COALESCE(NEW.kra_id, OLD.kra_id);
  ELSE v := COALESCE(NEW.template_version_id, OLD.template_version_id); END IF;
  SELECT status INTO st FROM role_template_versions WHERE id = v;
  IF st <> 'draft' THEN RAISE EXCEPTION 'Template version % is % and immutable', v, st USING ERRCODE='integrity_constraint_violation'; END IF;
  RETURN COALESCE(NEW, OLD); END $$ LANGUAGE plpgsql;
CREATE TRIGGER kras_immutable BEFORE INSERT OR UPDATE OR DELETE ON kras FOR EACH ROW EXECUTE FUNCTION forbid_if_published();
CREATE TRIGGER kpis_immutable BEFORE INSERT OR UPDATE OR DELETE ON kpis FOR EACH ROW EXECUTE FUNCTION forbid_if_published();
CREATE TRIGGER task_templates_immutable BEFORE INSERT OR UPDATE OR DELETE ON task_templates FOR EACH ROW EXECUTE FUNCTION forbid_if_published();
CREATE TABLE role_assignments (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), user_id uuid NOT NULL REFERENCES users,
  template_version_id uuid NOT NULL REFERENCES role_template_versions, effective_from date NOT NULL, effective_to date,
  assigned_by uuid REFERENCES users, created_at timestamptz NOT NULL DEFAULT now());

-- ───────── Goal cycles & scoring (GOAL-01..07) ─────────
CREATE TABLE goal_cycles (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), org_id uuid NOT NULL REFERENCES organizations, name text NOT NULL,
  start_date date NOT NULL, end_date date NOT NULL, frequency text NOT NULL,
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','active','under_review','closed','archived')),
  review_owner_id uuid REFERENCES users, cap_pct numeric(7,2) NOT NULL DEFAULT 120,
  green_threshold numeric(6,2) NOT NULL DEFAULT 95, amber_threshold numeric(6,2) NOT NULL DEFAULT 75,
  min_elapsed_fraction numeric(5,4) NOT NULL DEFAULT 0.15, min_data_points int NOT NULL DEFAULT 2,
  stale_update_days int NOT NULL DEFAULT 3, red_escalation_days int NOT NULL DEFAULT 3,
  revision int NOT NULL DEFAULT 1, published_at timestamptz, closed_at timestamptz, CHECK (end_date >= start_date), CHECK (cap_pct >= 0),
  CHECK (amber_threshold >= 0 AND green_threshold > amber_threshold AND min_elapsed_fraction >= 0 AND min_elapsed_fraction <= 1 AND min_data_points >= 0 AND stale_update_days >= 1 AND red_escalation_days >= 1));
CREATE TABLE kpi_target_overrides (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), cycle_id uuid NOT NULL REFERENCES goal_cycles, kpi_id uuid NOT NULL REFERENCES kpis,
  level text NOT NULL CHECK (level IN ('org','department','team','individual')), ref_id uuid, target numeric(18,4) NOT NULL CHECK (target >= 0),
  created_by uuid REFERENCES users, created_at timestamptz NOT NULL DEFAULT now());
-- Snapshot per person per KPI, materialised at publish. New revision rows for approved target changes; never UPDATE.
CREATE TABLE cycle_kpi_assignments (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), cycle_id uuid NOT NULL REFERENCES goal_cycles, user_id uuid NOT NULL REFERENCES users,
  kpi_id uuid NOT NULL REFERENCES kpis, template_version_id uuid NOT NULL REFERENCES role_template_versions,
  revision int NOT NULL DEFAULT 1, effective_from date NOT NULL, target numeric(18,4), target_level text NOT NULL,
  kpi_snapshot jsonb NOT NULL,           -- full kra/kpi definition + weights at publish time (AC-12/AC-15)
  UNIQUE (cycle_id, user_id, kpi_id, revision));
CREATE TRIGGER cka_append_only BEFORE UPDATE OR DELETE ON cycle_kpi_assignments FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TABLE target_change_requests (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), assignment_id uuid NOT NULL REFERENCES cycle_kpi_assignments,
  proposed_target numeric(18,4) NOT NULL, effective_from date NOT NULL, reason text NOT NULL,
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
  requested_by uuid NOT NULL REFERENCES users, decided_by uuid REFERENCES users, decided_at timestamptz);
CREATE TABLE kpi_actuals (                -- append-only revisions; latest approved row wins
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), assignment_id uuid NOT NULL REFERENCES cycle_kpi_assignments,
  value numeric(18,4), denominator numeric(18,4), source text NOT NULL, evidence jsonb NOT NULL DEFAULT '[]',
  entered_by uuid NOT NULL REFERENCES users, entered_at timestamptz NOT NULL DEFAULT now(),
  approved_by uuid REFERENCES users, approved_at timestamptz, supersedes_id uuid REFERENCES kpi_actuals);
CREATE TRIGGER kpi_actuals_append_only BEFORE UPDATE OR DELETE ON kpi_actuals FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
-- Approval decisions are separate immutable events; KPI actuals themselves never change.
CREATE TABLE kpi_actual_reviews (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), actual_id uuid NOT NULL REFERENCES kpi_actuals,
  reviewer_id uuid NOT NULL REFERENCES users, decision text NOT NULL CHECK (decision IN ('approved','rejected')),
  comment text, decided_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TRIGGER kpi_actual_reviews_append_only BEFORE UPDATE OR DELETE ON kpi_actual_reviews FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TABLE cycle_results (               -- frozen at close; corrections => higher revision (GOAL-07)
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), cycle_id uuid NOT NULL REFERENCES goal_cycles, user_id uuid NOT NULL REFERENCES users,
  revision int NOT NULL, level text NOT NULL CHECK (level IN ('kpi','kra','overall')), ref_id uuid,
  status text NOT NULL CHECK (status IN ('computed','missing','incomplete')),
  raw_actual numeric(18,4), raw_attainment numeric(12,4), capped_attainment numeric(12,4), weighted_score numeric(12,4),
  completeness numeric(7,4), calc_version text NOT NULL, computed_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (cycle_id, user_id, revision, level, ref_id));
CREATE TRIGGER cycle_results_append_only BEFORE UPDATE OR DELETE ON cycle_results FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TABLE cycle_close_exceptions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), cycle_id uuid NOT NULL REFERENCES goal_cycles, assignment_id uuid REFERENCES cycle_kpi_assignments,
  reason text NOT NULL, recorded_by uuid NOT NULL REFERENCES users, recorded_at timestamptz NOT NULL DEFAULT now());

-- ───────── Tasks (TASK-01..10) ─────────
CREATE TABLE tasks (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), org_id uuid NOT NULL REFERENCES organizations,
  title text NOT NULL, description text NOT NULL,
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','assigned','in_progress','blocked','submitted_for_review','changes_requested','accepted_completed','cancelled')),
  priority text NOT NULL DEFAULT 'medium', category text, tags text[] NOT NULL DEFAULT '{}',
  original_assignee_id uuid REFERENCES users, primary_owner_id uuid REFERENCES users, team_queue_id uuid REFERENCES teams,
  start_at timestamptz, due_at timestamptz, no_deadline_reason text,
  cycle_id uuid REFERENCES goal_cycles, reviewer_id uuid REFERENCES users, approval_mode text NOT NULL DEFAULT 'reviewer',
  evidence_rule jsonb NOT NULL DEFAULT '{"required":false}',
  blocker_reason text, blocker_owner_id uuid REFERENCES users, cancel_reason text,
  accepted_at timestamptz, accepted_by uuid REFERENCES users, archived_at timestamptz,
  parent_task_id uuid REFERENCES tasks, recurrence jsonb, rating_required boolean NOT NULL DEFAULT false,
  row_version int NOT NULL DEFAULT 1, created_by uuid NOT NULL REFERENCES users, created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (status = 'draft' OR primary_owner_id IS NOT NULL OR team_queue_id IS NOT NULL),
  CHECK (due_at IS NOT NULL OR no_deadline_reason IS NOT NULL),
  CHECK (status <> 'blocked' OR (blocker_reason IS NOT NULL AND blocker_owner_id IS NOT NULL)),
  CHECK (status <> 'cancelled' OR cancel_reason IS NOT NULL),
  CHECK (status <> 'accepted_completed' OR (accepted_at IS NOT NULL AND accepted_by IS NOT NULL)));
CREATE INDEX tasks_owner_status_ix ON tasks (primary_owner_id, status) WHERE archived_at IS NULL;
CREATE INDEX tasks_due_ix ON tasks (due_at) WHERE status NOT IN ('accepted_completed','cancelled');
CREATE INDEX tasks_cycle_ix ON tasks (cycle_id);
CREATE TABLE task_contributors (task_id uuid REFERENCES tasks, user_id uuid REFERENCES users, PRIMARY KEY (task_id, user_id));
CREATE TABLE task_kpi_links (task_id uuid REFERENCES tasks, kra_id uuid REFERENCES kras, kpi_id uuid REFERENCES kpis);
CREATE TABLE task_acceptance_items (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), task_id uuid NOT NULL REFERENCES tasks, text text NOT NULL, is_met boolean NOT NULL DEFAULT false, is_active boolean NOT NULL DEFAULT true);
CREATE TABLE task_evidence (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), task_id uuid NOT NULL REFERENCES tasks, kind text NOT NULL CHECK (kind IN ('file','link','note','metric')),
  storage_key text, url text, note text, metric jsonb, added_by uuid NOT NULL REFERENCES users, added_at timestamptz NOT NULL DEFAULT now(), archived_at timestamptz);
CREATE TABLE task_dependencies (task_id uuid REFERENCES tasks, depends_on_id uuid REFERENCES tasks, PRIMARY KEY (task_id, depends_on_id), CHECK (task_id <> depends_on_id));
CREATE TABLE task_events (                -- every transition/owner/deadline/criteria change
  id bigserial PRIMARY KEY, task_id uuid NOT NULL REFERENCES tasks, actor_id uuid NOT NULL REFERENCES users, type text NOT NULL,
  from_status text, to_status text, payload jsonb NOT NULL DEFAULT '{}', occurred_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TRIGGER task_events_append_only BEFORE UPDATE OR DELETE ON task_events FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TABLE task_reviews (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), task_id uuid NOT NULL REFERENCES tasks, reviewer_id uuid NOT NULL REFERENCES users,
  decision text NOT NULL CHECK (decision IN ('accepted','changes_requested')), rating smallint CHECK (rating BETWEEN 1 AND 5),
  comment text, decided_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  CHECK (decision <> 'changes_requested' OR comment IS NOT NULL));
CREATE TRIGGER task_reviews_append_only BEFORE UPDATE OR DELETE ON task_reviews FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TABLE manager_notes (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), subject_user_id uuid NOT NULL REFERENCES users, author_id uuid NOT NULL REFERENCES users, body text NOT NULL, created_at timestamptz NOT NULL DEFAULT now()); -- private: never joined into employee-facing queries
CREATE TABLE shared_feedback (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), subject_user_id uuid NOT NULL REFERENCES users, author_id uuid NOT NULL REFERENCES users, body text NOT NULL, cycle_id uuid REFERENCES goal_cycles, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE eod_updates (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), user_id uuid NOT NULL REFERENCES users, workday date NOT NULL, body jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), UNIQUE (user_id, workday));
CREATE TABLE blocker_escalations (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), task_id uuid REFERENCES tasks, raised_by uuid NOT NULL REFERENCES users, category text NOT NULL, description text NOT NULL, dependency_owner_id uuid REFERENCES users, created_at timestamptz NOT NULL DEFAULT now(), resolved_at timestamptz);
CREATE TABLE check_ins (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), org_id uuid NOT NULL REFERENCES organizations, subject_user_id uuid NOT NULL REFERENCES users, manager_id uuid NOT NULL REFERENCES users, cadence text NOT NULL DEFAULT 'weekly' CHECK (cadence IN ('daily','weekly','monthly','adhoc')), scheduled_for date NOT NULL, notes text NOT NULL, action_items jsonb NOT NULL DEFAULT '[]', visibility text NOT NULL DEFAULT 'shared' CHECK (visibility IN ('shared','private')), created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE saved_views (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), user_id uuid NOT NULL REFERENCES users, kind text NOT NULL CHECK (kind IN ('tasks','reports')), name text NOT NULL, filters jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now());

-- ───────── Attendance (ATT-01..13) ─────────
CREATE TABLE attendance_policies (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), org_id uuid NOT NULL REFERENCES organizations, group_key text NOT NULL DEFAULT 'default',
  target_seconds int NOT NULL DEFAULT 21600 CHECK (target_seconds > 0),
  workdays smallint[] NOT NULL DEFAULT '{1,2,3,4,5}',            -- ISO weekdays
  timezone text, workday_cutoff time NOT NULL DEFAULT '00:00',
  auto_start boolean NOT NULL DEFAULT true, overtime_enabled boolean NOT NULL DEFAULT false, overnight_enabled boolean NOT NULL DEFAULT false,
  stale_after_seconds int NOT NULL DEFAULT 300 CHECK (stale_after_seconds > 0), long_break_seconds int, break_types text[] NOT NULL DEFAULT '{meal,personal,short,other}',
  UNIQUE (org_id, group_key));
CREATE TABLE attendance_segments (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), user_id uuid NOT NULL REFERENCES users, workday date NOT NULL,
  kind text NOT NULL CHECK (kind IN ('work','break')), break_type text, start_reason text,
  started_at timestamptz NOT NULL, ended_at timestamptz, device_id text NOT NULL, end_reason text,
  CHECK (ended_at IS NULL OR ended_at >= started_at), CHECK (kind = 'break' OR break_type IS NULL),
  -- Never two overlapping intervals for one person (ATT-07, AC-08) — and at most one open segment:
  EXCLUDE USING gist (user_id WITH =, tstzrange(started_at, ended_at, '[)') WITH &&));
CREATE UNIQUE INDEX one_open_segment_per_user ON attendance_segments (user_id) WHERE ended_at IS NULL;
CREATE INDEX att_seg_user_day_ix ON attendance_segments (user_id, workday);
CREATE OR REPLACE FUNCTION seg_only_close() RETURNS trigger AS $$
BEGIN
  IF TG_OP = 'DELETE' OR OLD.ended_at IS NOT NULL OR NEW.started_at <> OLD.started_at OR NEW.user_id <> OLD.user_id OR NEW.kind <> OLD.kind
  THEN RAISE EXCEPTION 'attendance_segments are append-only; only an open segment may be closed once'; END IF; RETURN NEW; END $$ LANGUAGE plpgsql;
CREATE TRIGGER seg_guard BEFORE UPDATE OR DELETE ON attendance_segments FOR EACH ROW EXECUTE FUNCTION seg_only_close();
CREATE TABLE attendance_events (
  id bigserial PRIMARY KEY, user_id uuid NOT NULL REFERENCES users, workday date NOT NULL,
  type text NOT NULL, occurred_at timestamptz NOT NULL, device_id text, payload jsonb NOT NULL DEFAULT '{}');
CREATE INDEX att_events_user_ix ON attendance_events (user_id, occurred_at);
CREATE TRIGGER att_events_append_only BEFORE UPDATE OR DELETE ON attendance_events FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TABLE user_active_device (user_id uuid PRIMARY KEY REFERENCES users, device_id text NOT NULL, last_heartbeat_at timestamptz NOT NULL);
CREATE TABLE attendance_days (            -- derived cache, recomputed inside the same txn; segments/events are the truth
  user_id uuid NOT NULL REFERENCES users, workday date NOT NULL, timezone text NOT NULL, target_seconds int NOT NULL,
  net_seconds int NOT NULL DEFAULT 0, break_seconds int NOT NULL DEFAULT 0, gap_seconds int NOT NULL DEFAULT 0, overtime_seconds int NOT NULL DEFAULT 0,
  adjustment_seconds int NOT NULL DEFAULT 0, status text NOT NULL DEFAULT 'not_started'
    CHECK (status IN ('not_started','working','on_break','logged_out_ended','target_met','needs_review')),
  exception_flags jsonb NOT NULL DEFAULT '[]', target_met_at timestamptz, updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, workday));
CREATE TABLE attendance_corrections (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), user_id uuid NOT NULL REFERENCES users, workday date NOT NULL,
  original_segment_id uuid REFERENCES attendance_segments, proposed_delta_work_seconds int NOT NULL,
  proposed_start timestamptz, proposed_end timestamptz, reason text NOT NULL CHECK (length(trim(reason)) > 0),
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
  requested_at timestamptz NOT NULL DEFAULT now(), approver_id uuid REFERENCES users, decided_at timestamptz, decision_reason text,
  CHECK (approver_id IS NULL OR approver_id <> user_id));         -- no self-approval
CREATE TABLE attendance_adjustments (     -- append-only; net = Σ valid work segments + Σ adjustments (ATT-10)
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), correction_id uuid NOT NULL UNIQUE REFERENCES attendance_corrections,
  user_id uuid NOT NULL REFERENCES users, workday date NOT NULL, delta_work_seconds int NOT NULL, created_at timestamptz NOT NULL DEFAULT now());
CREATE TRIGGER att_adj_append_only BEFORE UPDATE OR DELETE ON attendance_adjustments FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ───────── Reports, notifications, audit, idempotency (RPT, NOT, AUD, NFR-13) ─────────
CREATE TABLE report_snapshots (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), org_id uuid NOT NULL REFERENCES organizations, scope jsonb NOT NULL, period daterange NOT NULL,
  cycle_id uuid REFERENCES goal_cycles, calc_version text NOT NULL, generated_by uuid NOT NULL REFERENCES users, generated_at timestamptz NOT NULL DEFAULT now(),
  published_to_employee_at timestamptz, payload jsonb NOT NULL);
CREATE TABLE export_jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), requested_by uuid NOT NULL REFERENCES users, report_type text NOT NULL, format text NOT NULL CHECK (format IN ('pdf','csv')),
  scope jsonb NOT NULL, status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','completed','failed')),
  storage_key text, attempts int NOT NULL DEFAULT 0, created_at timestamptz NOT NULL DEFAULT now(), completed_at timestamptz);
CREATE TABLE notifications (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), recipient_id uuid NOT NULL REFERENCES users, event text NOT NULL, dedupe_key text NOT NULL,
  payload jsonb NOT NULL, delivery_status text NOT NULL DEFAULT 'pending' CHECK (delivery_status IN ('pending','sent','failed')),
  attempts int NOT NULL DEFAULT 0, read_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(), UNIQUE (recipient_id, dedupe_key));
CREATE TABLE audit_logs (
  id bigserial PRIMARY KEY, org_id uuid, actor_id uuid REFERENCES users, action text NOT NULL, entity_type text NOT NULL, entity_id text NOT NULL,
  before jsonb, after jsonb, source text NOT NULL DEFAULT 'api', reason text, occurred_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE INDEX audit_entity_ix ON audit_logs (entity_type, entity_id); CREATE INDEX audit_actor_ix ON audit_logs (actor_id, occurred_at DESC);
CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE ON audit_logs FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER audit_no_truncate BEFORE TRUNCATE ON audit_logs FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation();
CREATE TABLE idempotency_keys (
  user_id uuid NOT NULL REFERENCES users, key text NOT NULL, request_hash text NOT NULL, status_code int NOT NULL, response jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (user_id, key));

-- ───────── KPI Health Forecasts & Smart Nudges ─────────
CREATE TABLE kpi_forecasts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kpi_assignment_id uuid NOT NULL REFERENCES cycle_kpi_assignments,
  cycle_id uuid NOT NULL REFERENCES goal_cycles,
  computed_at timestamptz NOT NULL DEFAULT now(),
  elapsed_fraction numeric(7,4) NOT NULL,
  working_days_elapsed numeric(8,2) NOT NULL,
  working_days_total numeric(8,2) NOT NULL,
  actual_to_date numeric(18,4),
  projected_actual numeric(18,4),
  raw_projected_attainment numeric(12,4),
  projected_attainment numeric(12,4),
  status text NOT NULL CHECK (status IN ('on_track','at_risk','off_track','not_enough_data')),
  confidence text NOT NULL CHECK (confidence IN ('low','medium','high')),
  phasing_curve text NOT NULL DEFAULT 'linear' CHECK (phasing_curve IN ('linear','back_loaded','front_loaded')),
  calc_version text NOT NULL,
  off_track_since date,
  explanation jsonb NOT NULL DEFAULT '{}'::jsonb);
CREATE UNIQUE INDEX kpi_forecasts_ass_ver_uq ON kpi_forecasts (kpi_assignment_id, calc_version);
CREATE INDEX kpi_forecasts_cycle_status_ix ON kpi_forecasts (cycle_id, status, computed_at DESC);
CREATE TABLE forecast_nudge_log (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kpi_assignment_id uuid NOT NULL REFERENCES cycle_kpi_assignments,
  nudge_type text NOT NULL CHECK (nudge_type IN ('status_worsened','red_escalation','stale_update','linked_task_due','cycle_ending_missing')),
  state_key text NOT NULL,
  recipient_id uuid NOT NULL REFERENCES users,
  notification_id uuid REFERENCES notifications,
  created_at timestamptz NOT NULL DEFAULT now());
CREATE UNIQUE INDEX forecast_nudge_log_dedupe_uq ON forecast_nudge_log (kpi_assignment_id, nudge_type, state_key);
CREATE TABLE forecast_jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  cycle_id uuid REFERENCES goal_cycles,
  kpi_assignment_id uuid REFERENCES cycle_kpi_assignments,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','completed','failed')),
  attempts int NOT NULL DEFAULT 0,
  last_error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz);
CREATE INDEX forecast_jobs_queued_ix ON forecast_jobs (status, created_at) WHERE status = 'queued';

-- ───────── Team Collaboration Hub ─────────
CREATE TABLE collab_projects (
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
  github_repo_url text,
  github_owner text,
  github_repo text,
  process_status text NOT NULL DEFAULT 'working' CHECK (process_status IN ('working','paused','stopped')),
  last_synced_at timestamptz,
  github_meta jsonb NOT NULL DEFAULT '{}'::jsonb,
  webhook_secret text,
  created_by uuid NOT NULL REFERENCES users,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX collab_projects_org_ix ON collab_projects (org_id, status, updated_at DESC);

CREATE TABLE collab_milestones (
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
  updated_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX collab_milestones_proj_ix ON collab_milestones (project_id, position, created_at);

CREATE TABLE collab_project_tasks (
  project_id uuid NOT NULL REFERENCES collab_projects ON DELETE CASCADE,
  task_id uuid NOT NULL REFERENCES tasks ON DELETE CASCADE,
  added_by uuid REFERENCES users,
  added_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (project_id, task_id));

CREATE TABLE collab_files (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES collab_projects ON DELETE CASCADE,
  org_id uuid NOT NULL REFERENCES organizations,
  uploader_id uuid NOT NULL REFERENCES users,
  filename text NOT NULL,
  content_type text NOT NULL,
  size_bytes bigint NOT NULL DEFAULT 0,
  storage_key text NOT NULL,
  note text,
  created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX collab_files_proj_ix ON collab_files (project_id, created_at DESC);

CREATE TABLE collab_messages (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES collab_projects ON DELETE CASCADE,
  org_id uuid NOT NULL REFERENCES organizations,
  author_id uuid NOT NULL REFERENCES users,
  channel text NOT NULL DEFAULT 'general' CHECK (channel IN ('general','planning','decisions','files')),
  body text NOT NULL,
  attachments jsonb NOT NULL DEFAULT '[]'::jsonb,
  is_pinned boolean NOT NULL DEFAULT false,
  reply_to_id uuid REFERENCES collab_messages,
  created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX collab_messages_proj_ix ON collab_messages (project_id, created_at ASC);

CREATE TABLE collab_ideas (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES collab_projects ON DELETE CASCADE,
  org_id uuid NOT NULL REFERENCES organizations,
  author_id uuid NOT NULL REFERENCES users,
  title text NOT NULL,
  description text,
  category text NOT NULL DEFAULT 'feature' CHECK (category IN ('feature','workflow','design','optimization')),
  status text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','discussing','approved','in_build','parked')),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX collab_ideas_proj_ix ON collab_ideas (project_id, created_at DESC);

CREATE TABLE collab_idea_votes (
  idea_id uuid NOT NULL REFERENCES collab_ideas ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (idea_id, user_id));

CREATE TABLE project_git_activities (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES collab_projects ON DELETE CASCADE,
  org_id uuid NOT NULL REFERENCES organizations,
  event_type text NOT NULL CHECK (event_type IN ('commit','push','pull_request')),
  external_id text NOT NULL,
  sha text,
  title text NOT NULL,
  author_login text,
  author_name text,
  author_email text,
  user_id uuid REFERENCES users,
  branch text,
  html_url text,
  state text,
  commits_count int NOT NULL DEFAULT 1,
  additions int NOT NULL DEFAULT 0,
  deletions int NOT NULL DEFAULT 0,
  files_changed int NOT NULL DEFAULT 0,
  changed_files jsonb NOT NULL DEFAULT '[]'::jsonb,
  occurred_at timestamptz NOT NULL DEFAULT now(),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (project_id, event_type, external_id));
CREATE INDEX pga_proj_time_ix ON project_git_activities (project_id, occurred_at DESC);
CREATE INDEX pga_org_time_ix ON project_git_activities (org_id, occurred_at DESC);
CREATE INDEX pga_user_time_ix ON project_git_activities (user_id, occurred_at DESC);


-- ═════════ Migration 007 (SaaS foundation) — kept in sync with db/migrations/007_*.sql ═════════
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

-- ───────── Hybrid RAG knowledge store & worker tracking (008) ─────────
DO $$
BEGIN
  CREATE EXTENSION IF NOT EXISTS vector;
EXCEPTION
  WHEN undefined_file THEN
    RAISE NOTICE 'pgvector extension not installed in this DB image; knowledge_chunks will use tsvector-only search.';
END;
$$;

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

-- ───────── 009_auth_otp_and_sessions: Legacy/GitHub OTP verification codes ─────────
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

-- ───────── Better Auth tables (users, sessions, OAuth accounts, 5m hashed OTPs, RS256 JWKS) ─────────
CREATE TABLE IF NOT EXISTS "ba_user" (
  "id" text PRIMARY KEY NOT NULL,
  "name" text NOT NULL,
  "email" text NOT NULL UNIQUE,
  "emailVerified" boolean NOT NULL DEFAULT false,
  "image" text,
  "createdAt" timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  "updatedAt" timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS "ba_session" (
  "id" text PRIMARY KEY NOT NULL,
  "expiresAt" timestamptz NOT NULL,
  "token" text NOT NULL UNIQUE,
  "createdAt" timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  "updatedAt" timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  "ipAddress" text,
  "userAgent" text,
  "userId" text NOT NULL REFERENCES "ba_user"("id") ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS "ba_session_userId_idx" ON "ba_session" ("userId");

CREATE TABLE IF NOT EXISTS "ba_account" (
  "id" text PRIMARY KEY NOT NULL,
  "accountId" text NOT NULL,
  "providerId" text NOT NULL,
  "userId" text NOT NULL REFERENCES "ba_user"("id") ON DELETE CASCADE,
  "accessToken" text,
  "refreshToken" text,
  "idToken" text,
  "accessTokenExpiresAt" timestamptz,
  "refreshTokenExpiresAt" timestamptz,
  "scope" text,
  "password" text,
  "createdAt" timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  "updatedAt" timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS "ba_account_userId_idx" ON "ba_account" ("userId");
CREATE UNIQUE INDEX IF NOT EXISTS "ba_account_provider_account_uq" ON "ba_account" ("providerId", "accountId");

CREATE TABLE IF NOT EXISTS "ba_verification" (
  "id" text PRIMARY KEY NOT NULL,
  "identifier" text NOT NULL,
  "value" text NOT NULL,
  "expiresAt" timestamptz NOT NULL,
  "createdAt" timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  "updatedAt" timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS "ba_verification_identifier_idx" ON "ba_verification" ("identifier");

CREATE TABLE IF NOT EXISTS "ba_jwks" (
  "id" text PRIMARY KEY NOT NULL,
  "publicKey" text NOT NULL,
  "privateKey" text NOT NULL,
  "createdAt" timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  "expiresAt" timestamptz,
  "alg" text,
  "crv" text
);

-- ===== 011_passcodes_and_roles =====
-- 011: registration passcodes (hashed, per org/role) and canonical developer/intern roles.
-- Passcode rows themselves are seeded lazily by the API (scrypt hashing cannot be done in SQL).
CREATE TABLE IF NOT EXISTS role_passcodes (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  role_key text NOT NULL CHECK (role_key IN ('admin','developer','intern')),
  passcode_hash text NOT NULL,
  is_active boolean NOT NULL DEFAULT true,
  single_use boolean NOT NULL DEFAULT false,
  uses_count integer NOT NULL DEFAULT 0,
  last_used_at timestamptz,
  rotated_at timestamptz,
  updated_by uuid REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (org_id, role_key)
);

-- developer / intern roles for every existing org (idempotent)
INSERT INTO roles(org_id, key, name, description, is_system, is_super_admin)
SELECT o.id, 'developer', 'Developer', 'Developer (team member)', true, false
FROM organizations o
WHERE NOT EXISTS (SELECT 1 FROM roles r WHERE r.org_id = o.id AND r.key = 'developer');
INSERT INTO roles(org_id, key, name, description, is_system, is_super_admin)
SELECT o.id, 'intern', 'Intern', 'Intern', true, false
FROM organizations o
WHERE NOT EXISTS (SELECT 1 FROM roles r WHERE r.org_id = o.id AND r.key = 'intern');

WITH perms(role_key, module, action, scope) AS (VALUES
  ('developer','tasks','view','self'),('developer','tasks','create','self'),('developer','tasks','edit','self'),('developer','tasks','view','assigned'),
  ('developer','goals','view','self'),('developer','goals','edit','self'),
  ('developer','cycles','view','self'),
  ('developer','attendance','view','self'),('developer','attendance','create','self'),('developer','attendance','edit','self'),
  ('developer','reports','view','self'),('developer','reports','export','self'),
  ('intern','tasks','view','self'),('intern','tasks','edit','self'),('intern','tasks','view','assigned'),
  ('intern','goals','view','self'),('intern','goals','edit','self'),
  ('intern','cycles','view','self'),
  ('intern','attendance','view','self'),('intern','attendance','create','self'),('intern','attendance','edit','self'),
  ('intern','reports','view','self'))
INSERT INTO role_permissions(role_id, module, action, scope)
SELECT r.id, p.module, p.action, p.scope FROM roles r JOIN perms p ON p.role_key = r.key
WHERE r.key IN ('developer','intern')
ON CONFLICT DO NOTHING;

-- ===== 012_attendance_schedule_and_overrides =====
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
