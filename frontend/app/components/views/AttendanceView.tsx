'use client';
import AttendanceCalendar, { fmt12 } from '../AttendanceCalendar';
import { useEffect, useState } from 'react';
import { apiFetch, ApiError, fmtDateTime, fmtSeconds, fmtShortHours, getDeviceId, statusLabel } from '../../lib/api';
import Skeleton from '../Skeleton';
import type { AttendanceToday, DashboardSummary, MeResponse } from '../../lib/types';
import BreakReasonModal from '../BreakReasonModal';

type Props = { me: MeResponse | null };

export default function AttendanceView({ me }: Props) {
  const [firstLoad, setFirstLoad] = useState(true);
  const [tab, setTab] = useState<'timer' | 'calendar' | 'ledger' | 'corrections' | 'leaves'>('timer');
  const [today, setToday] = useState<AttendanceToday | null>(null);
  const [ledger, setLedger] = useState<any>(null);
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [leaves, setLeaves] = useState<any[]>([]);
  const [breakModalOpen, setBreakModalOpen] = useState(false);
  const [transferPrompt, setTransferPrompt] = useState(false);
  const [tickNow, setTickNow] = useState(Date.now());
  const [syncOffsetMs, setSyncOffsetMs] = useState(0);
  const [offline, setOffline] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [notice, setNotice] = useState('');

  const [myCorrections, setMyCorrections] = useState<any[]>([]);

  // Correction form
  const [corrDay, setCorrDay] = useState(new Date().toISOString().slice(0, 10));
  const [corrMinutes, setCorrMinutes] = useState(30);
  const [corrReason, setCorrReason] = useState('');
  const [corrStart, setCorrStart] = useState('');
  const [corrEnd, setCorrEnd] = useState('');

  // Leave form
  const [leaveStart, setLeaveStart] = useState(new Date().toISOString().slice(0, 10));
  const [leaveEnd, setLeaveEnd] = useState(new Date().toISOString().slice(0, 10));
  const [leaveHalf, setLeaveHalf] = useState(false);

  const tz = today?.timezone || me?.user?.timezone;

  async function load() {
    setErr('');
    try {
      const [t, l, lv, sum] = await Promise.all([
        apiFetch<AttendanceToday>('/attendance/today'),
        apiFetch('/attendance/ledger'),
        apiFetch<any[]>('/admin/leaves').catch(() => []),
        apiFetch<DashboardSummary>('/reports/dashboard-summary').catch(() => null),
      ]);
      setToday(t);
      setLedger(l);
      setSummary(sum);
      setLeaves(Array.isArray(lv) ? lv : []);
      apiFetch('/attendance/corrections/mine').then((r: any) => setMyCorrections(Array.isArray(r) ? r : (r?.corrections || []))).catch(() => {});
      if (t?.server_time) {
        setSyncOffsetMs(new Date(t.server_time).getTime() - Date.now());
      }
      setOffline(false);
    } catch (e: any) {
      setErr(e.message || 'Could not load attendance');
    }
  }

  useEffect(() => {
    if (!me) return;
    Promise.resolve(load()).finally(() => setFirstLoad(false));
  }, [me?.user?.user_id]);

  useEffect(() => {
    function onRealtime(ev: Event) {
      const detail = (ev as CustomEvent).detail || {};
      const type = String(detail.type || '');
      if (type.startsWith('attendance.')) {
        load().catch(() => {});
      }
    }
    window.addEventListener('qevn:realtime', onRealtime);
    return () => window.removeEventListener('qevn:realtime', onRealtime);
  }, [me?.user?.user_id]);

  // Display tick + periodic heartbeat while active
  useEffect(() => {
    const secTimer = setInterval(() => setTickNow(Date.now()), 1000);
    return () => clearInterval(secTimer);
  }, []);

  useEffect(() => {
    if (!today || !['working', 'on_break'].includes(today.state)) return;
    const hbTimer = setInterval(async () => {
      try {
        const res = await apiFetch<AttendanceToday>('/attendance/heartbeat', {
          method: 'POST',
          idempotent: false,
          body: { device_id: getDeviceId() },
        });
        setToday(res);
        setOffline(false);
      } catch {
        setOffline(true);
      }
    }, 60000);
    return () => clearInterval(hbTimer);
  }, [today?.state]);

  async function doAction(action: string, extra: Record<string, any> = {}) {
    setBusy(true);
    setErr('');
    setNotice('');
    setTransferPrompt(false);
    try {
      const res = await apiFetch<AttendanceToday>(`/attendance/${action}`, {
        method: 'POST',
        body: { device_id: getDeviceId(), ...extra },
      });
      setToday(res);
      const l = await apiFetch('/attendance/ledger');
      setLedger(l);
      setNotice(`Timer updated: ${statusLabel(res.state)}.`);
    } catch (e: any) {
      if (e instanceof ApiError && e.code === 'ACTIVE_ON_OTHER_DEVICE') {
        setTransferPrompt(true);
      }
      setErr(e.message || 'Attendance action failed');
    } finally {
      setBusy(false);
    }
  }

  async function submitCorrection(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr('');
    try {
      await apiFetch('/attendance/corrections', {
        method: 'POST',
        body: {
          workday: corrDay,
          delta_work_seconds: Math.round(Number(corrMinutes) * 60),
          reason: corrReason.trim(),
          proposed_start: corrStart ? new Date(corrStart).toISOString() : null,
          proposed_end: corrEnd ? new Date(corrEnd).toISOString() : null,
        },
      });
      setCorrReason('');
      setCorrStart('');
      setCorrEnd('');
      setNotice('Correction request routed to your manager/HR for approval.');
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function submitLeave(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr('');
    try {
      await apiFetch('/admin/leaves', {
        method: 'POST',
        body: { start_day: leaveStart, end_day: leaveEnd, half_day: leaveHalf },
      });
      setNotice('Leave request submitted.');
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  // Live presentation-only delta since server snapshot (server remains authoritative)
  const liveDelta =
    today?.state === 'working' && today.server_time
      ? Math.max(0, Math.floor((tickNow + syncOffsetMs - new Date(today.server_time).getTime()) / 1000))
      : 0;
  const displayNet = today
    ? today.policy?.overtime_enabled
      ? today.net_seconds + liveDelta
      : Math.min(today.target_seconds, today.net_seconds + liveDelta)
    : 0;
  const displayRem = today ? Math.max(0, today.target_seconds - displayNet) : 21600;

  const ringCircumference = 2 * Math.PI * 74;
  const targetSecs = today?.target_seconds || 21600;
  const ringOffset = ringCircumference * (1 - Math.min(1, displayNet / Math.max(1, targetSecs)));
  const segs = today?.segments || [];
  const timelineSpanMs = (() => {
    if (!segs.length) return { start: 0, end: 1 };
    const s0 = new Date(segs[0].started_at).getTime();
    const sLast = Math.max(
      tickNow + syncOffsetMs,
      ...segs.map((sg) => new Date(sg.ended_at || today?.server_time || sg.started_at).getTime()),
    );
    return { start: s0, end: Math.max(s0 + 60000, sLast) };
  })();
  const weekly = summary?.weekly_attendance;
  const weeklyMaxSecs = weekly ? Math.max(weekly.daily_target_seconds * 1.25, ...weekly.days.map((d) => d.net_seconds), 3600) : 28800;

  if (firstLoad) return <Skeleton rows={5} label="Loading" />;
  return (
    <>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 16 }}>
        <div className="tabs" style={{ marginBottom: 0, borderBottom: 0, paddingBottom: 0 }}>
          <button className={`tab ${tab === 'timer' ? 'active' : ''}`} onClick={() => setTab('timer')}>Timeline & Weekly Hours</button>
          <button className={`tab ${tab === 'calendar' ? 'active' : ''}`} onClick={() => setTab('calendar')}>Monthly Calendar</button>
          <button className={`tab ${tab === 'ledger' ? 'active' : ''}`} onClick={() => setTab('ledger')}>Segments & Events Ledger</button>
          <button className={`tab ${tab === 'corrections' ? 'active' : ''}`} onClick={() => setTab('corrections')}>Corrections & Adjustments</button>
          <button className={`tab ${tab === 'leaves' ? 'active' : ''}`} onClick={() => setTab('leaves')}>Leave Requests</button>
        </div>
        <button type="button" className="secondary smallbtn" onClick={() => setTab('corrections')}>
          Request correction
        </button>
      </div>

      {today?.active_device_id && today.active_device_id !== getDeviceId() && today.state === 'working' && !transferPrompt && (
        <div className="warnbox" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, marginBottom: 8, padding: '10px 14px' }}>
          <span style={{ fontSize: 13 }}>⚡ Your work timer is active on another tab or device.</span>
          <button type="button" className="primary smallbtn" disabled={busy} onClick={() => doAction('work/start', { transfer: true })}>
            Transfer Active Session to This Tab
          </button>
        </div>
      )}
      {offline && <div className="warnbox">Connection interrupted — reconnecting. Uncertain time is never guessed as work.</div>}
      {err && <div className="errorbox" role="alert"><span>{err}</span><button onClick={() => setErr('')}>×</button></div>}
      {notice && <div className="hint"><span>{notice}</span><button className="secondary smallbtn" onClick={() => setNotice('')}>Dismiss</button></div>}

      {tab === 'timer' && (
        <>
          <section className="panel attendance">
            <div className="panelhead">
              <div>
                <h2>Workday {today?.workday || '—'} · Net Working Time</h2>
                <p>Server-authoritative UTC tracking · Timezone: {tz || 'UTC'} · Schedule {fmt12(today?.policy?.work_start_time || '10:00')} – {fmt12(today?.policy?.work_end_time || '18:00')} · Day status: {statusLabel(today?.day_kind || 'scheduled')}</p>
              </div>
              <div className="btn-row">
                <span className={`pill ${today?.state === 'needs_review' ? 'bad' : today?.state === 'on_break' ? 'warn' : ''}`}>
                  {statusLabel(today?.state || 'not_started')}
                </span>
                <button className="secondary smallbtn" disabled={busy} onClick={() => doAction('heartbeat')}>Sync Heartbeat</button>
              </div>
            </div>

            {today?.flags?.length ? (
              <div className="warnbox">
                Review flags on this workday: <strong>{today.flags.join(', ')}</strong>. Uncertain seconds: {fmtSeconds(today.uncertain_seconds)}. Request a correction if needed.
              </div>
            ) : null}

            <div className="timer large">
              <div className="ring-svg-box" style={{ width: 148, height: 148 }}>
                <svg viewBox="0 0 180 180" style={{ width: 148, height: 148 }} aria-hidden="true">
                  <circle cx="90" cy="90" r="74" strokeWidth="12" fill="none" className="ring-svg-track" />
                  <circle
                    cx="90"
                    cy="90"
                    r="74"
                    strokeWidth="12"
                    strokeLinecap="round"
                    fill="none"
                    strokeDasharray={ringCircumference.toFixed(1)}
                    strokeDashoffset={ringOffset.toFixed(1)}
                    className={`ring-svg-fill ${displayRem === 0 ? 'met' : ''}`}
                  />
                </svg>
                <div className="ring-svg-center">
                  <b style={{ fontSize: 20 }}>{fmtSeconds(displayNet)}</b>
                  <small>of {fmtShortHours(targetSecs)}</small>
                </div>
              </div>
              <div style={{ display: 'grid', gap: 5, flex: 1, minWidth: 220 }}>
                <strong>{displayRem === 0 ? 'Daily Target Met' : `${fmtShortHours(displayRem)} remaining to reach target`}</strong>
                <div style={{ fontSize: 12.5, color: 'var(--muted)' }}>
                  Net work: <strong className="mono">{fmtShortHours(displayNet)}</strong> · Break: <strong className="mono">{fmtShortHours(today?.break_seconds)}</strong> · Gaps: {fmtShortHours(today?.gap_seconds)}
                  {today?.policy?.overtime_enabled ? ` · Overtime: ${fmtShortHours(today?.overtime_seconds)}` : ''}
                </div>
                <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                  Current segment: {today?.current_segment_kind ? `${today.current_segment_kind} (${today.current_break_type || 'active'}) since ${fmtDateTime(today.current_segment_started_at, tz)}` : 'None open'} · Device: {today?.active_device_id || getDeviceId()}
                </div>
              </div>
            </div>

            {/* Today's Segmented Timeline Bar */}
            <div style={{ marginTop: 14, paddingTop: 14, borderTop: '1px solid var(--line)' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 8, fontSize: 12 }}>
                <strong>Today’s work & break timeline</strong>
                <span style={{ color: 'var(--muted)' }}>{segs.length} recorded segment{segs.length === 1 ? '' : 's'}</span>
              </div>
              {segs.length === 0 ? (
                <div style={{ fontSize: 12, color: 'var(--muted)', padding: '8px 0' }}>Start work to record your first server-timestamped segment.</div>
              ) : (
                <>
                  <div className="timeline-bar" role="img" aria-label="Today's attendance timeline">
                    {segs.map((sg) => {
                      const sMs = new Date(sg.started_at).getTime();
                      const eMs = sg.ended_at ? new Date(sg.ended_at).getTime() : Math.max(sMs, tickNow + syncOffsetMs);
                      const pctW = Math.max(3, ((eMs - sMs) / Math.max(1, timelineSpanMs.end - timelineSpanMs.start)) * 100);
                      return (
                        <div
                          key={sg.id}
                          className={sg.kind === 'work' ? 'timeline-seg-work' : 'timeline-seg-break'}
                          style={{ width: `${pctW}%` }}
                          title={`${sg.kind === 'work' ? 'Work' : `Break (${sg.break_type || 'break'})`}: ${fmtDateTime(sg.started_at, tz)} – ${sg.ended_at ? fmtDateTime(sg.ended_at, tz) : 'Present'}`}
                        />
                      );
                    })}
                  </div>
                  <div className="timeline-axis">
                    <span>{fmtDateTime(segs[0].started_at, tz)}</span>
                    <span>Work segment vs break segment</span>
                    <span>{today?.state === 'working' || today?.state === 'on_break' ? 'Now' : fmtDateTime(segs[segs.length - 1].ended_at, tz)}</span>
                  </div>
                </>
              )}
            </div>

            {transferPrompt && (
              <div className="warnbox" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                <span>Another browser or device holds your active work timer. Move the active session here? (Single active session enforced.)</span>
                <button className="primary smallbtn" disabled={busy} onClick={() => doAction('work/start', { transfer: true })}>Move Timer to This Tab</button>
              </div>
            )}

            {today?.state === 'on_break' && today.current_break_reason && (
              <div className="warnbox">
                On {today.current_break_type || 'break'} break — Reason: <strong>{today.current_break_reason}</strong> (Admin notified)
              </div>
            )}

            <div className="actions">
              <button className="primary" disabled={busy || today?.state === 'working' || today?.state === 'on_break'} onClick={() => doAction('work/start')}>
                Start Work
              </button>
              <button className="secondary" disabled={busy || today?.state !== 'working'} onClick={() => setBreakModalOpen(true)}>
                Take Break (With Reason)
              </button>
              <button className="secondary" disabled={busy || today?.state !== 'on_break'} onClick={() => doAction('break/end')}>
                Resume Work
              </button>
              <button className="secondary" disabled={busy || !['working', 'on_break'].includes(today?.state || '')} onClick={() => doAction('work/end')}>
                End / Logout
              </button>
            </div>
          </section>

          {/* Weekly Net Hours Chart + Recent Days */}
          <div className="grid-2">
            <section className="panel">
              <div className="panelhead">
                <div>
                  <h2>Weekly net hours</h2>
                  <p>Dashed line marks your {fmtShortHours(weekly?.daily_target_seconds || targetSecs)} daily target</p>
                </div>
                <span className="pill">{weekly ? `${fmtShortHours(weekly.total_net_seconds)} total` : fmtShortHours(displayNet)}</span>
              </div>
              {!weekly?.days?.length ? (
                <div className="empty"><b>No weekly history yet.</b></div>
              ) : (
                <div className="weekly-chart">
                  <div
                    className="weekly-target-line"
                    style={{ bottom: `${Math.min(92, Math.round(((weekly.daily_target_seconds || targetSecs) / weeklyMaxSecs) * 100))}%` }}
                  >
                    <span>{fmtShortHours(weekly.daily_target_seconds)} target</span>
                  </div>
                  {weekly.days.map((d) => {
                    const liveDayNet = d.is_today ? displayNet : d.net_seconds;
                    const barH = Math.min(100, Math.max(4, Math.round((liveDayNet / weeklyMaxSecs) * 100)));
                    return (
                      <div key={d.day} className={`weekly-col ${d.is_today ? 'is-today' : ''}`} title={`${d.day}: ${fmtShortHours(liveDayNet)} net`}>
                        <span className="weekly-val mono">{liveDayNet > 0 ? fmtShortHours(liveDayNet) : '0h'}</span>
                        <div className="weekly-bar-track">
                          <div className={`weekly-bar ${d.is_today ? 'today' : d.target_met ? '' : 'short'}`} style={{ height: `${barH}%` }} />
                        </div>
                        <span style={{ fontSize: 11.5, fontWeight: d.is_today ? 700 : 500, color: d.is_today ? 'var(--green)' : 'var(--muted)' }}>{d.label}</span>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>

            <section className="panel">
              <div className="panelhead">
                <div>
                  <h2>Recent days</h2>
                  <p>Verified net hours & target compliance</p>
                </div>
                <button type="button" className="ghost smallbtn" onClick={() => setTab('ledger')}>Full ledger →</button>
              </div>
              {!ledger?.days?.length ? (
                <div className="empty"><b>No completed workdays recorded yet.</b></div>
              ) : (
                <div style={{ display: 'grid', gap: 10 }}>
                  {ledger.days.slice(0, 5).map((d: any) => {
                    const met = d.target_seconds > 0 && d.net_seconds >= d.target_seconds;
                    const short = Math.max(0, (d.target_seconds || 0) - (d.net_seconds || 0));
                    return (
                      <div key={d.workday} className="card-sub" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                        <div>
                          <strong>{d.workday}</strong>
                          <div style={{ fontSize: 12, color: 'var(--muted)' }} className="mono">
                            {fmtShortHours(d.net_seconds)} net · {fmtShortHours(d.break_seconds)} break
                          </div>
                        </div>
                        <span className={`pill ${met ? '' : d.status === 'needs_review' ? 'bad' : 'warn'}`}>
                          {met ? 'Target met' : `Short ${fmtShortHours(short)}`}
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          </div>

          <section className="panel">
            <div className="panelhead"><div><h3>Active Policy Rules (Transparent Disclosure)</h3></div></div>
            <div className="grid-3" style={{ fontSize: 12 }}>
              <div className="card-sub"><strong>Auto-start on login:</strong> {today?.policy?.auto_start ? 'Enabled' : 'Manual start'}</div>
              <div className="card-sub"><strong>Stale heartbeat threshold:</strong> {today?.policy?.stale_after_seconds || 300}s</div>
              <div className="card-sub"><strong>Overtime / Overnight:</strong> {today?.policy?.overtime_enabled ? 'Overtime On' : 'Capped at target'} / {today?.policy?.overnight_enabled ? 'Overnight On' : 'Closes at cutoff'}</div>
            </div>
          </section>
        </>
      )}

      {tab === 'calendar' && <AttendanceCalendar />}

      {tab === 'ledger' && (
        <div className="grid-2">
          <section className="panel">
            <div className="panelhead"><div><h2>Workday Summary Ledger</h2><p>Daily totals used in reports</p></div></div>
            {!ledger?.days?.length ? (
              <div className="empty"><b>No recorded workdays yet.</b></div>
            ) : (
              <div className="tablewrap">
                <table>
                  <thead><tr><th>Workday</th><th>Status</th><th>Net</th><th>Break</th><th>Gap</th><th>Flags</th></tr></thead>
                  <tbody>
                    {ledger.days.map((d: any) => (
                      <tr key={d.workday}>
                        <td><strong>{d.workday}</strong></td>
                        <td><span className={`pill ${d.status === 'target_met' ? '' : d.status === 'needs_review' ? 'bad' : 'neutral'}`}>{statusLabel(d.status)}</span></td>
                        <td>{fmtSeconds(d.net_seconds)}</td>
                        <td>{fmtSeconds(d.break_seconds)}</td>
                        <td>{fmtSeconds(d.gap_seconds)}</td>
                        <td>{(d.exception_flags || []).join(', ') || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          <section className="panel">
            <div className="panelhead"><div><h2>Work & Break Segments</h2><p>Immutable server-timestamped intervals</p></div></div>
            {!ledger?.segments?.length ? (
              <div className="empty"><b>No segments recorded yet.</b></div>
            ) : (
              <div className="tablewrap">
                <table>
                  <thead><tr><th>Workday</th><th>Kind</th><th>Started</th><th>Ended</th><th>End Reason</th></tr></thead>
                  <tbody>
                    {ledger.segments.slice(0, 40).map((s: any) => (
                      <tr key={s.id}>
                        <td>{s.workday}</td>
                        <td><span className={`pill ${s.kind === 'break' ? 'warn' : ''}`}>{s.kind}{s.break_type ? ` (${s.break_type})` : ''}</span></td>
                        <td>{fmtDateTime(s.started_at, tz)}</td>
                        <td>{s.ended_at ? fmtDateTime(s.ended_at, tz) : 'Open'}</td>
                        <td>{s.end_reason || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      {tab === 'corrections' && (
        <div className="grid-2">
          <section className="panel">
            <div className="panelhead"><div><h2>My Correction Requests</h2><p>Your submitted corrections and their current status</p></div></div>
            {myCorrections.length === 0 ? (
              <div className="empty"><b>No correction requests submitted yet.</b></div>
            ) : (
              <table>
                <thead><tr><th>Workday</th><th>Delta</th><th>Reason</th><th>Status</th><th>Approver</th><th>Decision</th><th>Decided</th></tr></thead>
                <tbody>
                  {myCorrections.map((c: any) => (
                    <tr key={c.id}>
                      <td>{c.workday}</td>
                      <td>{Math.round(c.proposed_delta_work_seconds / 60)}m</td>
                      <td style={{ maxWidth: 160, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{c.reason}</td>
                      <td><span className={'pill ' + (c.status === 'approved' ? '' : c.status === 'rejected' ? 'bad' : 'warn')}>{c.status}</span></td>
                      <td>{c.approver_name || '—'}</td>
                      <td>{c.decision_reason || '—'}</td>
                      <td>{c.decided_at ? new Date(c.decided_at).toLocaleDateString() : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
          <section className="panel">
            <div className="panelhead"><div><h2>Request Time Correction</h2><p>Original segments are preserved; approval appends an adjustment</p></div></div>
            <form className="formgrid" onSubmit={submitCorrection}>
              <label>Workday<input type="date" value={corrDay} onChange={(e) => setCorrDay(e.target.value)} required /></label>
              <label>Delta work minutes (+/-)<input type="number" min={-1440} max={1440} value={corrMinutes} onChange={(e) => setCorrMinutes(Number(e.target.value))} required /></label>
              <label>Proposed start (optional)<input type="datetime-local" value={corrStart} onChange={(e) => setCorrStart(e.target.value)} /></label>
              <label>Proposed end (optional)<input type="datetime-local" value={corrEnd} onChange={(e) => setCorrEnd(e.target.value)} /></label>
              <label className="full">Reason (required)<textarea value={corrReason} onChange={(e) => setCorrReason(e.target.value)} required minLength={3} placeholder="Explain what happened..." /></label>
              <button className="primary" disabled={busy}>Submit Correction Request</button>
            </form>
          </section>
          <section className="panel">
            <div className="panelhead"><div><h2>Correction History & Adjustments</h2></div></div>
            {!ledger?.corrections?.length ? (
              <div className="empty"><b>No corrections requested yet.</b></div>
            ) : (
              <table>
                <thead><tr><th>Workday</th><th>Delta</th><th>Reason</th><th>Status</th><th>Decision</th></tr></thead>
                <tbody>
                  {ledger.corrections.map((c: any) => (
                    <tr key={c.id}>
                      <td>{c.workday}</td>
                      <td>{Math.round(c.proposed_delta_work_seconds / 60)}m</td>
                      <td>{c.reason}</td>
                      <td><span className={`pill ${c.status === 'approved' ? '' : c.status === 'rejected' ? 'bad' : 'warn'}`}>{statusLabel(c.status)}</span></td>
                      <td>{c.decision_reason || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
        </div>
      )}

      {tab === 'leaves' && (
        <div className="grid-2">
          <section className="panel">
            <div className="panelhead"><div><h2>Request Leave / Half-Day</h2><p>Approved leave adjusts expected daily attendance target</p></div></div>
            <form className="formgrid" onSubmit={submitLeave}>
              <label>Start day<input type="date" value={leaveStart} onChange={(e) => setLeaveStart(e.target.value)} required /></label>
              <label>End day<input type="date" value={leaveEnd} onChange={(e) => setLeaveEnd(e.target.value)} required /></label>
              <label className="full" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <input type="checkbox" checked={leaveHalf} onChange={(e) => setLeaveHalf(e.target.checked)} /> Half-day leave (50% target)
              </label>
              <button className="primary" disabled={busy}>Submit Leave Request</button>
            </form>
          </section>
          <section className="panel">
            <div className="panelhead"><div><h2>My Leave Requests</h2></div></div>
            {leaves.length === 0 ? (
              <div className="empty"><b>No leave requests found.</b></div>
            ) : (
              <table>
                <thead><tr><th>Dates</th><th>Half day</th><th>Status</th><th>Approver</th></tr></thead>
                <tbody>
                  {leaves.map((l) => (
                    <tr key={l.id}>
                      <td>{l.start_day} → {l.end_day}</td>
                      <td>{l.half_day ? 'Yes' : 'No'}</td>
                      <td><span className={`pill ${l.status === 'approved' ? '' : l.status === 'rejected' ? 'bad' : 'warn'}`}>{statusLabel(l.status)}</span></td>
                      <td>{l.approver_name || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
        </div>
      )}
      {breakModalOpen && (
        <BreakReasonModal
          breakTypes={today?.policy?.break_types}
          onClose={() => setBreakModalOpen(false)}
          onStarted={async (next, reason, bt) => {
            setToday(next);
            const l = await apiFetch('/attendance/ledger').catch(() => ledger);
            setLedger(l);
            setNotice(`Started ${bt} break ("${reason}"). Admin notified.`);
          }}
        />
      )}
    </>
  );
}
