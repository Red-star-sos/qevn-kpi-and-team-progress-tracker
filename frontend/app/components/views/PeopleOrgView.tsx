'use client';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { apiFetch, fmtDateTime, hasPerm, statusLabel } from '../../lib/api';
import Skeleton from '../Skeleton';
import type { MeResponse, OrgInviteItem } from '../../lib/types';
import ConfirmDialog from '../ConfirmDialog';
import Employee360 from '../Employee360';
import InformMailModal from '../InformMailModal';

type Props = { me: MeResponse | null };

export default function PeopleOrgView({ me }: Props) {
  const [firstLoad, setFirstLoad] = useState(true);
  const [tab, setTab] = useState<'people' | 'invites' | 'structure' | 'calendar'>('people');
  const [org, setOrg] = useState<any>(null);
  const [roles, setRoles] = useState<any[]>([]);
  const [invites, setInvites] = useState<OrgInviteItem[]>([]);
  const [calendarDays, setCalendarDays] = useState<any[]>([]);
  const [search, setSearch] = useState('');
  const [deptFilter, setDeptFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [selectedPerson, setSelectedPerson] = useState<any>(null);
  const [personModalOpen, setPersonModalOpen] = useState(false);
  const [deptModalOpen, setDeptModalOpen] = useState(false);
  const [teamModalOpen, setTeamModalOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [quotaUpgrade, setQuotaUpgrade] = useState(false);
  const [notice, setNotice] = useState('');

  // Email workspace invite form (POST /auth/invites)
  const [invEmail, setInvEmail] = useState('');
  const [invEmpType, setInvEmpType] = useState<'employee' | 'intern'>('intern');
  const [invRoleId, setInvRoleId] = useState('');
  const [invDeptId, setInvDeptId] = useState('');
  const [invTeamId, setInvTeamId] = useState('');
  const [invTitle, setInvTitle] = useState('');
  const [lastInviteUrl, setLastInviteUrl] = useState('');

  // Invite person form
  const [pName, setPName] = useState('');
  const [pEmail, setPEmail] = useState('');
  const [pSub, setPSub] = useState('');
  const [pEmpType, setPEmpType] = useState('employee');
  const [pRoleTitle, setPRoleTitle] = useState('');
  const [pDept, setPDept] = useState('');
  const [pTeam, setPTeam] = useState('');
  const [pMgr, setPMgr] = useState('');
  const [pTz, setPTz] = useState('Asia/Kolkata');

  // Edit person in drawer
  const [eName, setEName] = useState('');
  const [eTitle, setETitle] = useState('');
  const [eEmpType, setEEmpType] = useState('employee');
  const [eDept, setEDept] = useState('');
  const [eTeam, setETeam] = useState('');
  const [eMgr, setEMgr] = useState('');
  const [eTz, setETz] = useState('Asia/Kolkata');
  const [assignRoleId, setAssignRoleId] = useState('');
  const [secRevId, setSecRevId] = useState('');
  const [secRevKind, setSecRevKind] = useState('secondary_reviewer');
  const [privNote, setPrivNote] = useState('');
  const [mailTo, setMailTo] = useState<{ name: string; email: string } | null>(null);
  const [confirmAct, setConfirmAct] = useState<{ title: string; message: string; label: string; run: () => Promise<void> } | null>(null);
  const [privNotes, setPrivNotes] = useState<any[]>([]);

  // Dept / Team / Calendar forms
  const [dName, setDName] = useState('');
  const [dMgr, setDMgr] = useState('');
  const [tName, setTName] = useState('');
  const [tDept, setTDept] = useState('');
  const [tMgr, setTMgr] = useState('');
  const [calDay, setCalDay] = useState(new Date().toISOString().slice(0, 10));
  const [calKind, setCalKind] = useState('holiday');
  const [calFrac, setCalFrac] = useState('0');

  const canManageInvites = hasPerm(me, 'org', 'edit', ['org_wide']);

  async function load() {
    if (!me) return;
    setErr('');
    try {
      const [o, rl, cal, inv] = await Promise.all([
        apiFetch('/admin/organization'),
        hasPerm(me, 'roles', 'view', ['org_wide']) ? apiFetch<any[]>('/admin/roles').catch(() => []) : Promise.resolve([]),
        apiFetch<any[]>('/admin/calendar-days').catch(() => []),
        canManageInvites ? apiFetch<OrgInviteItem[]>('/auth/invites').catch(() => []) : Promise.resolve([]),
      ]);
      setOrg(o);
      setRoles(Array.isArray(rl) ? rl : []);
      setCalendarDays(Array.isArray(cal) ? cal : []);
      setInvites(Array.isArray(inv) ? inv : []);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function sendWorkspaceInvite(e: React.FormEvent) {
    e.preventDefault();
    if (!invEmail.trim()) return;
    setBusy(true);
    setErr('');
    setQuotaUpgrade(false);
    setLastInviteUrl('');
    try {
      const res = await apiFetch<any>('/auth/invites', {
        method: 'POST',
        body: {
          email: invEmail.trim(),
          employment_type: invEmpType,
          role_id: invRoleId || null,
          department_id: invDeptId || null,
          team_id: invTeamId || null,
          role_title: invTitle.trim() || null,
        },
      });
      setInvEmail('');
      setInvTitle('');
      if (res?.dev_accept_url) setLastInviteUrl(res.dev_accept_url);
      setNotice(`Invitation sent to ${res?.email || 'teammate'}.`);
      await load();
    } catch (e: any) {
      if (e?.status === 402 || e?.code === 'PLAN_LIMIT_REACHED') setQuotaUpgrade(true);
      setErr(e.message || 'Could not send invitation');
    } finally {
      setBusy(false);
    }
  }

  async function revokeWorkspaceInvite(inviteId: string) {
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/auth/invites/${inviteId}`, { method: 'DELETE' });
      setNotice('Pending invitation revoked.');
      await load();
    } catch (e: any) {
      setErr(e.message || 'Could not revoke invitation');
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (!me) return;
    Promise.resolve(load()).finally(() => setFirstLoad(false));
  }, [me?.user?.user_id]);

  async function openPerson(uid: string) {
    setErr('');
    try {
      const [det, notes] = await Promise.all([
        apiFetch(`/admin/people/${uid}`),
        apiFetch<any[]>(`/daily/manager-notes?subject_user_id=${uid}`).catch(() => []),
      ]);
      setSelectedPerson(det);
      setPrivNotes(Array.isArray(notes) ? notes : []);
      setEName(det.person.name || '');
      setETitle(det.person.role_title || '');
      setEEmpType(det.person.employment_type || 'employee');
      setEDept(det.person.department_id || '');
      setETeam(det.person.team_id || '');
      setEMgr(det.person.manager_id || '');
      setETz(det.person.timezone || 'Asia/Kolkata');
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function invitePerson(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr('');
    try {
      await apiFetch('/admin/people', {
        method: 'POST',
        body: {
          name: pName,
          email: pEmail,
          auth_subject: pSub,
          employment_type: pEmpType,
          role_title: pRoleTitle || null,
          department_id: pDept || null,
          team_id: pTeam || null,
          manager_id: pMgr || null,
          timezone: pTz,
        },
      });
      setPersonModalOpen(false);
      setPName('');
      setPEmail('');
      setPSub('');
      setPRoleTitle('');
      setNotice('Person invited. Activate them when ready to grant sign-in.');
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function savePersonEdit(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedPerson) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/admin/people/${selectedPerson.person.id}`, {
        method: 'PATCH',
        body: {
          name: eName,
          role_title: eTitle || null,
          employment_type: eEmpType,
          department_id: eDept || null,
          team_id: eTeam || null,
          manager_id: eMgr || null,
          timezone: eTz,
        },
      });
      setNotice('Profile updated.');
      await openPerson(selectedPerson.person.id);
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  function changePersonStatus(action: 'activate' | 'deactivate' | 'archive') {
    if (!selectedPerson) return;
    if (action === 'activate') { void doChangeStatus(action); return; }
    setConfirmAct({ title: `${action === 'archive' ? 'Archive' : 'Deactivate'} ${selectedPerson.person.name}?`, message: `Are you sure you want to ${action} this account?`, label: action === 'archive' ? 'Archive' : 'Deactivate', run: () => doChangeStatus(action) });
  }

  async function doChangeStatus(action: 'activate' | 'deactivate' | 'archive') {
    if (!selectedPerson) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/admin/people/${selectedPerson.person.id}/${action}`, { method: 'POST' });
      setNotice(`Account ${action}d.`);
      if (action === 'archive') {
        setSelectedPerson(null);
      } else {
        await openPerson(selectedPerson.person.id);
      }
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function grantRole() {
    if (!selectedPerson || !assignRoleId) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch('/admin/users/roles', {
        method: 'POST',
        body: { user_id: selectedPerson.person.id, role_id: assignRoleId },
      });
      setNotice('Role assigned (effective immediately).');
      await openPerson(selectedPerson.person.id);
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  function revokeRole(assignmentId: string) {
    if (!selectedPerson) return;
    setConfirmAct({ title: 'Revoke role?', message: 'The user loses this role immediately.', label: 'Revoke', run: () => doRevokeRole(assignmentId) });
  }

  async function doRevokeRole(assignmentId: string) {
    if (!selectedPerson) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/admin/users/roles/${assignmentId}`, { method: 'DELETE' });
      setNotice('Role revoked.');
      await openPerson(selectedPerson.person.id);
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function addReviewer() {
    if (!selectedPerson || !secRevId) return;
    setBusy(true);
    try {
      await apiFetch(`/admin/people/${selectedPerson.person.id}/reviewers`, {
        method: 'POST',
        body: { reviewer_id: secRevId, kind: secRevKind },
      });
      await openPerson(selectedPerson.person.id);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function removeReviewer(rid: string, kind: string) {
    if (!selectedPerson) return;
    try {
      await apiFetch(`/admin/people/${selectedPerson.person.id}/reviewers/${rid}/${kind}`, { method: 'DELETE' });
      await openPerson(selectedPerson.person.id);
    } catch (e: any) {
      setErr(e.message || 'Could not remove reviewer.');
    }
  }

  async function addPrivNote(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedPerson || !privNote.trim()) return;
    try {
      await apiFetch('/daily/manager-notes', {
        method: 'POST',
        body: { subject_user_id: selectedPerson.person.id, body: privNote.trim() },
      });
      setPrivNote('');
      await openPerson(selectedPerson.person.id);
    } catch (e: any) {
      setErr(e.message || 'Could not save note.');
    }
  }

  async function createDept(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr('');
    try {
      await apiFetch('/admin/departments', { method: 'POST', body: { name: dName, manager_id: dMgr || null } });
      setDeptModalOpen(false);
      setDName('');
      setNotice('Department created.');
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function createTeam(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr('');
    try {
      await apiFetch('/admin/teams', { method: 'POST', body: { name: tName, department_id: tDept, manager_id: tMgr || null } });
      setTeamModalOpen(false);
      setTName('');
      setNotice('Team created.');
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function saveCalDay(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      await apiFetch('/admin/calendar-days', {
        method: 'POST',
        body: { day: calDay, kind: calKind, expected_fraction: Number(calFrac) },
      });
      setNotice('Calendar day updated.');
      load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function removeCalDay(day: string) {
    try {
      await apiFetch(`/admin/calendar-days/${day}`, { method: 'DELETE' });
      load();
    } catch (e: any) {
      setErr(e.message || 'Could not remove calendar day.');
    }
  }

  const peopleList = (org?.people || []).filter((p: any) => {
    if (deptFilter && p.department_id !== deptFilter) return false;
    if (statusFilter && p.status !== statusFilter) return false;
    if (search.trim()) {
      const q = search.toLowerCase();
      return (p.name || '').toLowerCase().includes(q) || (p.email || '').toLowerCase().includes(q) || (p.role_title || '').toLowerCase().includes(q);
    }
    return true;
  });

  const canCreateOrg = hasPerm(me, 'org', 'create', ['org_wide']);

  if (firstLoad) return <Skeleton rows={5} label="Loading" />;
  return (
    <>
      <div className="tabs">
        <button className={`tab ${tab === 'people' ? 'active' : ''}`} onClick={() => setTab('people')}>People Directory ({org?.people?.length || 0})</button>
        {canManageInvites && (
          <button className={`tab ${tab === 'invites' ? 'active' : ''}`} onClick={() => setTab('invites')}>
            Team Invites ({invites.filter((i) => i.status === 'pending').length})
          </button>
        )}
        <button className={`tab ${tab === 'structure' ? 'active' : ''}`} onClick={() => setTab('structure')}>Departments & Teams</button>
        <button className={`tab ${tab === 'calendar' ? 'active' : ''}`} onClick={() => setTab('calendar')}>Org Work Calendar</button>
      </div>

      {err && (
        <div className="errorbox" role="alert">
          <span>
            {err}{' '}
            {quotaUpgrade && (
              <Link href="/plan-billing" className="more" style={{ marginLeft: 8, textDecoration: 'underline' }}>
                Upgrade Workspace Plan →
              </Link>
            )}
          </span>
          <button onClick={() => { setErr(''); setQuotaUpgrade(false); }}>×</button>
        </div>
      )}
      {notice && <div className="hint"><span>{notice}</span><button className="secondary smallbtn" onClick={() => setNotice('')}>Dismiss</button></div>}
      {lastInviteUrl && (
        <div className="hint">
          <span>Dev Invite Link: <code className="mono">{lastInviteUrl}</code></span>
          <button
            type="button"
            className="secondary smallbtn"
            onClick={() => {
              navigator.clipboard?.writeText(lastInviteUrl).catch(() => {});
              setNotice('Copied accept-invite URL to clipboard.');
            }}
          >
            Copy Link
          </button>
        </div>
      )}

      {tab === 'people' && (
        <section className="panel">
          <div className="panelhead">
            <div><h2>People & Access Profiles</h2><p>Click any person to edit profile, reporting lines, roles, or lifecycle status</p></div>
            <div className="btn-row">
              {canManageInvites && <button type="button" className="secondary smallbtn" onClick={() => setTab('invites')}>Email Invites ({invites.filter((i) => i.status === 'pending').length})</button>}
              {canCreateOrg && <button className="primary" onClick={() => setPersonModalOpen(true)}>+ Add / Create Profile</button>}
            </div>
          </div>
          <div className="toolbar">
            <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search name, email, role title..." />
            <select value={deptFilter} onChange={(e) => setDeptFilter(e.target.value)}>
              <option value="">All departments</option>
              {(org?.departments || []).map((d: any) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </select>
            <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              <option value="">All statuses</option>
              <option value="active">Active</option>
              <option value="invited">Invited</option>
              <option value="deactivated">Deactivated</option>
            </select>
          </div>
          <div className="tablewrap">
            <table>
              <thead><tr><th>Name</th><th>Role Title / Type</th><th>Department / Team</th><th>Manager</th><th>Access Roles</th><th>Status</th><th></th></tr></thead>
              <tbody>
                {peopleList.map((p: any) => (
                  <tr key={p.id} className="clickrow" onClick={() => openPerson(p.id)}>
                    <td><strong>{p.name}</strong><div><small style={{ color: 'var(--muted)' }}>{p.email}</small></div></td>
                    <td>{p.role_title || '—'}<div><small style={{ color: 'var(--muted)' }}>{p.employment_type}</small></div></td>
                    <td>{p.department_name || '—'} / {p.team_name || '—'}</td>
                    <td>{p.manager_name || '—'}</td>
                    <td>{(p.roles || []).map((r: any) => r.name).join(', ') || <span className="pill warn">None</span>}</td>
                    <td><span className={`pill ${p.status === 'active' ? '' : p.status === 'invited' ? 'info' : 'bad'}`}>{statusLabel(p.status)}</span></td>
                    <td><button type="button" className="secondary smallbtn" onClick={(e) => { e.stopPropagation(); setMailTo({ name: p.name, email: p.email }); }}>Inform via Mail</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {tab === 'invites' && canManageInvites && (
        <div className="grid-2">
          <section className="panel">
            <div className="panelhead">
              <div>
                <h2>Send Email Workspace Invite</h2>
                <p>Invite developers or interns with pre-assigned role, department, and employment type. Seat limits are checked against your plan.</p>
              </div>
              <Link href="/plan-billing" className="more">View Seat Quota →</Link>
            </div>
            <form className="formgrid" onSubmit={sendWorkspaceInvite}>
              <label className="full">Work Email
                <input type="email" value={invEmail} onChange={(e) => setInvEmail(e.target.value)} placeholder="intern@company.com" required />
              </label>
              <label>Employment Type
                <select value={invEmpType} onChange={(e) => setInvEmpType(e.target.value as 'employee' | 'intern')}>
                  <option value="intern">Intern</option>
                  <option value="employee">Employee / Developer</option>
                </select>
              </label>
              <label>Role Title
                <input value={invTitle} onChange={(e) => setInvTitle(e.target.value)} placeholder="e.g. Frontend Intern" />
              </label>
              <label>RBAC Role
                <select value={invRoleId} onChange={(e) => setInvRoleId(e.target.value)}>
                  <option value="">Default Employee / Intern Role</option>
                  {roles.filter((r) => r.status === 'active' && !r.is_super_admin).map((r) => (
                    <option key={r.id} value={r.id}>{r.name}</option>
                  ))}
                </select>
              </label>
              <label>Department
                <select value={invDeptId} onChange={(e) => { setInvDeptId(e.target.value); setInvTeamId(''); }}>
                  <option value="">None</option>
                  {(org?.departments || []).map((d: any) => <option key={d.id} value={d.id}>{d.name}</option>)}
                </select>
              </label>
              <label className="full">Team
                <select value={invTeamId} onChange={(e) => setInvTeamId(e.target.value)}>
                  <option value="">None</option>
                  {(org?.teams || []).filter((t: any) => !invDeptId || t.department_id === invDeptId).map((t: any) => (
                    <option key={t.id} value={t.id}>{t.name}</option>
                  ))}
                </select>
              </label>
              <div className="full">
                <button type="submit" className="primary" disabled={busy || !invEmail.trim()}>
                  {busy ? 'Sending Invite…' : 'Send Workspace Invitation'}
                </button>
              </div>
            </form>
          </section>

          <section className="panel">
            <div className="panelhead">
              <div>
                <h2>Pending &amp; Sent Invitations</h2>
                <p>Revoke unused pending invites to free up workspace seats.</p>
              </div>
            </div>
            {invites.length === 0 ? (
              <div className="empty"><b>No invitations sent yet.</b><small>Use the form on the left to invite interns or team members.</small></div>
            ) : (
              <div className="tablewrap">
                <table>
                  <thead>
                    <tr>
                      <th>Email &amp; Role</th>
                      <th>Dept / Team</th>
                      <th>Status</th>
                      <th>Expires</th>
                      <th>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {invites.map((inv) => (
                      <tr key={inv.id}>
                        <td>
                          <strong>{inv.email}</strong>
                          <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>
                            <span className="role-chip-sm">{inv.employment_type}</span>{' '}
                            {inv.role_title || inv.role_name || 'Member'}
                          </div>
                        </td>
                        <td style={{ fontSize: 12 }}>
                          {inv.department_name || '—'}{inv.team_name ? ` / ${inv.team_name}` : ''}
                        </td>
                        <td>
                          <span className={`pill ${inv.status === 'accepted' ? '' : inv.status === 'pending' ? 'info' : inv.status === 'revoked' ? 'bad' : 'warn'}`}>
                            {statusLabel(inv.status)}
                          </span>
                        </td>
                        <td style={{ fontSize: 11.5, color: 'var(--muted)' }}>{fmtDateTime(inv.expires_at, me?.user?.timezone)}</td>
                        <td>
                          {inv.status === 'pending' ? (
                            <button type="button" className="danger smallbtn" disabled={busy} onClick={() => revokeWorkspaceInvite(inv.id)}>
                              Revoke
                            </button>
                          ) : (
                            <span style={{ fontSize: 11.5, color: 'var(--muted)' }}>—</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      {tab === 'structure' && (
        <div className="grid-2">
          <section className="panel">
            <div className="panelhead">
              <div><h2>Departments</h2></div>
              {canCreateOrg && <button className="primary smallbtn" onClick={() => setDeptModalOpen(true)}>+ New Department</button>}
            </div>
            <div className="tablewrap">
              <table>
                <thead><tr><th>Name</th><th>Manager</th><th>Status</th></tr></thead>
                <tbody>
                  {(org?.departments || []).map((d: any) => (
                    <tr key={d.id}><td><strong>{d.name}</strong></td><td>{d.manager_name || '—'}</td><td><span className="pill">{d.status}</span></td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <section className="panel">
            <div className="panelhead">
              <div><h2>Teams</h2></div>
              {canCreateOrg && <button className="primary smallbtn" onClick={() => setTeamModalOpen(true)}>+ New Team</button>}
            </div>
            <div className="tablewrap">
              <table>
                <thead><tr><th>Team</th><th>Department</th><th>Manager</th><th>Status</th></tr></thead>
                <tbody>
                  {(org?.teams || []).map((t: any) => (
                    <tr key={t.id}><td><strong>{t.name}</strong></td><td>{t.department_name}</td><td>{t.manager_name || '—'}</td><td><span className="pill">{t.status}</span></td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}

      {tab === 'calendar' && (
        <div className="grid-2">
          <section className="panel">
            <div className="panelhead"><div><h2>Set Holiday / Calendar Override</h2><p>Affects scheduled workday checks and expected net hours</p></div></div>
            <form className="formgrid" onSubmit={saveCalDay}>
              <label>Date<input type="date" value={calDay} onChange={(e) => setCalDay(e.target.value)} required /></label>
              <label>Kind
                <select value={calKind} onChange={(e) => { setCalKind(e.target.value); if (e.target.value === 'half_day') setCalFrac('0.5'); else if (e.target.value === 'working_override') setCalFrac('1'); else setCalFrac('0'); }}>
                  <option value="holiday">Holiday</option>
                  <option value="weekly_off">Weekly off</option>
                  <option value="half_day">Half day</option>
                  <option value="working_override">Working override</option>
                </select>
              </label>
              <label>Expected fraction (0–1)<input type="number" step="0.25" min="0" max="1" value={calFrac} onChange={(e) => setCalFrac(e.target.value)} /></label>
              <button className="primary" disabled={busy}>Save Calendar Day</button>
            </form>
          </section>
          <section className="panel">
            <div className="panelhead"><div><h2>Configured Calendar Days</h2></div></div>
            {calendarDays.length === 0 ? (
              <div className="empty"><b>No custom holidays or overrides configured.</b></div>
            ) : (
              <div className="tablewrap">
                <table>
                  <thead><tr><th>Day</th><th>Kind</th><th>Fraction</th><th></th></tr></thead>
                  <tbody>
                    {calendarDays.map((c) => (
                      <tr key={c.day}>
                        <td>{c.day}</td>
                        <td><span className="pill">{statusLabel(c.kind)}</span></td>
                        <td>{c.expected_fraction}</td>
                        <td>{hasPerm(me, 'org', 'edit', ['org_wide']) && <button className="secondary smallbtn" onClick={() => removeCalDay(c.day)}>Remove</button>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      {selectedPerson && (
        <div className="modalback" onClick={() => setSelectedPerson(null)}>
          <section className="panel modal wide" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
            <div className="panelhead">
              <div>
                <h2>{selectedPerson.person.name}</h2>
                <p>{selectedPerson.person.email} · {statusLabel(selectedPerson.person.status)} · {selectedPerson.person.employment_type}</p>
              </div>
              <div className="btn-row">
                {selectedPerson.person.status !== 'active' && (
                  <button className="primary smallbtn" disabled={busy} onClick={() => changePersonStatus('activate')}>Activate</button>
                )}
                {selectedPerson.person.status === 'active' && (
                  <button className="danger smallbtn" disabled={busy} onClick={() => changePersonStatus('deactivate')}>Deactivate</button>
                )}
                {selectedPerson.person.status === 'deactivated' && (
                  <button className="danger smallbtn" disabled={busy} onClick={() => changePersonStatus('archive')}>Archive</button>
                )}
                <button className="secondary smallbtn" onClick={() => setMailTo({ name: selectedPerson.person.name, email: selectedPerson.person.email })}>Inform via Mail</button>
                <button className="secondary smallbtn" onClick={() => setSelectedPerson(null)}>Close</button>
              </div>
            </div>

            <div className="grid-2">
              <form onSubmit={savePersonEdit} className="formgrid">
                <label>Full name<input value={eName} onChange={(e) => setEName(e.target.value)} required /></label>
                <label>Role title<input value={eTitle} onChange={(e) => setETitle(e.target.value)} /></label>
                <label>Employment type (profile only)
                  <select value={eEmpType} onChange={(e) => setEEmpType(e.target.value)}>
                    <option value="employee">Employee</option>
                    <option value="intern">Intern</option>
                    <option value="contractor">Contractor</option>
                    <option value="consultant">Consultant</option>
                  </select>
                </label>
                <label>Timezone<input value={eTz} onChange={(e) => setETz(e.target.value)} /></label>
                <label>Department
                  <select value={eDept} onChange={(e) => setEDept(e.target.value)}>
                    <option value="">None</option>
                    {(org?.departments || []).map((d: any) => <option key={d.id} value={d.id}>{d.name}</option>)}
                  </select>
                </label>
                <label>Team
                  <select value={eTeam} onChange={(e) => setETeam(e.target.value)}>
                    <option value="">None</option>
                    {(org?.teams || []).filter((t: any) => !eDept || t.department_id === eDept).map((t: any) => <option key={t.id} value={t.id}>{t.name}</option>)}
                  </select>
                </label>
                <label className="full">Primary manager
                  <select value={eMgr} onChange={(e) => setEMgr(e.target.value)}>
                    <option value="">None</option>
                    {(org?.people || []).filter((p: any) => p.id !== selectedPerson.person.id && p.status === 'active').map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}
                  </select>
                </label>
                <button className="primary smallbtn" disabled={busy}>Save Profile</button>
              </form>

              <div style={{ display: 'grid', gap: 12, alignContent: 'start' }}>
                <div className="card-sub">
                  <strong>RBAC Access Roles</strong>
                  <div style={{ display: 'grid', gap: 6, marginTop: 8 }}>
                    {selectedPerson.roles.map((r: any) => (
                      <div key={r.assignment_id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <span>{r.name} (v{r.version})</span>
                        <button className="secondary smallbtn" disabled={busy} onClick={() => revokeRole(r.assignment_id)}>Revoke</button>
                      </div>
                    ))}
                  </div>
                  {roles.length > 0 && (
                    <div className="connectrow" style={{ marginTop: 8 }}>
                      <select value={assignRoleId} onChange={(e) => setAssignRoleId(e.target.value)}>
                        <option value="">Assign role...</option>
                        {roles.filter((r) => r.status === 'active').map((r) => <option key={r.id} value={r.id}>{r.name} (v{r.version})</option>)}
                      </select>
                      <button className="primary smallbtn" disabled={busy || !assignRoleId} onClick={grantRole}>Assign</button>
                    </div>
                  )}
                </div>

                <div className="card-sub">
                  <strong>Secondary Reviewers / Project Leads</strong>
                  <div style={{ display: 'grid', gap: 6, marginTop: 6 }}>
                    {selectedPerson.reviewers.map((rv: any) => (
                      <div key={`${rv.reviewer_id}-${rv.kind}`} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <span>{rv.reviewer_name} ({statusLabel(rv.kind)})</span>
                        <button className="secondary smallbtn" onClick={() => removeReviewer(rv.reviewer_id, rv.kind)}>Remove</button>
                      </div>
                    ))}
                  </div>
                  <div className="connectrow" style={{ marginTop: 8 }}>
                    <select value={secRevId} onChange={(e) => setSecRevId(e.target.value)}>
                      <option value="">Select reviewer...</option>
                      {(org?.people || []).filter((p: any) => p.id !== selectedPerson.person.id && p.status === 'active').map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}
                    </select>
                    <select value={secRevKind} onChange={(e) => setSecRevKind(e.target.value)}>
                      <option value="secondary_reviewer">Secondary reviewer</option>
                      <option value="project_lead">Project lead</option>
                    </select>
                    <button className="secondary smallbtn" disabled={busy || !secRevId} onClick={addReviewer}>Add</button>
                  </div>
                </div>

                <div className="card-sub">
                  <strong>Private Manager Notes (Hidden from Employee)</strong>
                  <form onSubmit={addPrivNote} className="connectrow" style={{ marginTop: 8 }}>
                    <input value={privNote} onChange={(e) => setPrivNote(e.target.value)} placeholder="Private coaching / context note..." />
                    <button className="secondary smallbtn">Save</button>
                  </form>
                  {privNotes.map((n) => (
                    <div key={n.id} style={{ fontSize: 12, marginTop: 6, borderTop: '1px solid var(--line)', paddingTop: 4 }}>
                      <strong>{n.author_name}:</strong> {n.body}
                    </div>
                  ))}
                </div>
              </div>
            </div>
            <Employee360 userId={selectedPerson.person.id} me={me} people={org?.people || []} />
          </section>
        </div>
      )}

      {mailTo && <InformMailModal name={mailTo.name} email={mailTo.email} onClose={() => setMailTo(null)} />}
      {confirmAct && (
        <ConfirmDialog title={confirmAct.title} message={confirmAct.message} confirmLabel={confirmAct.label} danger
          onCancel={() => setConfirmAct(null)} onConfirm={async () => { const run = confirmAct.run; setConfirmAct(null); await run(); }} />
      )}

      {personModalOpen && (
        <div className="modalback" onClick={() => setPersonModalOpen(false)}>
          <section className="panel modal" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
            <div className="panelhead"><h2>Invite Person</h2><button className="secondary smallbtn" onClick={() => setPersonModalOpen(false)}>Close</button></div>
            <form className="formgrid" onSubmit={invitePerson}>
              <label>Full name<input value={pName} onChange={(e) => setPName(e.target.value)} required /></label>
              <label>Work email<input type="email" value={pEmail} onChange={(e) => setPEmail(e.target.value)} required /></label>
              <label>Identity subject (`sub`)<input value={pSub} onChange={(e) => setPSub(e.target.value)} required placeholder="e.g. qevn-user-sara" /></label>
              <label>Employment type
                <select value={pEmpType} onChange={(e) => setPEmpType(e.target.value)}>
                  <option value="employee">Employee</option>
                  <option value="intern">Intern</option>
                  <option value="contractor">Contractor</option>
                  <option value="consultant">Consultant</option>
                </select>
              </label>
              <label>Role title<input value={pRoleTitle} onChange={(e) => setPRoleTitle(e.target.value)} /></label>
              <label>Timezone<input value={pTz} onChange={(e) => setPTz(e.target.value)} /></label>
              <label>Department
                <select value={pDept} onChange={(e) => setPDept(e.target.value)}>
                  <option value="">None</option>
                  {(org?.departments || []).map((d: any) => <option key={d.id} value={d.id}>{d.name}</option>)}
                </select>
              </label>
              <label>Team
                <select value={pTeam} onChange={(e) => setPTeam(e.target.value)}>
                  <option value="">None</option>
                  {(org?.teams || []).filter((t: any) => !pDept || t.department_id === pDept).map((t: any) => <option key={t.id} value={t.id}>{t.name}</option>)}
                </select>
              </label>
              <label className="full">Manager
                <select value={pMgr} onChange={(e) => setPMgr(e.target.value)}>
                  <option value="">None</option>
                  {(org?.people || []).filter((p: any) => p.status === 'active').map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
              </label>
              <button className="primary" disabled={busy}>Create Invited Profile</button>
            </form>
          </section>
        </div>
      )}

      {deptModalOpen && (
        <div className="modalback" onClick={() => setDeptModalOpen(false)}>
          <section className="panel modal" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
            <div className="panelhead"><h2>Create Department</h2><button className="secondary smallbtn" onClick={() => setDeptModalOpen(false)}>Close</button></div>
            <form className="formgrid" onSubmit={createDept}>
              <label>Name<input value={dName} onChange={(e) => setDName(e.target.value)} required /></label>
              <label>Manager
                <select value={dMgr} onChange={(e) => setDMgr(e.target.value)}>
                  <option value="">None</option>
                  {(org?.people || []).filter((p: any) => p.status === 'active').map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
              </label>
              <button className="primary" disabled={busy}>Create Department</button>
            </form>
          </section>
        </div>
      )}

      {teamModalOpen && (
        <div className="modalback" onClick={() => setTeamModalOpen(false)}>
          <section className="panel modal" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
            <div className="panelhead"><h2>Create Team</h2><button className="secondary smallbtn" onClick={() => setTeamModalOpen(false)}>Close</button></div>
            <form className="formgrid" onSubmit={createTeam}>
              <label>Team name<input value={tName} onChange={(e) => setTName(e.target.value)} required /></label>
              <label>Department
                <select value={tDept} onChange={(e) => setTDept(e.target.value)} required>
                  <option value="">Select department...</option>
                  {(org?.departments || []).map((d: any) => <option key={d.id} value={d.id}>{d.name}</option>)}
                </select>
              </label>
              <label className="full">Team lead / manager
                <select value={tMgr} onChange={(e) => setTMgr(e.target.value)}>
                  <option value="">None</option>
                  {(org?.people || []).filter((p: any) => p.status === 'active').map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
              </label>
              <button className="primary" disabled={busy}>Create Team</button>
            </form>
          </section>
        </div>
      )}
    </>
  );
}
