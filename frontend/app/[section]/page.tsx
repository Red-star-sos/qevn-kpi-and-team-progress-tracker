'use client';
import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import AssistantPanel from '../components/AssistantPanel';
import AuthExperience from '../components/AuthExperience';
import BreakReasonModal from '../components/BreakReasonModal';
import { NavIcon } from '../components/NavIcon';
import QevnBrand from '../components/QevnBrand';
import AttendanceAdminView from '../components/views/AttendanceAdminView';
import AttendanceView from '../components/views/AttendanceView';
import DashboardView from '../components/views/DashboardView';
import GoalsView from '../components/views/GoalsView';
import MyReportsView from '../components/views/MyReportsView';
import PeopleOrgView from '../components/views/PeopleOrgView';
import PerformanceCyclesView from '../components/views/PerformanceCyclesView';
import ReportsAuditView from '../components/views/ReportsAuditView';
import SystemSettingsView from '../components/views/SystemSettingsView';
import ReviewInboxView from '../components/views/ReviewInboxView';
import RoleLibraryView from '../components/views/RoleLibraryView';
import PasscodeGate from '../components/PasscodeGate';
import TasksView from '../components/views/TasksView';
import TeamCollabView from '../components/views/TeamCollabView';
import TeamWorkspaceView from '../components/views/TeamWorkspaceView';
import { apiFetch, fmtDateTime, fmtSeconds, getDeviceId, hasPerm, initials } from '../lib/api';
import type { AttendanceToday, MeResponse, NotificationItem, ReviewSummary, SessionInfo } from '../lib/types';

type NavItem = {
  label: string;
  shortLabel: string;
  slug: string;
  subtitle: string;
  group: 'personal' | 'manage';
  allowed: (me: MeResponse | null) => boolean;
};

const NAV_ITEMS: NavItem[] = [
  { label: 'My Dashboard', shortLabel: 'Home', slug: 'my-dashboard', subtitle: 'A clear view of what matters today.', group: 'personal', allowed: () => true },
  { label: 'Admin Dashboard', shortLabel: 'Home', slug: 'admin-dashboard', subtitle: 'Org-wide delivery, attendance, and attention items.', group: 'personal', allowed: () => true },
  { label: 'Developer Dashboard', shortLabel: 'Home', slug: 'developer-dashboard', subtitle: 'Your timer, tasks, projects, and activity.', group: 'personal', allowed: () => true },
  { label: 'Intern Dashboard', shortLabel: 'Home', slug: 'intern-dashboard', subtitle: 'Your timer, tasks, projects, and progress.', group: 'personal', allowed: () => true },
  { label: 'My Tasks', shortLabel: 'Tasks', slug: 'my-tasks', subtitle: 'Owned deliverables, checklists, evidence, and daily EOD.', group: 'personal', allowed: (me) => hasPerm(me, 'tasks', 'view') },
  { label: 'My Goals', shortLabel: 'Goals', slug: 'my-goals', subtitle: 'Assigned KRAs, KPI targets, approved actuals, and projections.', group: 'personal', allowed: (me) => hasPerm(me, 'goals', 'view') },
  { label: 'My Attendance', shortLabel: 'Time', slug: 'my-attendance', subtitle: 'Server-authoritative 6-hour net timer, timeline, and corrections.', group: 'personal', allowed: (me) => hasPerm(me, 'attendance', 'view') },
  { label: 'Team Collaboration', shortLabel: 'Collab', slug: 'team-collab', subtitle: 'Live project chat, shared files, roadmap planning, and Idea Lab.', group: 'personal', allowed: () => true },
  { label: 'My Reports', shortLabel: 'Reports', slug: 'my-reports', subtitle: 'Individual performance scorecard, exports, and manager reviews.', group: 'personal', allowed: (me) => hasPerm(me, 'reports', 'view') },
  {
    label: 'Team Workspace',
    shortLabel: 'Team',
    slug: 'team-workspace',
    subtitle: 'Team workload, KPI health roll-up, check-ins, and escalations.',
    group: 'manage',
    allowed: (me) => hasPerm(me, 'tasks', 'view', ['team', 'department', 'org_wide', 'direct_reports']) || hasPerm(me, 'tasks', 'approve'),
  },
  {
    label: 'Review Inbox',
    shortLabel: 'Reviews',
    slug: 'review-inbox',
    subtitle: 'Task submissions, KPI actual approvals, target changes, and corrections.',
    group: 'manage',
    allowed: (me) => hasPerm(me, 'tasks', 'approve') || hasPerm(me, 'goals', 'approve') || hasPerm(me, 'attendance', 'approve'),
  },
  {
    label: 'People & Organization',
    shortLabel: 'People',
    slug: 'people-organization',
    subtitle: 'Departments, teams, people profiles, reporting lines, and org calendar.',
    group: 'manage',
    allowed: (me) => hasPerm(me, 'org', 'view', ['org_wide', 'department', 'team']),
  },
  {
    label: 'Role & Responsibility Library',
    shortLabel: 'Roles',
    slug: 'role-library',
    subtitle: 'Versioned role templates, KRAs, KPIs, phasing curves, and custom RBAC roles.',
    group: 'manage',
    allowed: (me) => hasPerm(me, 'roles', 'view', ['org_wide']),
  },
  {
    label: 'Performance Cycles',
    shortLabel: 'Cycles',
    slug: 'performance-cycles',
    subtitle: 'Cycle lifecycle, forecast thresholds, snapshots, exceptions, and closing.',
    group: 'manage',
    allowed: (me) => hasPerm(me, 'cycles', 'create', ['org_wide']) || hasPerm(me, 'cycles', 'edit', ['org_wide']) || hasPerm(me, 'cycles', 'approve', ['org_wide']),
  },
  {
    label: 'Attendance Administration',
    shortLabel: 'Time Admin',
    slug: 'attendance-administration',
    subtitle: 'Exception center, correction approvals, leave approvals, and policies.',
    group: 'manage',
    allowed: (me) => hasPerm(me, 'attendance', 'approve') || hasPerm(me, 'attendance', 'edit', ['org_wide']),
  },
  {
    label: 'Reports & Audit',
    shortLabel: 'Audit',
    slug: 'reports-audit',
    subtitle: 'Scoped team/org reports, CSV/PDF export jobs, and append-only audit trail.',
    group: 'manage',
    allowed: (me) => hasPerm(me, 'audit', 'view', ['org_wide']) || hasPerm(me, 'reports', 'view', ['team', 'department', 'org_wide']),
  },
  {
    label: 'Plan & Billing',
    shortLabel: 'Billing',
    slug: 'plan-billing',
    subtitle: 'Workspace subscription plan, seat & repo quotas, and onboarding checklist.',
    group: 'manage',
    allowed: (me) => hasPerm(me, 'org', 'edit', ['org_wide']),
  },
  {
    label: 'System Settings',
    shortLabel: 'Settings',
    slug: 'system-settings',
    subtitle: 'Workspace settings and role registration passcodes.',
    group: 'manage',
    allowed: (me) => hasPerm(me, 'org', 'edit', ['org_wide']),
  },
];

