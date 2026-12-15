'use client';
import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { apiFetch, fmtDateTime } from '../lib/api';
import type { AssistantCard, AssistantCommand, AssistantMessage } from '../lib/types';

type Props = {
  projectId?: string;
  projectName?: string;
  timezone?: string;
  onNavigate?: () => void;
};

export function AssistantCards({ cards, onNavigate }: { cards?: AssistantCard[]; onNavigate?: () => void }) {
  if (!cards || cards.length === 0) return null;
  return (
    <div style={{ display: 'grid', gap: 8 }}>
      {cards.map((c, idx) => (
        <div key={idx} className="bot-card">
          {c.title && (
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
              <strong style={{ fontSize: 12, color: 'var(--green)' }}>{c.title}</strong>
              {c.href && (
                <Link href={c.href} className="more" style={{ fontSize: 11.5 }} onClick={onNavigate}>
                  Open →
                </Link>
              )}
            </div>
          )}
          {c.type === 'stats' && Array.isArray(c.stats) && (
            <div className="bot-stat-grid">
              {c.stats.map((st, si) => (
                <div key={si} className="bot-stat-cell">
                  <div style={{ fontSize: 10.5, color: 'var(--muted)' }}>{st.label}</div>
                  <strong
                    className="mono"
                    style={{
                      fontSize: 14,
                      color: st.tone === 'bad' ? '#DC2626' : st.tone === 'warn' ? '#B45309' : 'var(--green)',
                    }}
                  >
                    {st.value}
                  </strong>
                </div>
              ))}
            </div>
          )}
          {c.type === 'list' && Array.isArray(c.rows) && (
            <div style={{ display: 'grid', gap: 6 }}>
              {c.rows.map((r, ri) => (
                <div key={ri} style={{ fontSize: 12, borderTop: ri === 0 ? 0 : '1px dashed var(--line)', paddingTop: ri === 0 ? 0 : 5 }}>
                  {r.href ? (
                    <Link href={r.href} className="more" style={{ fontWeight: 700, fontSize: 12 }} onClick={onNavigate}>
                      {r.title}
                    </Link>
                  ) : (
                    <strong>{r.title}</strong>
                  )}
                  {r.subtitle && <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>{r.subtitle}</div>}
                </div>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

export default function AssistantPanel({ projectId, projectName, timezone, onNavigate }: Props) {
  const [messages, setMessages] = useState<AssistantMessage[]>([]);
  const [commands, setCommands] = useState<AssistantCommand[]>([]);
  const [defaults, setDefaults] = useState<string[]>([
    "What's my today's task?",
    'Who is on break?',
    'Show my KPIs',
    'How many commits did I make?',
  ]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [err, setErr] = useState('');
  const endRef = useRef<HTMLDivElement | null>(null);

  async function loadInitial() {
    setLoading(true);
    setErr('');
    try {
      const qs = projectId ? `?project_id=${encodeURIComponent(projectId)}&limit=50` : '?limit=50';
      const [hist, cmdRes] = await Promise.all([
        apiFetch<AssistantMessage[]>(`/assistant/history${qs}`),
        apiFetch<{ commands: AssistantCommand[]; suggestions: string[] }>('/assistant/commands').catch(() => null),
      ]);
      setMessages(Array.isArray(hist) ? hist : []);
      if (cmdRes?.commands) setCommands(cmdRes.commands);
      if (cmdRes?.suggestions?.length) setDefaults(cmdRes.suggestions);
    } catch (e: any) {
      setErr(e.message || 'Could not load QEVN Assistant');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadInitial();
  }, [projectId]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages.length, sending]);

  async function askQuestion(rawText: string) {
    const trimmed = rawText.trim();
    if (!trimmed || sending) return;
    setSending(true);
    setErr('');
    const tempUser: AssistantMessage = {
      id: `local-${Date.now()}`,
      role: 'user',
      body: trimmed,
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, tempUser]);
    setInput('');
    try {
      const reply = await apiFetch<AssistantMessage>('/assistant/ask', {
        method: 'POST',
        body: { message: trimmed, project_id: projectId || null },
      });
      setMessages((prev) => [...prev, reply]);
    } catch (e: any) {
      setErr(e.message || 'Assistant could not answer right now');
    } finally {
      setSending(false);
    }
  }

  async function clearHistory() {
    setErr('');
    try {
      const qs = projectId ? `?project_id=${encodeURIComponent(projectId)}` : '';
      await apiFetch(`/assistant/history${qs}`, { method: 'DELETE' });
      setMessages([]);
    } catch (e: any) {
      setErr(e.message || 'Could not clear history');
    }
  }

  function handleCommandClick(cmd: string) {
    if (cmd === '/person' || cmd === '/project') {
      setInput(`${cmd} `);
      return;
    }
    askQuestion(cmd);
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <div className="assistant-messages">
        {err && (
          <div className="errorbox" role="alert" style={{ marginBottom: 0 }}>
            <span>{err}</span>
            <button type="button" onClick={() => setErr('')} aria-label="Dismiss">×</button>
          </div>
        )}

        {loading ? (
          <div className="skel-card" style={{ height: 140 }} />
        ) : messages.length === 0 ? (
          <div className="bot-card" style={{ padding: 16 }}>
            <strong style={{ fontSize: 13.5, color: 'var(--green)' }}>
              QEVN Live Progress Assistant {projectName ? `· ${projectName}` : ''}
            </strong>
            <p style={{ margin: 0, fontSize: 12.5, color: 'var(--muted)' }}>
              Ask in plain English or pick a slash command. All answers come from live PostgreSQL records filtered strictly to your role scope.
            </p>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 4 }}>
              {defaults.map((q) => (
                <button key={q} type="button" className="slash-chip" onClick={() => askQuestion(q)}>
                  {q}
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((m) => (
            <div key={m.id} className={`bot-bubble ${m.role}`}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <strong style={{ fontSize: 11.5, opacity: 0.85 }}>
                  {m.role === 'user' ? 'You' : 'QEVN Assistant'}
                </strong>
                <small style={{ fontSize: 10.5, opacity: 0.7 }}>{fmtDateTime(m.created_at, timezone)}</small>
              </div>
              <div style={{ fontSize: 13, lineHeight: 1.45, whiteSpace: 'pre-wrap' }}>{m.body}</div>
              {m.role === 'assistant' && <AssistantCards cards={m.cards} onNavigate={onNavigate} />}
              {m.role === 'assistant' && m.suggestions && m.suggestions.length > 0 && (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 2 }}>
                  {m.suggestions.map((sg) => (
                    <button key={sg} type="button" className="slash-chip" onClick={() => askQuestion(sg)}>
                      {sg}
                    </button>
                  ))}
                </div>
              )}
            </div>
          ))
        )}
        {sending && (
          <div className="bot-bubble assistant" aria-busy="true" aria-label="Querying live workspace data">
            <small style={{ color: 'var(--muted)', fontWeight: 600 }}>Querying live PostgreSQL &amp; RAG chunks…</small>
            <div className="skeleton-shimmer" style={{ height: 12, width: '82%', borderRadius: 6 }} />
            <div className="skeleton-shimmer" style={{ height: 12, width: '58%', borderRadius: 6 }} />
          </div>
        )}
        <div ref={endRef} />
      </div>

      {commands.length > 0 && (
        <div className="slash-bar" aria-label="Slash commands">
          {commands.map((c) => (
            <button
              key={c.command}
              type="button"
              className="slash-chip"
              title={c.hint}
              onClick={() => handleCommandClick(c.command)}
            >
              {c.command}
            </button>
          ))}
          {messages.length > 0 && (
            <button type="button" className="ghost smallbtn" style={{ marginLeft: 'auto', minHeight: 24, padding: '2px 8px', fontSize: 11 }} onClick={clearHistory}>
              Clear
            </button>
          )}
        </div>
      )}

      <form
        onSubmit={(e) => {
          e.preventDefault();
          askQuestion(input);
        }}
        style={{ padding: 12, borderTop: '1px solid var(--line)', display: 'flex', gap: 8, background: 'var(--card-bg)' }}
      >
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask: What's my today's task? /person Neha..."
          style={{ flex: 1, minWidth: 0, border: '1px solid var(--line)', borderRadius: 10, padding: '9px 12px', background: 'var(--surface)', color: 'var(--ink)' }}
        />
        <button
          type="submit"
          className="smallbtn"
          disabled={sending || !input.trim()}
          style={{
            background: 'var(--brand-lime)',
            color: '#0D1F18',
            border: '1px solid #9BE555',
            fontWeight: 700,
            padding: '0 14px',
            borderRadius: 10,
            cursor: sending || !input.trim() ? 'not-allowed' : 'pointer',
            opacity: sending || !input.trim() ? 0.6 : 1,
          }}
        >
          {sending ? 'Asking…' : 'Ask ↑'}
        </button>
      </form>
    </div>
  );
}
