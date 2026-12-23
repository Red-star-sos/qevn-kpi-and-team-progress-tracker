'use client';
import Link from 'next/link';
import { Fragment, useEffect, useState } from 'react';
import { apiFetch, ApiError, fmtDateTime, fmtSeconds, fmtShortHours, getDeviceId, hasPerm, statusLabel } from '../../lib/api';
import type { AttendanceToday, DashboardSummary, GitDayPoint, GithubAnalyticsResponse, GithubRepoPreviewResponse, HealthReportResponse, InternGitSummary, LivePulseResponse, MeResponse, NotificationItem, TaskItem } from '../../lib/types';
import GithubRepoPreviewCard from '../GithubRepoPreviewCard';
import BreakReasonModal from '../BreakReasonModal';
import ForecastDrawer from '../ForecastDrawer';
import StatusChip from '../StatusChip';
import TaskCreateModal from '../TaskCreateModal';
import TaskDetailModal from '../TaskDetailModal';
import { AdminExtras, MemberExtras } from '../RoleDashboardExtras';

type Props = {
  me: MeResponse | null;
  notifications: NotificationItem[];
  onRefreshShell: () => void;
  variant?: 'admin' | 'developer' | 'intern';
};

function GitComboSvgChart({ series }: { series: GitDayPoint[] }) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  if (!series || series.length === 0) {
    return <div className="empty"><b>No GitHub commits or pushes recorded in this window.</b></div>;
  }
  const width = 620;
  const height = 220;
  const padL = 28;
  const padR = 14;
  const padT = 18;
  const padB = 30;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;
  const maxVal = Math.max(4, ...series.map((d) => Math.max(d.commits + d.pushes + d.pulls, d.total)));
  const colW = plotW / Math.max(1, series.length);
  const stackW = Math.min(24, Math.max(10, colW * 0.48));

  const linePts = series.map((d, i) => ({
    x: padL + i * colW + colW / 2,
    y: padT + plotH - (d.total / maxVal) * plotH,
  }));
  const smoothPath = linePts.reduce((acc, p, idx, arr) => {
    if (idx === 0) return `M ${p.x.toFixed(1)},${p.y.toFixed(1)}`;
    const prev = arr[idx - 1];
    const cx = ((prev.x + p.x) / 2).toFixed(1);
    return `${acc} C ${cx},${prev.y.toFixed(1)} ${cx},${p.y.toFixed(1)} ${p.x.toFixed(1)},${p.y.toFixed(1)}`;
  }, '');

  const active = hoverIdx !== null && series[hoverIdx] ? series[hoverIdx] : series[series.length - 1];

  return (
    <div style={{ display: 'grid', gap: 8 }}>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="gh-svg-chart"
        role="img"
        aria-label="GitHub commits, pushes, and pull requests trend graph"
        onMouseLeave={() => setHoverIdx(null)}
      >
        {[0, 0.25, 0.5, 0.75, 1].map((frac) => {
          const y = padT + plotH * (1 - frac);
          const label = Math.round(maxVal * frac);
          return (
            <g key={frac}>
              <line x1={padL} y1={y} x2={width - padR} y2={y} stroke="var(--line)" strokeDasharray={frac === 0 ? undefined : '3 3'} />
              <text x={padL - 6} y={y + 4} textAnchor="end" fontSize="10" fill="var(--muted)" fontFamily="JetBrains Mono, monospace">
                {label}
              </text>
            </g>
          );
        })}

        {hoverIdx !== null && linePts[hoverIdx] && (
          <line
            x1={linePts[hoverIdx].x}
            y1={padT}
            x2={linePts[hoverIdx].x}
            y2={padT + plotH}
            stroke="var(--green)"
            strokeWidth="1"
            strokeDasharray="3 3"
            opacity="0.45"
          />
        )}

        {series.map((d, i) => {
          const cx = padL + i * colW + colW / 2;
          const x = cx - stackW / 2;
          const base = padT + plotH;
          const totalStack = Math.max(0, d.commits + d.pushes + d.pulls);
          const hC = (d.commits / maxVal) * plotH;
          const hP = (d.pushes / maxVal) * plotH;
          const hPr = (d.pulls / maxVal) * plotH;
          const yC = base - hC;
          const yP = yC - hP;
          const yPr = yP - hPr;
          const isActive = hoverIdx === i;
          return (
            <g
              key={d.day}
              style={{ cursor: 'pointer', opacity: hoverIdx === null || isActive ? 1 : 0.68 }}
              onMouseEnter={() => setHoverIdx(i)}
            >
              <rect x={padL + i * colW} y={padT} width={colW} height={plotH + padB} fill="transparent" />
              {d.commits > 0 && <rect x={x} y={yC} width={stackW} height={Math.max(2, hC)} rx="3" fill="#0F3D2E" />}
              {d.pushes > 0 && <rect x={x} y={yP} width={stackW} height={Math.max(2, hP)} rx="2" fill="#B4F76E" />}
              {d.pulls > 0 && <rect x={x} y={yPr} width={stackW} height={Math.max(2, hPr)} rx="2" fill="#D97706" />}
              {totalStack === 0 && <rect x={x} y={base - 2} width={stackW} height={2} rx="1" fill="var(--line)" />}
              {(series.length <= 10 || i % 2 === 0 || i === series.length - 1) && (
                <text
                  x={cx}
                  y={height - 8}
                  textAnchor="middle"
                  fontSize="10"
                  fill={isActive ? 'var(--ink)' : 'var(--muted)'}
                  fontWeight={isActive ? 700 : 500}
                >
                  {d.label}
                </text>
              )}
            </g>
          );
        })}

        {series.length > 1 && (
          <path fill="none" stroke="#15803D" strokeWidth="2.2" strokeLinecap="round" d={smoothPath} opacity="0.88" />
        )}
        {linePts.map((pt, i) => (
          <circle
            key={`pt-${series[i].day}`}
            cx={pt.x}
            cy={pt.y}
            r={hoverIdx === i ? 4.8 : 3.2}
            fill={hoverIdx === i ? '#B4F76E' : '#15803D'}
            stroke="#0F3D2E"
            strokeWidth="1.5"
            style={{ pointerEvents: 'none' }}
          />
        ))}
      </svg>
      {active && (
        <div className="gh-tooltip-bar">
          <span>
            <strong>{active.label} ({active.day})</strong> · {active.commits} commits · {active.pushes} pushes · {active.pulls} PRs
          </span>
          <span className="mono">
            <span className="intern-diff-add">+{active.additions}</span>{' '}
            <span className="intern-diff-del">-{active.deletions}</span>
          </span>
        </div>
      )}
    </div>
  );
}

function DonutSplitChart({ commits, pushes, pulls }: { commits: number; pushes: number; pulls: number }) {
  const total = commits + pushes + pulls;
  const r = 46;
  const circ = 2 * Math.PI * r;
  const segs = [
    { label: 'Commits', val: commits, color: '#0F3D2E' },
    { label: 'Pushes', val: pushes, color: '#74B900' },
    { label: 'Pull Requests', val: pulls, color: '#D97706' },
  ];
  let acc = 0;
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 18, flexWrap: 'wrap' }}>
      <div style={{ position: 'relative', width: 120, height: 120, flexShrink: 0 }}>
        <svg viewBox="0 0 120 120" style={{ width: '100%', height: '100%', transform: 'rotate(-90deg)' }}>
          <circle cx="60" cy="60" r={r} fill="none" stroke="var(--surface-muted)" strokeWidth="14" />
          {total > 0 && segs.map((s) => {
            const len = (s.val / total) * circ;
            const dash = `${len.toFixed(1)} ${(circ - len).toFixed(1)}`;
            const offset = -acc;
            acc += len;
            return s.val > 0 ? (
              <circle key={s.label} cx="60" cy="60" r={r} fill="none" stroke={s.color} strokeWidth="14" strokeDasharray={dash} strokeDashoffset={offset} />
            ) : null;
          })}
        </svg>
        <div style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', textAlign: 'center' }}>
          <strong style={{ fontSize: 21, lineHeight: 1.1, color: 'var(--green)' }}>{total}</strong>
          <small style={{ fontSize: 10.5, color: 'var(--muted)' }}>Git Events</small>
        </div>
      </div>
      <div style={{ display: 'grid', gap: 6, flex: 1, minWidth: 140 }}>
        {segs.map((s) => (
          <div key={s.label} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 12.5 }}>
            <span><span className="gh-legend-dot" style={{ background: s.color }} />{s.label}</span>
            <strong className="mono">{s.val}</strong>
          </div>
        ))}
      </div>
    </div>
  );
}

