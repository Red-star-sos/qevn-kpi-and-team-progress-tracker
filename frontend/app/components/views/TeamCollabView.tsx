'use client';
import { useEffect, useMemo, useRef, useState } from 'react';
import { apiFetch, apiUpload, hasPerm, fmtDateTime, fmtShortHours, initials, statusLabel } from '../../lib/api';
import type { AssistantCommand, AssistantMessage, CollabProject, GithubRepoPreviewResponse, MeResponse } from '../../lib/types';
import GithubRepoPreviewCard from '../GithubRepoPreviewCard';
import AssistantPanel, { AssistantCards } from '../AssistantPanel';
import TaskDetailModal from '../TaskDetailModal';
import TaskCreateModal from '../TaskCreateModal';
import { AttachmentChip, fileUrl, IMAGE_TYPES, Lightbox, mentionSuggestions, PdfModal, RichBody } from '../CollabChatParts';

type Props = {
  me: MeResponse | null;
  onRefreshShell?: () => void;
};

const CHANNEL_LABELS: Array<{ key: 'general' | 'planning' | 'decisions'; label: string }> = [
  { key: 'general', label: '# general' },
  { key: 'planning', label: '# planning' },
  { key: 'decisions', label: '# decisions' },
];

const PHASE_LABELS: Record<string, string> = {
  plan: 'Plan',
  build: 'Build',
  review: 'Review',
  launch: 'Launch',
};

const IDEA_CATS: Array<{ key: 'feature' | 'workflow' | 'design' | 'optimization'; label: string }> = [
  { key: 'feature', label: 'Feature' },
  { key: 'workflow', label: 'Workflow' },
  { key: 'design', label: 'Design / UX' },
  { key: 'optimization', label: 'Optimization' },
];

