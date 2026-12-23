'use client';
import { useState } from 'react';

const TEMPLATES: Record<string, (n: string) => { subject: string; body: string }> = {
  task: (n) => ({ subject: 'Pending task update needed', body: `Hi ${n},\n\nYou have pending task(s) that need an update. Please review your task list and update the status or share any blockers.\n\nThanks` }),
  attendance: (n) => ({ subject: 'Attendance follow-up', body: `Hi ${n},\n\nI noticed a gap in your attendance record. Please check your attendance page and submit a correction request if needed.\n\nThanks` }),
  feedback: (n) => ({ subject: 'Feedback notice', body: `Hi ${n},\n\nI have shared some feedback for you. Please review it when you get a chance and let me know if you'd like to discuss.\n\nThanks` }),
};

/** Compose-only draft: opens the user's own mail app via mailto: — nothing is ever sent by QEVN. */
export default function InformMailModal({ name, email, onClose }: { name: string; email: string; onClose: () => void }) {
  const first = (name || '').split(' ')[0] || 'there';
  const [tpl, setTpl] = useState('task');
  const [subject, setSubject] = useState(TEMPLATES.task(first).subject);
  const [body, setBody] = useState(TEMPLATES.task(first).body);
  const [copied, setCopied] = useState(false);

  function pick(k: string) {
    setTpl(k);
    const t = TEMPLATES[k](first);
    setSubject(t.subject);
    setBody(t.body);
  }
  const href = `mailto:${encodeURIComponent(email)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;

  async function copy() {
    try {
      await navigator.clipboard.writeText(`To: ${email}\nSubject: ${subject}\n\n${body}`);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch { /* clipboard unavailable — user can select the text manually */ }
  }

  return (
    <div className="modalback" onClick={onClose} style={{ zIndex: 80 }}>
      <section className="panel modal" style={{ width: 'min(560px,100%)' }} role="dialog" aria-modal="true" aria-label="Compose mail draft" onClick={(e) => e.stopPropagation()}>
        <div className="panelhead"><div><h2>Inform via Mail</h2><p>Opens a draft in your mail app. Nothing is sent automatically.</p></div></div>
        <div className="formgrid">
          <label className="full">To<input value={email} readOnly /></label>
          <label className="full">Template
            <select value={tpl} onChange={(e) => pick(e.target.value)}>
              <option value="task">Pending task</option><option value="attendance">Attendance</option><option value="feedback">Feedback</option>
            </select></label>
          <label className="full">Subject<input value={subject} onChange={(e) => setSubject(e.target.value)} /></label>
          <label className="full">Message<textarea rows={7} value={body} onChange={(e) => setBody(e.target.value)} /></label>
        </div>
        <div className="btn-row" style={{ marginTop: 12 }}>
          <a className="primary smallbtn" href={href} style={{ textDecoration: 'none' }}>Open in Mail App</a>
          <button type="button" className="secondary smallbtn" onClick={copy}>{copied ? 'Copied ✓' : 'Copy Email & Draft'}</button>
          <button type="button" className="secondary smallbtn" onClick={onClose}>Close</button>
        </div>
      </section>
    </div>
  );
}
