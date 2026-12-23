'use client';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { apiFetch, fmtDateTime, fmtSeconds, hasPerm, statusLabel } from '../lib/api';
import type { MeResponse } from '../lib/types';
import { EodFeed } from './EodActivity';
import AttendanceCalendar from './AttendanceCalendar';
import TaskDetailModal from './TaskDetailModal';

type Tab = 'work' | 'activity' | 'attendance' | 'reviews';

/** Tabbed work / activity / attendance / reviews view for one person, shown inside the People & Team drawers. */
export default function Employee360({ userId, me, people }: { userId: string; me: MeResponse | null; people?: any[] }) {
  const [tab, setTab] = useState<Tab>('work');
  const [tasks, setTasks] = useState<any[] | null>(null);
  const [att, setAtt] = useState<any>(null);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [fb, setFb] = useState<any[]>([]);
  const [ci, setCi] = useState<any[]>([]);
  const [mn, setMn] = useState<any[]>([]);
  const canAtt = hasPerm(me, 'attendance', 'view', ['org_wide', 'department', 'team', 'direct_reports']);

  useEffect(() => {
    setTasks(null);
    apiFetch<any[]>(`/tasks?scope=all&owner_id=${userId}`).then((r) => setTasks(Array.isArray(r) ? r : [])).catch(() => setTasks([]));
    apiFetch<any[]>(`/daily/feedback?subject_user_id=${userId}`).then((r) => setFb(Array.isArray(r) ? r : [])).catch(() => setFb([]));
    apiFetch<any[]>(`/daily/check-ins?subject_user_id=${userId}`).then((r) => setCi(Array.isArray(r) ? r : [])).catch(() => setCi([]));
    apiFetch<any[]>(`/daily/manager-notes?subject_user_id=${userId}`).then((r) => setMn(Array.isArray(r) ? r : [])).catch(() => setMn([]));
    if (canAtt) apiFetch(`/attendance/admin/users/${userId}`).then(setAtt).catch(() => setAtt(null));
  }, [userId, canAtt]);

  const feedback = fb;
  const notes = mn;
  const checkIns = ci;
  return (
    <section style={{ marginTop: 16 }}>
      <div className="tabs">
        {(['work', 'activity', 'attendance', 'reviews'] as Tab[]).map((t) => (
          <button key={t} type="button" className={`tab ${tab === t ? 'active' : ''}`} onClick={() => setTab(t)}>
            {{ work: 'Projects & Tasks', activity: 'Activity Updates', attendance: 'Attendance', reviews: 'Reviews & Notes' }[t]}
          </button>))}
      </div>

      {tab === 'work' && (tasks === null ? <div className="skel-card" style={{ height: 100 }} /> : tasks.length === 0 ? <div className="empty"><b>No tasks assigned.</b></div> : (
        <div className="tablewrap"><table>
          <thead><tr><th>Task</th><th>Status</th><th>Priority</th><th>Due</th></tr></thead>
          <tbody>{tasks.map((t) => (
            <tr key={t.id} className="clickrow" onClick={() => setTaskId(t.id)}>
              <td><strong>{t.title}</strong></td><td><span className="pill">{statusLabel(t.status)}</span></td><td>{t.priority}</td><td>{t.due_at ? fmtDateTime(t.due_at) : '—'}</td>
            </tr>))}</tbody></table></div>))}

      {tab === 'activity' && <EodFeed userId={userId} title="Activity updates" limit={15} />}

      {tab === 'attendance' && (!canAtt ? <div className="empty"><b>You don't have access to this person's attendance.</b></div> : (
        <div style={{ display: 'grid', gap: 10 }}>
          {att && <div className="att-cal-summary">
            <div className="att-cal-summary-tile"><b>{att.live_state ? statusLabel(att.live_state) : statusLabel(att.today?.state || 'not_started')}</b><small className="muted">Today</small></div>
            <div className="att-cal-summary-tile"><b>{att.calendar?.totals?.attendance_percentage ?? '—'}%</b><small className="muted">Monthly attendance</small></div>
            <div className="att-cal-summary-tile"><b>{fmtSeconds(att.calendar?.totals?.total_net_seconds || 0)}</b><small className="muted">Hours this month</small></div>
          </div>}
          <AttendanceCalendar userId={userId} />
          {hasPerm(me, 'attendance', 'approve', ['org_wide']) && <Link href="/attendance-administration" className="secondary smallbtn">Open attendance administration</Link>}
        </div>))}

      {tab === 'reviews' && (
        <div style={{ display: 'grid', gap: 10 }}>
          <h4 style={{ margin: 0 }}>Shared feedback</h4>
          {feedback.length === 0 ? <div className="empty"><b>No shared feedback.</b></div> : feedback.map((f: any) => <div key={f.id} className="card-sub"><p style={{ margin: 0 }}>{f.body}</p><small className="muted">{f.author_name || ''} · {fmtDateTime(f.created_at)}</small></div>)}
          <h4 style={{ margin: 0 }}>Check-ins</h4>
          {checkIns.length === 0 ? <div className="empty"><b>No check-ins.</b></div> : checkIns.map((c: any) => <div key={c.id} className="card-sub"><p style={{ margin: 0 }}>{c.notes}</p><small className="muted">{c.scheduled_for} · {c.visibility}</small></div>)}
          <h4 style={{ margin: 0 }}>Manager notes</h4>
          {notes.length === 0 ? <div className="empty"><b>No manager notes visible to you.</b></div> : notes.map((n: any) => <div key={n.id} className="card-sub"><p style={{ margin: 0 }}>{n.body}</p><small className="muted">{fmtDateTime(n.created_at)}</small></div>)}
        </div>)}

      {taskId && <TaskDetailModal taskId={taskId} me={me} people={people || []} onClose={() => setTaskId(null)} onUpdated={() => {}} />}
    </section>
  );
}
