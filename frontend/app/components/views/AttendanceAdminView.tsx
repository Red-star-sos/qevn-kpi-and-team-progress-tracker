'use client';
import { useCallback, useEffect, useState } from 'react';
import { apiFetch, fmtDateTime, fmtSeconds, hasPerm, statusLabel } from '../../lib/api';
import Skeleton from '../Skeleton';
import type { MeResponse } from '../../lib/types';
import AttendanceCalendar, { fmt12, type CalData } from '../AttendanceCalendar';

type Props = { me: MeResponse | null };


type Emp = {
  id: string; name: string; email: string; avatar_url: string | null; primary_role: string; role_title: string | null;
  is_present_today: boolean; live_state: string; open_break_type: string | null; open_break_reason: string | null;
  today_net_seconds: number; today_break_seconds: number; monthly_present_days: number; monthly_absent_days: number;
  monthly_working_days: number; monthly_attendance_pct: number; schedule: { work_start_time: string; work_end_time: string; target_seconds: number };
};
type Overview = { month: string; summary: Record<string, number>; employees: Emp[] };

const LIVE_LABEL: Record<string, string> = { working: 'Working', on_break: 'On break', checked_out: 'Checked out', not_checked_in: 'Not checked in', absent: 'Absent', on_leave: 'On leave' };
const LIVE_COLOR: Record<string, string> = { working: '#34a56a', on_break: '#e0a526', checked_out: '#64748b', not_checked_in: '#94a3b8', absent: '#d9534f', on_leave: '#3b82f6' };

function Donut({ counts }: { counts: Record<string, number> }) {
  const keys = ['working', 'on_break', 'checked_out', 'not_checked_in', 'absent'];
  const total = keys.reduce((a, k) => a + (counts[k] || 0), 0);
  let acc = 0;
  const R = 42, C = 2 * Math.PI * R;
  return (
    <div style={{ display: 'flex', gap: 16, alignItems: 'center', flexWrap: 'wrap' }}>
      <svg width="120" height="120" viewBox="0 0 120 120" role="img" aria-label="Attendance breakdown">
        <circle cx="60" cy="60" r={R} fill="none" stroke="var(--line)" strokeWidth="16" />
        {total > 0 && keys.map((k) => {
          const v = counts[k] || 0; if (!v) return null;
          const len = (v / total) * C; const off = -acc; acc += len;
          return <circle key={k} cx="60" cy="60" r={R} fill="none" stroke={LIVE_COLOR[k]} strokeWidth="16" strokeDasharray={`${len} ${C - len}`} strokeDashoffset={off} transform="rotate(-90 60 60)" />;
        })}
        <text x="60" y="64" textAnchor="middle" fontSize="18" fontWeight="700" fill="var(--ink)">{total}</text>
      </svg>
      <div style={{ display: 'grid', gap: 4, fontSize: 12.5 }}>
        {keys.map((k) => <span key={k}><i className="live-dot" style={{ background: LIVE_COLOR[k] }} />{LIVE_LABEL[k]}: <b>{counts[k] || 0}</b></span>)}
      </div>
    </div>
  );
}

