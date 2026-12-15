'use client';
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import Link from 'next/link';

export default function ResetPasswordPage() {
  const router = useRouter();
  const [token, setToken] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [showPw, setShowPw] = useState(false);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [err, setErr] = useState('');

  useEffect(() => {
    const t = new URLSearchParams(window.location.search).get('token') || '';
    setToken(t);
    if (!t) setErr('Reset link is missing or expired.');
  }, []);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (password !== confirm) { setErr('Passwords do not match.'); return; }
    if (password.length < 8) { setErr('Password must be at least 8 characters.'); return; }
    setBusy(true);
    setErr('');
    try {
      const res = await fetch('/api/backend/auth/reset-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token, new_password: password }),
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || 'Could not reset password.');
      setDone(true);
      setTimeout(() => router.replace('/login'), 2500);
    } catch (e: any) {
      setErr(e.message || 'Reset failed.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-shell">
      <div className="mesh-blobs" aria-hidden="true">
        <div className="mesh-blob mesh-blob-1" /><div className="mesh-blob mesh-blob-2" />
      </div>
      <main className="login-main">
        <section className="login-card" style={{ maxWidth: 420, padding: '32px 28px', gap: 18 }}>
          <div>
            <h1 style={{ fontSize: 20 }}>Choose a new password</h1>
            <p style={{ marginTop: 6 }}>Must be at least 8 characters with mixed case and a number.</p>
          </div>
          {done ? (
            <div className="hint"><span>✓ Password updated — redirecting to sign in…</span></div>
          ) : (
            <form onSubmit={handleSubmit} style={{ display: 'grid', gap: 14 }}>
              {err && <div className="errorbox" role="alert"><span>{err}</span></div>}
              <label className="field">
                <span>New password</span>
                <div className="pw-wrap">
                  <input
                    type={showPw ? 'text' : 'password'}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="New password"
                    autoComplete="new-password"
                    required
                    minLength={8}
                    disabled={!token}
                  />
                  <button type="button" className="pw-eye" onClick={() => setShowPw((v) => !v)} aria-label="Toggle">
                    <span className="material-symbols-outlined" style={{ fontSize: 18 }}>{showPw ? 'visibility_off' : 'visibility'}</span>
                  </button>
                </div>
              </label>
              <label className="field">
                <span>Confirm password</span>
                <input
                  type={showPw ? 'text' : 'password'}
                  value={confirm}
                  onChange={(e) => setConfirm(e.target.value)}
                  placeholder="Repeat password"
                  autoComplete="new-password"
                  required
                  disabled={!token}
                />
              </label>
              <button type="submit" className="primary" disabled={busy || !token}>
                {busy ? 'Saving…' : 'Set new password'}
              </button>
            </form>
          )}
          <Link href="/login" className="ghost smallbtn" style={{ justifyContent: 'center' }}>← Back to sign in</Link>
        </section>
      </main>
    </div>
  );
}
