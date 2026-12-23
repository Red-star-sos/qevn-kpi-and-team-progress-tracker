'use client';
import { useEffect, useState } from 'react';
import { apiFetch, fmtDateTime, hasPerm, statusLabel } from '../../lib/api';
import type { MeResponse } from '../../lib/types';
import ConfirmDialog from '../ConfirmDialog';
import ForecastDrawer from '../ForecastDrawer';
import StatusChip from '../StatusChip';

type Props = { me: MeResponse | null };

export default function GoalsView({ me }: Props) {
  const [cycles, setCycles] = useState<any[]>([]);
  const [cycleId, setCycleId] = useState('');
  const [cycleDetail, setCycleDetail] = useState<any>(null);
  const [assignments, setAssignments] = useState<any[]>([]);
  const [targetChanges, setTargetChanges] = useState<any[]>([]);
  const [scorecard, setScorecard] = useState<any>(null);
  const [tab, setTab] = useState<'cards' | 'kpis' | 'scorecard' | 'changes'>('cards');
  const [selectedAss, setSelectedAss] = useState<any>(null);
  const [forecastAssId, setForecastAssId] = useState<string | null>(null);
  const [modalMode, setModalMode] = useState<'actual' | 'target' | null>(null);
  const [actualVal, setActualVal] = useState('');
  const [actualDen, setActualDen] = useState('');
  const [actualNote, setActualNote] = useState('');
  const [actualUrl, setActualUrl] = useState('');
  const [newTarget, setNewTarget] = useState('');
  const [effDate, setEffDate] = useState(new Date().toISOString().slice(0, 10));
  const [reason, setReason] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [decision, setDecision] = useState<{ id: string; approve: boolean } | null>(null);
  const [notice, setNotice] = useState('');

  const tz = me?.user?.timezone;

  async function loadCycles() {
    setLoading(true);
    try {
      const list = await apiFetch<any[]>('/cycles');
      setCycles(list);
      const preferred = list.find((c) => ['active', 'under_review', 'published'].includes(c.status)) || list[0];
      if (preferred && !cycleId) setCycleId(preferred.id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setLoading(false);
    }
  }

  async function loadCycleData(cid: string) {
    if (!cid || !me) return;
    setLoading(true);
    setErr('');
    try {
      const [det, ass, tcs, sc] = await Promise.all([
        apiFetch(`/cycles/${cid}`).catch(() => null),
        apiFetch<any[]>(`/cycles/${cid}/assignments`),
        apiFetch<any[]>(`/cycles/${cid}/target-changes`).catch(() => []),
        hasPerm(me, 'reports', 'view') ? apiFetch(`/reports/scorecard?cycle_id=${cid}`).catch(() => null) : Promise.resolve(null),
      ]);
      setCycleDetail(det);
      setAssignments(Array.isArray(ass) ? ass : []);
      setTargetChanges(Array.isArray(tcs) ? tcs : []);
      setScorecard(sc);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (me) loadCycles();
  }, [me?.user?.user_id]);

  useEffect(() => {
    if (cycleId) loadCycleData(cycleId);
  }, [cycleId]);

  async function submitActual(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedAss) return;
    setBusy(true);
    setErr('');
    try {
      const ev: any[] = [];
      if (actualNote.trim()) ev.push({ kind: 'note', note: actualNote.trim() });
      if (actualUrl.trim()) ev.push({ kind: 'link', url: actualUrl.trim() });
      await apiFetch(`/cycles/assignments/${selectedAss.id}/actuals`, {
        method: 'POST',
        body: {
          value: actualVal === '' ? null : Number(actualVal),
          denominator: actualDen === '' ? null : Number(actualDen),
          source: 'manual',
          evidence: ev,
        },
      });
      setModalMode(null);
      setActualVal('');
      setActualDen('');
      setActualNote('');
      setActualUrl('');
      setNotice('KPI actual submitted for reviewer approval.');
      loadCycleData(cycleId);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function submitTargetChange(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedAss) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/cycles/assignments/${selectedAss.id}/target-change`, {
        method: 'POST',
        body: { target: Number(newTarget), effective_from: effDate, reason },
      });
      setModalMode(null);
      setNewTarget('');
      setReason('');
      setNotice('Target change request submitted.');
      loadCycleData(cycleId);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function decideActual(actualId: string, approve: boolean, comment: string) {
    setBusy(true);
    try {
      await apiFetch(`/cycles/actuals/${actualId}/decision`, {
        method: 'POST',
        body: { approve, comment: comment || null },
      });
      setNotice(approve ? 'KPI actual approved.' : 'KPI actual rejected.');
      loadCycleData(cycleId);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  const canApproveGoals = hasPerm(me, 'goals', 'approve');

  return (
    <>
      <div className="toolbar">
        <label className="field" style={{ minWidth: 260 }}>
          <span>Performance Cycle</span>
          <select value={cycleId} onChange={(e) => setCycleId(e.target.value)}>
            {cycles.map((c) => <option key={c.id} value={c.id}>{c.name} ({statusLabel(c.status)})</option>)}
          </select>
        </label>
        <div className="tabs" style={{ marginBottom: 0, flex: 1 }}>
          <button className={`tab ${tab === 'cards' ? 'active' : ''}`} onClick={() => setTab('cards')}>KRA Cards ({assignments.length})</button>
          <button className={`tab ${tab === 'kpis' ? 'active' : ''}`} onClick={() => setTab('kpis')}>KPI Table</button>
          <button className={`tab ${tab === 'scorecard' ? 'active' : ''}`} onClick={() => setTab('scorecard')}>KRA Roll-up & Formula</button>
          <button className={`tab ${tab === 'changes' ? 'active' : ''}`} onClick={() => setTab('changes')}>Target Change Requests ({targetChanges.length})</button>
        </div>
      </div>

      {err && <div className="errorbox" role="alert"><span>{err}</span><button onClick={() => setErr('')}>×</button></div>}
      {notice && <div className="hint"><span>{notice}</span><button className="secondary smallbtn" onClick={() => setNotice('')}>Dismiss</button></div>}

      {cycleDetail?.cycle && (
        <section className="cycle-hero">
          <div style={{ maxWidth: 660 }}>
            <div className="eyebrow">
              Role purpose · {cycleDetail.role_name || me?.user?.role_title || 'Team Contributor'}
            </div>
            <h2 style={{ font: '700 20px/1.3 "Plus Jakarta Sans", sans-serif', color: 'var(--green)', margin: '6px 0 0' }}>
              {cycleDetail.role_purpose || 'Drive measurable KRA/KPI outcomes with transparent evidence and consistent execution.'}
            </h2>
          </div>
          <div className="cycle-hero-box">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
              <strong style={{ fontSize: 13 }}>{cycleDetail.cycle.name}</strong>
              <span className="pill">{cycleDetail.cycle_progress?.days_remaining ?? 0} days left</span>
            </div>
            <div className="progress" style={{ marginTop: 0 }}>
              <i style={{ width: `${Math.min(100, Math.max(4, cycleDetail.cycle_progress?.elapsed_pct || 0))}%` }} />
            </div>
            <small style={{ color: 'var(--muted)' }}>
              {cycleDetail.cycle.start_date} → {cycleDetail.cycle.end_date} ({cycleDetail.cycle_progress?.elapsed_pct ?? 0}% elapsed)
            </small>
          </div>
        </section>
      )}

      {loading ? (
        <section className="panel"><div className="empty"><b>Loading cycle goals...</b></div></section>
      ) : cycles.length === 0 ? (
        <section className="panel"><div className="empty"><b>No performance cycles found.</b></div></section>
      ) : tab === 'cards' ? (
        assignments.length === 0 ? (
          <section className="panel"><div className="empty"><b>No KPIs assigned in this cycle for your scope.</b><small>Publish a role template and assign it before publishing a cycle.</small></div></section>
        ) : (
          <div style={{ display: 'grid', gap: 20 }}>
            {Object.entries(
              assignments.reduce<Record<string, any[]>>((acc, a) => {
                const kraKey = `${a.kpi_snapshot?.kra_name || 'General KRA'} (${a.kpi_snapshot?.kra_weight || 100}% weight)`;
                (acc[kraKey] ||= []).push(a);
                return acc;
              }, {}),
            ).map(([kraLabel, items]) => (
              <section key={kraLabel} style={{ display: 'grid', gap: 12 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                  <h2 style={{ margin: 0, fontSize: 18, color: 'var(--green)' }}>{kraLabel}</h2>
                  <span className="projection-banner">Projection, not a rating</span>
                </div>
                <div className="kpi-cards-grid">
                  {items.map((a) => {
                    const snap = a.kpi_snapshot || {};
                    const isSelf = a.user_id === me?.user?.user_id;
                    const fc = a.forecast;
                    const att = a.capped_attainment !== null && a.capped_attainment !== undefined ? Number(a.capped_attainment) : null;
                    const fcAtt = fc?.projected_attainment !== null && fc?.projected_attainment !== undefined ? Number(fc.projected_attainment) : null;
                    const ringPct = Math.min(100, Math.max(0, att ?? fcAtt ?? 0));
                    const dashTotal = 201;
                    const dashOffset = dashTotal * (1 - ringPct / 100);
                    const strokeColor =
                      fc?.status === 'on_track'
                        ? '#0F766E'
                        : fc?.status === 'at_risk'
                          ? '#D97706'
                          : fc?.status === 'off_track'
                            ? '#DC2626'
                            : '#9CA3AF';
                    return (
                      <article key={a.id} className="kpi-ring-card hover-lift">
                        <div style={{ display: 'grid', gap: 8, minWidth: 0, flex: 1 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                            <StatusChip
                              status={fc?.status || 'not_enough_data'}
                              projectedAttainment={fc?.projected_attainment}
                              showValue={fcAtt !== null}
                            />
                            <small style={{ color: 'var(--muted)' }}>{a.user_name}</small>
                          </div>
                          <div>
                            <strong style={{ fontSize: 15.5, color: 'var(--green)', display: 'block' }}>{snap.kpi_name || snap.name}</strong>
                            <div style={{ fontSize: 13, marginTop: 3 }} className="mono">
                              Actual: <strong>{a.actual ?? 'Missing'}</strong> / Target: <strong>{a.target ?? snap.target ?? '—'}</strong> {snap.unit || ''}
                            </div>
                            <div style={{ fontSize: 12, color: 'var(--mid-green)', marginTop: 2 }}>
                              {fcAtt !== null ? `Projected end-of-cycle: ${fcAtt.toFixed(0)}%` : 'Waiting for enough approved data points'}
                              {a.remaining_gap !== null && a.remaining_gap !== undefined ? ` · Gap: ${Math.abs(a.remaining_gap).toFixed(1)} ${snap.unit || ''}` : ''}
                            </div>
                          </div>
                          <div className="btn-row">
                            <button type="button" className="secondary smallbtn" onClick={() => setForecastAssId(a.id)}>
                              Explain Projection
                            </button>
                            {hasPerm(me, 'goals', 'edit') && (
                              <button type="button" className="primary smallbtn" onClick={() => { setSelectedAss(a); setModalMode('actual'); setActualVal(''); setActualNote(''); }}>
                                Update Actual
                              </button>
                            )}
                            {(isSelf || canApproveGoals) && hasPerm(me, 'goals', 'edit') && (
                              <button type="button" className="ghost smallbtn" onClick={() => { setSelectedAss(a); setModalMode('target'); setNewTarget(String(a.target ?? snap.target ?? '')); }}>
                                Target Change
                              </button>
                            )}
                            {a.pending_actual && canApproveGoals && a.pending_actual.entered_by !== me?.user?.user_id && (
                              <button type="button" className="secondary smallbtn" disabled={busy} onClick={() => setDecision({ id: a.pending_actual.id, approve: true })}>
                                Approve ({a.pending_actual.value})
                              </button>
                            )}
                          </div>
                        </div>
                        <div style={{ position: 'relative', width: 82, height: 82, flexShrink: 0, display: 'grid', placeItems: 'center' }}>
                          <svg viewBox="0 0 80 80" style={{ width: 82, height: 82, transform: 'rotate(-90deg)' }} aria-hidden="true">
                            <circle cx="40" cy="40" r="32" stroke="var(--surface-muted)" strokeWidth="7" fill="none" />
                            <circle
                              cx="40"
                              cy="40"
                              r="32"
                              stroke={strokeColor}
                              strokeWidth="7"
                              strokeLinecap="round"
                              fill="none"
                              strokeDasharray={dashTotal}
                              strokeDashoffset={att === null && fcAtt === null ? dashTotal : dashOffset.toFixed(1)}
                            />
                          </svg>
                          <span className="mono" style={{ position: 'absolute', fontSize: 13, fontWeight: 700, color: 'var(--green)' }}>
                            {att !== null ? `${att.toFixed(0)}%` : fcAtt !== null ? `${fcAtt.toFixed(0)}%` : '—'}
                          </span>
                        </div>
                      </article>
                    );
                  })}
                </div>
              </section>
            ))}
          </div>
        )
      ) : tab === 'kpis' ? (
        <section className="panel">
          <div className="panelhead">
            <div>
              <h2>Assigned KRAs & KPIs</h2>
              <p>Targets, approved actuals, remaining gaps, and end-of-cycle health projections</p>
            </div>
            <span className="projection-banner">Projection, not a rating</span>
          </div>
          {assignments.length === 0 ? (
            <div className="empty"><b>No KPIs assigned in this cycle for your scope.</b><small>Publish a role template and assign it before publishing a cycle.</small></div>
          ) : (
            <div className="tablewrap">
              <table>
                <thead>
                  <tr><th>Person</th><th>Role / KRA</th><th>KPI & Direction</th><th>Target</th><th>Approved Actual</th><th>Attainment</th><th>Health Forecast</th><th>Pending</th><th>Actions</th></tr>
                </thead>
                <tbody>
                  {assignments.map((a) => {
                    const snap = a.kpi_snapshot || {};
                    const isSelf = a.user_id === me?.user?.user_id;
                    const fc = a.forecast;
                    return (
                      <tr key={a.id}>
                        <td><strong>{a.user_name}</strong><div><small style={{ color: 'var(--muted)' }}>{a.role_title || a.team_name || ''}</small></div></td>
                        <td>
                          <div>{snap.kra_name || 'KRA'}</div>
                          <small style={{ color: 'var(--muted)' }}>{a.role_template_name} v{a.template_version}</small>
                        </td>
                        <td>
                          <strong>{snap.kpi_name || snap.name}</strong>
                          <div><small style={{ color: 'var(--muted)' }}>{statusLabel(snap.direction)} · {snap.cadence}</small></div>
                        </td>
                        <td>
                          {a.target ?? snap.target ?? '—'} {snap.unit || ''}
                          <div><small style={{ color: 'var(--muted)' }}>Level: {a.target_level}</small></div>
                        </td>
                        <td>
                          {a.actual !== null && a.actual !== undefined ? `${a.actual} ${snap.unit || ''}` : <span className="pill warn">Missing</span>}
                          {a.remaining_gap !== null && a.remaining_gap !== undefined && (
                            <div><small style={{ color: 'var(--muted)' }}>Gap to close: {Math.abs(a.remaining_gap).toFixed(2)} {snap.unit || ''}</small></div>
                          )}
                        </td>
                        <td>
                          {a.capped_attainment !== null && a.capped_attainment !== undefined ? (
                            <>
                              <strong>{Number(a.capped_attainment).toFixed(1)}%</strong>
                              {a.raw_attainment !== a.capped_attainment && <small style={{ color: 'var(--muted)' }}> (raw {Number(a.raw_attainment).toFixed(1)}%)</small>}
                            </>
                          ) : '—'}
                        </td>
                        <td>
                          <div style={{ display: 'grid', gap: 4, justifyItems: 'start' }}>
                            <StatusChip
                              status={fc?.status || 'not_enough_data'}
                              projectedAttainment={fc?.projected_attainment}
                              showValue={fc?.projected_attainment !== null && fc?.projected_attainment !== undefined}
                            />
                            <button
                              type="button"
                              className="secondary smallbtn"
                              onClick={() => setForecastAssId(a.id)}
                            >
                              Forecast Details
                            </button>
                          </div>
                        </td>
                        <td>
                          {a.pending_actual ? (
                            <div>
                              <span className="pill info">Pending: {a.pending_actual.value}</span>
                              {canApproveGoals && a.pending_actual.entered_by !== me?.user?.user_id && (
                                <div className="btn-row" style={{ marginTop: 4 }}>
                                  <button className="primary smallbtn" disabled={busy} onClick={() => setDecision({ id: a.pending_actual.id, approve: true })}>Approve</button>
                                  <button className="secondary smallbtn" disabled={busy} onClick={() => setDecision({ id: a.pending_actual.id, approve: false })}>Reject</button>
                                </div>
                              )}
                            </div>
                          ) : a.latest_decision === 'rejected' ? (
                            <span className="pill bad">Rejected</span>
                          ) : '—'}
                        </td>
                        <td>
                          <div className="btn-row">
                            {hasPerm(me, 'goals', 'edit') && (
                              <>
                                <button className="primary smallbtn" onClick={() => { setSelectedAss(a); setModalMode('actual'); setActualVal(''); setActualNote(''); }}>Update Actual</button>
                                {(isSelf || canApproveGoals) && (
                                  <button className="secondary smallbtn" onClick={() => { setSelectedAss(a); setModalMode('target'); setNewTarget(String(a.target ?? snap.target ?? '')); }}>Target Change</button>
                                )}
                              </>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      ) : tab === 'scorecard' ? (
        <section className="panel">
          <div className="panelhead">
            <div>
              <h2>My Cycle Scorecard</h2>
              <p>{scorecard?.formula}</p>
            </div>
            <span className="pill">{scorecard?.overall_score !== null && scorecard?.overall_score !== undefined ? `Overall: ${Number(scorecard.overall_score).toFixed(1)}%` : 'Incomplete'}</span>
          </div>
          {!scorecard?.kras?.length ? (
            <div className="empty"><b>No scorecard data yet for your account in this cycle.</b></div>
          ) : (
            <div style={{ display: 'grid', gap: 12 }}>
              {scorecard.kras.map((kr: any) => (
                <div key={kr.kra_id} className="card-sub">
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 8 }}>
                    <strong>{kr.name} (Weight: {kr.weight})</strong>
                    <span className={`pill ${kr.is_final ? '' : 'warn'}`}>
                      {kr.score !== null ? `${Number(kr.score).toFixed(1)}%` : 'Missing'} · {Number(kr.completeness).toFixed(0)}% complete
                    </span>
                  </div>
                  <table>
                    <thead><tr><th>KPI</th><th>Target</th><th>Actual</th><th>Capped Attainment</th><th>Status</th></tr></thead>
                    <tbody>
                      {kr.kpis.map((k: any) => (
                        <tr key={k.kpi_id}>
                          <td>{k.name}</td>
                          <td>{k.target ?? '—'} {k.unit || ''}</td>
                          <td>{k.raw_actual ?? '—'} {k.unit || ''}</td>
                          <td>{k.capped_attainment !== null ? `${Number(k.capped_attainment).toFixed(1)}%` : '—'}</td>
                          <td><span className={`pill ${k.status === 'computed' ? '' : 'warn'}`}>{statusLabel(k.status)}</span></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ))}
            </div>
          )}
        </section>
      ) : (
        <section className="panel">
          <div className="panelhead"><div><h2>Target Change Requests</h2><p>Auditable requests; historical values are never overwritten</p></div></div>
          {targetChanges.length === 0 ? (
            <div className="empty"><b>No target change requests in this cycle.</b></div>
          ) : (
            <table>
              <thead><tr><th>Person</th><th>KPI</th><th>Current → Proposed</th><th>Effective From</th><th>Reason</th><th>Status</th></tr></thead>
              <tbody>
                {targetChanges.map((tc) => (
                  <tr key={tc.id}>
                    <td>{tc.user_name}</td>
                    <td>{tc.kpi_name}</td>
                    <td>{tc.current_target} → <strong>{tc.proposed_target}</strong></td>
                    <td>{tc.effective_from}</td>
                    <td>{tc.reason}</td>
                    <td><span className={`pill ${tc.status === 'approved' ? '' : tc.status === 'rejected' ? 'bad' : 'warn'}`}>{statusLabel(tc.status)}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {modalMode && selectedAss && (
        <div className="modalback" onClick={() => setModalMode(null)}>
          <section className="panel modal" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
            <div className="panelhead">
              <h2>{modalMode === 'actual' ? 'Submit KPI Actual' : 'Request Target Change'}</h2>
              <button className="secondary smallbtn" onClick={() => setModalMode(null)}>Close</button>
            </div>
            <p style={{ marginTop: 0, color: 'var(--muted)' }}>
              {selectedAss.kpi_snapshot?.kpi_name} · Current target: {selectedAss.target} {selectedAss.kpi_snapshot?.unit || ''}
            </p>
            {modalMode === 'actual' ? (
              <form className="formgrid" onSubmit={submitActual}>
                <label>Actual value
                  <input type="number" step="any" value={actualVal} onChange={(e) => setActualVal(e.target.value)} required />
                </label>
                {selectedAss.kpi_snapshot?.direction === 'percentage_ratio' && (
                  <label>Denominator
                    <input type="number" step="any" value={actualDen} onChange={(e) => setActualDen(e.target.value)} required />
                  </label>
                )}
                <label className="full">Evidence note
                  <textarea value={actualNote} onChange={(e) => setActualNote(e.target.value)} placeholder="Supporting details or source reference..." />
                </label>
                <label className="full">Evidence link (optional)
                  <input type="url" value={actualUrl} onChange={(e) => setActualUrl(e.target.value)} placeholder="https://..." />
                </label>
                <button className="primary" disabled={busy}>Submit Actual</button>
              </form>
            ) : (
              <form className="formgrid" onSubmit={submitTargetChange}>
                <label>Proposed target
                  <input type="number" step="any" value={newTarget} onChange={(e) => setNewTarget(e.target.value)} required />
                </label>
                <label>Effective from
                  <input type="date" value={effDate} onChange={(e) => setEffDate(e.target.value)} required />
                </label>
                <label className="full">Reason (required)
                  <textarea value={reason} onChange={(e) => setReason(e.target.value)} required minLength={3} />
                </label>
                <button className="primary" disabled={busy}>Submit Request</button>
              </form>
            )}
          </section>
        </div>
      )}
      {forecastAssId && (
        <ForecastDrawer
          assignmentId={forecastAssId}
          onClose={() => setForecastAssId(null)}
        />
      )}
      {decision && (
        <ConfirmDialog title={decision.approve ? 'Approve KPI actual' : 'Reject KPI actual'} confirmLabel={decision.approve ? 'Approve' : 'Reject'} danger={!decision.approve}
          reasonLabel={decision.approve ? 'Approval note (optional)' : 'Rejection reason'} reasonRequired={!decision.approve}
          onCancel={() => setDecision(null)}
          onConfirm={async (reason) => { const d = decision; setDecision(null); await decideActual(d.id, d.approve, reason); }} />
      )}
    </>
  );
}