function EmployeeDrawer({ emp, onClose, onChanged }: { emp: Emp; onClose: () => void; onChanged: () => void }) {
  const [cal, setCal] = useState<CalData | null>(null);
  const [adj, setAdj] = useState<any[]>([]);
  const [ws, setWs] = useState(emp.schedule.work_start_time);
  const [we, setWe] = useState(emp.schedule.work_end_time);
  const [hours, setHours] = useState(Number((emp.schedule.target_seconds / 3600).toFixed(2)));
  const [wdays, setWdays] = useState<number[]>([1, 2, 3, 4, 5]);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const onLoaded = useCallback((d: CalData) => { setCal(d); const w = (d.schedule as any)?.workdays; if (Array.isArray(w)) setWdays(w); }, []);
  useEffect(() => {
    apiFetch<any>(`/attendance/admin/users/${emp.id}`).then((d) => setAdj(d.adjustments || [])).catch(() => {});
  }, [emp.id]);

  async function saveSchedule(e: React.FormEvent) {
    e.preventDefault(); setErr(''); setMsg('');
    try {
      await apiFetch(`/attendance/admin/users/${emp.id}/schedule`, { method: 'PUT', body: { work_start_time: ws, work_end_time: we, target_seconds: Math.round(hours * 3600), workdays: wdays } });
      setMsg('Schedule saved.'); onChanged();
    } catch (e2: any) { setErr(e2.message); }
  }
  const t = cal?.totals;
  const days = (cal?.days || []).filter((d) => (d.segments?.length || 0) > 0).slice().reverse();
  const tm = (iso?: string | null) => (iso ? new Date(iso).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', timeZone: cal?.timezone }) : '—');
  return (
    <aside className="side-drawer" role="dialog" aria-label={`Attendance profile for ${emp.name}`}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, alignItems: 'center' }}>
        <div><h2 style={{ margin: 0 }}>{emp.name}</h2><small className="muted">{emp.email} · {emp.primary_role}</small></div>
        <button className="secondary smallbtn" onClick={onClose}>Close</button>
      </div>
      <div className="att-cal-summary">
        <div className="pct"><b style={{ fontSize: 28 }}>{(t?.attendance_percentage ?? emp.monthly_attendance_pct)}%</b><small>Monthly attendance</small></div>
        <div><b>{t?.present_days ?? emp.monthly_present_days}</b><small>Present</small></div>
        <div><b>{t?.absent_days ?? emp.monthly_absent_days}</b><small>Absent</small></div>
        <div><b>{fmtSeconds(t?.total_net_seconds || 0)}</b><small>Total work</small></div>
        <div><b>{fmtSeconds(t?.total_break_seconds || 0)}</b><small>Total break</small></div>
      </div>
      <AttendanceCalendar userId={emp.id} onLoaded={onLoaded} />
      <section className="panel">
        <div className="panelhead"><div><h2>Working schedule</h2><p>Personal override of the group policy ({fmt12(ws)} – {fmt12(we)})</p></div></div>
        <form className="formgrid" onSubmit={saveSchedule}>
          <label>Start<input type="time" value={ws} onChange={(e) => setWs(e.target.value)} required /></label>
          <label>End<input type="time" value={we} onChange={(e) => setWe(e.target.value)} required /></label>
          <label>Target net hours<input type="number" step="0.25" min="0.5" max="16" value={hours} onChange={(e) => setHours(Number(e.target.value))} required /></label>
          <div className="field full"><span>Workdays</span><div className="btn-row">
            {[['Mon', 1], ['Tue', 2], ['Wed', 3], ['Thu', 4], ['Fri', 5], ['Sat', 6], ['Sun', 7]].map(([l, n]) => (
              <label key={n as number} style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}>
                <input type="checkbox" checked={wdays.includes(n as number)} onChange={() => setWdays((p) => p.includes(n as number) ? p.filter((x) => x !== n) : [...p, n as number].sort())} />{l}</label>))}
          </div></div>
          <div className="full"><button className="primary smallbtn" type="submit">Save schedule</button></div>
        </form>
        {err && <div className="errorbox" role="alert"><span>{err}</span></div>}
        {msg && <div className="hint"><span>{msg}</span></div>}
      </section>
      <section className="panel">
        <div className="panelhead"><div><h2>Check-in / check-out history</h2></div></div>
        {days.length === 0 ? <div className="empty"><b>No sessions recorded this month.</b></div> : (
          <div className="tablewrap"><table>
            <thead><tr><th>Date</th><th>In</th><th>Out</th><th>Net</th><th>Break</th><th>Breaks</th></tr></thead>
            <tbody>{days.map((d) => (
              <tr key={d.date}><td>{d.date}</td><td>{tm(d.check_in)}</td><td>{tm(d.check_out)}</td>
                <td>{fmtSeconds(d.net_seconds)}</td><td>{fmtSeconds(d.break_seconds)}</td>
                <td>{(d.segments || []).filter((x) => x.kind === 'break').map((x) => x.reason || x.break_type).join('; ') || '—'}</td></tr>))}</tbody>
          </table></div>)}
      </section>
      <section className="panel">
        <div className="panelhead"><div><h2>Corrections &amp; adjustments</h2></div></div>
        {adj.length === 0 ? <div className="empty"><b>No approved adjustments.</b></div> : (
          <div className="tablewrap"><table><thead><tr><th>Workday</th><th>Delta</th><th>Reason</th><th>Approved by</th></tr></thead>
            <tbody>{adj.map((a, i) => <tr key={i}><td>{a.workday}</td><td>{Math.round(a.delta_work_seconds / 60)} min</td><td>{a.reason}</td><td>{a.approver_name || '—'}</td></tr>)}</tbody></table></div>)}
      </section>
    </aside>
  );
}

