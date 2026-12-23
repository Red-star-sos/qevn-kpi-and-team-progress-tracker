'use client';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { apiFetch, fmtDateTime, fmtSeconds, hasPerm } from '../lib/api';
import type { MeResponse, NotificationItem, TaskItem } from '../lib/types';
import { EodFeed, EodUpdateCard } from './EodActivity';

type Cal = { totals: { attendance_percentage: number; present_days: number; absent_days: number; working_days: number; total_net_seconds: number } };

function Tile({ href, value, label, tone }: { href: string; value: React.ReactNode; label: string; tone?: string }) {
  return (
    <Link href={href} className="att-cal-summary-tile" style={{ textDecoration: 'none', background: 'var(--card-bg)', border: '1px solid var(--line)', borderRadius: 12, padding: '10px 12px', display: 'grid', color: 'var(--ink)' }}>
      <b style={{ fontSize: 22, color: tone || 'var(--ink)' }}>{value}</b><small className="muted">{label}</small>
    </Link>
  );
}

/** Developer + Intern dashboards: attendance %, projects, deadlines, quick activity update. */
export function MemberExtras({ me }: { me: MeResponse }) {
  const [cal, setCal] = useState<Cal | null>(null);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [projects, setProjects] = useState<any[]>([]);
  const [rk, setRk] = useState(0);
  useEffect(() => {
    apiFetch<Cal>('/attendance/calendar').then(setCal).catch(() => {});
    apiFetch<TaskItem[]>('/tasks?scope=mine').then((r) => setTasks(Array.isArray(r) ? r : [])).catch(() => {});
    apiFetch<any[]>('/collab/projects').then((r) => setProjects(Array.isArray(r) ? r : [])).catch(() => {});
  }, [me.user.user_id]);
  const upcoming = tasks.filter((t) => t.due_at && !['accepted_completed', 'cancelled'].includes(t.status)).sort((a, b) => String(a.due_at).localeCompare(String(b.due_at))).slice(0, 5);
  return (
    <div style={{ display: 'grid', gap: 16, marginBottom: 18 }}>
      <div className="att-cal-summary">
        <Tile href="/my-attendance" value={cal ? `${cal.totals.attendance_percentage}%` : '—'} label="Monthly attendance" tone="var(--green)" />
        <Tile href="/my-attendance" value={cal?.totals.present_days ?? '—'} label="Days present" />
        <Tile href="/my-attendance" value={cal ? fmtSeconds(cal.totals.total_net_seconds) : '—'} label="Hours this month" />
        <Tile href="/my-tasks" value={tasks.filter((t) => !['accepted_completed', 'cancelled'].includes(t.status)).length} label="Open tasks" />
      </div>
      <div className="grid-2">
        <section className="panel">
          <div className="panelhead"><div><h2>Upcoming deadlines</h2></div><Link href="/my-tasks" className="secondary smallbtn">All tasks</Link></div>
          {upcoming.length === 0 ? <div className="empty"><b>No upcoming deadlines.</b></div> : (
            <ul style={{ listStyle: 'none', padding: 0, margin: 0, display: 'grid', gap: 6 }}>
              {upcoming.map((t) => <li key={t.id} style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}><Link href={`/my-tasks?task=${t.id}`}>{t.title}</Link><small className="muted">{fmtDateTime(t.due_at as string)}</small></li>)}
            </ul>)}
        </section>
        <section className="panel">
          <div className="panelhead"><div><h2>Assigned projects</h2></div><Link href="/team-collab" className="secondary smallbtn">Open</Link></div>
          {projects.length === 0 ? <div className="empty"><b>No projects yet.</b></div> : projects.slice(0, 5).map((p) => {
            const pct = p.task_total ? Math.round((p.task_done / p.task_total) * 100) : Number(p.progress_pct || 0);
            return <div key={p.id} style={{ marginBottom: 8 }}><div style={{ display: 'flex', justifyContent: 'space-between' }}><Link href={`/team-collab?project=${p.id}`}>{p.name}</Link><small>{pct}%</small></div><div className="att-pct-bar"><i style={{ width: `${pct}%` }} /></div></div>;
          })}
        </section>
      </div>
      <EodUpdateCard compact onSubmitted={() => setRk((k) => k + 1)} />
      <EodFeed userId={me.user.user_id} title="My recent activity updates" limit={5} refreshKey={rk} />
    </div>
  );
}

