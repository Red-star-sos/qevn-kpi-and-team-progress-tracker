-- QEVN Migration 002: KPI Health Forecast & Smart Nudges
-- Additive only. Does not modify existing migrations or immutable cycle snapshots.

ALTER TABLE goal_cycles
  ADD COLUMN IF NOT EXISTS green_threshold numeric(6,2) NOT NULL DEFAULT 95,
  ADD COLUMN IF NOT EXISTS amber_threshold numeric(6,2) NOT NULL DEFAULT 75,
  ADD COLUMN IF NOT EXISTS min_elapsed_fraction numeric(5,4) NOT NULL DEFAULT 0.15,
  ADD COLUMN IF NOT EXISTS min_data_points int NOT NULL DEFAULT 2,
  ADD COLUMN IF NOT EXISTS stale_update_days int NOT NULL DEFAULT 3,
  ADD COLUMN IF NOT EXISTS red_escalation_days int NOT NULL DEFAULT 3;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'goal_cycles_forecast_thresholds_chk') THEN
    ALTER TABLE goal_cycles ADD CONSTRAINT goal_cycles_forecast_thresholds_chk
      CHECK (
        amber_threshold >= 0
        AND green_threshold > amber_threshold
        AND min_elapsed_fraction >= 0
        AND min_elapsed_fraction <= 1
        AND min_data_points >= 0
        AND stale_update_days >= 1
        AND red_escalation_days >= 1
      );
  END IF;
END $$;

ALTER TABLE kpis
  ADD COLUMN IF NOT EXISTS phasing_curve text NOT NULL DEFAULT 'linear';

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'kpis_phasing_curve_chk') THEN
    ALTER TABLE kpis ADD CONSTRAINT kpis_phasing_curve_chk
      CHECK (phasing_curve IN ('linear','back_loaded','front_loaded'));
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS kpi_forecasts (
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
  explanation jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE UNIQUE INDEX IF NOT EXISTS kpi_forecasts_ass_ver_uq
  ON kpi_forecasts (kpi_assignment_id, calc_version);

CREATE INDEX IF NOT EXISTS kpi_forecasts_cycle_status_ix
  ON kpi_forecasts (cycle_id, status, computed_at DESC);

CREATE TABLE IF NOT EXISTS forecast_nudge_log (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kpi_assignment_id uuid NOT NULL REFERENCES cycle_kpi_assignments,
  nudge_type text NOT NULL CHECK (nudge_type IN ('status_worsened','red_escalation','stale_update','linked_task_due','cycle_ending_missing')),
  state_key text NOT NULL,
  recipient_id uuid NOT NULL REFERENCES users,
  notification_id uuid REFERENCES notifications,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS forecast_nudge_log_dedupe_uq
  ON forecast_nudge_log (kpi_assignment_id, nudge_type, state_key);

CREATE TABLE IF NOT EXISTS forecast_jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  cycle_id uuid REFERENCES goal_cycles,
  kpi_assignment_id uuid REFERENCES cycle_kpi_assignments,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','completed','failed')),
  attempts int NOT NULL DEFAULT 0,
  last_error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz
);

CREATE INDEX IF NOT EXISTS forecast_jobs_queued_ix ON forecast_jobs (status, created_at) WHERE status = 'queued';
