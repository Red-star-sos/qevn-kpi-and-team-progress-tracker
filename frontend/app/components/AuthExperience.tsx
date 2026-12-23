'use client';
import React, { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { getDeviceId, initials } from '../lib/api';
import { authClient } from '../lib/auth-client';
import type { LastSessionHint, SessionInfo } from '../lib/types';
import QevnBrand from './QevnBrand';

type Props = {
  initialTab?: 'login' | 'signup';
  session?: SessionInfo;
  initialError?: string;
  onAuthenticated?: () => Promise<void> | void;
};

const LAST_ACCOUNT_STORAGE_KEY = 'qevn_last_account';
const OTP_EXPIRY_SECONDS = 300; // 5 minutes (matches Better Auth emailOTP config)
const OTP_RESEND_COOLDOWN_SECONDS = 60;

function GoogleMark() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
      <path fill="#4285F4" d="M23.52 12.27c0-.85-.08-1.67-.22-2.45H12v4.64h6.46c-.28 1.5-1.12 2.77-2.38 3.62v3.01h3.85c2.25-2.07 3.59-5.12 3.59-8.82z" />
      <path fill="#34A853" d="M12 24c3.24 0 5.96-1.07 7.95-2.91l-3.85-3.01c-1.07.72-2.44 1.15-4.1 1.15-3.15 0-5.82-2.13-6.77-4.99H1.25v3.1C3.23 21.27 7.29 24 12 24z" />
      <path fill="#FBBC05" d="M5.23 14.24A7.22 7.22 0 0 1 4.85 12c0-.78.14-1.54.38-2.24V6.66H1.25A11.98 11.98 0 0 0 0 12c0 1.94.46 3.77 1.25 5.34l3.98-3.1z" />
      <path fill="#EA4335" d="M12 4.77c1.76 0 3.34.61 4.59 1.8l3.44-3.44C17.95 1.19 15.24 0 12 0 7.29 0 3.23 2.73 1.25 6.66l3.98 3.1c.95-2.86 3.62-4.99 6.77-4.99z" />
    </svg>
  );
}

function GitHubMark() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M12 0C5.37 0 0 5.37 0 12c0 5.3 3.44 9.8 8.21 11.39.6.11.82-.26.82-.58v-2.17c-3.34.73-4.04-1.61-4.04-1.61-.55-1.39-1.33-1.76-1.33-1.76-1.09-.74.08-.73.08-.73 1.2.09 1.84 1.24 1.84 1.24 1.07 1.83 2.8 1.3 3.49 1 .11-.78.42-1.3.76-1.6-2.67-.3-5.47-1.33-5.47-5.93 0-1.31.47-2.38 1.24-3.22-.12-.3-.54-1.52.12-3.17 0 0 1.01-.32 3.3 1.23a11.5 11.5 0 0 1 3-.4c1.02 0 2.04.14 3 .4 2.28-1.55 3.29-1.23 3.29-1.23.66 1.65.24 2.87.12 3.17.77.84 1.24 1.91 1.24 3.22 0 4.61-2.81 5.63-5.48 5.92.43.37.81 1.1.81 2.22v3.29c0 .32.22.7.83.58C20.56 21.8 24 17.3 24 12 24 5.37 18.63 0 12 0z" />
    </svg>
  );
}

function PasswordStrength({ password }: { password: string }) {
  if (!password) return null;
  let score = 0;
  if (password.length >= 8) score++;
  if (password.length >= 12) score++;
  if (/[A-Z]/.test(password)) score++;
  if (/[a-z]/.test(password)) score++;
  if (/[0-9]/.test(password)) score++;
  if (/[^A-Za-z0-9]/.test(password)) score++;
  const level = score <= 2 ? 'weak' : score <= 4 ? 'fair' : 'strong';
  const colors: Record<string, string> = { weak: '#ef4444', fair: '#f59e0b', strong: '#22c55e' };
  const labels: Record<string, string> = { weak: 'Weak', fair: 'Fair', strong: 'Strong' };
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 4 }}>
      {[1, 2, 3].map((i) => (
        <div
          key={i}
          style={{
            flex: 1,
            height: 3,
            borderRadius: 2,
            background: i <= Math.ceil((score / 6) * 3) ? colors[level] : 'var(--line)',
            transition: 'background 0.3s',
          }}
        />
      ))}
      <span style={{ fontSize: 11, color: colors[level], fontWeight: 600, minWidth: 42 }}>{labels[level]}</span>
    </div>
  );
}

const DASHBOARD_ROUTES = ['/admin-dashboard', '/developer-dashboard', '/intern-dashboard'];

function safeRoute(path: string | null | undefined): string {
  if (typeof path === 'string' && path.startsWith('/') && !path.startsWith('//') && path !== '/login' && path !== '/signup') {
    return path;
  }
  return '/my-dashboard';
}

