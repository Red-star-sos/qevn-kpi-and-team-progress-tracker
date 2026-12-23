'use client';
import { useEffect, useState } from 'react';
import { apiFetch, fmtDateTime, hasPerm, statusLabel } from '../lib/api';
import type { MeResponse } from '../lib/types';
import ConfirmDialog from './ConfirmDialog';

type Props = {
  taskId: string;
  me: MeResponse | null;
  people: Array<{ id: string; name: string; email?: string }>;
  onClose: () => void;
  onUpdated: () => void;
};

export default function TaskDetailModal({ taskId, me, people, onClose, onUpdated }: Props) {
  const [ask, setAsk] = useState<null | { title: string; message?: string; confirmLabel?: string; danger?: boolean; reasonLabel?: string; reasonRequired?: boolean; run: (reason: string) => void | Promise<void> }>(null);
  const [detail, setDetail] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [tab, setTab] = useState<'overview' | 'evidence' | 'history' | 'edit'>('overview');

  // Interactive action state
  const [comment, setComment] = useState('');
  const [newCheckItem, setNewCheckItem] = useState('');
  const [actionPrompt, setActionPrompt] = useState<'block' | 'cancel' | 'request_changes' | 'accept' | 'reassign' | 'escalate' | null>(null);
  const [actionText, setActionText] = useState('');
  const [blockerOwnerId, setBlockerOwnerId] = useState('');
  const [rating, setRating] = useState<number>(4);
  const [reassignOwnerId, setReassignOwnerId] = useState('');
  const [reassignDueAt, setReassignDueAt] = useState('');
  const [escCategory, setEscCategory] = useState('dependency');

  // Evidence state
  const [evKind, setEvKind] = useState<'note' | 'link' | 'metric' | 'file'>('note');
  const [evNote, setEvNote] = useState('');
  const [evUrl, setEvUrl] = useState('');
  const [evMetricName, setEvMetricName] = useState('');
  const [evMetricVal, setEvMetricVal] = useState('');
  const [evFile, setEvFile] = useState<File | null>(null);

  // Edit state
  const [editTitle, setEditTitle] = useState('');
  const [editDesc, setEditDesc] = useState('');
  const [editPriority, setEditPriority] = useState('medium');
  const [editDue, setEditDue] = useState('');
  const [editNoDeadline, setEditNoDeadline] = useState('');

  async function load() {
    setLoading(true);
    setErr('');
    try {
      const d = await apiFetch(`/tasks/${taskId}`);
      setDetail(d);
      setEditTitle(d.task.title || '');
      setEditDesc(d.task.description || '');
      setEditPriority(d.task.priority || 'medium');
      setEditDue(d.task.due_at ? d.task.due_at.slice(0, 16) : '');
      setEditNoDeadline(d.task.no_deadline_reason || '');
      setReassignOwnerId(d.task.primary_owner_id || '');
    } catch (e: any) {
      setErr(e.message || 'Could not load task');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
  }, [taskId]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') onClose();
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const task = detail?.task;
  const tz = me?.user?.timezone;

  async function runAction(action: string, extra: Record<string, any> = {}) {
    if (!task) return;
    setBusy(true);
    setErr('');
    setMsg('');
    try {
      await apiFetch(`/tasks/${task.id}/actions`, {
        method: 'POST',
        body: { action, row_version: task.row_version, ...extra },
      });
      setActionPrompt(null);
      setActionText('');
      setMsg(`Action "${action.replaceAll('_', ' ')}" applied.`);
      await load();
      onUpdated();
    } catch (e: any) {
      setErr(e.message || 'Action failed');
    } finally {
      setBusy(false);
    }
  }

  async function toggleChecklist(itemId: string, isMet: boolean) {
    if (!task) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/tasks/${task.id}/acceptance/${itemId}`, {
        method: 'PATCH',
        body: { is_met: !isMet },
      });
      await load();
      onUpdated();
    } catch (e: any) {
      setErr(e.message || 'Could not update checklist item');
    } finally {
      setBusy(false);
    }
  }

  async function addChecklistItem(e: React.FormEvent) {
    e.preventDefault();
    if (!newCheckItem.trim() || !task) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/tasks/${task.id}/acceptance`, {
        method: 'POST',
        body: { text: newCheckItem.trim() },
      });
      setNewCheckItem('');
      await load();
      onUpdated();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function postComment(e: React.FormEvent) {
    e.preventDefault();
    if (!comment.trim() || !task) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/tasks/${task.id}/comments`, {
        method: 'POST',
        body: { body: comment.trim() },
      });
      setComment('');
      await load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function submitEvidence(e: React.FormEvent) {
    e.preventDefault();
    if (!task) return;
    setBusy(true);
    setErr('');
    setMsg('');
    try {
      let body: any = { kind: evKind };
      if (evKind === 'note') {
        if (!evNote.trim()) throw new Error('Enter a note');
        body.note = evNote.trim();
      } else if (evKind === 'link') {
        if (!evUrl.trim()) throw new Error('Enter a URL');
        body.url = evUrl.trim();
        body.note = evNote.trim() || null;
      } else if (evKind === 'metric') {
        if (!evMetricName.trim() || !evMetricVal.trim()) throw new Error('Enter metric label and value');
        body.metric = { label: evMetricName.trim(), value: evMetricVal.trim() };
        body.note = evNote.trim() || null;
      } else if (evKind === 'file') {
        if (!evFile) throw new Error('Select a file to upload');
        const link = await apiFetch<{ storage_key: string; upload_url: string }>('/files/upload-link', {
          method: 'POST',
          body: {
            task_id: task.id,
            filename: evFile.name,
            content_type: evFile.type || 'application/octet-stream',
            size_bytes: evFile.size,
          },
        });
        const putRes = await fetch(link.upload_url, {
          method: 'PUT',
          headers: { 'Content-Type': evFile.type || 'application/octet-stream' },
          body: evFile,
        });
        if (!putRes.ok) {
          throw new Error(`Object store upload failed (${putRes.status})`);
        }
        body.storage_key = link.storage_key;
        body.note = evNote.trim() || evFile.name;
      }
      await apiFetch(`/tasks/${task.id}/evidence`, { method: 'POST', body });
      setEvNote('');
      setEvUrl('');
      setEvMetricName('');
      setEvMetricVal('');
      setEvFile(null);
      setMsg('Evidence attached.');
      await load();
      onUpdated();
    } catch (e: any) {
      setErr(e.message || 'Could not attach evidence');
    } finally {
      setBusy(false);
    }
  }

  async function downloadEvidence(evidenceId: string) {
    try {
      const res = await apiFetch<{ download_url: string }>(`/files/evidence/${evidenceId}/download-link`);
      window.open(res.download_url, '_blank', 'noopener,noreferrer');
    } catch (e: any) {
      setErr(e.message || 'Could not generate download link');
    }
  }

  async function saveEdit(e: React.FormEvent) {
    e.preventDefault();
    if (!task) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/tasks/${task.id}`, {
        method: 'PATCH',
        body: {
          row_version: task.row_version,
          title: editTitle.trim(),
          description: editDesc.trim(),
          priority: editPriority,
          due_at: editDue ? new Date(editDue).toISOString() : null,
          no_deadline_reason: editDue ? null : editNoDeadline.trim() || null,
        },
      });
      setMsg('Task updated.');
      setTab('overview');
      await load();
      onUpdated();
    } catch (e: any) {
      setErr(e.message || 'Could not update task');
    } finally {
      setBusy(false);
    }
  }

  async function doReassign(e: React.FormEvent) {
    e.preventDefault();
    if (!task || !reassignOwnerId || actionText.trim().length < 3) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/tasks/${task.id}/reassign`, {
        method: 'POST',
        body: {
          owner_id: reassignOwnerId,
          due_at: reassignDueAt ? new Date(reassignDueAt).toISOString() : null,
          reason: actionText.trim(),
        },
      });
      setActionPrompt(null);
      setActionText('');
      setMsg('Task reassigned (original assignee preserved).');
      await load();
      onUpdated();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function doEscalate(e: React.FormEvent) {
    e.preventDefault();
    if (!task || actionText.trim().length < 3) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch('/daily/escalations', {
        method: 'POST',
        body: {
          task_id: task.id,
          category: escCategory,
          description: actionText.trim(),
          dependency_owner_id: blockerOwnerId || null,
        },
      });
      setActionPrompt(null);
      setActionText('');
      setMsg('Blocker escalated to manager/dependency owner.');
      await load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function duplicateTask() {
    if (!task) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/tasks/${task.id}/duplicate`, { method: 'POST' });
      setMsg('Task duplicated.');
      onUpdated();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  function archiveTask() {
    if (!task) return;
    setAsk({ title: 'Archive this task?', message: 'It remains preserved in audit history.', confirmLabel: 'Archive', run: () => doArchiveTask() });
  }

  async function doArchiveTask() {
    if (!task) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/tasks/${task.id}/archive`, { method: 'POST' });
      onUpdated();
      onClose();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  const isOwner = task && me && task.primary_owner_id === me.user.user_id;
  const canApprove = task && me && !isOwner && hasPerm(me, 'tasks', 'approve');
  const canAssign = me && hasPerm(me, 'tasks', 'assign');
  const canArchive = task && me && ['accepted_completed', 'cancelled'].includes(task.status) && hasPerm(me, 'tasks', 'delete');

  return (
    <div className="drawerback" onClick={onClose}>
      {ask && <ConfirmDialog title={ask.title} message={ask.message} confirmLabel={ask.confirmLabel} danger={ask.danger} reasonLabel={ask.reasonLabel} reasonRequired={ask.reasonRequired} onCancel={() => setAsk(null)} onConfirm={async (r) => { const a = ask; setAsk(null); await a.run(r); }} />}
      <aside className="drawer" style={{ width: 'min(640px, 100vw)' }} role="dialog" aria-modal="true" aria-label="Task Details" onClick={(e) => e.stopPropagation()}>
        <div className="panelhead">
          <div>
            <div className="btn-row" style={{ marginBottom: 4 }}>
              <span className={`pill ${task?.status === 'blocked' || task?.overdue ? 'bad' : task?.status === 'accepted_completed' ? '' : task?.status === 'submitted_for_review' ? 'info' : 'neutral'}`}>
                {statusLabel(task?.status || 'loading')}
              </span>
              {task?.overdue && <span className="pill bad">Overdue</span>}
              {task && <span className="pill neutral mono">#{task.id.slice(0, 4).toUpperCase()}</span>}
              {task && <span className="pill neutral">Priority: {task.priority}</span>}
              {task && <span className="pill neutral">v{task.row_version}</span>}
            </div>
            <h2>{task?.title || 'Task Details'}</h2>
          </div>
          <div className="btn-row">
            {task && (
              <button className="secondary smallbtn" disabled={busy} onClick={duplicateTask}>
                Duplicate
              </button>
            )}
            {canArchive && (
              <button className="secondary smallbtn" disabled={busy} onClick={archiveTask}>
                Archive
              </button>
            )}
            <button className="secondary smallbtn" onClick={onClose}>
              Close
            </button>
          </div>
        </div>

        {err && (
          <div className="errorbox" role="alert">
            <span>{err}</span>
            <button onClick={() => setErr('')} aria-label="Dismiss">×</button>
          </div>
        )}
        {msg && (
          <div className="hint">
            <span>{msg}</span>
            <button className="secondary smallbtn" onClick={() => setMsg('')}>OK</button>
          </div>
        )}

        {loading || !task ? (
          <div className="empty"><b>Loading task details...</b></div>
        ) : (
          <>
            <div className="tabs">
              <button className={`tab ${tab === 'overview' ? 'active' : ''}`} onClick={() => setTab('overview')}>Overview & Checklist</button>
              <button className={`tab ${tab === 'evidence' ? 'active' : ''}`} onClick={() => setTab('evidence')}>Evidence ({detail.evidence.length})</button>
              <button className={`tab ${tab === 'history' ? 'active' : ''}`} onClick={() => setTab('history')}>Reviews & Timeline ({detail.events.length})</button>
              {!['accepted_completed', 'cancelled'].includes(task.status) && (
                <button className={`tab ${tab === 'edit' ? 'active' : ''}`} onClick={() => setTab('edit')}>Edit Details</button>
              )}
            </div>

            {tab === 'overview' && (
              <div className="grid-2">
                <div>
                  <p style={{ marginTop: 0, whiteSpace: 'pre-wrap' }}>{task.description}</p>
                  <div className="card-sub" style={{ display: 'grid', gap: 6, fontSize: 12 }}>
                    <div><strong>Primary owner:</strong> {task.owner_name || task.team_name || 'Unassigned'}</div>
                    {task.original_assignee_name && task.original_assignee_id !== task.primary_owner_id && (
                      <div><strong>Original assignee:</strong> {task.original_assignee_name} (preserved)</div>
                    )}
                    <div><strong>Reviewer:</strong> {task.reviewer_name || 'Manager / Default'}</div>
                    <div><strong>Due date:</strong> {task.due_at ? fmtDateTime(task.due_at, tz) : `No deadline (${task.no_deadline_reason})`}</div>
                    {task.cycle_name && <div><strong>Cycle:</strong> {task.cycle_name}</div>}
                    {task.evidence_rule?.required && <div><strong>Evidence policy:</strong> Required before submission</div>}
                    {task.blocker_reason && (
                      <div style={{ color: 'var(--red-ink)' }}>
                        <strong>Blocked:</strong> {task.blocker_reason} (Owner: {task.blocker_owner_name || '—'})
                      </div>
                    )}
                    {task.cancel_reason && (
                      <div style={{ color: 'var(--red-ink)' }}><strong>Cancelled:</strong> {task.cancel_reason}</div>
                    )}
                    {detail.kpi_links?.length > 0 && (
                      <div>
                        <strong>Linked KRAs/KPIs:</strong>{' '}
                        {detail.kpi_links.map((l: any) => l.kpi_name || l.kra_name).join(', ')}
                      </div>
                    )}
                  </div>

                  <div style={{ marginTop: 14 }}>
                    <h4 style={{ margin: '0 0 8px' }}>Workflow Actions</h4>
                    <div className="btn-row">
                      {task.status === 'draft' && (
                        <button className="primary smallbtn" disabled={busy} onClick={() => runAction('assign')}>Publish & Assign</button>
                      )}
                      {['assigned', 'changes_requested'].includes(task.status) && (
                        <button className="primary smallbtn" disabled={busy} onClick={() => runAction('start')}>Start Work</button>
                      )}
                      {task.status === 'blocked' && (
                        <button className="primary smallbtn" disabled={busy} onClick={() => runAction('unblock')}>Unblock & Resume</button>
                      )}
                      {['in_progress', 'changes_requested'].includes(task.status) && (
                        <button className="primary smallbtn" disabled={busy} onClick={() => runAction('submit')}>Submit for Review</button>
                      )}
                      {task.status === 'in_progress' && (
                        <button className="secondary smallbtn" disabled={busy} onClick={() => setActionPrompt('block')}>Mark Blocked</button>
                      )}
                      {task.status === 'submitted_for_review' && canApprove && (
                        <>
                          <button className="primary smallbtn" disabled={busy} onClick={() => setActionPrompt('accept')}>Accept & Complete</button>
                          <button className="secondary smallbtn" disabled={busy} onClick={() => setActionPrompt('request_changes')}>Request Changes</button>
                        </>
                      )}
                      {canAssign && !['accepted_completed', 'cancelled'].includes(task.status) && (
                        <button className="secondary smallbtn" disabled={busy} onClick={() => setActionPrompt('reassign')}>Reassign</button>
                      )}
                      {!['accepted_completed', 'cancelled'].includes(task.status) && (
                        <>
                          <button className="secondary smallbtn" disabled={busy} onClick={() => setActionPrompt('escalate')}>Escalate Blocker</button>
                          <button className="danger smallbtn" disabled={busy} onClick={() => setActionPrompt('cancel')}>Cancel Task</button>
                        </>
                      )}
                    </div>

                    {actionPrompt === 'block' && (
                      <div className="card-sub" style={{ marginTop: 10, display: 'grid', gap: 8 }}>
                        <strong>Block task (reason and dependency owner required)</strong>
                        <input value={actionText} onChange={(e) => setActionText(e.target.value)} placeholder="Why is this blocked?" />
                        <select value={blockerOwnerId} onChange={(e) => setBlockerOwnerId(e.target.value)}>
                          <option value="">Select dependency owner...</option>
                          {people.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
                        </select>
                        <div className="btn-row">
                          <button className="primary smallbtn" disabled={busy || !actionText.trim() || !blockerOwnerId} onClick={() => runAction('block', { reason: actionText.trim(), blocker_owner_id: blockerOwnerId })}>Confirm Block</button>
                          <button className="secondary smallbtn" onClick={() => setActionPrompt(null)}>Cancel</button>
                        </div>
                      </div>
                    )}

                    {actionPrompt === 'accept' && (
                      <div className="card-sub" style={{ marginTop: 10, display: 'grid', gap: 8 }}>
                        <strong>Accept Deliverable (Quality Rubric)</strong>
                        <label className="field">Quality rating (1–5)
                          <select value={rating} onChange={(e) => setRating(Number(e.target.value))}>
                            <option value={5}>5 — Exceptional outcome</option>
                            <option value={4}>4 — Strong, meets all criteria</option>
                            <option value={3}>3 — Acceptable with minor notes</option>
                            <option value={2}>2 — Below standard (rationale required)</option>
                            <option value={1}>1 — Poor (rationale required)</option>
                          </select>
                        </label>
                        <textarea value={actionText} onChange={(e) => setActionText(e.target.value)} placeholder="Reviewer feedback (required for rating 1, 2, or 5)" />
                        <div className="btn-row">
                          <button className="primary smallbtn" disabled={busy} onClick={() => runAction('accept', { rating, comment: actionText.trim() || null })}>Confirm Accept</button>
                          <button className="secondary smallbtn" onClick={() => setActionPrompt(null)}>Cancel</button>
                        </div>
                      </div>
                    )}

                    {actionPrompt === 'request_changes' && (
                      <div className="card-sub" style={{ marginTop: 10, display: 'grid', gap: 8 }}>
                        <strong>Request Changes (Written feedback required)</strong>
                        <textarea value={actionText} onChange={(e) => setActionText(e.target.value)} placeholder="Describe what must be revised..." />
                        <div className="btn-row">
                          <button className="primary smallbtn" disabled={busy || !actionText.trim()} onClick={() => runAction('request_changes', { comment: actionText.trim() })}>Send Back for Changes</button>
                          <button className="secondary smallbtn" onClick={() => setActionPrompt(null)}>Cancel</button>
                        </div>
                      </div>
                    )}

                    {actionPrompt === 'cancel' && (
                      <div className="card-sub" style={{ marginTop: 10, display: 'grid', gap: 8 }}>
                        <strong>Cancel Task (Reason required)</strong>
                        <input value={actionText} onChange={(e) => setActionText(e.target.value)} placeholder="Reason for cancelling..." />
                        <div className="btn-row">
                          <button className="danger smallbtn" disabled={busy || !actionText.trim()} onClick={() => runAction('cancel', { reason: actionText.trim() })}>Confirm Cancel</button>
                          <button className="secondary smallbtn" onClick={() => setActionPrompt(null)}>Keep Task</button>
                        </div>
                      </div>
                    )}

                    {actionPrompt === 'reassign' && (
                      <form onSubmit={doReassign} className="card-sub" style={{ marginTop: 10, display: 'grid', gap: 8 }}>
                        <strong>Reassign Task (Preserves original assignee)</strong>
                        <select value={reassignOwnerId} onChange={(e) => setReassignOwnerId(e.target.value)} required>
                          <option value="">Select new owner...</option>
                          {people.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
                        </select>
                        <input type="datetime-local" value={reassignDueAt} onChange={(e) => setReassignDueAt(e.target.value)} />
                        <input value={actionText} onChange={(e) => setActionText(e.target.value)} placeholder="Reason for reassignment (min 3 chars)" required />
                        <div className="btn-row">
                          <button className="primary smallbtn" disabled={busy}>Reassign</button>
                          <button type="button" className="secondary smallbtn" onClick={() => setActionPrompt(null)}>Cancel</button>
                        </div>
                      </form>
                    )}

                    {actionPrompt === 'escalate' && (
                      <form onSubmit={doEscalate} className="card-sub" style={{ marginTop: 10, display: 'grid', gap: 8 }}>
                        <strong>Escalate Blocker</strong>
                        <select value={escCategory} onChange={(e) => setEscCategory(e.target.value)}>
                          <option value="dependency">External / Team Dependency</option>
                          <option value="access">Access / Tooling</option>
                          <option value="scope">Scope Clarification</option>
                          <option value="capacity">Capacity / Workload</option>
                        </select>
                        <select value={blockerOwnerId} onChange={(e) => setBlockerOwnerId(e.target.value)}>
                          <option value="">Optional dependency owner...</option>
                          {people.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
                        </select>
                        <textarea value={actionText} onChange={(e) => setActionText(e.target.value)} placeholder="Describe the blocker and impact..." required />
                        <div className="btn-row">
                          <button className="primary smallbtn" disabled={busy}>Submit Escalation</button>
                          <button type="button" className="secondary smallbtn" onClick={() => setActionPrompt(null)}>Cancel</button>
                        </div>
                      </form>
                    )}
                  </div>
                </div>

                <div>
                  {(() => {
                    const tot = detail.acceptance_items.length;
                    const met = detail.acceptance_items.filter((i: any) => i.is_met).length;
                    const pct = tot > 0 ? Math.round((met / tot) * 100) : 0;
                    return (
                      <div style={{ display: 'grid', gap: 6, marginBottom: 8 }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                          <h4 style={{ margin: 0 }}>Acceptance Criteria ({met}/{tot})</h4>
                          <span className="mono" style={{ fontSize: 11.5, color: 'var(--muted)' }}>{pct}%</span>
                        </div>
                        {tot > 0 && (
                          <div style={{ height: 6, borderRadius: 999, background: 'var(--surface-muted)', overflow: 'hidden', border: '1px solid var(--line)' }}>
                            <div style={{ width: `${pct}%`, height: '100%', background: 'var(--green)', borderRadius: 999, transition: 'width .25s ease' }} />
                          </div>
                        )}
                      </div>
                    );
                  })()}
                  <div style={{ display: 'grid', gap: 6 }}>
                    {detail.acceptance_items.map((item: any) => (
                      <label key={item.id} className="checklist-item">
                        <input
                          type="checkbox"
                          checked={item.is_met}
                          disabled={busy || !['assigned', 'in_progress', 'changes_requested'].includes(task.status)}
                          onChange={() => toggleChecklist(item.id, item.is_met)}
                        />
                        <span style={{ textDecoration: item.is_met ? 'line-through' : 'none', color: item.is_met ? 'var(--muted)' : 'inherit' }}>
                          {item.text}
                        </span>
                      </label>
                    ))}
                  </div>
                  {!['accepted_completed', 'cancelled'].includes(task.status) && (
                    <form onSubmit={addChecklistItem} className="connectrow" style={{ marginTop: 8 }}>
                      <input value={newCheckItem} onChange={(e) => setNewCheckItem(e.target.value)} placeholder="Add acceptance criterion..." />
                      <button className="secondary smallbtn" disabled={busy}>Add</button>
                    </form>
                  )}

                  <h4 style={{ margin: '16px 0 8px' }}>Comments</h4>
                  <form onSubmit={postComment} className="connectrow">
                    <input value={comment} onChange={(e) => setComment(e.target.value)} placeholder="Add progress note or comment..." />
                    <button className="secondary smallbtn" disabled={busy}>Post</button>
                  </form>
                  <div style={{ marginTop: 8, maxHeight: 180, overflow: 'auto' }}>
                    {detail.events.filter((e: any) => e.type === 'comment').map((c: any) => (
                      <div key={c.id} className="timeline-item">
                        <strong>{c.actor_name}</strong> · <small style={{ color: 'var(--muted)' }}>{fmtDateTime(c.occurred_at, tz)}</small>
                        <div>{c.payload?.body}</div>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}

            {tab === 'evidence' && (
              <div className="grid-2">
                <div>
                  <h4 style={{ marginTop: 0 }}>Attached Evidence</h4>
                  {detail.evidence.length === 0 ? (
                    <div className="empty"><b>No evidence attached yet.</b><small>Attach a file, URL, note, or metric on the right.</small></div>
                  ) : (
                    <div style={{ display: 'grid', gap: 8 }}>
                      {detail.evidence.map((ev: any) => (
                        <div key={ev.id} className="card-sub" style={{ display: 'grid', gap: 4 }}>
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                            <span className="pill info">{ev.kind}</span>
                            <small style={{ color: 'var(--muted)' }}>{ev.added_by_name} · {fmtDateTime(ev.added_at, tz)}</small>
                          </div>
                          {ev.note && <div>{ev.note}</div>}
                          {ev.url && <a href={ev.url} target="_blank" rel="noreferrer" className="more">{ev.url}</a>}
                          {ev.metric && <div><strong>{ev.metric.label}:</strong> {ev.metric.value}</div>}
                          {ev.storage_key && (
                            <button className="secondary smallbtn" style={{ justifySelf: 'start' }} onClick={() => downloadEvidence(ev.id)}>
                              Download File (Signed URL)
                            </button>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
                <form onSubmit={submitEvidence} className="card-sub" style={{ display: 'grid', gap: 10, alignContent: 'start' }}>
                  <h4 style={{ margin: 0 }}>Attach New Evidence</h4>
                  <label className="field">Kind
                    <select value={evKind} onChange={(e) => setEvKind(e.target.value as any)}>
                      <option value="note">Note / Explanation</option>
                      <option value="link">URL / PR / Document Link</option>
                      <option value="metric">Structured Metric</option>
                      <option value="file">File Upload (S3 Object Store)</option>
                    </select>
                  </label>
                  {evKind === 'file' && (
                    <label className="field" style={{ padding: 12, borderRadius: 10, border: '1.5px dashed var(--line)', background: 'var(--surface)' }}>
                      <span>Select file for S3 / Silo upload (max 25MB)</span>
                      <input type="file" onChange={(e) => setEvFile(e.target.files?.[0] || null)} />
                    </label>
                  )}
                  {evKind === 'link' && (
                    <label className="field">URL
                      <input type="url" value={evUrl} onChange={(e) => setEvUrl(e.target.value)} placeholder="https://..." />
                    </label>
                  )}
                  {evKind === 'metric' && (
                    <>
                      <label className="field">Metric label<input value={evMetricName} onChange={(e) => setEvMetricName(e.target.value)} placeholder="e.g. Qualified meetings" /></label>
                      <label className="field">Metric value<input value={evMetricVal} onChange={(e) => setEvMetricVal(e.target.value)} placeholder="e.g. 12" /></label>
                    </>
                  )}
                  <label className="field">Note
                    <textarea value={evNote} onChange={(e) => setEvNote(e.target.value)} placeholder="Context or summary..." />
                  </label>
                  <button className="primary" disabled={busy}>Attach Evidence</button>
                </form>
              </div>
            )}

            {tab === 'history' && (
              <div className="grid-2">
                <div>
                  <h4 style={{ marginTop: 0 }}>Reviewer Decisions ({detail.reviews.length})</h4>
                  {detail.reviews.length === 0 ? (
                    <div className="empty"><b>No review decisions yet.</b></div>
                  ) : (
                    detail.reviews.map((rv: any) => (
                      <div key={rv.id} className="card-sub" style={{ marginBottom: 8 }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <span className={`pill ${rv.decision === 'accepted' ? '' : 'warn'}`}>{statusLabel(rv.decision)}</span>
                          <small>{fmtDateTime(rv.decided_at, tz)}</small>
                        </div>
                        <div style={{ marginTop: 6 }}>
                          <strong>{rv.reviewer_name}</strong> {rv.rating ? `· Rating: ${rv.rating}/5` : ''}
                        </div>
                        {rv.comment && <p style={{ margin: '4px 0 0', color: 'var(--muted)' }}>{rv.comment}</p>}
                      </div>
                    ))
                  )}
                </div>
                <div>
                  <h4 style={{ marginTop: 0 }}>Event History (Append-Only)</h4>
                  <div style={{ maxHeight: 340, overflow: 'auto' }}>
                    {detail.events.map((ev: any) => (
                      <div key={ev.id} className="timeline-item">
                        <strong>{ev.type.replaceAll('_', ' ')}</strong> · {ev.actor_name} · <small style={{ color: 'var(--muted)' }}>{fmtDateTime(ev.occurred_at, tz)}</small>
                        {ev.from_status || ev.to_status ? (
                          <div style={{ color: 'var(--muted)' }}>{statusLabel(ev.from_status)} → {statusLabel(ev.to_status)}</div>
                        ) : null}
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}

            {tab === 'edit' && (
              <form onSubmit={saveEdit} className="formgrid">
                <label className="full">Title<input value={editTitle} onChange={(e) => setEditTitle(e.target.value)} required /></label>
                <label className="full">Description<textarea value={editDesc} onChange={(e) => setEditDesc(e.target.value)} required /></label>
                <label>Priority
                  <select value={editPriority} onChange={(e) => setEditPriority(e.target.value)}>
                    <option value="low">Low</option>
                    <option value="medium">Medium</option>
                    <option value="high">High</option>
                    <option value="urgent">Urgent</option>
                  </select>
                </label>
                <label>Due date<input type="datetime-local" value={editDue} onChange={(e) => setEditDue(e.target.value)} /></label>
                <label className="full">No-deadline reason (if due date cleared)<input value={editNoDeadline} onChange={(e) => setEditNoDeadline(e.target.value)} /></label>
                <button className="primary" disabled={busy}>Save Changes</button>
              </form>
            )}
          </>
        )}
      </aside>
    </div>
  );
}
