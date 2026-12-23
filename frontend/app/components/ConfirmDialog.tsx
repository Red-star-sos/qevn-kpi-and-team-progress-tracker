'use client';
import { useState } from 'react';

/** In-app replacement for window.confirm / window.prompt. Set `reasonLabel` to also collect text. */
export default function ConfirmDialog({ title, message, confirmLabel = 'Confirm', danger, reasonLabel, reasonRequired, onConfirm, onCancel }: {
  title: string; message?: string; confirmLabel?: string; danger?: boolean; reasonLabel?: string; reasonRequired?: boolean;
  onConfirm: (reason: string) => void | Promise<void>; onCancel: () => void;
}) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const blocked = !!reasonRequired && reason.trim().length < 2;
  return (
    <div className="modalback" onClick={onCancel} style={{ zIndex: 90 }}>
      <form className="panel modal" style={{ width: 'min(460px,100%)' }} role="dialog" aria-modal="true" aria-label={title}
        onClick={(e) => e.stopPropagation()}
        onSubmit={async (e) => { e.preventDefault(); if (blocked) return; setBusy(true); try { await onConfirm(reason.trim()); } finally { setBusy(false); } }}>
        <h3 style={{ margin: '0 0 6px' }}>{title}</h3>
        {message && <p className="muted" style={{ marginTop: 0 }}>{message}</p>}
        {reasonLabel && <label className="field"><span>{reasonLabel}{reasonRequired ? ' (required)' : ''}</span><textarea autoFocus rows={3} value={reason} onChange={(e) => setReason(e.target.value)} /></label>}
        <div className="btn-row" style={{ marginTop: 12 }}>
          <button className={danger ? 'danger smallbtn' : 'primary smallbtn'} disabled={busy || blocked}>{confirmLabel}</button>
          <button type="button" className="secondary smallbtn" onClick={onCancel}>Cancel</button>
        </div>
      </form>
    </div>
  );
}
