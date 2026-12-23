'use client';
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { apiFetch, initials } from '../lib/api';
import QevnBrand from '../components/QevnBrand';

const STEPS = [
  { key: 'identity', num: '1', label: 'Identity & Role', sub: 'Avatar, title & bio' },
  { key: 'skills', num: '2', label: 'Skills & Schedule', sub: 'Tags & IANA timezone' },
  { key: 'github', num: '3', label: 'GitHub OAuth', sub: 'Verified handle & repos' },
];

const TIMEZONES = [
  'Asia/Kolkata', 'UTC', 'America/New_York', 'America/Los_Angeles',
  'Europe/London', 'Europe/Berlin', 'Asia/Singapore', 'Asia/Tokyo',
  'Australia/Sydney', 'America/Chicago', 'America/Denver',
];

export default function OnboardingPage() {
  const router = useRouter();
  const [step, setStep] = useState(0);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [darkMode, setDarkMode] = useState(false);

  const [name, setName] = useState('');
  const [roleTitle, setRoleTitle] = useState('');
  const [bio, setBio] = useState('');
  const [skillInput, setSkillInput] = useState('');
  const [skills, setSkills] = useState<string[]>([]);
  const [timezone, setTimezone] = useState('Asia/Kolkata');
  const [ghUser, setGhUser] = useState('');
  const [ghSaving, setGhSaving] = useState(false);
  const [ghDone, setGhDone] = useState(false);
  const [empType, setEmpType] = useState('member');

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem('qevn_theme');
      if (saved === 'dark') {
        document.documentElement.classList.add('dark');
        setDarkMode(true);
      }
    } catch {}

    apiFetch<any>('/me')
      .then((d) => {
        if (d?.user?.onboarding_completed) {
          router.replace('/my-dashboard');
          return;
        }
        if (d?.user?.name && d.user.name !== d.user.email) setName(d.user.name);
        if (d?.user?.role_title) setRoleTitle(d.user.role_title);
        if (d?.user?.bio) setBio(d.user.bio);
        if (Array.isArray(d?.user?.skills) && d.user.skills.length) setSkills(d.user.skills);
        if (d?.user?.timezone) setTimezone(d.user.timezone);
        if (d?.user?.employment_type) setEmpType(d.user.employment_type);
        if (d?.user?.github_username) {
          setGhUser(d.user.github_username);
          setGhDone(true);
        }
      })
      .catch((e: any) => {
        if (e?.code === 'PASSCODE_REQUIRED') {
          router.replace('/my-dashboard');
          return;
        }
        const msg = e?.message || '';
        if (e?.status === 401 || msg.toLowerCase().includes('authentication') || msg.toLowerCase().includes('401') || msg.toLowerCase().includes('session')) {
          router.replace('/login?next=/onboarding');
        } else if (msg) {
          setError(msg);
        }
      });
  }, [router]);

  function toggleTheme() {
    const next = !darkMode;
    setDarkMode(next);
    document.documentElement.classList.toggle('dark', next);
    try { window.localStorage.setItem('qevn_theme', next ? 'dark' : 'light'); } catch {}
  }

  const addSkill = () => {
    const s = skillInput.trim();
    if (s && !skills.includes(s)) setSkills([...skills, s]);
    setSkillInput('');
  };

  const saveStep = async () => {
    setSaving(true);
    setError('');
    try {
      if (step === 0) {
        if (!name.trim() || !roleTitle.trim()) {
          setError('Name and role title are required.');
          setSaving(false);
          return;
        }
        await apiFetch('/me/profile', {
          method: 'PATCH',
          body: { name: name.trim(), role_title: roleTitle.trim(), bio: bio.trim() },
        });
      } else if (step === 1) {
        if (!timezone) {
          setError('Please select a timezone.');
          setSaving(false);
          return;
        }
        await apiFetch('/me/profile', { method: 'PATCH', body: { skills, timezone } });
      }
      if (step < STEPS.length - 1) {
        setStep(step + 1);
      } else {
        await apiFetch('/me/complete-profile', { method: 'POST', body: {} });
        router.replace('/my-dashboard');
      }
    } catch (e: any) {
      setError(e?.message || 'Could not save profile step.');
    } finally {
      setSaving(false);
    }
  };

  const saveGitHub = async () => {
    setGhSaving(true);
    setError('');
    try {
      if (name.trim() || roleTitle.trim()) {
        await apiFetch('/me/profile', {
          method: 'PATCH',
          body: {
            name: name.trim() || undefined,
            role_title: roleTitle.trim() || 'Team Member',
          },
        });
      }
      if (ghUser.trim()) {
        await apiFetch('/me/github', { method: 'PATCH', body: { github_username: ghUser.trim() } });
        setGhDone(true);
      }
      await apiFetch('/me/complete-profile', { method: 'POST', body: {} });
      router.replace('/my-dashboard');
    } catch (e: any) {
      setError(e?.message || 'GitHub save failed.');
    } finally {
      setGhSaving(false);
    }
  };

  const skipAll = async () => {
    setSaving(true);
    setError('');
    try {
      if (name.trim() || roleTitle.trim()) {
        await apiFetch('/me/profile', {
          method: 'PATCH',
          body: {
            name: name.trim() || undefined,
            role_title: roleTitle.trim() || 'Team Member',
            timezone,
          },
        });
      }
      await apiFetch('/me/complete-profile', { method: 'POST', body: {} });
      router.replace('/my-dashboard');
    } catch (e: any) {
      setError(e?.message || 'Complete name & role title before finishing.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div style={{ minHeight: '100vh', background: 'var(--bg)', color: 'var(--ink)' }}>
      <header className="topbar" style={{ padding: '0 24px' }}>
        <div className="crumb">
          <Link href="/my-dashboard" style={{ textDecoration: 'none' }}>
            <QevnBrand variant="compact" />
          </Link>
          <span>/</span>
          <strong>Profile &amp; Integrations Setup</strong>
        </div>
        <div className="headright">
          <button type="button" className="iconbtn" onClick={toggleTheme} aria-label="Toggle dark mode">
            <span className="material-symbols-outlined" style={{ fontSize: 18 }}>{darkMode ? 'light_mode' : 'contrast'}</span>
          </button>
        </div>
      </header>

      <main className="spring-in" style={{ maxWidth: 820, margin: '0 auto', padding: '28px 20px 48px', display: 'grid', gap: 20 }}>
        {/* 3-Step Horizontal Progress Header */}
        <nav aria-label="Profile setup steps" className="panel" style={{ marginBottom: 0, padding: 14 }}>
          <div className="wizard-steps">
            {STEPS.map((s, i) => (
              <button
                key={s.key}
                type="button"
                className={`wizard-step-btn ${step === i ? 'active' : ''}`}
                onClick={() => i <= step && setStep(i)}
              >
                <span className="wizard-num">{i < step ? '✓' : s.num}</span>
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontWeight: 600, fontSize: 13 }}>{s.label}</div>
                  <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>{s.sub}</div>
                </div>
              </button>
            ))}
          </div>
        </nav>

        {error && (
          <div className="errorbox shake-error" role="alert" style={{ marginBottom: 0 }}>
            <span>{error}</span>
            <button type="button" onClick={() => setError('')} aria-label="Dismiss">×</button>
          </div>
        )}

        <section className="panel spring-in" style={{ marginBottom: 0, display: 'grid', gap: 18 }}>
          <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 14, paddingBottom: 14, borderBottom: '1px solid var(--line)' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
              <div className="avatar" style={{ width: 56, height: 56, fontSize: 18, border: '2px solid var(--brand-lime)' }}>
                {initials(name || 'QE')}
              </div>
              <div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <h1 style={{ margin: 0, fontSize: 19, fontWeight: 700 }}>{name || 'Set up your identity'}</h1>
                  <span className="pill">{empType}</span>
                </div>
                <p style={{ margin: '3px 0 0', fontSize: 12.5, color: 'var(--muted)' }}>
                  {step === 0 && 'Add your display name, role title, and what you work on.'}
                  {step === 1 && 'Help your team align on skills and attendance timezone.'}
                  {step === 2 && 'Connect GitHub so commits and PRs appear in dashboards.'}
                </p>
              </div>
            </div>
            <span className="mono" style={{ fontSize: 11.5, color: 'var(--muted)' }}>Step {step + 1} / {STEPS.length}</span>
          </div>

          {step === 0 && (
            <div className="formgrid">
              <label>
                Full name *
                <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Neha Verma" required />
              </label>
              <label>
                Role title *
                <input value={roleTitle} onChange={(e) => setRoleTitle(e.target.value)} placeholder="e.g. Frontend Intern" required />
              </label>
              <label className="full">
                Short bio (optional)
                <textarea value={bio} onChange={(e) => setBio(e.target.value)} placeholder="What do you build or manage in QEVN?" rows={3} />
              </label>
            </div>
          )}

          {step === 1 && (
            <div style={{ display: 'grid', gap: 16 }}>
              <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
                <label className="field" style={{ flex: 1, minWidth: 240 }}>
                  <span>IANA Workday Timezone *</span>
                  <select value={timezone} onChange={(e) => setTimezone(e.target.value)}>
                    {TIMEZONES.map((tz) => <option key={tz} value={tz}>{tz}</option>)}
                  </select>
                </label>
                <span className="date-chip mono" style={{ alignSelf: 'flex-end' }}>{timezone}</span>
              </div>

              <div style={{ display: 'grid', gap: 8 }}>
                <span style={{ fontWeight: 600, fontSize: 13 }}>Technical &amp; domain skills</span>
                <div style={{ display: 'flex', gap: 8 }}>
                  <input
                    value={skillInput}
                    onChange={(e) => setSkillInput(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && (e.preventDefault(), addSkill())}
                    placeholder="Type a skill (e.g. TypeScript, FastAPI, Analytics) and press Enter"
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
            </div>
          )}

          {step === 2 && (
            <div style={{ display: 'grid', gap: 14 }}>
              <div className="card-sub" style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
                <div>
                  <strong style={{ fontSize: 13.5 }}>Connect Developer Account</strong>
                  <p style={{ margin: '2px 0 0', fontSize: 12.5, color: 'var(--muted)' }}>Link via GitHub OAuth or save your GitHub handle to map commits and PRs.</p>
                </div>
                <a href="/api/auth/github/start?intent=connect&next=/onboarding" className="secondary smallbtn">
                  <span className="material-symbols-outlined" style={{ fontSize: 16 }}>link</span>
                  <span>Authorize GitHub OAuth</span>
                </a>
              </div>
              <label className="field">
                <span>GitHub handle (optional)</span>
                <input value={ghUser} onChange={(e) => setGhUser(e.target.value)} placeholder="e.g. octocat" />
              </label>
              {ghDone && <div className="hint" style={{ marginBottom: 0 }}>GitHub connected as <span className="mono">@{ghUser}</span></div>}
            </div>
          )}

          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, paddingTop: 12, borderTop: '1px solid var(--line)' }}>
            {step > 0 ? (
              <button type="button" className="secondary" onClick={() => setStep(step - 1)}>← Back</button>
            ) : <span />}
            <div className="btn-row">
              {step === 2 ? (
                <>
                  <button type="button" className="secondary" onClick={skipAll} disabled={saving}>Skip &amp; Enter Workspace</button>
                  <button type="button" className="primary" onClick={saveGitHub} disabled={ghSaving}>
                    {ghSaving ? 'Finishing…' : 'Save & Launch Workspace'}
                  </button>
                </>
              ) : (
                <button type="button" className="primary" onClick={saveStep} disabled={saving}>
                  {saving ? 'Saving…' : 'Continue →'}
                </button>
              )}
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}
