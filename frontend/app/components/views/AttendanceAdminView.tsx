'use client';
import { useEffect, useState } from 'react';
import { apiFetch, fmtDateTime, fmtSeconds, hasPerm, statusLabel } from '../../lib/api';
import type { MeResponse } from '../../lib/types';

type Props = { me: MeResponse | null };

export default function AttendanceAdminView({ me }: Props) {
  const [tab, setTab] = useState<'exceptions' | 'pending' | 'history' | 'leaves' | 'policy'>('exceptions');
  const [exceptions, setExceptions] = useState<any>(null);
  const [pending, setPending] = useState<any[]>([]);
  const [history, setHistory] = useState<any[]>([]);
  const [leaves, setLeaves] = useState<any[]>([]);
  const [policies, setPolicies] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [notice, setNotice] = useState('');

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
      }
    } catch (e: any) {
      setErr(e.message);
    }
  }

  useEffect(() => {
    load();
  }, [me?.user?.user_id]);

  async function decideCorrection(id: string, approve: boolean) {
    const reason = window.prompt(approve ? 'Approval decision reason (required):' : 'Rejection reason (required):');
    if (!reason || reason.trim().length < 3) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/attendance/corrections/${id}/decision`, {
        method: 'POST',
        body: { approve, reason: reason.trim() },
      });
      setNotice(approve ? 'Correction approved; attendance adjustment appended.' : 'Correction rejected.');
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

  return (
    <>
      <div className="tabs">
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

      {tab === 'exceptions' && (
        <div className="grid-2">
          <section className="panel">
            <div className="panelhead"><div><h2>Stale & Needs-Review Sessions</h2><p>Never auto-triggers payroll/disciplinary actions; routed for human review</p></div></div>
            {!exceptions?.stale_attendance?.length ? (
              <div className="empty"><b>No flagged attendance sessions.</b></div>
            ) : (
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
            )}
          </section>
          <section className="panel">
            <div className="panelhead"><div><h2>Unassigned Active People</h2><p>Missing active role template or RBAC access role</p></div></div>
            {!exceptions?.unassigned_people?.length ? (
              <div className="empty"><b>All active people have role templates and access roles.</b></div>
            ) : (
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
                        <button className="primary smallbtn" disabled={busy || c.user_id === me?.user?.user_id} onClick={() => decideCorrection(c.id, true)}>Approve</button>
                        <button className="secondary smallbtn" disabled={busy || c.user_id === me?.user?.user_id} onClick={() => decideCorrection(c.id, false)}>Reject</button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {tab === 'history' && (
        <section className="panel">
          <div className="panelhead"><div><h2>Correction Decision History</h2></div></div>
          {history.length === 0 ? (
            <div className="empty"><b>No decided corrections yet.</b></div>
          ) : (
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
          )}
        </section>
      )}

      {tab === 'leaves' && (
        <section className="panel">
          <div className="panelhead"><div><h2>Leave Requests</h2></div></div>
          {leaves.length === 0 ? (
            <div className="empty"><b>No leave intervals recorded.</b></div>
          ) : (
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
          )}
        </section>
      )}

      {tab === 'policy' && (
        <section className="panel">
          <div className="panelhead"><div><h2>Configure Attendance Policy</h2><p>Group policies ({policies.map((p) => p.group_key).join(', ') || 'default'})</p></div></div>
          <form className="formgrid" onSubmit={savePolicy}>
            <label>Policy group key<input value={groupKey} onChange={(e) => setGroupKey(e.target.value)} required /></label>
            <label>Daily net target (hours)<input type="number" step="0.25" min="0.5" max="16" value={targetHours} onChange={(e) => setTargetHours(Number(e.target.value))} required /></label>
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
            <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}><input type="checkbox" checked={autoStart} onChange={(e) => setAutoStart(e.target.checked)} /> Auto-start work session on login</label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}><input type="checkbox" checked={overtime} onChange={(e) => setOvertime(e.target.checked)} /> Allow overtime beyond target</label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}><input type="checkbox" checked={overnight} onChange={(e) => setOvernight(e.target.checked)} /> Allow overnight shifts across cutoff</label>
            <div className="full"><button className="primary" disabled={busy}>Save Policy</button></div>
          </form>
        </section>
      )}
    </>
  );
}
