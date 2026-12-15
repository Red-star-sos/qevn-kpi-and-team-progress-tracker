'use client';
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import Link from 'next/link';

export default function VerifyEmailPage() {
  const router = useRouter();
  const [status, setStatus] = useState<'pending' | 'ok' | 'err'>('pending');
  const [msg, setMsg] = useState('Verifying your email address…');

  useEffect(() => {
    const token = new URLSearchParams(window.location.search).get('token') || '';
    if (!token) { setStatus('err'); setMsg('Verification link is missing or expired.'); return; }
    fetch('/api/backend/auth/verify-email', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token }),
    })
      .then((r) => r.json())
      .then((j) => {
        if (j.ok || j.email_verified_at) {
          setStatus('ok');
          setMsg('Email verified! Redirecting…');
          setTimeout(() => router.replace('/my-dashboard'), 1800);
        } else {
          setStatus('err');
          setMsg(j.detail || 'Verification failed — link may have expired.');
        }
      })
      .catch(() => { setStatus('err'); setMsg('Network error — please try again.'); });
  }, []);

  return (
    <div className="login-shell">
      <div className="mesh-blobs" aria-hidden="true">
        <div className="mesh-blob mesh-blob-1" /><div className="mesh-blob mesh-blob-2" />
      </div>
      <main className="login-main">
        <section className="login-card" style={{ maxWidth: 420, padding: '32px 28px', gap: 18, textAlign: 'center' }}>
          <h1 style={{ fontSize: 20 }}>Email verification</h1>
          <div className={status === 'ok' ? 'hint' : status === 'err' ? 'errorbox' : ''}>
            <span>{status === 'pending' && '⏳ '}{status === 'ok' && '✓ '}{msg}</span>
          </div>
          {status === 'err' && (
            <Link href="/login" className="ghost smallbtn" style={{ justifyContent: 'center' }}>← Back to sign in</Link>
          )}
        </section>
      </main>
    </div>
  );
}
