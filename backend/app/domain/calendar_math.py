"""Pure month-calendar classification for attendance (no I/O, unit-testable)."""
from __future__ import annotations

import calendar as _cal
from datetime import date, timedelta
from typing import Any, Mapping, Optional, Sequence


def month_bounds(month: str) -> tuple[date, date]:
    y, m = month.split("-")
    y, m = int(y), int(m)
    if not (1 <= m <= 12 and 1970 <= y <= 2200):
        raise ValueError("month must be YYYY-MM")
    return date(y, m, 1), date(y, m, _cal.monthrange(y, m)[1])


def build_month(
    first: date,
    last: date,
    today: date,
    workdays: Sequence[int],
    calendar_days: Mapping[date, tuple[str, float]],     # day -> (kind, expected_fraction)
    leave: Mapping[date, bool],                            # day -> is_half_day
    activity: Mapping[date, Mapping[str, Any]],            # day -> {worked: bool, open: bool, net_seconds, break_seconds}
    target_seconds: int,
    active_from: Optional[date] = None,                    # first day the person counts (join/start date); earlier days are `not_joined`
    active_to: Optional[date] = None,                      # last day they count (end date); later days are `ended`
) -> tuple[list[dict], dict]:
    days: list[dict] = []
    working = present = leave_days = holidays = 0.0
    absent = 0
    total_net = total_brk = 0
    d = first
    while d <= last:
        cal = calendar_days.get(d)
        kind = cal[0] if cal else None
        act = activity.get(d) or {}
        worked = bool(act.get("worked"))
        is_open = bool(act.get("open"))
        net = int(act.get("net_seconds") or 0)
        brk = int(act.get("break_seconds") or 0)
        on_leave_full = d in leave and not leave[d]
        on_leave_half = d in leave and leave[d]
        if kind == "holiday":
            scheduled = False
        elif kind == "working_override":
            scheduled = True
        elif kind == "weekly_off":
            scheduled = False
        else:
            scheduled = d.isoweekday() in workdays
        fraction = 1.0
        if kind == "half_day":
            fraction = min(fraction, float((cal[1] if cal else 0.5) or 0.5))
        if on_leave_half:
            fraction = min(fraction, 0.5)
        outside = "not_joined" if (active_from and d < active_from) else "ended" if (active_to and d > active_to) else None
        if outside:
            scheduled = False
            on_leave_full = on_leave_half = False
        expected = int(target_seconds * fraction) if scheduled and not on_leave_full else 0

        if outside and not worked and not is_open:
            status = outside
        elif kind == "holiday":
            status = "holiday"
        elif on_leave_full:
            status = "leave"
        elif not scheduled:
            status = "weekend" if kind in (None, "weekly_off") else "holiday"
        elif d > today:
            status = "upcoming"
        elif d == today and is_open:
            status = "in_progress"
        elif worked:
            status = "half_day" if fraction < 1.0 else "present"
        elif d == today:
            status = "in_progress"
        else:
            status = "absent"
        if worked and status in ("weekend", "holiday", "leave"):
            pass  # worked on a non-working day: shown by status, never penalised, not counted as a working day

        counted = scheduled and not on_leave_full and d <= today and (d < today or worked or is_open)
        if counted:
            working += fraction
            if worked:
                present += fraction
            elif d < today:
                absent += 1
        if on_leave_full and d <= today:
            leave_days += 1
        if kind == "holiday" and d <= today:
            holidays += 1
        total_net += net
        total_brk += brk
        days.append({
            "date": d.isoformat(), "weekday": d.isoweekday(), "status": status, "is_today": d == today, "scheduled": scheduled,
            "expected_seconds": expected, "net_seconds": net, "break_seconds": brk, "calendar_kind": kind,
            "leave": ("half" if on_leave_half else "full") if d in leave else None,
        })
        d += timedelta(days=1)
    pct: Optional[float] = round(present / working * 100, 1) if working > 0 else None
    totals = {
        "working_days": working, "present_days": present, "absent_days": absent, "leave_days": leave_days, "holiday_days": holidays,
        "total_net_seconds": total_net, "total_break_seconds": total_brk,
        "attendance_percentage": pct if pct is not None else 100.0,
        "no_elapsed_working_days": working == 0,
        "note": "No elapsed working days" if working == 0 else None,
    }
    return days, totals
