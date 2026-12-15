# KPI Health Forecast and Smart Nudges

> **Disclaimer:** Every forecast, status chip, and team roll-up is labelled **"Projection, not a rating"**. Forecasts are derived projections for active/published cycles only; closed-cycle snapshots (`cycle_results`) and report outputs are never altered.

## 1. Elapsed Working-Day Calculation (`backend/app/forecast.py`)

`compute_elapsed_fraction(cycle, user, calendar, leaves, as_of)` computes progress across `[cycle.start_date, cycle.end_date]` in the user's configured IANA timezone (`users.timezone`):

- Respects `attendance_policies.workdays` (default Mon–Fri) and employee employment window (`users.start_date`, `users.end_date`).
- Applies `calendar_days` (`holiday`, `weekly_off` -> `0`; `half_day` -> `expected_fraction` or `0.5`; `working_override` -> `expected_fraction` or `1.0`).
- Subtracts **approved** `leave_intervals` (`full_day` -> `0`, `half_day` -> capped at `0.5`). Unapproved/rejected leaves are ignored.
- `elapsed_fraction = working_days_elapsed / working_days_total` (4 decimal places; `0` before cycle start or if zero total working days, `1` on/after cycle end).

## 2. Formulas by KPI Type & Aggregation

Before scoring, `elapsed_fraction` is shaped via `phasing_curve` (`kpis.phasing_curve`, default `linear`):

- **`linear`**: `p = e`
- **`back_loaded`**: `p = e^1.5` (slower ramp, steeper finish)
- **`front_loaded`**: `p = 1 - (1 - e)^1.5` (faster early pace, tapering finish)

`project_actual` computes projected end-of-cycle values as follows, then calls `app.domain.scoring.compute_kpi` verbatim (including all 5 directions and the cycle `cap_pct`, default `120%`):

| Direction | Aggregation | Projection Formula | Attainment & Cap |
|---|---|---|---|
| `higher_is_better` / `lower_is_better` | `sum`, `count` | `projected_actual = actual_to_date / phased_elapsed` | `scoring.compute_kpi` + cap (`120%`) |
| `higher_is_better` / `lower_is_better` | `average`, `latest` | `projected_actual = actual_to_date` (carried forward) | `scoring.compute_kpi` + cap |
| `binary_milestone` | any | Current milestone value (`0` or `1`) carried vs deadline | `100%` or `0%` |
| `within_range` | any | Current value carried against `[range_low, range_high]` + `range_tolerance` | `scoring.compute_kpi` |
| `percentage_ratio` | `sum`, `count` | `proj_num = num / phased_elapsed`, `proj_den = den / phased_elapsed` | `scoring.compute_kpi` on projected ratio |
| `percentage_ratio` | `average`, `latest` | Current `(num, den)` carried forward | `scoring.compute_kpi` |

### Status Classification & Guardrails

- **`not_enough_data`**: Cycle has not started, no approved actuals exist, `elapsed_fraction < min_elapsed_fraction`, or `approved_data_points < min_data_points`. **Missing or early data never shows Red (`off_track`) and never turns into zero.**
- **`on_track`**: `projected_attainment >= green_threshold`
- **`at_risk`**: `amber_threshold <= projected_attainment < green_threshold`
- **`off_track`**: `projected_attainment < amber_threshold`

For **closed or archived cycles**, `compute_forecast` returns the frozen final `cycle_results` KPI row (`is_closed_final = true`) without computing projections or mutating snapshots.

## 3. Configuration Options

### Per-Cycle (`goal_cycles`, edited via `PATCH /cycles/{cycle_id}/forecast-settings`)
| Column | Default | Constraint | Purpose |
|---|---|---|---|
| `green_threshold` | `95.00` | `1..200`, `> amber_threshold` | Minimum projected attainment % for `on_track` |
| `amber_threshold` | `75.00` | `0..199`, `< green_threshold` | Minimum projected attainment % for `at_risk` |
| `min_elapsed_fraction` | `0.15` | `0..1` | Minimum cycle working-day progress before classifying |
| `min_data_points` | `2` | `0..100` | Minimum approved actual entries required to project |
| `stale_update_days` | `3` | `1..90` | Days without KPI actual entry before supportive nudge |
| `red_escalation_days` | `3` | `1..90` | Consecutive days `off_track` before manager escalation nudge |

Every settings update requires `cycles:edit` org-wide permission (or cycle `review_owner_id`), rejects closed/archived cycles (`409`), logs `before` and `after` values in `audit_logs`, and enqueues a forecast recompute job.

### Per-KPI (`kpis.phasing_curve`)
Set in **Role Library** when creating or editing a draft KPI (`linear`, `back_loaded`, `front_loaded`); snapshotted into `cycle_kpi_assignments.kpi_snapshot` at cycle publish and preserved across template version cloning.

## 4. Worker Execution, Nudges & Manual Backfill

`backend/worker.py` runs continuously and handles:
1. **Event-triggered recomputes:** Submitting or approving/rejecting a KPI actual, activating a cycle, approving a mid-cycle target change, or saving cycle forecast settings inserts a row into `forecast_jobs` and pushes a wakeup onto Redis list `qevn:forecast-jobs`.
2. **Nightly batch sweep:** Every night (01:00 UTC, checked via `last_nightly_day` guard; override hour with `FORECAST_NIGHTLY_HOUR_UTC`), `run_nightly_forecast_sweep()` recomputes every assignment in `active` / `under_review` / `published` cycles and evaluates all 5 supportive nudges atomically via `forecast_nudge_log`:
   - `status_worsened` -> owner
   - `red_escalation` (`off_track` streak >= `red_escalation_days`) -> manager
   - `stale_update` (no actual entry >= `stale_update_days`) -> owner
   - `linked_task_due` (task linked to `at_risk`/`off_track` KPI due within 24h) -> owner
   - `cycle_ending_missing` (cycle ends within 3 days with no approved actual) -> owner + manager

All non-critical nudges respect `users.preferences.goal_alerts !== false`.

### Manual Backfill Command

Run a one-shot idempotent backfill across all active cycles inside Docker:

```powershell
docker compose exec worker python worker.py --recompute-now
```

Or via Python locally against `DATABASE_URL`:

```bash
python worker.py --recompute-now
```
