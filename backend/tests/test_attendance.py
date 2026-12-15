from datetime import date, datetime, timedelta, timezone, time
import pytest
from app.domain.attendance import *

UTC = timezone.utc
T0 = datetime(2026, 12, 14, 4, 0, tzinfo=UTC)
H = lambda h=0, m=0: timedelta(hours=h, minutes=m)
WS, WE = workday_window(date(2026, 12, 14), "UTC")
T = 21600

def totals(segs, now, **k): return compute_totals(segs, now=now, window_start=WS, window_end=WE, target=T, **k)

# AC-06: 2h work, 30m break, 4h work => net 6h, break 30m, target met
def test_ac06_break_excluded():
    s = [Seg("work", T0, T0 + H(2)), Seg("break", T0 + H(2), T0 + H(2, 30)), Seg("work", T0 + H(2, 30), T0 + H(6, 30))]
    t = totals(s, T0 + H(7))
    assert (t.net, t.brk, t.gap) == (21600, 1800, 0)
    assert derive_state(open_kind=None, has_segments=True, target_met=t.net >= T, flags=[]) is State.TARGET_MET

# AC-07: 2h, logout 1h, 4h => net 6h, gap excluded, two segments
def test_ac07_logout_gap_excluded():
    s = [Seg("work", T0, T0 + H(2)), Seg("work", T0 + H(3), T0 + H(7))]
    t = totals(s, T0 + H(8))
    assert (t.net, t.gap, len(s)) == (21600, 3600, 2)

# AC-08 (math side): overlapping intervals can't be double counted by construction (DB exclusion constraint); open seg counts once
def test_open_segment_counts_to_now_once():
    assert totals([Seg("work", T0, None)], T0 + H(1)).net == 3600

# AC-09: stale heartbeat => count only to last confirmed heartbeat, flag uncertainty, do not invent time
def test_ac09_stale_not_counted():
    t = totals([Seg("work", T0, None)], T0 + H(5), last_heartbeat=T0 + H(1), stale_after=300)
    assert t.net == 3600 and t.stale and t.uncertain == 4 * 3600

def test_fresh_heartbeat_counts_to_now():
    t = totals([Seg("work", T0, None)], T0 + H(1), last_heartbeat=T0 + H(1) - timedelta(seconds=30), stale_after=300)
    assert t.net == 3600 and not t.stale

def test_overtime_separate_and_cap_when_disabled():
    s = [Seg("work", T0, T0 + H(7))]
    assert totals(s, T0 + H(8), overtime_enabled=True).overtime == 3600
    d = totals(s, T0 + H(8), overtime_enabled=False)
    assert d.net == T and d.overtime == 0

def test_target_reached_exact_instant():
    assert target_reached_at(2 * 3600, T0, T) == T0 + H(4)

def test_adjustment_applies_without_touching_segments():
    t = totals([Seg("work", T0, T0 + H(5))], T0 + H(6), adjustment_seconds=1800)
    assert t.work == 18000 and t.net == 19800

def test_state_machine():
    assert next_state(State.NOT_STARTED, "start") is State.WORKING
    assert next_state(State.WORKING, "break_start") is State.ON_BREAK
    assert next_state(State.ON_BREAK, "break_end") is State.WORKING
    for st, act in [(State.NOT_STARTED, "break_start"), (State.LOGGED_OUT, "end"), (State.WORKING, "break_end"), (State.WORKING, "start")]:
        with pytest.raises(InvalidTransition): next_state(st, act)

def test_derive_state_priority():
    assert derive_state(open_kind="work", has_segments=True, target_met=False, flags=["stale_session"]) is State.WORKING
    assert derive_state(open_kind=None, has_segments=True, target_met=True, flags=["stale_session"]) is State.NEEDS_REVIEW
    assert derive_state(open_kind=None, has_segments=False, target_met=False, flags=[]) is State.NOT_STARTED

# midnight / timezone boundary (client clock irrelevant: only UTC instants + tz)
def test_workday_timezone_and_cutoff():
    ts = datetime(2026, 12, 14, 20, 30, tzinfo=UTC)                       # 02:00 on 15 Dec in Asia/Kolkata (+05:30)
    assert workday_for(ts, "Asia/Kolkata") == date(2026, 12, 15)
    assert workday_for(ts, "Asia/Kolkata", time(4, 0)) == date(2026, 12, 14)   # 04:00 cut-off keeps 02:00 on the previous workday
    s, e = workday_window(date(2026, 12, 15), "Asia/Kolkata")
    assert s == datetime(2026, 12, 14, 18, 30, tzinfo=UTC) and e - s == H(24)

def test_dst_day_is_23_hours():
    s, e = workday_window(date(2026, 3, 8), "America/New_York")
    assert e - s == H(23)

def test_segment_clipped_at_boundary():
    ws, we = workday_window(date(2026, 12, 14), "UTC")
    t = compute_totals([Seg("work", we - H(1), we + H(3))], now=we + H(4), window_start=ws, window_end=we, target=T)
    assert t.net == 3600

def test_calendar_rules():
    mon = date(2026, 12, 14); sat = date(2026, 12, 19)
    assert is_scheduled_workday(mon, [1, 2, 3, 4, 5], None)
    assert not is_scheduled_workday(sat, [1, 2, 3, 4, 5], None)
    assert not is_scheduled_workday(mon, [1, 2, 3, 4, 5], "holiday")
    assert not is_scheduled_workday(mon, [1, 2, 3, 4, 5], None, on_approved_leave=True)
    assert is_scheduled_workday(sat, [1, 2, 3, 4, 5], "working_override")