/** Admin dashboard: org KPIs, Needs Attention center, live employee activity and recent alerts. */
export function AdminExtras({ me, notifications }: { me: MeResponse; notifications: NotificationItem[] }) {
  const [ov, setOv] = useState<any>(null);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [projects, setProjects] = useState<any[]>([]);
  const [pending, setPending] = useState<any[]>([]);
  const [exc, setExc] = useState<any>(null);
  const [blockers, setBlockers] = useState<any[]>([]);
  const [totalPeople, setTotalPeople] = useState<number | null>(null);
  useEffect(() => {
    const load = () => {
      apiFetch('/attendance/admin/overview').then(setOv).catch(() => {});
      apiFetch<TaskItem[]>('/tasks?scope=all').then((r) => setTasks(Array.isArray(r) ? r : [])).catch(() => {});
      apiFetch<any[]>('/collab/projects').then((r) => setProjects(Array.isArray(r) ? r : [])).catch(() => {});
      if (hasPerm(me, 'attendance', 'approve')) apiFetch<any[]>('/attendance/corrections/pending').then(setPending).catch(() => {});
      apiFetch('/admin/exceptions').then(setExc).catch(() => {});
      apiFetch<any[]>('/daily/eod/feed?has_blockers=true&limit=8').then(setBlockers).catch(() => {});
      apiFetch<any>('/admin/organization').then((o) => setTotalPeople((o?.people || []).length)).catch(() => {});
    };
    load();
    window.addEventListener('qevn:realtime', load);
    return () => window.removeEventListener('qevn:realtime', load);
  }, [me.user.user_id]);
  const sm = ov?.summary || {};
  const open = tasks.filter((t) => !['accepted_completed', 'cancelled'].includes(t.status));
  const overdue = open.filter((t) => t.due_at && new Date(t.due_at).getTime() < Date.now());
  const done = tasks.filter((t) => t.status === 'accepted_completed').length;
  const pending_review = tasks.filter((t) => t.status === 'submitted_for_review').length;
  const avgCompletion = projects.length ? Math.round(projects.reduce((a, p) => a + (p.task_total ? (p.task_done / p.task_total) * 100 : Number(p.progress_pct || 0)), 0) / projects.length) : 0;
  const absent = (ov?.employees || []).filter((e: any) => e.live_state === 'absent');
  const attention: { key: string; text: string; href: string; tone: string }[] = [
    ...absent.map((e: any) => ({ key: `ab${e.id}`, text: `${e.name} is absent today`, href: '/attendance-administration', tone: 'bad' })),
    ...(exc?.stale_attendance || []).map((s: any, i: number) => ({ key: `st${i}`, text: `${s.user_name}: ${(s.exception_flags || []).map((f: string) => f.replace(/_/g, ' ')).join(', ')} on ${s.workday}`, href: '/attendance-administration', tone: 'warn' })),
    ...pending.map((c) => ({ key: `pc${c.id}`, text: `Pending correction from ${c.user_name} (${c.workday})`, href: '/attendance-administration', tone: 'warn' })),
    ...blockers.flatMap((b) => b.blockers.map((x: string, i: number) => ({ key: `bl${b.id}${i}`, text: `${b.name} blocked: ${x}`, href: '/team-workspace', tone: 'bad' }))),
    ...overdue.slice(0, 6).map((t) => ({ key: `od${t.id}`, text: `Overdue: ${t.title}${t.owner_name ? ` (${t.owner_name})` : ''}`, href: `/my-tasks?task=${t.id}`, tone: 'bad' })),
    ...(pending_review ? [{ key: 'rev', text: `${pending_review} task submission(s) waiting for review`, href: '/review-inbox', tone: 'warn' }] : []),
    ...(exc?.unassigned_people || []).map((u: any) => ({ key: `un${u.id}`, text: `${u.name} has no ${[u.missing_manager && 'manager', u.missing_role_template && 'role template', u.missing_access_role && 'access role'].filter(Boolean).join('/')}`, href: '/people-organization', tone: 'warn' })),
  ];
  const alerts = notifications.filter((n) => /attendance\.(break|long)|eod\.blocker/.test(n.event)).slice(0, 6);
  return (
    <div style={{ display: 'grid', gap: 16, marginBottom: 18 }}>
      <div className="att-cal-summary" style={{ gridTemplateColumns: 'repeat(auto-fit,minmax(150px,1fr))' }}>
        <Tile href="/people-organization" value={`${sm.total_employees ?? '—'}${totalPeople ? ` / ${totalPeople}` : ''}`} label="Staff / total people" />
        <Tile href="/attendance-administration" value={sm.present_count ?? '—'} label="Present today" tone="var(--green)" />
        <Tile href="/attendance-administration" value={sm.absent_count ?? '—'} label="Absent" tone={sm.absent_count ? '#d9534f' : undefined} />
        <Tile href="/attendance-administration" value={sm.currently_working_count ?? '—'} label="Working now" />
        <Tile href="/attendance-administration" value={sm.on_break_count ?? '—'} label="On break" />
        <Tile href="/team-collab" value={`${projects.length} · ${avgCompletion}%`} label="Active projects · avg completion" />
        <Tile href="/my-tasks" value={`${open.length} / ${done}`} label="Tasks active / completed" />
        <Tile href="/my-tasks" value={overdue.length} label="Overdue tasks" tone={overdue.length ? '#d9534f' : undefined} />
      </div>
      <section className="panel">
        <div className="panelhead"><div><h2>Needs Attention</h2><p>Attendance exceptions, blockers, overdue work and unreviewed items</p></div></div>
        {attention.length === 0 ? <div className="empty"><b>Nothing needs attention right now.</b></div> : (
          <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: 6 }}>
            {attention.slice(0, 20).map((a) => <li key={a.key}><Link href={a.href} style={{ display: 'flex', gap: 8, alignItems: 'flex-start' }}><span className={`pill ${a.tone}`} style={{ flex: '0 0 auto' }}>{a.tone === 'bad' ? 'Urgent' : 'Review'}</span><span style={{ minWidth: 0, overflowWrap: 'anywhere' }}>{a.text}</span></Link></li>)}
          </ul>)}
      </section>
      <div className="grid-2">
        <EodFeed title="Recent employee activity updates" limit={8} />
        <section className="panel">
          <div className="panelhead"><div><h2>Break alerts &amp; notifications</h2></div></div>
          {alerts.length === 0 ? <div className="empty"><b>No recent break or blocker alerts.</b></div> : (
            <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: 8 }}>
              {alerts.map((n) => <li key={n.id}><strong>{n.payload?.title || n.event}</strong><div><small className="muted">{n.payload?.message || ''} · {fmtDateTime(n.created_at)}</small></div></li>)}
            </ul>)}
        </section>
      </div>
    </div>
  );
}