type PrimaryRole = 'admin' | 'developer' | 'intern';
const ROLE_SLUGS: Record<PrimaryRole, string[]> = {
  admin: ['admin-dashboard', 'people-organization', 'team-workspace', 'attendance-administration', 'my-tasks', 'team-collab', 'review-inbox', 'role-library', 'performance-cycles', 'reports-audit', 'plan-billing', 'system-settings'],
  developer: ['developer-dashboard', 'my-tasks', 'team-collab', 'my-goals', 'my-attendance', 'my-reports'],
  intern: ['intern-dashboard', 'my-tasks', 'team-collab', 'my-attendance', 'my-goals', 'my-reports'],
};
const ROLE_LABELS: Record<PrimaryRole, Record<string, string>> = {
  admin: { 'my-tasks': 'Projects & Tasks', 'team-workspace': 'Manage Team' },
  developer: { 'team-collab': 'Assigned Projects' },
  intern: { 'team-collab': 'Assigned Projects' },
};

function primaryRoleOf(me: MeResponse | null): PrimaryRole {
  const r = me?.user?.primary_role;
  return r === 'admin' || r === 'intern' ? r : 'developer';
}
function navAllowed(item: NavItem, me: MeResponse | null): boolean {
  if (!me) return false;
  return ROLE_SLUGS[primaryRoleOf(me)].includes(item.slug) && item.allowed(me);
}
function homeOf(me: MeResponse | null): string {
  return me?.user?.dashboard_route || '/my-dashboard';
}

