'use client';
import { useEffect, useState } from 'react';
import { apiFetch, fmtDateTime, hasPerm, statusLabel } from '../../lib/api';
import type { MeResponse, TaskItem } from '../../lib/types';
import TaskDetailModal from '../TaskDetailModal';

type Props = { me: MeResponse | null };

export default function ReviewInboxView({ me }: Props) {
  const [tab, setTab] = useState<'tasks' | 'actuals' | 'targets' | 'attendance'>('tasks');
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [cycles, setCycles] = useState<any[]>([]);
  const [pendingActuals, setPendingActuals] = useState<any[]>([]);
  const [targetChanges, setTargetChanges] = useState<any[]>([]);
  const [corrections, setCorrections] = useState<any[]>([]);
  const [people, setPeople] = useState<any[]>([]);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [notice, setNotice] = useState('');

  const tz = me?.user?.timezone;

  async function load() {
    if (!me) return;
    setLoading(true);
    setErr('');
    try {
      const [tRes, cycRes, corrRes, orgRes] = await Promise.all([
        apiFetch<TaskItem[]>('/tasks?status=submitted_for_review&scope=team').catch(() => []),
        apiFetch<any[]>('/cycles').catch(() => []),
        hasPerm(me, 'attendance', 'approve') ? apiFetch<any[]>('/attendance/corrections/pending').catch(() => []) : Promise.resolve([]),
        hasPerm(me, 'org', 'view') ? apiFetch('/admin/organization').catch(() => ({ people: [] })) : Promise.resolve({ people: [] }),
      ]);
      setTasks(Array.isArray(tRes) ? tRes : []);
      setCycles(Array.isArray(cycRes) ? cycRes : []);
      setCorrections(Array.isArray(corrRes) ? corrRes : []);
      setPeople(orgRes?.people || []);

      const activeCycles = (cycRes || []).filter((c: any) => ['active', 'under_review', 'published'].includes(c.status));
      if (hasPerm(me, 'goals', 'approve') && activeCycles.length > 0) {
        const allAct: any[] = [];
        const allTc: any[] = [];
        for (const c of activeCycles) {
          const [pa, tc] = await Promise.all([
            apiFetch<any[]>(`/cycles/${c.id}/actuals/pending`).catch(() => []),
            apiFetch<any[]>(`/cycles/${c.id}/target-changes`).catch(() => []),
          ]);
          allAct.push(...(pa || []).map((x) => ({ ...x, cycle_name: c.name })));
          allTc.push(...(tc || []).filter((x) => x.status === 'pending').map((x) => ({ ...x, cycle_name: c.name })));
        }
        setPendingActuals(allAct);
        setTargetChanges(allTc);
      } else {
        setPendingActuals([]);
        setTargetChanges([]);
      }
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
  }, [me?.user?.user_id]);

  async function decideActual(id: string, approve: boolean) {
    const comment = window.prompt(approve ? 'Optional approval note:' : 'Rejection reason:');
    if (!approve && (!comment || !comment.trim())) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/cycles/actuals/${id}/decision`, { method: 'POST', body: { approve, comment: comment || null } });
      setNotice(approve ? 'KPI actual approved.' : 'KPI actual rejected.');
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function decideTargetChange(id: string, approve: boolean) {
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/cycles/target-changes/${id}/decision`, { method: 'POST', body: { approve } });
      setNotice(approve ? 'Target change approved (new assignment revision created).' : 'Target change rejected.');
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function decideCorrection(id: string, approve: boolean) {
    const reason = window.prompt(approve ? 'Approval reason (required):' : 'Rejection reason (required):');
    if (!reason || reason.trim().length < 3) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/attendance/corrections/${id}/decision`, {
        method: 'POST',
        body: { approve, reason: reason.trim() },
      });
      setNotice(approve ? 'Attendance correction approved and adjustment appended.' : 'Attendance correction rejected.');
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="tabs">
        <button className={`tab ${tab === 'tasks' ? 'active' : ''}`} onClick={() => setTab('tasks')}>Task Submissions ({tasks.length})</button>
        <button className={`tab ${tab === 'actuals' ? 'active' : ''}`} onClick={() => setTab('actuals')}>KPI Actuals ({pendingActuals.length})</button>
        <button className={`tab ${tab === 'targets' ? 'active' : ''}`} onClick={() => setTab('targets')}>Target Changes ({targetChanges.length})</button>
        <button className={`tab ${tab === 'attendance' ? 'active' : ''}`} onClick={() => setTab('attendance')}>Attendance Corrections ({corrections.length})</button>
      </div>

      {err && <div className="errorbox" role="alert"><span>{err}</span><button onClick={() => setErr('')}>×</button></div>}
      {notice && <div className="hint"><span>{notice}</span><button className="secondary smallbtn" onClick={() => setNotice('')}>Dismiss</button></div>}

      {loading ? (
        <section className="panel"><div className="empty"><b>Loading review queue...</b></div></section>
      ) : tab === 'tasks' ? (
        <section className="panel">
          <div className="panelhead"><div><h2>Tasks Submitted for Review</h2><p>Click any submission to inspect evidence, rate quality (1–5), and accept or request changes</p></div></div>
          {tasks.length === 0 ? (
            <div className="empty"><b>No tasks currently awaiting review.</b></div>
          ) : (
            <table>
              <thead><tr><th>Task</th><th>Owner</th><th>Evidence / Checklist</th><th>Due</th><th>Action</th></tr></thead>
              <tbody>
                {tasks.map((t) => (
                  <tr key={t.id} className="clickrow" onClick={() => setSelectedTaskId(t.id)}>
                    <td><strong>{t.title}</strong><div><small style={{ color: 'var(--muted)' }}>{t.cycle_name || 'No cycle'}</small></div></td>
                    <td>{t.owner_name || '—'}</td>
                    <td>{t.checklist_met ?? 0}/{t.checklist_total ?? 0} criteria · {t.evidence_count ?? 0} evidence</td>
                    <td>{t.due_at ? fmtDateTime(t.due_at, tz) : t.no_deadline_reason || '—'}</td>
                    <td><button className="primary smallbtn" onClick={(e) => { e.stopPropagation(); setSelectedTaskId(t.id); }}>Inspect & Decide</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      ) : tab === 'actuals' ? (
        <section className="panel">
          <div className="panelhead"><div><h2>Pending KPI Actual Submissions</h2></div></div>
          {pendingActuals.length === 0 ? (
            <div className="empty"><b>No pending KPI actuals to review.</b></div>
          ) : (
            <table>
              <thead><tr><th>Cycle / Person</th><th>KPI</th><th>Target</th><th>Submitted Actual</th><th>Evidence</th><th>Decision</th></tr></thead>
              <tbody>
                {pendingActuals.map((a) => (
                  <tr key={a.id}>
                    <td><strong>{a.user_name}</strong><div><small>{a.cycle_name}</small></div></td>
                    <td>{a.kpi_snapshot?.kpi_name}</td>
                    <td>{a.target} {a.kpi_snapshot?.unit || ''}</td>
                    <td><strong>{a.value}</strong>{a.denominator ? ` / ${a.denominator}` : ''}</td>
                    <td>{(a.evidence || []).map((e: any) => e.note || e.url || e.kind).join('; ') || 'None'}</td>
                    <td>
                      <div className="btn-row">
                        <button className="primary smallbtn" disabled={busy || a.entered_by === me?.user?.user_id} onClick={() => decideActual(a.id, true)}>Approve</button>
                        <button className="secondary smallbtn" disabled={busy || a.entered_by === me?.user?.user_id} onClick={() => decideActual(a.id, false)}>Reject</button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      ) : tab === 'targets' ? (
        <section className="panel">
          <div className="panelhead"><div><h2>Pending Target Change Requests</h2></div></div>
          {targetChanges.length === 0 ? (
            <div className="empty"><b>No pending target change requests.</b></div>
          ) : (
            <table>
              <thead><tr><th>Cycle / Person</th><th>KPI</th><th>Current → Proposed</th><th>Effective From</th><th>Reason</th><th>Decision</th></tr></thead>
              <tbody>
                {targetChanges.map((tc) => (
                  <tr key={tc.id}>
                    <td><strong>{tc.user_name}</strong><div><small>{tc.cycle_name}</small></div></td>
                    <td>{tc.kpi_name}</td>
                    <td>{tc.current_target} → <strong>{tc.proposed_target}</strong></td>
                    <td>{tc.effective_from}</td>
                    <td>{tc.reason}</td>
                    <td>
                      <div className="btn-row">
                        <button className="primary smallbtn" disabled={busy} onClick={() => decideTargetChange(tc.id, true)}>Approve</button>
                        <button className="secondary smallbtn" disabled={busy} onClick={() => decideTargetChange(tc.id, false)}>Reject</button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      ) : (
        <section className="panel">
          <div className="panelhead"><div><h2>Pending Attendance Corrections</h2><p>Approving appends an auditable adjustment without modifying source segments</p></div></div>
          {corrections.length === 0 ? (
            <div className="empty"><b>No pending attendance corrections in your scope.</b></div>
          ) : (
            <table>
              <thead><tr><th>Person</th><th>Workday</th><th>Proposed Delta</th><th>Reason</th><th>Requested</th><th>Decision</th></tr></thead>
              <tbody>
                {corrections.map((c) => (
                  <tr key={c.id}>
                    <td><strong>{c.user_name}</strong><div><small>{c.team_name || ''}</small></div></td>
                    <td>{c.workday}</td>
                    <td>{Math.round(c.proposed_delta_work_seconds / 60)} min</td>
                    <td>{c.reason}</td>
                    <td>{fmtDateTime(c.requested_at, tz)}</td>
                    <td>
                      <div className="btn-row">
                        <button className="primary smallbtn" disabled={busy} onClick={() => decideCorrection(c.id, true)}>Approve</button>
                        <button className="secondary smallbtn" disabled={busy} onClick={() => decideCorrection(c.id, false)}>Reject</button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {selectedTaskId && (
        <TaskDetailModal taskId={selectedTaskId} me={me} people={people} onClose={() => setSelectedTaskId(null)} onUpdated={load} />
      )}
    </>
  );
}
