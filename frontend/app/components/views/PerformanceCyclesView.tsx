'use client';
import { useEffect, useState } from 'react';
import { apiFetch, hasPerm, statusLabel } from '../../lib/api';
import Skeleton from '../Skeleton';
import type { MeResponse } from '../../lib/types';
import ConfirmDialog from '../ConfirmDialog';

type Props = { me: MeResponse | null };

export default function PerformanceCyclesView({ me }: Props) {
  const [firstLoad, setFirstLoad] = useState(true);
  const [ask, setAsk] = useState<null | { title: string; message?: string; confirmLabel?: string; danger?: boolean; reasonLabel?: string; reasonRequired?: boolean; run: (reason: string) => void | Promise<void> }>(null);
  const [cycles, setCycles] = useState<any[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [detail, setDetail] = useState<any>(null);
  const [assignments, setAssignments] = useState<any[]>([]);
  const [pendingActuals, setPendingActuals] = useState<any[]>([]);
  const [targetChanges, setTargetChanges] = useState<any[]>([]);
  const [tab, setTab] = useState<'assignments' | 'overrides' | 'reviews' | 'exceptions' | 'forecast'>('assignments');
  const [missingOnClose, setMissingOnClose] = useState<string[]>([]);
  const [fsGreen, setFsGreen] = useState('95');
  const [fsAmber, setFsAmber] = useState('75');
  const [fsMinElapsed, setFsMinElapsed] = useState('0.15');
  const [fsMinPoints, setFsMinPoints] = useState('2');
  const [fsStaleDays, setFsStaleDays] = useState('3');
  const [fsRedDays, setFsRedDays] = useState('3');
  const [createOpen, setCreateOpen] = useState(false);
  const [org, setOrg] = useState<any>(null);
  const [templates, setTemplates] = useState<any[]>([]);
  const [kpis, setKpis] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [notice, setNotice] = useState('');

  // Create cycle form
  const [cName, setCName] = useState('');
  const [cStart, setCStart] = useState('2026-10-01');
  const [cEnd, setCEnd] = useState('2026-12-31');
  const [cFreq, setCFreq] = useState('quarterly');
  const [cCap, setCCap] = useState('120');

  // Override form
  const [ovKpi, setOvKpi] = useState('');
  const [ovLevel, setOvLevel] = useState('individual');
  const [ovRef, setOvRef] = useState('');
  const [ovTarget, setOvTarget] = useState('');

  async function loadCycles() {
    if (!me) return;
    setErr('');
    try {
      const [list, o, tpls] = await Promise.all([
        apiFetch<any[]>('/cycles'),
        hasPerm(me, 'org', 'view') ? apiFetch('/admin/organization').catch(() => ({ people: [], departments: [], teams: [] })) : Promise.resolve({ people: [], departments: [], teams: [] }),
        hasPerm(me, 'roles', 'view', ['org_wide']) ? apiFetch<any[]>('/admin/role-templates').catch(() => []) : Promise.resolve([]),
      ]);
      setCycles(list);
      setOrg(o);
      setTemplates(tpls);
      if (list.length && !selectedId) setSelectedId(list[0].id);

      const allKpis: any[] = [];
      for (const tv of (tpls || []).filter((x: any) => x.status === 'published')) {
        const st = await apiFetch(`/admin/role-templates/${tv.version_id}`).catch(() => null);
        if (st?.kras) {
          for (const kr of st.kras) {
            for (const kp of kr.kpis || []) {
              allKpis.push({ id: kp.id, label: `${tv.name}: ${kp.name}` });
            }
          }
        }
      }
      setKpis(allKpis);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function loadCycle(cid: string) {
    if (!cid) return;
    setMissingOnClose([]);
    try {
      const [det, ass, pa, tc] = await Promise.all([
        apiFetch(`/cycles/${cid}`),
        apiFetch<any[]>(`/cycles/${cid}/assignments`).catch(() => []),
        hasPerm(me, 'goals', 'approve') ? apiFetch<any[]>(`/cycles/${cid}/actuals/pending`).catch(() => []) : Promise.resolve([]),
        apiFetch<any[]>(`/cycles/${cid}/target-changes`).catch(() => []),
      ]);
      setDetail(det);
      setAssignments(Array.isArray(ass) ? ass : []);
      setPendingActuals(Array.isArray(pa) ? pa : []);
      setTargetChanges(Array.isArray(tc) ? tc : []);
      if (det?.cycle) {
        setFsGreen(String(det.cycle.green_threshold ?? 95));
        setFsAmber(String(det.cycle.amber_threshold ?? 75));
        setFsMinElapsed(String(det.cycle.min_elapsed_fraction ?? 0.15));
        setFsMinPoints(String(det.cycle.min_data_points ?? 2));
        setFsStaleDays(String(det.cycle.stale_update_days ?? 3));
        setFsRedDays(String(det.cycle.red_escalation_days ?? 3));
      }
    } catch (e: any) {
      setErr(e.message);
    }
  }

  useEffect(() => {
    if (!me) return;
    Promise.resolve(loadCycles()).finally(() => setFirstLoad(false));
  }, [me?.user?.user_id]);

  useEffect(() => {
    if (selectedId) loadCycle(selectedId);
  }, [selectedId]);

  async function createCycle(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr('');
    try {
      const res = await apiFetch('/cycles', {
        method: 'POST',
        body: { name: cName, start_date: cStart, end_date: cEnd, frequency: cFreq, cap_pct: Number(cCap) },
      });
      setCreateOpen(false);
      setCName('');
      setNotice('Draft cycle created.');
      await loadCycles();
      setSelectedId(res.id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  function cycleAction(action: 'publish' | 'activate' | 'under-review' | 'close' | 'archive') {
    if (!detail) return;
    setAsk({ title: `Proceed with "${action}"?`, message: `This changes the lifecycle state of cycle "${detail.cycle.name}".`, confirmLabel: `Yes, ${action}`, danger: action === 'close' || action === 'archive', run: () => runCycleAction(action) });
  }

  async function runCycleAction(action: 'publish' | 'activate' | 'under-review' | 'close' | 'archive') {
    if (!detail) return;
    setBusy(true);
    setErr('');
    setMissingOnClose([]);
    try {
      const res = await apiFetch(`/cycles/${detail.cycle.id}/${action}`, { method: 'POST' });
      setNotice(`Cycle transitioned to ${statusLabel(res.status)}.`);
      await loadCycles();
      loadCycle(detail.cycle.id);
    } catch (e: any) {
      if (e.payload?.missing_assignments) {
        setMissingOnClose(e.payload.missing_assignments);
        setTab('exceptions');
      }
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function addOverride(e: React.FormEvent) {
    e.preventDefault();
    if (!detail) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/cycles/${detail.cycle.id}/target-overrides`, {
        method: 'POST',
        body: { kpi_id: ovKpi, level: ovLevel, ref_id: ovLevel === 'org' ? null : ovRef, target: Number(ovTarget) },
      });
      setNotice('Target override added.');
      setOvTarget('');
      loadCycle(detail.cycle.id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  function recordException(assignmentId: string) {
    if (!detail) return;
    setAsk({ title: 'Close without an approved actual', reasonLabel: 'Reason for closing without an approved actual for this KPI assignment', reasonRequired: true, confirmLabel: 'Record exception', run: (r) => doRecordException(assignmentId, r) });
  }

  async function doRecordException(assignmentId: string, reason: string) {
    if (!detail || reason.trim().length < 3) return;
    setBusy(true);
    try {
      await apiFetch(`/cycles/${detail.cycle.id}/exceptions`, {
        method: 'POST',
        body: { assignment_id: assignmentId, reason: reason.trim() },
      });
      setNotice('Close exception recorded.');
      setMissingOnClose((prev) => prev.filter((x) => x !== assignmentId));
      loadCycle(detail.cycle.id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  function createPostCloseRevision() {
    if (!detail) return;
    setAsk({ title: 'Create post-close revision', reasonLabel: 'Audit reason for post-close revision', reasonRequired: true, confirmLabel: 'Create revision', run: (r) => doPostCloseRevision(r) });
  }

  async function doPostCloseRevision(reason: string) {
    if (!detail || reason.trim().length < 3) return;
    setBusy(true);
    try {
      const res = await apiFetch(`/cycles/${detail.cycle.id}/revisions?reason=${encodeURIComponent(reason.trim())}`, { method: 'POST' });
      setNotice(`Revision ${res.revision} computed and stored.`);
      loadCycle(detail.cycle.id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  const cyc = detail?.cycle;
  const canManage = hasPerm(me, 'cycles', 'edit', ['org_wide']) || hasPerm(me, 'cycles', 'approve', ['org_wide']);

  if (firstLoad) return <Skeleton rows={5} label="Loading" />;
  return (
    <>
      {err && <div className="errorbox" role="alert"><span>{err}</span><button onClick={() => setErr('')}>×</button></div>}
      {notice && <div className="hint"><span>{notice}</span><button className="secondary smallbtn" onClick={() => setNotice('')}>Dismiss</button></div>}
      {ask && <ConfirmDialog title={ask.title} message={ask.message} confirmLabel={ask.confirmLabel} danger={ask.danger} reasonLabel={ask.reasonLabel} reasonRequired={ask.reasonRequired} onCancel={() => setAsk(null)} onConfirm={async (r) => { const a = ask; setAsk(null); await a.run(r); }} />}

      <div className="grid-2" style={{ gridTemplateColumns: '0.75fr 1.6fr' }}>
        <section className="panel">
          <div className="panelhead">
            <div><h2>Cycles</h2></div>
            {hasPerm(me, 'cycles', 'create', ['org_wide']) && (
              <button className="primary smallbtn" onClick={() => setCreateOpen(true)}>+ New Cycle</button>
            )}
          </div>
          <div style={{ display: 'grid', gap: 8 }}>
            {cycles.map((c) => (
              <button
                key={c.id}
                type="button"
                onClick={() => setSelectedId(c.id)}
                className="persona-btn"
                style={{ background: selectedId === c.id ? 'var(--mint)' : '#fff' }}
              >
                <div>
                  <strong>{c.name}</strong>
                  <div><small style={{ color: 'var(--muted)' }}>{c.start_date} → {c.end_date} · {c.participant_count} people</small></div>
                </div>
                <span className="pill">{statusLabel(c.status)}</span>
              </button>
            ))}
          </div>
        </section>

        <section className="panel">
          {!cyc ? (
            <div className="empty"><b>Select a cycle to manage lifecycle and assignments.</b></div>
          ) : (
            <>
              <div className="panelhead">
                <div>
                  <h2>{cyc.name}</h2>
                  <p>{cyc.start_date} → {cyc.end_date} · {cyc.frequency} · Cap {cyc.cap_pct}% · Revision {cyc.revision}</p>
                </div>
                {canManage && (
                  <div className="btn-row">
                    {cyc.status === 'draft' && <button className="primary smallbtn" disabled={busy} onClick={() => cycleAction('publish')}>Publish & Snapshot</button>}
                    {cyc.status === 'published' && <button className="primary smallbtn" disabled={busy} onClick={() => cycleAction('activate')}>Activate Cycle</button>}
                    {cyc.status === 'active' && <button className="secondary smallbtn" disabled={busy} onClick={() => cycleAction('under-review')}>Move to Under Review</button>}
                    {['active', 'under_review'].includes(cyc.status) && <button className="primary smallbtn" disabled={busy} onClick={() => cycleAction('close')}>Close & Freeze Results</button>}
                    {cyc.status === 'closed' && (
                      <>
                        <button className="secondary smallbtn" disabled={busy} onClick={createPostCloseRevision}>New Revision</button>
                        <button className="secondary smallbtn" disabled={busy} onClick={() => cycleAction('archive')}>Archive</button>
                      </>
                    )}
                  </div>
                )}
              </div>

              <div className="tabs">
                <button className={`tab ${tab === 'assignments' ? 'active' : ''}`} onClick={() => setTab('assignments')}>Snapshots & KPIs ({assignments.length})</button>
                <button className={`tab ${tab === 'overrides' ? 'active' : ''}`} onClick={() => setTab('overrides')}>Target Overrides ({detail.target_overrides.length})</button>
                <button className={`tab ${tab === 'reviews' ? 'active' : ''}`} onClick={() => setTab('reviews')}>Pending Actuals ({pendingActuals.length})</button>
                <button className={`tab ${tab === 'exceptions' ? 'active' : ''}`} onClick={() => setTab('exceptions')}>Close Exceptions ({detail.exceptions.length})</button>
                <button className={`tab ${tab === 'forecast' ? 'active' : ''}`} onClick={() => setTab('forecast')}>Forecast Settings</button>
              </div>

              {tab === 'assignments' && (
                assignments.length === 0 ? (
                  <div className="empty"><b>No KPI snapshots materialized yet.</b><small>Publish this cycle once people have active published role templates.</small></div>
                ) : (
                  <div className="tablewrap">
                    <table>
                      <thead><tr><th>Person</th><th>KPI</th><th>Target</th><th>Approved Actual</th><th>Attainment</th><th>Status</th></tr></thead>
                      <tbody>
                        {assignments.map((a) => (
                          <tr key={a.id}>
                            <td><strong>{a.user_name}</strong></td>
                            <td>{a.kpi_snapshot?.kpi_name}<div><small>{a.kpi_snapshot?.kra_name}</small></div></td>
                            <td>{a.target} ({a.target_level})</td>
                            <td>{a.actual ?? '—'}</td>
                            <td>{a.capped_attainment !== null ? `${Number(a.capped_attainment).toFixed(1)}%` : '—'}</td>
                            <td>
                              <span className={`pill ${a.kpi_status === 'computed' ? '' : 'warn'}`}>{statusLabel(a.kpi_status)}</span>
                              {missingOnClose.includes(a.id) && canManage && (
                                <button className="secondary smallbtn" style={{ marginLeft: 6 }} onClick={() => recordException(a.id)}>Add Exception</button>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )
              )}

              {tab === 'overrides' && (
                <div className="grid-2">
                  {cyc.status === 'draft' && canManage && (
                    <form onSubmit={addOverride} className="card-sub" style={{ display: 'grid', gap: 8 }}>
                      <strong>Add Target Override (Draft Only)</strong>
                      <select value={ovKpi} onChange={(e) => setOvKpi(e.target.value)} required>
                        <option value="">Select KPI...</option>
                        {kpis.map((k) => <option key={k.id} value={k.id}>{k.label}</option>)}
                      </select>
                      <select value={ovLevel} onChange={(e) => { setOvLevel(e.target.value); setOvRef(''); }}>
                        <option value="org">Organization</option>
                        <option value="department">Department</option>
                        <option value="team">Team</option>
                        <option value="individual">Individual (Highest precedence)</option>
                      </select>
                      {ovLevel !== 'org' && (
                        <select value={ovRef} onChange={(e) => setOvRef(e.target.value)} required>
                          <option value="">Select {ovLevel}...</option>
                          {(ovLevel === 'department' ? org?.departments : ovLevel === 'team' ? org?.teams : org?.people || []).map((item: any) => (
                            <option key={item.id} value={item.id}>{item.name}</option>
                          ))}
                        </select>
                      )}
                      <input type="number" step="any" value={ovTarget} onChange={(e) => setOvTarget(e.target.value)} placeholder="Override target value" required />
                      <button className="primary smallbtn" disabled={busy}>Save Override</button>
                    </form>
                  )}
                  <div className="card-sub">
                    <strong>Configured Overrides</strong>
                    {detail.target_overrides.length === 0 ? (
                      <p style={{ color: 'var(--muted)', fontSize: 12 }}>No target overrides configured.</p>
                    ) : (
                      detail.target_overrides.map((o: any) => (
                        <div key={o.id} style={{ padding: '6px 0', borderBottom: '1px solid var(--line)', fontSize: 12 }}>
                          <strong>{o.kpi_name}</strong> · {o.level} → <strong>{o.target}</strong>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}

              {tab === 'reviews' && (
                pendingActuals.length === 0 && targetChanges.length === 0 ? (
                  <div className="empty"><b>No pending KPI actuals or target changes.</b></div>
                ) : (
                  <div style={{ display: 'grid', gap: 10 }}>
                    {pendingActuals.map((a) => (
                      <div key={a.id} className="card-sub">
                        <strong>{a.user_name}</strong> submitted actual <strong>{a.value}</strong> for {a.kpi_snapshot?.kpi_name} (use Review Inbox to approve/reject).
                      </div>
                    ))}
                    {targetChanges.map((tc) => (
                      <div key={tc.id} className="card-sub">
                        Target change ({statusLabel(tc.status)}): {tc.user_name} · {tc.kpi_name} {tc.current_target} → {tc.proposed_target} ({tc.reason})
                      </div>
                    ))}
                  </div>
                )
              )}

              {tab === 'exceptions' && (
                <div>
                  {missingOnClose.length > 0 && (
                    <div className="warnbox">
                      Cycle close is blocked because {missingOnClose.length} KPI assignments are missing approved actuals. Record an explicit exception below for each missing assignment, or approve actuals first.
                      <div style={{ display: 'grid', gap: 6, marginTop: 8 }}>
                        {missingOnClose.map((aid) => {
                          const match = assignments.find((a) => a.id === aid);
                          return (
                            <div key={aid} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                              <span>{match ? `${match.user_name} — ${match.kpi_snapshot?.kpi_name}` : aid}</span>
                              <button className="primary smallbtn" onClick={() => recordException(aid)}>Record Exception</button>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                  {detail.exceptions.length === 0 ? (
                    <div className="empty"><b>No close exceptions recorded.</b></div>
                  ) : (
                    <table>
                      <thead><tr><th>Person</th><th>KPI</th><th>Reason</th><th>Recorded By</th></tr></thead>
                      <tbody>
                        {detail.exceptions.map((ex: any) => (
                          <tr key={ex.id}>
                            <td>{ex.user_name || '—'}</td>
                            <td>{ex.kpi_name || '—'}</td>
                            <td>{ex.reason}</td>
                            <td>{ex.recorded_by_name}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              )}

              {tab === 'forecast' && (
                <form
                  className="formgrid"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (!detail) return;
                    if (Number(fsAmber) >= Number(fsGreen)) {
                      setErr('Amber threshold must be strictly less than Green threshold.');
                      return;
                    }
                    setBusy(true);
                    setErr('');
                    try {
                      await apiFetch(`/cycles/${detail.cycle.id}/forecast-settings`, {
                        method: 'PATCH',
                        body: {
                          green_threshold: Number(fsGreen),
                          amber_threshold: Number(fsAmber),
                          min_elapsed_fraction: Number(fsMinElapsed),
                          min_data_points: Number(fsMinPoints),
                          stale_update_days: Number(fsStaleDays),
                          red_escalation_days: Number(fsRedDays),
                        },
                      });
                      setNotice('Cycle forecast thresholds updated and audit-logged. Worker recompute queued.');
                      loadCycle(detail.cycle.id);
                    } catch (ex: any) {
                      setErr(ex.message);
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  <div className="full" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <strong>KPI Health Forecast & Nudge Thresholds</strong>
                    <span className="projection-banner">Projection, not a rating</span>
                  </div>
                  <label>On track (Green) threshold %
                    <input type="number" step="0.1" min="1" max="200" value={fsGreen} onChange={(e) => setFsGreen(e.target.value)} disabled={cyc.status === 'closed' || cyc.status === 'archived'} required />
                  </label>
                  <label>At risk (Amber) threshold %
                    <input type="number" step="0.1" min="0" max="199" value={fsAmber} onChange={(e) => setFsAmber(e.target.value)} disabled={cyc.status === 'closed' || cyc.status === 'archived'} required />
                  </label>
                  <label>Min elapsed cycle fraction (0–1)
                    <input type="number" step="0.01" min="0" max="1" value={fsMinElapsed} onChange={(e) => setFsMinElapsed(e.target.value)} disabled={cyc.status === 'closed' || cyc.status === 'archived'} required />
                  </label>
                  <label>Min approved data points
                    <input type="number" min="0" max="100" value={fsMinPoints} onChange={(e) => setFsMinPoints(e.target.value)} disabled={cyc.status === 'closed' || cyc.status === 'archived'} required />
                  </label>
                  <label>Stale update nudge (working days)
                    <input type="number" min="1" max="90" value={fsStaleDays} onChange={(e) => setFsStaleDays(e.target.value)} disabled={cyc.status === 'closed' || cyc.status === 'archived'} required />
                  </label>
                  <label>Off-track manager escalation (days)
                    <input type="number" min="1" max="90" value={fsRedDays} onChange={(e) => setFsRedDays(e.target.value)} disabled={cyc.status === 'closed' || cyc.status === 'archived'} required />
                  </label>
                  <div className="full">
                    {cyc.status === 'closed' || cyc.status === 'archived' ? (
                      <small style={{ color: 'var(--muted)' }}>Forecast settings cannot be altered on closed or archived cycles.</small>
                    ) : canManage ? (
                      <button className="primary" disabled={busy}>Save Forecast Settings</button>
                    ) : (
                      <small style={{ color: 'var(--muted)' }}>Read-only: requires organization cycles:edit permission or cycle review owner role.</small>
                    )}
                  </div>
                </form>
              )}
            </>
          )}
        </section>
      </div>

      {createOpen && (
        <div className="modalback" onClick={() => setCreateOpen(false)}>
          <section className="panel modal" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
            <div className="panelhead"><h2>Create Performance Cycle</h2><button className="secondary smallbtn" onClick={() => setCreateOpen(false)}>Close</button></div>
            <form className="formgrid" onSubmit={createCycle}>
              <label className="full">Cycle name<input value={cName} onChange={(e) => setCName(e.target.value)} required /></label>
              <label>Start date<input type="date" value={cStart} onChange={(e) => setCStart(e.target.value)} required /></label>
              <label>End date<input type="date" value={cEnd} onChange={(e) => setCEnd(e.target.value)} required /></label>
              <label>Frequency
                <select value={cFreq} onChange={(e) => setCFreq(e.target.value)}>
                  <option value="daily">Daily</option>
                  <option value="weekly">Weekly</option>
                  <option value="monthly">Monthly</option>
                  <option value="quarterly">Quarterly</option>
                  <option value="custom">Custom</option>
                </select>
              </label>
              <label>Overachievement cap (%)<input type="number" value={cCap} onChange={(e) => setCCap(e.target.value)} /></label>
              <button className="primary" disabled={busy}>Create Draft Cycle</button>
            </form>
          </section>
        </div>
      )}
    </>
  );
}