function Sparkline({ points }: { points?: number[] }) {
  if (!points || points.length === 0) return <span className="muted" style={{ fontSize: 11, flexShrink: 0 }}>No trend data yet</span>;
  const arr = points.length >= 2 ? points : [points[0], points[0]];
  const min = Math.min(...arr);
  const max = Math.max(...arr);
  const span = max - min || 1;
  const d = arr
    .map((v, i) => {
      const x = 4 + (i / Math.max(1, arr.length - 1)) * 88;
      const y = 32 - ((v - min) / span) * 22;
      return `${i === 0 ? 'M' : 'L'}${x.toFixed(1)} ${y.toFixed(1)}`;
    })
    .join(' ');
  return (
    <svg style={{ width: 96, height: 40, color: 'var(--mid-green)', flexShrink: 0 }} viewBox="0 0 96 40" fill="none" aria-hidden="true">
      <path d={d} stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export default function DashboardView({ me, notifications, onRefreshShell, variant }: Props) {
  const [tab, setTab] = useState<'my' | 'org'>(variant === 'admin' ? 'org' : 'my');
  const [today, setToday] = useState<AttendanceToday | null>(null);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [cycles, setCycles] = useState<any[]>([]);
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [health, setHealth] = useState<HealthReportResponse | null>(null);
  const [forecastAssId, setForecastAssId] = useState<string | null>(null);
  const [reviewCount, setReviewCount] = useState<number | null>(null);
  const [exceptions, setExceptions] = useState<any>(null);
  const [orgData, setOrgData] = useState<any>(null);
  const [pulse, setPulse] = useState<LivePulseResponse | null>(null);
  const [ghData, setGhData] = useState<GithubAnalyticsResponse | null>(null);
  const [ghDays, setGhDays] = useState<7 | 14>(7);
  const [ghRepoFilter, setGhRepoFilter] = useState('');
  const [ghRoleFilter, setGhRoleFilter] = useState<'all' | 'intern' | 'employee'>('all');
  const [ghConnectHandle, setGhConnectHandle] = useState('');
  const [expandedInternId, setExpandedInternId] = useState<string | null>(null);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [assignModalOpen, setAssignModalOpen] = useState(false);
  const [breakModalOpen, setBreakModalOpen] = useState(false);
  const [addProjOpen, setAddProjOpen] = useState(false);
  const [projName, setProjName] = useState('');
  const [projGithubUrl, setProjGithubUrl] = useState('');
  const [projPreview, setProjPreview] = useState<GithubRepoPreviewResponse | null>(null);
  const [projPreviewLoading, setProjPreviewLoading] = useState(false);
  const [projPreviewErr, setProjPreviewErr] = useState('');
  const [projWebhookSecret, setProjWebhookSecret] = useState('');
  const [projDesc, setProjDesc] = useState('');
  const [projProc, setProjProc] = useState<'working' | 'stopped'>('working');
  const [transferPrompt, setTransferPrompt] = useState(false);
  const [confettiSeed, setConfettiSeed] = useState(0);
  const [tickNow, setTickNow] = useState(Date.now());
  const [syncOffsetMs, setSyncOffsetMs] = useState(0);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [notice, setNotice] = useState('');

  const canSeeAdmin = hasPerm(me, 'org', 'view', ['org_wide', 'department', 'team']) || hasPerm(me, 'tasks', 'approve');
  const tz = me?.user?.timezone;

  async function refreshLive(silent = false) {
    if (!me) return;
    if (!silent) setLoading(true);
    setErr('');
    try {
      const ghQs = new URLSearchParams({ days: String(ghDays), role_filter: ghRoleFilter });
      if (ghRepoFilter) ghQs.set('project_id', ghRepoFilter);

      const [attRes, myTasksRes, cyclesRes, sumRes, pulseRes, ghRes] = await Promise.all([
        hasPerm(me, 'attendance', 'view') ? apiFetch<AttendanceToday>('/attendance/today').catch(() => null) : Promise.resolve(null),
        hasPerm(me, 'tasks', 'view') ? apiFetch<TaskItem[]>('/tasks?scope=mine').catch(() => []) : Promise.resolve([]),
        hasPerm(me, 'cycles', 'view') ? apiFetch<any[]>('/cycles').catch(() => []) : Promise.resolve([]),
        apiFetch<DashboardSummary>('/reports/dashboard-summary').catch(() => null),
        apiFetch<LivePulseResponse>('/reports/live-pulse').catch(() => null),
        apiFetch<GithubAnalyticsResponse>(`/github/analytics?${ghQs.toString()}`).catch(() => null),
      ]);
      setToday(attRes);
      if (attRes?.server_time) {
        setSyncOffsetMs(new Date(attRes.server_time).getTime() - Date.now());
      }
      setTasks(Array.isArray(myTasksRes) ? myTasksRes : []);
      setCycles(Array.isArray(cyclesRes) ? cyclesRes : []);
      setSummary(sumRes);
      setPulse(pulseRes);
      setGhData(ghRes);
      if (ghRes?.connected_user?.github_username) {
        setGhConnectHandle((prev) => prev || ghRes.connected_user.github_username || '');
      }

      const activeCycle = (cyclesRes || []).find((c: any) => ['active', 'under_review', 'published'].includes(c.status)) || (cyclesRes || [])[0];
      if (activeCycle && (hasPerm(me, 'reports', 'view') || hasPerm(me, 'goals', 'view'))) {
        const hl = await apiFetch<HealthReportResponse>(`/reports/health?cycle_id=${activeCycle.id}&limit=100`).catch(() => null);
        setHealth(hl);
      } else {
        setHealth(null);
      }

      if (hasPerm(me, 'tasks', 'approve')) {
        const revTasks = await apiFetch<TaskItem[]>('/tasks?status=submitted_for_review&scope=team').catch(() => []);
        setReviewCount(Array.isArray(revTasks) ? revTasks.length : 0);
      } else {
        setReviewCount(null);
      }

      if (canSeeAdmin) {
        const [ex, org] = await Promise.all([
          apiFetch('/admin/exceptions').catch(() => null),
          hasPerm(me, 'org', 'view') ? apiFetch('/admin/organization').catch(() => null) : Promise.resolve(null),
        ]);
        setExceptions(ex);
        setOrgData(org);
      }
    } catch (e: any) {
      if (!silent) setErr(e.message || 'Could not load dashboard');
    } finally {
      if (!silent) setLoading(false);
    }
  }

  const load = () => refreshLive(false);

  useEffect(() => {
    refreshLive(false);
  }, [me?.user?.user_id, ghDays, ghRepoFilter, ghRoleFilter]);

  useEffect(() => {
    const t = setInterval(() => setTickNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);

  useEffect(() => {
    if (!me) return;
    const poll = setInterval(() => {
      refreshLive(true).catch(() => {});
    }, 20000);
    function onRealtime() {
      refreshLive(true).catch(() => {});
    }
    window.addEventListener('qevn:realtime', onRealtime);
    return () => {
      clearInterval(poll);
      window.removeEventListener('qevn:realtime', onRealtime);
    };
  }, [me?.user?.user_id]);

  async function quickAttendance(action: string, transfer = false) {
    setBusy(true);
    setErr('');
    setTransferPrompt(false);
    try {
      const res = await apiFetch<AttendanceToday>(`/attendance/${action}`, {
        method: 'POST',
        body: { device_id: getDeviceId(), transfer },
      });
      setToday(res);
      if (res?.server_time) setSyncOffsetMs(new Date(res.server_time).getTime() - Date.now());
      if (res.target_seconds > 0 && res.net_seconds >= res.target_seconds) {
        setConfettiSeed((s) => s + 1);
      }
      onRefreshShell();
      refreshLive(true);
    } catch (e: any) {
      if (e instanceof ApiError && e.code === 'ACTIVE_ON_OTHER_DEVICE') {
        setTransferPrompt(true);
      }
      setErr(e.message || 'Attendance action failed');
    } finally {
      setBusy(false);
    }
  }

  async function toggleProjectProcess(pid: string, current?: string) {
    const nextState = current === 'stopped' ? 'working' : 'stopped';
    try {
      await apiFetch(`/collab/projects/${pid}`, { method: 'PATCH', body: { process_status: nextState } });
      setNotice(`Project process updated to ${nextState.toUpperCase()}.`);
      refreshLive(true);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function createDashProject(e: React.FormEvent) {
    e.preventDefault();
    if (!projName.trim() && !projGithubUrl.trim()) return;
    setBusy(true);
    setErr('');
    try {
      if (projGithubUrl.trim()) {
        const res = await apiFetch<{ project: any; sync: any; webhook_path: string }>('/github/connect-repo', {
          method: 'POST',
          body: {
            name: projName.trim() || undefined,
            description: projDesc.trim() || null,
            github_repo_url: projGithubUrl.trim(),
            process_status: projProc,
            webhook_secret: projWebhookSecret.trim() || null,
          },
        });
        setNotice(
          `Connected ${res.project.github_owner}/${res.project.github_repo} (${res.sync?.synced || 0} synced events). Webhook: ${res.webhook_path}`,
        );
      } else {
        const res = await apiFetch('/collab/projects', {
          method: 'POST',
          body: {
            name: projName.trim(),
            description: projDesc.trim() || null,
            process_status: projProc,
            status: 'active',
          },
        });
        setNotice(`Project "${res.name}" added.`);
      }
      setProjName('');
      setProjDesc('');
      setProjGithubUrl('');
      setProjPreview(null); setProjPreviewErr('');
      setProjWebhookSecret('');
      setAddProjOpen(false);
      refreshLive(true);
    } catch (e: any) {
      setErr(e.message || 'Could not connect project repository');
    } finally {
      setBusy(false);
    }
  }

  async function connectMyGithub(e: React.FormEvent) {
    e.preventDefault();
    if (!ghConnectHandle.trim()) return;
    setBusy(true);
    setErr('');
    try {
      const res = await apiFetch<{ github_username: string }>('/me/github', {
        method: 'PATCH',
        body: { github_username: ghConnectHandle.trim() },
      });
      setNotice(`GitHub connected as @${res.github_username}. Your commits and PRs now track automatically.`);
      onRefreshShell();
      refreshLive(true);
    } catch (e: any) {
      setErr(e.message || 'Could not connect GitHub handle');
    } finally {
      setBusy(false);
    }
  }

  async function syncSelectedRepo(projectId: string) {
    setBusy(true);
    setErr('');
    try {
      const out = await apiFetch<{ synced: number; error?: string | null }>(`/github/sync/${projectId}`, { method: 'POST' });
      setNotice(out.error || `Synced ${out.synced} commits, pushes, and pull requests from GitHub.`);
      refreshLive(true);
    } catch (e: any) {
      setErr(e.message || 'GitHub sync failed');
    } finally {
      setBusy(false);
    }
  }

  async function exportGithubReport(format: 'csv' | 'pdf') {
    setBusy(true);
    setErr('');
    try {
      const res = await apiFetch<{ job_id: string; status: string; format: string }>('/github/export', {
        method: 'POST',
        body: { format, days: Math.max(7, Math.min(30, ghDays)), project_id: ghRepoFilter || null },
      });
      setNotice(`GitHub activity ${format.toUpperCase()} export queued (Job ${String(res.job_id).slice(0, 8)}). Open Reports & Audit → Export Jobs to download.`);
      onRefreshShell();
    } catch (e: any) {
      setErr(e.message || 'Could not queue GitHub export');
    } finally {
      setBusy(false);
    }
  }

  const openTasks = tasks.filter((t) => !['accepted_completed', 'cancelled'].includes(t.status));
  const unreadNotifs = notifications.filter((n) => !n.read_at);

  let liveNet = today?.net_seconds || 0;
  if (today?.state === 'working' && today.current_segment_started_at && today.server_time) {
    const serverStart = new Date(today.server_time).getTime();
    const extraSec = Math.max(0, Math.floor((tickNow + syncOffsetMs - serverStart) / 1000));
    liveNet += extraSec;
  }
  const targetSec = today?.target_seconds || 21600;
  const displayNet = today?.policy?.overtime_enabled ? liveNet : Math.min(liveNet, targetSec);
  const displayRem = Math.max(0, targetSec - displayNet);
  const pct = targetSec > 0 ? Math.min(1, displayNet / targetSec) : 0;
  const ringCircumference = 2 * Math.PI * 74;
  const ringOffset = ringCircumference * (1 - pct);
  const targetMet = targetSec > 0 && displayNet >= targetSec;

  // Proactive cross-tab transfer banner
  const showTransferBanner = !!(today?.active_device_id && today.active_device_id !== getDeviceId() && today.state === 'working');

  return (
    <>
      {showTransferBanner && (
        <div className="warnbox" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, marginBottom: 14, padding: '10px 14px' }}>
          <span style={{ fontSize: 13 }}>⚡ Your work timer is active on another tab or device.</span>
          <button type="button" className="primary smallbtn" disabled={busy} onClick={() => quickAttendance('work/start', true)}>
            Transfer Active Session to This Tab
          </button>
        </div>
      )}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, marginBottom: 16, flexWrap: 'wrap' }}>
        <div className="tabs" style={{ marginBottom: 0, borderBottom: 0, paddingBottom: 0 }}>
          <button className={`tab ${tab === 'my' ? 'active' : ''}`} onClick={() => setTab('my')}>My Overview</button>
          {canSeeAdmin && (
            <button className={`tab ${tab === 'org' ? 'active' : ''}`} onClick={() => setTab('org')}>Team & Operations Snapshot</button>
          )}
        </div>

        <div className="btn-row">
          {summary?.cycle && (
            <span className="projection-banner">
              {summary.cycle.name} · {summary.cycle.days_remaining} {summary.cycle.days_remaining === 1 ? 'day' : 'days'} left
            </span>
          )}
        </div>
      </div>

      {err && <div className="errorbox" role="alert"><span>{err}</span><button onClick={() => setErr('')}>×</button></div>}
      {notice && <div className="hint"><span>{notice}</span><button className="secondary smallbtn" onClick={() => setNotice('')}>Dismiss</button></div>}

      {me && variant === 'admin' && <AdminExtras me={me} notifications={notifications} />}
      {me && (variant === 'developer' || variant === 'intern') && <MemberExtras me={me} />}

      {loading ? (
        <div style={{ display: 'grid', gap: 16 }} aria-busy="true" aria-label="Loading dashboard">
          <div className="stats">
            <div className="skel-card" style={{ height: 108 }} />
            <div className="skel-card" style={{ height: 108 }} />
            <div className="skel-card" style={{ height: 108 }} />
            <div className="skel-card" style={{ height: 108 }} />
          </div>
          <div className="dash-hero-grid">
            <div className="skel-card" style={{ height: 320 }} />
            <div className="skel-card" style={{ height: 320 }} />
          </div>
          <div className="grid-2">
            <div className="skel-card" style={{ height: 220 }} />
            <div className="skel-card" style={{ height: 220 }} />
          </div>
        </div>
      ) : tab === 'my' ? (
        <>
          {/* Row 1: Attendance Timer Card (5 cols) + Needs Attention Card (7 cols) */}
          <div className="dash-hero-grid">
            <section className="panel" style={{ position: 'relative', overflow: 'hidden' }}>
              {confettiSeed > 0 && (
                <div key={confettiSeed} className="confetti-layer" aria-hidden="true">
                  {Array.from({ length: 18 }).map((_, i) => (
                    <span
                      key={i}
                      className="confetti-piece"
                      style={{
                        left: `${8 + ((i * 5) % 84)}%`,
                        top: `${12 + ((i * 7) % 24)}%`,
                        background: ['#B4F76E', '#A7E3C0', '#1E7B54', '#0F3D2E'][i % 4],
                        animationDelay: `${(i % 5) * 0.05}s`,
                      }}
                    />
                  ))}
                </div>
              )}
              <div className="panelhead">
                <div>
                  <h2>Today’s attendance</h2>
                  <p>Daily target: {fmtSeconds(targetSec)} net work · {today?.timezone || tz || 'UTC'}</p>
                </div>
                <span className={`pill ${today?.state === 'working' ? '' : today?.state === 'on_break' ? 'warn' : 'neutral'}`}>
                  {today ? statusLabel(today.state) : 'Not started'}
                </span>
              </div>

              <div className="timer-wrap">
                <div className="ring-svg-box">
                  <svg viewBox="0 0 180 180" aria-hidden="true">
                    <circle cx="90" cy="90" r="74" strokeWidth="12" fill="none" className="ring-svg-track" />
                    <circle
                      cx="90"
                      cy="90"
                      r="74"
                      strokeWidth="12"
                      strokeLinecap="round"
                      fill="none"
                      strokeDasharray={ringCircumference.toFixed(1)}
                      strokeDashoffset={ringOffset.toFixed(1)}
                      className={`ring-svg-fill ${targetMet ? 'met' : ''}`}
                    />
                  </svg>
                  <div className="ring-svg-center">
                    <b>{fmtSeconds(displayNet)}</b>
                    <small>{targetMet ? 'Daily target reached' : `Remaining: ${fmtShortHours(displayRem)}`}</small>
                    {targetMet && <span className="pill" style={{ marginTop: 4 }}>Target met</span>}
                  </div>
                </div>
                <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                  Break: {fmtSeconds(today?.break_seconds)} · <Link href="/my-attendance" className="more">Timeline & ledger →</Link>
                </div>
              </div>

              <div className="btn-row" style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))' }}>
                {today?.state === 'on_break' ? (
                  <button className="primary" disabled={busy} onClick={() => quickAttendance('break/end')}>Resume</button>
                ) : (
                  <button
                    className="primary"
                    disabled={busy || today?.state === 'working'}
                    onClick={() => quickAttendance('work/start')}
                  >
                    {today?.state === 'working' ? 'Working' : 'Start Work'}
                  </button>
                )}
                <button className="secondary" disabled={busy || today?.state !== 'working'} onClick={() => setBreakModalOpen(true)}>
                  Break
                </button>
                <button
                  className="secondary"
                  disabled={busy || !['working', 'on_break'].includes(today?.state || '')}
                  onClick={() => quickAttendance('work/end')}
                >
                  End Work
                </button>
              </div>
              {transferPrompt && (
                <div className="warnbox" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, marginTop: 10 }}>
                  <span style={{ fontSize: 12 }}>Timer active on another browser/device. Transfer to this view?</span>
                  <button type="button" className="primary smallbtn" disabled={busy} onClick={() => quickAttendance('work/start', true)}>
                    Move Timer to This Tab
                  </button>
                </div>
              )}
              {today?.state === 'on_break' && today.current_break_reason && (
                <div style={{ marginTop: 10, padding: '8px 10px', borderRadius: 8, background: 'var(--amber-bg)', color: 'var(--amber-ink)', fontSize: 12 }}>
                  <strong>On {today.current_break_type || 'break'} break:</strong> {today.current_break_reason}
                </div>
              )}
            </section>

            <section className="panel">
              <div className="panelhead">
                <div>
                  <h2>Needs attention</h2>
                  <p>Weakest KPIs & due-soon linked tasks</p>
                </div>
                <div className="btn-row">
                  <span className="projection-banner">{health?.disclaimer || 'Projection, not a rating'}</span>
                  <Link href="/my-goals" className="more">View all goals →</Link>
                </div>
              </div>

              {!health || !health.weakest_kpis.length ? (
                <div className="empty">
                  <b>No KPIs currently flagged for attention.</b>
                  <small>Active-cycle KPI projections appear once KPI assignments and data points are recorded.</small>
                </div>
              ) : (
                <div style={{ display: 'grid', gap: 10 }}>
                  {(() => {
                    const mine = health.weakest_kpis.filter((k) => k.user_id === me?.user?.user_id);
                    const picks = (mine.length ? mine : health.weakest_kpis).slice(0, 3);
                    return picks.map((k) => {
                      const barPct = k.projected_attainment !== null && k.projected_attainment !== undefined
                        ? Math.min(100, Math.max(4, Math.round(Number(k.projected_attainment))))
                        : 12;
                      const urgent = (k.linked_tasks || []).filter((t) => t.is_overdue || t.due_soon);
                      const shownTasks = urgent.length ? urgent : (k.linked_tasks || []).slice(0, 1);
                      return (
                        <div key={k.kpi_assignment_id} className="card-sub hover-lift" style={{ display: 'grid', gap: 7 }}>
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                            <div>
                              <strong>{k.kpi_name}</strong>
                              <span style={{ marginLeft: 8, fontSize: 11.5, color: 'var(--muted)' }}>{k.owner_name}</span>
                            </div>
                            <div className="btn-row">
                              <StatusChip status={k.status} projectedAttainment={k.projected_attainment} showValue />
                              <button type="button" className="ghost smallbtn" onClick={() => setForecastAssId(k.kpi_assignment_id)}>
                                Explain
                              </button>
                            </div>
                          </div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                            <div className="progress" style={{ flex: 1, marginTop: 0 }}>
                              <i
                                className="bar-fill"
                                style={{
                                  width: `${barPct}%`,
                                  background: k.status === 'off_track' ? '#DC2626' : k.status === 'at_risk' ? '#B45309' : k.status === 'on_track' ? '#0F766E' : '#9CA3AF',
                                }}
                              />
                            </div>
                            <span className="mono" style={{ fontSize: 12 }}>
                              {k.actual_to_date ?? '—'} / {k.target ?? '—'} {k.unit}
                            </span>
                          </div>
                          {shownTasks.length > 0 ? (
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, fontSize: 12 }}>
                              <Link href={`/my-tasks?task=${shownTasks[0].id}`} className="more">
                                Linked task: {shownTasks[0].title}
                              </Link>
                              <span className={`pill ${shownTasks[0].is_overdue ? 'bad' : shownTasks[0].due_soon ? 'warn' : 'neutral'}`}>
                                {shownTasks[0].is_overdue ? 'Overdue' : shownTasks[0].due_soon ? 'Due soon' : statusLabel(shownTasks[0].status)}
                              </span>
                            </div>
                          ) : (
                            <small style={{ color: 'var(--muted)' }}>
                              {k.gap_to_close !== null ? `Gap to close: ${Number(k.gap_to_close).toFixed(1)} ${k.unit}` : 'Awaiting additional approved actuals'}
                            </small>
                          )}
                        </div>
                      );
                    });
                  })()}
                </div>
              )}
            </section>
          </div>

          {/* Row 2: 3 KPI Highlight Cards with Real Sparklines */}
          <section className="grid-3" style={{ marginBottom: 20 }}>
            <article className="stat">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <span style={{ fontSize: 12, color: 'var(--muted)', fontWeight: 600 }}>Cycle attainment</span>
                <StatusChip status={summary?.cycle?.overall_score !== null && summary?.cycle?.overall_score !== undefined ? (summary.cycle.overall_score >= 95 ? 'on_track' : summary.cycle.overall_score >= 75 ? 'at_risk' : 'off_track') : 'not_enough_data'} />
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', gap: 10 }}>
                <div>
                  <b style={{ fontSize: 28, margin: '6px 0 2px', display: 'block', color: 'var(--green)' }}>
                    {summary?.cycle?.overall_score !== null && summary?.cycle?.overall_score !== undefined
                      ? `${Number(summary.cycle.overall_score).toFixed(0)}%`
                      : 'Pending'}
                  </b>
                  <small>{summary?.cycle ? `${summary.cycle.name} · ${Number(summary.cycle.completeness || 0).toFixed(0)}% complete` : 'No active cycle'}</small>
                </div>
                <Sparkline points={summary?.cycle?.attainment_spark} />
              </div>
            </article>

            <article className="stat">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <span style={{ fontSize: 12, color: 'var(--muted)', fontWeight: 600 }}>Task delivery rate</span>
                <span className="pill">{reviewCount !== null ? `${reviewCount} to review` : `${unreadNotifs.length} alerts`}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', gap: 10 }}>
                <div>
                  <b style={{ fontSize: 28, margin: '6px 0 2px', display: 'block', color: 'var(--green)' }}>
                    {summary?.task_delivery?.delivery_rate_pct !== null && summary?.task_delivery?.delivery_rate_pct !== undefined
                      ? `${Number(summary.task_delivery.delivery_rate_pct).toFixed(0)}%`
                      : `${openTasks.length} open`}
                  </b>
                  <small>
                    {summary?.task_delivery?.delivered_count
                      ? `${summary.task_delivery.on_time_count} / ${summary.task_delivery.delivered_count} accepted on time`
                      : `${summary?.task_delivery?.overdue_count || 0} overdue · ${summary?.task_delivery?.blocked_count || 0} blocked`}
                  </small>
                </div>
                <Sparkline points={summary?.task_delivery?.spark} />
              </div>
            </article>

            <article className="stat">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <span style={{ fontSize: 12, color: 'var(--muted)', fontWeight: 600 }}>Weekly net hours</span>
                <span className="pill">6h daily target</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', gap: 10 }}>
                <div>
                  <b style={{ fontSize: 28, margin: '6px 0 2px', display: 'block', color: 'var(--green)' }}>
                    {summary?.weekly_attendance ? fmtShortHours(summary.weekly_attendance.total_net_seconds) : fmtShortHours(displayNet)}
                  </b>
                  <small>
                    Target: {summary?.weekly_attendance ? `${fmtShortHours(summary.weekly_attendance.total_target_seconds)} / week` : '30h 0m / week'}
                  </small>
                </div>
                <Sparkline points={summary?.weekly_attendance?.spark} />
              </div>
            </article>
          </section>

          {/* Row 3: Today's Tasks Grid */}
          <section className="panel">
            <div className="panelhead">
              <div>
                <h2>Today’s tasks</h2>
                <p>{openTasks.length} active items prioritized by due date and blockers</p>
              </div>
              <div className="btn-row">
                {hasPerm(me, 'tasks', 'create') && (
                  <button type="button" className="primary smallbtn" onClick={() => setAssignModalOpen(true)}>+ Assign Task</button>
                )}
                <Link href="/my-tasks" className="more">Open My Tasks →</Link>
              </div>
            </div>
            {openTasks.length === 0 ? (
              <div className="empty"><b>No open tasks assigned to you.</b><small>Visit My Tasks to create or pick up work.</small></div>
            ) : (
              <div className="grid-2">
                {openTasks.slice(0, 6).map((t) => (
                  <div
                    key={t.id}
                    className="card-sub clickrow hover-lift"
                    role="button"
                    tabIndex={0}
                    onClick={() => setSelectedTaskId(t.id)}
                    onKeyDown={(e) => e.key === 'Enter' && setSelectedTaskId(t.id)}
                    style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
                      <span
                        style={{
                          width: 10,
                          height: 10,
                          borderRadius: '50%',
                          flexShrink: 0,
                          background: t.overdue || t.priority === 'urgent' || t.priority === 'high' ? '#DC2626' : t.priority === 'medium' ? '#B45309' : '#0F766E',
                        }}
                      />
                      <div style={{ minWidth: 0 }}>
                        <strong style={{ display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{t.title}</strong>
                        <small style={{ color: 'var(--muted)' }}>{statusLabel(t.status)} · Priority {t.priority}</small>
                      </div>
                    </div>
                    <span className={`pill ${t.overdue ? 'bad' : 'neutral'}`}>
                      {t.due_at ? new Date(t.due_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : t.no_deadline_reason || 'Open'}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Row 4: Real-Time Team Pulse + Active Collaboration Projects */}
          <div className="grid-2">
            <section className="panel">
              <div className="panelhead">
                <div>
                  <h2>Live Team Presence</h2>
                  <p>{pulse ? `${pulse.counts.working} working · ${pulse.counts.on_break} on break · ${pulse.counts.total_active} active` : 'Real-time workspace session feed'}</p>
                </div>
                <Link href="/team-collab" className="more">Open Team Collab →</Link>
              </div>
              {!pulse?.presence?.length ? (
                <div className="empty"><b>Syncing team presence...</b></div>
              ) : (
                <div className="presence-grid">
                  {pulse.presence.slice(0, 6).map((m) => (
                    <div key={m.user_id} className="presence-card">
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                          <span className={`presence-dot ${m.status}`} />
                          <strong style={{ fontSize: 13, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{m.name}</strong>
                        </div>
                        {m.is_admin ? <span className="admin-badge">Admin</span> : <span className="role-chip-sm">{m.employment_type}</span>}
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 11.5, color: 'var(--muted)' }}>
                        <span>{statusLabel(m.status)}</span>
                        <span className="mono">{fmtShortHours(m.net_seconds)}</span>
                      </div>
                      {m.status === 'on_break' && m.break_reason && (
                        <div style={{ fontSize: 11.5, background: 'var(--amber-bg)', color: 'var(--amber-ink)', padding: '4px 8px', borderRadius: 6 }}>
                          {m.break_type || 'break'}: {m.break_reason}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section className="panel">
              <div className="panelhead">
                <div>
                  <h2>Active Projects &amp; GitHub Repos</h2>
                  <p>Public repo links, commits/pushes/PRs, and live process status</p>
                </div>
                <div className="btn-row">
                  <button type="button" className="primary smallbtn" onClick={() => setAddProjOpen(true)}>+ Add Project</button>
                  <Link href="/team-collab" className="more">Open Workspace →</Link>
                </div>
              </div>
              {!pulse?.projects?.length ? (
                <div className="empty">
                  <b>Start a shared project room</b>
                  <button type="button" className="primary smallbtn" onClick={() => setAddProjOpen(true)} style={{ marginTop: 6 }}>+ Add Project</button>
                </div>
              ) : (
                <div style={{ display: 'grid', gap: 10 }}>
                  {pulse.projects.map((pr) => (
                    <div key={pr.id} className="card-sub hover-lift" style={{ display: 'grid', gap: 7 }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <Link href="/team-collab" className="repo-title-box" style={{ textDecoration: 'none', fontSize: 12.5 }}>
                          {pr.name}
                        </Link>
                        <div className="btn-row">
                          <button
                            type="button"
                            className={`process-pill ${pr.process_status === 'stopped' ? 'stopped' : 'working'}`}
                            onClick={() => toggleProjectProcess(pr.id, pr.process_status)}
                          >
                            <span className={`presence-dot ${pr.process_status === 'stopped' ? 'logged_out_ended' : 'working'}`} />
                            <span>{pr.process_status === 'stopped' ? 'Stopped' : 'Working'}</span>
                          </button>
                          <span className="mono" style={{ fontSize: 12, fontWeight: 700, color: 'var(--green)' }}>{pr.progress_pct}%</span>
                        </div>
                      </div>
                      {pr.github_repo_url && (
                        <div style={{ fontSize: 11.5, display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                          <a href={pr.github_repo_url} target="_blank" rel="noreferrer" className="more">
                            {pr.github_owner}/{pr.github_repo} ↗
                          </a>
                          <span className="mono" style={{ color: 'var(--muted)' }}>
                            {pr.commit_count ?? 0} commits · {pr.push_count ?? 0} pushes · {pr.pr_count ?? 0} PRs
                          </span>
                        </div>
                      )}
                      <div className="progress" style={{ marginTop: 0 }}>
                        <i className="bar-fill" style={{ width: `${pr.progress_pct}%` }} />
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--muted)', display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                        <span>{pr.milestone_done}/{pr.milestone_total} milestones · {pr.idea_count} ideas</span>
                        <span>{pr.message_count} messages</span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>

          {/* Row 5: Organization Task Pipeline & GitHub Analytics Summary */}
          {pulse?.task_breakdown && (
            <section className="panel" style={{ marginTop: 18 }}>
              <div className="panelhead">
                <div>
                  <h2>Workspace Delivery &amp; Activity Analytics</h2>
                  <p>Live distribution across assigned, in-progress, review, blocked, and accepted tasks</p>
                </div>
                <Link href="/my-tasks" className="more">Inspect Work Queue →</Link>
              </div>
              {(() => {
                const tb = pulse.task_breakdown!;
                const tot = Math.max(1, tb.assigned + tb.in_progress + tb.in_review + tb.blocked + tb.completed);
                const segs = [
                  { label: 'Assigned', val: tb.assigned, color: '#64748B' },
                  { label: 'In Progress', val: tb.in_progress, color: '#1E7B54' },
                  { label: 'In Review', val: tb.in_review, color: '#2563EB' },
                  { label: 'Blocked', val: tb.blocked, color: '#DC2626' },
                  { label: 'Completed', val: tb.completed, color: '#0F766E' },
                ];
                return (
                  <div style={{ display: 'grid', gap: 10 }}>
                    <div className="stacked-bar">
                      {segs.map((sg) => sg.val > 0 ? (
                        <div key={sg.label} className="stacked-seg" style={{ width: `${(sg.val / tot) * 100}%`, background: sg.color }} title={`${sg.label}: ${sg.val}`} />
                      ) : null)}
                    </div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, fontSize: 12 }}>
                      {segs.map((sg) => (
                        <span key={sg.label} style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                          <span style={{ width: 9, height: 9, borderRadius: '50%', background: sg.color }} />
                          <span>{sg.label}: <strong className="mono">{sg.val}</strong></span>
                        </span>
                      ))}
                      {tb.overdue > 0 && <span className="pill bad">{tb.overdue} overdue</span>}
                    </div>
                  </div>
                );
              })()}
            </section>
          )}

          {/* Row 6: GitHub Connect + Graphical Work Representation (Interns, Devs, and Admins) */}
          <section className="panel" style={{ marginTop: 18 }}>
            <div className="panelhead">
              <div>
                <h2>
                  {ghData?.is_admin ? 'Repository Work Velocity & GitHub Analytics' : 'My GitHub Work & Code Activity Graph'}
                </h2>
                <p>
                  {ghData?.is_admin
                    ? 'Organization-wide commits, pushes, pull requests, and live repo sync'
                    : 'Your graphical record of commits, pushes, pull requests, and files changed'}
                </p>
              </div>
              <div className="btn-row">
                <div className="tabs" style={{ marginBottom: 0, borderBottom: 0, paddingBottom: 0 }}>
                  <button type="button" className={`tab ${ghDays === 7 ? 'active' : ''}`} onClick={() => setGhDays(7)}>7 Days</button>
                  <button type="button" className={`tab ${ghDays === 14 ? 'active' : ''}`} onClick={() => setGhDays(14)}>14 Days</button>
                </div>
                <button type="button" className="primary smallbtn" onClick={() => setAddProjOpen(true)}>+ Connect GitHub Repo</button>
              </div>
            </div>

            <div className="gh-connect-strip">
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
                {ghData?.connected_user?.github_avatar_url && (
                  <img src={ghData.connected_user.github_avatar_url} alt="GitHub" style={{ width: 34, height: 34, borderRadius: '50%', border: '1px solid var(--line)' }} />
                )}
                <div>
                  <strong style={{ fontSize: 13 }}>
                    {ghData?.connected_user?.github_username
                      ? `GitHub Account Connected: @${ghData.connected_user.github_username}`
                      : 'Connect Your GitHub Account to Attribute Commits & PRs'}
                  </strong>
                  <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>
                    {ghData?.repos?.length
                      ? `${ghData.repos.length} connected repo${ghData.repos.length === 1 ? '' : 's'} tracked via live API sync, webhook & background worker`
                      : 'Connect a public GitHub repo to track live commits, pushes, and pull requests.'}
                  </div>
                </div>
              </div>
              <form onSubmit={connectMyGithub} style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                <input
                  value={ghConnectHandle}
                  onChange={(e) => setGhConnectHandle(e.target.value)}
                  placeholder="@github-username"
                  style={{ width: 175 }}
                />
                <button type="submit" className="secondary smallbtn" disabled={busy}>
                  {ghData?.connected_user?.github_username ? 'Update Handle' : 'Connect GitHub'}
                </button>
              </form>
            </div>

            {(() => {
              const useAdminSeries = Boolean(ghData?.is_admin && ghData?.admin_analytics);
              const chartSeries = useAdminSeries
                ? (ghData?.admin_analytics?.series || [])
                : (ghData?.personal_work?.series || []);
              const counts = useAdminSeries
                ? ghData!.admin_analytics!.totals
                : (ghData?.personal_work?.counts || { commits: 0, pushes: 0, pulls: 0, additions: 0, deletions: 0, files_changed: 0 });
              return (
                <div className="grid-2" style={{ alignItems: 'stretch' }}>
                  <div className="card-sub" style={{ display: 'grid', gap: 10 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <strong style={{ fontSize: 13 }}>
                        {useAdminSeries ? `Team Commits, Pushes & PRs (${ghDays}d)` : `Your Commits, Pushes & PRs (${ghDays}d)`}
                      </strong>
                      <div className="btn-row">
                        <span className="intern-diff-add">+{counts.additions}</span>
                        <span className="intern-diff-del">-{counts.deletions}</span>
                        <span className="pill neutral">{counts.files_changed} files</span>
                      </div>
                    </div>
                    <GitComboSvgChart series={chartSeries} />
                    <div className="gh-legend">
                      <span><span className="gh-legend-dot" style={{ background: '#0F3D2E' }} />Commits ({counts.commits})</span>
                      <span><span className="gh-legend-dot" style={{ background: '#B4F76E', border: '1px solid #0F3D2E' }} />Pushes ({counts.pushes})</span>
                      <span><span className="gh-legend-dot" style={{ background: '#D97706' }} />Pull Requests ({counts.pulls})</span>
                      <span><span className="gh-legend-dot" style={{ background: '#15803D' }} />Daily Velocity</span>
                    </div>
                  </div>

                  <div className="card-sub" style={{ display: 'grid', gap: 14, alignContent: 'start' }}>
                    <strong style={{ fontSize: 13 }}>
                      {useAdminSeries ? 'Repository Event Mix & Live Repos' : 'Your Event Split & Active Repositories'}
                    </strong>
                    <DonutSplitChart commits={counts.commits} pushes={counts.pushes} pulls={counts.pulls} />
                    {ghData?.repos && ghData.repos.length > 0 && (
                      <div style={{ display: 'grid', gap: 8, marginTop: 4 }}>
                        {ghData.repos.slice(0, 3).map((rp) => (
                          <div key={rp.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, fontSize: 12, paddingTop: 6, borderTop: '1px dashed var(--line)' }}>
                            <div style={{ minWidth: 0 }}>
                              <a href={rp.github_repo_url || '#'} target="_blank" rel="noreferrer" className="more">
                                {rp.github_owner}/{rp.github_repo} ↗
                              </a>
                              <div className="mono" style={{ fontSize: 11, color: 'var(--muted)' }}>
                                {rp.commit_count} commits · {rp.push_count} pushes · {rp.pr_count} PRs
                              </div>
                            </div>
                            <button type="button" className="secondary smallbtn" disabled={busy} onClick={() => syncSelectedRepo(rp.id)}>
                              Sync Now
                            </button>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              );
            })()}

            {!ghData?.is_admin && ghData?.personal_work?.recent_changes && ghData.personal_work.recent_changes.length > 0 && (
              <div style={{ marginTop: 14, display: 'grid', gap: 8 }}>
                <strong style={{ fontSize: 13 }}>Your Recent Tracked Changes</strong>
                {ghData.personal_work.recent_changes.slice(0, 5).map((chg) => (
                  <div key={chg.id} className="card-sub" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                    <div style={{ minWidth: 0, flex: 1 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <span className={`pill ${chg.event_type === 'pull_request' ? 'warn' : chg.event_type === 'push' ? '' : 'neutral'}`}>
                          {chg.event_type.replace('_', ' ')}
                        </span>
                        <strong style={{ fontSize: 12.5 }}>{chg.title}</strong>
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--muted)', marginTop: 3 }}>
                        {chg.repo || chg.project_name} · branch <code className="mono">{chg.branch || 'main'}</code> · {chg.sha || 'event'}
                      </div>
                      {chg.changed_files && chg.changed_files.length > 0 && (
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5, marginTop: 5 }}>
                          {chg.changed_files.slice(0, 4).map((cf) => (
                            <span key={cf} className="code-file-chip">{cf}</span>
                          ))}
                        </div>
                      )}
                    </div>
                    <div className="btn-row">
                      <span className="intern-diff-add">+{chg.additions}</span>
                      <span className="intern-diff-del">-{chg.deletions}</span>
                      <span className="mono" style={{ fontSize: 11.5, color: 'var(--muted)' }}>{chg.files_changed} files</span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Row 7: ADMIN ONLY Detailed Intern & Developer GitHub Analytics */}
          {ghData?.is_admin && ghData.admin_analytics && (
            <section className="panel" style={{ marginTop: 18 }}>
              <div className="panelhead">
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <h2>GitHub Repository &amp; Intern Change Analytics</h2>
                    <span className="admin-badge">Admin Only</span>
                  </div>
                  <p>Detailed commit, push, pull request, and file-change tracking across interns and developers</p>
                </div>
                <div className="btn-row">
                  <select value={ghRepoFilter} onChange={(e) => setGhRepoFilter(e.target.value)} style={{ minWidth: 180 }}>
                    <option value="">All Connected Repos</option>
                    {ghData.repos.map((r) => (
                      <option key={r.id} value={r.id}>{r.github_owner}/{r.github_repo}</option>
                    ))}
                  </select>
                  <div className="tabs" style={{ marginBottom: 0, borderBottom: 0, paddingBottom: 0 }}>
                    <button type="button" className={`tab ${ghRoleFilter === 'all' ? 'active' : ''}`} onClick={() => setGhRoleFilter('all')}>All</button>
                    <button type="button" className={`tab ${ghRoleFilter === 'intern' ? 'active' : ''}`} onClick={() => setGhRoleFilter('intern')}>Interns Only</button>
                    <button type="button" className={`tab ${ghRoleFilter === 'employee' ? 'active' : ''}`} onClick={() => setGhRoleFilter('employee')}>Developers</button>
                  </div>
                  <button type="button" className="secondary smallbtn" disabled={busy} onClick={() => exportGithubReport('csv')}>Export CSV</button>
                  <button type="button" className="secondary smallbtn" disabled={busy} onClick={() => exportGithubReport('pdf')}>Export PDF</button>
                </div>
              </div>

              <div className="stats" style={{ marginBottom: 14 }}>
                <article className="stat">
                  <span>Intern commits</span>
                  <b>{ghData.admin_analytics.totals.intern_commits}</b>
                  <small>Across {ghData.admin_analytics.totals.active_interns} active interns</small>
                </article>
                <article className="stat">
                  <span>Intern pushes</span>
                  <b>{ghData.admin_analytics.totals.intern_pushes}</b>
                  <small>Total org pushes: {ghData.admin_analytics.totals.pushes}</small>
                </article>
                <article className="stat">
                  <span>Intern pull requests</span>
                  <b>{ghData.admin_analytics.totals.intern_pulls}</b>
                  <small>Total org PRs: {ghData.admin_analytics.totals.pulls}</small>
                </article>
                <article className="stat">
                  <span>Tracked code volume</span>
                  <b>{ghData.admin_analytics.totals.files_changed} files</b>
                  <small className="mono">+{ghData.admin_analytics.totals.additions} / -{ghData.admin_analytics.totals.deletions} lines</small>
                </article>
              </div>

              {/* Visual comparison horizontal bar chart */}
              {(() => {
                const list = ghData.admin_analytics!.intern_records.filter((m) => m.total_events > 0 || m.employment_type === 'intern');
                const maxEv = Math.max(1, ...list.map((m) => m.total_events));
                return list.length > 0 ? (
                  <div className="card-sub" style={{ display: 'grid', gap: 10, marginBottom: 14 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                      <strong style={{ fontSize: 13 }}>Contributor Commit / Push / PR Comparison</strong>
                      <div className="gh-legend">
                        <span><span className="gh-legend-dot" style={{ background: '#0F3D2E' }} />Commits</span>
                        <span><span className="gh-legend-dot" style={{ background: '#74B900' }} />Pushes</span>
                        <span><span className="gh-legend-dot" style={{ background: '#D97706' }} />PRs</span>
                      </div>
                    </div>
                    {list.slice(0, 6).map((m) => (
                      <div key={m.user_id} className="gh-hbar-row">
                        <div style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          <strong>{m.name}</strong>{' '}
                          <span className="role-chip-sm">{m.employment_type}</span>
                        </div>
                        <div className="gh-hbar-track" title={`${m.commits} commits · ${m.pushes} pushes · ${m.pulls} PRs`}>
                          {m.commits > 0 && <div className="gh-hbar-fill" style={{ width: `${(m.commits / maxEv) * 100}%`, background: '#0F3D2E' }} />}
                          {m.pushes > 0 && <div className="gh-hbar-fill" style={{ width: `${(m.pushes / maxEv) * 100}%`, background: '#74B900' }} />}
                          {m.pulls > 0 && <div className="gh-hbar-fill" style={{ width: `${(m.pulls / maxEv) * 100}%`, background: '#D97706' }} />}
                        </div>
                        <span className="mono" style={{ fontSize: 12 }}>
                          {m.commits}c · {m.pushes}p · {m.pulls}pr
                        </span>
                      </div>
                    ))}
                  </div>
                ) : null;
              })()}

              {/* PR State Breakdown Bars (Open / Merged / Closed) */}
              {ghData.admin_analytics.pr_states && (() => {
                const prs = ghData.admin_analytics!.pr_states!;
                const prTot = Math.max(1, (prs.open || 0) + (prs.merged || 0) + (prs.closed || 0));
                const prItems = [
                  { label: 'Open PRs', val: prs.open || 0, color: '#D97706' },
                  { label: 'Merged PRs', val: prs.merged || 0, color: '#1E7B54' },
                  { label: 'Closed PRs', val: prs.closed || 0, color: '#64748B' },
                ];
                return (
                  <div className="card-sub" style={{ display: 'grid', gap: 8, marginBottom: 14 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                      <strong style={{ fontSize: 13 }}>Pull Request State Breakdown</strong>
                      <div className="gh-legend">
                        {prItems.map((it) => (
                          <span key={it.label}><span className="gh-legend-dot" style={{ background: it.color }} />{it.label}: <strong className="mono">{it.val}</strong></span>
                        ))}
                      </div>
                    </div>
                    <div className="pr-state-bar" role="img" aria-label="Pull request state breakdown">
                      {prItems.map((it) => it.val > 0 ? (
                        <div key={it.label} className="stacked-seg" style={{ width: `${(it.val / prTot) * 100}%`, background: it.color }} title={`${it.label}: ${it.val}`} />
                      ) : null)}
                    </div>
                  </div>
                );
              })()}

              {/* Detailed per-intern & developer table */}
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Member</th>
                      <th>GitHub</th>
                      <th>Commits</th>
                      <th>Pushes</th>
                      <th>Pull Requests</th>
                      <th>Code Changes</th>
                      <th>Files</th>
                      <th>Repositories</th>
                      <th>Details</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ghData.admin_analytics.intern_records.map((m: InternGitSummary) => {
                      const isExp = expandedInternId === m.user_id;
                      return (
                        <Fragment key={m.user_id}>
                          <tr>
                            <td>
                              <strong>{m.name}</strong>{' '}
                              <span className="role-chip-sm">{m.employment_type}</span>
                              <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>{m.role_title || m.email}</div>
                            </td>
                            <td className="mono" style={{ fontSize: 12 }}>
                              {m.github_username ? `@${m.github_username}` : <span style={{ color: 'var(--muted)' }}>Not linked</span>}
                            </td>
                            <td><strong className="mono">{m.commits}</strong></td>
                            <td><strong className="mono">{m.pushes}</strong></td>
                            <td><strong className="mono">{m.pulls}</strong></td>
                            <td>
                              <span className="intern-diff-add">+{m.additions}</span>{' '}
                              <span className="intern-diff-del">-{m.deletions}</span>
                            </td>
                            <td className="mono">{m.files_changed}</td>
                            <td style={{ fontSize: 12 }}>
                              {m.repos.length ? m.repos.join(', ') : <span style={{ color: 'var(--muted)' }}>—</span>}
                            </td>
                            <td>
                              <button
                                type="button"
                                className="secondary smallbtn"
                                onClick={() => setExpandedInternId(isExp ? null : m.user_id)}
                                disabled={m.recent_changes.length === 0}
                              >
                                {isExp ? 'Hide' : `Changes (${m.recent_changes.length})`}
                              </button>
                            </td>
                          </tr>
                          {isExp && (
                            <tr>
                              <td colSpan={9} style={{ background: 'var(--surface-muted)' }}>
                                <div style={{ display: 'grid', gap: 8, padding: '6px 4px' }}>
                                  {m.recent_changes.map((rc) => (
                                    <div key={rc.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap', fontSize: 12 }}>
                                      <div>
                                        <span className={`pill ${rc.event_type === 'pull_request' ? 'warn' : rc.event_type === 'push' ? '' : 'neutral'}`}>
                                          {rc.event_type}
                                        </span>{' '}
                                        <strong>{rc.title}</strong>{' '}
                                        <span className="mono" style={{ color: 'var(--muted)' }}>
                                          ({rc.repo} · {rc.branch || 'main'} · {rc.sha || 'ref'})
                                        </span>
                                        {rc.changed_files && rc.changed_files.length > 0 && (
                                          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 4 }}>
                                            {rc.changed_files.map((cf) => (
                                              <span key={cf} className="code-file-chip">{cf}</span>
                                            ))}
                                          </div>
                                        )}
                                      </div>
                                      <div className="btn-row">
                                        <span className="intern-diff-add">+{rc.additions}</span>
                                        <span className="intern-diff-del">-{rc.deletions}</span>
                                        <span className="mono">{rc.files_changed} files</span>
                                      </div>
                                    </div>
                                  ))}
                                </div>
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </>
      ) : (
        <>
          <div className="stats">
            <article className="stat">
              <span>Active people</span>
              <b>{orgData?.people ? orgData.people.filter((p: any) => p.status === 'active').length : '—'}</b>
              <small>{orgData?.teams ? `${orgData.teams.length} teams · ${orgData.departments?.length || 0} departments` : 'Scoped org visibility'}</small>
            </article>
            <article className="stat">
              <span>Unreviewed tasks</span>
              <b>{exceptions ? exceptions.unreviewed_tasks.length : '—'}</b>
              <small><Link href="/review-inbox" className="more">Open Review Inbox →</Link></small>
            </article>
            <article className="stat">
              <span>Overdue tasks</span>
              <b>{exceptions ? exceptions.overdue_tasks.length : '—'}</b>
              <small>{exceptions ? `${exceptions.escalations.length} open escalations` : '—'}</small>
            </article>
            <article className="stat">
              <span>Attendance exceptions</span>
              <b>{exceptions ? exceptions.pending_corrections.length + exceptions.stale_attendance.length : '—'}</b>
              <small><Link href="/attendance-administration" className="more">Attendance Admin →</Link></small>
            </article>
          </div>

          <div className="grid-2">
            <section className="panel">
              <div className="panelhead">
                <div><h2>Live Workforce Status &amp; Break Reasons</h2><p>Real-time working / break state across active developers &amp; interns</p></div>
                <div className="btn-row">
                  <Link href="/team-workspace" className="secondary smallbtn">Full Dev/Intern Tracker →</Link>
                  {hasPerm(me, 'tasks', 'create') && (
                    <button type="button" className="primary smallbtn" onClick={() => setAssignModalOpen(true)}>+ Assign Task</button>
                  )}
                </div>
              </div>
              {!pulse?.presence?.length ? (
                <div className="empty"><b>No live presence data yet.</b></div>
              ) : (
                <div style={{ display: 'grid', gap: 8 }}>
                  {pulse.presence.map((m) => (
                    <div key={m.user_id} className="card-sub" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                        <span className={`presence-dot ${m.status}`} />
                        <div>
                          <strong>{m.name}</strong> <span className="role-chip-sm">{m.is_admin ? 'Admin' : m.employment_type}</span>
                          <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>
                            {m.status === 'on_break' && m.break_reason
                              ? `On ${m.break_type || 'break'} break: ${m.break_reason}`
                              : `${statusLabel(m.status)} · ${fmtShortHours(m.net_seconds)} today`}
                          </div>
                        </div>
                      </div>
                      <span className={`pill ${m.status === 'on_break' ? 'warn' : m.status === 'working' ? '' : 'neutral'}`}>
                        {statusLabel(m.status)}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section className="panel">
              <div className="panelhead">
                <div><h2>Exception Summary & Live Events</h2><p>Items needing manager/admin review + latest activity</p></div>
                <Link href="/attendance-administration" className="more">Exception Center →</Link>
              </div>
              {!exceptions ? (
                <div className="empty"><b>Loading exceptions...</b></div>
              ) : (
                <div style={{ display: 'grid', gap: 8, fontSize: 12.5 }}>
                  <div className="card-sub">Pending attendance corrections: <strong>{exceptions.pending_corrections.length}</strong></div>
                  <div className="card-sub">Stale / needs-review attendance days: <strong>{exceptions.stale_attendance.length}</strong></div>
                  <div className="card-sub">Submitted tasks awaiting review: <strong>{exceptions.unreviewed_tasks.length}</strong></div>
                  <div className="card-sub">Overdue tasks in scope: <strong>{exceptions.overdue_tasks.length}</strong></div>
                  {pulse?.recent_events?.slice(0, 4).map((ev) => (
                    <div key={ev.id} className="card-sub" style={{ fontSize: 12 }}>
                      <strong>{ev.actor_name}</strong> · {ev.action.replace('.', ' ')} {ev.reason ? `("${ev.reason}")` : ''} · <span style={{ color: 'var(--muted)' }}>{fmtDateTime(ev.occurred_at, tz)}</span>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>
          {ghData?.is_admin && ghData.admin_analytics && (
            <section className="panel" style={{ marginTop: 18 }}>
              <div className="panelhead">
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <h2>Admin GitHub Repo &amp; Intern Change Velocity</h2>
                    <span className="admin-badge">Admin Only</span>
                  </div>
                  <p>Per-repo commits, pushes, and PRs across connected repositories</p>
                </div>
                <button type="button" className="secondary smallbtn" onClick={() => setTab('my')}>Inspect Full Intern Table →</button>
              </div>
              <div className="grid-2">
                <GitComboSvgChart series={ghData.admin_analytics.series} />
                <div style={{ display: 'grid', gap: 8, alignContent: 'start' }}>
                  {ghData.admin_analytics.by_repo.map((rp) => (
                    <div key={rp.project_id} className="card-sub" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <div>
                        <strong>{rp.repo}</strong>
                        <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>
                          Intern contributions: {rp.intern_commits} commits · {rp.intern_pushes} pushes · {rp.intern_pulls} PRs
                        </div>
                      </div>
                      <span className="mono" style={{ fontSize: 12 }}>
                        +{rp.additions} / -{rp.deletions}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </section>
          )}
        </>
      )}

      {selectedTaskId && (
        <TaskDetailModal
          taskId={selectedTaskId}
          me={me}
          people={orgData?.people || []}
          onClose={() => setSelectedTaskId(null)}
          onUpdated={load}
        />
      )}
      {assignModalOpen && (
        <TaskCreateModal
          mode="single"
          people={orgData?.people || []}
          teams={orgData?.teams || []}
          cycles={cycles}
          onClose={() => setAssignModalOpen(false)}
          onCreated={(res) => {
            if (res?.message) setNotice(res.message);
            refreshLive(true);
            onRefreshShell();
          }}
        />
      )}
      {breakModalOpen && (
        <BreakReasonModal
          breakTypes={today?.policy?.break_types}
          onClose={() => setBreakModalOpen(false)}
          onStarted={(next, reason, bt) => {
            setToday(next);
            if (next?.server_time) setSyncOffsetMs(new Date(next.server_time).getTime() - Date.now());
            setNotice(`Started ${bt} break ("${reason}"). Admin notified.`);
            refreshLive(true);
            onRefreshShell();
          }}
        />
      )}
      {forecastAssId && (
        <ForecastDrawer
          assignmentId={forecastAssId}
          onClose={() => setForecastAssId(null)}
        />
      )}
      {addProjOpen && (
        <div className="modalback" onClick={() => setAddProjOpen(false)}>
          <section className="panel modal" style={{ width: 'min(540px, 100%)' }} role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
            <div className="panelhead">
              <div>
                <h2>Add Project &amp; Link GitHub Repository</h2>
                <p>Track public GitHub commits, pushes, pull requests, and Working / Stopped process state.</p>
              </div>
              <button type="button" className="secondary smallbtn" onClick={() => setAddProjOpen(false)}>Close</button>
            </div>
            <form className="formgrid" onSubmit={createDashProject}>
              <label className="full">Project Title
                <input value={projName} onChange={(e) => setProjName(e.target.value)} placeholder="e.g. QEVN Analytics Service (defaults to owner/repo if blank)" />
              </label>
              <label className="full">GitHub Repository URL
                <div style={{ display: 'flex', gap: '0.5rem' }}>
                  <input
                    value={projGithubUrl}
                    onChange={(e) => { setProjGithubUrl(e.target.value); setProjPreview(null); setProjPreviewErr(''); }}
                    placeholder="https://github.com/owner/repo or owner/repo"
                    style={{ flex: 1 }}
                  />
                  {projGithubUrl.trim() && (
                    <button
                      type="button"
                      className="secondary smallbtn"
                      disabled={projPreviewLoading}
                      onClick={async () => {
                        setProjPreviewLoading(true); setProjPreviewErr(''); setProjPreview(null);
                        try {
                          const p = await apiFetch<GithubRepoPreviewResponse>('/github/preview-repo', { method: 'POST', body: { repo_url: projGithubUrl.trim() } });
                          setProjPreview(p);
                          if (!projName.trim()) setProjName(p.full_name.split('/')[1] || p.full_name);
                        } catch (e: any) { setProjPreviewErr(e.message || 'Repository not found or inaccessible'); }
                        finally { setProjPreviewLoading(false); }
                      }}
                    >
                      {projPreviewLoading ? 'Checking…' : 'Preview'}
                    </button>
                  )}
                </div>
                {projPreviewErr && <div style={{ color: 'var(--err,#c0392b)', fontSize: '0.8rem', marginTop: 4 }}>{projPreviewErr}</div>}
                {projPreview && <GithubRepoPreviewCard preview={projPreview} />}
              </label>
              <label>Process Status
                <select value={projProc} onChange={(e) => setProjProc(e.target.value as any)}>
                  <option value="working">Working</option>
                  <option value="stopped">Stopped</option>
                </select>
              </label>
              <label>Webhook Secret (optional)
                <input value={projWebhookSecret} onChange={(e) => setProjWebhookSecret(e.target.value)} placeholder="Optional GitHub HMAC secret" />
              </label>
              <label className="full">Description
                <textarea value={projDesc} onChange={(e) => setProjDesc(e.target.value)} placeholder="Project deliverables and team focus..." />
              </label>
              <div className="btn-row full" style={{ justifyContent: 'flex-end' }}>
                <button type="button" className="secondary" onClick={() => setAddProjOpen(false)}>Cancel</button>
                <button type="submit" className="primary" disabled={busy || (!!projGithubUrl.trim() && !projPreview)}>Connect &amp; Save</button>
              </div>
            </form>
          </section>
        </div>
      )}
    </>
  );
}
