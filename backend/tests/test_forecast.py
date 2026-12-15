"""Unit tests for deterministic KPI health forecast calculations."""
from datetime import date, datetime, timezone
from decimal import Decimal as D

import pytest

from app.domain.scoring import Direction
from app.forecast import (
    ForecastSettings,
    ForecastStatus,
    apply_phasing,
    classify_status,
    compute_elapsed_fraction,
    evaluate_forecast,
    project_actual,
)

DEFAULT_SETTINGS = ForecastSettings()


def _workday_cycle(start="2026-10-05", end="2026-10-16"):
    # Mon Oct 5 .. Fri Oct 16 = 10 weekdays
    return {"start_date": start, "end_date": end}


def test_40_of_100_at_50_percent_elapsed_is_80_pct_at_risk():
    cycle = _workday_cycle("2026-10-05", "2026-10-16")  # 10 working days: Oct 5-9 (5) + Oct 12-16 (5)
    user = {"timezone": "UTC", "workdays": [1, 2, 3, 4, 5]}
    elapsed = compute_elapsed_fraction(cycle, user, [], [], datetime(2026, 10, 9, 12, 0, tzinfo=timezone.utc))
    assert elapsed.elapsed_fraction == D("0.5000")
    assert elapsed.working_days_elapsed == D("5.00")
    assert elapsed.working_days_total == D("10.00")

    out = evaluate_forecast(
        kpi_id="k1",
        direction=Direction.HIGHER,
        aggregation="sum",
        weight=D(100),
        target=D(100),
        actual_to_date=D(40),
        denominator_to_date=None,
        data_points=2,
        elapsed=elapsed,
        settings=DEFAULT_SETTINGS,
    )
    assert out.projected_actual == D("80.0000")
    assert out.projected_attainment == D("80.0000")
    assert out.status is ForecastStatus.AT_RISK


def test_holidays_and_approved_leaves_change_elapsed():
    cycle = _workday_cycle("2026-10-05", "2026-10-16")
    user = {"timezone": "UTC", "workdays": [1, 2, 3, 4, 5]}
    calendar = [
        {"day": date(2026, 10, 7), "kind": "holiday", "expected_fraction": D(0)},
        {"day": date(2026, 10, 14), "kind": "half_day", "expected_fraction": D("0.5")},
    ]
    leaves = [
        # 1 approved full day on Oct 6 + 1 unapproved leave (must be ignored)
        {"start_day": date(2026, 10, 6), "end_day": date(2026, 10, 6), "half_day": False, "status": "approved"},
        {"start_day": date(2026, 10, 8), "end_day": date(2026, 10, 8), "half_day": False, "status": "pending"},
    ]
    # Base 10 weekdays - 1 holiday (Oct 7) - 1 approved leave (Oct 6) - 0.5 half_day (Oct 14) = 7.5 total
    # As of Fri Oct 9: Oct 5 (1), Oct 6 (0 leave), Oct 7 (0 holiday), Oct 8 (1 pending ignored), Oct 9 (1) = 3.0 elapsed
    elapsed = compute_elapsed_fraction(cycle, user, calendar, leaves, date(2026, 10, 9))
    assert elapsed.working_days_total == D("7.50")
    assert elapsed.working_days_elapsed == D("3.00")
    assert elapsed.working_days_remaining == D("4.50")
    assert elapsed.elapsed_fraction == D("0.4000")


def test_below_min_elapsed_or_data_points_gives_not_enough_data():
    cycle = _workday_cycle("2026-10-05", "2026-10-16")
    user = {"timezone": "UTC", "workdays": [1, 2, 3, 4, 5]}

    # 1 working day out of 10 = 0.10 < 0.15 min_elapsed_fraction
    early = compute_elapsed_fraction(cycle, user, [], [], date(2026, 10, 5))
    out_early = evaluate_forecast(
        kpi_id="k1",
        direction=Direction.HIGHER,
        aggregation="sum",
        weight=D(100),
        target=D(100),
        actual_to_date=D(0),
        denominator_to_date=None,
        data_points=3,
        elapsed=early,
        settings=DEFAULT_SETTINGS,
    )
    assert out_early.status is ForecastStatus.NOT_ENOUGH_DATA

    # 50% elapsed but only 1 data point (< 2) and terrible pace -> still NOT_ENOUGH_DATA, never Red
    mid = compute_elapsed_fraction(cycle, user, [], [], date(2026, 10, 9))
    out_few = evaluate_forecast(
        kpi_id="k1",
        direction=Direction.HIGHER,
        aggregation="sum",
        weight=D(100),
        target=D(100),
        actual_to_date=D(1),
        denominator_to_date=None,
        data_points=1,
        elapsed=mid,
        settings=DEFAULT_SETTINGS,
    )
    assert out_few.status is ForecastStatus.NOT_ENOUGH_DATA

    # Missing actual -> NOT_ENOUGH_DATA
    out_missing = evaluate_forecast(
        kpi_id="k1",
        direction=Direction.HIGHER,
        aggregation="sum",
        weight=D(100),
        target=D(100),
        actual_to_date=None,
        denominator_to_date=None,
        data_points=0,
        elapsed=mid,
        settings=DEFAULT_SETTINGS,
    )
    assert out_missing.status is ForecastStatus.NOT_ENOUGH_DATA


