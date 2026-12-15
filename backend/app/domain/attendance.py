"""Deterministic attendance math + state machine (PRD §8). Pure; the service layer supplies DB-sourced UTC timestamps."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum
from typing import Optional, Sequence
from zoneinfo import ZoneInfo

UTC = timezone.utc
DEFAULT_TARGET_SECONDS = 6 * 3600


class State(str, Enum):
    NOT_STARTED = "not_started"
    WORKING = "working"
    ON_BREAK = "on_break"
    LOGGED_OUT = "logged_out_ended"
    TARGET_MET = "target_met"
    NEEDS_REVIEW = "needs_review"


class InvalidTransition(Exception):
    def __init__(self, state: State, action: str):
        super().__init__(f"cannot '{action}' while {state.value}")
        self.state, self.action = state, action


_T = {
    (State.NOT_STARTED, "start"): State.WORKING, (State.LOGGED_OUT, "start"): State.WORKING,
    (State.NEEDS_REVIEW, "start"): State.WORKING, (State.TARGET_MET, "start"): State.WORKING,  # TARGET_MET->start only if overtime (service-enforced)
    (State.WORKING, "break_start"): State.ON_BREAK, (State.ON_BREAK, "break_end"): State.WORKING,
    (State.WORKING, "end"): State.LOGGED_OUT, (State.ON_BREAK, "end"): State.LOGGED_OUT,
}


def next_state(state: State, action: str) -> State:
    try:
        return _T[(state, action)]
    except KeyError:
        raise InvalidTransition(state, action) from None


@dataclass(frozen=True)
class Seg:
    kind: str                     # 'work' | 'break'
    start: datetime
    end: Optional[datetime]       # None => open


@dataclass(frozen=True)
class Totals:
    work: int
    brk: int
    gap: int
    overtime: int
    stale: bool
    uncertain: int                # seconds after last confirmed heartbeat: flagged, never counted
    net: int                      # work + adjustments (floored at 0)


def _secs(a: datetime, b: datetime) -> int:
    return max(0, int((b - a).total_seconds()))


def compute_totals(segs: Sequence[Seg], *, now: datetime, window_start: datetime, window_end: datetime,
                   target: int, overtime_enabled: bool = False, last_heartbeat: Optional[datetime] = None,
                   stale_after: Optional[int] = None, adjustment_seconds: int = 0) -> Totals:
    """Sum valid WORKING segments clipped to the workday window. An open work segment whose heartbeat is stale
    only counts up to the last confirmed heartbeat; the remainder is reported as `uncertain` (ATT-09)."""
    work = brk = uncertain = 0
    stale = False
    spans: list[tuple[datetime, datetime]] = []
    for s in sorted(segs, key=lambda x: x.start):
        end = s.end if s.end is not None else now
        if s.end is None and s.kind == "work" and last_heartbeat is not None and stale_after is not None:
            hb = max(last_heartbeat, s.start)
            if (now - hb).total_seconds() > stale_after:
                stale, uncertain, end = True, uncertain + _secs(hb, now), hb
        a, b = max(s.start, window_start), min(end, window_end)
        if b <= a:
            continue
        spans.append((a, b))
        if s.kind == "work":
            work += _secs(a, b)
        else:
            brk += _secs(a, b)
    gap = sum(_secs(spans[i][1], spans[i + 1][0]) for i in range(len(spans) - 1))
    net = max(0, work + adjustment_seconds)
    ot = max(0, net - target) if overtime_enabled else 0
    if not overtime_enabled:
        net = min(net, target)                     # never display/store beyond target when overtime is disabled
    return Totals(work, brk, gap, ot, stale, uncertain, net)


def target_reached_at(closed_work_seconds: int, open_start: datetime, target: int) -> datetime:
    """Exact instant an open work segment started at open_start hits `target` net seconds."""
    return open_start + timedelta(seconds=max(0, target - closed_work_seconds))


def derive_state(*, open_kind: Optional[str], has_segments: bool, target_met: bool, flags: Sequence[str]) -> State:
    if open_kind == "work":
        return State.WORKING
    if open_kind == "break":
        return State.ON_BREAK
    if flags:
        return State.NEEDS_REVIEW
    if target_met:
        return State.TARGET_MET
    return State.LOGGED_OUT if has_segments else State.NOT_STARTED


def workday_for(ts: datetime, tz: str, cutoff: time = time(0, 0)) -> date:
    """Workday a UTC instant belongs to, given org timezone and cut-off (e.g. 04:00 => 01:00 still belongs to the previous day)."""
    local = ts.astimezone(ZoneInfo(tz))
    return (local - timedelta(hours=cutoff.hour, minutes=cutoff.minute)).date()


def workday_window(day: date, tz: str, cutoff: time = time(0, 0)) -> tuple[datetime, datetime]:
    z = ZoneInfo(tz)
    start = datetime.combine(day, cutoff, tzinfo=z).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), cutoff, tzinfo=z).astimezone(UTC)   # DST-safe: local wall-clock, then to UTC
    return start, end


def is_scheduled_workday(day: date, workdays: Sequence[int], calendar_kind: Optional[str], on_approved_leave: bool = False) -> bool:
    if on_approved_leave or calendar_kind in ("holiday", "weekly_off"):
        return False
    if calendar_kind == "working_override":
        return True
    return day.isoweekday() in workdays
