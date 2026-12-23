'use client';
import { useCallback, useEffect, useState } from 'react';
import { apiFetch, fmtSeconds } from '../lib/api';

export type CalDay = {
  date: string; weekday: number; status: string; is_today: boolean; scheduled: boolean; expected_seconds: number;
  net_seconds: number; break_seconds: number; check_in?: string | null; check_out?: string | null;
  segments?: { kind: string; break_type: string | null; reason: string | null; started_at: string; ended_at: string | null; duration_seconds: number }[];
  corrections?: { id: string; delta_work_seconds: number; reason: string; status: string }[];
};
export type CalData = {
  month: string; timezone: string; schedule: { work_start_time: string; work_end_time: string; target_seconds: number; personal: boolean };
  days: CalDay[];
  totals: { working_days: number; present_days: number; absent_days: number; leave_days: number; holiday_days: number; total_net_seconds: number; total_break_seconds: number; attendance_percentage: number; note?: string | null };
};

const STATUS: Record<string, { label: string; cls: string }> = {
  present: { label: 'Present', cls: 'present' }, absent: { label: 'Absent', cls: 'absent' }, leave: { label: 'Leave', cls: 'leave' },
  half_day: { label: 'Half day', cls: 'leave' }, holiday: { label: 'Holiday', cls: 'off' }, weekend: { label: 'Weekend', cls: 'off' },
  not_joined: { label: 'Before joining', cls: 'off' }, ended: { label: 'Ended', cls: 'off' },
  upcoming: { label: 'Upcoming', cls: 'upcoming' }, in_progress: { label: 'In progress', cls: 'progress' },
};