def test_overachievement_120_cap_preserved():
    elapsed = compute_elapsed_fraction(_workday_cycle(), {"workdays": [1, 2, 3, 4, 5]}, [], [], date(2026, 10, 9))
    out = evaluate_forecast(
        kpi_id="k1",
        direction=Direction.HIGHER,
        aggregation="sum",
        weight=D(100),
        target=D(100),
        cap_pct=D(120),
        actual_to_date=D(80),  # 80 / 0.5 = 160 projected
        denominator_to_date=None,
        data_points=3,
        elapsed=elapsed,
        settings=DEFAULT_SETTINGS,
    )
    assert out.projected_actual == D("160.0000")
    assert out.raw_projected_attainment == D("160.0000")
    assert out.projected_attainment == D("120.0000")
    assert out.status is ForecastStatus.ON_TRACK


@pytest.mark.parametrize(
    "direction,aggregation,kwargs,actual,denom,expected_status,expected_att",
    [
        # higher_is_better average -> carried current value
        (Direction.HIGHER, "average", dict(target=D(100)), D(85), None, ForecastStatus.AT_RISK, D("85.0000")),
        # higher_is_better count -> projected = 50 / 0.5 = 100
        (Direction.HIGHER, "count", dict(target=D(100)), D(50), None, ForecastStatus.ON_TRACK, D("100.0000")),
        # lower_is_better latest -> carried (target 2, current 2.5 => 80% At risk)
        (Direction.LOWER, "latest", dict(target=D(2)), D("2.5"), None, ForecastStatus.AT_RISK, D("80.0000")),
        # lower_is_better sum -> projected = 2 / 0.5 = 4 vs target 2 => 50% Off track
        (Direction.LOWER, "sum", dict(target=D(2)), D(2), None, ForecastStatus.OFF_TRACK, D("50.0000")),
        # lower_is_better zero actual -> 120% capped On track
        (Direction.LOWER, "sum", dict(target=D(5)), D(0), None, ForecastStatus.ON_TRACK, D("120.0000")),
        # within_range
        (Direction.WITHIN_RANGE, "latest", dict(target=None, range_low=D(4), range_high=D(5), range_tolerance=D(2)), D("4.5"), None, ForecastStatus.ON_TRACK, D("100.0000")),
        (Direction.WITHIN_RANGE, "latest", dict(target=None, range_low=D(4), range_high=D(5), range_tolerance=D(2)), D("2.5"), None, ForecastStatus.OFF_TRACK, D("25.0000")),
        # binary milestone
        (Direction.BINARY, "latest", dict(target=None), D(1), None, ForecastStatus.ON_TRACK, D("100.0000")),
        (Direction.BINARY, "latest", dict(target=None), D(0), None, ForecastStatus.OFF_TRACK, D("0.0000")),
        # percentage_ratio sum (10/20 scaled to 20/40 => 50% vs target 50% => 100% On track)
        (Direction.RATIO, "sum", dict(target=D(50)), D(10), D(20), ForecastStatus.ON_TRACK, D("100.0000")),
        # percentage_ratio average (25/50 carried => 50% vs target 100% => 50% Off track)
        (Direction.RATIO, "average", dict(target=D(100)), D(25), D(50), ForecastStatus.OFF_TRACK, D("50.0000")),
    ],
)
def test_all_directions_and_aggregations(direction, aggregation, kwargs, actual, denom, expected_status, expected_att):
    elapsed = compute_elapsed_fraction(_workday_cycle(), {"workdays": [1, 2, 3, 4, 5]}, [], [], date(2026, 10, 9))
    out = evaluate_forecast(
        kpi_id="k1",
        direction=direction,
        aggregation=aggregation,
        weight=D(100),
        actual_to_date=actual,
        denominator_to_date=denom,
        data_points=2,
        elapsed=elapsed,
        settings=DEFAULT_SETTINGS,
        **kwargs,
    )
    assert out.status is expected_status
    assert out.projected_attainment == expected_att