function fmtBytes(n: number | null | undefined): string {
  const b = Number(n || 0);
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / (1024 * 1024)).toFixed(1)} MB`;
}

export default function TeamCollabView({ me, onRefreshShell }: Props) {
  const [projects, setProjects] = useState<CollabProject[]>([]);
  const [activeId, setActiveId] = useState<string>('');
  const [workspace, setWorkspace] = useState<any>(null);
  const [tab, setTab] = useState<'chat' | 'git' | 'plan' | 'files' | 'ideas'>('chat');
  const [channel, setChannel] = useState<'general' | 'planning' | 'decisions'>('general');

  // Create Project Modal (+ GitHub public repo + process status)
  const [createProjOpen, setCreateProjOpen] = useState(false);
  const [projName, setProjName] = useState('');
  const [projDesc, setProjDesc] = useState('');
  const [projDue, setProjDue] = useState('');
  const [projGithubUrl, setProjGithubUrl] = useState('');
  const [projPreview, setProjPreview] = useState<GithubRepoPreviewResponse | null>(null);
  const [projPreviewLoading, setProjPreviewLoading] = useState(false);
  const [projPreviewErr, setProjPreviewErr] = useState('');
  const [projProcessStatus, setProjProcessStatus] = useState<'working' | 'stopped'>('working');

  // GitHub connection + live git logger
  const [ghUserInput, setGhUserInput] = useState(me?.user?.github_username || '');
  const [ghConnectedAs, setGhConnectedAs] = useState(me?.user?.github_username || '');
  const [ghAvatar, setGhAvatar] = useState(me?.user?.github_avatar_url || '');
  const [gitEventType, setGitEventType] = useState<'commit' | 'push' | 'pull_request'>('commit');
  const [gitTitle, setGitTitle] = useState('');
  const [gitBranch, setGitBranch] = useState('main');
  const [gitSha, setGitSha] = useState('');
  const [gitAdds, setGitAdds] = useState('24');
  const [gitDels, setGitDels] = useState('6');
  const [syncingGit, setSyncingGit] = useState(false);

  // Chat composer + Ask QEVN Bot & @mention / /slash helpers
  const [msgText, setMsgText] = useState('');
  const [replyTo, setReplyTo] = useState<any>(null);
  const [olderMessages, setOlderMessages] = useState<any[]>([]);
  const [hasMoreOlder, setHasMoreOlder] = useState(true);
  const [searchQ, setSearchQ] = useState('');
  const [searchRes, setSearchRes] = useState<any[] | null>(null);
  const [lightbox, setLightbox] = useState<{ src: string; name: string } | null>(null);
  const [pdfView, setPdfView] = useState<{ src: string; name: string } | null>(null);
  const lastRealtime = useRef(Date.now());
  const [chatFile, setChatFile] = useState<File | null>(null);
  const [botPanelOpen, setBotPanelOpen] = useState(false);
  const [localBotReplies, setLocalBotReplies] = useState<Array<{ id: string; prompt: string; channel: string; reply: AssistantMessage }>>([]);
  const [slashCmds, setSlashCmds] = useState<AssistantCommand[]>([]);
  const [orgPeople, setOrgPeople] = useState<Array<{ name: string; role_title?: string | null; employment_type?: string }>>([]);
  const chatInputFileRef = useRef<HTMLInputElement | null>(null);
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  // Plan & Milestone composer
  const [msTitle, setMsTitle] = useState('');
  const [msDesc, setMsDesc] = useState('');
  const [msPhase, setMsPhase] = useState<'plan' | 'build' | 'review' | 'launch'>('plan');
  const [msOwnerId, setMsOwnerId] = useState('');
  const [msDue, setMsDue] = useState('');
  const [linkTaskId, setLinkTaskId] = useState('');
  const [createTaskOpen, setCreateTaskOpen] = useState(false);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);

  // Files tab upload
  const [fileUpload, setFileUpload] = useState<File | null>(null);
  const [fileNote, setFileNote] = useState('');
  const [fileShareChat, setFileShareChat] = useState(true);

  // Idea Lab form
  const [ideaTitle, setIdeaTitle] = useState('');
  const [ideaDesc, setIdeaDesc] = useState('');
  const [ideaCat, setIdeaCat] = useState<'feature' | 'workflow' | 'design' | 'optimization'>('feature');

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [notice, setNotice] = useState('');

  const tz = me?.user?.timezone;

  async function loadProjects(preferredId?: string) {
    try {
      const list = await apiFetch<CollabProject[]>('/collab/projects');
      const arr = Array.isArray(list) ? list : [];
      setProjects(arr);
      const linked = typeof window !== 'undefined' && !activeId ? new URLSearchParams(window.location.search).get('project') : null;
      const target = preferredId && arr.some((p) => p.id === preferredId) ? preferredId : linked && arr.some((p) => p.id === linked) ? linked : (activeId && arr.some((p) => p.id === activeId) ? activeId : arr[0]?.id || '');
      if (target) setActiveId(target);
      return target;
    } catch (e: any) {
      setErr(e.message || 'Could not load projects');
      return '';
    }
  }

  async function loadWorkspace(pid: string, silent = false) {
    if (!pid) return;
    if (!silent) setLoading(true);
    try {
      const ws = await apiFetch(`/collab/projects/${pid}/workspace`);
      setWorkspace(ws);
    } catch (e: any) {
      if (!silent) setErr(e.message || 'Could not load collaboration workspace');
    } finally {
      if (!silent) setLoading(false);
    }
  }

  useEffect(() => {
    if (!me) return;
    (async () => {
      setLoading(true);
      const id = await loadProjects();
      if (id) await loadWorkspace(id);
      setLoading(false);
    })();
  }, [me?.user?.user_id]);

  useEffect(() => {
    setOlderMessages([]);
    setHasMoreOlder(true);
    setSearchRes(null);
    setSearchQ('');
    if (activeId) loadWorkspace(activeId);
  }, [activeId]);

  // Real-time SSE updates
  useEffect(() => {
    function onRealtime(ev: Event) {
      const detail = (ev as CustomEvent).detail || {};
      const type = String(detail.type || '');
      lastRealtime.current = Date.now();
      if (type.startsWith('collab.') || type === 'attendance.changed' || type === 'attendance.break_started' || type === 'task.updated' || type === 'task.assigned') {
        loadProjects(activeId).catch(() => {});
        if (activeId) loadWorkspace(activeId, true).catch(() => {});
      }
    }
    window.addEventListener('qevn:realtime', onRealtime);
    // Polling fallback: if no realtime event has arrived for 30s (SSE down), refresh quietly every 12s while the tab is visible.
    const poll = setInterval(() => {
      if (activeId && document.visibilityState === 'visible' && Date.now() - lastRealtime.current > 30000) loadWorkspace(activeId, true).catch(() => {});
    }, 12000);
    return () => { window.removeEventListener('qevn:realtime', onRealtime); clearInterval(poll); };
  }, [activeId]);

  useEffect(() => {
    setGhConnectedAs(me?.user?.github_username || '');
    setGhUserInput(me?.user?.github_username || '');
    setGhAvatar(me?.user?.github_avatar_url || '');
  }, [me?.user?.github_username, me?.user?.github_avatar_url]);

  useEffect(() => {
    if (!me) return;
    apiFetch<{ commands: AssistantCommand[] }>('/assistant/commands')
      .then((r) => setSlashCmds(r.commands || []))
      .catch(() => {});
    apiFetch<any>('/admin/organization')
      .then((o) => {
        if (Array.isArray(o?.people)) setOrgPeople(o.people.filter((p: any) => p.status === 'active'));
      })
      .catch(() => {});
  }, [me?.user?.user_id]);

  const project = workspace?.project;
  const members: any[] = workspace?.members || [];
  const allMessages: any[] = useMemo(() => {
    const cur: any[] = workspace?.messages || [];
    const seen = new Set(cur.map((m: any) => m.id));
    return [...olderMessages.filter((m) => !seen.has(m.id)), ...cur];
  }, [workspace?.messages, olderMessages]);
  const milestones: any[] = workspace?.milestones || [];
  const linkedTasks: any[] = workspace?.linked_tasks || [];
  const availableTasks: any[] = workspace?.available_tasks || [];
  const files: any[] = workspace?.files || [];
  const ideas: any[] = workspace?.ideas || [];
  const gitActivities: any[] = workspace?.git_activities || [];
  const gitAnalytics = workspace?.git_analytics || { counts: { commits: 0, pushes: 0, pulls: 0, total: 0 }, series: [], contributors: [] };

  const projectIdSet = useMemo(() => new Set(projects.map((p) => p.id)), [projects]);
  const channelMessages = useMemo(
    () => (searchRes ?? allMessages).filter((m) => (channel === 'general' ? m.channel === 'general' || m.channel === 'files' : m.channel === channel)),
    [allMessages, searchRes, channel],
  );
  const pinnedMessages = useMemo(() => allMessages.filter((m) => m.is_pinned), [allMessages]);

  async function loadOlder() {
    if (!project || allMessages.length === 0) return;
    try {
      const r = await apiFetch<{ items: any[]; has_more: boolean }>(`/collab/projects/${project.id}/messages?before=${encodeURIComponent(allMessages[0].created_at)}&limit=50`);
      setOlderMessages((prev) => [...r.items, ...prev]);
      setHasMoreOlder(r.has_more);
    } catch (e: any) { setErr(e.message || 'Could not load older messages'); }
  }

  async function runSearch(e: React.FormEvent) {
    e.preventDefault();
    if (!project) return;
    if (!searchQ.trim()) { setSearchRes(null); return; }
    try {
      const r = await apiFetch<{ items: any[] }>(`/collab/projects/${project.id}/messages?q=${encodeURIComponent(searchQ.trim())}&limit=100`);
      setSearchRes(r.items);
    } catch (e2: any) { setErr(e2.message || 'Search failed'); }
  }

  async function createProject(e: React.FormEvent) {
    e.preventDefault();
    if (!projName.trim()) return;
    setBusy(true);
    setErr('');
    try {
      const created = await apiFetch('/collab/projects', {
        method: 'POST',
        body: {
          name: projName.trim(),
          description: projDesc.trim() || null,
          due_date: projDue || null,
          github_repo_url: projGithubUrl.trim() || null,
          process_status: projProcessStatus,
          status: 'active',
        },
      });
      setProjName('');
      setProjDesc('');
      setProjDue('');
      setProjGithubUrl('');
      setProjPreview(null); setProjPreviewErr('');
      setProjProcessStatus('working');
      setCreateProjOpen(false);
      await loadProjects(created.id);
      await loadWorkspace(created.id);
      const syncMsg = created?.sync?.error
        ? ` (${created.sync.error})`
        : created?.sync?.synced
          ? ` — synced ${created.sync.synced} GitHub events!`
          : '';
      setNotice(`Project "${created.name}" created.${syncMsg}`);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function updateProjectStatus(status: string) {
    if (!project) return;
    try {
      await apiFetch(`/collab/projects/${project.id}`, {
        method: 'PATCH',
        body: { status },
      });
      await loadProjects(project.id);
      await loadWorkspace(project.id, true);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function toggleProcessStatus(projItem: { id: string; process_status?: string }) {
    const nextState = projItem.process_status === 'stopped' ? 'working' : 'stopped';
    try {
      await apiFetch(`/collab/projects/${projItem.id}`, {
        method: 'PATCH',
        body: { process_status: nextState },
      });
      setNotice(`Project process status set to ${nextState.toUpperCase()}.`);
      await loadProjects(activeId);
      if (activeId) await loadWorkspace(activeId, true);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function syncGithub(pid: string) {
    setSyncingGit(true);
    setErr('');
    try {
      const out = await apiFetch(`/collab/projects/${pid}/github/sync`, { method: 'POST' });
      if (out?.error) {
        setNotice(out.error);
      } else {
        setNotice(`Synced ${out?.synced || 0} new commits/pushes/PRs from GitHub.`);
      }
      await loadProjects(pid);
      await loadWorkspace(pid, true);
    } catch (e: any) {
      setErr(e.message || 'GitHub sync failed');
    } finally {
      setSyncingGit(false);
    }
  }

  async function recordGitActivity(e: React.FormEvent) {
    e.preventDefault();
    if (!project || !gitTitle.trim()) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/collab/projects/${project.id}/github/record`, {
        method: 'POST',
        body: {
          event_type: gitEventType,
          title: gitTitle.trim(),
          branch: gitBranch.trim() || 'main',
          sha: gitSha.trim() || null,
          additions: Number(gitAdds || 0),
          deletions: Number(gitDels || 0),
        },
      });
      setGitTitle('');
      setGitSha('');
      setNotice(`Recorded git ${gitEventType.replace('_', ' ')} and updated analytics graph.`);
      await loadProjects(project.id);
      await loadWorkspace(project.id, true);
    } catch (e: any) {
      setErr(e.message || 'Could not record git activity');
    } finally {
      setBusy(false);
    }
  }

  async function connectGithubAccount(e: React.FormEvent) {
    e.preventDefault();
    if (!ghUserInput.trim()) return;
    setBusy(true);
    setErr('');
    try {
      const res = await apiFetch('/me/github', { method: 'PATCH', body: { github_username: ghUserInput.trim() } });
      setGhConnectedAs(res.github_username);
      setGhAvatar(res.github_avatar_url || '');
      setNotice(`Connected GitHub account @${res.github_username}.`);
      onRefreshShell?.();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function askBotInline(promptText: string) {
    if (!project) return;
    setBusy(true);
    setErr('');
    try {
      const reply = await apiFetch<AssistantMessage>('/assistant/ask', {
        method: 'POST',
        body: { message: promptText.trim(), project_id: project.id },
      });
      setLocalBotReplies((prev) => [...prev, { id: `${Date.now()}`, prompt: promptText.trim(), channel, reply }]);
      setMsgText('');
      setTimeout(() => chatEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }), 50);
    } catch (e: any) {
      setErr(e.message || 'QEVN Assistant could not respond');
    } finally {
      setBusy(false);
    }
  }

  async function sendChatMessage(e: React.FormEvent) {
    e.preventDefault();
    if (!project) return;
    if (!msgText.trim() && !chatFile) return;
    const raw = msgText.trim();
    if (!chatFile && /(^|\s)@qevn\b/i.test(raw)) {
      await askBotInline(raw);
      return;
    }
    setBusy(true);
    setErr('');
    try {
      let attachments: any[] = [];
      if (chatFile) {
        const fd = new FormData();
        fd.append('file', chatFile);
        fd.append('channel', channel);
        fd.append('share_in_chat', raw ? 'false' : 'true');
        if (raw) fd.append('note', raw);
        const uploaded = await apiUpload(`/collab/projects/${project.id}/files/upload`, fd);
        attachments = [{ file_id: uploaded.id, filename: uploaded.filename, content_type: uploaded.content_type, size_bytes: uploaded.size_bytes }];
      }
      if (raw || !chatFile) {
        await apiFetch(`/collab/projects/${project.id}/messages`, {
          method: 'POST',
          body: {
            channel,
            body: raw || `Shared ${chatFile?.name || 'file'}`,
            attachments,
            reply_to_id: replyTo?.id || null,
          },
        });
      }
      setMsgText('');
      setReplyTo(null);
      setChatFile(null);
      if (chatInputFileRef.current) chatInputFileRef.current.value = '';
      await loadWorkspace(project.id, true);
      setTimeout(() => chatEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }), 50);
    } catch (e: any) {
      setErr(e.message || 'Could not send message');
    } finally {
      setBusy(false);
    }
  }

  async function togglePin(messageId: string) {
    if (!project) return;
    try {
      await apiFetch(`/collab/messages/${messageId}/pin`, { method: 'PATCH' });
      await loadWorkspace(project.id, true);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function addMilestone(e: React.FormEvent) {
    e.preventDefault();
    if (!project || !msTitle.trim()) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/collab/projects/${project.id}/milestones`, {
        method: 'POST',
        body: {
          title: msTitle.trim(),
          description: msDesc.trim() || null,
          phase: msPhase,
          owner_id: msOwnerId || null,
          due_date: msDue || null,
        },
      });
      setMsTitle('');
      setMsDesc('');
      setMsDue('');
      setNotice('Milestone added to project plan.');
      await loadProjects(project.id);
      await loadWorkspace(project.id, true);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function setMilestoneStatus(mid: string, status: string) {
    if (!project) return;
    try {
      await apiFetch(`/collab/milestones/${mid}`, {
        method: 'PATCH',
        body: { status },
      });
      await loadProjects(project.id);
      await loadWorkspace(project.id, true);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function attachTask() {
    if (!project || !linkTaskId) return;
    try {
      await apiFetch(`/collab/projects/${project.id}/tasks/${linkTaskId}`, { method: 'POST' });
      setLinkTaskId('');
      setNotice('Task linked to project progress.');
      await loadProjects(project.id);
      await loadWorkspace(project.id, true);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function detachTask(tid: string) {
    if (!project) return;
    try {
      await apiFetch(`/collab/projects/${project.id}/tasks/${tid}`, { method: 'DELETE' });
      await loadProjects(project.id);
      await loadWorkspace(project.id, true);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function uploadFile(e: React.FormEvent) {
    e.preventDefault();
    if (!project || !fileUpload) return;
    setBusy(true);
    setErr('');
    try {
      const fd = new FormData();
      fd.append('file', fileUpload);
      if (fileNote.trim()) fd.append('note', fileNote.trim());
      fd.append('share_in_chat', fileShareChat ? 'true' : 'false');
      fd.append('channel', 'general');
      await apiUpload(`/collab/projects/${project.id}/files/upload`, fd);
      setFileUpload(null);
      setFileNote('');
      setNotice('File uploaded and shared with team.');
      await loadProjects(project.id);
      await loadWorkspace(project.id, true);
    } catch (e: any) {
      setErr(e.message || 'Upload failed');
    } finally {
      setBusy(false);
    }
  }

  async function createIdea(e: React.FormEvent) {
    e.preventDefault();
    if (!project || !ideaTitle.trim()) return;
    setBusy(true);
    setErr('');
    try {
      await apiFetch(`/collab/projects/${project.id}/ideas`, {
        method: 'POST',
        body: {
          title: ideaTitle.trim(),
          description: ideaDesc.trim() || null,
          category: ideaCat,
        },
      });
      setIdeaTitle('');
      setIdeaDesc('');
      setNotice('Idea pitched to team Idea Lab.');
      await loadProjects(project.id);
      await loadWorkspace(project.id, true);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function voteIdea(ideaId: string) {
    if (!project) return;
    try {
      await apiFetch(`/collab/ideas/${ideaId}/vote`, { method: 'POST' });
      await loadWorkspace(project.id, true);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function changeIdeaStatus(ideaId: string, status: string) {
    if (!project) return;
    try {
      await apiFetch(`/collab/ideas/${ideaId}`, { method: 'PATCH', body: { status } });
      await loadWorkspace(project.id, true);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function promoteIdea(ideaId: string) {
    if (!project) return;
    try {
      await apiFetch(`/collab/ideas/${ideaId}/promote`, { method: 'POST' });
      setNotice('Idea promoted directly into Project Plan milestones.');
      await loadProjects(project.id);
      await loadWorkspace(project.id, true);
      setTab('plan');
    } catch (e: any) {
      setErr(e.message);
    }
  }

  const onlineCount = members.filter((m) => m.attendance_status === 'working' || m.attendance_status === 'on_break').length;

  return (
    <>
      {err && (
        <div className="errorbox" role="alert">
          <span>{err}</span>
          <button type="button" onClick={() => setErr('')}>×</button>
        </div>
      )}
      {notice && (
        <div className="hint">
          <span>{notice}</span>
          <button type="button" className="secondary smallbtn" onClick={() => setNotice('')}>Dismiss</button>
        </div>
      )}

      {/* GitHub Connect Bar + Project Switcher + Add Project */}
      <section className="panel" style={{ padding: '14px 18px', marginBottom: 16 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
            {ghAvatar ? (
              <img src={ghAvatar} alt={ghConnectedAs || 'GitHub'} style={{ width: 32, height: 32, borderRadius: '50%', border: '1px solid var(--line)' }} />
            ) : (
              <span className="material-symbols-outlined" style={{ fontSize: 24, color: 'var(--green)' }} aria-hidden="true">code</span>
            )}
            <div style={{ minWidth: 0 }}>
              <strong style={{ fontSize: 13 }}>
                {ghConnectedAs ? `GitHub Connected: @${ghConnectedAs}` : 'Connect Your GitHub Account'}
              </strong>
              <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>
                {ghConnectedAs
                  ? 'Commits, pushes, and pull requests from your handle link directly into project analytics.'
                  : 'Link your GitHub handle so public repo commits and pushes track under your profile.'}
              </div>
            </div>
          </div>

          <form onSubmit={connectGithubAccount} style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <input
              value={ghUserInput}
              onChange={(e) => setGhUserInput(e.target.value)}
              placeholder="@github-username"
              style={{ border: '1px solid var(--line)', borderRadius: 8, padding: '7px 10px', fontSize: 12.5, background: 'var(--surface)', color: 'var(--ink)' }}
            />
            <button type="submit" className="secondary smallbtn" disabled={busy || !ghUserInput.trim()}>
              {ghConnectedAs ? 'Update GitHub' : 'Connect GitHub'}
            </button>
            <button type="button" className="primary smallbtn" onClick={() => setCreateProjOpen(true)}>
              + Add Project
            </button>
          </form>
        </div>
      </section>

      {/* Top Project Selector + Admin Repo List */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 16 }}>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', minWidth: 0 }}>
          {projects.map((p) => (
            <button
              key={p.id}
              type="button"
              className={`tab ${activeId === p.id ? 'active' : ''}`}
              onClick={() => setActiveId(p.id)}
            >
              {p.name} ({p.progress_pct}%)
            </button>
          ))}
        </div>
      </div>

      {/* Compact Repo & Process List (Title Box + Repo Link + Working/Stopped) */}
      {projects.length > 0 && (
        <section className="panel" style={{ padding: '14px 18px', marginBottom: 16 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10, gap: 8 }}>
            <strong style={{ fontSize: 13 }}>Tracked Repositories &amp; Active Process Status</strong>
            <small style={{ color: 'var(--muted)' }}>Click Working / Stopped to update current process state</small>
          </div>
          <div style={{ display: 'grid', gap: 8 }}>
            {projects.map((p) => (
              <div key={p.id} className="repo-row">
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', minWidth: 0 }}>
                  <span className="repo-title-box">{p.name}</span>
                  {p.github_repo_url ? (
                    <a href={p.github_repo_url} target="_blank" rel="noreferrer" className="more" style={{ fontSize: 12.5 }}>
                      {p.github_owner}/{p.github_repo} ↗
                    </a>
                  ) : (
                    <span style={{ fontSize: 12, color: 'var(--muted)' }}>No public GitHub repo attached</span>
                  )}
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <span className="pill neutral">{p.commit_count ?? 0} commits · {p.push_count ?? 0} pushes · {p.pr_count ?? 0} PRs</span>
                  <button
                    type="button"
                    className={`process-pill ${p.process_status === 'stopped' ? 'stopped' : 'working'}`}
                    onClick={() => toggleProcessStatus(p)}
                    title="Toggle process status"
                  >
                    <span className={`presence-dot ${p.process_status === 'stopped' ? 'logged_out_ended' : 'working'}`} />
                    <span>{p.process_status === 'stopped' ? 'Stopped' : 'Working'}</span>
                  </button>
                  {p.github_repo_url && (
                    <button
                      type="button"
                      className="secondary smallbtn"
                      disabled={syncingGit}
                      onClick={() => syncGithub(p.id)}
                    >
                      {syncingGit && activeId === p.id ? 'Syncing…' : 'Sync'}
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {loading && !project ? (
        <div style={{ display: 'grid', gap: 16 }} aria-busy="true" aria-label="Loading collaboration workspace">
          <div className="skel-card" style={{ height: 112 }} />
          <div className="dash-hero-grid">
            <div className="skel-card" style={{ height: 340 }} />
            <div className="skel-card" style={{ height: 340 }} />
          </div>
        </div>
      ) : !project ? (
        <section className="panel">
          <div className="empty">
            <b>No collaboration projects yet</b>
            <small>Create a shared room for team chat, planning milestones, files, and brainstorming.</small>
            <button type="button" className="primary smallbtn" onClick={() => setCreateProjOpen(true)} style={{ marginTop: 8 }}>
              Create First Project
            </button>
          </div>
        </section>
      ) : (
        <>
          {/* Project Progress Summary Banner */}
          <section className="cycle-hero">
            <div style={{ flex: 1, minWidth: 260 }}>
              <div className="eyebrow">Live Collaboration Project · Lead: {project.lead_name || 'Admin'}</div>
              <h2 style={{ margin: '6px 0 4px', color: 'var(--green)', fontSize: 20 }}>{project.name}</h2>
              <p style={{ margin: 0, color: 'var(--muted)', fontSize: 13 }}>{project.description || 'Team execution & discussion room.'}</p>
            </div>
            <div className="cycle-hero-box">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <strong style={{ fontSize: 13 }}>Overall Progress</strong>
                <span className="mono" style={{ fontWeight: 700, color: 'var(--green)' }}>{project.progress_pct}%</span>
              </div>
              <div className="progress" style={{ marginTop: 0 }}>
                <i className="bar-fill" style={{ width: `${project.progress_pct}%` }} />
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, fontSize: 12, color: 'var(--muted)' }}>
                <span>{milestones.filter((m) => m.status === 'done').length}/{milestones.length} milestones · {linkedTasks.filter((t) => t.status === 'accepted_completed').length}/{linkedTasks.length} tasks</span>
                <select
                  aria-label="Project status"
                  value={project.status}
                  onChange={(e) => updateProjectStatus(e.target.value)}
                  style={{ border: '1px solid var(--line)', borderRadius: 6, padding: '3px 7px', fontSize: 11.5, background: 'var(--surface)', color: 'var(--ink)' }}
                >
                  <option value="planning">Planning</option>
                  <option value="active">Active</option>
                  <option value="at_risk">At risk</option>
                  <option value="completed">Completed</option>
                </select>
              </div>
            </div>
          </section>

          {/* Sub-Tabs */}
          <div className="tabs">
            <button className={`tab ${tab === 'chat' ? 'active' : ''}`} onClick={() => setTab('chat')}>
              Live Team Chat ({allMessages.length})
            </button>
            <button className={`tab ${tab === 'git' ? 'active' : ''}`} onClick={() => setTab('git')}>
              GitHub &amp; Analytics ({gitAnalytics?.counts?.total || 0})
            </button>
            <button className={`tab ${tab === 'plan' ? 'active' : ''}`} onClick={() => setTab('plan')}>
              Discuss &amp; Plan ({milestones.length + linkedTasks.length})
            </button>
            <button className={`tab ${tab === 'files' ? 'active' : ''}`} onClick={() => setTab('files')}>
              Shared Files ({files.length})
            </button>
            <button className={`tab ${tab === 'ideas' ? 'active' : ''}`} onClick={() => setTab('ideas')}>
              Idea Lab ({ideas.length})
            </button>
          </div>

          <div className="collab-layout">
            {/* Primary Left Pane */}
            <div style={{ minWidth: 0 }}>
              {tab === 'chat' && (
                <section className="panel">
                  <div className="panelhead">
                    <div>
                      <h2>Project Chat</h2>
                      <p>Real-time team discussion. Admins are badged clearly so instructions & sign-offs stand out.</p>
                    </div>
                      <div className="btn-row">
                        <button
                          type="button"
                          className="smallbtn"
                          style={{
                            background: botPanelOpen ? 'var(--brand-lime)' : 'var(--surface-muted)',
                            color: '#0D1F18',
                            border: '1px solid var(--line)',
                            fontWeight: 700,
                            borderRadius: 8,
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: 5,
                            cursor: 'pointer',
                          }}
                          onClick={() => setBotPanelOpen((v) => !v)}
                        >
                          <span className="material-symbols-outlined" style={{ fontSize: 16 }} aria-hidden="true">smart_toy</span>
                          <span>{botPanelOpen ? 'Hide Ask QEVN Bot' : 'Ask QEVN Bot'}</span>
                        </button>
                        {CHANNEL_LABELS.map((c) => (
                          <button
                            key={c.key}
                            type="button"
                            className={channel === c.key ? 'primary smallbtn' : 'secondary smallbtn'}
                            onClick={() => setChannel(c.key)}
                          >
                            {c.label}
                          </button>
                        ))}
                      </div>
                    </div>

                    {botPanelOpen && (
                      <div className="card-sub" style={{ padding: 0, marginBottom: 14, overflow: 'hidden', height: 390 }}>
                        <div className="assistant-head" style={{ padding: '10px 14px' }}>
                          <strong style={{ fontSize: 13, color: 'var(--green)' }}>Ask QEVN Bot (Private Scope-Aware Assistant)</strong>
                          <button type="button" className="secondary smallbtn" onClick={() => setBotPanelOpen(false)}>Close</button>
                        </div>
                        <div style={{ height: 'calc(100% - 48px)' }}>
                          <AssistantPanel projectId={project.id} projectName={project.name} timezone={tz} />
                        </div>
                      </div>
                    )}

                  {pinnedMessages.length > 0 && (
                    <div className="hint" style={{ alignItems: 'flex-start', flexDirection: 'column', gap: 4 }}>
                      <strong style={{ fontSize: 11.5, textTransform: 'uppercase', letterSpacing: '0.06em' }}>Pinned Announcement</strong>
                      <span style={{ fontSize: 12.5 }}>
                        <strong>{pinnedMessages[pinnedMessages.length - 1].author_name}:</strong> {pinnedMessages[pinnedMessages.length - 1].body}
                      </span>
                    </div>
                  )}

                  <form onSubmit={runSearch} className="connectrow" style={{ marginBottom: 8 }}>
                    <input value={searchQ} onChange={(e) => { setSearchQ(e.target.value); if (!e.target.value) setSearchRes(null); }} placeholder="Search messages in this project…" aria-label="Search messages" />
                    <button className="secondary smallbtn">Search</button>
                    {searchRes && <button type="button" className="secondary smallbtn" onClick={() => { setSearchRes(null); setSearchQ(''); }}>Clear ({searchRes.length})</button>}
                  </form>
                  <div className="chat-feed">
                    {!searchRes && allMessages.length >= 250 && hasMoreOlder && (
                      <div style={{ textAlign: 'center' }}><button type="button" className="secondary smallbtn" onClick={loadOlder}>Load older messages</button></div>
                    )}
                    {channelMessages.length === 0 ? (
                      <div className="empty">
                        <b>No messages in #{channel} yet</b>
                        <small>Start the conversation below — Admins, devs, and interns see updates immediately.</small>
                      </div>
                    ) : (
                      channelMessages.map((m) => {
                        const parent = m.reply_to_id ? (allMessages.find((x) => x.id === m.reply_to_id) || (m.reply_body ? { author_name: m.reply_author_name, body: m.reply_body } : null)) : null;
                        return (
                          <article key={m.id} className={`chat-bubble ${m.author_is_admin ? 'admin' : ''}`}>
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                              <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, flexWrap: 'wrap' }}>
                                <div className="avatar" style={{ width: 28, height: 28, fontSize: 10.5 }}>
                                  {m.author_avatar_url ? <img src={m.author_avatar_url} alt={m.author_name} className="avatar-img" /> : initials(m.author_name)}
                                </div>
                                <strong style={{ fontSize: 13 }}>{m.author_name}</strong>
                                {m.author_is_admin && <span className="admin-badge">Admin</span>}
                                <span className="role-chip-sm">{m.author_role_title || m.author_employment_type}</span>
                                {m.is_pinned && <span className="pill info">Pinned</span>}
                              </div>
                              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                                <small style={{ color: 'var(--muted)', fontSize: 11 }}>{fmtDateTime(m.created_at, tz)}</small>
                                <button type="button" className="ghost smallbtn" style={{ padding: '2px 7px', minHeight: 24 }} onClick={() => setReplyTo(m)}>Reply</button>
                                <button type="button" className="ghost smallbtn" style={{ padding: '2px 7px', minHeight: 24 }} onClick={() => togglePin(m.id)}>
                                  {m.is_pinned ? 'Unpin' : 'Pin'}
                                </button>
                              </div>
                            </div>

                            {parent && (
                              <div style={{ fontSize: 11.5, color: 'var(--muted)', paddingLeft: 10, borderLeft: '2px solid var(--line-strong)' }}>
                                Replying to <strong>{parent.author_name}</strong>: {String(parent.body).slice(0, 90)}
                              </div>
                            )}

                            <div style={{ fontSize: 13.5, lineHeight: 1.5, whiteSpace: 'pre-wrap' }}><RichBody body={m.body} projectIds={projectIdSet} onOpenTask={setSelectedTaskId} /></div>

                            {Array.isArray(m.attachments) && m.attachments.length > 0 && (
                              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, marginTop: 4 }}>
                                {m.attachments.map((att: any, idx: number) => (
                                  <AttachmentChip key={att.file_id || idx} att={att} fmtBytes={fmtBytes}
                                    onImage={(x) => setLightbox({ src: fileUrl(x.file_id, true), name: x.filename })}
                                    onPdf={(x) => setPdfView({ src: fileUrl(x.file_id, true), name: x.filename })} />
                                ))}
                              </div>
                            )}
                          </article>
                        );
                      })
                    )}
                    {localBotReplies.filter((item) => item.channel === channel).map((item) => (
                      <article key={item.id} className="bot-bubble assistant" style={{ borderColor: 'var(--mid-green)' }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <span className="pill">QEVN Bot</span>
                            <small style={{ color: 'var(--muted)' }}>Private reply to “{item.prompt}” (only visible to you)</small>
                          </div>
                          <button
                            type="button"
                            className="ghost smallbtn"
                            style={{ minHeight: 24, padding: '2px 8px' }}
                            onClick={() => setLocalBotReplies((prev) => prev.filter((x) => x.id !== item.id))}
                          >
                            Dismiss
                          </button>
                        </div>
                        <div style={{ fontSize: 13, lineHeight: 1.5, whiteSpace: 'pre-wrap' }}>{item.reply.body}</div>
                        <AssistantCards cards={item.reply.cards} />
                        {item.reply.suggestions && item.reply.suggestions.length > 0 && (
                          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                            {item.reply.suggestions.map((sg) => (
                              <button key={sg} type="button" className="slash-chip" onClick={() => askBotInline(sg)}>
                                {sg}
                              </button>
                            ))}
                          </div>
                        )}
                      </article>
                    ))}
                    <div ref={chatEndRef} />
                  </div>

                  {slashCmds.length > 0 && (
                    <div className="slash-bar" style={{ borderTop: '1px solid var(--line)', padding: '8px 0 2px', marginTop: 10 }}>
                      {slashCmds.map((sc) => (
                        <button
                          key={sc.command}
                          type="button"
                          className="slash-chip"
                          title={sc.hint}
                          onClick={() => {
                            if (sc.command === '/person' || sc.command === '/project') {
                              setMsgText(`@qevn ${sc.command} `);
                            } else {
                              askBotInline(sc.command);
                            }
                          }}
                        >
                          {sc.command}
                        </button>
                      ))}
                    </div>
                  )}

                  {(() => {
                    const sg = mentionSuggestions(msgText, members, [...linkedTasks, ...availableTasks], projects);
                    if (!sg) return null;
                    return (
                      <div className="mention-popover" role="listbox" aria-label={sg.kind === '@' ? 'Mention suggestions' : 'Task and project suggestions'} style={{ marginTop: 8 }}>
                        {sg.items.map((it) => (
                          <button key={it.label + it.sub} type="button" className="mention-item"
                            onClick={() => setMsgText((cur) => cur.replace(sg.re, (full) => (full.startsWith(' ') ? ' ' : '') + it.value))}>
                            <strong>{it.label}</strong>
                            <small style={{ color: 'var(--muted)' }}>{it.sub}</small>
                          </button>
                        ))}
                      </div>
                    );
                  })()}

                  <form onSubmit={sendChatMessage} style={{ display: 'grid', gap: 10, marginTop: 10, paddingTop: 10, borderTop: '1px solid var(--line)' }}>
                    {replyTo && (
                      <div className="hint" style={{ marginBottom: 0 }}>
                        <span>Replying to <strong>{replyTo.author_name}</strong>: “{String(replyTo.body).slice(0, 70)}”</span>
                        <button type="button" className="secondary smallbtn" onClick={() => setReplyTo(null)}>Cancel</button>
                      </div>
                    )}
                    {chatFile && (
                      <div className="hint" style={{ marginBottom: 0 }}>
                        <span>Attached: <strong>{chatFile.name}</strong> ({fmtBytes(chatFile.size)})</span>
                        <button type="button" className="secondary smallbtn" onClick={() => setChatFile(null)}>Remove</button>
                      </div>
                    )}
                    <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                      <input
                        value={msgText}
                        onChange={(e) => setMsgText(e.target.value)}
                        placeholder={`Message #${channel} (@ mention a teammate, # link a task or project, @qevn to ask the bot privately)...`}
                        style={{
                          flex: 1,
                          minWidth: 200,
                          border: '1px solid var(--line)',
                          borderRadius: 10,
                          padding: '10px 14px',
                          background: 'var(--surface)',
                          color: 'var(--ink)',
                        }}
                      />
                      <input
                        ref={chatInputFileRef}
                        type="file"
                        hidden
                        onChange={(e) => setChatFile(e.target.files?.[0] || null)}
                      />
                      <button
                        type="button"
                        className="secondary smallbtn"
                        onClick={() => setMsgText((cur) => (cur.startsWith('@qevn ') ? cur : `@qevn ${cur}`))}
                        title="Insert @qevn private progress prompt"
                      >
                        @qevn
                      </button>
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => chatInputFileRef.current?.click()}
                        title="Attach file to message"
                      >
                        <span className="material-symbols-outlined" style={{ fontSize: 18 }} aria-hidden="true">attach_file</span>
                        <span>File</span>
                      </button>
                      <button type="submit" className="primary" disabled={busy || (!msgText.trim() && !chatFile)}>
                        Send
                      </button>
                    </div>
                  </form>
                </section>
              )}

              {tab === 'git' && (
                <div style={{ display: 'grid', gap: 18 }}>
                  {/* Repo KPI Tiles */}
                  <div className="grid-3">
                    <article className="stat">
                      <span>Commits Tracked</span>
                      <b>{gitAnalytics?.counts?.commits || 0}</b>
                      <small>{project.github_repo_url ? `${project.github_owner}/${project.github_repo}` : 'Manual & synced commits'}</small>
                    </article>
                    <article className="stat">
                      <span>Git Pushes</span>
                      <b>{gitAnalytics?.counts?.pushes || 0}</b>
                      <small>Active process: <strong>{project.process_status === 'stopped' ? 'Stopped' : 'Working'}</strong></small>
                    </article>
                    <article className="stat">
                      <span>Pull Requests / Syncs</span>
                      <b>{gitAnalytics?.counts?.pulls || 0}</b>
                      <small>{project.last_synced_at ? `Synced ${fmtDateTime(project.last_synced_at, tz)}` : 'Ready to sync'}</small>
                    </article>
                  </div>

                  {/* Analytical Graph: 7-day Commits / Pushes / PRs */}
                  <section className="panel">
                    <div className="panelhead">
                      <div>
                        <h2>Git Activity Analytical Graph (7 Days)</h2>
                        <p>Live distribution of commits, pushes, and pull requests across the team</p>
                      </div>
                      <div className="btn-row">
                        <span className="pill">Commits</span>
                        <span className="pill info">Pushes</span>
                        <span className="pill warn">Pulls</span>
                        {project.github_repo_url && (
                          <button type="button" className="secondary smallbtn" disabled={syncingGit} onClick={() => syncGithub(project.id)}>
                            {syncingGit ? 'Syncing…' : 'Sync Public Repo'}
                          </button>
                        )}
                      </div>
                    </div>
                    {project.github_repo_url && (
                      <div style={{ fontSize: 11.5, color: 'var(--muted)', marginBottom: 10 }}>
                        Real-time GitHub Webhook endpoint: <code className="mono">/github/webhook/{project.id}</code> (accepts GitHub <code className="mono">push</code> &amp; <code className="mono">pull_request</code> events)
                      </div>
                    )}

                    {(() => {
                      const series: any[] = gitAnalytics?.series || [];
                      const maxVal = Math.max(1, ...series.map((s) => Math.max(s.commits || 0, s.pushes || 0, s.pulls || 0)));
                      return (
                        <div className="git-chart-grid">
                          {series.map((pt) => {
                            const hC = pt.commits ? Math.max(8, Math.round((pt.commits / maxVal) * 100)) : 4;
                            const hP = pt.pushes ? Math.max(8, Math.round((pt.pushes / maxVal) * 100)) : 4;
                            const hR = pt.pulls ? Math.max(8, Math.round((pt.pulls / maxVal) * 100)) : 4;
                            return (
                              <div key={pt.day} className="git-day-col" title={`${pt.day}: ${pt.commits} commits, ${pt.pushes} pushes, ${pt.pulls} PRs`}>
                                <span className="mono" style={{ fontSize: 10.5, color: 'var(--muted)' }}>
                                  {(pt.commits + pt.pushes + pt.pulls) || 0}
                                </span>
                                <div className="git-bars-pair">
                                  <div className="git-bar commits" style={{ height: `${hC}%` }} title={`Commits: ${pt.commits}`} />
                                  <div className="git-bar pushes" style={{ height: `${hP}%` }} title={`Pushes: ${pt.pushes}`} />
                                  <div className="git-bar pulls" style={{ height: `${hR}%` }} title={`Pulls: ${pt.pulls}`} />
                                </div>
                                <span style={{ fontSize: 11, fontWeight: pt.label === 'Today' ? 700 : 500, color: pt.label === 'Today' ? 'var(--green)' : 'var(--muted)' }}>
                                  {pt.label}
                                </span>
                              </div>
                            );
                          })}
                        </div>
                      );
                    })()}

                    {gitAnalytics?.contributors?.length > 0 && (
                      <div style={{ marginTop: 16, display: 'grid', gap: 8 }}>
                        <strong style={{ fontSize: 12.5 }}>Contributor Velocity</strong>
                        {gitAnalytics.contributors.map((c: any) => {
                          const maxC = Math.max(1, gitAnalytics.contributors[0]?.total || 1);
                          return (
                            <div key={c.name} style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: 12 }}>
                              <span style={{ width: 130, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontWeight: 600 }}>{c.name}</span>
                              <div className="progress" style={{ flex: 1, marginTop: 0 }}>
                                <i className="bar-fill" style={{ width: `${Math.round((c.total / maxC) * 100)}%` }} />
                              </div>
                              <span className="mono" style={{ fontSize: 11.5, color: 'var(--muted)' }}>
                                {c.commits}c · {c.pushes}p · {c.pulls}pr
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </section>

                  {/* Record Git Command / Event + Feed */}
                  <section className="panel">
                    <div className="panelhead">
                      <div>
                        <h2>Log Commit, Push, or Pull Request</h2>
                        <p>Record local git commands live — immediately updates the analytical graph and Admin list.</p>
                      </div>
                    </div>
                    <form className="formgrid" onSubmit={recordGitActivity} style={{ marginBottom: 16 }}>
                      <label>Git Command / Event
                        <select value={gitEventType} onChange={(e) => setGitEventType(e.target.value as any)}>
                          <option value="commit">git commit</option>
                          <option value="push">git push</option>
                          <option value="pull_request">pull_request / git pull</option>
                        </select>
                      </label>
                      <label>Branch
                        <input value={gitBranch} onChange={(e) => setGitBranch(e.target.value)} placeholder="main" />
                      </label>
                      <label className="full">Commit / Push / PR Message
                        <input value={gitTitle} onChange={(e) => setGitTitle(e.target.value)} placeholder="e.g. feat: add realtime break alerts and repo analytics" required />
                      </label>
                      <label>Commit SHA (optional)
                        <input value={gitSha} onChange={(e) => setGitSha(e.target.value)} placeholder="auto-generated if blank" />
                      </label>
                      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                        <label>+ Additions
                          <input type="number" min={0} value={gitAdds} onChange={(e) => setGitAdds(e.target.value)} />
                        </label>
                        <label>- Deletions
                          <input type="number" min={0} value={gitDels} onChange={(e) => setGitDels(e.target.value)} />
                        </label>
                      </div>
                      <div className="full">
                        <button type="submit" className="primary smallbtn" disabled={busy || !gitTitle.trim()}>
                          {busy ? 'Recording…' : 'Record Git Event & Update Graph'}
                        </button>
                      </div>
                    </form>

                    {gitActivities.length === 0 ? (
                      <div className="empty"><b>No commits, pushes, or pull requests recorded yet.</b><small>Attach a public GitHub repo and click Sync, or record a git command above.</small></div>
                    ) : (
                      <div className="tablewrap">
                        <table>
                          <thead><tr><th>Type</th><th>Message / PR</th><th>Author</th><th>Branch</th><th>Diff</th><th>When</th></tr></thead>
                          <tbody>
                            {gitActivities.map((g) => (
                              <tr key={g.id}>
                                <td>
                                  <span className={`pill ${g.event_type === 'pull_request' ? 'warn' : g.event_type === 'push' ? 'info' : ''}`}>
                                    {g.event_type.replace('_', ' ')}
                                  </span>
                                </td>
                                <td>
                                  {g.html_url ? (
                                    <a href={g.html_url} target="_blank" rel="noreferrer" className="more">{g.title} ↗</a>
                                  ) : (
                                    <strong>{g.title}</strong>
                                  )}
                                  {g.sha && <div><small className="mono" style={{ color: 'var(--muted)' }}>{g.sha}</small></div>}
                                  {Array.isArray(g.changed_files) && g.changed_files.length > 0 && (
                                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 4 }}>
                                      {g.changed_files.slice(0, 4).map((cf: string) => (
                                        <span key={cf} className="code-file-chip">{cf}</span>
                                      ))}
                                    </div>
                                  )}
                                </td>
                                <td>{g.linked_user_name || g.author_name || g.author_login || '—'}</td>
                                <td className="mono">{g.branch || 'main'}</td>
                                <td className="mono" style={{ fontSize: 11.5 }}>+{g.additions || 0} / -{g.deletions || 0}</td>
                                <td>{fmtDateTime(g.occurred_at, tz)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </section>
                </div>
              )}

              {tab === 'plan' && (
                <div style={{ display: 'grid', gap: 18 }}>
                  <section className="panel">
                    <div className="panelhead">
                      <div>
                        <h2>Project Roadmap & Milestones</h2>
                        <p>Plan phases together and update milestone status to update project progress automatically.</p>
                      </div>
                    </div>

                    <form className="formgrid" onSubmit={addMilestone} style={{ marginBottom: 18 }}>
                      <label>Milestone title
                        <input value={msTitle} onChange={(e) => setMsTitle(e.target.value)} placeholder="e.g. Finalize API integration & QA" required />
                      </label>
                      <label>Phase
                        <select value={msPhase} onChange={(e) => setMsPhase(e.target.value as any)}>
                          <option value="plan">Plan</option>
                          <option value="build">Build</option>
                          <option value="review">Review</option>
                          <option value="launch">Launch</option>
                        </select>
                      </label>
                      <label>Owner
                        <select value={msOwnerId} onChange={(e) => setMsOwnerId(e.target.value)}>
                          <option value="">Any team member</option>
                          {members.map((m) => (
                            <option key={m.id} value={m.id}>{m.name} ({m.is_admin ? 'Admin' : m.employment_type})</option>
                          ))}
                        </select>
                      </label>
                      <label>Target date
                        <input type="date" value={msDue} onChange={(e) => setMsDue(e.target.value)} />
                      </label>
                      <label className="full">Plan notes / details
                        <input value={msDesc} onChange={(e) => setMsDesc(e.target.value)} placeholder="Scope, dependencies, or expected outcome..." />
                      </label>
                      <div className="full">
                        <button type="submit" className="primary smallbtn" disabled={busy}>+ Add Milestone</button>
                      </div>
                    </form>

                    {milestones.length === 0 ? (
                      <div className="empty"><b>No milestones yet</b><small>Add planning steps above to track progress cleanly.</small></div>
                    ) : (
                      <div style={{ display: 'grid', gap: 10 }}>
                        {milestones.map((m) => (
                          <div key={m.id} className="card-sub" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                            <div style={{ minWidth: 0, flex: 1 }}>
                              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                                <span className="pill neutral">{PHASE_LABELS[m.phase] || m.phase}</span>
                                <strong>{m.title}</strong>
                              </div>
                              {m.description && <div style={{ fontSize: 12.5, color: 'var(--muted)', marginTop: 4 }}>{m.description}</div>}
                              <div style={{ fontSize: 11.5, color: 'var(--muted)', marginTop: 4 }}>
                                Owner: {m.owner_name || 'Shared'} {m.due_date ? `· Due ${m.due_date}` : ''}
                              </div>
                            </div>
                            <select
                              aria-label={`Milestone status for ${m.title}`}
                              value={m.status}
                              onChange={(e) => setMilestoneStatus(m.id, e.target.value)}
                              style={{ border: '1px solid var(--line)', borderRadius: 8, padding: '6px 10px', fontSize: 12.5, background: 'var(--surface)', color: 'var(--ink)' }}
                            >
                              <option value="todo">To Do</option>
                              <option value="in_progress">In Progress</option>
                              <option value="done">Done</option>
                              <option value="blocked">Blocked</option>
                            </select>
                          </div>
                        ))}
                      </div>
                    )}
                  </section>

                  <section className="panel">
                    <div className="panelhead">
                      <div>
                        <h2>Linked Tasks Tracking Progress</h2>
                        <p>Accepted tasks automatically raise project completion %.</p>
                      </div>
                      <div className="btn-row">
                        <select
                          aria-label="Select task to link"
                          value={linkTaskId}
                          onChange={(e) => setLinkTaskId(e.target.value)}
                          style={{ border: '1px solid var(--line)', borderRadius: 8, padding: '7px 10px', fontSize: 12.5, background: 'var(--surface)', color: 'var(--ink)' }}
                        >
                          <option value="">Link an existing task...</option>
                          {availableTasks.map((t) => (
                            <option key={t.id} value={t.id}>{t.title} ({t.owner_name || 'Unassigned'})</option>
                          ))}
                        </select>
                        <button type="button" className="secondary smallbtn" disabled={!linkTaskId} onClick={attachTask}>Link Task</button>
                        {hasPerm(me, 'tasks', 'create') && <button type="button" className="primary smallbtn" onClick={() => setCreateTaskOpen(true)}>+ Create Task</button>}
                      </div>
                    </div>
                    {linkedTasks.length === 0 ? (
                      <div className="empty"><b>No linked tasks yet</b><small>Link assigned tasks above so team members can inspect live task status from this project.</small></div>
                    ) : (
                      <div style={{ display: 'grid', gap: 8 }}>
                        {linkedTasks.map((t) => (
                          <div key={t.id} className="card-sub" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                            <div style={{ cursor: 'pointer', flex: 1, minWidth: 0 }} onClick={() => setSelectedTaskId(t.id)}>
                              <strong>{t.title}</strong>
                              <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                                {t.owner_name || 'Queue'} ({t.owner_employment_type || 'team'}) · Priority {t.priority}
                              </div>
                            </div>
                            <div className="btn-row">
                              <span className={`pill ${t.status === 'accepted_completed' ? '' : t.status === 'blocked' || t.overdue ? 'bad' : 'info'}`}>
                                {statusLabel(t.status)}
                              </span>
                              <button type="button" className="ghost smallbtn" onClick={() => detachTask(t.id)}>Unlink</button>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </section>
                </div>
              )}

              {tab === 'files' && (
                <section className="panel">
                  <div className="panelhead">
                    <div>
                      <h2>Project Shared Files</h2>
                      <p>Upload design docs, specs, builds, or references stored securely in workspace object storage (max 25 MB).</p>
                    </div>
                  </div>
                  <form className="formgrid" onSubmit={uploadFile} style={{ marginBottom: 18 }}>
                    <label>Choose file
                      <input type="file" onChange={(e) => setFileUpload(e.target.files?.[0] || null)} required />
                    </label>
                    <label>File note (optional)
                      <input value={fileNote} onChange={(e) => setFileNote(e.target.value)} placeholder="Version 1 wireframe / API contract..." />
                    </label>
                    <label className="full" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <input type="checkbox" checked={fileShareChat} onChange={(e) => setFileShareChat(e.target.checked)} />
                      Also announce this file inside #general team chat
                    </label>
                    <div className="full">
                      <button type="submit" className="primary smallbtn" disabled={busy || !fileUpload}>
                        {busy ? 'Uploading…' : 'Upload & Share File'}
                      </button>
                    </div>
                  </form>

                  {files.length === 0 ? (
                    <div className="empty"><b>No shared files yet</b><small>Upload a file above or attach directly inside Team Chat.</small></div>
                  ) : (
                    <div className="tablewrap">
                      <table>
                        <thead><tr><th>Filename</th><th>Uploaded by</th><th>Size</th><th>Shared</th><th></th></tr></thead>
                        <tbody>
                          {files.map((f) => (
                            <tr key={f.id}>
                              <td>
                                {IMAGE_TYPES.includes(String(f.content_type || '').toLowerCase()) && (
                                  <button type="button" onClick={() => setLightbox({ src: fileUrl(f.id, true), name: f.filename })} style={{ border: 0, padding: 0, background: 'none', cursor: 'zoom-in', float: 'left', marginRight: 8 }} aria-label={`Preview ${f.filename}`}>
                                    <img src={fileUrl(f.id, true)} alt="" loading="lazy" style={{ width: 44, height: 44, objectFit: 'cover', borderRadius: 6 }} />
                                  </button>)}
                                <strong>{f.filename}</strong>
                                {String(f.content_type || '').toLowerCase() === 'application/pdf' && <> <button type="button" className="pill" style={{ cursor: 'pointer', border: 0 }} onClick={() => setPdfView({ src: fileUrl(f.id, true), name: f.filename })}>PDF · Preview</button></>}
                                {f.note && <div><small style={{ color: 'var(--muted)' }}>{f.note}</small></div>}
                              </td>
                              <td>{f.uploader_name} <span className="role-chip-sm">{f.uploader_employment_type}</span></td>
                              <td className="mono">{fmtBytes(f.size_bytes)}</td>
                              <td>{fmtDateTime(f.created_at, tz)}</td>
                              <td>
                                <a className="secondary smallbtn" href={`/api/backend/collab/files/${f.id}/download`} target="_blank" rel="noreferrer">
                                  Download
                                </a>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
              )}

              {tab === 'ideas' && (
                <section className="panel">
                  <div className="panelhead">
                    <div>
                      <h2>Project Idea Lab</h2>
                      <p>Pitch improvements, vote together, and promote top ideas straight into the project plan.</p>
                    </div>
                  </div>
                  <form className="formgrid" onSubmit={createIdea} style={{ marginBottom: 18 }}>
                    <label>Idea title
                      <input value={ideaTitle} onChange={(e) => setIdeaTitle(e.target.value)} placeholder="e.g. Automated PR summary notifications" required />
                    </label>
                    <label>Category
                      <select value={ideaCat} onChange={(e) => setIdeaCat(e.target.value as any)}>
                        {IDEA_CATS.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
                      </select>
                    </label>
                    <label className="full">Proposal & expected impact
                      <textarea value={ideaDesc} onChange={(e) => setIdeaDesc(e.target.value)} placeholder="Why this helps the team and how we can ship it..." />
                    </label>
                    <div className="full">
                      <button type="submit" className="primary smallbtn" disabled={busy}>+ Pitch Idea</button>
                    </div>
                  </form>

                  {ideas.length === 0 ? (
                    <div className="empty"><b>No ideas pitched yet</b><small>Share the first improvement idea above.</small></div>
                  ) : (
                    <div style={{ display: 'grid', gap: 12 }}>
                      {ideas.map((idea) => (
                        <article key={idea.id} className="card-sub" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 14, flexWrap: 'wrap' }}>
                          <div style={{ flex: 1, minWidth: 220 }}>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 4 }}>
                              <span className="pill neutral">{idea.category}</span>
                              <strong>{idea.title}</strong>
                              {idea.author_is_admin && <span className="admin-badge">Admin</span>}
                            </div>
                            {idea.description && <p style={{ margin: '4px 0', fontSize: 13, color: 'var(--muted)' }}>{idea.description}</p>}
                            <small style={{ color: 'var(--muted)' }}>
                              Proposed by {idea.author_name} ({idea.author_employment_type}) · {fmtDateTime(idea.created_at, tz)}
                            </small>
                          </div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                            <button
                              type="button"
                              className={idea.voted_by_me ? 'primary smallbtn' : 'secondary smallbtn'}
                              onClick={() => voteIdea(idea.id)}
                            >
                              ▲ {idea.vote_count || 0}
                            </button>
                            <select
                              aria-label={`Idea status for ${idea.title}`}
                              value={idea.status}
                              onChange={(e) => changeIdeaStatus(idea.id, e.target.value)}
                              style={{ border: '1px solid var(--line)', borderRadius: 8, padding: '6px 9px', fontSize: 12, background: 'var(--surface)', color: 'var(--ink)' }}
                            >
                              <option value="proposed">Proposed</option>
                              <option value="discussing">Discussing</option>
                              <option value="approved">Approved</option>
                              <option value="in_build">In Build</option>
                              <option value="parked">Parked</option>
                            </select>
                            {idea.status !== 'in_build' && (
                              <button type="button" className="secondary smallbtn" onClick={() => promoteIdea(idea.id)}>
                                Promote to Plan
                              </button>
                            )}
                          </div>
                        </article>
                      ))}
                    </div>
                  )}
                </section>
              )}
            </div>

            {/* Right Sidebar: Live Teammates & Admin Presence */}
            <aside className="panel" style={{ marginBottom: 0 }}>
              <div className="panelhead">
                <div>
                  <h3>Live Team ({onlineCount} active)</h3>
                  <p>Real-time work & break state</p>
                </div>
              </div>
              <div style={{ display: 'grid', gap: 10 }}>
                {members.map((m) => (
                  <div key={m.id} className="card-sub" style={{ padding: '10px 12px', display: 'grid', gap: 4 }}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                        <span className={`presence-dot ${m.attendance_status}`} />
                        <strong style={{ fontSize: 12.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{m.name}</strong>
                      </div>
                      {m.is_admin ? <span className="admin-badge">Admin</span> : <span className="role-chip-sm">{m.employment_type}</span>}
                    </div>
                    <div style={{ fontSize: 11.5, color: 'var(--muted)', display: 'flex', justifyContent: 'space-between', gap: 6 }}>
                      <span>{m.role_title || statusLabel(m.attendance_status)}</span>
                      <span className="mono">{fmtShortHours(m.net_seconds)}</span>
                    </div>
                    {m.attendance_status === 'on_break' && m.open_break_reason && (
                      <div style={{ fontSize: 11, color: 'var(--amber-ink)', background: 'var(--amber-bg)', padding: '3px 7px', borderRadius: 6 }}>
                        Break ({m.open_break_type || 'break'}): {m.open_break_reason}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </aside>
          </div>
        </>
      )}

      {createProjOpen && (
        <div className="modalback" onClick={() => setCreateProjOpen(false)}>
          <section className="panel modal" style={{ width: 'min(560px, 100%)' }} role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
            <div className="panelhead">
              <div>
                <h2>Create Collaboration Project Room</h2>
                <p>Dedicated room for real-time team chat, milestone planning, files, and ideas.</p>
              </div>
              <button type="button" className="secondary smallbtn" onClick={() => setCreateProjOpen(false)}>Close</button>
            </div>
            <form className="formgrid" onSubmit={createProject}>
              <label className="full">Project Title
                <input value={projName} onChange={(e) => setProjName(e.target.value)} placeholder="e.g. QEVN Analytics Engine" required />
              </label>
              <label className="full">GitHub Repository (optional)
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
                        } catch (e: any) { setProjPreviewErr(e.message || 'Repository not found'); }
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
              <label>Current Process Status
                <select value={projProcessStatus} onChange={(e) => setProjProcessStatus(e.target.value as any)}>
                  <option value="working">Working (active)</option>
                  <option value="stopped">Stopped</option>
                </select>
              </label>
              <label>Target Date (optional)
                <input type="date" value={projDue} onChange={(e) => setProjDue(e.target.value)} />
              </label>
              <label className="full">Goal &amp; Scope
                <textarea value={projDesc} onChange={(e) => setProjDesc(e.target.value)} placeholder="What this team is building and delivering together..." />
              </label>
              <div className="btn-row full" style={{ justifyContent: 'flex-end' }}>
                <button type="button" className="secondary" onClick={() => setCreateProjOpen(false)}>Cancel</button>
                <button type="submit" className="primary" disabled={busy || (!!projGithubUrl.trim() && !projPreview)}>Add Project</button>
              </div>
            </form>
          </section>
        </div>
      )}

      {lightbox && <Lightbox src={lightbox.src} name={lightbox.name} onClose={() => setLightbox(null)} />}
      {pdfView && <PdfModal src={pdfView.src} name={pdfView.name} onClose={() => setPdfView(null)} />}
      {createTaskOpen && project && (
        <TaskCreateModal
          mode="single"
          people={members.map((m: any) => ({ id: m.id, name: m.name, email: m.email, employment_type: m.employment_type, role_title: m.role_title }))}
          onClose={() => setCreateTaskOpen(false)}
          onCreated={async (res) => {
            try {
              if (res?.taskId) await apiFetch(`/collab/projects/${project.id}/tasks/${res.taskId}`, { method: 'POST' });
              setNotice(res?.taskId ? `Task created and linked to ${project.name}.` : (res?.message || 'Task created.'));
              await loadProjects(project.id);
              await loadWorkspace(project.id, true);
            } catch (e: any) {
              setErr(`Task created but could not be linked: ${e.message}`);
            }
          }}
        />
      )}
      {selectedTaskId && (
        <TaskDetailModal
          taskId={selectedTaskId}
          me={me}
          people={members}
          onClose={() => setSelectedTaskId(null)}
          onUpdated={() => {
            if (activeId) loadWorkspace(activeId, true);
            onRefreshShell?.();
          }}
        />
      )}
    </>
  );
}
