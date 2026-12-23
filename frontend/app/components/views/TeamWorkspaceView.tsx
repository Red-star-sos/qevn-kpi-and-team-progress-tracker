'use client';
import { useEffect, useState } from 'react';
import { apiFetch, fmtDateTime, fmtSeconds, fmtShortHours, hasPerm, statusLabel } from '../../lib/api';
import Skeleton from '../Skeleton';
import type { HealthReportResponse, MeResponse, TaskItem, TeamTrackerMember } from '../../lib/types';
import ForecastDrawer from '../ForecastDrawer';
import StatusChip from '../StatusChip';
import TaskCreateModal from '../TaskCreateModal';
import TaskDetailModal from '../TaskDetailModal';
import Employee360 from '../Employee360';
import { EodFeed } from '../EodActivity';
import InformMailModal from '../InformMailModal';

type Props = { me: MeResponse | null };

export default function TeamWorkspaceView({ me }: Props) {
  const [mailTo, setMailTo] = useState<{ name: string; email: string } | null>(null);
  const [profile, setProfile] = useState<{ id: string; name: string; email: string } | null>(null);
  const [tab, setTab] = useState<'tasks' | 'tracker' | 'health' | 'attendance' | 'checkins' | 'escalations'>('tracker');
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [tracker, setTracker] = useState<TeamTrackerMember[]>([]);
  const [trackerFilter, setTrackerFilter] = useState<'all' | 'intern' | 'employee'>('all');
  const [expandedUserId, setExpandedUserId] = useState<string | null>(null);
  const [prefillOwnerId, setPrefillOwnerId] = useState<string | undefined>(undefined);
  const [teamAtt, setTeamAtt] = useState<any[]>([]);
  const [checkIns, setCheckIns] = useState<any[]>([]);
  const [escalations, setEscalations] = useState<any[]>([]);
  const [people, setPeople] = useState<any[]>([]);
  const [departments, setDepartments] = useState<any[]>([]);
  const [teams, setTeams] = useState<any[]>([]);
  const [cycles, setCycles] = useState<any[]>([]);
  const [health, setHealth] = useState<HealthReportResponse | null>(null);
  const [healthLoading, setHealthLoading] = useState(false);
  const [healthErr, setHealthErr] = useState('');
  const [healthCycleId, setHealthCycleId] = useState('');
  const [healthDeptId, setHealthDeptId] = useState('');
  const [healthTeamId, setHealthTeamId] = useState('');
  const [healthStatusFilter, setHealthStatusFilter] = useState('');
  const [healthSort, setHealthSort] = useState<'risk' | 'attainment' | 'name'>('risk');
  const [healthGroup, setHealthGroup] = useState<'persons' | 'kras'>('persons');
  const [forecastAssId, setForecastAssId] = useState<string | null>(null);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [createMode, setCreateMode] = useState<'single' | 'bulk' | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [notice, setNotice] = useState('');

  // Check-in / Feedback form
  const [ciUser, setCiUser] = useState('');
  const [ciCadence, setCiCadence] = useState('weekly');
  const [ciDate, setCiDate] = useState(new Date().toISOString().slice(0, 10));
  const [ciNotes, setCiNotes] = useState('');
  const [ciVisibility, setCiVisibility] = useState<'shared' | 'private'>('shared');

  const tz = me?.user?.timezone;

  async function load() {
    if (!me) return;
    setLoading(true);
    setErr('');
    try {
      const [tRes, attRes, trkRes, ciRes, escRes, orgRes, assRes, cycRes] = await Promise.all([
        apiFetch<TaskItem[]>('/tasks?scope=team').catch(() => []),
        hasPerm(me, 'attendance', 'view') ? apiFetch<any[]>('/attendance/team').catch(() => []) : Promise.resolve([]),
        apiFetch<TeamTrackerMember[]>('/admin/team-tracker').catch(() => []),
        apiFetch<any[]>('/daily/check-ins').catch(() => []),
        apiFetch<any[]>('/daily/escalations').catch(() => []),
        hasPerm(me, 'org', 'view') ? apiFetch('/admin/organization').catch(() => ({ people: [], teams: [], departments: [] })) : Promise.resolve({ people: [], teams: [], departments: [] }),
        apiFetch('/tasks/assignees').catch(() => ({ people: [], teams: [], cycles: [] })),
        hasPerm(me, 'cycles', 'view') ? apiFetch<any[]>('/cycles').catch(() => []) : Promise.resolve([]),
      ]);
      setTasks(Array.isArray(tRes) ? tRes : []);
      setTeamAtt(Array.isArray(attRes) ? attRes : []);
      setTracker(Array.isArray(trkRes) ? trkRes : []);
      setCheckIns(Array.isArray(ciRes) ? ciRes : []);
      setEscalations(Array.isArray(escRes) ? escRes : []);
      const resolvedPeople = assRes?.people?.length ? assRes.people : (orgRes?.people || []);
      setPeople(resolvedPeople);
      setDepartments(orgRes?.departments || []);
      setTeams(assRes?.teams?.length ? assRes.teams : (orgRes?.teams || []));
      const resolvedCycles = Array.isArray(cycRes) && cycRes.length ? cycRes : (assRes?.cycles || []);
      setCycles(resolvedCycles);
      const prefCycle = resolvedCycles.find((c: any) => ['active', 'under_review', 'published'].includes(c.status)) || resolvedCycles?.[0];
      if (prefCycle && !healthCycleId) setHealthCycleId(prefCycle.id);
      if (!ciUser && resolvedPeople.length) {
        const firstOther = resolvedPeople.find((p: any) => p.id !== me.user.user_id);
        if (firstOther) setCiUser(firstOther.id);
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

  useEffect(() => {
    function onRealtime(ev: Event) {
      const detail = (ev as CustomEvent).detail || {};
      const type = String(detail.type || '');
      if (type.startsWith('attendance.') || type.startsWith('task.')) {
        load().catch(() => {});
      }
    }
    window.addEventListener('qevn:realtime', onRealtime);
    return () => window.removeEventListener('qevn:realtime', onRealtime);
  }, [me?.user?.user_id]);

  async function loadHealth() {
    if (!me) return;
    setHealthLoading(true);
    setHealthErr('');
    try {
      const qs = new URLSearchParams();
      if (healthCycleId) qs.set('cycle_id', healthCycleId);
      if (healthDeptId) qs.set('department_id', healthDeptId);
      if (healthTeamId) qs.set('team_id', healthTeamId);
      if (healthStatusFilter) qs.set('status', healthStatusFilter);
      qs.set('sort', healthSort);
      qs.set('limit', '100');
      const res = await apiFetch<HealthReportResponse>(`/reports/health?${qs.toString()}`);
      setHealth(res);
    } catch (e: any) {
      setHealth(null);
      setHealthErr(e.message || 'Unable to load KPI health roll-up.');
    } finally {
      setHealthLoading(false);
    }
  }

  useEffect(() => {
    if (tab === 'health' && me) {
      loadHealth();
    }
  }, [tab, me?.user?.user_id, healthCycleId, healthDeptId, healthTeamId, healthStatusFilter, healthSort]);

  async function submitCheckIn(e: React.FormEvent) {
    e.preventDefault();
    if (!ciUser || !ciNotes.trim()) return;
    setErr('');
    try {
      await apiFetch('/daily/check-ins', {
        method: 'POST',
        body: {
          subject_user_id: ciUser,
          cadence: ciCadence,
          scheduled_for: ciDate,
          notes: ciNotes.trim(),
          visibility: ciVisibility,
        },
      });
      setCiNotes('');
      setNotice(`Check-in recorded (${ciVisibility}).`);
      load();
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function resolveEsc(id: string) {
    try {
      await apiFetch(`/daily/escalations/${id}/resolve`, { method: 'POST' });
      setNotice('Escalation marked resolved.');
      load();
    } catch (e: any) {
      setErr(e.message);
    }
  }

  return (
    <>
      <div className="tabs">
        <button className={`tab ${tab === 'tracker' ? 'active' : ''}`} onClick={() => setTab('tracker')}>Dev &amp; Intern Tracker ({tracker.length})</button>
        <button className={`tab ${tab === 'tasks' ? 'active' : ''}`} onClick={() => setTab('tasks')}>Team Workload ({tasks.length})</button>
        <button className={`tab ${tab === 'health' ? 'active' : ''}`} onClick={() => setTab('health')}>KPI Health Roll-up</button>
        <button className={`tab ${tab === 'attendance' ? 'active' : ''}`} onClick={() => setTab('attendance')}>Team Attendance ({teamAtt.length})</button>
        <button className={`tab ${tab === 'checkins' ? 'active' : ''}`} onClick={() => setTab('checkins')}>1:1 Check-ins ({checkIns.length})</button>
        <button className={`tab ${tab === 'escalations' ? 'active' : ''}`} onClick={() => setTab('escalations')}>Blocker Escalations ({escalations.length})</button>
      </div>

      {err && <div className="errorbox" role="alert"><span>{err}</span><button onClick={() => setErr('')}>×</button></div>}
      {notice && <div className="hint"><span>{notice}</span><button className="secondary smallbtn" onClick={() => setNotice('')}>Dismiss</button></div>}

      {tab === 'tracker' && (
        <section className="panel">
          <div className="panelhead">
            <div>
              <h2>Developers &amp; Interns — Attendance &amp; Task Tracker</h2>
              <p>Inspect every team member’s live session, break reason, 7-day consistency, and all assigned tasks</p>
            </div>
            <div className="btn-row">
              <button type="button" className={trackerFilter === 'all' ? 'primary smallbtn' : 'secondary smallbtn'} onClick={() => setTrackerFilter('all')}>
                All ({tracker.length})
              </button>
              <button type="button" className={trackerFilter === 'intern' ? 'primary smallbtn' : 'secondary smallbtn'} onClick={() => setTrackerFilter('intern')}>
                Interns ({tracker.filter((m) => m.employment_type === 'intern').length})
              </button>
              <button type="button" className={trackerFilter === 'employee' ? 'primary smallbtn' : 'secondary smallbtn'} onClick={() => setTrackerFilter('employee')}>
                Developers / Staff ({tracker.filter((m) => m.employment_type !== 'intern').length})
              </button>
              {hasPerm(me, 'tasks', 'create') && (
                <button type="button" className="primary smallbtn" onClick={() => { setPrefillOwnerId(undefined); setCreateMode('single'); }}>
                  + Assign Task
                </button>
              )}
            </div>
          </div>

          {tracker.length === 0 ? (
            <div className="empty"><b>No scoped team members found yet.</b></div>
          ) : (
            <div style={{ display: 'grid', gap: 12 }}>
              {tracker
                .filter((m) => trackerFilter === 'all' || (trackerFilter === 'intern' ? m.employment_type === 'intern' : m.employment_type !== 'intern'))
                .map((m) => {
                  const isExp = expandedUserId === m.user_id;
                  return (
                    <article key={m.user_id} className="card-sub" style={{ display: 'grid', gap: 10 }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
                          <span className={`presence-dot ${m.attendance.status}`} />
                          <div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                              <strong style={{ fontSize: 14 }}>{m.name}</strong>
                              {m.is_admin ? <span className="admin-badge">Admin</span> : <span className="role-chip-sm">{m.employment_type}</span>}
                              {m.role_title && <small style={{ color: 'var(--muted)' }}>{m.role_title}</small>}
                              {m.github_username && (
                                <a href={`https://github.com/${m.github_username}`} target="_blank" rel="noreferrer" className="more" style={{ fontSize: 11.5 }}>
                                  @{m.github_username} ↗
                                </a>
                              )}
                            </div>
                            <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 2 }}>
                              Today: <strong className="mono">{fmtShortHours(m.attendance.net_seconds)}</strong> / {fmtShortHours(m.attendance.target_seconds)} · Break: <span className="mono">{fmtShortHours(m.attendance.break_seconds)}</span> · 7d Total: <strong className="mono">{fmtShortHours(m.attendance.week_net_seconds)}</strong> ({m.attendance.week_days_worked} days) · {m.git_events_count} git events
                            </div>
                            {m.attendance.status === 'on_break' && m.attendance.break_reason && (
                              <div style={{ fontSize: 11.5, color: 'var(--amber-ink)', background: 'var(--amber-bg)', padding: '3px 8px', borderRadius: 6, marginTop: 4, display: 'inline-block' }}>
                                Break ({m.attendance.break_type || 'break'}): {m.attendance.break_reason}
                              </div>
                            )}
                          </div>
                        </div>

                        <div className="btn-row">
                          <span className={`pill ${m.attendance.status === 'on_break' ? 'warn' : m.attendance.status === 'working' || m.attendance.status === 'target_met' ? '' : 'neutral'}`}>
                            {statusLabel(m.attendance.status)}
                          </span>
                          <span className="pill info">
                            {m.task_counts.active} active · {m.task_counts.completed} done
                            {m.task_counts.overdue > 0 ? ` · ${m.task_counts.overdue} overdue` : ''}
                          </span>
                          <button
                            type="button"
                            className="secondary smallbtn"
                            onClick={() => setExpandedUserId(isExp ? null : m.user_id)}
                          >
                            {isExp ? 'Hide Tasks ▲' : `Inspect Tasks (${m.tasks.length}) ▼`}
                          </button>
                          {hasPerm(me, 'tasks', 'create') && (
                            <button
                              type="button"
                              className="primary smallbtn"
                              onClick={() => { setPrefillOwnerId(m.user_id); setCreateMode('single'); }}
                            >
                              + Assign
                            </button>
                          )}
                        </div>
                      </div>

                      {isExp && (
                        <div style={{ borderTop: '1px solid var(--line)', paddingTop: 10 }}>
                          {m.tasks.length === 0 ? (
                            <div style={{ fontSize: 12, color: 'var(--muted)' }}>No tasks assigned to {m.name} yet. Click + Assign to send one.</div>
                          ) : (
                            <div className="tablewrap">
                              <table>
                                <thead><tr><th>Task</th><th>Status</th><th>Priority</th><th>Checklist</th><th>Due</th></tr></thead>
                                <tbody>
                                  {m.tasks.map((tk) => (
                                    <tr key={tk.id} className="clickrow" onClick={() => setSelectedTaskId(tk.id)}>
                                      <td><strong>{tk.title}</strong></td>
                                      <td>
                                        <span className={`pill ${tk.status === 'blocked' || tk.overdue ? 'bad' : tk.status === 'submitted_for_review' ? 'info' : tk.status === 'accepted_completed' ? '' : 'neutral'}`}>
                                          {statusLabel(tk.status)}
                                        </span>
                                      </td>
                                      <td>{tk.priority}</td>
                                      <td className="mono">{tk.checklist_met}/{tk.checklist_total}</td>
                                      <td>{tk.due_at ? fmtDateTime(tk.due_at, tz) : tk.no_deadline_reason || '—'}</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                          )}
                        </div>
                      )}
                    </article>
                  );
                })}
            </div>
          )}
        </section>
      )}

      {tab === 'tasks' && (
        <section className="panel">
          <div className="panelhead">
            <div><h2>Team Task Queue & Capacity</h2><p>Rebalance workload, inspect deliverables, and track overdue items</p></div>
            <div className="btn-row">
              {hasPerm(me, 'tasks', 'assign') && <button className="secondary" onClick={() => setCreateMode('bulk')}>Bulk Assign</button>}
              {hasPerm(me, 'tasks', 'create') && <button className="primary" onClick={() => setCreateMode('single')}>+ Assign Task</button>}
            </div>
          </div>
          {loading ? (
            <Skeleton rows={4} label="Loading team tasks" />
          ) : tasks.length === 0 ? (
            <div className="empty"><b>No tasks in your team scope.</b></div>
          ) : (
            <div className="tablewrap">
              <table>
                <thead><tr><th>Task</th><th>Owner</th><th>Reviewer</th><th>Status</th><th>Priority</th><th>Due</th></tr></thead>
                <tbody>
                  {tasks.map((t) => (
                    <tr key={t.id} className="clickrow" onClick={() => setSelectedTaskId(t.id)}>
                      <td><strong>{t.title}</strong></td>
                      <td>{t.owner_name || t.team_name || 'Queue'}</td>
                      <td>{t.reviewer_name || 'Manager'}</td>
                      <td>
                        <span className={`pill ${t.status === 'blocked' || t.overdue ? 'bad' : t.status === 'submitted_for_review' ? 'info' : 'neutral'}`}>
                          {statusLabel(t.status)}
                        </span>
                      </td>
                      <td>{t.priority}</td>
                      <td>{t.due_at ? fmtDateTime(t.due_at, tz) : t.no_deadline_reason || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {tab === 'attendance' && (
        <section className="panel">
          <div className="panelhead"><div><h2>Team Attendance Today</h2><p>Transparent daily work status and flags across scoped members</p></div></div>
          {teamAtt.length === 0 ? (
            <div className="empty"><b>No team attendance records visible.</b></div>
          ) : (
            <table>
              <thead><tr><th>Person</th><th>Role / Team</th><th>Status</th><th>Net Time</th><th>Break</th><th>Exceptions</th><th></th></tr></thead>
              <tbody>
                {teamAtt.map((a) => (
                  <tr key={a.user_id}>
                    <td><strong>{a.name}</strong><div><small style={{ color: 'var(--muted)' }}>{a.email}</small></div></td>
                    <td>{a.role_title || '—'} · {a.team_name || '—'}</td>
                    <td>
                      <span className={`pill ${a.status === 'needs_review' ? 'bad' : a.status === 'on_break' ? 'warn' : ''}`}>{statusLabel(a.status)}</span>
                      {a.status === 'on_break' && a.open_break_reason && (
                        <div style={{ fontSize: 11.5, color: 'var(--amber-ink)', marginTop: 4 }}>
                          {a.open_break_type || 'break'}: {a.open_break_reason}
                        </div>
                      )}
                    </td>
                    <td>{fmtSeconds(a.net_seconds)} / {fmtSeconds(a.target_seconds)}</td>
                    <td>{fmtSeconds(a.break_seconds)}</td>
                    <td>{(a.exception_flags || []).join(', ') || '—'}</td>
                    <td style={{ whiteSpace: 'nowrap' }}>
                      <button type="button" className="secondary smallbtn" onClick={() => setProfile({ id: a.user_id, name: a.name, email: a.email })}>360 View</button>{' '}
                      <button type="button" className="secondary smallbtn" onClick={() => setMailTo({ name: a.name, email: a.email })}>Inform via Mail</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {tab === 'checkins' && (
        <div className="grid-2">
          <section className="panel">
            <div className="panelhead"><div><h2>Record Manager Check-In</h2><p>Choose shared (visible to person) or private (manager-only)</p></div></div>
            <form className="formgrid" onSubmit={submitCheckIn}>
              <label>Team member
                <select value={ciUser} onChange={(e) => setCiUser(e.target.value)} required>
                  <option value="">Select person...</option>
                  {people.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
                </select>
              </label>
              <label>Cadence
                <select value={ciCadence} onChange={(e) => setCiCadence(e.target.value)}>
                  <option value="daily">Daily</option>
                  <option value="weekly">Weekly</option>
                  <option value="monthly">Monthly</option>
                  <option value="adhoc">Ad-hoc</option>
                </select>
              </label>
              <label>Date<input type="date" value={ciDate} onChange={(e) => setCiDate(e.target.value)} required /></label>
              <label>Visibility
                <select value={ciVisibility} onChange={(e) => setCiVisibility(e.target.value as any)}>
                  <option value="shared">Shared with employee</option>
                  <option value="private">Private manager note</option>
                </select>
              </label>
              <label className="full">Structured notes<textarea value={ciNotes} onChange={(e) => setCiNotes(e.target.value)} required /></label>
              <button className="primary">Save Check-in</button>
            </form>
          </section>
          <section className="panel">
            <div className="panelhead"><div><h2>Check-in History</h2></div></div>
            {checkIns.length === 0 ? (
              <div className="empty"><b>No check-ins recorded yet.</b></div>
            ) : (
              checkIns.map((ci) => (
                <div key={ci.id} className="card-sub" style={{ marginBottom: 8 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <strong>{ci.subject_name} ({ci.cadence})</strong>
                    <span className={`pill ${ci.visibility === 'private' ? 'warn' : ''}`}>{ci.visibility}</span>
                  </div>
                  <small style={{ color: 'var(--muted)' }}>{ci.scheduled_for} · By {ci.manager_name}</small>
                  <p style={{ margin: '6px 0 0' }}>{ci.notes}</p>
                </div>
              ))
            )}
          </section>
        </div>
      )}

      {tab === 'escalations' && (
        <section className="panel">
          <div className="panelhead"><div><h2>Open Blocker Escalations</h2></div></div>
          {escalations.length === 0 ? (
            <div className="empty"><b>No open blocker escalations.</b></div>
          ) : (
            <table>
              <thead><tr><th>Task</th><th>Raised By</th><th>Category</th><th>Description</th><th>Dependency Owner</th><th>Action</th></tr></thead>
              <tbody>
                {escalations.map((e) => (
                  <tr key={e.id}>
                    <td>{e.task_title || 'General'}</td>
                    <td>{e.raised_by_name}</td>
                    <td><span className="pill warn">{e.category}</span></td>
                    <td>{e.description}</td>
                    <td>{e.dependency_owner_name || '—'}</td>
                    <td><button className="primary smallbtn" onClick={() => resolveEsc(e.id)}>Resolve</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {tab === 'health' && (
        <section className="panel">
          <div className="panelhead">
            <div>
              <h2>KPI Health Roll-up</h2>
              <p>Deterministic end-of-cycle projections grouped by person and KRA inside your scope</p>
            </div>
            <span className="projection-banner">{health?.disclaimer || 'Projection, not a rating'}</span>
          </div>

          <div className="toolbar" style={{ flexWrap: 'wrap', gap: 10 }}>
            <select value={healthCycleId} onChange={(e) => setHealthCycleId(e.target.value)} aria-label="Cycle filter">
              <option value="">Active cycle (auto)</option>
              {cycles.map((c: any) => <option key={c.id} value={c.id}>{c.name} ({statusLabel(c.status)})</option>)}
            </select>
            {departments.length > 0 && (
              <select value={healthDeptId} onChange={(e) => setHealthDeptId(e.target.value)} aria-label="Department filter">
                <option value="">All accessible departments</option>
                {departments.map((d: any) => <option key={d.id} value={d.id}>{d.name}</option>)}
              </select>
            )}
            {teams.length > 0 && (
              <select value={healthTeamId} onChange={(e) => setHealthTeamId(e.target.value)} aria-label="Team filter">
                <option value="">All accessible teams</option>
                {teams.map((t: any) => <option key={t.id} value={t.id}>{t.name}</option>)}
              </select>
            )}
            <select value={healthStatusFilter} onChange={(e) => setHealthStatusFilter(e.target.value)} aria-label="Status filter">
              <option value="">All health statuses</option>
              <option value="off_track">Off track only</option>
              <option value="at_risk">At risk only</option>
              <option value="on_track">On track only</option>
              <option value="not_enough_data">Not enough data</option>
            </select>
            <select value={healthSort} onChange={(e) => setHealthSort(e.target.value as any)} aria-label="Sort order">
              <option value="risk">Sort: Highest risk first</option>
              <option value="attainment">Sort: Lowest attainment first</option>
              <option value="name">Sort: Name (A–Z)</option>
            </select>
            <div className="btn-row">
              <button type="button" className={healthGroup === 'persons' ? 'primary smallbtn' : 'secondary smallbtn'} onClick={() => setHealthGroup('persons')}>
                By Person ({health?.persons?.length || 0})
              </button>
              <button type="button" className={healthGroup === 'kras' ? 'primary smallbtn' : 'secondary smallbtn'} onClick={() => setHealthGroup('kras')}>
                By KRA ({health?.kras?.length || 0})
              </button>
            </div>
          </div>

          {health?.status_counts && (
            <div className="stats" style={{ marginBottom: 14 }}>
              <article className="stat"><span>On track</span><b>{health.status_counts.on_track}</b><small>Projected ≥ {health.cycle?.green_threshold ?? 95}%</small></article>
              <article className="stat"><span>At risk</span><b>{health.status_counts.at_risk}</b><small>Projected {health.cycle?.amber_threshold ?? 75}–{health.cycle?.green_threshold ?? 95}%</small></article>
              <article className="stat"><span>Off track</span><b>{health.status_counts.off_track}</b><small>Below {health.cycle?.amber_threshold ?? 75}%</small></article>
              <article className="stat"><span>Not enough data</span><b>{health.status_counts.not_enough_data}</b><small>Below threshold window/points</small></article>
            </div>
          )}

          {healthLoading ? (
            <div className="empty"><b>Calculating scoped health roll-up...</b></div>
          ) : healthErr ? (
            <div className="errorbox" role="alert"><span>{healthErr}</span></div>
          ) : !health || (healthGroup === 'persons' ? health.persons.length === 0 : health.kras.length === 0) ? (
            <div className="empty"><b>No KPI forecasts matched your scope and filters.</b><small>Try clearing filters or selecting an active performance cycle.</small></div>
          ) : healthGroup === 'persons' ? (
            <div className="tablewrap">
              <table>
                <thead>
                  <tr><th>Person</th><th>Team / Dept</th><th>Overall Risk</th><th>Counts</th><th>Avg Proj. Attainment</th><th>KPIs</th></tr>
                </thead>
                <tbody>
                  {health.persons.map((pr) => (
                    <tr key={pr.user_id}>
                      <td><strong>{pr.name}</strong><div><small style={{ color: 'var(--muted)' }}>{pr.role_title || pr.email || ''}</small></div></td>
                      <td>{pr.team_name || '—'}<div><small style={{ color: 'var(--muted)' }}>{pr.department_name || ''}</small></div></td>
                      <td><StatusChip status={pr.worst_status} projectedAttainment={pr.lowest_projected_attainment} showValue /></td>
                      <td style={{ fontSize: 11.5 }}>
                        {pr.status_counts.off_track} Off · {pr.status_counts.at_risk} Risk · {pr.status_counts.on_track} On · {pr.status_counts.not_enough_data} NED
                      </td>
                      <td>{pr.avg_projected_attainment !== null ? `${Number(pr.avg_projected_attainment).toFixed(1)}%` : '—'}</td>
                      <td>
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                          {pr.kpis.map((k) => (
                            <button
                              key={k.kpi_assignment_id}
                              type="button"
                              className="secondary smallbtn"
                              onClick={() => setForecastAssId(k.kpi_assignment_id)}
                            >
                              {k.kpi_name}: {k.projected_attainment !== null ? `${Number(k.projected_attainment).toFixed(0)}%` : statusLabel(k.status)}
                            </button>
                          ))}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="tablewrap">
              <table>
                <thead><tr><th>KRA</th><th>Worst Status</th><th>Assignments</th><th>On Track / At Risk / Off Track / NED</th><th>Avg Projected Attainment</th></tr></thead>
                <tbody>
                  {health.kras.map((kr) => (
                    <tr key={kr.kra_id}>
                      <td><strong>{kr.kra_name}</strong></td>
                      <td><StatusChip status={kr.worst_status} /></td>
                      <td>{kr.assignment_count}</td>
                      <td>{kr.status_counts.on_track} / {kr.status_counts.at_risk} / {kr.status_counts.off_track} / {kr.status_counts.not_enough_data}</td>
                      <td>{kr.avg_projected_attainment !== null ? `${Number(kr.avg_projected_attainment).toFixed(1)}%` : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {selectedTaskId && (
        <TaskDetailModal taskId={selectedTaskId} me={me} people={people} onClose={() => setSelectedTaskId(null)} onUpdated={load} />
      )}
      {createMode && (
        <TaskCreateModal
          mode={createMode}
          people={people}
          teams={teams}
          cycles={cycles}
          defaultOwnerId={prefillOwnerId}
          onClose={() => { setCreateMode(null); setPrefillOwnerId(undefined); }}
          onCreated={(res) => {
            if (res?.message) setNotice(res.message);
            load();
          }}
        />
      )}
      {forecastAssId && (
        <ForecastDrawer assignmentId={forecastAssId} onClose={() => setForecastAssId(null)} />
      )}
      <div style={{ marginTop: 16 }}><EodFeed title="Team activity updates" limit={10} /></div>
      {profile && (
        <div className="modalback" onClick={() => setProfile(null)}>
          <section className="panel modal wide" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
            <div className="panelhead">
              <div><h2>{profile.name}</h2><p>{profile.email}</p></div>
              <div className="btn-row">
                <button className="secondary smallbtn" onClick={() => setMailTo({ name: profile.name, email: profile.email })}>Inform via Mail</button>
                <button className="secondary smallbtn" onClick={() => setProfile(null)}>Close</button>
              </div>
            </div>
            <Employee360 userId={profile.id} me={me} people={people} />
          </section>
        </div>
      )}
      {mailTo && <InformMailModal name={mailTo.name} email={mailTo.email} onClose={() => setMailTo(null)} />}
    </>
  );
}
