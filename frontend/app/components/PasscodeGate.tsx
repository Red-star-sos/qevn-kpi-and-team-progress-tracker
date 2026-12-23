'use client';
import { useState } from 'react';
import { apiFetch } from '../lib/api';

/**
 * Shown when a Google / GitHub / email-OTP identity is verified but has no QEVN account yet.
 * The registration passcode (never a client-side choice) decides the role, exactly as on the email signup form.
 */
export default function PasscodeGate({ onDone, onSignOut }: { onDone: (route: string) => void; onSignOut: () => void }) {
  const [passcode, setPasscode] = useState('');
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [detected, setDetected] = useState<{ label: string; route: string } | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!passcode.trim() || busy) return;
    setBusy(true);
    setErr('');
    try {
      const r = await apiFetch<any>('/auth/complete-signup', { method: 'POST', body: { passcode: passcode.trim() } });
      setDetected({ label: r.detected_role_label, route: r.dashboard_route });
      setTimeout(() => onDone(r.dashboard_route), 1200);
    } catch (ex: any) {
      setErr(ex.message || 'Could not verify the passcode.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-shell" style={{ display: 'grid', placeItems: 'center', minHeight: '100vh', padding: 16 }}>
      <form className="panel" style={{ width: 'min(440px,100%)', display: 'grid', gap: 12 }} onSubmit={submit} aria-label="Finish creating your account">
        <div>
          <h1 style={{ margin: 0, fontSize: 22 }}>One last step</h1>
          <p className="muted" style={{ margin: '6px 0 0' }}>
            Your email is verified. Enter your workspace registration passcode to finish creating your account.
            Your passcode automatically determines your role — do not share admin codes.
          </p>
        </div>
        {detected ? (
          <div className="pill" role="status" style={{ padding: '10px 12px' }}>
            Account created! Detected Role: {detected.label}. Redirecting to your dashboard...
          </div>
        ) : (
          <>
            <label className="field">
              <span>Registration passcode</span>
              <div style={{ display: 'flex', gap: 6 }}>
                <input
                  autoFocus
                  type={show ? 'text' : 'password'}
                  autoComplete="off"
                  value={passcode}
                  onChange={(e) => setPasscode(e.target.value)}
                  maxLength={64}
                  style={{ flex: 1 }}
                />
                <button type="button" className="secondary smallbtn" onClick={() => setShow((v) => !v)} aria-label={show ? 'Hide passcode' : 'Show passcode'}>
                  {show ? 'Hide' : 'Show'}
                </button>
              </div>
            </label>
            {err && <div className="error" role="alert">{err}</div>}
            <div className="btn-row">
              <button className="primary" disabled={busy || !passcode.trim()}>{busy ? 'Checking…' : 'Create my account'}</button>
              <button type="button" className="secondary" onClick={onSignOut}>Sign out</button>
            </div>
          </>
        )}
      </form>
    </main>
  );
}