def test_zero_and_boundary_cases():
    # Cycle not started -> not_enough_data even with data points
    not_started = compute_elapsed_fraction(_workday_cycle("2026-10-12", "2026-10-16"), {"workdays": [1, 2, 3, 4, 5]}, [], [], date(2026, 10, 9))
    assert not not_started.cycle_started
    assert not_started.elapsed_fraction == D(0)

    out_pre = evaluate_forecast(
        kpi_id="k1",
        direction=Direction.HIGHER,
        aggregation="sum",
        weight=D(100),
        target=D(10),
        actual_to_date=D(5),
        denominator_to_date=None,
        data_points=3,
        elapsed=not_started,
        settings=DEFAULT_SETTINGS,
    )
    assert out_pre.status is ForecastStatus.NOT_ENOUGH_DATA

    # Zero elapsed working days (e.g. only weekends or before first workday)
    zero_elapsed = compute_elapsed_fraction(_workday_cycle("2026-10-10", "2026-10-11"), {"workdays": [1, 2, 3, 4, 5]}, [], [], date(2026, 10, 11))
    assert zero_elapsed.working_days_total == D("0.00")
    assert zero_elapsed.elapsed_fraction == D(0)

    # Zero target on higher_is_better: scoring.compute_kpi treats target <= 0 as invalid, handled safely as not_enough_data
    mid = compute_elapsed_fraction(_workday_cycle(), {"workdays": [1, 2, 3, 4, 5]}, [], [], date(2026, 10, 9))
    zero_t_hi = evaluate_forecast(
        kpi_id="k1",
        direction=Direction.HIGHER,
        aggregation="sum",
        weight=D(100),
        target=D(0),
        actual_to_date=D(0),
        denominator_to_date=None,
        data_points=2,
        elapsed=mid,
        settings=DEFAULT_SETTINGS,
    )
    assert zero_t_hi.status is ForecastStatus.NOT_ENOUGH_DATA
    assert "invalid target" in zero_t_hi.explanation["note"]

    # Zero target on lower_is_better: actual 0 => 100% ON_TRACK, actual 3 => 0% OFF_TRACK
    zero_t_lo_ok = evaluate_forecast(
        kpi_id="k1",
        direction=Direction.LOWER,
        aggregation="sum",
        weight=D(100),
        target=D(0),
        actual_to_date=D(0),
        denominator_to_date=None,
        data_points=2,
        elapsed=mid,
        settings=DEFAULT_SETTINGS,
    )
    assert zero_t_lo_ok.status is ForecastStatus.ON_TRACK
    assert zero_t_lo_ok.projected_attainment == D("100.0000")

    zero_t_lo_bad = evaluate_forecast(
        kpi_id="k1",
        direction=Direction.LOWER,
        aggregation="sum",
        weight=D(100),
        target=D(0),
        actual_to_date=D(3),
        denominator_to_date=None,
        data_points=2,
        elapsed=mid,
        settings=DEFAULT_SETTINGS,
    )
    assert zero_t_lo_bad.status is ForecastStatus.OFF_TRACK
    assert zero_t_lo_bad.projected_attainment == D("0.0000")

    # Zero denominator in percentage_ratio -> missing/not_enough_data
    bad_ratio = evaluate_forecast(
        kpi_id="k1",
        direction=Direction.RATIO,
        aggregation="sum",
        weight=D(100),
        target=D(50),
        actual_to_date=D(10),
        denominator_to_date=D(0),
        data_points=2,
        elapsed=mid,
        settings=DEFAULT_SETTINGS,
    )
    assert bad_ratio.projected_actual is None
    assert bad_ratio.status is ForecastStatus.NOT_ENOUGH_DATA


def test_phasing_curves_shift_projections():
    mid = D("0.5")
    assert apply_phasing(mid, "linear") == D("0.5000")
    assert apply_phasing(mid, "back_loaded") < D("0.5000")
    assert apply_phasing(mid, "front_loaded") > D("0.5000")

    # Back-loaded at 50% time expects less than 50% progress so 40/100 projects higher than linear 80%
    p_back = project_actual(direction=Direction.HIGHER, aggregation="sum", actual_to_date=D(40), elapsed_fraction=mid, phasing_curve="back_loaded")
    p_front = project_actual(direction=Direction.HIGHER, aggregation="sum", actual_to_date=D(40), elapsed_fraction=mid, phasing_curve="front_loaded")
    assert p_back.projected_actual > D(80)
    assert p_front.projected_actual < D(80)


def test_classify_status_boundaries():
    s = ForecastSettings(green_threshold=D(95), amber_threshold=D(75), min_elapsed_fraction=D("0.15"), min_data_points=2)
    st1, _ = classify_status(projected_attainment=D(95), elapsed_fraction=D("0.5"), data_points=3, cycle_started=True, settings=s)
    st2, _ = classify_status(projected_attainment=D(75), elapsed_fraction=D("0.5"), data_points=2, cycle_started=True, settings=s)
    st3, _ = classify_status(projected_attainment=D("74.99"), elapsed_fraction=D("0.5"), data_points=2, cycle_started=True, settings=s)
    assert st1 is ForecastStatus.ON_TRACK
    assert st2 is ForecastStatus.AT_RISK
    assert st3 is ForecastStatus.OFF_TRACK
