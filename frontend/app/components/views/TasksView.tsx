'use client';
import { useEffect, useMemo, useState } from 'react';
import { apiFetch, fmtDate, fmtDateTime, hasPerm, statusLabel } from '../../lib/api';
import type { MeResponse, TaskItem } from '../../lib/types';
import TaskCreateModal from '../TaskCreateModal';
import TaskDetailModal from '../TaskDetailModal';

type Props = { me: MeResponse | null };

const BOARD_COLS = [
  { key: 'assigned', label: 'Assigned' },
  { key: 'in_progress', label: 'In Progress' },
  { key: 'blocked', label: 'Blocked' },
  { key: 'submitted_for_review', label: 'In Review' },
  { key: 'accepted_completed', label: 'Accepted' },
];

export default function TasksView({ me }: Props) {
  const [view, setView] = useState<'list' | 'board' | 'calendar' | 'eod'>('list');
  const isAdmin = me?.user?.role_keys?.includes('admin') || me?.user?.role_keys?.includes('hr') || me?.user?.role_keys?.includes('manager');
  const [scope, setScope] = useState<'mine' | 'team' | 'all'>(isAdmin ? 'all' : 'mine');
  const [statusFilter, setStatusFilter] = useState('');
  const [priorityFilter, setPriorityFilter] = useState('');
  const [overdueOnly, setOverdueOnly] = useState(false);
  const [search, setSearch] = useState('');
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [savedViews, setSavedViews] = useState<any[]>([]);
  const [eodList, setEodList] = useState<any[]>([]);
  const [people, setPeople] = useState<any[]>([]);
  const [teams, setTeams] = useState<any[]>([]);
  const [cycles, setCycles] = useState<any[]>([]);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [createMode, setCreateMode] = useState<'single' | 'bulk' | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [notice, setNotice] = useState('');

  // EOD form
  const [eodDate, setEodDate] = useState(new Date().toISOString().slice(0, 10));
  const [eodAcc, setEodAcc] = useState('');
  const [eodBlock, setEodBlock] = useState('');
  const [eodNext, setEodNext] = useState('');
  const [eodSummary, setEodSummary] = useState('');

  const tz = me?.user?.timezone;

  async function load() {
    if (!me) return;
    setLoading(true);
    setErr('');
    try {
      const qs = new URLSearchParams({ scope });
      if (statusFilter) qs.set('status', statusFilter);
      if (priorityFilter) qs.set('priority', priorityFilter);
      if (overdueOnly) qs.set('overdue_only', 'true');
      if (search.trim()) qs.set('q', search.trim());

      const [tRes, svRes, eodRes, assRes] = await Promise.all([
        apiFetch<TaskItem[]>(`/tasks?${qs.toString()}`),
        apiFetch<any[]>('/daily/saved-views?kind=tasks').catch(() => []),
        apiFetch<any[]>('/daily/eod').catch(() => []),
        apiFetch('/tasks/assignees').catch(() => ({ people: [], teams: [], cycles: [] })),
      ]);
      setTasks(Array.isArray(tRes) ? tRes : []);
      setSavedViews(Array.isArray(svRes) ? svRes : []);
      setEodList(Array.isArray(eodRes) ? eodRes : []);
      setPeople(assRes?.people || []);
      setTeams(assRes?.teams || []);
      setCycles(assRes?.cycles || []);
    } catch (e: any) {
      setErr(e.message || 'Could not load tasks');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
  }, [me?.user?.user_id, scope, statusFilter, priorityFilter, overdueOnly]);

  useEffect(() => {
    function onRealtime(ev: Event) {
      const detail = (ev as CustomEvent).detail || {};
      const type = String(detail.type || '');
      if (type === 'task.assigned' || type === 'task.updated') {
        load().catch(() => {});
      }
    }
    window.addEventListener('qevn:realtime', onRealtime);
    return () => window.removeEventListener('qevn:realtime', onRealtime);
  }, [me?.user?.user_id, scope, statusFilter, priorityFilter, overdueOnly]);

  useEffect(() => {
    if (typeof window !== 'undefined') {
      const tid = new URLSearchParams(window.location.search).get('task');
      if (tid) setSelectedTaskId(tid);
    }
  }, []);

  async function saveCurrentView() {
    const name = window.prompt('Name this saved task view:');
    if (!name || !name.trim()) return;
    try {
      await apiFetch('/daily/saved-views', {
        method: 'POST',
        body: { kind: 'tasks', name: name.trim(), filters: { scope, statusFilter, priorityFilter, overdueOnly, search } },
      });
      setNotice('View saved.');
      load();
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function applySavedView(sv: any) {
    const f = sv.filters || {};
    setScope(f.scope || 'mine');
    setStatusFilter(f.statusFilter || '');
    setPriorityFilter(f.priorityFilter || '');
    setOverdueOnly(Boolean(f.overdueOnly));
    setSearch(f.search || '');
  }

  async function deleteSavedView(id: string) {
    await apiFetch(`/daily/saved-views/${id}`, { method: 'DELETE' }).catch(() => {});
    load();
  }

  async function submitEod(e: React.FormEvent) {
    e.preventDefault();
    setErr('');
    try {
      await apiFetch('/daily/eod', {
        method: 'POST',
        body: {
          workday: eodDate,
          accomplishments: eodAcc.split('\n').map((x) => x.trim()).filter(Boolean),
          blockers: eodBlock.split('\n').map((x) => x.trim()).filter(Boolean),
          next_priorities: eodNext.split('\n').map((x) => x.trim()).filter(Boolean),
          summary: eodSummary.trim() || null,
        },
      });
      setNotice('End-of-day update saved.');
      load();
    } catch (e: any) {
      setErr(e.message);
    }
  }

  const calendarDays = useMemo(() => {
    const base = new Date();
    const year = base.getFullYear();
    const month = base.getMonth();
    const first = new Date(year, month, 1);
    const startOffset = first.getDay();
    const daysInMonth = new Date(year, month + 1, 0).getDate();
    const cells: Array<{ day: number | null; iso: string | null }> = [];
    for (let i = 0; i < startOffset; i++) cells.push({ day: null, iso: null });
    for (let d = 1; d <= daysInMonth; d++) {
      const iso = `${year}-${String(month + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
      cells.push({ day: d, iso });
    }
    return cells;
  }, []);

  const canCreate = hasPerm(me, 'tasks', 'create');
  const canBulk = hasPerm(me, 'tasks', 'assign');
  const canTeamScope = hasPerm(me, 'tasks', 'view', ['team', 'department', 'org_wide', 'direct_reports']);

  return (
    <>
      <div className="tabs">
        <button className={`tab ${view === 'list' ? 'active' : ''}`} onClick={() => setView('list')}>List View</button>
        <button className={`tab ${view === 'board' ? 'active' : ''}`} onClick={() => setView('board')}>Status Board</button>
        <button className={`tab ${view === 'calendar' ? 'active' : ''}`} onClick={() => setView('calendar')}>Due Calendar</button>
        <button className={`tab ${view === 'eod' ? 'active' : ''}`} onClick={() => setView('eod')}>Daily EOD Update</button>
      </div>

      {err && <div className="errorbox" role="alert"><span>{err}</span><button onClick={() => setErr('')}>×</button></div>}
      {notice && <div className="hint"><span>{notice}</span><button className="secondary smallbtn" onClick={() => setNotice('')}>Dismiss</button></div>}

      {view !== 'eod' ? (
        <section className="panel">
          <div className="panelhead">
            <div>
              <h2>Work Queue ({tasks.length})</h2>
              <p>Click any task to inspect acceptance criteria, upload evidence, or update workflow state.</p>
            </div>
            <div className="btn-row">
              {canBulk && <button className="secondary" onClick={() => setCreateMode('bulk')}>Bulk Assign</button>}
              {canCreate && <button className="primary" onClick={() => setCreateMode('single')}>+ New Task</button>}
            </div>
          </div>

          <div className="toolbar">
            <div className="scope-seg" role="tablist" aria-label="Task scope">
              <button
                type="button"
                className={scope === 'mine' ? 'active' : ''}
                onClick={() => setScope('mine')}
              >
                My Tasks {scope === 'mine' && <span className="scope-count">{tasks.length}</span>}
              </button>
              {canTeamScope && (
                <button
                  type="button"
                  className={scope === 'team' ? 'active' : ''}
                  onClick={() => setScope('team')}
                >
                  Team Queue {scope === 'team' && <span className="scope-count">{tasks.length}</span>}
                </button>
              )}
              {hasPerm(me, 'tasks', 'view', ['org_wide']) && (
                <button
                  type="button"
                  className={scope === 'all' ? 'active' : ''}
                  onClick={() => setScope('all')}
                >
                  All Org {scope === 'all' && <span className="scope-count">{tasks.length}</span>}
                </button>
              )}
            </div>
            <input value={search} onChange={(e) => setSearch(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && load()} placeholder="Search title or description..." style={{ flex: '1 1 200px' }} />
            <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              <option value="">All statuses</option>
              <option value="draft">Draft</option>
              <option value="assigned">Assigned</option>
              <option value="in_progress">In progress</option>
              <option value="blocked">Blocked</option>
              <option value="submitted_for_review">Submitted for review</option>
              <option value="changes_requested">Changes requested</option>
              <option value="accepted_completed">Accepted</option>
              <option value="cancelled">Cancelled</option>
            </select>
            <select value={priorityFilter} onChange={(e) => setPriorityFilter(e.target.value)}>
              <option value="">All priorities</option>
              <option value="urgent">Urgent</option>
              <option value="high">High</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
            </select>
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12 }}>
              <input type="checkbox" checked={overdueOnly} onChange={(e) => setOverdueOnly(e.target.checked)} /> Overdue only
            </label>
            <button className="secondary smallbtn" onClick={load}>Apply</button>
            <button className="ghost smallbtn" onClick={saveCurrentView}>Save View</button>
          </div>

          {savedViews.length > 0 && (
            <div className="btn-row" style={{ marginBottom: 12 }}>
              <small style={{ color: 'var(--muted)' }}>Saved views:</small>
              {savedViews.map((sv) => (
                <span key={sv.id} className="pill neutral">
                  <button type="button" style={{ background: 'none', border: 0, cursor: 'pointer', font: 'inherit', color: 'inherit', padding: 0 }} onClick={() => applySavedView(sv)}>
                    {sv.name}
                  </button>
                  <button type="button" style={{ background: 'none', border: 0, cursor: 'pointer', color: 'var(--muted)', padding: '0 0 0 4px' }} onClick={() => deleteSavedView(sv.id)} aria-label="Delete saved view">
                    ×
                  </button>
                </span>
              ))}
            </div>
          )}

          {loading ? (
            <div style={{ display: 'grid', gap: 10 }} aria-busy="true" aria-label="Loading tasks">
              <div className="skel-card" style={{ height: 52 }} />
              <div className="skel-card" style={{ height: 52 }} />
              <div className="skel-card" style={{ height: 52 }} />
              <div className="skel-card" style={{ height: 52 }} />
            </div>
          ) : tasks.length === 0 ? (
            <div className="empty" style={{ display: 'grid', justifyItems: 'center', gap: 8 }}>
              <b>No tasks match the current filters.</b>
              <small>Create a new task or adjust filters / scope above.</small>
              {canCreate && (
                <button type="button" className="primary smallbtn" onClick={() => setCreateMode('single')}>+ New Task</button>
              )}
            </div>
          ) : view === 'list' ? (
            <div className="tablewrap">
              <table>
                <thead>
                  <tr><th>Title</th><th>Owner</th><th>Reviewer</th><th>Status</th><th>Priority</th><th>Checklist</th><th>Due</th></tr>
                </thead>
                <tbody>
                  {tasks.map((t) => (
                    <tr key={t.id} className="clickrow" onClick={() => setSelectedTaskId(t.id)}>
                      <td>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <span className="mono" style={{ fontSize: 11, color: 'var(--muted)', background: 'var(--surface-muted)', padding: '2px 6px', borderRadius: 5, border: '1px solid var(--line)' }}>
                            #{t.id.slice(0, 4).toUpperCase()}
                          </span>
                          <strong>{t.title}</strong>
                        </div>
                        {t.cycle_name && <div><small style={{ color: 'var(--muted)' }}>{t.cycle_name}</small></div>}
                      </td>
                      <td>
                        <span>{t.owner_name || t.team_name || 'Unassigned'}</span>
                        {t.owner_employment_type && (
                          <span className="role-chip-sm" style={{ marginLeft: 6 }}>{t.owner_employment_type}</span>
                        )}
                      </td>
                      <td>{t.reviewer_name || 'Manager'}</td>
                      <td>
                        <span className={`pill ${t.status === 'blocked' || t.overdue ? 'bad' : t.status === 'accepted_completed' ? '' : t.status === 'submitted_for_review' ? 'info' : 'neutral'}`}>
                          {statusLabel(t.status)}
                        </span>
                        {t.overdue && <span className="pill bad" style={{ marginLeft: 4 }}>Overdue</span>}
                      </td>
                      <td>{t.priority}</td>
                      <td>{t.checklist_met ?? 0}/{t.checklist_total ?? 0} · {t.evidence_count ?? 0} ev</td>
                      <td>{t.due_at ? fmtDateTime(t.due_at, tz) : t.no_deadline_reason || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : view === 'board' ? (
            <div className="kanban">
              {BOARD_COLS.map((col) => {
                const colTasks = tasks.filter((t) =>
                  col.key === 'in_progress'
                    ? t.status === 'in_progress' || t.status === 'changes_requested'
                    : t.status === col.key
                );
                return (
                  <div key={col.key} className="kanban-col">
                    <div className="kanban-head"><span>{col.label}</span><span>{colTasks.length}</span></div>
                    {colTasks.map((t) => (
                      <div key={t.id} className="kanban-card" onClick={() => setSelectedTaskId(t.id)}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                          <span className="mono" style={{ fontSize: 10.5, color: 'var(--muted)' }}>#{t.id.slice(0, 4).toUpperCase()}</span>
                          <span style={{ fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase', color: 'var(--muted)' }}>{t.priority}</span>
                        </div>
                        <strong style={{ fontSize: 12.5 }}>{t.title}</strong>
                        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--muted)' }}>
                          <span>{t.owner_name || 'Queue'}</span>
                          <span>{t.checklist_met ?? 0}/{t.checklist_total ?? 0} checks</span>
                        </div>
                        {t.overdue && <span className="pill bad">Overdue</span>}
                      </div>
                    ))}
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="cal-grid">
              {['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].map((d) => (
                <div key={d} style={{ fontSize: 11, fontWeight: 700, color: 'var(--muted)', padding: '4px 6px' }}>{d}</div>
              ))}
              {calendarDays.map((cell, idx) => {
                const dayTasks = cell.iso ? tasks.filter((t) => t.due_at && t.due_at.slice(0, 10) === cell.iso) : [];
                return (
                  <div key={idx} className={`cal-cell ${cell.day ? '' : 'muted'}`}>
                    {cell.day && <strong style={{ fontSize: 11 }}>{cell.day}</strong>}
                    {dayTasks.map((t) => (
                      <div key={t.id} className={`cal-task ${t.overdue ? 'overdue' : ''}`} onClick={() => setSelectedTaskId(t.id)}>
                        {t.title}
                      </div>
                    ))}
                  </div>
                );
              })}
            </div>
          )}
        </section>
      ) : (
        <div className="grid-2">
          <section className="panel">
            <div className="panelhead"><div><h2>Submit End-of-Day Update</h2><p>Share accomplishments, blockers, and next-day priorities</p></div></div>
            <form className="formgrid" onSubmit={submitEod}>
              <label className="full">Workday<input type="date" value={eodDate} onChange={(e) => setEodDate(e.target.value)} required /></label>
              <label className="full">Accomplishments (one per line)<textarea value={eodAcc} onChange={(e) => setEodAcc(e.target.value)} placeholder="Completed customer interview synthesis..." /></label>
              <label className="full">Blockers (one per line)<textarea value={eodBlock} onChange={(e) => setEodBlock(e.target.value)} placeholder="Any dependencies or risks..." /></label>
              <label className="full">Next-day priorities (one per line)<textarea value={eodNext} onChange={(e) => setEodNext(e.target.value)} placeholder="Submit brief for review..." /></label>
              <label className="full">Summary note<input value={eodSummary} onChange={(e) => setEodSummary(e.target.value)} /></label>
              <button className="primary">Save EOD Update</button>
            </form>
          </section>
          <section className="panel">
            <div className="panelhead"><div><h2>Recent EOD Updates</h2><p>Your submitted daily summaries</p></div></div>
            {eodList.length === 0 ? (
              <div className="empty"><b>No EOD updates yet.</b></div>
            ) : (
              <div style={{ display: 'grid', gap: 10 }}>
                {eodList.map((e) => (
                  <div key={e.id} className="card-sub">
                    <strong>{fmtDate(e.workday)}</strong>
                    {e.body?.summary && <p style={{ margin: '4px 0' }}>{e.body.summary}</p>}
                    {e.body?.accomplishments?.length > 0 && (
                      <div style={{ fontSize: 12, marginTop: 4 }}>
                        <strong>Done:</strong> {e.body.accomplishments.join(' · ')}
                      </div>
                    )}
                    {e.body?.blockers?.length > 0 && (
                      <div style={{ fontSize: 12, color: 'var(--red-ink)', marginTop: 4 }}>
                        <strong>Blockers:</strong> {e.body.blockers.join(' · ')}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      )}

      {selectedTaskId && (
        <TaskDetailModal
          taskId={selectedTaskId}
          me={me}
          people={people}
          onClose={() => setSelectedTaskId(null)}
          onUpdated={load}
        />
      )}

      {createMode && (
        <TaskCreateModal
          mode={createMode}
          people={people}
          teams={teams}
          cycles={cycles}
          defaultOwnerId={createMode === 'single' && scope === 'mine' ? me?.user?.user_id : undefined}
          onClose={() => setCreateMode(null)}
          onCreated={(res) => {
            if (res?.message) setNotice(res.message);
            load();
          }}
        />
      )}
    </>
  );
}