function fmtMMSS(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}:${String(s).padStart(2, '0')}`;
}

export default function AuthExperience({ initialTab = 'login', session: propSession, initialError = '', onAuthenticated }: Props) {
  const router = useRouter();
  const [session, setSession] = useState<SessionInfo>(
    propSession || {
      connected: false,
      local_dev_auth: false,
      google_oauth_enabled: false,
      github_oauth_enabled: false,
      resend_configured: false,
      local_users: [],
    },
  );
  const [authTab, setAuthTab] = useState<'login' | 'signup'>(initialTab);
  const [emailMethod, setEmailMethod] = useState<'otp' | 'password'>('password');
  const [err, setErr] = useState(initialError);
  const [infoMsg, setInfoMsg] = useState('');
  const [busy, setBusy] = useState(false);

  // Remembered session & destination
  const [rememberMe, setRememberMe] = useState(true);
  const [nextDest, setNextDest] = useState('/my-dashboard');
  const [lastAccount, setLastAccount] = useState<LastSessionHint | null>(propSession?.last_session_hint || null);

  // Passwordless Email OTP (Better Auth + Resend)
  const [otpEmail, setOtpEmail] = useState('');
  const [otpCode, setOtpCode] = useState('');
  const [otpSent, setOtpSent] = useState(false);
  const [otpCooldown, setOtpCooldown] = useState(0);
  const [otpExpiresLeft, setOtpExpiresLeft] = useState(0);
  const [configNotice, setConfigNotice] = useState<'google' | 'github' | null>(null);

  // Email + password login
  const [loginEmail, setLoginEmail] = useState('');
  const [loginPassword, setLoginPassword] = useState('');
  const [showLoginPw, setShowLoginPw] = useState(false);

  // Email + password signup
  const [suName, setSuName] = useState('');
  const [suEmail, setSuEmail] = useState('');
  const [suPassword, setSuPassword] = useState('');
  const [showSuPw, setShowSuPw] = useState(false);
  const [suConfirm, setSuConfirm] = useState('');
  const [suPasscode, setSuPasscode] = useState('');
  const [showSuPasscode, setShowSuPasscode] = useState(false);
  const [suTimezone, setSuTimezone] = useState('Asia/Kolkata');
  const [signupDone, setSignupDone] = useState<{ label: string; route: string } | null>(null);

  // Dev-only tools (rendered only when QEVN_ENV=local & QEVN_LOCAL_DEV_AUTH=true)
  const [showDevDrawer, setShowDevDrawer] = useState(false);
  const [showDemos, setShowDemos] = useState(false);
  const [showTokenBox, setShowTokenBox] = useState(false);
  const [apiToken, setApiToken] = useState('');

  function hydrateRememberedAccount(hint: LastSessionHint | null) {
    if (!hint) return;
    setLastAccount(hint);
    if (hint.email) {
      setOtpEmail((cur) => cur || hint.email || '');
      setLoginEmail((cur) => cur || hint.email || '');
    }
    if (hint.last_route) {
      setNextDest((cur) => (cur === '/my-dashboard' ? safeRoute(hint.last_route) : cur));
    }
  }

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(LAST_ACCOUNT_STORAGE_KEY);
      if (raw) {
        hydrateRememberedAccount(JSON.parse(raw) as LastSessionHint);
      }
    } catch {
      // Ignore storage access errors
    }

    const params = new URLSearchParams(window.location.search);
    const nextParam = params.get('next');
    if (nextParam) setNextDest(safeRoute(nextParam));
    if (params.get('info') === 'account_created') {
      setInfoMsg('Account created — verify your email or sign in below.');
    }
    const errParam = params.get('error');
    if (errParam && !initialError) {
      setErr(errParam);
    }
  }, [initialError]);

  useEffect(() => {
    if (propSession) {
      setSession(propSession);
      if (propSession.last_session_hint) hydrateRememberedAccount(propSession.last_session_hint);
    }
  }, [propSession]);

  useEffect(() => {
    if (!propSession) {
      fetch('/api/session', { cache: 'no-store' })
        .then((r) => r.json())
        .then((j: SessionInfo) => {
          setSession(j);
          if (j.last_session_hint) hydrateRememberedAccount(j.last_session_hint);
          if (j.connected) {
            router.replace(safeRoute(j.last_session_hint?.last_route || nextDest));
          }
        })
        .catch(() => {});
    }
  }, [propSession, router]);

  useEffect(() => {
    if (otpCooldown <= 0 && otpExpiresLeft <= 0) return;
    const t = setInterval(() => {
      setOtpCooldown((v) => (v > 0 ? v - 1 : 0));
      setOtpExpiresLeft((v) => (v > 0 ? v - 1 : 0));
    }, 1000);
    return () => clearInterval(t);
  }, [otpCooldown, otpExpiresLeft]);

  function persistClientHint(hint: LastSessionHint | null) {
    if (!hint) return;
    setLastAccount(hint);
    try {
      window.localStorage.setItem(LAST_ACCOUNT_STORAGE_KEY, JSON.stringify(hint));
    } catch {
      // Ignore quota
    }
  }

  async function forgetRememberedAccount() {
    setLastAccount(null);
    setOtpEmail('');
    setLoginEmail('');
    try {
      window.localStorage.removeItem(LAST_ACCOUNT_STORAGE_KEY);
    } catch {
      // Ignore
    }
    await fetch('/api/session?forget=1', { method: 'DELETE' }).catch(() => {});
  }

  function roleRoute(dashboardRoute?: string | null, hint?: LastSessionHint | null): string {
    const home = dashboardRoute && DASHBOARD_ROUTES.includes(dashboardRoute) ? dashboardRoute : '/my-dashboard';
    // Respect ?next= / last route only when it is not another role's dashboard.
    const wanted = safeRoute(nextDest !== '/my-dashboard' ? nextDest : hint?.last_route);
    if (wanted === '/my-dashboard' || (DASHBOARD_ROUTES.includes(wanted) && wanted !== home)) return home;
    return wanted;
  }

  async function finishLogin(hint?: LastSessionHint | null, onboardingCompleted?: boolean, dashboardRoute?: string | null) {
    if (hint) persistClientHint(hint);
    if (onAuthenticated) {
      await onAuthenticated();
      return;
    }
    if (onboardingCompleted === false) {
      router.replace('/onboarding');
      return;
    }
    router.replace(roleRoute(dashboardRoute, hint));
  }

  async function handleSocialSignIn(provider: 'google' | 'github') {
    setErr('');
    setInfoMsg('');
    const enabled = provider === 'google' ? session.google_oauth_enabled : session.github_oauth_enabled;
    if (!enabled) {
      setConfigNotice(provider);
      setErr(
        provider === 'google'
          ? 'Google OAuth requires GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env.'
          : 'GitHub OAuth requires GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET in .env.',
      );
      return;
    }
    setBusy(true);
    setConfigNotice(null);
    try {
      const res = await authClient.signIn.social({
        provider,
        callbackURL: nextDest && !['/onboarding', '/profile'].includes(nextDest) ? nextDest : '/my-dashboard',
      });
      if (res?.error) {
        throw new Error(res.error.message || `Could not start ${provider} sign-in.`);
      }
    } catch (e: any) {
      setBusy(false);
      setErr(e.message || `Could not start ${provider} sign-in.`);
    }
  }

  async function handleSendOtp(e?: React.FormEvent) {
    if (e) e.preventDefault();
    const cleanEmail = otpEmail.trim().toLowerCase();
    if (!cleanEmail || !cleanEmail.includes('@') || !cleanEmail.split('@')[1]?.includes('.')) {
      setErr('Enter a valid email address.');
      return;
    }
    setBusy(true);
    setErr('');
    setInfoMsg('');
    try {
      const res = await authClient.emailOtp.sendVerificationOtp({
        email: cleanEmail,
        type: 'sign-in',
      });
      if (res?.error) {
        throw new Error(res.error.message || 'Could not send verification OTP.');
      }
      setOtpSent(true);
      setOtpCode('');
      setOtpCooldown(OTP_RESEND_COOLDOWN_SECONDS);
      setOtpExpiresLeft(OTP_EXPIRY_SECONDS);
      setInfoMsg(`6-digit OTP sent to ${cleanEmail}. Expires in 5 minutes.`);
    } catch (e: any) {
      setErr(e.message || 'Failed to send verification OTP.');
    } finally {
      setBusy(false);
    }
  }

  async function handleVerifyOtp(e: React.FormEvent) {
    e.preventDefault();
    const cleanEmail = otpEmail.trim().toLowerCase();
    const cleanCode = otpCode.replace(/\D/g, '').slice(0, 6);
    if (cleanCode.length !== 6) {
      setErr('Enter the 6-digit verification code.');
      return;
    }
    if (otpSent && otpExpiresLeft <= 0) {
      setErr('This OTP has expired after 5 minutes. Request a new code.');
      return;
    }
    setBusy(true);
    setErr('');
    setInfoMsg('');
    try {
      const res = await authClient.signIn.emailOtp({
        email: cleanEmail,
        otp: cleanCode,
      });
      if (res?.error) {
        const code = (res.error as any)?.code || '';
        if (code === 'EXPIRED_OTP') throw new Error('This OTP has expired. Request a new 6-digit code.');
        if (code === 'TOO_MANY_ATTEMPTS') throw new Error('Maximum verification attempts exceeded. Request a new OTP.');
        if (code === 'INVALID_OTP') throw new Error('Invalid 6-digit OTP. Check the code and try again.');
        throw new Error(res.error.message || 'Invalid or expired OTP.');
      }
      // Sync QEVN user provisioning, attendance auto-start, and profile check via backend
      await fetch(`/api/backend/auth/sync-login?device_id=${encodeURIComponent(getDeviceId())}`, {
        method: 'POST',
      }).catch(() => {});
      const meRes = await fetch('/api/backend/me', { cache: 'no-store' }).catch(() => null);
      const meJson = meRes && meRes.ok ? await meRes.json().catch(() => null) : null;
      const needsPasscode = meRes?.status === 403;
      const hint: LastSessionHint = {
        name: meJson?.user?.name || res?.data?.user?.name || cleanEmail.split('@')[0],
        email: cleanEmail,
        avatar_url: meJson?.user?.avatar_url || res?.data?.user?.image || null,
        auth_provider: 'email-otp',
        github_username: meJson?.user?.github_username || null,
        last_route: needsPasscode ? '/my-dashboard' : (meJson?.user?.dashboard_route || meJson?.user?.preferences?.last_route || nextDest),
        updated_at: new Date().toISOString(),
      };
      if (needsPasscode) {
        persistClientHint(hint);
        if (onAuthenticated) {
          await onAuthenticated();
        } else {
          router.replace('/my-dashboard');
        }
        return;
      }
      await finishLogin(hint, meJson?.user?.onboarding_completed, meJson?.user?.dashboard_route);
    } catch (e: any) {
      setErr(e.message || 'OTP verification failed.');
    } finally {
      setBusy(false);
    }
  }

  async function submitPostSession(payload: Record<string, any>) {
    setBusy(true);
    setErr('');
    setInfoMsg('');
    try {
      const deviceId = getDeviceId();
      const res = await fetch('/api/session', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Device-Id': deviceId },
        body: JSON.stringify({ ...payload, remember_me: rememberMe, device_id: deviceId }),
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.error || 'Authentication failed.');
      if (payload.mode === 'signup' && j.detected_role_label) {
        setSignupDone({ label: j.detected_role_label, route: j.dashboard_route || j.user?.dashboard_route || '/my-dashboard' });
        persistClientHint(j.last_session_hint || null);
        setTimeout(() => finishLogin(j.last_session_hint || null, j.user?.onboarding_completed, j.dashboard_route || j.user?.dashboard_route), 1600);
        return;
      }
      await finishLogin(j.last_session_hint || null, j.user?.onboarding_completed, j.user?.dashboard_route);
    } catch (e: any) {
      setErr(e.message || 'Authentication failed.');
    } finally {
      setBusy(false);
    }
  }

  async function handlePasswordLogin(e: React.FormEvent) {
    e.preventDefault();
    if (!loginPassword) {
      setErr('Enter your password.');
      return;
    }
    if (!loginEmail.trim()) {
      setErr('Enter both your work email and password.');
      return;
    }
    await submitPostSession({
      mode: 'login',
      email: loginEmail.trim(),
      password: loginPassword,
    });
  }

  async function handleSignup(e: React.FormEvent) {
    e.preventDefault();
    if (suName.trim().length < 2) {
      setErr('Enter your full name (at least 2 characters).');
      return;
    }
    if (suPassword.length < 8) {
      setErr('Password must be at least 8 characters.');
      return;
    }
    if (suPassword !== suConfirm) {
      setErr('Passwords do not match.');
      return;
    }
    if (!suPasscode.trim()) {
      setErr('Enter your registration passcode.');
      return;
    }
    await submitPostSession({
      mode: 'signup',
      name: suName.trim(),
      email: suEmail.trim(),
      password: suPassword,
      confirm_password: suConfirm,
      passcode: suPasscode.trim(),
      timezone: suTimezone,
    });
  }

  return (
    <div className="auth-split-shell">
      {/* ── Left Deep-Forest Telemetry Hero Panel (Stitch Screen A) ── */}
      <div className="auth-left-panel forest-mesh" aria-hidden="true">
        <div className="auth-left-inner spring-in" style={{ maxWidth: 500, gap: 28 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
            <QevnBrand variant="sidebar" />
            <span
              className="mono"
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 6,
                padding: '4px 10px',
                borderRadius: 9999,
                background: 'rgba(255,255,255,0.1)',
                border: '1px solid rgba(255,255,255,0.16)',
                fontSize: 11,
                color: '#B4F76E',
              }}
            >
              <span style={{ width: 6, height: 6, borderRadius: '50%', background: '#B4F76E' }} />
              v2.4 Delivery OS
            </span>
          </div>

          <div className="auth-left-headline spring-in-delay">
            <h2 style={{ fontSize: 32, lineHeight: 1.18, color: '#FFFFFF', letterSpacing: '-0.025em', marginBottom: 10 }}>
              People ops and engineering delivery, in one calm rhythm.
            </h2>
            <p style={{ color: 'rgba(255,255,255,0.78)', fontSize: 14 }}>
              Live attendance telemetry, GitHub commit velocity, and cycle KRA scorecards without spreadsheet drift.
            </p>
          </div>

          <div className="auth-telemetry-grid spring-in-delay">
            <div className="auth-telemetry-card">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span style={{ fontSize: 11, fontWeight: 600, color: 'rgba(255,255,255,0.74)' }}>Auto-Timer</span>
                <span style={{ width: 7, height: 7, borderRadius: '50%', background: '#B4F76E' }} />
              </div>
              <div>
                <div className="mono" style={{ fontSize: 17, fontWeight: 700, color: '#FFFFFF' }}>04:12:38</div>
                <div className="mono" style={{ fontSize: 11, color: '#B4F76E' }}>06:00h target</div>
              </div>
            </div>

            <div className="auth-telemetry-card">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span style={{ fontSize: 11, fontWeight: 600, color: 'rgba(255,255,255,0.74)' }}>7D Velocity</span>
                <span className="mono" style={{ fontSize: 11, color: '#B4F76E', fontWeight: 600 }}>+18%</span>
              </div>
              <svg viewBox="0 0 120 32" style={{ width: '100%', height: 30 }}>
                <polyline fill="none" stroke="#B4F76E" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" points="2,26 20,20 38,23 56,12 74,15 92,7 118,3" />
              </svg>
            </div>

            <div className="auth-telemetry-card">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span style={{ fontSize: 11, fontWeight: 600, color: 'rgba(255,255,255,0.74)' }}>Cycle KRA</span>
                <span className="mono" style={{ fontSize: 11, color: '#B4F76E', fontWeight: 600 }}>86.4%</span>
              </div>
              <div style={{ display: 'grid', gap: 5 }}>
                <div style={{ width: '100%', height: 6, borderRadius: 9999, background: 'rgba(255,255,255,0.16)', overflow: 'hidden' }}>
                  <div style={{ width: '84%', height: '100%', borderRadius: 9999, background: '#B4F76E' }} />
                </div>
                <span style={{ fontSize: 11, color: 'rgba(255,255,255,0.72)' }}>On track · Q4</span>
              </div>
            </div>
          </div>

          <div
            className="auth-left-footer"
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              borderTop: '1px solid rgba(255,255,255,0.14)',
              paddingTop: 14,
              color: 'rgba(255,255,255,0.68)',
              fontSize: 12,
            }}
          >
            <span>Better Auth · PostgreSQL 16 · RS256 JWKS</span>
            <span className="mono" style={{ fontSize: 11 }}>OAuth 2.0 · Resend OTP</span>
          </div>
        </div>
      </div>

      {/* ── Right Clean Auth Panel ── */}
      <div className="auth-right-panel">
        <section className="auth-card spring-in">
          <div className="auth-mobile-brand">
            <QevnBrand variant="sidebar" />
          </div>

          <div className="auth-switch" role="tablist" aria-label="Authentication mode">
            <button type="button" role="tab" aria-selected={authTab === 'login'} className={authTab === 'login' ? 'active' : ''} onClick={() => { setAuthTab('login'); setErr(''); }}>
              Sign in
            </button>
            <button type="button" role="tab" aria-selected={authTab === 'signup'} className={authTab === 'signup' ? 'active' : ''} onClick={() => { setAuthTab('signup'); setErr(''); }}>
              Sign up
            </button>
          </div>

          <div>
            <h1 style={{ fontSize: 21, margin: 0 }}>{authTab === 'login' ? 'Welcome back to QEVN' : 'Create your QEVN account'}</h1>
            <p style={{ marginTop: 4, marginBottom: 0, fontSize: 13, color: 'var(--muted)' }}>
              {authTab === 'login'
                ? 'Sign in with your email and password.'
                : 'Create your account with your registration passcode. Your role is detected automatically.'}
            </p>
          </div>

          {/* Remembered Last Session Banner */}
          {lastAccount?.email && (
            <div className="last-session-card">
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
                <div className="avatar" style={{ width: 34, height: 34, fontSize: 11 }}>
                  {lastAccount.avatar_url ? (
                    <img src={lastAccount.avatar_url} alt={lastAccount.name || 'User'} className="avatar-img" />
                  ) : (
                    initials(lastAccount.name || lastAccount.email)
                  )}
                </div>
                <div style={{ minWidth: 0 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                    <strong style={{ fontSize: 12.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {lastAccount.name || lastAccount.email}
                    </strong>
                    {lastAccount.auth_provider && (
                      <span className="pill" style={{ fontSize: 10, padding: '1px 7px' }}>
                        Last: {lastAccount.auth_provider}
                      </span>
                    )}
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {lastAccount.email}
                    {lastAccount.last_route && lastAccount.last_route !== '/my-dashboard' ? ` · Resumes ${lastAccount.last_route}` : ''}
                  </div>
                </div>
              </div>
              <button
                type="button"
                className="ghost smallbtn"
                style={{ fontSize: 11, flexShrink: 0 }}
                onClick={forgetRememberedAccount}
                title="Forget saved account from this browser"
              >
                Switch
              </button>
            </div>
          )}

          {err && (
            <div className="errorbox shake-error" role="alert" style={{ marginBottom: 0 }}>
              <span>{err}</span>
              <button type="button" onClick={() => setErr('')} aria-label="Dismiss">×</button>
            </div>
          )}
          {infoMsg && <div className="hint" style={{ marginBottom: 0 }}><span>{infoMsg}</span></div>}

          {/* Real Social OAuth 2.0 Providers (Better Auth) */}
          <div style={{ display: 'grid', gridTemplateColumns: authTab === 'login' ? '1fr 1fr' : '1fr', gap: 8 }}>
            <button type="button" className="google-btn" disabled={busy} onClick={() => handleSocialSignIn('google')}>
              <GoogleMark />
              <span>Google</span>
            </button>
            {authTab === 'login' && <button
              type="button"
              className="google-btn"
              disabled={busy}
              onClick={() => handleSocialSignIn('github')}
              style={{ background: 'var(--card-bg)', border: '1px solid var(--line)' }}
            >
              <GitHubMark />
              <span>GitHub</span>
            </button>}
          </div>

          {configNotice && (
            <div className="card-sub" style={{ fontSize: 12, color: 'var(--muted)', display: 'grid', gap: 4 }}>
              <strong style={{ color: 'var(--ink)' }}>
                {configNotice === 'google' ? 'Google OAuth 2.0 Setup Required' : 'GitHub OAuth Setup Required'}
              </strong>
              <span>
                Add{' '}
                <code className="mono">{configNotice === 'google' ? 'GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET' : 'GITHUB_CLIENT_ID / GITHUB_CLIENT_SECRET'}</code>{' '}
                in your environment variables (and redeploy), and set the Authorized Redirect URI to{' '}
                <code className="mono">{`${typeof window !== 'undefined' ? window.location.origin : 'http://localhost:3000'}/api/auth/callback/${configNotice}`}</code>.
              </span>
            </div>
          )}

          <div className="auth-divider">or continue with email</div>

          {authTab === 'login' ? (
            <>
              <div className="scope-seg" style={{ width: '100%', display: 'grid', gridTemplateColumns: '1fr 1fr' }} role="tablist" aria-label="Email sign-in method">
                <button type="button" className={emailMethod === 'password' ? 'active' : ''} onClick={() => { setEmailMethod('password'); setErr(''); }}>
                  Password
                </button>
                <button type="button" className={emailMethod === 'otp' ? 'active' : ''} onClick={() => { setEmailMethod('otp'); setErr(''); }}>
                  6-Digit Email OTP
                </button>
              </div>

              {emailMethod === 'otp' ? (
                !otpSent ? (
                  <form onSubmit={handleSendOtp} style={{ display: 'grid', gap: 12 }}>
                    <label className="field">
                      <span>Email address</span>
                      <input
                        type="email"
                        value={otpEmail}
                        onChange={(e) => setOtpEmail(e.target.value)}
                        placeholder="you@company.com"
                        autoComplete="email"
                        required
                      />
                    </label>
                    <button type="submit" className="primary" style={{ minHeight: 46 }} disabled={busy}>
                      <span className="material-symbols-outlined" aria-hidden="true" style={{ fontSize: 18 }}>mark_email_read</span>
                      <span>{busy ? 'Sending 6-digit OTP…' : 'Send 6-Digit Email OTP'}</span>
                    </button>
                    {!session.resend_configured && (
                      <small style={{ color: 'var(--muted)', fontSize: 11.5 }}>
                        Uses Better Auth + Resend (<code className="mono">RESEND_API_KEY</code> required in <code className="mono">.env</code>).
                      </small>
                    )}
                  </form>
                ) : (
                  <form onSubmit={handleVerifyOtp} style={{ display: 'grid', gap: 12 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 12, color: 'var(--muted)' }}>
                      <span>Code sent to <strong style={{ color: 'var(--ink)' }}>{otpEmail}</strong></span>
                      <span className="mono" style={{ color: otpExpiresLeft <= 60 ? 'var(--red-ink)' : 'var(--green)' }}>
                        {otpExpiresLeft > 0 ? `Expires ${fmtMMSS(otpExpiresLeft)}` : 'Expired'}
                      </span>
                    </div>
                    <input
                      className="otp-input"
                      inputMode="numeric"
                      autoComplete="one-time-code"
                      maxLength={6}
                      value={otpCode}
                      onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                      placeholder="000000"
                      required
                    />
                    <div style={{ display: 'flex', gap: 8 }}>
                      <button type="submit" className="primary" style={{ flex: 1, minHeight: 44 }} disabled={busy || otpCode.length !== 6 || otpExpiresLeft <= 0}>
                        {busy ? 'Verifying…' : 'Verify OTP & Sign In'}
                      </button>
                      <button type="button" className="secondary" disabled={busy || otpCooldown > 0} onClick={() => handleSendOtp()}>
                        {otpCooldown > 0 ? `Resend (${otpCooldown}s)` : 'Resend OTP'}
                      </button>
                    </div>
                    <button
                      type="button"
                      className="ghost smallbtn"
                      style={{ justifySelf: 'start', fontSize: 11.5 }}
                      onClick={() => { setOtpSent(false); setOtpCode(''); setErr(''); setInfoMsg(''); }}
                    >
                      ← Use a different email
                    </button>
                  </form>
                )
              ) : (
                <form onSubmit={handlePasswordLogin} style={{ display: 'grid', gap: 12 }}>
                  {session.local_dev_auth && (
                    <div className="card-sub" style={{ padding: '10px 12px', display: 'grid', gap: 8 }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 11.5, color: 'var(--muted)' }}>
                        <span>Test access: enter password <strong className="mono" style={{ color: 'var(--ink)' }}>001</strong> (Admin) or <strong className="mono" style={{ color: 'var(--ink)' }}>002</strong> (Intern/Dev)</span>
                      </div>
                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        <button
                          type="button"
                          className="secondary smallbtn"
                          onClick={() => { setLoginEmail('admin@qevn.local'); setLoginPassword('001'); setErr(''); }}
                        >
                          Fill Admin (001)
                        </button>
                        <button
                          type="button"
                          className="secondary smallbtn"
                          onClick={() => { setLoginEmail('neha.intern@qevn.local'); setLoginPassword('002'); setErr(''); }}
                        >
                          Fill Intern (002)
                        </button>
                        <button
                          type="button"
                          className="secondary smallbtn"
                          onClick={() => { setLoginEmail('arjun.demo@qevn.local'); setLoginPassword('002'); setErr(''); }}
                        >
                          Fill Dev (002)
                        </button>
                      </div>
                    </div>
                  )}
                  <label className="field">
                    <span>{session.local_dev_auth ? 'Work email (optional for 001 / 002)' : 'Work email'}</span>
                    <input
                      type="email"
                      value={loginEmail}
                      onChange={(e) => setLoginEmail(e.target.value)}
                      placeholder={session.local_dev_auth ? 'Optional — or enter 001 / 002 below' : 'you@company.com'}
                      autoComplete="email"
                      required={!session.local_dev_auth}
                    />
                  </label>
                  <label className="field">
                    <span>Password</span>
                    <div className="pw-wrap">
                      <input
                        type={showLoginPw ? 'text' : 'password'}
                        value={loginPassword}
                        onChange={(e) => setLoginPassword(e.target.value)}
                        placeholder="Enter your password"
                        autoComplete="current-password"
                        required
                      />
                      <button type="button" className="pw-eye" onClick={() => setShowLoginPw((v) => !v)} aria-label={showLoginPw ? 'Hide' : 'Show'}>
                        <span className="material-symbols-outlined" style={{ fontSize: 18 }}>{showLoginPw ? 'visibility_off' : 'visibility'}</span>
                      </button>
                    </div>
                  </label>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, color: 'var(--muted)', cursor: 'pointer' }}>
                      <input type="checkbox" checked={rememberMe} onChange={(e) => setRememberMe(e.target.checked)} />
                      <span>Remember session (30d)</span>
                    </label>
                    <a href="/forgot-password" className="ghost smallbtn" style={{ fontSize: 12, padding: '2px 0' }}>Forgot password?</a>
                  </div>
                  <button type="submit" className="primary" style={{ minHeight: 46 }} disabled={busy}>
                    <span className="material-symbols-outlined" aria-hidden="true" style={{ fontSize: 19 }}>verified_user</span>
                    <span>{busy ? 'Signing in…' : 'Sign in & Start Workday'}</span>
                  </button>
                </form>
              )}
            </>
          ) : (
            <>
              <div className="scope-seg" style={{ width: '100%', display: 'grid', gridTemplateColumns: '1fr 1fr' }} role="tablist" aria-label="Sign-up method">
                <button type="button" className={emailMethod === 'password' ? 'active' : ''} onClick={() => { setEmailMethod('password'); setErr(''); }}>
                  Password
                </button>
                <button type="button" className={emailMethod === 'otp' ? 'active' : ''} onClick={() => { setEmailMethod('otp'); setErr(''); }}>
                  Passwordless OTP
                </button>
              </div>

              {emailMethod === 'otp' ? (
                !otpSent ? (
                  <form onSubmit={handleSendOtp} style={{ display: 'grid', gap: 12 }}>
                    <label className="field">
                      <span>Work or personal email</span>
                      <input
                        type="email"
                        value={otpEmail}
                        onChange={(e) => setOtpEmail(e.target.value)}
                        placeholder="aarav@company.com"
                        autoComplete="email"
                        required
                      />
                    </label>
                    <button type="submit" className="primary" style={{ minHeight: 46 }} disabled={busy}>
                      <span className="material-symbols-outlined" aria-hidden="true" style={{ fontSize: 18 }}>mark_email_read</span>
                      <span>{busy ? 'Sending 6-digit OTP…' : 'Sign Up with 6-Digit Email OTP'}</span>
                    </button>
                  </form>
                ) : (
                  <form onSubmit={handleVerifyOtp} style={{ display: 'grid', gap: 12 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 12, color: 'var(--muted)' }}>
                      <span>Code sent to <strong style={{ color: 'var(--ink)' }}>{otpEmail}</strong></span>
                      <span className="mono" style={{ color: otpExpiresLeft <= 60 ? 'var(--red-ink)' : 'var(--green)' }}>
                        {otpExpiresLeft > 0 ? `Expires ${fmtMMSS(otpExpiresLeft)}` : 'Expired'}
                      </span>
                    </div>
                    <input
                      className="otp-input"
                      inputMode="numeric"
                      autoComplete="one-time-code"
                      maxLength={6}
                      value={otpCode}
                      onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                      placeholder="000000"
                      required
                    />
                    <div style={{ display: 'flex', gap: 8 }}>
                      <button type="submit" className="primary" style={{ flex: 1, minHeight: 44 }} disabled={busy || otpCode.length !== 6 || otpExpiresLeft <= 0}>
                        {busy ? 'Creating account…' : 'Verify OTP & Continue'}
                      </button>
                      <button type="button" className="secondary" disabled={busy || otpCooldown > 0} onClick={() => handleSendOtp()}>
                        {otpCooldown > 0 ? `${otpCooldown}s` : 'Resend'}
                      </button>
                    </div>
                    <button
                      type="button"
                      className="ghost smallbtn"
                      style={{ justifySelf: 'start', fontSize: 11.5 }}
                      onClick={() => { setOtpSent(false); setOtpCode(''); setErr(''); setInfoMsg(''); }}
                    >
                      ← Change email
                    </button>
                  </form>
                )
              ) : (
                <form onSubmit={handleSignup} style={{ display: 'grid', gap: 12 }}>
                  <label className="field">
                    <span>Full name</span>
                    <input value={suName} onChange={(e) => setSuName(e.target.value)} placeholder="Aarav Mehta" autoComplete="name" required minLength={2} />
                  </label>
                  <label className="field">
                    <span>Work email</span>
                    <input type="email" value={suEmail} onChange={(e) => setSuEmail(e.target.value)} placeholder="aarav@company.com" autoComplete="email" required />
                  </label>
                  <label className="field">
                    <span>Password</span>
                    <div className="pw-wrap">
                      <input
                        type={showSuPw ? 'text' : 'password'}
                        value={suPassword}
                        onChange={(e) => setSuPassword(e.target.value)}
                        placeholder="Create a strong password"
                        autoComplete="new-password"
                        required
                        minLength={8}
                      />
                      <button type="button" className="pw-eye" onClick={() => setShowSuPw((v) => !v)} aria-label={showSuPw ? 'Hide' : 'Show'}>
                        <span className="material-symbols-outlined" style={{ fontSize: 18 }}>{showSuPw ? 'visibility_off' : 'visibility'}</span>
                      </button>
                    </div>
                    <PasswordStrength password={suPassword} />
                  </label>
                  <label className="field">
                    <span>Confirm password</span>
                    <input
                      type={showSuPw ? 'text' : 'password'}
                      value={suConfirm}
                      onChange={(e) => setSuConfirm(e.target.value)}
                      placeholder="Re-enter your password"
                      autoComplete="new-password"
                      required
                      minLength={8}
                    />
                    {suConfirm && suConfirm !== suPassword && (
                      <span role="alert" style={{ color: '#b42318', fontSize: 11.5 }}>Passwords do not match.</span>
                    )}
                  </label>
                  <label className="field">
                    <span>Registration passcode</span>
                    <div className="pw-wrap">
                      <input
                        type={showSuPasscode ? 'text' : 'password'}
                        value={suPasscode}
                        onChange={(e) => setSuPasscode(e.target.value)}
                        placeholder="Enter your passcode"
                        autoComplete="off"
                        required
                        maxLength={64}
                      />
                      <button type="button" className="pw-eye" onClick={() => setShowSuPasscode((v) => !v)} aria-label={showSuPasscode ? 'Hide passcode' : 'Show passcode'}>
                        <span className="material-symbols-outlined" style={{ fontSize: 18 }}>{showSuPasscode ? 'visibility_off' : 'visibility'}</span>
                      </button>
                    </div>
                    <span style={{ color: 'var(--muted)', fontSize: 11.5 }}>Your passcode automatically determines your role — do not share admin codes.</span>
                  </label>
                  <label className="field">
                    <span>Timezone</span>
                    <select value={suTimezone} onChange={(e) => setSuTimezone(e.target.value)}>
                      <option value="Asia/Kolkata">Asia/Kolkata</option>
                      <option value="UTC">UTC</option>
                      <option value="America/New_York">America/New_York</option>
                      <option value="America/Los_Angeles">America/Los_Angeles</option>
                      <option value="Europe/London">Europe/London</option>
                    </select>
                  </label>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, color: 'var(--muted)', cursor: 'pointer' }}>
                    <input type="checkbox" checked={rememberMe} onChange={(e) => setRememberMe(e.target.checked)} />
                    <span>Remember session on this device (30d)</span>
                  </label>
                  {signupDone && (
                    <div className="hint" role="status" style={{ marginBottom: 0 }}>
                      <span>Account created! Detected Role: <strong>{signupDone.label}</strong>. Redirecting to your dashboard…</span>
                    </div>
                  )}
                  <button type="submit" className="primary" style={{ minHeight: 46 }} disabled={busy || !!signupDone}>
                    <span className="material-symbols-outlined" aria-hidden="true" style={{ fontSize: 19 }}>person_add</span>
                    <span>{busy ? 'Creating account…' : 'Create Account'}</span>
                  </button>
                </form>
              )}
            </>
          )}

          {/* Dev-only drawer — only rendered when local_dev_auth is true */}
          {session.local_dev_auth && (
            <div style={{ borderTop: '1px solid var(--line)', paddingTop: 10 }}>
              <button
                type="button"
                className="ghost smallbtn"
                style={{ width: '100%', justifyContent: 'space-between', fontSize: 11, opacity: 0.72 }}
                onClick={() => setShowDevDrawer((v) => !v)}
              >
                <span>Dev quick sign-in tools</span>
                <span>{showDevDrawer ? '▲' : '▼'}</span>
              </button>
              {showDevDrawer && (
                <div style={{ display: 'grid', gap: 8, marginTop: 8 }}>
                  {session.local_users && session.local_users.length > 0 && (
                    <div>
                      <button type="button" className="ghost smallbtn" style={{ width: '100%', justifyContent: 'space-between' }} onClick={() => setShowDemos((v) => !v)}>
                        <span>Quick Demo Accounts ({session.local_users.length})</span>
                        <span>{showDemos ? '▲' : '▼'}</span>
                      </button>
                      {showDemos && (
                        <div className="persona-list" style={{ marginTop: 6 }}>
                          {session.local_users.map((u) => (
                            <button
                              key={u.id}
                              type="button"
                              disabled={busy}
                              className="persona-btn"
                              style={{ padding: '8px 11px' }}
                              onClick={() => submitPostSession({ mode: 'local', local_user_id: u.id })}
                            >
                              <div style={{ minWidth: 0 }}>
                                <strong style={{ fontSize: 12.5 }}>{u.name}</strong>
                                <div style={{ fontSize: 11, color: 'var(--muted)' }}>{u.role_title || u.employment_type} · {u.email}</div>
                              </div>
                              <span className="pill">{u.roles[0] || 'Member'}</span>
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                  <div>
                    <button type="button" className="ghost smallbtn" style={{ width: '100%', justifyContent: 'space-between' }} onClick={() => setShowTokenBox((v) => !v)}>
                      <span>RS256 Token Connect</span>
                      <span>{showTokenBox ? '▲' : '▼'}</span>
                    </button>
                    {showTokenBox && (
                      <form onSubmit={(e) => { e.preventDefault(); submitPostSession({ token: apiToken.trim() }); }} style={{ display: 'grid', gap: 8, marginTop: 6 }}>
                        <input type="password" value={apiToken} onChange={(e) => setApiToken(e.target.value)} placeholder="Paste RS256 JWT…" required />
                        <button type="submit" className="secondary smallbtn" disabled={busy || !apiToken.trim()}>Connect with JWT</button>
                      </form>
                    )}
                  </div>
                </div>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