function LiveMonthly({ onNotice }: { onNotice: (m: string, bad?: boolean) => void }) {
  const [data, setData] = useState<Overview | null>(null);
  const [search, setSearch] = useState('');
  const [role, setRole] = useState('');
  const [status, setStatus] = useState('');
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState<Emp | null>(null);
  const [pauseFor, setPauseFor] = useState<Emp | null>(null);
  const [pauseReason, setPauseReason] = useState('');

  const load = useCallback(async () => {
    try {
      const q = new URLSearchParams({ search, role, status });
      setData(await apiFetch<Overview>(`/attendance/admin/overview?${q}`));
    } catch (e: any) { onNotice(e.message, true); }
    finally { setLoading(false); }
  }, [search, role, status]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { const t = setTimeout(load, 200); return () => clearTimeout(t); }, [load]);
  useEffect(() => {
    const h = () => load();
    window.addEventListener('qevn:realtime', h);
    const iv = setInterval(load, 30000);
    return () => { window.removeEventListener('qevn:realtime', h); clearInterval(iv); };
  }, [load]);

  async function act(emp: Emp, action: string, body: any = {}) {
    try {
      await apiFetch(`/attendance/admin/users/${emp.id}/${action}`, { method: 'POST', body });
      onNotice(`${emp.name}: ${action.replace('-', ' ')} done.`); load();
    } catch (e: any) { onNotice(e.message, true); }
  }
  const sm = data?.summary || {};
  const counts: Record<string, number> = { working: sm.currently_working_count, on_break: sm.on_break_count, checked_out: sm.checked_out_count, not_checked_in: sm.not_checked_in_count, absent: sm.absent_count };
  if (loading) return <div className="skel-card" style={{ height: 260 }} aria-busy="true" />;
  return (
    <>
      <div className="att-cal-summary" style={{ gridTemplateColumns: 'repeat(auto-fit,minmax(130px,1fr))' }}>
        {[['Total Staff', sm.total_employees], ['Present', sm.present_count], ['Absent', sm.absent_count], ['Working Now', sm.currently_working_count], ['On Break', sm.on_break_count], ['Not Checked In', sm.not_checked_in_count]].map(([l, v]) => (
          <div key={l as string}><b>{v ?? 0}</b><small>{l}</small></div>))}
      </div>
      <section className="panel"><div className="panelhead"><div><h2>Attendance breakdown</h2><p>Average monthly attendance {sm.avg_attendance_percentage ?? 0}%</p></div></div><Donut counts={counts} /></section>
      <section className="panel">
        <div className="btn-row" style={{ marginBottom: 10 }}>
          <input placeholder="Search name or email" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search employees" />
          <select value={role} onChange={(e) => setRole(e.target.value)} aria-label="Role filter"><option value="">All roles</option><option value="developer">Developer</option><option value="intern">Intern</option></select>
          <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status filter">
            <option value="">All statuses</option><option value="present">Present</option><option value="absent">Absent</option><option value="working">Working</option><option value="on_break">On break</option><option value="not_checked_in">Not checked in</option></select>
        </div>
        {!data?.employees.length ? <div className="empty"><b>No employees match.</b></div> : (
          <div className="tablewrap"><table>
            <thead><tr><th>Employee</th><th>Role</th><th>Today</th><th>Worked / Break</th><th>Month</th><th>P / A</th><th>Timer</th><th /></tr></thead>
            <tbody>{data.employees.map((e) => (
              <tr key={e.id}>
                <td><strong>{e.name}</strong><div><small>{e.email}</small></div></td>
                <td><span className="pill">{e.primary_role}</span></td>
                <td><i className={`live-dot ${e.is_present_today ? 'on' : 'off'}`} aria-label={e.is_present_today ? 'Present' : 'Not present'} />{LIVE_LABEL[e.live_state]}
                  {e.live_state === 'on_break' && <div><small>{e.open_break_type}{e.open_break_reason ? `: ${e.open_break_reason}` : ''}</small></div>}</td>
                <td>{fmtSeconds(e.today_net_seconds)} / {fmtSeconds(e.today_break_seconds)}</td>
                <td><div className="att-pct-bar" title={`${e.monthly_attendance_pct}%`}><i style={{ width: `${Math.min(100, e.monthly_attendance_pct)}%` }} /></div><small>{e.monthly_attendance_pct}%</small></td>
                <td>{e.monthly_present_days} / {e.monthly_absent_days}</td>
                <td><div className="btn-row">
                  {(e.live_state === 'not_checked_in' || e.live_state === 'checked_out' || e.live_state === 'absent') && <button className="secondary smallbtn" onClick={() => act(e, 'work-start')}>Start</button>}
                  {e.live_state === 'working' && <button className="secondary smallbtn" onClick={() => { setPauseFor(e); setPauseReason(''); }}>Pause</button>}
                  {e.live_state === 'on_break' && <button className="secondary smallbtn" onClick={() => act(e, 'break-end')}>Resume</button>}
                  {(e.live_state === 'working' || e.live_state === 'on_break') && <button className="secondary smallbtn" onClick={() => act(e, 'work-end')}>Stop</button>}
                </div></td>
                <td><button className="primary smallbtn" onClick={() => setOpen(e)}>View Profile</button></td>
              </tr>))}</tbody>
          </table></div>)}
      </section>
      {open && <EmployeeDrawer emp={open} onClose={() => setOpen(null)} onChanged={load} />}
      {pauseFor && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Pause timer">
          <form className="modal-card" onSubmit={(ev) => { ev.preventDefault(); if (pauseReason.trim().length < 2) return; act(pauseFor, 'break-start', { reason: pauseReason.trim(), break_type: 'other' }); setPauseFor(null); }}>
            <h3 style={{ margin: 0 }}>Pause {pauseFor.name}&apos;s timer</h3>
            <label className="field"><span>Reason (required)</span><input autoFocus value={pauseReason} onChange={(e) => setPauseReason(e.target.value)} minLength={2} required /></label>
            <div className="btn-row"><button className="primary smallbtn" type="submit">Pause timer</button><button type="button" className="secondary smallbtn" onClick={() => setPauseFor(null)}>Cancel</button></div>
          </form>
        </div>)}
    </>
  );
}

