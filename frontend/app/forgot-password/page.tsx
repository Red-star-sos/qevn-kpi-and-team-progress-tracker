'use client';
import { useState } from 'react';
import Link from 'next/link';

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState('');
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!email.trim()) return;
    setBusy(true);
    setErr('');
    try {
      const res = await fetch('/api/backend/auth/forgot-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: email.trim() }),
      });
      if (!res.ok && res.status !== 200) {
        const j = await res.json().catch(() => ({}));
        throw new Error(j.detail || 'Request failed.');
      }
      setSent(true);
    } catch (e: any) {
      setErr(e.message || 'Could not send reset email.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-shell">
      <div className="mesh-blobs" aria-hidden="true">
        <div className="mesh-blob mesh-blob-1" />
        <div className="mesh-blob mesh-blob-2" />
      </div>
      <main className="login-main">
        <section className="login-card" style={{ maxWidth: 420, padding: '32px 28px', gap: 18 }}>
          <div>
            <h1 style={{ fontSize: 20 }}>Reset password</h1>
            <p style={{ marginTop: 6 }}>Enter your work email and we'll send a reset link.</p>
          </div>
          {sent ? (
            <div className="hint">
              <span>✓ If that email is registered, a reset link is on its way. Check your inbox (and spam).</span>
            </div>
          ) : (
            <form onSubmit={handleSubmit} style={{ display: 'grid', gap: 14 }}>
              {err && <div className="errorbox" role="alert"><span>{err}</span></div>}
              <label className="field">
                <span>Work email</span>
                <input
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@company.com"
                  autoComplete="email"
                  required
                />
              </label>
              <button type="submit" className="primary" disabled={busy}>
                {busy ? 'Sending…' : 'Send reset link'}
              </button>
            </form>
          )}
          <Link href="/login" className="ghost smallbtn" style={{ justifyContent: 'center' }}>← Back to sign in</Link>
        </section>
      </main>
    </div>
  );
}