function monthShift(m: string, delta: number) {
  const [y, mo] = m.split('-').map(Number);
  const d = new Date(Date.UTC(y, mo - 1 + delta, 1));
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}`;
}
function fmtTime(iso?: string | null, tz?: string) {
  if (!iso) return '—';
  return new Date(iso).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', timeZone: tz });
}
export function fmt12(hhmm: string) {
  const [h, m] = hhmm.split(':').map(Number);
  return `${((h + 11) % 12) + 1}:${String(m).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`;
}

/** Reusable month calendar. Pass `userId` to view someone else's (admin / scoped manager). */
export default function AttendanceCalendar({ userId, initialData, onLoaded }: { userId?: string; initialData?: CalData | null; onLoaded?: (d: CalData) => void }) {
  const [month, setMonth] = useState(() => initialData?.month || new Date().toISOString().slice(0, 7));
  const [data, setData] = useState<CalData | null>(initialData || null);
  const [sel, setSel] = useState<string | null>(null);
  const [err, setErr] = useState('');
  const [loading, setLoading] = useState(false);

  const load = useCallback(async (m: string) => {
    setLoading(true); setErr('');
    try {
      const q = new URLSearchParams({ month: m });
      if (userId) q.set('user_id', userId);
      const d = await apiFetch<CalData>(`/attendance/calendar?${q}`);
      setData(d); onLoaded?.(d);
    } catch (e: any) { setErr(e.message || 'Could not load calendar.'); }
    finally { setLoading(false); }
  }, [userId, onLoaded]);

  useEffect(() => { load(month); }, [month, userId]);  // eslint-disable-line react-hooks/exhaustive-deps

  const monthLabel = new Date(`${month}-01T00:00:00Z`).toLocaleDateString('en-US', { month: 'long', year: 'numeric', timeZone: 'UTC' });
  const lead = data?.days.length ? data.days[0].weekday - 1 : 0;
  const selected = data?.days.find((d) => d.date === sel) || null;
  const t = data?.totals;

  return (
    <section className="panel att-cal" aria-busy={loading}>
      <div className="panelhead" style={{ alignItems: 'center' }}>
        <div><h2 style={{ margin: 0 }}>Attendance Calendar</h2>
          {data && <p style={{ margin: 0 }}>Schedule {fmt12(data.schedule.work_start_time)} – {fmt12(data.schedule.work_end_time)} · target {fmtSeconds(data.schedule.target_seconds)}</p>}</div>
        <div className="btn-row">
          <button className="secondary smallbtn" onClick={() => setMonth(monthShift(month, -1))} aria-label="Previous month">← Prev</button>
          <strong style={{ minWidth: 130, textAlign: 'center' }}>{monthLabel}</strong>
          <button className="secondary smallbtn" onClick={() => setMonth(monthShift(month, 1))} aria-label="Next month">Next →</button>
        </div>
      </div>
      {err && <div className="errorbox" role="alert"><span>{err}</span></div>}
      {t && (
        <div className="att-cal-summary">
          <div><b>{t.present_days}</b><small>Present days</small></div>
          <div><b>{t.absent_days}</b><small>Absent days</small></div>
          <div><b>{t.working_days}</b><small>Working days</small></div>
          <div><b>{fmtSeconds(t.total_net_seconds)}</b><small>Total hours</small></div>
          <div className="pct"><b>{t.attendance_percentage}%</b><small>{t.note || 'Monthly attendance'}</small></div>
        </div>
      )}
      {!data ? <div className="skel-card" style={{ height: 220 }} /> : (
        <>
          <div className="att-cal-grid" role="grid" aria-label={`Attendance for ${monthLabel}`}>
            {['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((d) => <div key={d} className="att-cal-dow" role="columnheader">{d}</div>)}
            {Array.from({ length: lead }).map((_, i) => <div key={`b${i}`} />)}
            {data.days.map((d) => {
              const st = STATUS[d.status] || STATUS.upcoming;
              return (
                <button key={d.date} type="button" role="gridcell" className={`att-day ${st.cls} ${d.is_today ? 'today' : ''} ${sel === d.date ? 'sel' : ''}`}
                  onClick={() => setSel(sel === d.date ? null : d.date)} aria-label={`${d.date}: ${st.label}`} aria-pressed={sel === d.date}>
                  <span className="n">{Number(d.date.slice(8))}</span>
                  <span className="b">{st.label}</span>
                </button>
              );
            })}
          </div>
          <div className="att-cal-legend">
            {[['present', 'Present'], ['absent', 'Absent'], ['leave', 'Leave / Half-day'], ['off', 'Holiday / Weekend'], ['upcoming', 'Upcoming'], ['progress', 'Today / In progress']].map(([c, l]) => (
              <span key={c}><i className={`dot ${c}`} /> {l}</span>
            ))}
          </div>
          {selected && (
            <div className="att-day-detail">
              <strong>{new Date(`${selected.date}T00:00:00Z`).toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', timeZone: 'UTC' })}</strong>
              <span className="pill">{(STATUS[selected.status] || STATUS.upcoming).label}</span>
              <div className="att-cal-summary" style={{ marginTop: 8 }}>
                <div><b>{fmtTime(selected.check_in, data.timezone)}</b><small>Check-in</small></div>
                <div><b>{fmtTime(selected.check_out, data.timezone)}</b><small>Check-out</small></div>
                <div><b>{fmtSeconds(selected.net_seconds)}</b><small>Net work</small></div>
                <div><b>{fmtSeconds(selected.break_seconds)}</b><small>Break</small></div>
              </div>
              {selected.segments?.length ? (
                <table style={{ marginTop: 8 }}>
                  <thead><tr><th>Type</th><th>From</th><th>To</th><th>Duration</th><th>Reason</th></tr></thead>
                  <tbody>{selected.segments.map((sg, i) => (
                    <tr key={i}><td>{sg.kind === 'break' ? `Break${sg.break_type ? ` (${sg.break_type})` : ''}` : 'Work'}</td>
                      <td>{fmtTime(sg.started_at, data.timezone)}</td><td>{sg.ended_at ? fmtTime(sg.ended_at, data.timezone) : 'Running'}</td>
                      <td>{fmtSeconds(sg.duration_seconds)}</td><td>{sg.reason || '—'}</td></tr>))}</tbody>
                </table>
              ) : <p className="muted" style={{ marginBottom: 0 }}>No work or break segments recorded.</p>}
              {!!selected.corrections?.length && <p style={{ marginBottom: 0 }}>Corrections: {selected.corrections.map((c) => `${Math.round(c.delta_work_seconds / 60)} min (${c.status})`).join(', ')}</p>}
            </div>
          )}
        </>
      )}
    </section>
  );
}
