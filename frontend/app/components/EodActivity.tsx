'use client';
import { useCallback, useEffect, useState } from 'react';
import { apiFetch, fmtDateTime } from '../lib/api';
import { initials } from '../lib/api';

export type EodItem = {
  id: string; user_id: string; name: string; avatar_url: string | null; primary_role: string; workday: string; created_at: string;
  task_id: string | null; task_title: string | null; project_id: string | null; project_name: string | null; progress_pct: number | null;
  currently_working_on: string | null; accomplishments: string[]; blockers: string[]; comments: string | null; next_priorities: string[];
};

const lines = (v: string) => v.split('\n').map((x) => x.trim()).filter(Boolean);

/** Structured daily activity update — used on Developer/Intern dashboards and the Tasks → Daily Activity Update tab. */
export function EodUpdateCard({ onSubmitted, compact = false }: { onSubmitted?: () => void; compact?: boolean }) {
  const [tasks, setTasks] = useState<{ id: string; title: string }[]>([]);
  const [projects, setProjects] = useState<{ id: string; name: string }[]>([]);
  const [day, setDay] = useState(new Date().toISOString().slice(0, 10));
  const [working, setWorking] = useState('');
  const [done, setDone] = useState('');
  const [taskId, setTaskId] = useState('');
  const [projectId, setProjectId] = useState('');
  const [progress, setProgress] = useState('');
  const [blockers, setBlockers] = useState('');
  const [next, setNext] = useState('');
  const [comments, setComments] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');

  useEffect(() => {
    apiFetch<any[]>('/tasks?scope=mine').then((r) => setTasks((Array.isArray(r) ? r : []).map((t) => ({ id: t.id, title: t.title })))).catch(() => {});
    apiFetch<any[]>('/collab/projects').then((r) => setProjects((Array.isArray(r) ? r : []).map((p) => ({ id: p.id, name: p.name })))).catch(() => {});
  }, []);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(''); setMsg('');
    try {
      await apiFetch('/daily/eod', { method: 'POST', body: {
        workday: day, currently_working_on: working.trim() || null, completed_today: lines(done), task_id: taskId || null, project_id: projectId || null,
        progress_pct: progress === '' ? null : Number(progress), blockers: lines(blockers), next_priorities: lines(next), comments: comments.trim() || null } });
      setMsg(lines(blockers).length ? 'Update saved. Your blocker was sent to your admins and manager.' : 'Activity update saved.');
      setDone(''); setBlockers(''); setNext(''); setComments(''); setWorking(''); setProgress('');
      onSubmitted?.();
    } catch (e2: any) { setErr(e2.message || 'Could not save update.'); }
    finally { setBusy(false); }
  }

  return (
    <section className="panel">
      <div className="panelhead"><div><h2>Submit Activity Update</h2><p>Tell your team what you worked on today</p></div></div>
      <form className="formgrid" onSubmit={submit}>
        <label>Workday<input type="date" value={day} onChange={(e) => setDay(e.target.value)} required /></label>
        <label>Currently working on<input value={working} maxLength={500} onChange={(e) => setWorking(e.target.value)} /></label>
        <label>Task<select value={taskId} onChange={(e) => setTaskId(e.target.value)}><option value="">— none —</option>{tasks.map((t) => <option key={t.id} value={t.id}>{t.title}</option>)}</select></label>
        <label>Project<select value={projectId} onChange={(e) => setProjectId(e.target.value)}><option value="">— none —</option>{projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
        <label>Progress %<input type="number" min={0} max={100} value={progress} onChange={(e) => setProgress(e.target.value)} /></label>
        <label className="full">Completed today (one per line)<textarea rows={compact ? 2 : 3} value={done} onChange={(e) => setDone(e.target.value)} /></label>
        <label className="full">Blockers (one per line — admins are notified)<textarea rows={2} value={blockers} onChange={(e) => setBlockers(e.target.value)} /></label>
        {!compact && <label className="full">Next priorities (one per line)<textarea rows={2} value={next} onChange={(e) => setNext(e.target.value)} /></label>}
        <label className="full">Comments<textarea rows={2} value={comments} onChange={(e) => setComments(e.target.value)} /></label>
        <div className="full"><button className="primary" disabled={busy}>{busy ? 'Saving…' : 'Submit update'}</button></div>
      </form>
      {err && <div className="errorbox" role="alert"><span>{err}</span></div>}
      {msg && <div className="hint"><span>{msg}</span></div>}
    </section>
  );
}

export function EodFeed({ userId, hasBlockers, title = 'Activity Updates', limit = 15, refreshKey = 0 }: { userId?: string; hasBlockers?: boolean; title?: string; limit?: number; refreshKey?: number }) {
  const [items, setItems] = useState<EodItem[] | null>(null);
  const load = useCallback(() => {
    const q = new URLSearchParams({ limit: String(limit) });
    if (userId) q.set('user_id', userId);
    if (hasBlockers !== undefined) q.set('has_blockers', String(hasBlockers));
    apiFetch<EodItem[]>(`/daily/eod/feed?${q}`).then(setItems).catch(() => setItems([]));
  }, [userId, hasBlockers, limit]);
  useEffect(() => { load(); }, [load, refreshKey]);
  useEffect(() => {
    window.addEventListener('qevn:realtime', load);
    return () => window.removeEventListener('qevn:realtime', load);
  }, [load]);
  return (
    <section className="panel">
      <div className="panelhead"><div><h2>{title}</h2></div></div>
      {items === null ? <div className="skel-card" style={{ height: 120 }} /> : items.length === 0 ? <div className="empty"><b>No activity updates yet.</b></div> : (
        <div style={{ display: 'grid', gap: 10 }}>
          {items.map((i) => (
            <article key={i.id} style={{ border: '1px solid var(--line)', borderRadius: 12, padding: 10, background: 'var(--card-bg)' }}>
              <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
                <div className="avatar" style={{ width: 32, height: 32, overflow: 'hidden' }}>{i.avatar_url ? <img src={i.avatar_url} alt="" className="avatar-img" /> : initials(i.name)}</div>
                <div style={{ flex: 1, minWidth: 0 }}><strong>{i.name}</strong> <span className="pill">{i.primary_role}</span>
                  <div><small className="muted">{i.workday} · {fmtDateTime(i.created_at)}</small></div></div>
                {i.progress_pct !== null && <span className="pill">{i.progress_pct}%</span>}
              </div>
              {i.currently_working_on && <p style={{ margin: '6px 0 0' }}>Working on: {i.currently_working_on}</p>}
              {(i.task_title || i.project_name) && <small className="muted">{[i.task_title && `Task: ${i.task_title}`, i.project_name && `Project: ${i.project_name}`].filter(Boolean).join(' · ')}</small>}
              {i.accomplishments.length > 0 && <ul style={{ margin: '6px 0 0 18px' }}>{i.accomplishments.map((a, k) => <li key={k}>{a}</li>)}</ul>}
              {i.blockers.length > 0 && <div className="warnbox" style={{ marginTop: 6 }}><strong>Blockers:</strong> {i.blockers.join('; ')}</div>}
              {i.comments && <p className="muted" style={{ margin: '6px 0 0' }}>{i.comments}</p>}
            </article>))}
        </div>)}
    </section>
  );
}
