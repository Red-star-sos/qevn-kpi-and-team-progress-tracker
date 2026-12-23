'use client';
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import Link from 'next/link';

export default function AcceptInvitePage() {
  const router = useRouter();
  const [token, setToken] = useState('');
  const [preview, setPreview] = useState<{ org_name: string; role_name: string; email: string } | null>(null);
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [showPw, setShowPw] = useState(false);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [err, setErr] = useState('');

  useEffect(() => {
    const t = new URLSearchParams(window.location.search).get('token') || '';
    setToken(t);
    if (!t) { setErr('Invite link is missing or expired.'); return; }
    fetch(`/api/backend/auth/invites/preview?token=${encodeURIComponent(t)}`)
      .then((r) => r.json())
      .then((j) => { if (j.email) setPreview(j); else setErr(j.detail || 'Invalid invite.'); })
      .catch(() => setErr('Could not load invite details.'));
  }, []);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (name.trim().length < 2) { setErr('Enter your full name.'); return; }
    if (password.length < 8) { setErr('Password must be at least 8 characters.'); return; }
    setBusy(true);
    setErr('');
    try {
      const res = await fetch('/api/backend/auth/accept-invite', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token, name: name.trim(), password }),
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.detail || 'Could not accept invite.');
      setDone(true);
      setTimeout(() => router.replace('/login?info=account_created'), 2000);
    } catch (e: any) {
      setErr(e.message || 'Invite acceptance failed.');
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
        <section className="login-card" style={{ maxWidth: 440, padding: '32px 28px', gap: 18 }}>
          <div>
            <h1 style={{ fontSize: 20 }}>Accept workspace invite</h1>
            {preview && (
              <p style={{ marginTop: 6 }}>
                You've been invited to <strong>{preview.org_name}</strong> as <strong>{preview.role_name}</strong> ({preview.email}).
              </p>
            )}
          </div>
          {done ? (
            <div className="hint"><span>✓ Account created — redirecting to sign in…</span></div>
          ) : (
            <form onSubmit={handleSubmit} style={{ display: 'grid', gap: 14 }}>
              {err && <div className="errorbox" role="alert"><span>{err}</span></div>}
              <label className="field">
                <span>Your full name</span>
                <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Full name" required minLength={2} disabled={!token || !!err} />
              </label>
              <label className="field">
                <span>Create password</span>
                <div className="pw-wrap">
                  <input
                    type={showPw ? 'text' : 'password'}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="At least 8 characters"
                    autoComplete="new-password"
                    required
                    minLength={8}
                    disabled={!token || !!err}
                  />
                  <button type="button" className="pw-eye" onClick={() => setShowPw((v) => !v)} aria-label="Toggle">
                    <span className="material-symbols-outlined" style={{ fontSize: 18 }}>{showPw ? 'visibility_off' : 'visibility'}</span>
                  </button>
                </div>
              </label>
              <button type="submit" className="primary" disabled={busy || !token || !!err}>
                {busy ? 'Creating account…' : 'Create account & join workspace'}
              </button>
            </form>
          )}
          <Link href="/login" className="ghost smallbtn" style={{ justifyContent: 'center' }}>← Sign in instead</Link>
        </section>
      </main>
    </div>
  );
}
