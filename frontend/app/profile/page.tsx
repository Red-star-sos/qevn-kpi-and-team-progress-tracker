'use client';
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { apiFetch, initials } from '../lib/api';
import QevnBrand from '../components/QevnBrand';

const TIMEZONES = [
  'Asia/Kolkata', 'UTC', 'America/New_York', 'America/Los_Angeles',
  'Europe/London', 'Europe/Berlin', 'Asia/Singapore', 'Asia/Tokyo',
  'Australia/Sydney', 'America/Chicago', 'America/Denver',
];

export default function ProfilePage() {
  const router = useRouter();
  const [signingOut, setSigningOut] = useState(false);
  async function signOut() {
    setSigningOut(true);
    await fetch('/api/auth/sign-out', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => {});
    await fetch('/api/session', { method: 'DELETE' }).catch(() => {});
    router.replace('/login');
  }
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState('');
  const [darkMode, setDarkMode] = useState(false);

  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [roleTitle, setRoleTitle] = useState('');
  const [empType, setEmpType] = useState('member');
  const [bio, setBio] = useState('');
  const [skills, setSkills] = useState<string[]>([]);
  const [skillInput, setSkillInput] = useState('');
  const [timezone, setTimezone] = useState('Asia/Kolkata');
  const [ghUser, setGhUser] = useState('');
  const [ghSaving, setGhSaving] = useState(false);
  const [ghNotice, setGhNotice] = useState('');
  const [currentPw, setCurrentPw] = useState('');
  const [newPw, setNewPw] = useState('');
  const [pwSaved, setPwSaved] = useState(false);
  const [avatarUrl, setAvatarUrl] = useState('');

  useEffect(() => {
    try {
      const savedTheme = window.localStorage.getItem('qevn_theme');
      if (savedTheme === 'dark') {
        document.documentElement.classList.add('dark');
        setDarkMode(true);
      }
    } catch {}

    apiFetch<any>('/me')
      .then((d) => {
        const u = d?.user || {};
        setName(u.name || '');
        setEmail(u.email || '');
        setRoleTitle(u.role_title || '');
        setEmpType(u.employment_type || 'member');
        setBio(u.bio || '');
        setSkills(Array.isArray(u.skills) ? u.skills : []);
        setTimezone(u.timezone || 'Asia/Kolkata');
        setGhUser(u.github_username || '');
        setAvatarUrl(u.avatar_url || u.github_avatar_url || '');
      })
      .catch((e: any) => {
        if (e?.code === 'PASSCODE_REQUIRED') {
          router.replace('/my-dashboard');
          return;
        }
        const msg = e?.message || '';
        if (e?.status === 401 || msg.toLowerCase().includes('authentication')) {
          router.replace('/login?next=/profile');
          return;
        }
        setError(msg || 'Could not load profile.');
      })
      .finally(() => setLoading(false));
  }, []);

  function toggleTheme() {
    const next = !darkMode;
    setDarkMode(next);
    document.documentElement.classList.toggle('dark', next);
    try { window.localStorage.setItem('qevn_theme', next ? 'dark' : 'light'); } catch {}
  }

  const save = async () => {
    setSaving(true);
    setError('');
    setSaved(false);
    try {
      await apiFetch('/me/profile', {
        method: 'PATCH',
        body: { name: name.trim(), role_title: roleTitle.trim(), bio: bio.trim(), skills, timezone },
      });
      setSaved(true);
      setTimeout(() => setSaved(false), 3000);
    } catch (e: any) {
      setError(e?.message || 'Save failed.');
    } finally {
      setSaving(false);
    }
  };

  const saveGitHub = async () => {
    setGhSaving(true);
    setError('');
    setGhNotice('');
    try {
      if (ghUser.trim()) {
        await apiFetch('/me/github', { method: 'PATCH', body: { github_username: ghUser.trim() } });
        setGhNotice(`Connected @${ghUser.trim()}`);
      } else {
        await apiFetch('/me/github', { method: 'DELETE' });
        setGhNotice('GitHub disconnected');
      }
    } catch (e: any) {
      setError(e?.message || 'GitHub save failed.');
    } finally {
      setGhSaving(false);
    }
  };

  const savePassword = async () => {
    if (!newPw || newPw.length < 8) {
      setError('New password must be at least 8 characters.');
      return;
    }
    setSaving(true);
    setError('');
    setPwSaved(false);
    try {
      await apiFetch('/me/profile', {
        method: 'PATCH',
        body: { current_password: currentPw, new_password: newPw },
      });
      setCurrentPw('');
      setNewPw('');
      setPwSaved(true);
      setTimeout(() => setPwSaved(false), 3000);
    } catch (e: any) {
      setError(e?.message || 'Password change failed.');
    } finally {
      setSaving(false);
    }
  };

  const addSkill = () => {
    const s = skillInput.trim();
    if (s && !skills.includes(s)) setSkills([...skills, s]);
    setSkillInput('');
  };

  return (
    <div style={{ minHeight: '100vh', background: 'var(--bg)', color: 'var(--ink)' }}>
      <header className="topbar" style={{ padding: '0 24px' }}>
        <div className="crumb">
          <Link href="/my-dashboard" style={{ textDecoration: 'none' }}>
            <QevnBrand variant="compact" />
          </Link>
          <span>/</span>
          <strong>Profile &amp; Integrations</strong>
        </div>
        <div className="headright">
          <Link href="/my-dashboard" className="secondary smallbtn">← Back to Workspace</Link>
          <button type="button" className="iconbtn" onClick={toggleTheme} aria-label="Toggle dark mode">
            <span className="material-symbols-outlined" style={{ fontSize: 18 }}>{darkMode ? 'light_mode' : 'contrast'}</span>
          </button>
        </div>
      </header>

      <main className="spring-in" style={{ maxWidth: 840, margin: '0 auto', padding: '24px 20px 56px', display: 'grid', gap: 18 }}>
        {loading ? (
          <div style={{ display: 'grid', gap: 14 }}>
            <div className="skel-card" style={{ height: 96 }} />
            <div className="skel-card" style={{ height: 220 }} />
          </div>
        ) : (
          <>
            {/* Header Summary Card */}
            <section className="panel" style={{ marginBottom: 0, display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 16 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
                <div className="avatar" style={{ width: 60, height: 60, fontSize: 20, border: '2px solid var(--brand-lime)', overflow: 'hidden' }}>
                  {avatarUrl ? <img src={avatarUrl} alt={name || 'Profile'} className="avatar-img" /> : initials(name || email || 'U')}
                </div>
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <h1 style={{ margin: 0, fontSize: 20, fontWeight: 700 }}>{name || 'Your Profile'}</h1>
                    <span className="pill">{empType}</span>
                  </div>
                  <p style={{ margin: '3px 0 0', fontSize: 12.5, color: 'var(--muted)' }}>
                    {roleTitle || 'Set role title'} · <span className="mono">{email}</span>
                  </p>
                </div>
              </div>
              <div className="btn-row">
                <button type="button" className="primary" onClick={save} disabled={saving}>
                  {saving ? 'Saving…' : 'Save Changes'}
                </button>
                <button type="button" className="secondary" onClick={signOut} disabled={signingOut}>
                  <span className="material-symbols-outlined" style={{ fontSize: 17 }} aria-hidden="true">logout</span>
                  <span>{signingOut ? 'Signing out…' : 'Sign out'}</span>
                </button>
              </div>
            </section>

            {error && (
              <div className="errorbox shake-error" role="alert" style={{ marginBottom: 0 }}>
                <span>{error}</span>
                <button type="button" onClick={() => setError('')} aria-label="Dismiss">×</button>
              </div>
            )}
            {saved && <div className="hint" style={{ marginBottom: 0 }}>Profile &amp; schedule saved to PostgreSQL.</div>}

            {/* Section 1: Identity */}
            <section className="panel" style={{ marginBottom: 0, display: 'grid', gap: 14 }}>
              <div className="panelhead" style={{ marginBottom: 4 }}>
                <div>
                  <h2>1. Identity &amp; Role</h2>
                  <p>How teammates and QEVN Copilot recognize you across workspaces</p>
                </div>
              </div>
              <div className="formgrid">
                <label>Full name
                  <input value={name} onChange={(e) => setName(e.target.value)} />
                </label>
                <label>Role title
                  <input value={roleTitle} onChange={(e) => setRoleTitle(e.target.value)} placeholder="e.g. Platform Engineer" />
                </label>
                <label className="full">Bio
                  <textarea value={bio} onChange={(e) => setBio(e.target.value)} rows={3} placeholder="Focus areas, sprint ownership, and stack..." />
                </label>
              </div>
            </section>

            {/* Section 2: Skills & Schedule */}
            <section className="panel" style={{ marginBottom: 0, display: 'grid', gap: 14 }}>
              <div className="panelhead" style={{ marginBottom: 4 }}>
                <div>
                  <h2>2. Skills &amp; Work Schedule</h2>
                  <p>Used for workload matching and server-authoritative workday cutoffs</p>
                </div>
                <span className="date-chip mono">{timezone}</span>
              </div>
              <label className="field">
                <span>IANA Timezone</span>
                <select value={timezone} onChange={(e) => setTimezone(e.target.value)}>
                  {TIMEZONES.map((tz) => <option key={tz} value={tz}>{tz}</option>)}
                </select>
              </label>
              <div style={{ display: 'grid', gap: 8 }}>
                <span style={{ fontWeight: 600, fontSize: 13 }}>Technical skills</span>
                <div style={{ display: 'flex', gap: 8 }}>
                  <input
                    value={skillInput}
                    onChange={(e) => setSkillInput(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && (e.preventDefault(), addSkill())}
                    placeholder="Add a skill and press Enter"
                    style={{ flex: 1, border: '1px solid var(--line)', borderRadius: 8, padding: '8px 12px', background: 'var(--surface)', color: 'var(--ink)' }}
                  />
                  <button type="button" className="secondary" onClick={addSkill}>+ Add skill</button>
                </div>
                {skills.length > 0 && (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 4 }}>
                    {skills.map((sk) => (
                      <span key={sk} className="pill" style={{ gap: 6 }}>
                        <span>{sk}</span>
                        <button type="button" onClick={() => setSkills(skills.filter((s) => s !== sk))} style={{ border: 0, background: 'none', cursor: 'pointer', color: 'inherit', padding: 0, fontWeight: 700 }}>×</button>
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </section>

            {/* Section 3: GitHub & Password */}
            <div className="grid-2">
              <section className="panel" id="github" style={{ marginBottom: 0, display: 'grid', gap: 12, alignContent: 'start' }}>
                <div className="panelhead" style={{ marginBottom: 2 }}>
                  <div>
                    <h2>3. GitHub Integration</h2>
                    <p>Maps commits, pushes &amp; PRs to delivery analytics</p>
                  </div>
                </div>
                <a href="/api/auth/github/start?intent=connect&next=/profile" className="secondary smallbtn" style={{ justifyContent: 'center' }}>
                  <span className="material-symbols-outlined" style={{ fontSize: 16 }}>verified_user</span>
                  <span>Verify via GitHub OAuth</span>
                </a>
                <div style={{ display: 'flex', gap: 8 }}>
                  <input
                    value={ghUser}
                    onChange={(e) => setGhUser(e.target.value)}
                    placeholder="GitHub handle (e.g. octocat)"
                    style={{ flex: 1, border: '1px solid var(--line)', borderRadius: 8, padding: '8px 12px', background: 'var(--surface)', color: 'var(--ink)' }}
                  />
                  <button type="button" className="secondary" onClick={saveGitHub} disabled={ghSaving}>
                    {ghSaving ? 'Saving…' : 'Save'}
                  </button>
                </div>
                {ghNotice && <div className="hint" style={{ marginBottom: 0 }}>{ghNotice}</div>}
              </section>

              <section className="panel" style={{ marginBottom: 0, display: 'grid', gap: 12, alignContent: 'start' }}>
                <div className="panelhead" style={{ marginBottom: 2 }}>
                  <div>
                    <h2>Security &amp; Password</h2>
                    <p>Minimum 8 characters (scrypt-hashed in PostgreSQL)</p>
                  </div>
                </div>
                {pwSaved && <div className="hint" style={{ marginBottom: 0 }}>Password updated.</div>}
                <label className="field">
                  <span>Current password</span>
                  <input type="password" value={currentPw} onChange={(e) => setCurrentPw(e.target.value)} placeholder="Current password" />
                </label>
                <label className="field">
                  <span>New password</span>
                  <input type="password" value={newPw} onChange={(e) => setNewPw(e.target.value)} placeholder="Min 8 characters" minLength={8} />
                </label>
                <button type="button" className="secondary" onClick={savePassword} disabled={saving}>Update password</button>
              </section>
            </div>
          </>
        )}
      </main>
    </div>
  );
}
