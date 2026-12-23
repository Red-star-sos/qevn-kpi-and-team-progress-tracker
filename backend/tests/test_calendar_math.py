from datetime import date

from app.domain.calendar_math import build_month, month_bounds


def test_month_totals_and_statuses():
    first, last = month_bounds("2026-12")
    today = date(2026, 12, 10)                       # Thursday
    cal = {date(2026, 12, 3): ("holiday", 0.0), date(2026, 12, 8): ("half_day", 0.5)}
    leave = {date(2026, 12, 4): False}
    act = {
        date(2026, 12, 1): {"worked": True, "net_seconds": 21600, "break_seconds": 600},
        date(2026, 12, 2): {"worked": True, "net_seconds": 21000},
        date(2026, 12, 8): {"worked": True, "net_seconds": 10800},
        date(2026, 12, 10): {"worked": True, "open": True, "net_seconds": 3600},
    }
    days, t = build_month(first, last, today, [1, 2, 3, 4, 5], cal, leave, act, 21600)
    by = {d["date"]: d for d in days}
    assert by["2026-12-01"]["status"] == "present"
    assert by["2026-12-03"]["status"] == "holiday"
    assert by["2026-12-04"]["status"] == "leave"
    assert by["2026-12-05"]["status"] == "weekend"
    assert by["2026-12-07"]["status"] == "absent"
    assert by["2026-12-08"]["status"] == "half_day"
    assert by["2026-12-09"]["status"] == "absent"
    assert by["2026-12-10"]["status"] == "in_progress" and by["2026-12-10"]["is_today"]
    assert by["2026-12-11"]["status"] == "upcoming"
    # counted: Dec 1,2,7,8(0.5),9,10 -> 5.5 ; present: 1,2,8(0.5),10 -> 3.5 ; absent: 7,9
    assert t["working_days"] == 5.5 and t["present_days"] == 3.5 and t["absent_days"] == 2
    assert t["leave_days"] == 1 and t["holiday_days"] == 1
    assert t["attendance_percentage"] == round(3.5 / 5.5 * 100, 1)


def test_no_elapsed_working_days():
    first, last = month_bounds("2027-01")
    _, t = build_month(first, last, date(2026, 12, 20), [1, 2, 3, 4, 5], {}, {}, {}, 21600)
    assert t["no_elapsed_working_days"] and t["attendance_percentage"] == 100.0 and t["note"]


def test_days_before_joining_are_not_absent():
    from datetime import date
    from app.domain.calendar_math import build_month
    days, t = build_month(date(2026, 12, 1), date(2026, 12, 31), date(2026, 12, 23), [1, 2, 3, 4, 5], {}, {}, {}, 21600, active_from=date(2026, 12, 23))
    st = {d["date"]: d["status"] for d in days}
    assert st["2026-12-22"] == "not_joined" and st["2026-12-23"] == "in_progress"
    assert t["absent_days"] == 0 and t["working_days"] == 0 and t["no_elapsed_working_days"]
