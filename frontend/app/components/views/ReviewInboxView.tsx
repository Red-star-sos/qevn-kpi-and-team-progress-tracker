'use client';
import { useEffect, useState } from 'react';
import { apiFetch, fmtDateTime, hasPerm, initials, statusLabel } from '../../lib/api';
import type { MeResponse, TaskItem } from '../../lib/types';
import ConfirmDialog from '../ConfirmDialog';
import TaskDetailModal from '../TaskDetailModal';

function Who({ name, avatar, sub }: { name?: string | null; avatar?: string | null; sub?: string | null }) {
  return (
    <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
      <div className="avatar" style={{ width: 28, height: 28, overflow: 'hidden', flexShrink: 0 }}>{avatar ? <img src={avatar} alt="" className="avatar-img" /> : initials(name || '?')}</div>
      <div><strong>{name || '—'}</strong>{sub ? <div><small style={{ color: 'var(--muted)' }}>{sub}</small></div> : null}</div>
    </div>
  );
}

type Props = { me: MeResponse | null };

export default function ReviewInboxView({ me }: Props) {
  const [tab, setTab] = useState<'tasks' | 'actuals' | 'targets' | 'attendance' | 'reviews'>('tasks');
  const [reviewFeed, setReviewFeed] = useState<any[]>([]);
  const [decision, setDecision] = useState<{ kind: 'actual' | 'correction'; id: string; approve: boolean } | null>(null);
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
      setReviewFeed(await apiFetch<any[]>('/daily/reviews/feed').catch(() => []));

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

  async function decideActual(id: string, approve: boolean, comment: string) {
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

  async function decideCorrection(id: string, approve: boolean, reason: string) {
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/attendance/corrections/${id}/decision`, {
        method: 'POST',
        body: { approve, reason },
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
        <button className={`tab ${tab === 'reviews' ? 'active' : ''}`} onClick={() => setTab('reviews')}>Employee Reviews &amp; EOD Feedback ({reviewFeed.length})</button>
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
            <div className="tablewrap"><table>
              <thead><tr><th>Task</th><th>Owner</th><th>Submitted</th><th>Evidence / Checklist</th><th>Due</th><th>Action</th></tr></thead>
              <tbody>
                {tasks.map((t) => (
                  <tr key={t.id} className="clickrow" onClick={() => setSelectedTaskId(t.id)}>
                    <td><strong>{t.title}</strong><div><small style={{ color: 'var(--muted)' }}>{t.cycle_name || 'No cycle'}</small></div></td>
                    <td><Who name={t.owner_name} avatar={(t as any).owner_avatar_url} sub={t.owner_role_title} /></td>
                    <td>{(t as any).submitted_at ? fmtDateTime((t as any).submitted_at, tz) : '—'}</td>
                    <td>{t.checklist_met ?? 0}/{t.checklist_total ?? 0} criteria · {t.evidence_count ?? 0} evidence</td>
                    <td>{t.due_at ? fmtDateTime(t.due_at, tz) : t.no_deadline_reason || '—'}</td>
                    <td><button className="primary smallbtn" onClick={(e) => { e.stopPropagation(); setSelectedTaskId(t.id); }}>Inspect & Decide</button></td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          )}
        </section>
      ) : tab === 'actuals' ? (
        <section className="panel">
          <div className="panelhead"><div><h2>Pending KPI Actual Submissions</h2></div></div>
          {pendingActuals.length === 0 ? (
            <div className="empty"><b>No pending KPI actuals to review.</b></div>
          ) : (
            <div className="tablewrap"><table>
              <thead><tr><th>Cycle / Person</th><th>KPI</th><th>Target</th><th>Submitted Actual</th><th>Entered</th><th>Evidence</th><th>Decision</th></tr></thead>
              <tbody>
                {pendingActuals.map((a) => (
                  <tr key={a.id}>
                    <td><Who name={a.user_name} avatar={a.user_avatar_url} sub={a.cycle_name} /></td>
                    <td>{a.kpi_snapshot?.kpi_name}</td>
                    <td>{a.target} {a.kpi_snapshot?.unit || ''}</td>
                    <td><strong>{a.value}</strong>{a.denominator ? ` / ${a.denominator}` : ''}</td>
                    <td>{a.entered_at ? fmtDateTime(a.entered_at, tz) : '—'}<div><small className="muted">by {a.entered_by_name || '—'}</small></div></td>
                    <td>{(a.evidence || []).map((e: any) => e.note || e.url || e.kind).join('; ') || 'None'}</td>
                    <td>
                      <div className="btn-row">
                        <button className="primary smallbtn" disabled={busy || a.entered_by === me?.user?.user_id} onClick={() => setDecision({ kind: 'actual', id: a.id, approve: true })}>Approve</button>
                        <button className="secondary smallbtn" disabled={busy || a.entered_by === me?.user?.user_id} onClick={() => setDecision({ kind: 'actual', id: a.id, approve: false })}>Reject</button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          )}
        </section>
      ) : tab === 'targets' ? (
        <section className="panel">
          <div className="panelhead"><div><h2>Pending Target Change Requests</h2></div></div>
          {targetChanges.length === 0 ? (
            <div className="empty"><b>No pending target change requests.</b></div>
          ) : (
            <div className="tablewrap"><table>
              <thead><tr><th>Cycle / Person</th><th>KPI</th><th>Current → Proposed</th><th>Effective From</th><th>Requested By</th><th>Reason</th><th>Decision</th></tr></thead>
              <tbody>
                {targetChanges.map((tc) => (
                  <tr key={tc.id}>
                    <td><Who name={tc.user_name} avatar={tc.user_avatar_url} sub={tc.cycle_name} /></td>
                    <td>{tc.kpi_name}</td>
                    <td>{tc.current_target} → <strong>{tc.proposed_target}</strong></td>
                    <td>{tc.effective_from}</td>
                    <td>{tc.requested_by_name || '—'}</td>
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
            </table></div>
          )}
        </section>
      ) : tab === 'reviews' ? (
        <section className="panel">
          <div className="panelhead"><div><h2>Employee Reviews &amp; EOD Feedback</h2><p>Shared feedback and task review decisions, linked to the employee</p></div></div>
          {reviewFeed.length === 0 ? <div className="empty"><b>No reviews or feedback in your scope yet.</b></div> : (
            <div className="tablewrap"><table>
              <thead><tr><th>Employee</th><th>Type</th><th>Content</th><th>By</th><th>Date</th></tr></thead>
              <tbody>{reviewFeed.map((r) => (
                <tr key={`${r.kind}-${r.id}`}>
                  <td><Who name={r.subject_name} avatar={r.subject_avatar} sub={r.subject_role} /></td>
                  <td><span className="pill">{r.kind === 'feedback' ? 'Shared feedback' : `Task review · ${statusLabel(r.decision || '')}${r.rating ? ` · ${r.rating}/5` : ''}`}</span>{r.task_title && <div><small className="muted">{r.task_title}</small></div>}</td>
                  <td>{r.content || '—'}</td>
                  <td>{r.author_name}</td>
                  <td>{fmtDateTime(r.at, tz)}</td>
                </tr>))}</tbody>
            </table></div>)}
        </section>
      ) : (
        <section className="panel">
          <div className="panelhead"><div><h2>Pending Attendance Corrections</h2><p>Approving appends an auditable adjustment without modifying source segments</p></div></div>
          {corrections.length === 0 ? (
            <div className="empty"><b>No pending attendance corrections in your scope.</b></div>
          ) : (
            <div className="tablewrap"><table>
              <thead><tr><th>Person</th><th>Workday</th><th>Proposed Delta</th><th>Reason</th><th>Submitted</th><th>Decision</th></tr></thead>
              <tbody>
                {corrections.map((c) => (
                  <tr key={c.id}>
                    <td><Who name={c.user_name} avatar={c.user_avatar_url} sub={c.team_name} /></td>
                    <td>{c.workday}</td>
                    <td>{Math.round(c.proposed_delta_work_seconds / 60)} min</td>
                    <td>{c.reason}</td>
                    <td>{fmtDateTime(c.requested_at, tz)}</td>
                    <td>
                      <div className="btn-row">
                        <button className="primary smallbtn" disabled={busy} onClick={() => setDecision({ kind: 'correction', id: c.id, approve: true })}>Approve</button>
                        <button className="secondary smallbtn" disabled={busy} onClick={() => setDecision({ kind: 'correction', id: c.id, approve: false })}>Reject</button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          )}
        </section>
      )}

      {decision && (
        <ConfirmDialog
          title={`${decision.approve ? 'Approve' : 'Reject'} ${decision.kind === 'actual' ? 'KPI actual' : 'attendance correction'}`}
          confirmLabel={decision.approve ? 'Approve' : 'Reject'} danger={!decision.approve}
          reasonLabel={decision.kind === 'correction' ? 'Decision reason' : decision.approve ? 'Approval note (optional)' : 'Rejection reason'}
          reasonRequired={decision.kind === 'correction' || !decision.approve}
          onCancel={() => setDecision(null)}
          onConfirm={async (reason) => { const d = decision; setDecision(null); if (d.kind === 'actual') await decideActual(d.id, d.approve, reason); else await decideCorrection(d.id, d.approve, reason); }}
        />
      )}

      {selectedTaskId && (
        <TaskDetailModal taskId={selectedTaskId} me={me} people={people} onClose={() => setSelectedTaskId(null)} onUpdated={load} />
      )}
    </>
  );
}
