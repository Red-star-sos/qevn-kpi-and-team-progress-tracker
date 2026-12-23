'use client';
import { useEffect, useState } from 'react';
import { apiFetch, fmtDateTime, fmtShortHours, hasPerm, statusLabel } from '../../lib/api';
import type { MeResponse } from '../../lib/types';
import { BarChart } from '../ReportCharts';

type Props = { me: MeResponse | null };

export default function MyReportsView({ me }: Props) {
  const [cycles, setCycles] = useState<any[]>([]);
  const [cycleId, setCycleId] = useState('');
  const [report, setReport] = useState<any>(null);
  const [exportsList, setExportsList] = useState<any[]>([]);
  const [tab, setTab] = useState<'scorecard' | 'exports' | 'snapshots'>('scorecard');
  const [exportFormat, setExportFormat] = useState<'csv' | 'pdf'>('csv');
  const [exportType, setExportType] = useState<'combined' | 'scorecard' | 'attendance' | 'tasks'>('combined');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [notice, setNotice] = useState('');

  const tz = me?.user?.timezone;

  async function loadAll(cid?: string) {
    if (!me) return;
    setLoading(true);
    setErr('');
    try {
      const cyc = await apiFetch<any[]>('/cycles');
      setCycles(cyc);
      const chosen = cid || cycleId || (cyc.find((c) => ['active', 'closed', 'under_review', 'published'].includes(c.status)) || cyc[0])?.id || '';
      if (chosen && chosen !== cycleId) setCycleId(chosen);
      const [sc, ex] = await Promise.all([
        chosen ? apiFetch(`/reports/scorecard?cycle_id=${chosen}`).catch(() => null) : Promise.resolve(null),
        apiFetch<any[]>('/reports/exports').catch(() => []),
      ]);
      setReport(sc);
      setExportsList(Array.isArray(ex) ? ex : []);
    } catch (e: any) {
      setErr(e.message || 'Could not load reports');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (me) loadAll();
  }, [me?.user?.user_id]);

  useEffect(() => {
    const refresh = () => apiFetch<any[]>('/reports/exports').then((ex) => setExportsList(Array.isArray(ex) ? ex : [])).catch(() => {});
    window.addEventListener('qevn:realtime', refresh);
    return () => window.removeEventListener('qevn:realtime', refresh);
  }, []);

  async function requestExport() {
    if (!cycleId) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch('/reports/exports', {
        method: 'POST',
        body: { cycle_id: cycleId, format: exportFormat, scope: 'self', report_type: exportType },
      });
      setNotice('Export job queued. Refresh status in a moment to download.');
      setTab('exports');
      const ex = await apiFetch<any[]>('/reports/exports');
      setExportsList(ex);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function downloadJob(jobId: string) {
    try {
      const res = await apiFetch<{ download_url: string }>(`/reports/exports/${jobId}/download-link`);
      window.open(res.download_url, '_blank', 'noopener,noreferrer');
    } catch (e: any) {
      setErr(e.message);
    }
  }

  return (
    <>
      <div className="toolbar">
        <label className="field" style={{ minWidth: 260 }}>
          <span>Performance Cycle</span>
          <select value={cycleId} onChange={(e) => { setCycleId(e.target.value); loadAll(e.target.value); }}>
            {cycles.map((c) => <option key={c.id} value={c.id}>{c.name} ({statusLabel(c.status)})</option>)}
          </select>
        </label>
        <div className="tabs" style={{ marginBottom: 0, flex: 1 }}>
          <button className={`tab ${tab === 'scorecard' ? 'active' : ''}`} onClick={() => setTab('scorecard')}>Individual Report</button>
          <button className={`tab ${tab === 'exports' ? 'active' : ''}`} onClick={() => setTab('exports')}>Export Jobs ({exportsList.length})</button>
          <button className={`tab ${tab === 'snapshots' ? 'active' : ''}`} onClick={() => setTab('snapshots')}>Published Reviews ({report?.published_snapshots?.length || 0})</button>
        </div>
      </div>

      {err && <div className="errorbox" role="alert"><span>{err}</span><button onClick={() => setErr('')}>×</button></div>}
      {notice && <div className="hint"><span>{notice}</span><button className="secondary smallbtn" onClick={() => setNotice('')}>Dismiss</button></div>}

      {loading ? (
        <section className="panel"><div className="empty"><b>Loading report...</b></div></section>
      ) : tab === 'scorecard' ? (
        !report ? (
          <section className="panel"><div className="empty"><b>No cycle report available yet.</b></div></section>
        ) : (
          <>
            <section className="panel">
              <div className="panelhead">
                <div>
                  <h2>{report.profile?.name} — Individual Performance Report</h2>
                  <p>
                    {report.profile?.role_title || 'Role'} · {report.profile?.department_name || 'No dept'} · {report.profile?.team_name || 'No team'}
                    {report.profile?.role_template_name ? ` · Template: ${report.profile.role_template_name} v${report.profile.role_template_version}` : ''}
                    {report.profile?.manager_name ? ` · Manager: ${report.profile.manager_name}` : ''}
                  </p>
                </div>
                <div className="btn-row">
                  <span className="pill">{report.is_closed ? 'Frozen Closed Snapshot' : 'Live Active Calculation'}</span>
                  {hasPerm(me, 'reports', 'export') && (
                    <>
                      <select value={exportType} onChange={(e) => setExportType(e.target.value as any)} style={{ border: '1px solid #d7e1db', borderRadius: 7, padding: '7px 9px', fontSize: 12 }}>
                        <option value="combined">Combined</option>
                        <option value="scorecard">Scorecard only</option>
                        <option value="tasks">Tasks only</option>
                        <option value="attendance">Attendance only</option>
                      </select>
                      <select value={exportFormat} onChange={(e) => setExportFormat(e.target.value as any)} style={{ border: '1px solid #d7e1db', borderRadius: 7, padding: '7px 9px', fontSize: 12 }}>
                        <option value="csv">CSV</option>
                        <option value="pdf">PDF</option>
                      </select>
                      <button className="primary smallbtn" disabled={busy} onClick={requestExport}>Export</button>
                    </>
                  )}
                </div>
              </div>
              <div className="card-sub" style={{ fontSize: 12, marginBottom: 14 }}>
                <strong>Formula:</strong> {report.formula} <br />
                <strong>Completeness:</strong> {Number(report.completeness || 0).toFixed(1)}% · <strong>Last refreshed:</strong> {fmtDateTime(report.refreshed_at, tz)}
              </div>

              <div className="stats" style={{ marginBottom: 0 }}>
                <article className="stat">
                  <span>Overall KPI Score</span>
                  <b>{report.overall_score !== null && report.overall_score !== undefined ? `${Number(report.overall_score).toFixed(1)}%` : 'Incomplete'}</b>
                  <small>{Number(report.completeness || 0).toFixed(0)}% data completeness</small>
                </article>
                <article className="stat">
                  <span>Task Delivery</span>
                  <b>{report.tasks?.accepted ?? 0} <em>/ {report.tasks?.assigned ?? 0} assigned</em></b>
                  <small>On-time: {report.tasks?.on_time ?? 0} · Overdue: {report.tasks?.overdue ?? 0} · Rework: {report.tasks?.changes_requested_count ?? 0}</small>
                </article>
                <article className="stat">
                  <span>Quality Rating</span>
                  <b>{report.tasks?.avg_rating ? `${report.tasks.avg_rating} / 5` : '—'}</b>
                  <small>Average reviewer quality rubric</small>
                </article>
                <article className="stat">
                  <span>Net Attendance (Separate)</span>
                  <b>{fmtShortHours(report.attendance?.net_seconds)}</b>
                  <small>{report.attendance?.target_met_days ?? 0} target-met days · {report.attendance?.exception_days ?? 0} exception days</small>
                </article>
              </div>
            </section>

            <div className="grid-2">
              <section className="panel">
                <BarChart title="KRA attainment (capped %)" unit="%" data={(report.results || []).filter((r: any) => r.level === 'kra' && r.capped_attainment !== null && r.capped_attainment !== undefined).map((r: any) => ({ label: r.label || String(r.ref_id), value: Number(Number(r.capped_attainment).toFixed(1)), sub: statusLabel(r.status) }))} />
              </section>
              <section className="panel">
                <BarChart title="Attendance vs target (hours)" unit="h" data={[
                  { label: 'Target', value: Number(((report.attendance?.expected_seconds || 0) / 3600).toFixed(1)) },
                  { label: 'Net worked', value: Number(((report.attendance?.net_seconds || 0) / 3600).toFixed(1)) },
                  { label: 'Breaks', value: Number(((report.attendance?.break_seconds || 0) / 3600).toFixed(1)) },
                  { label: 'Overtime', value: Number(((report.attendance?.overtime_seconds || 0) / 3600).toFixed(1)) },
                ]} />
              </section>
            </div>

            <section className="panel">
              <div className="panelhead"><div><h2>KRA & KPI Breakdown</h2></div></div>
              {report.results?.length === 0 ? (
                <div className="empty"><b>No KPI measurements in this cycle.</b></div>
              ) : (
                <div className="tablewrap">
                  <table>
                    <thead><tr><th>Level</th><th>Measure</th><th>Status</th><th>Actual</th><th>Raw %</th><th>Capped %</th><th>Weighted Score</th></tr></thead>
                    <tbody>
                      {report.results.map((r: any, idx: number) => (
                        <tr key={idx}>
                          <td><span className={`pill ${r.level === 'overall' ? '' : r.level === 'kra' ? 'info' : 'neutral'}`}>{r.level.toUpperCase()}</span></td>
                          <td><strong>{r.label || r.ref_id || 'Overall'}</strong></td>
                          <td><span className={`pill ${r.status === 'computed' ? '' : 'warn'}`}>{statusLabel(r.status)}</span></td>
                          <td>{r.raw_actual ?? '—'}</td>
                          <td>{r.raw_attainment !== null && r.raw_attainment !== undefined ? `${Number(r.raw_attainment).toFixed(1)}%` : '—'}</td>
                          <td>{r.capped_attainment !== null && r.capped_attainment !== undefined ? `${Number(r.capped_attainment).toFixed(1)}%` : '—'}</td>
                          <td><strong>{r.weighted_score !== null && r.weighted_score !== undefined ? `${Number(r.weighted_score).toFixed(1)}%` : '—'}</strong></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            <section className="panel">
              <div className="panelhead"><div><h2>Shared Manager Feedback</h2><p>Explicitly shared coaching and review notes (private manager notes are never shown)</p></div></div>
              {report.feedback?.length === 0 ? (
                <div className="empty"><b>No shared feedback recorded for this cycle yet.</b></div>
              ) : (
                <div style={{ display: 'grid', gap: 8 }}>
                  {report.feedback.map((f: any) => (
                    <div key={f.id} className="card-sub">
                      <strong>{f.author_name}</strong> · <small style={{ color: 'var(--muted)' }}>{fmtDateTime(f.created_at, tz)}</small>
                      <p style={{ margin: '6px 0 0' }}>{f.body}</p>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </>
        )
      ) : tab === 'exports' ? (
        <section className="panel">
          <div className="panelhead">
            <div><h2>Export History (CSV / PDF)</h2><p>Generated asynchronously by the background worker via S3 signed links</p></div>
            <button className="secondary smallbtn" onClick={() => loadAll(cycleId)}>↻ Refresh Status</button>
          </div>
          {exportsList.length === 0 ? (
            <div className="empty"><b>No export jobs requested yet.</b></div>
          ) : (
            <div className="tablewrap"><table>
              <thead><tr><th>Type</th><th>Format</th><th>Status</th><th>Requested</th><th>Download</th></tr></thead>
              <tbody>
                {exportsList.map((j) => (
                  <tr key={j.id}>
                    <td>{j.report_type}</td>
                    <td>{j.format.toUpperCase()}</td>
                    <td><span className={`pill ${j.status === 'completed' ? '' : j.status === 'failed' ? 'bad' : 'info'}`}>{statusLabel(j.status)}</span></td>
                    <td>{fmtDateTime(j.created_at, tz)}</td>
                    <td>
                      {j.status === 'completed' ? (
                        <button className="primary smallbtn" onClick={() => downloadJob(j.id)}>Download</button>
                      ) : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          )}
        </section>
      ) : (
        <section className="panel">
          <div className="panelhead"><div><h2>Published Manager Report Snapshots</h2></div></div>
          {!report?.published_snapshots?.length ? (
            <div className="empty"><b>No report snapshots published to you yet.</b></div>
          ) : (
            report.published_snapshots.map((sn: any) => (
              <div key={sn.id} className="card-sub" style={{ marginBottom: 10 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <strong>Published by {sn.generated_by_name}</strong>
                  <small>{fmtDateTime(sn.published_to_employee_at, tz)}</small>
                </div>
                {sn.payload?.manager_comment && <p style={{ margin: '6px 0 0' }}><strong>Manager summary:</strong> {sn.payload.manager_comment}</p>}
                {sn.payload?.recommendations && <p style={{ margin: '4px 0 0' }}><strong>Next-cycle recommendations:</strong> {sn.payload.recommendations}</p>}
              </div>
            ))
          )}
        </section>
      )}
    </>
  );
}