export default function AttendanceAdminView({ me }: Props) {
  const [firstLoad, setFirstLoad] = useState(true);
  const [tab, setTab] = useState<'live' | 'exceptions' | 'pending' | 'history' | 'leaves' | 'policy'>('live');
  const [exceptions, setExceptions] = useState<any>(null);
  const [pending, setPending] = useState<any[]>([]);
  const [history, setHistory] = useState<any[]>([]);
  const [leaves, setLeaves] = useState<any[]>([]);
  const [policies, setPolicies] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [notice, setNotice] = useState('');
  const [decide, setDecide] = useState<{ id: string; approve: boolean } | null>(null);
  const [decideReason, setDecideReason] = useState('');
  const [workStart, setWorkStart] = useState('10:00');
  const [workEnd, setWorkEnd] = useState('18:00');
  const [notifyBreak, setNotifyBreak] = useState(true);

  // Policy edit state
  const [groupKey, setGroupKey] = useState('default');
  const [targetHours, setTargetHours] = useState(6);
  const [workdays, setWorkdays] = useState<number[]>([1, 2, 3, 4, 5]);
  const [timezone, setTimezone] = useState('Asia/Kolkata');
  const [autoStart, setAutoStart] = useState(true);
  const [overtime, setOvertime] = useState(false);
  const [overnight, setOvernight] = useState(false);
  const [staleSec, setStaleSec] = useState(300);
  const [longBreakSec, setLongBreakSec] = useState('');
  const [breakTypes, setBreakTypes] = useState('meal, personal, short, other');

  const tz = me?.user?.timezone;

  async function load() {
    if (!me) return;
    setErr('');
    try {
      const [ex, pend, hist, lvs, pols] = await Promise.all([
        apiFetch('/admin/exceptions').catch(() => null),
        hasPerm(me, 'attendance', 'approve') ? apiFetch<any[]>('/attendance/corrections/pending').catch(() => []) : Promise.resolve([]),
        hasPerm(me, 'attendance', 'approve') ? apiFetch<any[]>('/attendance/corrections/history').catch(() => []) : Promise.resolve([]),
        apiFetch<any[]>('/admin/leaves').catch(() => []),
        hasPerm(me, 'attendance', 'view', ['org_wide']) ? apiFetch<any[]>('/admin/attendance-policies').catch(() => []) : Promise.resolve([]),
      ]);
      setExceptions(ex);
      setPending(Array.isArray(pend) ? pend : []);
      setHistory(Array.isArray(hist) ? hist : []);
      setLeaves(Array.isArray(lvs) ? lvs : []);
      setPolicies(Array.isArray(pols) ? pols : []);
      const def = (pols || []).find((p: any) => p.group_key === groupKey) || (pols || [])[0];
      if (def) {
        setGroupKey(def.group_key);
        setTargetHours(Number((def.target_seconds / 3600).toFixed(2)));
        setWorkdays(def.workdays || [1, 2, 3, 4, 5]);
        setTimezone(def.timezone || 'Asia/Kolkata');
        setAutoStart(Boolean(def.auto_start));
        setOvertime(Boolean(def.overtime_enabled));
        setOvernight(Boolean(def.overnight_enabled));
        setStaleSec(def.stale_after_seconds || 300);
        setLongBreakSec(def.long_break_seconds ? String(def.long_break_seconds) : '');
        setBreakTypes((def.break_types || []).join(', '));
        setWorkStart(String(def.work_start_time || '10:00').slice(0, 5));
        setWorkEnd(String(def.work_end_time || '18:00').slice(0, 5));
        setNotifyBreak(def.notify_admin_on_break !== false);
      }
    } catch (e: any) {
      setErr(e.message);
    }
  }

  useEffect(() => {
    if (!me) return;
    Promise.resolve(load()).finally(() => setFirstLoad(false));
  }, [me?.user?.user_id]);

  async function decideCorrection() {
    if (!decide) return;
    const reason = decideReason.trim();
    if (reason.length < 3) { setErr('A decision reason of at least 3 characters is required.'); return; }
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/attendance/corrections/${decide.id}/decision`, { method: 'POST', body: { approve: decide.approve, reason } });
      setNotice(decide.approve ? 'Correction approved; attendance adjustment appended.' : 'Correction rejected.');
      setDecide(null); setDecideReason('');
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function decideLeave(id: string, approve: boolean) {
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/admin/leaves/${id}/decision`, { method: 'POST', body: { approve } });
      setNotice(`Leave ${approve ? 'approved' : 'rejected'}.`);
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function savePolicy(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr('');
    try {
      await apiFetch('/admin/attendance-policy', {
        method: 'PUT',
        body: {
          group_key: groupKey.trim() || 'default',
          target_seconds: Math.round(Number(targetHours) * 3600),
          workdays,
          timezone: timezone.trim() || null,
          auto_start: autoStart,
          overtime_enabled: overtime,
          overnight_enabled: overnight,
          stale_after_seconds: Number(staleSec),
          long_break_seconds: longBreakSec ? Number(longBreakSec) : null,
          break_types: breakTypes.split(',').map((x) => x.trim()).filter(Boolean),
          work_start_time: workStart,
          work_end_time: workEnd,
          notify_admin_on_break: notifyBreak,
        },
      });
      setNotice('Attendance policy saved and audited.');
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  function toggleWeekday(d: number) {
    setWorkdays((prev) => (prev.includes(d) ? prev.filter((x) => x !== d) : [...prev, d].sort()));
  }

  if (firstLoad) return <Skeleton rows={5} label="Loading" />;
  return (
    <>
      <div className="tabs">
        <button className={`tab ${tab === 'live' ? 'active' : ''}`} onClick={() => setTab('live')}>Live &amp; Monthly Attendance</button>
        <button className={`tab ${tab === 'exceptions' ? 'active' : ''}`} onClick={() => setTab('exceptions')}>Exception Center</button>
        <button className={`tab ${tab === 'pending' ? 'active' : ''}`} onClick={() => setTab('pending')}>Pending Corrections ({pending.length})</button>
        <button className={`tab ${tab === 'history' ? 'active' : ''}`} onClick={() => setTab('history')}>Correction History ({history.length})</button>
        <button className={`tab ${tab === 'leaves' ? 'active' : ''}`} onClick={() => setTab('leaves')}>Leave Approvals ({leaves.filter((l) => l.status === 'pending').length})</button>
        {hasPerm(me, 'attendance', 'edit', ['org_wide']) && (
          <button className={`tab ${tab === 'policy' ? 'active' : ''}`} onClick={() => setTab('policy')}>Attendance Policies</button>
        )}
      </div>

      {err && <div className="errorbox" role="alert"><span>{err}</span><button onClick={() => setErr('')}>×</button></div>}
      {notice && <div className="hint"><span>{notice}</span><button className="secondary smallbtn" onClick={() => setNotice('')}>Dismiss</button></div>}

      {tab === 'live' && <LiveMonthly onNotice={(m, bad) => (bad ? setErr(m) : setNotice(m))} />}

      {tab === 'exceptions' && (
        <div className="grid-2">
          <section className="panel">
            <div className="panelhead"><div><h2>Stale & Needs-Review Sessions</h2><p>Never auto-triggers payroll/disciplinary actions; routed for human review</p></div></div>
            {!exceptions?.stale_attendance?.length ? (
              <div className="empty"><b>No flagged attendance sessions.</b></div>
            ) : (
              <div className="tablewrap">
              <table>
                <thead><tr><th>Person</th><th>Workday</th><th>Net</th><th>Flags</th></tr></thead>
                <tbody>
                  {exceptions.stale_attendance.map((s: any, idx: number) => (
                    <tr key={idx}>
                      <td>{s.user_name}</td>
                      <td>{s.workday}</td>
                      <td>{fmtSeconds(s.net_seconds)}</td>
                      <td><span className="pill warn">{(s.exception_flags || []).join(', ')}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
            )}
          </section>
          <section className="panel">
            <div className="panelhead"><div><h2>Unassigned Active People</h2><p>Missing active role template or RBAC access role</p></div></div>
            {!exceptions?.unassigned_people?.length ? (
              <div className="empty"><b>All active people have role templates and access roles.</b></div>
            ) : (
              <div className="tablewrap">
              <table>
                <thead><tr><th>Person</th><th>Missing</th></tr></thead>
                <tbody>
                  {exceptions.unassigned_people.map((u: any) => (
                    <tr key={u.id}>
                      <td><strong>{u.name}</strong><div><small>{u.email}</small></div></td>
                      <td>
                        {[u.missing_manager && 'Manager', u.missing_role_template && 'Role Template', u.missing_access_role && 'Access Role'].filter(Boolean).join(', ')}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
            )}
          </section>
        </div>
      )}

      {tab === 'pending' && (
        <section className="panel">
          <div className="panelhead"><div><h2>Pending Attendance Corrections</h2><p>Self-approval is blocked; approval appends an adjustment record</p></div></div>
          {pending.length === 0 ? (
            <div className="empty"><b>No pending correction requests.</b></div>
          ) : (
            <div className="tablewrap">
            <table>
              <thead><tr><th>Person</th><th>Workday</th><th>Proposed Delta</th><th>Reason</th><th>Requested</th><th>Decision</th></tr></thead>
              <tbody>
                {pending.map((c) => (
                  <tr key={c.id}>
                    <td><strong>{c.user_name}</strong><div><small>{c.department_name || ''} · {c.team_name || ''}</small></div></td>
                    <td>{c.workday}</td>
                    <td>{Math.round(c.proposed_delta_work_seconds / 60)} min</td>
                    <td>{c.reason}</td>
                    <td>{fmtDateTime(c.requested_at, tz)}</td>
                    <td>
                      <div className="btn-row">
                        <button className="primary smallbtn" disabled={busy || c.user_id === me?.user?.user_id} onClick={() => { setDecide({ id: c.id, approve: true }); setDecideReason(''); }}>Approve</button>
                        <button className="secondary smallbtn" disabled={busy || c.user_id === me?.user?.user_id} onClick={() => { setDecide({ id: c.id, approve: false }); setDecideReason(''); }}>Reject</button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            </div>
          )}
        </section>
      )}

      {tab === 'history' && (
        <section className="panel">
          <div className="panelhead"><div><h2>Correction Decision History</h2></div></div>
          {history.length === 0 ? (
            <div className="empty"><b>No decided corrections yet.</b></div>
          ) : (
            <div className="tablewrap">
            <table>
              <thead><tr><th>Person</th><th>Workday</th><th>Delta</th><th>Status</th><th>Approver</th><th>Decision Reason</th></tr></thead>
              <tbody>
                {history.map((c) => (
                  <tr key={c.id}>
                    <td>{c.user_name}</td>
                    <td>{c.workday}</td>
                    <td>{Math.round(c.proposed_delta_work_seconds / 60)} min</td>
                    <td><span className={`pill ${c.status === 'approved' ? '' : 'bad'}`}>{statusLabel(c.status)}</span></td>
                    <td>{c.approver_name || '—'}</td>
                    <td>{c.decision_reason || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            </div>
          )}
        </section>
      )}

      {tab === 'leaves' && (
        <section className="panel">
          <div className="panelhead"><div><h2>Leave Requests</h2></div></div>
          {leaves.length === 0 ? (
            <div className="empty"><b>No leave intervals recorded.</b></div>
          ) : (
            <div className="tablewrap">
            <table>
              <thead><tr><th>Person</th><th>Dates</th><th>Half day</th><th>Status</th><th>Action</th></tr></thead>
              <tbody>
                {leaves.map((l) => (
                  <tr key={l.id}>
                    <td>{l.user_name}</td>
                    <td>{l.start_day} → {l.end_day}</td>
                    <td>{l.half_day ? 'Yes' : 'No'}</td>
                    <td><span className={`pill ${l.status === 'approved' ? '' : l.status === 'rejected' ? 'bad' : 'warn'}`}>{statusLabel(l.status)}</span></td>
                    <td>
                      {l.status === 'pending' && l.user_id !== me?.user?.user_id && hasPerm(me, 'attendance', 'approve') ? (
                        <div className="btn-row">
                          <button className="primary smallbtn" disabled={busy} onClick={() => decideLeave(l.id, true)}>Approve</button>
                          <button className="secondary smallbtn" disabled={busy} onClick={() => decideLeave(l.id, false)}>Reject</button>
                        </div>
                      ) : l.approver_name || '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            </div>
          )}
        </section>
      )}

      {tab === 'policy' && (
        <section className="panel">
          <div className="panelhead"><div><h2>Configure Attendance Policy</h2><p>Group policies ({policies.map((p) => p.group_key).join(', ') || 'default'})</p></div></div>
          <form className="formgrid" onSubmit={savePolicy}>
            <label>Policy group key<input value={groupKey} onChange={(e) => setGroupKey(e.target.value)} required /></label>
            <label>Daily net target (hours)<input type="number" step="0.25" min="0.5" max="16" value={targetHours} onChange={(e) => setTargetHours(Number(e.target.value))} required /></label>
            <label>Work day starts<input type="time" value={workStart} onChange={(e) => setWorkStart(e.target.value)} required /></label>
            <label>Work day ends<input type="time" value={workEnd} onChange={(e) => setWorkEnd(e.target.value)} required /></label>
            <label>Policy group<select value={groupKey} onChange={(e) => { const g = policies.find((x) => x.group_key === e.target.value); setGroupKey(e.target.value); if (g) { setTargetHours(Number((g.target_seconds / 3600).toFixed(2))); setWorkStart(String(g.work_start_time || '10:00').slice(0, 5)); setWorkEnd(String(g.work_end_time || '18:00').slice(0, 5)); setLongBreakSec(g.long_break_seconds ? String(g.long_break_seconds) : ''); } }}>{(policies.length ? policies : [{ group_key: 'default' }]).map((g: any) => <option key={g.group_key} value={g.group_key}>{g.group_key}</option>)}</select></label>
            <label>Timezone (IANA)<input value={timezone} onChange={(e) => setTimezone(e.target.value)} /></label>
            <label>Stale heartbeat threshold (seconds)<input type="number" min="30" value={staleSec} onChange={(e) => setStaleSec(Number(e.target.value))} required /></label>
            <label>Long-break alert threshold (seconds, optional)<input type="number" value={longBreakSec} onChange={(e) => setLongBreakSec(e.target.value)} /></label>
            <label>Break types (comma-separated)<input value={breakTypes} onChange={(e) => setBreakTypes(e.target.value)} /></label>
            <div className="field full">
              <span>Scheduled workdays</span>
              <div className="btn-row">
                {[['Mon', 1], ['Tue', 2], ['Wed', 3], ['Thu', 4], ['Fri', 5], ['Sat', 6], ['Sun', 7]].map(([lbl, num]) => (
                  <label key={num as number} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                    <input type="checkbox" checked={workdays.includes(num as number)} onChange={() => toggleWeekday(num as number)} /> {lbl}
                  </label>
                ))}
              </div>
            </div>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}><input type="checkbox" checked={notifyBreak} onChange={(e) => setNotifyBreak(e.target.checked)} /> Notify admins when staff pause / resume</label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}><input type="checkbox" checked={autoStart} onChange={(e) => setAutoStart(e.target.checked)} /> Auto-start work session on login</label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}><input type="checkbox" checked={overtime} onChange={(e) => setOvertime(e.target.checked)} /> Allow overtime beyond target</label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}><input type="checkbox" checked={overnight} onChange={(e) => setOvernight(e.target.checked)} /> Allow overnight shifts across cutoff</label>
            <div className="full"><button className="primary" disabled={busy}>Save Policy</button></div>
          </form>
        </section>
      )}
      {decide && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Decision reason">
          <form className="modal-card" onSubmit={(e) => { e.preventDefault(); decideCorrection(); }}>
            <h3 style={{ margin: 0 }}>{decide.approve ? 'Approve correction' : 'Reject correction'}</h3>
            <label className="field"><span>Decision reason (required)</span>
              <textarea autoFocus rows={3} value={decideReason} onChange={(e) => setDecideReason(e.target.value)} minLength={3} required /></label>
            <div className="btn-row">
              <button className="primary smallbtn" type="submit" disabled={busy}>{decide.approve ? 'Approve' : 'Reject'}</button>
              <button type="button" className="secondary smallbtn" onClick={() => setDecide(null)}>Cancel</button>
            </div>
          </form>
        </div>
      )}
    </>
  );
}
