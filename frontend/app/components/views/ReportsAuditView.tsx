'use client';
import { useEffect, useState } from 'react';
import { apiFetch, fmtDateTime, fmtShortHours, getDeviceId, hasPerm, statusLabel } from '../../lib/api';
import { BarChart } from '../ReportCharts';
import ReportUploadPanel from '../ReportUploadPanel';
import type { MeResponse } from '../../lib/types';

type Props = { me: MeResponse | null };

export default function ReportsAuditView({ me }: Props) {
  const [tab, setTab] = useState<'upload' | 'overview' | 'exports' | 'audit'>('overview');
  const [cycles, setCycles] = useState<any[]>([]);
  const [cycleId, setCycleId] = useState('');
  const [scope, setScope] = useState<'self' | 'team' | 'department' | 'org'>('org');
  const [overview, setOverview] = useState<any>(null);
  const [exportsList, setExportsList] = useState<any[]>([]);
  const [exportFormat, setExportFormat] = useState<'csv' | 'pdf'>('csv');
  const [exportType, setExportType] = useState<'combined' | 'scorecard' | 'attendance' | 'tasks'>('combined');
  const [auditItems, setAuditItems] = useState<any[]>([]);
  const [auditTotal, setAuditTotal] = useState(0);
  const [auditSearch, setAuditSearch] = useState('');
  const [auditEntity, setAuditEntity] = useState('');
  const [auditOffset, setAuditOffset] = useState(0);
  const [auditAction, setAuditAction] = useState('');
  const [auditActor, setAuditActor] = useState('');
  const [auditFrom, setAuditFrom] = useState('');
  const [auditTo, setAuditTo] = useState('');
  const [people, setPeople] = useState<any[]>([]);
  const [publishUser, setPublishUser] = useState<any>(null);
  const [pubComment, setPubComment] = useState('');
  const [pubRecs, setPubRecs] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [notice, setNotice] = useState('');

  const tz = me?.user?.timezone;
  const canAudit = hasPerm(me, 'audit', 'view', ['org_wide']);
  const canViewReports = hasPerm(me, 'reports', 'view');

  async function init() {
    if (!me) return;
    setErr('');
    try {
      const cyc = hasPerm(me, 'cycles', 'view') ? await apiFetch<any[]>('/cycles').catch(() => []) : [];
      setCycles(cyc);
      const chosen = (cyc.find((c) => ['active', 'closed', 'under_review', 'published'].includes(c.status)) || cyc[0])?.id || '';
      const defaultScope = hasPerm(me, 'reports', 'view', ['org_wide']) ? 'org' : hasPerm(me, 'reports', 'view', ['department']) ? 'department' : hasPerm(me, 'reports', 'view', ['team']) ? 'team' : 'self';
      setScope(defaultScope);
      if (chosen) setCycleId(chosen);

      if (!canViewReports && canAudit) setTab('audit');

      const [ov, ex, au] = await Promise.all([
        chosen && canViewReports ? apiFetch(`/reports/overview?cycle_id=${chosen}&scope=${defaultScope}`).catch(() => null) : Promise.resolve(null),
        canViewReports ? apiFetch<any[]>('/reports/exports').catch(() => []) : Promise.resolve([]),
        canAudit ? apiFetch('/audit?limit=50&offset=0').catch(() => ({ items: [], total: 0 })) : Promise.resolve({ items: [], total: 0 }),
      ]);
      setOverview(ov);
      setExportsList(Array.isArray(ex) ? ex : []);
      setAuditItems(au?.items || []);
      setAuditTotal(au?.total || 0);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  useEffect(() => {
    init();
    if (hasPerm(me, 'org', 'view', ['org_wide'])) apiFetch<any>('/admin/organization').then((o) => setPeople(o?.people || [])).catch(() => {});
  }, [me?.user?.user_id]);

  useEffect(() => {
    const refresh = () => apiFetch<any[]>('/reports/exports').then((ex) => setExportsList(Array.isArray(ex) ? ex : [])).catch(() => {});
    window.addEventListener('qevn:realtime', refresh);
    return () => window.removeEventListener('qevn:realtime', refresh);
  }, []);

  async function loadOverview(cid: string, scp: string) {
    if (!cid || !canViewReports) return;
    setErr('');
    try {
      const ov = await apiFetch(`/reports/overview?cycle_id=${cid}&scope=${scp}`);
      setOverview(ov);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function loadAudit(off = auditOffset) {
    if (!canAudit) return;
    setErr('');
    try {
      const qs = new URLSearchParams({ limit: '50', offset: String(off) });
      if (auditSearch.trim()) qs.set('q', auditSearch.trim());
      if (auditEntity) qs.set('entity_type', auditEntity);
      if (auditAction.trim()) qs.set('action', auditAction.trim());
      if (auditActor) qs.set('actor_id', auditActor);
      if (auditFrom) qs.set('from_date', auditFrom);
      if (auditTo) qs.set('to_date', auditTo);
      const res = await apiFetch(`/audit?${qs.toString()}`);
      setAuditItems(res.items || []);
      setAuditTotal(res.total || 0);
      setAuditOffset(off);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  const canAdminGithubExport = hasPerm(me, 'org', 'view', ['org_wide']) && hasPerm(me, 'reports', 'export');

  async function requestExport() {
    if (!cycleId) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch('/reports/exports', {
        method: 'POST',
        body: { cycle_id: cycleId, format: exportFormat, scope, report_type: exportType },
      });
      setNotice('Scoped export job queued.');
      setTab('exports');
      const ex = await apiFetch<any[]>('/reports/exports');
      setExportsList(ex);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function requestGithubExport() {
    setBusy(true);
    setErr('');
    try {
      const res = await apiFetch<{ job_id: string; format: string }>('/github/export', {
        method: 'POST',
        body: { format: exportFormat, days: 30, project_id: null },
      });
      setNotice(`GitHub activity ${res.format.toUpperCase()} export queued (Job ${String(res.job_id).slice(0, 8)}).`);
      setTab('exports');
      const ex = await apiFetch<any[]>('/reports/exports');
      setExportsList(ex);
    } catch (e: any) {
      setErr(e.message || 'Could not queue GitHub activity export');
    } finally {
      setBusy(false);
    }
  }

  async function exportAudit(format: 'csv' | 'pdf') {
    setErr('');
    try {
      const qs = new URLSearchParams({ format });
      if (auditSearch.trim()) qs.set('q', auditSearch.trim());
      if (auditEntity) qs.set('entity_type', auditEntity);
      if (auditAction.trim()) qs.set('action', auditAction.trim());
      if (auditActor) qs.set('actor_id', auditActor);
      if (auditFrom) qs.set('from_date', auditFrom);
      if (auditTo) qs.set('to_date', auditTo);
      const res = await fetch(`/api/backend/audit/export?${qs}`, { cache: 'no-store', headers: { 'X-Device-Id': getDeviceId() } });
      if (!res.ok) { const j = await res.json().catch(() => null); throw new Error(typeof j?.detail === 'string' ? j.detail : `Export failed (${res.status})`); }
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement('a'); a.href = url; a.download = `qevn-audit-log.${format}`; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    } catch (e: any) { setErr(e.message); }
  }

  async function downloadJob(id: string) {
    try {
      const res = await apiFetch<{ download_url: string }>(`/reports/exports/${id}/download-link`);
      window.open(res.download_url, '_blank', 'noopener,noreferrer');
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function publishSnapshot(e: React.FormEvent) {
    e.preventDefault();
    if (!publishUser || !cycleId) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch('/reports/snapshots', {
        method: 'POST',
        body: { cycle_id: cycleId, user_id: publishUser.user_id, manager_comment: pubComment, recommendations: pubRecs },
      });
      setPublishUser(null);
      setPubComment('');
      setPubRecs('');
      setNotice(`Report snapshot published to ${publishUser.name}.`);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="tabs">
        {canViewReports && <button className={`tab ${tab === 'upload' ? 'active' : ''}`} onClick={() => setTab('upload')}>Upload &amp; Analyze (CSV / PDF)</button>}
        {canViewReports && <button className={`tab ${tab === 'overview' ? 'active' : ''}`} onClick={() => setTab('overview')}>Scoped Overview Report</button>}
        {canViewReports && <button className={`tab ${tab === 'exports' ? 'active' : ''}`} onClick={() => setTab('exports')}>Export Jobs ({exportsList.length})</button>}
        {canAudit && <button className={`tab ${tab === 'audit' ? 'active' : ''}`} onClick={() => setTab('audit')}>Audit Log ({auditTotal})</button>}
      </div>

      {err && <div className="errorbox" role="alert"><span>{err}</span><button onClick={() => setErr('')}>×</button></div>}
      {notice && <div className="hint"><span>{notice}</span><button className="secondary smallbtn" onClick={() => setNotice('')}>Dismiss</button></div>}

      {tab === 'upload' && canViewReports && <ReportUploadPanel me={me} canCreate={hasPerm(me, 'reports', 'create')} canExport={hasPerm(me, 'reports', 'export')} />}

      {tab === 'overview' && canViewReports && (
        <>
          <div className="toolbar">
            <select value={cycleId} onChange={(e) => { setCycleId(e.target.value); loadOverview(e.target.value, scope); }}>
              {cycles.map((c) => <option key={c.id} value={c.id}>{c.name} ({statusLabel(c.status)})</option>)}
            </select>
            <select value={scope} onChange={(e) => { const s = e.target.value as any; setScope(s); loadOverview(cycleId, s); }}>
              <option value="self">Self</option>
              <option value="team">Team</option>
              <option value="department">Department</option>
              <option value="org">Organization</option>
            </select>
            {hasPerm(me, 'reports', 'export') && (
              <>
                <select value={exportType} onChange={(e) => setExportType(e.target.value as any)}>
                  <option value="combined">Combined</option>
                  <option value="scorecard">Scorecard</option>
                  <option value="tasks">Tasks</option>
                  <option value="attendance">Attendance</option>
                </select>
                <select value={exportFormat} onChange={(e) => setExportFormat(e.target.value as any)}>
                  <option value="csv">CSV</option>
                  <option value="pdf">PDF</option>
                </select>
                <button className="primary smallbtn" disabled={busy || !cycleId} onClick={requestExport}>Export Scoped Report</button>
                {canAdminGithubExport && (
                  <button type="button" className="secondary smallbtn" disabled={busy} onClick={requestGithubExport}>
                    Export GitHub Activity ({exportFormat.toUpperCase()})
                  </button>
                )}
              </>
            )}
          </div>

          {!overview ? (
            <section className="panel"><div className="empty"><b>Select a cycle to view report overview.</b></div></section>
          ) : (
            <>
              <div className="stats">
                <article className="stat"><span>Headcount in scope</span><b>{overview.headcount}</b><small>{overview.cycle_name} · {overview.scope}</small></article>
                <article className="stat"><span>Avg completeness</span><b>{Number(overview.completeness || 0).toFixed(0)}%</b><small>{overview.formula}</small></article>
                <article className="stat"><span>Task health</span><b>{overview.tasks?.accepted ?? 0} accepted</b><small>Open: {overview.tasks?.open ?? 0} · Overdue: {overview.tasks?.overdue ?? 0} · In review: {overview.tasks?.in_review ?? 0}</small></article>
                <article className="stat"><span>Attendance overview</span><b>{overview.attendance?.target_met ?? 0} met days</b><small>Avg net: {fmtShortHours(overview.attendance?.avg_net_seconds)} · Exceptions: {overview.attendance?.exceptions ?? 0}</small></article>
              </div>

              <div className="grid-2">
                <section className="panel"><BarChart title="Overall score by person (%)" unit="%" data={(overview.person_summaries || []).filter((x: any) => x.overall_score !== null).map((x: any) => ({ label: x.name, value: Number(Number(x.overall_score).toFixed(1)), sub: `completeness ${Number(x.completeness || 0).toFixed(0)}%` }))} /></section>
                <section className="panel"><BarChart title="Net attendance hours by person" unit="h" data={(overview.person_summaries || []).map((x: any) => ({ label: x.name, value: Number(((x.net_seconds || 0) / 3600).toFixed(1)), sub: `${x.target_met_days} target-met day(s)` }))} /></section>
              </div>

              <section className="panel">
                <div className="panelhead">
                  <div>
                    <h2>People Breakdown (with Role & Employment Context)</h2>
                    <p>Refreshed {fmtDateTime(overview.refreshed_at, tz)} — compare results only within role and cycle context</p>
                  </div>
                </div>
                <div className="tablewrap">
                  <table>
                    <thead><tr><th>Person</th><th>Role / Team</th><th>Score</th><th>Completeness</th><th>Open / Overdue Tasks</th><th>Net Attendance</th><th>Actions</th></tr></thead>
                    <tbody>
                      {(overview.person_summaries || []).map((ps: any) => (
                        <tr key={ps.user_id}>
                          <td><strong>{ps.name}</strong><div><small>{ps.employment_type}</small></div></td>
                          <td>{ps.role_title || '—'}<div><small>{ps.department_name || ''} / {ps.team_name || ''}</small></div></td>
                          <td><strong>{ps.overall_score !== null ? `${Number(ps.overall_score).toFixed(1)}%` : 'Incomplete'}</strong></td>
                          <td>{Number(ps.completeness || 0).toFixed(0)}%</td>
                          <td>{ps.open_tasks} open / {ps.overdue_tasks} overdue</td>
                          <td>{fmtShortHours(ps.net_seconds)} ({ps.target_met_days} met)</td>
                          <td>
                            {hasPerm(me, 'reports', 'approve') && (
                              <button className="secondary smallbtn" onClick={() => setPublishUser(ps)}>Publish Snapshot</button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </>
          )}
        </>
      )}

      {tab === 'exports' && canViewReports && (
        <section className="panel">
          <div className="panelhead">
            <div><h2>Queued & Completed Exports</h2><p>Every export request is scope-filtered and audited</p></div>
            <button className="secondary smallbtn" onClick={init}>↻ Refresh</button>
          </div>
          {exportsList.length === 0 ? (
            <div className="empty"><b>No export jobs yet.</b></div>
          ) : (
            <div className="tablewrap">
              <table>
                <thead><tr><th>Type</th><th>Format</th><th>Status</th><th>Created</th><th>Download</th></tr></thead>
                <tbody>
                  {exportsList.map((j) => (
                    <tr key={j.id}>
                      <td>{j.report_type}</td>
                      <td>{j.format.toUpperCase()}</td>
                      <td><span className={`pill ${j.status === 'completed' ? '' : j.status === 'failed' ? 'bad' : 'info'}`}>{statusLabel(j.status)}</span></td>
                      <td>{fmtDateTime(j.created_at, tz)}</td>
                      <td>{j.status === 'completed' ? <button className="primary smallbtn" onClick={() => downloadJob(j.id)}>Download</button> : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {tab === 'audit' && canAudit && (
        <section className="panel">
          <div className="panelhead"><div><h2>Append-Only Audit Trail</h2><p>Immutable record of access, role, goal, task, attendance, and export events</p></div></div>
          <div className="toolbar">
            <input value={auditSearch} onChange={(e) => setAuditSearch(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && loadAudit(0)} placeholder="Search actor, action, entity ID, reason..." />
            <select value={auditEntity} onChange={(e) => setAuditEntity(e.target.value)}>
              <option value="">All entities</option>
              <option value="task">task</option>
              <option value="attendance_day">attendance_day</option>
              <option value="attendance_correction">attendance_correction</option>
              <option value="goal_cycle">goal_cycle</option>
              <option value="kpi_actual">kpi_actual</option>
              <option value="role">role</option>
              <option value="user">user</option>
              <option value="export_job">export_job</option>
              {['check_in', 'shared_feedback', 'manager_note', 'blocker_escalation', 'eod_update', 'collab_message', 'collab_file', 'report_upload', 'role_passcode', 'workspace', 'cycle', 'task_evidence', 'audit_log'].map((e) => <option key={e} value={e}>{e}</option>)}
            </select>
            <input value={auditAction} onChange={(e) => setAuditAction(e.target.value)} placeholder="Action contains…" style={{ maxWidth: 170 }} />
            {people.length > 0 && <select value={auditActor} onChange={(e) => setAuditActor(e.target.value)} aria-label="Actor"><option value="">All actors</option>{people.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>}
            <label>From <input type="date" value={auditFrom} onChange={(e) => setAuditFrom(e.target.value)} /></label>
            <label>To <input type="date" value={auditTo} onChange={(e) => setAuditTo(e.target.value)} /></label>
            <button className="secondary smallbtn" onClick={() => loadAudit(0)}>Filter</button>
            {hasPerm(me, 'audit', 'export', ['org_wide']) && <><button className="secondary smallbtn" onClick={() => exportAudit('csv')}>Export Audit CSV</button><button className="secondary smallbtn" onClick={() => exportAudit('pdf')}>Export Audit PDF</button></>}
          </div>
          <div className="tablewrap">
            <table>
              <thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Entity</th><th>Source</th><th>Reason / Details</th></tr></thead>
              <tbody>
                {auditItems.map((a) => (
                  <tr key={a.id}>
                    <td>{fmtDateTime(a.occurred_at, tz)}</td>
                    <td>{a.actor_name || a.actor_id || 'system'}</td>
                    <td><span className="pill neutral">{a.action}</span></td>
                    <td>{a.entity_type} <small style={{ color: 'var(--muted)' }}>{String(a.entity_id).slice(0, 8)}</small></td>
                    <td>{a.source}</td>
                    <td style={{ maxWidth: 320, whiteSpace: 'normal' }}>{a.reason || (a.after ? JSON.stringify(a.after).slice(0, 120) : '—')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="btn-row" style={{ marginTop: 12 }}>
            <button className="secondary smallbtn" disabled={auditOffset === 0} onClick={() => loadAudit(Math.max(0, auditOffset - 50))}>Previous</button>
            <small style={{ color: 'var(--muted)' }}>Showing {auditOffset + 1}–{Math.min(auditTotal, auditOffset + auditItems.length)} of {auditTotal}</small>
            <button className="secondary smallbtn" disabled={auditOffset + 50 >= auditTotal} onClick={() => loadAudit(auditOffset + 50)}>Next</button>
          </div>
        </section>
      )}

      {publishUser && (
        <div className="modalback" onClick={() => setPublishUser(null)}>
          <section className="panel modal" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
            <div className="panelhead"><h2>Publish Report Snapshot to {publishUser.name}</h2><button className="secondary smallbtn" onClick={() => setPublishUser(null)}>Close</button></div>
            <form className="formgrid" onSubmit={publishSnapshot}>
              <label className="full">Manager contextual summary<textarea value={pubComment} onChange={(e) => setPubComment(e.target.value)} required placeholder="Highlight outcomes, context, blockers, and quality..." /></label>
              <label className="full">Next-cycle recommendations<textarea value={pubRecs} onChange={(e) => setPubRecs(e.target.value)} placeholder="Growth focus for next cycle..." /></label>
              <button className="primary" disabled={busy}>Publish to Employee</button>
            </form>
          </section>
        </div>
      )}
    </>
  );
}
