'use client';
import { useEffect, useMemo, useState } from 'react';
import { apiFetch } from '../lib/api';
import type { AssigneeOption } from '../lib/types';

type Props = {
  mode: 'single' | 'bulk';
  people?: Array<{ id: string; name: string; email?: string; employment_type?: string; role_title?: string | null; roles?: string[] }>;
  teams?: Array<{ id: string; name: string }>;
  cycles?: Array<{ id: string; name: string; status: string }>;
  defaultOwnerId?: string;
  onClose: () => void;
  onCreated: (res?: { notifiedCount?: number; message?: string; taskId?: string }) => void;
};

export default function TaskCreateModal({ mode, people: propPeople = [], teams: propTeams = [], cycles: propCycles = [], defaultOwnerId, onClose, onCreated }: Props) {
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [ownerId, setOwnerId] = useState(defaultOwnerId || '');
  const [contributorIds, setContributorIds] = useState<string[]>([]);
  const [teamId, setTeamId] = useState('');
  const [reviewerId, setReviewerId] = useState('');
  const [cycleId, setCycleId] = useState('');
  const [priority, setPriority] = useState('medium');
  const [category, setCategory] = useState('');
  const [dueAt, setDueAt] = useState('');
  const [noDeadlineReason, setNoDeadlineReason] = useState('');
  const [acceptanceText, setAcceptanceText] = useState('Deliverable meets acceptance criteria');
  const [evidenceRequired, setEvidenceRequired] = useState(false);
  const [ratingRequired, setRatingRequired] = useState(false);
  const [asDraft, setAsDraft] = useState(false);
  const [bulkUserIds, setBulkUserIds] = useState<string[]>([]);
  const [roleFilter, setRoleFilter] = useState<'all' | 'intern' | 'employee'>('all');
  const [preview, setPreview] = useState<{ count: number; people: Array<{ id: string; name: string; email: string }> } | null>(null);

  const [peopleList, setPeopleList] = useState<AssigneeOption[]>([]);
  const [teamsList, setTeamsList] = useState<Array<{ id: string; name: string }>>(propTeams);
  const [cyclesList, setCyclesList] = useState<Array<{ id: string; name: string; status: string }>>(propCycles);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');

  useEffect(() => {
    let active = true;
    apiFetch<{ people: AssigneeOption[]; teams: Array<{ id: string; name: string }>; cycles: Array<{ id: string; name: string; status: string }> }>('/tasks/assignees')
      .then((res) => {
        if (!active || !res) return;
        if (Array.isArray(res.people) && res.people.length > 0) setPeopleList(res.people);
        if (Array.isArray(res.teams)) setTeamsList(res.teams);
        if (Array.isArray(res.cycles)) setCyclesList(res.cycles);
      })
      .catch(() => {
        if (!active) return;
        setPeopleList(
          propPeople.map((p) => ({
            id: p.id,
            name: p.name,
            email: p.email || '',
            employment_type: p.employment_type || 'employee',
            role_title: p.role_title || null,
            team_id: null,
            team_name: null,
            department_name: null,
            avatar_url: null,
            roles: p.roles || [],
            assignable: true,
          })),
        );
      });
    return () => {
      active = false;
    };
  }, []);

  const allPeople = peopleList.length > 0 ? peopleList : propPeople.map((p) => ({
    id: p.id,
    name: p.name,
    email: p.email || '',
    employment_type: p.employment_type || 'employee',
    role_title: p.role_title || null,
    team_id: null,
    team_name: null,
    department_name: null,
    avatar_url: null,
    roles: p.roles || [],
    assignable: true,
  }));

  const filteredPeople = useMemo(() => {
    if (roleFilter === 'intern') return allPeople.filter((p) => p.employment_type === 'intern');
    if (roleFilter === 'employee') return allPeople.filter((p) => p.employment_type !== 'intern');
    return allPeople;
  }, [allPeople, roleFilter]);

  const items = acceptanceText.split('\n').map((x) => x.trim()).filter(Boolean);

  function personLabel(u: AssigneeOption): string {
    const tag = u.employment_type === 'intern' ? 'Intern' : u.role_title || u.employment_type || 'Member';
    return `${u.name} · ${tag}${u.team_name ? ` (${u.team_name})` : ''}`;
  }

  async function runPreview() {
    setBusy(true);
    setErr('');
    try {
      const res = await apiFetch('/tasks/bulk-assign/preview', {
        method: 'POST',
        body: {
          title: title || 'Preview',
          description: description || 'Preview',
          user_ids: bulkUserIds,
          team_id: teamId || null,
          due_at: dueAt ? new Date(dueAt).toISOString() : null,
          no_deadline_reason: dueAt ? null : noDeadlineReason || null,
          reviewer_id: reviewerId || null,
          cycle_id: cycleId || null,
          priority,
          acceptance_items: items,
        },
      });
      setPreview(res);
      return res;
    } catch (e: any) {
      setErr(e.message);
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setErr('');
    if (!dueAt && !noDeadlineReason.trim()) {
      setErr('Please provide either a due date/time or a no-deadline reason.');
      return;
    }
    if (mode === 'single' && !asDraft && !ownerId && !teamId) {
      setErr('Select a Primary Owner or Team Queue before assigning.');
      return;
    }
    if (mode === 'bulk' && bulkUserIds.length === 0 && !teamId) {
      setErr('Select one or more recipients (or a team queue) to bulk assign.');
      return;
    }
    setBusy(true);
    try {
      if (mode === 'bulk') {
        const res = await apiFetch('/tasks/bulk-assign', {
          method: 'POST',
          body: {
            title,
            description,
            user_ids: bulkUserIds,
            team_id: teamId || null,
            due_at: dueAt ? new Date(dueAt).toISOString() : null,
            no_deadline_reason: dueAt ? null : noDeadlineReason.trim() || null,
            reviewer_id: reviewerId || null,
            cycle_id: cycleId || null,
            priority,
            category: category || null,
            evidence_rule: { required: evidenceRequired },
            acceptance_items: items,
          },
        });
        onCreated({
          notifiedCount: res?.notified_count || res?.created || 0,
          message: `Task "${title}" assigned and notified ${res?.notified_count || res?.created || 0} team member(s).`,
        });
      } else {
        const res = await apiFetch('/tasks', {
          method: 'POST',
          body: {
            title,
            description,
            owner_id: ownerId || null,
            contributor_ids: contributorIds.filter((id) => id !== ownerId),
            team_id: teamId || null,
            reviewer_id: reviewerId || null,
            cycle_id: cycleId || null,
            due_at: dueAt ? new Date(dueAt).toISOString() : null,
            no_deadline_reason: dueAt ? null : noDeadlineReason.trim() || null,
            priority,
            category: category || null,
            evidence_rule: { required: evidenceRequired },
            acceptance_items: items,
            as_draft: asDraft,
            rating_required: ratingRequired,
          },
        });
        onCreated({
          taskId: res?.id,
          notifiedCount: res?.notified_count || 0,
          message: asDraft
            ? `Draft "${title}" saved.`
            : `Task "${title}" created & assigned${res?.notified_count ? ` (${res.notified_count} notified)` : ''}.`,
        });
      }
      onClose();
    } catch (e: any) {
      setErr(e.message || 'Could not create task');
    } finally {
      setBusy(false);
    }
  }

  function toggleBulkUser(id: string) {
    setBulkUserIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
    setPreview(null);
  }

  function toggleContributor(id: string) {
    setContributorIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }

  return (
    <div className="modalback" onClick={onClose}>
      <section className="panel modal" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
        <div className="panelhead">
          <div>
            <h2>{mode === 'bulk' ? 'Bulk Assign Tasks to Team / Interns & Devs' : 'Create & Assign Task'}</h2>
            <p>Assignees, contributors, and reviewers are automatically notified in real time when published.</p>
          </div>
          <button type="button" className="secondary smallbtn" onClick={onClose}>Close</button>
        </div>

        {err && <div className="errorbox" role="alert"><span>{err}</span><button type="button" onClick={() => setErr('')}>×</button></div>}

        <form className="formgrid" onSubmit={handleSubmit}>
          <label className="full">Title
            <input value={title} onChange={(e) => setTitle(e.target.value)} required maxLength={240} placeholder="Clear action statement..." />
          </label>
          <label className="full">Description & Expected Output
            <textarea value={description} onChange={(e) => setDescription(e.target.value)} required placeholder="Context, deliverables, and definition of done..." />
          </label>

          {/* Filter by Interns vs Developers */}
          <div className="full" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 12, fontWeight: 600 }}>Filter assignees by role:</span>
            <div className="btn-row">
              <button type="button" className={roleFilter === 'all' ? 'primary smallbtn' : 'secondary smallbtn'} onClick={() => setRoleFilter('all')}>
                All ({allPeople.length})
              </button>
              <button type="button" className={roleFilter === 'intern' ? 'primary smallbtn' : 'secondary smallbtn'} onClick={() => setRoleFilter('intern')}>
                Interns ({allPeople.filter((p) => p.employment_type === 'intern').length})
              </button>
              <button type="button" className={roleFilter === 'employee' ? 'primary smallbtn' : 'secondary smallbtn'} onClick={() => setRoleFilter('employee')}>
                Devs & Staff ({allPeople.filter((p) => p.employment_type !== 'intern').length})
              </button>
            </div>
          </div>

          {mode === 'single' ? (
            <>
              <label>Primary owner (notified immediately)
                <select value={ownerId} onChange={(e) => setOwnerId(e.target.value)}>
                  <option value="">Select person (or use team queue)...</option>
                  {filteredPeople.map((u) => (
                    <option key={u.id} value={u.id}>{personLabel(u)}</option>
                  ))}
                </select>
              </label>
              <div className="field">
                <span>Additional contributors (optional — also notified)</span>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, maxHeight: 84, overflow: 'auto', padding: 6, border: '1px solid var(--line)', borderRadius: 8 }}>
                  {filteredPeople.filter((u) => u.id !== ownerId).map((u) => (
                    <label key={u.id} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 11.5 }}>
                      <input type="checkbox" checked={contributorIds.includes(u.id)} onChange={() => toggleContributor(u.id)} />
                      <span>{u.name}</span>
                      <span className="role-chip-sm">{u.employment_type}</span>
                    </label>
                  ))}
                </div>
              </div>
            </>
          ) : (
            <div className="field full">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <span>Select recipients (or pick a team queue below)</span>
                <button
                  type="button"
                  className="ghost smallbtn"
                  onClick={() => {
                    const ids = filteredPeople.map((u) => u.id);
                    setBulkUserIds(ids);
                    setPreview(null);
                  }}
                >
                  Select all shown ({filteredPeople.length})
                </button>
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, maxHeight: 120, overflow: 'auto', padding: 8, border: '1px solid var(--line)', borderRadius: 8 }}>
                {filteredPeople.map((u) => (
                  <label key={u.id} style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12 }}>
                    <input type="checkbox" checked={bulkUserIds.includes(u.id)} onChange={() => toggleBulkUser(u.id)} />
                    <span>{u.name}</span>
                    <span className="role-chip-sm">{u.employment_type}</span>
                  </label>
                ))}
              </div>
            </div>
          )}

          <label>Team queue
            <select value={teamId} onChange={(e) => { setTeamId(e.target.value); setPreview(null); }}>
              <option value="">None</option>
              {teamsList.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </select>
          </label>
          <label>Reviewer
            <select value={reviewerId} onChange={(e) => setReviewerId(e.target.value)}>
              <option value="">Auto / Manager</option>
              {allPeople.filter((u) => u.id !== ownerId).map((u) => (
                <option key={u.id} value={u.id}>{personLabel(u)}</option>
              ))}
            </select>
          </label>
          <label>Goal cycle (optional)
            <select value={cycleId} onChange={(e) => setCycleId(e.target.value)}>
              <option value="">None</option>
              {cyclesList.map((c) => <option key={c.id} value={c.id}>{c.name} ({c.status})</option>)}
            </select>
          </label>
          <label>Priority
            <select value={priority} onChange={(e) => setPriority(e.target.value)}>
              <option value="low">Low</option>
              <option value="medium">Medium</option>
              <option value="high">High</option>
              <option value="urgent">Urgent</option>
            </select>
          </label>
          <label>Category / Project Tag
            <input value={category} onChange={(e) => setCategory(e.target.value)} placeholder="e.g. research, engineering" />
          </label>
          <label>Due date & time
            <input type="datetime-local" value={dueAt} onChange={(e) => setDueAt(e.target.value)} />
          </label>
          <label>No-deadline reason (required if no due date)
            <input value={noDeadlineReason} onChange={(e) => setNoDeadlineReason(e.target.value)} placeholder="Ongoing operational task..." />
          </label>

          <label className="full">Acceptance criteria (one per line)
            <textarea value={acceptanceText} onChange={(e) => setAcceptanceText(e.target.value)} required />
          </label>

          <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <input type="checkbox" checked={evidenceRequired} onChange={(e) => setEvidenceRequired(e.target.checked)} />
            Require evidence before submission
          </label>
          {mode === 'single' && (
            <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <input type="checkbox" checked={ratingRequired} onChange={(e) => setRatingRequired(e.target.checked)} />
              Require 1–5 quality rating on accept
            </label>
          )}
          {mode === 'single' && (
            <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <input type="checkbox" checked={asDraft} onChange={(e) => setAsDraft(e.target.checked)} />
              Save as Draft (do not notify yet)
            </label>
          )}

          {mode === 'bulk' && preview && (
            <div className="card-sub full">
              <strong>Confirmation Preview:</strong> {preview.count} people will receive & be notified about this task:
              <div style={{ marginTop: 4, color: 'var(--muted)' }}>
                {preview.people.map((p) => p.name).join(', ') || 'None'}
              </div>
            </div>
          )}

          <div className="btn-row full" style={{ justifyContent: 'flex-end' }}>
            <button type="button" className="secondary" onClick={onClose} disabled={busy}>
              Cancel
            </button>
            {mode === 'bulk' && (
              <button type="button" className="secondary" disabled={busy} onClick={runPreview}>
                Preview Recipients
              </button>
            )}
            <button className="primary" disabled={busy}>
              {busy ? 'Assigning…' : mode === 'bulk' ? 'Confirm Bulk Assign & Notify' : asDraft ? 'Save Draft' : 'Create, Assign & Notify'}
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