export default function WorkspaceSectionPage() {
  const params = useParams<{ section: string }>();
  const router = useRouter();
  const slug = params.section;
  const activeRoute = NAV_ITEMS.find((x) => x.slug === slug);

  const [session, setSession] = useState<SessionInfo>({ connected: false, local_dev_auth: false, local_users: [] });
  const [me, setMe] = useState<MeResponse | null>(null);
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [reviewCount, setReviewCount] = useState(0);
  const [notifOpen, setNotifOpen] = useState(false);
  const [prefsOpen, setPrefsOpen] = useState(false);
  const [profileMenuOpen, setProfileMenuOpen] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [cmdkOpen, setCmdkOpen] = useState(false);
  const [cmdkQuery, setCmdkQuery] = useState('');
  const [topAtt, setTopAtt] = useState<AttendanceToday | null>(null);
  const [topTick, setTopTick] = useState(0);
  const [topBreakOpen, setTopBreakOpen] = useState(false);
  const [assistantOpen, setAssistantOpen] = useState(false);
  const [darkMode, setDarkMode] = useState(false);
  const [liveOn, setLiveOn] = useState(true);
  const [liveConnected, setLiveConnected] = useState(false);
  const [toasts, setToasts] = useState<Array<{ id: string; title: string; message: string; href?: string }>>([]);
  const [breakPopups, setBreakPopups] = useState<Array<{ id: string; userName: string; roleTag: string; breakType: string; reason: string; at: string }>>([]);
  const [ghHandleInput, setGhHandleInput] = useState('');

  const [authErr, setAuthErr] = useState('');
  const [needPasscode, setNeedPasscode] = useState(false);
  const [loadingSession, setLoadingSession] = useState(true);
  const [now, setNow] = useState(new Date());

  // Preferences & profile state
  const [profName, setProfName] = useState('');
  const [profRoleTitle, setProfRoleTitle] = useState('');
  const [curPw, setCurPw] = useState('');
  const [newPw, setNewPw] = useState('');
  const [prefTz, setPrefTz] = useState('Asia/Kolkata');
  const [prefTaskAlerts, setPrefTaskAlerts] = useState(true);
  const [prefGoalAlerts, setPrefGoalAlerts] = useState(true);
  const [prefMsg, setPrefMsg] = useState('');

  function applyTheme(isDark: boolean) {
    setDarkMode(isDark);
    if (typeof document !== 'undefined') {
      document.documentElement.classList.toggle('dark', isDark);
      try {
        window.localStorage.setItem('qevn_theme', isDark ? 'dark' : 'light');
      } catch {
        // Ignore storage restrictions
      }
    }
  }

  async function toggleDarkMode() {
    const next = !darkMode;
    applyTheme(next);
    if (me) {
      await apiFetch('/me/preferences', {
        method: 'PATCH',
        body: {
          preferences: {
            ...(me.user.preferences || {}),
            theme: next ? 'dark' : 'light',
          },
        },
      }).catch(() => {});
    }
  }

  async function refreshNotifications() {
    try {
      const [list, rev, att] = await Promise.all([
        apiFetch<NotificationItem[]>('/notifications'),
        apiFetch<ReviewSummary>('/reviews/summary').catch(() => ({ total: 0 })),
        apiFetch<AttendanceToday>('/attendance/today').catch(() => null),
      ]);
      setNotifications(Array.isArray(list) ? list : []);
      setReviewCount(rev?.total || 0);
      if (att) {
        setTopAtt(att);
        setTopTick(0);
      }
    } catch {
      // Ignore transient errors
    }
  }

  async function bootstrapAuth() {
    setLoadingSession(true);
    setAuthErr('');
    try {
      const sRes = await fetch('/api/session', { cache: 'no-store' });
      const sJson: SessionInfo = await sRes.json();
      setSession(sJson);
      if (sJson.connected) {
        try {
          const meRes = await apiFetch<MeResponse>('/me');
          setMe(meRes);
          // Redirect to onboarding wizard if profile is incomplete
          if (!meRes.user.onboarding_completed && typeof window !== 'undefined') {
            window.location.replace('/onboarding');
            return;
          }
          setProfName(meRes.user.name || '');
          setProfRoleTitle(meRes.user.role_title || '');
          setGhHandleInput(meRes.user.github_username || '');
          setPrefTz(meRes.user.timezone || 'Asia/Kolkata');
          setPrefTaskAlerts(meRes.user.preferences?.task_alerts !== false);
          setPrefGoalAlerts(meRes.user.preferences?.goal_alerts !== false);
          if (meRes.user.preferences?.theme === 'dark' || meRes.user.preferences?.theme === 'light') {
            applyTheme(meRes.user.preferences.theme === 'dark');
          }
          await refreshNotifications();
        } catch (e: any) {
          setMe(null);
          if (e?.code === 'PASSCODE_REQUIRED') {
            // Verified Google / GitHub / OTP identity with no QEVN account yet: ask for the registration passcode.
            setNeedPasscode(true);
            return;
          }
          setAuthErr(e.message || 'Session expired or invalid. Please sign in again.');
          await fetch('/api/session', { method: 'DELETE' }).catch(() => {});
          setSession((prev) => ({ ...prev, connected: false }));
        }
      } else {
        setMe(null);
      }
    } catch {
      setAuthErr('Could not check session status.');
    } finally {
      setLoadingSession(false);
    }
  }

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem('qevn_theme');
      if (saved === 'dark') applyTheme(true);
    } catch {
      // Ignore storage error
    }
    bootstrapAuth();
    const timer = setInterval(() => setNow(new Date()), 30000);
    const tick = setInterval(() => setTopTick((v) => v + 1), 1000);
    function onKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setCmdkOpen((v) => !v);
      } else if (e.key === 'Escape') {
        setCmdkOpen(false);
        setProfileMenuOpen(false);
        setMobileMenuOpen(false);
      }
    }
    window.addEventListener('keydown', onKey);
    return () => {
      clearInterval(timer);
      clearInterval(tick);
      window.removeEventListener('keydown', onKey);
    };
  }, []);

  // Legacy /my-dashboard → the signed-in user's role dashboard
  useEffect(() => {
    if (me && slug === 'my-dashboard' && me.user.dashboard_route && me.user.dashboard_route !== '/my-dashboard') {
      router.replace(me.user.dashboard_route);
    }
  }, [me, slug, router]);

  // Remember non-sensitive last session & active route for resume on return/re-login
  useEffect(() => {
    if (!me || !activeRoute) return;
    const currentPath = `/${slug}`;
    const hint = {
      name: me.user.name || null,
      email: me.user.email || null,
      avatar_url: me.user.avatar_url || me.user.github_avatar_url || null,
      auth_provider: me.user.auth_provider || null,
      github_username: me.user.github_username || null,
      last_route: currentPath,
      updated_at: new Date().toISOString(),
    };
    try {
      window.localStorage.setItem('qevn_last_account', JSON.stringify(hint));
      const secFlag = window.location.protocol === 'https:' ? '; Secure' : '';
      document.cookie = `qevn_last_hint=${encodeURIComponent(JSON.stringify(hint))}; Path=/; Max-Age=${30 * 86400}; SameSite=Lax${secFlag}`;
    } catch {
      // Ignore storage errors
    }
    if (me.user.preferences?.last_route !== currentPath) {
      apiFetch('/me/preferences', {
        method: 'PATCH',
        body: { preferences: { ...(me.user.preferences || {}), last_route: currentPath } },
      }).catch(() => {});
    }
  }, [me?.user?.user_id, slug, activeRoute]);

  useEffect(() => {
    if (!me || !liveOn) {
      setLiveConnected(false);
      return;
    }
    const es = new EventSource('/api/realtime');
    const pushToast = (title: string, message: string, href?: string) => {
      const id = `${Date.now()}-${Math.random().toString(16).slice(2, 6)}`;
      setToasts((prev) => [...prev.slice(-2), { id, title, message, href }]);
      setTimeout(() => {
        setToasts((prev) => prev.filter((t) => t.id !== id));
      }, 6500);
    };
    const handleEvent = (rawType: string) => (ev: MessageEvent) => {
      let data: any = {};
      try {
        data = JSON.parse(ev.data || '{}');
      } catch {
        data = {};
      }
      if (rawType === 'connected') {
        setLiveConnected(true);
        return;
      }
      if (rawType === 'heartbeat') {
        setLiveConnected(true);
        return;
      }
      window.dispatchEvent(new CustomEvent('qevn:realtime', { detail: { type: rawType, ...data } }));
      if (rawType === 'notification.created' || rawType === 'attendance.break_started' || rawType === 'task.assigned' || rawType === 'task.updated') {
        refreshNotifications();
      }
      const d = data?.data || {};
      if (rawType === 'attendance.break_started' && d.user_id !== me.user.user_id) {
        const isMgrOrAdmin = hasPerm(me, 'attendance', 'approve') || hasPerm(me, 'org', 'view', ['org_wide', 'team', 'department']);
        if (isMgrOrAdmin) {
          const bid = `${Date.now()}-${Math.random().toString(16).slice(2, 6)}`;
          setBreakPopups((prev) => [
            ...prev.slice(-2),
            {
              id: bid,
              userName: d.user_name || 'Teammate',
              roleTag: d.employment_type || 'team',
              breakType: d.break_type || 'break',
              reason: d.reason || 'Break started (posted in Team Chat)',
              at: new Date().toISOString(),
            },
          ]);
        }
        pushToast(`${d.user_name || 'Teammate'} took a break`, d.reason ? `${d.break_type || 'break'}: ${d.reason}` : `${d.break_type || 'break'} break`, '/team-collab');
      } else if (rawType === 'task.assigned' && Array.isArray(d.recipients) && d.recipients.includes(me.user.user_id)) {
        pushToast('New Task Assigned', d.title || 'Check your task queue', d.task_id ? `/my-tasks?task=${d.task_id}` : '/my-tasks');
      } else if (rawType === 'collab.message' && d.author_name && d.author_name !== me.user.name && !d.break_notice && slug !== 'team-collab') {
        pushToast(`${d.author_name} in Team Chat`, `New message in #${d.channel || 'general'}`, '/team-collab');
      } else if (rawType === 'collab.git') {
        pushToast('GitHub Activity Recorded', d.title || 'Repository analytics updated', '/team-collab');
      }
    };
    const tracked = ['connected', 'heartbeat', 'attendance.changed', 'attendance.break_started', 'task.assigned', 'task.updated', 'notification.created', 'collab.message', 'collab.milestone', 'collab.idea', 'collab.file', 'collab.project', 'collab.git'];
    tracked.forEach((evName) => es.addEventListener(evName, handleEvent(evName)));
    es.onerror = () => setLiveConnected(false);
    return () => {
      es.close();
      setLiveConnected(false);
    };
  }, [me?.user?.user_id, liveOn, slug]);

  async function connectLocalUser(userId: string) {
    setAuthErr('');
    try {
      const deviceId = getDeviceId();
      const res = await fetch('/api/session', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Device-Id': deviceId },
        body: JSON.stringify({ mode: 'local', local_user_id: userId, device_id: deviceId }),
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.error || 'Local sign-in failed.');
      await bootstrapAuth();
    } catch (e: any) {
      setAuthErr(e.message || 'Local sign-in failed.');
    }
  }

  async function disconnect() {
    await fetch('/api/auth/sign-out', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => {});
    await fetch('/api/session', { method: 'DELETE' }).catch(() => {});
    setMe(null);
    setNeedPasscode(false);
    setNotifications([]);
    setReviewCount(0);
    setNotifOpen(false);
    setPrefsOpen(false);
    setSession((prev) => ({ ...prev, connected: false }));
    router.replace('/login');
  }

  async function markRead(id: string) {
    await apiFetch(`/notifications/${id}/read`, { method: 'POST' }).catch(() => {});
    refreshNotifications();
  }

  async function markAllRead() {
    await apiFetch('/notifications/read-all', { method: 'POST' }).catch(() => {});
    refreshNotifications();
  }

  async function savePreferences(e: React.FormEvent) {
    e.preventDefault();
    setPrefMsg('');
    try {
      await apiFetch('/me/preferences', {
        method: 'PATCH',
        body: {
          timezone: prefTz,
          preferences: {
            ...(me?.user?.preferences || {}),
            task_alerts: prefTaskAlerts,
            goal_alerts: prefGoalAlerts,
            theme: darkMode ? 'dark' : 'light',
          },
        },
      });
      if (profName.trim() !== (me?.user?.name || '') || profRoleTitle.trim() !== (me?.user?.role_title || '') || newPw.trim()) {
        await apiFetch('/me/profile', {
          method: 'PATCH',
          body: {
            name: profName.trim() || null,
            role_title: profRoleTitle.trim(),
            current_password: curPw || null,
            new_password: newPw.trim() || null,
          },
        });
        setCurPw('');
        setNewPw('');
      }
      setPrefMsg('Profile and preferences saved to PostgreSQL.');
      await bootstrapAuth();
    } catch (e: any) {
      setPrefMsg(e.message);
    }
  }

  if (!activeRoute) {
    return (
      <main className="content">
        <section className="panel">
          <div className="empty">
            <b>Page not found</b>
            <small>That workspace page is not available.</small>
            <Link href="/my-dashboard" className="primary smallbtn" style={{ marginTop: 8 }}>Return to Dashboard</Link>
          </div>
        </section>
      </main>
    );
  }

  if (!loadingSession && !me && needPasscode) {
    return <PasscodeGate onDone={(route) => { window.location.replace(route); }} onSignOut={disconnect} />;
  }

  // Dedicated Stitch Login / Signup Canvas when unauthenticated
  if (!loadingSession && !me) {
    return (
      <AuthExperience
        session={session}
        initialError={authErr}
        onAuthenticated={bootstrapAuth}
      />
    );
  }

  const role = primaryRoleOf(me);
  const home = homeOf(me);
  const labelOf = (item: NavItem) => ROLE_LABELS[role][item.slug] || item.label;
  const visibleNav = me ? NAV_ITEMS.filter((item) => navAllowed(item, me)) : [];
  const personalNav = visibleNav.filter((x) => x.group === 'personal');
  const manageNav = visibleNav.filter((x) => x.group === 'manage');
  const unreadCount = notifications.filter((n) => !n.read_at).length;
  const userTz = me?.user?.timezone || undefined;
  const isAllowed = me ? navAllowed(activeRoute, me) : false;
  const firstName = me?.user?.name ? me.user.name.split(' ')[0] : '';

  return (
    <div className="shell">
      <div
        className={`sidebar-backdrop ${mobileMenuOpen ? 'open' : ''}`}
        onClick={() => setMobileMenuOpen(false)}
        aria-hidden="true"
      />
      <aside className={`sidebar ${mobileMenuOpen ? 'mobile-open' : ''}`}>
        <div className="sidebar-brand-row">
          <Link href={home} style={{ textDecoration: 'none' }} onClick={() => setMobileMenuOpen(false)}>
            <QevnBrand variant="sidebar" />
          </Link>
          <button
            type="button"
            className="cmdk-trigger"
            onClick={() => { setCmdkOpen(true); setCmdkQuery(''); }}
            title="Open Command Palette (Ctrl/Cmd + K)"
            aria-label="Open command palette"
          >
            ⌘K
          </button>
        </div>

        <div className="org">
          <span>{me?.user?.org_name || 'QEVN Organization'}</span>
        </div>

        <div className="navlabel">Personal</div>
        <nav aria-label="Personal navigation">
          {personalNav.map((item) => (
            <Link key={item.slug} href={`/${item.slug}`} className={slug === item.slug ? 'active' : ''} onClick={() => setMobileMenuOpen(false)}>
              <span className="nav-left">
                <NavIcon slug={item.slug} />
                <span>{labelOf(item).replace(/^My /, '')}</span>
              </span>
            </Link>
          ))}
        </nav>

        {manageNav.length > 0 && (
          <>
            <div className="navlabel">Manage</div>
            <nav aria-label="Management navigation">
              {manageNav.map((item) => (
                <Link key={item.slug} href={`/${item.slug}`} className={slug === item.slug ? 'active' : ''} onClick={() => setMobileMenuOpen(false)}>
                  <span className="nav-left">
                    <NavIcon slug={item.slug} />
                    <span>{labelOf(item).replace(' & Responsibility Library', '').replace(' Administration', ' Admin').replace(' & Organization', '').replace('Performance ', '').replace(' Workspace', '').replace(' Inbox', 's')}</span>
                  </span>
                  {item.slug === 'review-inbox' && reviewCount > 0 && (
                    <span className="nav-count" aria-label={`${reviewCount} items pending review`}>{reviewCount}</span>
                  )}
                </Link>
              ))}
            </nav>
          </>
        )}

        <div className="sidebottom">
          <div className="avatar">
            {me?.user?.avatar_url ? <img src={me.user.avatar_url} alt={me.user.name || 'User'} className="avatar-img" /> : (me ? initials(me.user.name) : '?')}
          </div>
          <Link
            href="/profile"
            onClick={() => setMobileMenuOpen(false)}
            style={{ textDecoration: 'none', flex: 1, minWidth: 0 }}
          >
            <div className="profile">
              <b>{me ? me.user.name || me.user.email : 'Connecting...'}</b>
              <small>{me?.user?.github_username ? `@${me.user.github_username}` : (me ? `${me.user.role_title || me.user.roles?.[0] || 'Member'}` : '')}</small>
            </div>
          </Link>
          {me && (
            <button className="dots" title="Profile settings" aria-label="Profile settings" onClick={() => setPrefsOpen(true)}>
              <span className="material-symbols-outlined" style={{ fontSize: 16 }} aria-hidden="true">settings</span>
            </button>
          )}
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <div className="crumb">
            <button
              type="button"
              className="iconbtn mobile-menu-trigger"
              onClick={() => setMobileMenuOpen((v) => !v)}
              aria-label="Open navigation menu"
            >
              <span className="material-symbols-outlined" style={{ fontSize: 19 }} aria-hidden="true">menu</span>
            </button>
            <span style={{ whiteSpace: 'nowrap' }}>QEVN OS</span>
            <span aria-hidden="true">/</span>
            <strong>{labelOf(activeRoute)}</strong>
            {me && (
              <button
                type="button"
                className="live-pill"
                style={{ marginLeft: 4 }}
                onClick={() => setLiveOn((v) => !v)}
                title="Toggle real-time workspace updates"
              >
                <span className={`live-dot ${liveOn && liveConnected ? 'active' : 'paused'}`} />
                <span>{liveOn ? (liveConnected ? 'Live sync' : 'Connecting…') : 'Live paused'}</span>
              </button>
            )}
          </div>
          <div className="headright">
            {me && session.local_dev_auth && session.local_users.length > 1 && (
              <select
                aria-label="Switch local user"
                value={me.user.user_id}
                onChange={(e) => connectLocalUser(e.target.value)}
                className="persona-switch"
              >
                {session.local_users.map((u) => (
                  <option key={u.id} value={u.id}>
                    Switch: {u.name} ({u.roles[0] || 'User'})
                  </option>
                ))}
              </select>
            )}

            {me && topAtt && (() => {
              const running = topAtt.current_segment_kind === 'work';      // an open work segment — false once the target is met (unless overtime)
              return (
                <div className="top-timer-pill" title="Live server-authoritative workday timer">
                  <span className={`live-dot ${running ? 'active' : 'paused'}`} />
                  <span>
                    {fmtSeconds((topAtt.net_seconds || 0) + (running ? topTick : 0))}
                    <span className="timer-target-label" style={{ color: 'var(--muted)' }}> / {Math.round((topAtt.target_seconds || 21600) / 3600)}h</span>
                    {topAtt.state === 'target_met' && !running && <span className="pill" style={{ marginLeft: 6 }}>Target met</span>}
                  </span>
                  {running ? (
                    <button type="button" className="top-timer-btn" onClick={() => setTopBreakOpen(true)}>Take Break</button>
                  ) : (
                    <Link href="/my-attendance" className="top-timer-btn" style={{ textDecoration: 'none' }}>Timer</Link>
                  )}
                </div>
              );
            })()}

            <button
              type="button"
              className="iconbtn"
              title="Notifications"
              aria-label="Notifications"
              aria-expanded={notifOpen}
              onClick={() => {
                if (!me) return;
                setNotifOpen((v) => !v);
                setProfileMenuOpen(false);
                refreshNotifications();
              }}
            >
              <span className="material-symbols-outlined" aria-hidden="true">notifications</span>
              {unreadCount > 0 && <span className="badge-dot">{unreadCount}</span>}
            </button>

            {me && (
              <button
                type="button"
                className="ask-qevn-btn"
                onClick={() => setAssistantOpen(true)}
                aria-label="Open QEVN Assistant"
              >
                <span className="material-symbols-outlined" aria-hidden="true" style={{ fontSize: 16 }}>auto_awesome</span>
                <span className="ask-label">Ask QEVN</span>
              </button>
            )}

            <button
              type="button"
              className="iconbtn"
              onClick={toggleDarkMode}
              title={darkMode ? 'Switch to light mode' : 'Switch to dark mode'}
              aria-label={darkMode ? 'Switch to light mode' : 'Switch to dark mode'}
            >
              <span className="material-symbols-outlined" aria-hidden="true">{darkMode ? 'light_mode' : 'contrast'}</span>
            </button>

            <div style={{ position: 'relative' }}>
              <button
                type="button"
                className="profile-trigger-btn"
                onClick={() => {
                  if (!me) return;
                  setProfileMenuOpen((v) => !v);
                  setNotifOpen(false);
                }}
                aria-expanded={profileMenuOpen}
                aria-label="Profile menu"
              >
                <span className="avatar" style={{ width: 26, height: 26, fontSize: 10.5 }}>
                  {me?.user?.avatar_url ? <img src={me.user.avatar_url} alt={me.user.name || 'User'} className="avatar-img" /> : (me ? initials(me.user.name) : '?')}
                </span>
                <span className="ask-label">{firstName || 'Profile'}</span>
                <span className="material-symbols-outlined" style={{ fontSize: 15, color: 'var(--muted)' }} aria-hidden="true">expand_more</span>
              </button>

              {profileMenuOpen && me && (
                <div className="profile-popover" role="menu">
                  <div style={{ padding: '6px 10px 8px', borderBottom: '1px solid var(--line)', marginBottom: 4 }}>
                    <div style={{ fontWeight: 700, fontSize: 13 }}>{me.user.name}</div>
                    <div className="mono" style={{ fontSize: 11, color: 'var(--muted)' }}>{me.user.github_username ? `@${me.user.github_username} · ` : ''}{me.user.roles?.[0] || 'member'}</div>
                  </div>
                  <Link href="/profile" className="profile-pop-item" onClick={() => setProfileMenuOpen(false)}>
                    <span className="material-symbols-outlined" style={{ fontSize: 17 }}>person</span>
                    <span>Profile &amp; GitHub OAuth</span>
                  </Link>
                  <Link href="/my-attendance" className="profile-pop-item" onClick={() => setProfileMenuOpen(false)}>
                    <span className="material-symbols-outlined" style={{ fontSize: 17 }}>schedule</span>
                    <span>Attendance &amp; Timer</span>
                  </Link>
                  <button type="button" className="profile-pop-item" onClick={() => { setProfileMenuOpen(false); setPrefsOpen(true); }}>
                    <span className="material-symbols-outlined" style={{ fontSize: 17 }}>tune</span>
                    <span>Quick Preferences</span>
                  </button>
                  <button type="button" className="profile-pop-item" style={{ color: 'var(--red-ink)' }} onClick={() => { setProfileMenuOpen(false); disconnect(); }}>
                    <span className="material-symbols-outlined" style={{ fontSize: 17 }}>logout</span>
                    <span>Sign out</span>
                  </button>
                </div>
              )}
            </div>

            {notifOpen && me && (
              <div className="notif-pop" role="dialog" aria-label="Notifications">
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
                  <strong>Notifications ({unreadCount} new)</strong>
                  <div className="btn-row">
                    {unreadCount > 0 && <button className="ghost smallbtn" onClick={markAllRead}>Mark all read</button>}
                    <button className="ghost smallbtn" onClick={() => setNotifOpen(false)} aria-label="Close notifications">×</button>
                  </div>
                </div>
                {notifications.length === 0 ? (
                  <p style={{ color: 'var(--muted)', fontSize: 12.5 }}>No notifications yet.</p>
                ) : (
                  notifications.slice(0, 20).map((n) => (
                    <div key={n.id} className={`notif-item ${!n.read_at ? 'unread' : ''}`}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                        <strong style={{ fontSize: 12.5 }}>{n.payload?.title || n.event.replaceAll('.', ' ')}</strong>
                        {!n.read_at && (
                          <button className="ghost smallbtn" style={{ padding: '2px 8px', minHeight: 24 }} onClick={() => markRead(n.id)}>
                            Mark read
                          </button>
                        )}
                      </div>
                      <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                        {n.payload?.message || n.payload?.kpi_name || n.payload?.format || JSON.stringify(n.payload)}
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6, marginTop: 2 }}>
                        <small style={{ color: 'var(--muted)', fontSize: 11 }}>{fmtDateTime(n.created_at, userTz)}</small>
                        {n.payload?.task_id ? (
                          <Link href={`/my-tasks?task=${n.payload.task_id}`} className="more" style={{ fontSize: 11.5 }} onClick={() => setNotifOpen(false)}>Open task →</Link>
                        ) : n.event === 'attendance.break_started' ? (
                          <Link href="/team-workspace" className="more" style={{ fontSize: 11.5 }} onClick={() => setNotifOpen(false)}>Team attendance →</Link>
                        ) : n.payload?.project_id ? (
                          <Link href="/team-collab" className="more" style={{ fontSize: 11.5 }} onClick={() => setNotifOpen(false)}>Open Collab →</Link>
                        ) : null}
                      </div>
                    </div>
                  ))
                )}
              </div>
            )}
          </div>
        </header>

        <div className="content page-enter">
          <section className="greeting">
            <div>
              <div className="eyebrow">
                {now.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric', timeZone: userTz }).toUpperCase()}
              </div>
              <h1>
                {slug.endsWith('-dashboard')
                  ? me
                    ? `Good day${firstName ? `, ${firstName}` : ''}`
                    : 'Welcome to Qevn'
                  : labelOf(activeRoute)}
              </h1>
              <p>{activeRoute.subtitle}</p>
            </div>
            {me && (
              <div className="btn-row">
                {me.user.roles?.map((r) => (
                  <span key={r} className="pill">{r}</span>
                ))}
              </div>
            )}
          </section>

          {authErr && (
            <div className="errorbox" role="alert">
              <span>{authErr}</span>
              <button onClick={() => setAuthErr('')} aria-label="Dismiss">×</button>
            </div>
          )}

          {loadingSession ? (
            <div className="dash-hero-grid" aria-busy="true">
              <div className="skel-card" style={{ height: 260 }} />
              <div className="skel-card" style={{ height: 260 }} />
            </div>
          ) : !me ? null : !isAllowed ? (
            <section className="panel">
              <div className="empty">
                <b>403 — Access Restricted</b>
                <small>Your current role grants ({me.user.roles?.join(', ') || 'none'}) do not permit access to {labelOf(activeRoute)}.</small>
                <Link href={home} className="primary smallbtn" style={{ marginTop: 8 }}>Return to Dashboard</Link>
              </div>
            </section>
          ) : (
            <>
              {slug === 'system-settings' && <SystemSettingsView me={me} />}
              {slug === 'admin-dashboard' && <DashboardView variant="admin" me={me} notifications={notifications} onRefreshShell={refreshNotifications} />}
              {slug === 'developer-dashboard' && <DashboardView variant="developer" me={me} notifications={notifications} onRefreshShell={refreshNotifications} />}
              {slug === 'intern-dashboard' && <DashboardView variant="intern" me={me} notifications={notifications} onRefreshShell={refreshNotifications} />}
              {slug === 'my-dashboard' && <DashboardView me={me} notifications={notifications} onRefreshShell={refreshNotifications} />}
              {slug === 'my-tasks' && <TasksView me={me} />}
              {slug === 'my-goals' && <GoalsView me={me} />}
              {slug === 'my-attendance' && <AttendanceView me={me} />}
              {slug === 'team-collab' && <TeamCollabView me={me} onRefreshShell={refreshNotifications} />}
              {slug === 'my-reports' && <MyReportsView me={me} />}
              {slug === 'team-workspace' && <TeamWorkspaceView me={me} />}
              {slug === 'review-inbox' && <ReviewInboxView me={me} />}
              {slug === 'people-organization' && <PeopleOrgView me={me} />}
              {slug === 'role-library' && <RoleLibraryView me={me} />}
              {slug === 'performance-cycles' && <PerformanceCyclesView me={me} />}
              {slug === 'attendance-administration' && <AttendanceAdminView me={me} />}
              {slug === 'reports-audit' && <ReportsAuditView me={me} />}
            </>
          )}
        </div>

        <footer className="workfoot">
          <span>Qevn · Clarity. Execution. Growth.</span>
          <span>PostgreSQL & Server Time Authoritative</span>
        </footer>
      </main>

      {/* Mobile 4-Tab Bottom Navigation Bar (Stitch) */}
      {me && (
        <nav aria-label="Mobile navigation" className="mobile-nav">
          {visibleNav.slice(0, 3).map((item) => (
            <Link key={item.slug} href={`/${item.slug}`} className={slug === item.slug ? 'active' : ''}>
              <NavIcon slug={item.slug} />
              <span>{item.shortLabel}</span>
            </Link>
          ))}
          <Link href="/profile">
            <span className="material-symbols-outlined" style={{ fontSize: 18 }} aria-hidden="true">person</span>
            <span>Profile</span>
          </Link>
        </nav>
      )}

      {topBreakOpen && (
        <BreakReasonModal
          breakTypes={topAtt?.policy?.break_types}
          onClose={() => setTopBreakOpen(false)}
          onStarted={async (next, reason, breakType) => {
            setTopAtt(next);
            setTopTick(0);
            setTopBreakOpen(false);
            await refreshNotifications();
            setToasts((prev) => [
              ...prev.slice(-2),
              { id: `${Date.now()}`, title: 'Break Started', message: `${breakType}: ${reason}`, href: '/my-attendance' },
            ]);
          }}
        />
      )}

      {cmdkOpen && me && (
        <div className="cmdk-backdrop" onClick={() => setCmdkOpen(false)}>
          <div className="cmdk-dialog" role="dialog" aria-modal="true" aria-label="Command palette" onClick={(e) => e.stopPropagation()}>
            <div style={{ padding: '12px 14px', borderBottom: '1px solid var(--line)', display: 'flex', alignItems: 'center', gap: 10 }}>
              <span className="material-symbols-outlined" style={{ fontSize: 18, color: 'var(--muted)' }}>search</span>
              <input
                autoFocus
                value={cmdkQuery}
                onChange={(e) => setCmdkQuery(e.target.value)}
                placeholder="Jump to view, profile, or action..."
                style={{ flex: 1, border: 0, background: 'transparent', color: 'var(--ink)', fontSize: 14, outline: 'none' }}
              />
              <span className="mono" style={{ fontSize: 11, color: 'var(--muted)' }}>ESC</span>
            </div>
            <div style={{ maxHeight: 320, overflowY: 'auto', padding: '6px 0' }}>
              {visibleNav
                .filter((item) => !cmdkQuery.trim() || labelOf(item).toLowerCase().includes(cmdkQuery.toLowerCase()) || item.slug.includes(cmdkQuery.toLowerCase()))
                .map((item) => (
                  <button
                    key={item.slug}
                    type="button"
                    className="cmdk-item"
                    onClick={() => { setCmdkOpen(false); router.push(`/${item.slug}`); }}
                  >
                    <span>{labelOf(item)}</span>
                    <span className="mono" style={{ fontSize: 11, color: 'var(--muted)' }}>/{item.slug}</span>
                  </button>
                ))}
              <button type="button" className="cmdk-item" onClick={() => { setCmdkOpen(false); router.push('/profile'); }}>
                <span>Profile &amp; GitHub OAuth</span>
                <span className="mono" style={{ fontSize: 11, color: 'var(--muted)' }}>/profile</span>
              </button>
              <button type="button" className="cmdk-item" onClick={() => { setCmdkOpen(false); setAssistantOpen(true); }}>
                <span>Open Ask QEVN Copilot</span>
                <span className="mono" style={{ fontSize: 11, color: 'var(--muted)' }}>AI RAG</span>
              </button>
              <button type="button" className="cmdk-item" onClick={() => { setCmdkOpen(false); toggleDarkMode(); }}>
                <span>Toggle {darkMode ? 'Light' : 'Dark'} Theme</span>
                <span className="mono" style={{ fontSize: 11, color: 'var(--muted)' }}>Theme</span>
              </button>
            </div>
          </div>
        </div>
      )}

      {breakPopups.length > 0 && (
        <div className="break-popup-banner" role="alertdialog" aria-label="Team Break Notification">
          {breakPopups.slice(-1).map((bp) => (
            <div key={bp.id} style={{ display: 'grid', gap: 8 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span className="pill warn">Break Alert</span>
                  <strong style={{ fontSize: 13.5, color: 'var(--green)' }}>{bp.userName}</strong>
                  <span className="role-chip-sm">{bp.roleTag}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setBreakPopups((prev) => prev.filter((x) => x.id !== bp.id))}
                  style={{ border: 0, background: 'none', color: 'var(--muted)', cursor: 'pointer', fontSize: 16 }}
                  aria-label="Dismiss break alert"
                >
                  ×
                </button>
              </div>
              <div style={{ fontSize: 13, color: 'var(--ink)' }}>
                Started a <strong>{bp.breakType}</strong> break: “{bp.reason}”
              </div>
              <div className="btn-row">
                <Link href="/team-collab" className="primary smallbtn" onClick={() => setBreakPopups((prev) => prev.filter((x) => x.id !== bp.id))}>
                  Open Team Chat
                </Link>
                <Link href="/team-workspace" className="secondary smallbtn" onClick={() => setBreakPopups((prev) => prev.filter((x) => x.id !== bp.id))}>
                  View Attendance
                </Link>
                <button type="button" className="ghost smallbtn" onClick={() => setBreakPopups((prev) => prev.filter((x) => x.id !== bp.id))}>
                  Acknowledge
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {toasts.length > 0 && (
        <div className="toast-stack" aria-live="polite">
          {toasts.map((t) => (
            <div key={t.id} className="toast-card">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <strong style={{ fontSize: 12.5, color: 'var(--green)' }}>{t.title}</strong>
                <button
                  type="button"
                  onClick={() => setToasts((prev) => prev.filter((x) => x.id !== t.id))}
                  style={{ border: 0, background: 'none', color: 'var(--muted)', cursor: 'pointer', fontSize: 15, lineHeight: 1 }}
                  aria-label="Dismiss alert"
                >
                  ×
                </button>
              </div>
              <div style={{ fontSize: 12, color: 'var(--muted)' }}>{t.message}</div>
              {t.href && (
                <Link href={t.href} className="more" style={{ fontSize: 11.5 }} onClick={() => setToasts((prev) => prev.filter((x) => x.id !== t.id))}>
                  View details →
                </Link>
              )}
            </div>
          ))}
        </div>
      )}

      {assistantOpen && me && (
        <div
          className="assistant-backdrop"
          onClick={() => setAssistantOpen(false)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') setAssistantOpen(false);
          }}
        >
          <aside
            className="assistant-drawer"
            role="dialog"
            aria-modal="true"
            aria-label="QEVN Workspace Assistant"
            onClick={(e) => e.stopPropagation()}
          >
            <div
              className="assistant-head"
              style={{
                background: 'linear-gradient(135deg, #0F3D2E 0%, #144D3B 100%)',
                color: '#FFFFFF',
                borderBottom: '1px solid rgba(180,247,110,0.22)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <span
                  style={{
                    width: 30,
                    height: 30,
                    borderRadius: 9,
                    background: 'var(--brand-lime)',
                    color: '#0D1F18',
                    display: 'grid',
                    placeItems: 'center',
                  }}
                >
                  <span className="material-symbols-outlined" style={{ fontSize: 18 }} aria-hidden="true">auto_awesome</span>
                </span>
                <div>
                  <strong style={{ fontSize: 14, color: '#FFFFFF', display: 'block' }}>Ask QEVN Copilot</strong>
                  <small style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.74)' }}>RAG + live PostgreSQL · RBAC-scoped</small>
                </div>
              </div>
              <button
                type="button"
                className="smallbtn"
                onClick={() => setAssistantOpen(false)}
                style={{
                  background: 'rgba(255,255,255,0.1)',
                  color: '#FFFFFF',
                  border: '1px solid rgba(255,255,255,0.2)',
                  borderRadius: 8,
                  padding: '0 10px',
                  cursor: 'pointer',
                }}
              >
                Esc ×
              </button>
            </div>
            <AssistantPanel timezone={userTz} onNavigate={() => setAssistantOpen(false)} />
          </aside>
        </div>
      )}

      {prefsOpen && me && (
        <div className="modalback" onClick={() => setPrefsOpen(false)}>
          <section className="panel modal" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
            <div className="panelhead">
              <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                <div className="avatar" style={{ width: 46, height: 46 }}>
                  {me.user.avatar_url ? <img src={me.user.avatar_url} alt={me.user.name || 'User'} className="avatar-img" /> : initials(me.user.name)}
                </div>
                <div>
                  <h2>Profile & Account</h2>
                  <p>{me.user.email} · Provider: <strong>{me.user.auth_provider || 'local'}</strong> · Roles: {me.user.roles?.join(', ') || 'None'}</p>
                </div>
              </div>
              <button className="secondary smallbtn" onClick={() => setPrefsOpen(false)}>Close</button>
            </div>
            {prefMsg && <div className="hint">{prefMsg}</div>}
            <form className="formgrid" onSubmit={savePreferences}>
              <label>Full Name
                <input value={profName} onChange={(e) => setProfName(e.target.value)} required minLength={2} />
              </label>
              <label>Role Title
                <input value={profRoleTitle} onChange={(e) => setProfRoleTitle(e.target.value)} placeholder="e.g. People Ops Lead" />
              </label>
              <label className="full">Display & Workday Timezone (IANA)
                <input value={prefTz} onChange={(e) => setPrefTz(e.target.value)} placeholder="Asia/Kolkata" />
              </label>
              {me.user.has_password && (
                <label>Current Password (only to change)
                  <input type="password" value={curPw} onChange={(e) => setCurPw(e.target.value)} placeholder="Current password" />
                </label>
              )}
              <label className={me.user.has_password ? '' : 'full'}>
                {me.user.has_password ? 'New Password (optional)' : 'Set Password for Email Login (optional, min 8 chars)'}
                <input type="password" value={newPw} onChange={(e) => setNewPw(e.target.value)} placeholder="Min 8 characters" minLength={8} />
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <input type="checkbox" checked={prefTaskAlerts} onChange={(e) => setPrefTaskAlerts(e.target.checked)} />
                Task assignment & review alerts
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <input type="checkbox" checked={prefGoalAlerts} onChange={(e) => setPrefGoalAlerts(e.target.checked)} />
                KPI & smart nudge alerts
              </label>
              <div className="full" style={{ fontSize: 12, color: 'var(--muted)' }}>
                Note: Critical security, policy, and attendance exception notices remain mandatory.
              </div>
              <button className="primary">Save Profile &amp; Preferences</button>
            </form>

            <div style={{ marginTop: 16, paddingTop: 14, borderTop: '1px solid var(--line)', display: 'grid', gap: 10 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <div>
                  <strong style={{ fontSize: 13 }}>GitHub Account Connection</strong>
                  <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                    {me.user.github_username
                      ? `Connected as @${me.user.github_username} — commits & PRs map directly to your analytics.`
                      : 'Link your GitHub handle to track commits, pushes, and pull requests across projects.'}
                  </div>
                </div>
                {me.user.github_username && (
                  <button
                    type="button"
                    className="secondary smallbtn"
                    onClick={async () => {
                      await apiFetch('/me/github', { method: 'DELETE' }).catch(() => {});
                      setGhHandleInput('');
                      await bootstrapAuth();
                    }}
                  >
                    Disconnect
                  </button>
                )}
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                <input
                  value={ghHandleInput}
                  onChange={(e) => setGhHandleInput(e.target.value)}
                  placeholder="GitHub username (e.g. octocat)"
                  style={{ flex: 1, border: '1px solid var(--line)', borderRadius: 8, padding: '8px 12px', background: 'var(--surface)', color: 'var(--ink)' }}
                />
                <button
                  type="button"
                  className="secondary smallbtn"
                  disabled={!ghHandleInput.trim()}
                  onClick={async () => {
                    try {
                      await apiFetch('/me/github', { method: 'PATCH', body: { github_username: ghHandleInput.trim() } });
                      setPrefMsg('GitHub account connected.');
                      await bootstrapAuth();
                    } catch (err: any) {
                      setPrefMsg(err.message);
                    }
                  }}
                >
                  {me.user.github_username ? 'Update GitHub' : 'Connect GitHub'}
                </button>
              </div>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
