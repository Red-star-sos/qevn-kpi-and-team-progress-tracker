'use client';
import { useEffect, useState } from 'react';
import { apiFetch, fmtDateTime } from '../../lib/api';
import type { MeResponse } from '../../lib/types';

type Settings = { name: string; timezone: string; logo_url: string | null; brand_color: string | null; retention_days: number | null };
type Passcode = { role_key: 'admin' | 'developer' | 'intern'; is_active: boolean; single_use: boolean; uses_count: number; last_used_at: string | null; rotated_at: string | null };

const ROLE_COPY: Record<string, { title: string; hint: string }> = {
  admin: { title: 'Admin passcode', hint: 'Grants full workspace administration. Keep it disabled unless you are onboarding another administrator.' },
  developer: { title: 'Developer passcode', hint: 'Creates Developer (team member) accounts.' },
  intern: { title: 'Intern passcode', hint: 'Creates Intern accounts.' },
};

function PasscodeCard({ row, onSaved }: { row: Passcode; onSaved: (msg: string) => void }) {
  const [next, setNext] = useState('');
  const [show, setShow] = useState(false);
  const [active, setActive] = useState(row.is_active);
  const [single, setSingle] = useState(row.single_use);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [confirming, setConfirming] = useState(false);
  const copy = ROLE_COPY[row.role_key];
  const dirty = next.trim().length > 0 || active !== row.is_active || single !== row.single_use;

  useEffect(() => { setActive(row.is_active); setSingle(row.single_use); }, [row.is_active, row.single_use]);

  async function save() {
    setBusy(true); setErr('');
    try {
      const body: Record<string, unknown> = { is_active: active, single_use: single };
      if (next.trim()) body.passcode = next.trim();
      await apiFetch(`/workspace/passcodes/${row.role_key}`, { method: 'PATCH', body });
      setNext(''); setConfirming(false);
      onSaved(`${copy.title} updated.`);
    } catch (e: any) {
      setErr(e.message || 'Could not update passcode.');
    } finally { setBusy(false); }
  }

  return (
    <div className="card" style={{ padding: 16, display: 'grid', gap: 10 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
        <strong>{copy.title}</strong>
        <span className="pill" style={{ background: row.is_active ? 'var(--green)' : 'var(--line)', color: row.is_active ? '#fff' : 'var(--ink)' }}>
          {row.is_active ? 'Active' : 'Disabled'}
        </span>
      </div>
      <small className="muted">{copy.hint}</small>
      <small className="muted">
        Used {row.uses_count} time{row.uses_count === 1 ? '' : 's'}
        {row.last_used_at ? ` · last used ${fmtDateTime(row.last_used_at)}` : ''}
        {row.rotated_at ? ` · rotated ${fmtDateTime(row.rotated_at)}` : ' · never rotated (initial code)'}
      </small>
      <label className="field">
        <span>Set a new passcode</span>
        <div className="pw-wrap">
          <input type={show ? 'text' : 'password'} value={next} onChange={(e) => setNext(e.target.value)} placeholder="Leave blank to keep current" autoComplete="off" minLength={3} maxLength={64} />
          <button type="button" className="pw-eye" onClick={() => setShow((v) => !v)} aria-label={show ? 'Hide passcode' : 'Show passcode'}>
            <span className="material-symbols-outlined" style={{ fontSize: 18 }}>{show ? 'visibility_off' : 'visibility'}</span>
          </button>
        </div>
      </label>
      <label style={{ display: 'flex', gap: 6, alignItems: 'center', fontSize: 13 }}>
        <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} /> Active (accepts new registrations)
      </label>
      <label style={{ display: 'flex', gap: 6, alignItems: 'center', fontSize: 13 }}>
        <input type="checkbox" checked={single} onChange={(e) => setSingle(e.target.checked)} /> Single-use (locks after one registration)
      </label>
      {err && <div className="errorbox" role="alert"><span>{err}</span></div>}
      {confirming ? (
        <div className="hint" style={{ display: 'grid', gap: 8 }}>
          <span>
            {next.trim() ? 'Rotating invalidates the old code immediately. ' : ''}
            {row.role_key === 'admin' && active ? 'An active admin passcode lets anyone who knows it become an administrator. ' : ''}
            Continue?
          </span>
          <div className="btn-row">
            <button className="primary smallbtn" disabled={busy} onClick={save}>{busy ? 'Saving…' : 'Confirm'}</button>
            <button className="secondary smallbtn" disabled={busy} onClick={() => setConfirming(false)}>Cancel</button>
          </div>
        </div>
      ) : (
        <button className="primary smallbtn" disabled={!dirty || busy} onClick={() => setConfirming(true)}>Save changes</button>
      )}
    </div>
  );
}

export default function SystemSettingsView({ me }: { me: MeResponse | null }) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [passcodes, setPasscodes] = useState<Passcode[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [saving, setSaving] = useState(false);

  async function load() {
    setLoading(true);
    try {
      const [st, pc] = await Promise.all([apiFetch<Settings>('/workspace/settings'), apiFetch<Passcode[]>('/workspace/passcodes')]);
      setSettings(st);
      setPasscodes(pc);
    } catch (e: any) {
      setErr(e.message || 'Could not load settings.');
    } finally { setLoading(false); }
  }
  useEffect(() => { if (me) load(); }, [me?.user?.user_id]);

  async function saveSettings(e: React.FormEvent) {
    e.preventDefault();
    if (!settings) return;
    setSaving(true); setErr(''); setMsg('');
    try {
      const out = await apiFetch<Settings>('/workspace/settings', {
        method: 'PATCH',
        body: {
          name: settings.name,
          timezone: settings.timezone,
          logo_url: settings.logo_url || null,
          brand_color: settings.brand_color || null,
          retention_days: settings.retention_days ? Number(settings.retention_days) : null,
        },
      });
      setSettings(out);
      setMsg('Workspace settings saved.');
    } catch (e: any) {
      setErr(e.message || 'Could not save settings.');
    } finally { setSaving(false); }
  }

  if (loading) return <div className="skel-card" style={{ height: 260 }} aria-busy="true" />;

  return (
    <div style={{ display: 'grid', gap: 18 }}>
      {err && <div className="errorbox" role="alert"><span>{err}</span><button onClick={() => setErr('')} aria-label="Dismiss">×</button></div>}
      {msg && <div className="hint"><span>{msg}</span></div>}

      <section className="panel">
        <h2 style={{ marginTop: 0 }}>Workspace</h2>
        {settings && (
          <form onSubmit={saveSettings} style={{ display: 'grid', gap: 12, maxWidth: 560 }}>
            <label className="field"><span>Organization name</span>
              <input value={settings.name} onChange={(e) => setSettings({ ...settings, name: e.target.value })} required minLength={2} maxLength={140} /></label>
            <label className="field"><span>Timezone (IANA)</span>
              <input value={settings.timezone} onChange={(e) => setSettings({ ...settings, timezone: e.target.value })} placeholder="Asia/Kolkata" /></label>
            <label className="field"><span>Brand color</span>
              <input value={settings.brand_color || ''} onChange={(e) => setSettings({ ...settings, brand_color: e.target.value })} placeholder="#0f7a4f" maxLength={7} /></label>
            <label className="field"><span>Logo URL (https)</span>
              <input value={settings.logo_url || ''} onChange={(e) => setSettings({ ...settings, logo_url: e.target.value })} placeholder="https://…" /></label>
            <label className="field"><span>Data retention (days)</span>
              <input type="number" min={30} max={3650} value={settings.retention_days ?? ''} onChange={(e) => setSettings({ ...settings, retention_days: e.target.value ? Number(e.target.value) : null })} /></label>
            <button className="primary" type="submit" disabled={saving}>{saving ? 'Saving…' : 'Save workspace settings'}</button>
          </form>
        )}
      </section>

      <section className="panel">
        <h2 style={{ marginTop: 0 }}>Registration passcodes</h2>
        <p className="muted" style={{ marginTop: 0 }}>
          A new account&apos;s role is decided by the passcode it registers with. Codes are stored hashed and can never be viewed again — set a new one to rotate it. Each code must be unique across roles.
        </p>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 12 }}>
          {passcodes.map((row) => (
            <PasscodeCard key={row.role_key} row={row} onSaved={(m) => { setMsg(m); load(); }} />
          ))}
        </div>
      </section>
    </div>
  );
}
