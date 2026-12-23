'use client';
import { useEffect, useState } from 'react';

const TOKEN = /(@\[[^\]]{1,120}\]\([0-9a-fA-F-]{36}\)|#\[[^\]]{1,200}\]\([0-9a-fA-F-]{36}\)|@all\b|@qevn\b)/g;
const U = /^@\[([^\]]*)\]\(([^)]*)\)$/;
const H = /^#\[([^\]]*)\]\(([^)]*)\)$/;

export const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/webp', 'image/gif'];
export const fileUrl = (id: string, inline = false) => `/api/backend/collab/files/${id}/download${inline ? '?inline=1' : ''}`;

/** Message body with @user chips, #task / #project links, and plain @all / @qevn highlights. */
export function RichBody({ body, projectIds, onOpenTask, meName }: { body: string; projectIds: Set<string>; onOpenTask: (id: string) => void; meName?: string }) {
  const parts = String(body).split(TOKEN);
  return (
    <span>
      {parts.map((part, i) => {
        const u = U.exec(part);
        if (u) return <span key={i} className="pill info" style={{ fontWeight: 600 }} title="Mentioned teammate">@{u[1]}</span>;
        const h = H.exec(part);
        if (h) {
          const id = h[2];
          if (projectIds.has(id)) return <a key={i} className="pill" style={{ textDecoration: 'none' }} href={`/team-collab?project=${id}`}>#{h[1]}</a>;
          return <button key={i} type="button" className="pill" style={{ cursor: 'pointer', border: 0 }} onClick={() => onOpenTask(id)} title="Open task">#{h[1]}</button>;
        }
        if (part === '@all' || part === '@qevn') return <strong key={i} style={{ color: 'var(--green)' }}>{part}</strong>;
        return <span key={i}>{part}</span>;
      })}
    </span>
  );
}

export function Lightbox({ src, name, onClose }: { src: string; name: string; onClose: () => void }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', k);
    return () => window.removeEventListener('keydown', k);
  }, [onClose]);
  return (
    <div className="modalback" onClick={onClose} style={{ zIndex: 95, background: 'rgba(0,0,0,.78)' }} role="dialog" aria-modal="true" aria-label={`Preview of ${name}`}>
      <div onClick={(e) => e.stopPropagation()} style={{ maxWidth: '92vw', maxHeight: '90vh', display: 'grid', gap: 8, justifyItems: 'center' }}>
        <img src={src} alt={name} style={{ maxWidth: '92vw', maxHeight: '80vh', borderRadius: 10, background: '#fff' }} />
        <div className="btn-row"><span style={{ color: '#fff' }}>{name}</span><a className="primary smallbtn" href={src.replace('?inline=1', '')} style={{ textDecoration: 'none' }}>Download</a><button className="secondary smallbtn" onClick={onClose}>Close</button></div>
      </div>
    </div>
  );
}

export function PdfModal({ src, name, onClose }: { src: string; name: string; onClose: () => void }) {
  return (
    <div className="modalback" onClick={onClose} style={{ zIndex: 95 }} role="dialog" aria-modal="true" aria-label={`PDF preview of ${name}`}>
      <section className="panel modal wide" style={{ width: 'min(900px,96vw)', height: '88vh', display: 'grid', gridTemplateRows: 'auto 1fr', gap: 8 }} onClick={(e) => e.stopPropagation()}>
        <div className="panelhead"><h3 style={{ margin: 0 }}>{name}</h3><div className="btn-row"><a className="primary smallbtn" href={src.replace('?inline=1', '')} style={{ textDecoration: 'none' }}>Download</a><button className="secondary smallbtn" onClick={onClose}>Close</button></div></div>
        <iframe src={src} title={name} style={{ width: '100%', height: '100%', border: '1px solid var(--line)', borderRadius: 8 }} />
      </section>
    </div>
  );
}

type Att = { file_id: string; filename: string; content_type?: string; size_bytes?: number };

/** Image thumbnail (opens lightbox), PDF badge (opens viewer) or plain download chip. */
export function AttachmentChip({ att, fmtBytes, onImage, onPdf }: { att: Att; fmtBytes: (n: number | null | undefined) => string; onImage: (a: Att) => void; onPdf: (a: Att) => void }) {
  const ct = (att.content_type || '').toLowerCase();
  const isImg = IMAGE_TYPES.includes(ct);
  const isPdf = ct === 'application/pdf';
  return (
    <div style={{ display: 'grid', gap: 4, maxWidth: 220 }}>
      {isImg && (
        <button type="button" onClick={() => onImage(att)} style={{ border: '1px solid var(--line)', borderRadius: 10, padding: 0, overflow: 'hidden', cursor: 'zoom-in', background: 'var(--card-bg)' }} aria-label={`Open ${att.filename}`}>
          <img src={fileUrl(att.file_id, true)} alt={att.filename} loading="lazy" style={{ display: 'block', width: 200, height: 130, objectFit: 'cover' }} />
        </button>)}
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
        {isPdf && <button type="button" className="pill" style={{ cursor: 'pointer', border: 0 }} onClick={() => onPdf(att)}>PDF · Preview</button>}
        <a className="secondary smallbtn" href={fileUrl(att.file_id)} target="_blank" rel="noreferrer">Download</a>
        <small className="muted" style={{ overflow: 'hidden', textOverflow: 'ellipsis', maxWidth: 150 }}>{att.filename} ({fmtBytes(att.size_bytes)})</small>
      </div>
    </div>
  );
}

export type PickItem = { label: string; sub: string; value: string };

/** `@` → teammates, `#` → tasks & projects. Returns suggestions for the trailing token in `text`. */
export function mentionSuggestions(text: string, people: { id: string; name: string; role_title?: string | null; employment_type?: string }[], tasks: { id: string; title: string }[], projects: { id: string; name: string }[]): { kind: '@' | '#'; items: PickItem[]; re: RegExp } | null {
  const at = text.match(/(?:^|\s)@([^\s@#\[\]]*)$/);
  if (at) {
    const q = at[1].toLowerCase();
    const items: PickItem[] = [
      { label: '@qevn', sub: 'Ask QEVN Progress Bot (private reply)', value: '@qevn ' },
      { label: '@all', sub: 'Notify the whole workspace', value: '@all ' },
      ...people.map((p) => ({ label: `@${p.name}`, sub: p.role_title || p.employment_type || 'Member', value: `@[${p.name}](${p.id}) ` })),
    ].filter((it) => it.label.toLowerCase().includes(q) || it.sub.toLowerCase().includes(q));
    return items.length ? { kind: '@', items: items.slice(0, 7), re: /(?:^|\s)@[^\s@#\[\]]*$/ } : null;
  }
  const hs = text.match(/(?:^|\s)#([^\s#\[\]]*)$/);
  if (hs) {
    const q = hs[1].toLowerCase();
    const items: PickItem[] = [
      ...tasks.map((t) => ({ label: `#${t.title}`, sub: 'Task', value: `#[${t.title.replace(/[\[\]]/g, '')}](${t.id}) ` })),
      ...projects.map((p) => ({ label: `#${p.name}`, sub: 'Project', value: `#[${p.name.replace(/[\[\]]/g, '')}](${p.id}) ` })),
    ].filter((it) => it.label.toLowerCase().includes(q));
    return items.length ? { kind: '#', items: items.slice(0, 7), re: /(?:^|\s)#[^\s#\[\]]*$/ } : null;
  }
  return null;
}
