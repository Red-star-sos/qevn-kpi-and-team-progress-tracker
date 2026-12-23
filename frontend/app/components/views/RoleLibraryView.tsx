'use client';
import { useEffect, useState } from 'react';
import { apiFetch, statusLabel } from '../../lib/api';
import Skeleton from '../Skeleton';
import type { MeResponse } from '../../lib/types';
import ConfirmDialog from '../ConfirmDialog';

type Props = { me: MeResponse | null };

export default function RoleLibraryView({ me }: Props) {
  const [firstLoad, setFirstLoad] = useState(true);
  const [ask, setAsk] = useState<null | { title: string; message?: string; confirmLabel?: string; danger?: boolean; reasonLabel?: string; reasonRequired?: boolean; run: (reason: string) => void | Promise<void> }>(null);
  const [tab, setTab] = useState<'studio' | 'rbac' | 'assignments'>('studio');
  const [templates, setTemplates] = useState<any[]>([]);
  const [selectedVerId, setSelectedVerId] = useState('');
  const [studio, setStudio] = useState<any>(null);
  const [roles, setRoles] = useState<any[]>([]);
  const [selectedRoleId, setSelectedRoleId] = useState('');
  const [catalog, setCatalog] = useState<{ modules: string[]; actions: string[]; scopes: string[] } | null>(null);
  const [permDraft, setPermDraft] = useState<Array<{ module: string; action: string; scope: string }>>([]);
  const [assignments, setAssignments] = useState<any[]>([]);
  const [org, setOrg] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [notice, setNotice] = useState('');

  // Create template modal
  const [tplModal, setTplModal] = useState(false);
  const [tplName, setTplName] = useState('');
  const [tplKey, setTplKey] = useState('');
  const [tplPurpose, setTplPurpose] = useState('');
  const [tplMode, setTplMode] = useState('sum_100');

  // Studio draft edits
  const [draftPurpose, setDraftPurpose] = useState('');
  const [draftResp, setDraftResp] = useState('');
  const [draftComp, setDraftComp] = useState('');

  // Add KRA / KPI forms
  const [kraName, setKraName] = useState('');
  const [kraWeight, setKraWeight] = useState('50');
  const [kraDesc, setKraDesc] = useState('');
  const [kpiKraId, setKpiKraId] = useState('');
  const [kpiName, setKpiName] = useState('');
  const [kpiDir, setKpiDir] = useState('higher_is_better');
  const [kpiType, setKpiType] = useState('number');
  const [kpiUnit, setKpiUnit] = useState('');
  const [kpiTarget, setKpiTarget] = useState('10');
  const [kpiWeight, setKpiWeight] = useState('100');
  const [kpiCadence, setKpiCadence] = useState('quarterly');
  const [kpiAgg, setKpiAgg] = useState('sum');
  const [kpiPhasing, setKpiPhasing] = useState('linear');
  const [kpiEvReq, setKpiEvReq] = useState(false);

  // Assign template
  const [assignUsers, setAssignUsers] = useState<string[]>([]);
  const [assignTeam, setAssignTeam] = useState('');
  const [assignDate, setAssignDate] = useState(new Date().toISOString().slice(0, 10));
  const [assignPreview, setAssignPreview] = useState<any>(null);

  // Create RBAC role
  const [roleModal, setRoleModal] = useState(false);
  const [roleName, setRoleName] = useState('');
  const [roleKey, setRoleKey] = useState('');
  const [roleDesc, setRoleDesc] = useState('');

  async function load() {
    if (!me) return;
    setErr('');
    try {
      const [tpls, rls, cat, ass, o] = await Promise.all([
        apiFetch<any[]>('/admin/role-templates'),
        apiFetch<any[]>('/admin/roles'),
        apiFetch<any>('/admin/permissions'),
        apiFetch<any[]>('/admin/role-assignments'),
        apiFetch('/admin/organization').catch(() => ({ people: [], teams: [] })),
      ]);
      setTemplates(tpls);
      setRoles(rls);
      setCatalog(cat);
      setAssignments(ass);
      setOrg(o);
      if (tpls.length && !selectedVerId) setSelectedVerId(tpls[0].version_id);
      if (rls.length && !selectedRoleId) {
        setSelectedRoleId(rls[0].id);
        setPermDraft(rls[0].permissions || []);
      }
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function loadStudio(vid: string) {
    if (!vid) return;
    try {
      const st = await apiFetch(`/admin/role-templates/${vid}`);
      setStudio(st);
      setDraftPurpose(st.template.purpose || '');
      setDraftResp((st.template.responsibilities || []).join('\n'));
      setDraftComp((st.template.competencies || []).join('\n'));
      if (st.kras.length) setKpiKraId(st.kras[0].id);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  useEffect(() => {
    if (!me) return;
    Promise.resolve(load()).finally(() => setFirstLoad(false));
  }, [me?.user?.user_id]);

  useEffect(() => {
    if (selectedVerId) loadStudio(selectedVerId);
  }, [selectedVerId]);

  useEffect(() => {
    const r = roles.find((x) => x.id === selectedRoleId);
    if (r) setPermDraft(r.permissions || []);
  }, [selectedRoleId, roles]);

  async function createTemplate(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr('');
    try {
      const res = await apiFetch('/admin/role-templates', {
        method: 'POST',
        body: {
          name: tplName,
          key: (tplKey || tplName).toLowerCase().replace(/[^a-z0-9]+/g, '-'),
          purpose: tplPurpose || null,
          weighting_mode: tplMode,
        },
      });
      setTplModal(false);
      setTplName('');
      setTplKey('');
      setTplPurpose('');
      setNotice('Draft role template created. Add KRAs and KPIs, then publish.');
      await load();
      setSelectedVerId(res.version_id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function saveDraftMeta() {
    if (!studio) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/admin/role-templates/${studio.template.version_id}`, {
        method: 'PATCH',
        body: {
          purpose: draftPurpose,
          responsibilities: draftResp.split('\n').map((x) => x.trim()).filter(Boolean),
          competencies: draftComp.split('\n').map((x) => x.trim()).filter(Boolean),
        },
      });
      setNotice('Template details saved.');
      loadStudio(studio.template.version_id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function addKra(e: React.FormEvent) {
    e.preventDefault();
    if (!studio) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/admin/role-templates/${studio.template.version_id}/kras`, {
        method: 'POST',
        body: { name: kraName, description: kraDesc || null, weight: Number(kraWeight), position: studio.kras.length + 1 },
      });
      setKraName('');
      setKraDesc('');
      loadStudio(studio.template.version_id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function deleteKra(id: string) {
    if (!studio) return;
    await apiFetch(`/admin/kras/${id}`, { method: 'DELETE' });
    loadStudio(studio.template.version_id);
  }

  async function addKpi(e: React.FormEvent) {
    e.preventDefault();
    if (!kpiKraId) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/admin/kras/${kpiKraId}/kpis`, {
        method: 'POST',
        body: {
          name: kpiName,
          metric_type: kpiType,
          direction: kpiDir,
          unit: kpiUnit || null,
          target: kpiTarget ? Number(kpiTarget) : null,
          weight: Number(kpiWeight),
          cadence: kpiCadence,
          aggregation: kpiAgg,
          phasing_curve: kpiPhasing,
          evidence_rule: { required: kpiEvReq },
        },
      });
      setKpiName('');
      loadStudio(studio.template.version_id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function deleteKpi(id: string) {
    if (!studio) return;
    await apiFetch(`/admin/kpis/${id}`, { method: 'DELETE' });
    loadStudio(studio.template.version_id);
  }

  function publishVersion() {
    if (!studio) return;
    setAsk({ title: 'Publish this template version?', message: 'Published versions become immutable.', confirmLabel: 'Publish', run: () => doPublishVersion() });
  }

  async function doPublishVersion() {
    if (!studio) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/admin/role-templates/${studio.template.version_id}/publish`, { method: 'POST' });
      setNotice('Template version published!');
      await load();
      loadStudio(studio.template.version_id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function createNewVersion() {
    if (!studio) return;
    setBusy(true);
    setErr('');
    try {
      const res = await apiFetch(`/admin/role-templates/${studio.template.template_id}/versions`, { method: 'POST' });
      setNotice(`Draft v${res.version} created from previous version.`);
      await load();
      setSelectedVerId(res.version_id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function duplicateTpl() {
    if (!studio) return;
    setBusy(true);
    try {
      const res = await apiFetch(`/admin/role-templates/${studio.template.template_id}/duplicate`, { method: 'POST' });
      setNotice(`Duplicated as "${res.name}".`);
      await load();
      setSelectedVerId(res.version_id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function previewAssign() {
    if (!studio) return;
    setBusy(true);
    setErr('');
    try {
      const res = await apiFetch('/admin/role-assignments/preview', {
        method: 'POST',
        body: { user_ids: assignUsers, team_id: assignTeam || null, template_version_id: studio.template.version_id, effective_from: assignDate },
      });
      setAssignPreview(res);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function confirmAssign() {
    if (!studio) return;
    setBusy(true);
    setErr('');
    try {
      const res = await apiFetch('/admin/role-assignments', {
        method: 'POST',
        body: { user_ids: assignUsers, team_id: assignTeam || null, template_version_id: studio.template.version_id, effective_from: assignDate },
      });
      setNotice(`Template assigned to ${res.assigned} new person(s).`);
      setAssignPreview(null);
      await load();
      loadStudio(studio.template.version_id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  // RBAC role handlers
  const activeRole = roles.find((r) => r.id === selectedRoleId);

  function togglePerm(mod: string, act: string, scope: string) {
    if (activeRole?.is_super_admin) return;
    setPermDraft((prev) => {
      const exists = prev.some((p) => p.module === mod && p.action === act && p.scope === scope);
      if (exists) return prev.filter((p) => !(p.module === mod && p.action === act && p.scope === scope));
      return [...prev, { module: mod, action: act, scope }];
    });
  }

  async function savePermissions() {
    if (!activeRole) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/admin/roles/${activeRole.id}/permissions`, { method: 'PUT', body: permDraft });
      setNotice('Role permissions updated (effective immediately).');
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function createRole(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr('');
    try {
      const res = await apiFetch('/admin/roles', {
        method: 'POST',
        body: { name: roleName, key: (roleKey || roleName).toLowerCase().replace(/[^a-z0-9]+/g, '_'), description: roleDesc || null },
      });
      setRoleModal(false);
      setRoleName('');
      setRoleKey('');
      setRoleDesc('');
      setNotice('Custom role created.');
      await load();
      setSelectedRoleId(res.id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  function roleAction(act: 'duplicate' | 'versions' | 'deactivate') {
    if (!activeRole) return;
    if (act === 'deactivate') {
      setAsk({ title: `Deactivate role "${activeRole.name}"?`, confirmLabel: 'Deactivate', danger: true, run: () => doRoleAction(act) });
      return;
    }
    void doRoleAction(act);
  }

  async function doRoleAction(act: 'duplicate' | 'versions' | 'deactivate') {
    if (!activeRole) return;
    setBusy(true);
    setErr('');
    try {
      const res = await apiFetch(`/admin/roles/${activeRole.id}/${act}`, { method: 'POST' });
      setNotice(`Role ${act} completed.`);
      await load();
      if (res.id) setSelectedRoleId(res.id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  const isDraft = studio?.template?.status === 'draft';

  if (firstLoad) return <Skeleton rows={5} label="Loading" />;
  return (
    <>
      {ask && <ConfirmDialog title={ask.title} message={ask.message} confirmLabel={ask.confirmLabel} danger={ask.danger} reasonLabel={ask.reasonLabel} reasonRequired={ask.reasonRequired} onCancel={() => setAsk(null)} onConfirm={async (r) => { const a = ask; setAsk(null); await a.run(r); }} />}
      <div className="tabs">
        <button className={`tab ${tab === 'studio' ? 'active' : ''}`} onClick={() => setTab('studio')}>Role Template Studio ({templates.length})</button>
        <button className={`tab ${tab === 'rbac' ? 'active' : ''}`} onClick={() => setTab('rbac')}>Custom RBAC Roles ({roles.length})</button>
        <button className={`tab ${tab === 'assignments' ? 'active' : ''}`} onClick={() => setTab('assignments')}>Active Assignments ({assignments.length})</button>
      </div>

      {err && <div className="errorbox" role="alert"><span>{err}</span><button onClick={() => setErr('')}>×</button></div>}
      {notice && <div className="hint"><span>{notice}</span><button className="secondary smallbtn" onClick={() => setNotice('')}>Dismiss</button></div>}

      {tab === 'studio' && (
        <div className="grid-2" style={{ gridTemplateColumns: '0.8fr 1.5fr' }}>
          <section className="panel">
            <div className="panelhead">
              <div><h2>Templates & Versions</h2></div>
              <button className="primary smallbtn" onClick={() => setTplModal(true)}>+ New Template</button>
            </div>
            <div style={{ display: 'grid', gap: 8 }}>
              {templates.map((t) => (
                <button
                  key={t.version_id}
                  type="button"
                  onClick={() => setSelectedVerId(t.version_id)}
                  className="persona-btn"
                  style={{ background: selectedVerId === t.version_id ? 'var(--mint)' : '#fff' }}
                >
                  <div>
                    <strong>{t.name} (v{t.version})</strong>
                    <div><small style={{ color: 'var(--muted)' }}>{t.kra_count} KRAs · {t.kpi_count} KPIs · {t.assigned_count} assigned</small></div>
                  </div>
                  <span className={`pill ${t.status === 'published' ? '' : t.status === 'draft' ? 'info' : 'neutral'}`}>{statusLabel(t.status)}</span>
                </button>
              ))}
            </div>
          </section>

          <section className="panel">
            {!studio ? (
              <div className="empty"><b>Select a role template version to inspect or edit.</b></div>
            ) : (
              <>
                <div className="panelhead">
                  <div>
                    <h2>{studio.template.name} · v{studio.template.version}</h2>
                    <p>Status: <strong>{statusLabel(studio.template.status)}</strong> · Weight mode: {studio.template.weighting_mode}</p>
                  </div>
                  <div className="btn-row">
                    {isDraft && (
                      <button className="primary smallbtn" disabled={busy || studio.weight_errors.length > 0} onClick={publishVersion}>
                        Publish Immutable Version
                      </button>
                    )}
                    {!isDraft && (
                      <button className="primary smallbtn" disabled={busy} onClick={createNewVersion}>
                        + New Draft Version
                      </button>
                    )}
                    <button className="secondary smallbtn" disabled={busy} onClick={duplicateTpl}>Duplicate</button>
                  </div>
                </div>

                {studio.weight_errors?.length > 0 && (
                  <div className="warnbox">
                    <strong>Weight validation (must pass before publish):</strong> {studio.weight_errors.join(' · ')}
                  </div>
                )}

                <div className="card-sub" style={{ marginBottom: 14 }}>
                  <div className="formgrid">
                    <label className="full">Role purpose<input value={draftPurpose} disabled={!isDraft} onChange={(e) => setDraftPurpose(e.target.value)} /></label>
                    <label>Responsibilities (one per line)<textarea value={draftResp} disabled={!isDraft} onChange={(e) => setDraftResp(e.target.value)} /></label>
                    <label>Competencies (one per line)<textarea value={draftComp} disabled={!isDraft} onChange={(e) => setDraftComp(e.target.value)} /></label>
                  </div>
                  {isDraft && <button className="secondary smallbtn" style={{ marginTop: 8 }} disabled={busy} onClick={saveDraftMeta}>Save Profile Text</button>}
                </div>

                <h3>KRAs & KPIs</h3>
                {studio.kras.map((kr: any) => (
                  <div key={kr.id} className="card-sub" style={{ marginBottom: 10 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                      <strong>{kr.name} (Weight: {kr.weight}%)</strong>
                      {isDraft && <button className="secondary smallbtn" onClick={() => deleteKra(kr.id)}>Remove KRA</button>}
                    </div>
                    <table>
                      <thead><tr><th>KPI</th><th>Direction</th><th>Target</th><th>Cadence / Agg</th><th>Weight</th><th></th></tr></thead>
                      <tbody>
                        {kr.kpis.map((kp: any) => (
                          <tr key={kp.id}>
                            <td><strong>{kp.name}</strong>{kp.evidence_rule?.required && <span className="pill info" style={{ marginLeft: 4 }}>Ev req</span>}</td>
                            <td>{statusLabel(kp.direction)}</td>
                            <td>{kp.target ?? '—'} {kp.unit || ''}</td>
                            <td>{kp.cadence} / {kp.aggregation}</td>
                            <td>{kp.weight}%</td>
                            <td>{isDraft && <button className="secondary smallbtn" onClick={() => deleteKpi(kp.id)}>×</button>}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ))}

                {isDraft && (
                  <div className="grid-2" style={{ marginTop: 12 }}>
                    <form onSubmit={addKra} className="card-sub" style={{ display: 'grid', gap: 8 }}>
                      <strong>Add KRA</strong>
                      <input value={kraName} onChange={(e) => setKraName(e.target.value)} placeholder="KRA name" required />
                      <input type="number" step="0.01" value={kraWeight} onChange={(e) => setKraWeight(e.target.value)} placeholder="Weight (e.g. 50)" required />
                      <input value={kraDesc} onChange={(e) => setKraDesc(e.target.value)} placeholder="Description" />
                      <button className="secondary smallbtn" disabled={busy}>+ Add KRA</button>
                    </form>
                    <form onSubmit={addKpi} className="card-sub" style={{ display: 'grid', gap: 8 }}>
                      <strong>Add KPI</strong>
                      <select value={kpiKraId} onChange={(e) => setKpiKraId(e.target.value)} required>
                        <option value="">Select KRA...</option>
                        {studio.kras.map((k: any) => <option key={k.id} value={k.id}>{k.name}</option>)}
                      </select>
                      <input value={kpiName} onChange={(e) => setKpiName(e.target.value)} placeholder="KPI name" required />
                      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
                        <select value={kpiDir} onChange={(e) => setKpiDir(e.target.value)}>
                          <option value="higher_is_better">Higher is better</option>
                          <option value="lower_is_better">Lower is better</option>
                          <option value="within_range">Within range</option>
                          <option value="binary_milestone">Binary milestone</option>
                          <option value="percentage_ratio">Percentage ratio</option>
                        </select>
                        <select value={kpiType} onChange={(e) => setKpiType(e.target.value)}>
                          <option value="number">Number</option>
                          <option value="percentage">Percentage</option>
                          <option value="currency">Currency</option>
                          <option value="duration">Duration</option>
                          <option value="rating">Rating</option>
                          <option value="boolean">Boolean</option>
                        </select>
                      </div>
                      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 6 }}>
                        <input value={kpiUnit} onChange={(e) => setKpiUnit(e.target.value)} placeholder="Unit" />
                        <input type="number" step="any" value={kpiTarget} onChange={(e) => setKpiTarget(e.target.value)} placeholder="Target" />
                        <input type="number" step="0.01" value={kpiWeight} onChange={(e) => setKpiWeight(e.target.value)} placeholder="Weight %" required />
                      </div>
                      <select value={kpiPhasing} onChange={(e) => setKpiPhasing(e.target.value)} aria-label="Phasing curve">
                        <option value="linear">Phasing: Linear pace</option>
                        <option value="front_loaded">Phasing: Front-loaded</option>
                        <option value="back_loaded">Phasing: Back-loaded</option>
                      </select>
                      <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12 }}>
                        <input type="checkbox" checked={kpiEvReq} onChange={(e) => setKpiEvReq(e.target.checked)} /> Require evidence
                      </label>
                      <button className="secondary smallbtn" disabled={busy || !studio.kras.length}>+ Add KPI</button>
                    </form>
                  </div>
                )}

                {studio.template.status === 'published' && (
                  <div className="card-sub" style={{ marginTop: 14, display: 'grid', gap: 8 }}>
                    <strong>Assign Published Template to People or Team</strong>
                    <div className="toolbar" style={{ marginBottom: 0 }}>
                      <select value={assignTeam} onChange={(e) => { setAssignTeam(e.target.value); setAssignPreview(null); }}>
                        <option value="">Select team (optional)...</option>
                        {(org?.teams || []).map((t: any) => <option key={t.id} value={t.id}>{t.name}</option>)}
                      </select>
                      <input type="date" value={assignDate} onChange={(e) => setAssignDate(e.target.value)} />
                    </div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                      {(org?.people || []).filter((p: any) => p.status === 'active').map((u: any) => (
                        <label key={u.id} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12 }}>
                          <input type="checkbox" checked={assignUsers.includes(u.id)} onChange={() => { setAssignUsers((prev) => prev.includes(u.id) ? prev.filter((x) => x !== u.id) : [...prev, u.id]); setAssignPreview(null); }} />
                          {u.name}
                        </label>
                      ))}
                    </div>
                    {assignPreview && (
                      <div className="hint" style={{ marginBottom: 0 }}>
                        Preview: {assignPreview.count} people ({assignPreview.people.map((p: any) => p.name).join(', ')})
                      </div>
                    )}
                    <div className="btn-row">
                      <button className="secondary smallbtn" disabled={busy} onClick={previewAssign}>Preview Assignment</button>
                      <button className="primary smallbtn" disabled={busy || !assignPreview} onClick={confirmAssign}>Confirm Assign</button>
                    </div>
                  </div>
                )}
              </>
            )}
          </section>
        </div>
      )}

      {tab === 'rbac' && (
        <div className="grid-2" style={{ gridTemplateColumns: '0.75fr 1.5fr' }}>
          <section className="panel">
            <div className="panelhead">
              <div><h2>System & Custom Roles</h2></div>
              <button className="primary smallbtn" onClick={() => setRoleModal(true)}>+ Custom Role</button>
            </div>
            <div style={{ display: 'grid', gap: 8 }}>
              {roles.map((r) => (
                <button
                  key={r.id}
                  type="button"
                  onClick={() => setSelectedRoleId(r.id)}
                  className="persona-btn"
                  style={{ background: selectedRoleId === r.id ? 'var(--mint)' : '#fff' }}
                >
                  <div>
                    <strong>{r.name} (v{r.version})</strong>
                    <div><small style={{ color: 'var(--muted)' }}>{r.assigned_users} users · {r.permissions.length} grants</small></div>
                  </div>
                  <span className={`pill ${r.status === 'active' ? '' : 'bad'}`}>{r.is_super_admin ? 'Super Admin' : statusLabel(r.status)}</span>
                </button>
              ))}
            </div>
          </section>

          <section className="panel">
            {!activeRole ? (
              <div className="empty"><b>Select a role to view or edit permissions.</b></div>
            ) : (
              <>
                <div className="panelhead">
                  <div>
                    <h2>{activeRole.name} (v{activeRole.version})</h2>
                    <p>{activeRole.description || activeRole.key}</p>
                  </div>
                  <div className="btn-row">
                    {!activeRole.is_super_admin && (
                      <>
                        <button className="secondary smallbtn" disabled={busy} onClick={() => roleAction('duplicate')}>Duplicate</button>
                        <button className="secondary smallbtn" disabled={busy || activeRole.status !== 'active'} onClick={() => roleAction('versions')}>New Version</button>
                        <button className="danger smallbtn" disabled={busy || activeRole.status !== 'active'} onClick={() => roleAction('deactivate')}>Deactivate</button>
                      </>
                    )}
                  </div>
                </div>

                {activeRole.is_super_admin ? (
                  <div className="hint">Super Admin holds immutable org-wide permissions and is protected by the last-Super-Admin invariant.</div>
                ) : (
                  <>
                    <div className="tablewrap" style={{ maxHeight: 420 }}>
                      <table>
                        <thead><tr><th>Module</th><th>Action</th><th>Scopes (toggle)</th></tr></thead>
                        <tbody>
                          {(catalog?.modules || []).flatMap((mod) =>
                            (catalog?.actions || []).map((act) => (
                              <tr key={`${mod}-${act}`}>
                                <td><strong>{mod}</strong></td>
                                <td>{act}</td>
                                <td>
                                  <div className="btn-row">
                                    {(catalog?.scopes || []).map((sc) => {
                                      const on = permDraft.some((p) => p.module === mod && p.action === act && p.scope === sc);
                                      return (
                                        <button
                                          key={sc}
                                          type="button"
                                          onClick={() => togglePerm(mod, act, sc)}
                                          className={on ? 'primary smallbtn' : 'secondary smallbtn'}
                                          style={{ padding: '3px 7px', fontSize: 10.5 }}
                                        >
                                          {sc}
                                        </button>
                                      );
                                    })}
                                  </div>
                                </td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                    <div style={{ marginTop: 12 }}>
                      <button className="primary" disabled={busy || activeRole.status !== 'active'} onClick={savePermissions}>Save Permission Matrix</button>
                    </div>
                  </>
                )}
              </>
            )}
          </section>
        </div>
      )}

      {tab === 'assignments' && (
        <section className="panel">
          <div className="panelhead"><div><h2>Role Template Assignments</h2></div></div>
          {assignments.length === 0 ? (
            <div className="empty"><b>No template assignments yet.</b></div>
          ) : (
            <table>
              <thead><tr><th>Person</th><th>Template</th><th>Version</th><th>Effective From</th><th>Status</th></tr></thead>
              <tbody>
                {assignments.map((a) => (
                  <tr key={a.id}>
                    <td><strong>{a.user_name}</strong><div><small>{a.user_email}</small></div></td>
                    <td>{a.template_name}</td>
                    <td>v{a.version}</td>
                    <td>{a.effective_from}</td>
                    <td><span className="pill">{statusLabel(a.version_status)}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {tplModal && (
        <div className="modalback" onClick={() => setTplModal(false)}>
          <section className="panel modal" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
            <div className="panelhead"><h2>New Role Template</h2><button className="secondary smallbtn" onClick={() => setTplModal(false)}>Close</button></div>
            <form className="formgrid" onSubmit={createTemplate}>
              <label>Template name<input value={tplName} onChange={(e) => setTplName(e.target.value)} required /></label>
              <label>Key<input value={tplKey} onChange={(e) => setTplKey(e.target.value)} placeholder="auto-generated if blank" /></label>
              <label>Weighting mode
                <select value={tplMode} onChange={(e) => setTplMode(e.target.value)}>
                  <option value="sum_100">Sum to 100% (Default)</option>
                  <option value="custom">Custom weights</option>
                </select>
              </label>
              <label className="full">Purpose<textarea value={tplPurpose} onChange={(e) => setTplPurpose(e.target.value)} /></label>
              <button className="primary" disabled={busy}>Create Draft Template</button>
            </form>
          </section>
        </div>
      )}

      {roleModal && (
        <div className="modalback" onClick={() => setRoleModal(false)}>
          <section className="panel modal" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
            <div className="panelhead"><h2>Create Custom RBAC Role</h2><button className="secondary smallbtn" onClick={() => setRoleModal(false)}>Close</button></div>
            <form className="formgrid" onSubmit={createRole}>
              <label>Role name<input value={roleName} onChange={(e) => setRoleName(e.target.value)} required /></label>
              <label>Key<input value={roleKey} onChange={(e) => setRoleKey(e.target.value)} placeholder="e.g. qa_lead" /></label>
              <label className="full">Description<textarea value={roleDesc} onChange={(e) => setRoleDesc(e.target.value)} /></label>
              <button className="primary" disabled={busy}>Create Role</button>
            </form>
          </section>
        </div>
      )}
    </>
  );
}
