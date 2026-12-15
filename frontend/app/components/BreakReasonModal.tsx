'use client';
import { useState } from 'react';
import { apiFetch, getDeviceId } from '../lib/api';
import type { AttendanceToday } from '../lib/types';

type Props = {
  breakTypes?: string[];
  onClose: () => void;
  onStarted: (next: AttendanceToday, reason: string, breakType: string) => void;
};

const QUICK_REASONS = [
  'Lunch / meal break',
  'Short coffee & stretch',
  'Personal errand',
  'Medical / wellness break',
];

export default function BreakReasonModal({ breakTypes, onClose, onStarted }: Props) {
  const options = breakTypes && breakTypes.length > 0 ? breakTypes : ['short', 'meal', 'personal', 'other'];
  const [breakType, setBreakType] = useState(options[0]);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const clean = reason.trim();
    if (clean.length < 2) {
      setErr('Please enter a brief break reason (at least 2 characters).');
      return;
    }
    setBusy(true);
    setErr('');
    try {
      const next = await apiFetch<AttendanceToday>('/attendance/break/start', {
        method: 'POST',
        body: {
          device_id: getDeviceId(),
          break_type: breakType,
          reason: clean,
        },
      });
      onStarted(next, clean, breakType);
      onClose();
    } catch (e: any) {
      setErr(e.message || 'Could not start break');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="modalback" onClick={onClose}>
      <section
        className="panel modal"
        style={{ width: 'min(520px, 100%)' }}
        role="dialog"
        aria-modal="true"
        aria-label="Start Break"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="panelhead">
          <div>
            <h2>Start Break</h2>
            <p>Your break timer pauses net work and notifies your Admin / Manager with your reason.</p>
          </div>
          <button type="button" className="secondary smallbtn" onClick={onClose}>Close</button>
        </div>

        {err && (
          <div className="errorbox" role="alert">
            <span>{err}</span>
            <button type="button" onClick={() => setErr('')}>×</button>
          </div>
        )}

        <form className="formgrid" onSubmit={submit}>
          <label className="full">
            Break category
            <select value={breakType} onChange={(e) => setBreakType(e.target.value)}>
              {options.map((bt) => (
                <option key={bt} value={bt}>
                  {bt.charAt(0).toUpperCase() + bt.slice(1)} break
                </option>
              ))}
            </select>
          </label>

          <div className="full" style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            {QUICK_REASONS.map((preset) => (
              <button
                key={preset}
                type="button"
                className="secondary smallbtn"
                onClick={() => setReason(preset)}
              >
                {preset}
              </button>
            ))}
          </div>

          <label className="full">
            Break reason (required — visible to Admin)
            <textarea
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="e.g. Stepping away for lunch until 1:45 PM..."
              required
              minLength={2}
              maxLength={500}
              autoFocus
            />
          </label>

          <div className="btn-row full" style={{ justifyContent: 'flex-end' }}>
            <button type="button" className="secondary" onClick={onClose} disabled={busy}>
              Cancel
            </button>
            <button type="submit" className="primary" disabled={busy || reason.trim().length < 2}>
              {busy ? 'Starting Break…' : 'Confirm Break & Notify Admin'}
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
