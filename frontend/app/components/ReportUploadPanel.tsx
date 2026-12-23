'use client';
import { useCallback, useEffect, useRef, useState } from 'react';
import { apiFetch, fmtDateTime, getDeviceId, initials } from '../lib/api';
import type { MeResponse } from '../lib/types';
import { BarChart, DonutChart, LineChart } from './ReportCharts';

const MAX = 25 * 1024 * 1024;
const TYPES = ['number', 'currency', 'percentage', 'date', 'boolean', 'category', 'text'];

async function postForm(path: string, form: FormData) {
  const res = await fetch(`/api/backend${path}`, { method: 'POST', body: form, headers: { 'X-Device-Id': getDeviceId(), 'Idempotency-Key': crypto.randomUUID() }, cache: 'no-store' });
  const j = await res.json().catch(() => null);
  if (!res.ok) throw new Error(typeof j?.detail === 'string' ? j.detail : j?.detail?.message || `Upload failed (${res.status})`);
  return j;
}

function Who({ name, avatar }: { name?: string; avatar?: string | null }) {
  return <span style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}><span className="avatar" style={{ width: 24, height: 24, overflow: 'hidden' }}>{avatar ? <img src={avatar} alt="" className="avatar-img" /> : initials(name || '?')}</span>{name || '—'}</span>;
}

export default function ReportUploadPanel({ me, canCreate, canExport }: { me: MeResponse | null; canCreate: boolean; canExport: boolean }) {
  const [history, setHistory] = useState<any[]>([]);
  const [preview, setPreview] = useState<any>(null);
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  const [skipDup, setSkipDup] = useState(true);
  const [dash, setDash] = useState<any>(null);
  const [dashId, setDashId] = useState<string | null>(null);
  const [f, setF] = useState({ date_from: '', date_to: '', category_col: '', category_val: '', search: '' });
  const [page, setPage] = useState(1);
  const [busy, setBusy] = useState(false);
  const [drag, setDrag] = useState(false);
  const [err, setErr] = useState('');
  const [progress, setProgress] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const tz = me?.user?.timezone;

  const loadHistory = useCallback(() => apiFetch<any>('/reports/uploads?limit=50').then((r) => setHistory(r.items || [])).catch(() => {}), []);
  useEffect(() => { loadHistory(); }, [loadHistory]);
  useEffect(() => {
    const h = () => loadHistory();
    window.addEventListener('qevn:realtime', h);
    return () => window.removeEventListener('qevn:realtime', h);
  }, [loadHistory]);

  const loadDash = useCallback(async (id: string, filters = f, pg = 1) => {
    setErr('');
    try {
      const q = new URLSearchParams({ page: String(pg), limit: '25' });
      Object.entries(filters).forEach(([k, v]) => { if (v) q.set(k, v as string); });
      setDash(await apiFetch(`/reports/uploads/${id}/dashboard?${q}`));
      setDashId(id); setPage(pg);
    } catch (e: any) { setErr(e.message); }
  }, [f]);

  async function pick(file: File | undefined) {
    if (!file) return;
    setErr(''); setPreview(null); setDash(null);
    const ext = file.name.toLowerCase().split('.').pop();
    if (ext !== 'csv' && ext !== 'pdf') { setErr('Only .csv and .pdf files are supported.'); return; }
    if (file.size > MAX) { setErr('File exceeds the 25 MB limit.'); return; }
    setBusy(true); setProgress(`Uploading and analysing ${file.name}…`);
    try {
      const fd = new FormData(); fd.append('file', file);
      const r = await postForm('/reports/uploads/preview', fd);
      setPreview(r); setOverrides({}); setSkipDup(true);
      loadHistory();
    } catch (e: any) { setErr(e.message); }
    finally { setBusy(false); setProgress(''); }
  }

  async function confirm() {
    if (!preview) return;
    setBusy(true); setErr('');
    try {
      await apiFetch(`/reports/uploads/${preview.id}/confirm`, { method: 'POST', body: { skip_duplicates: skipDup, column_overrides: overrides } });
      const id = preview.id;
      setPreview(null);
      const cleared = { date_from: '', date_to: '', category_col: '', category_val: '', search: '' };
      setF(cleared);
      await loadDash(id, cleared, 1);
      loadHistory();
    } catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  }

  async function exportFiltered(format: 'csv' | 'pdf') {
    if (!dashId) return;
    setErr('');
    try {
      const res = await fetch(`/api/backend/reports/uploads/${dashId}/export`, { method: 'POST', cache: 'no-store',
        headers: { 'Content-Type': 'application/json', 'X-Device-Id': getDeviceId(), 'Idempotency-Key': crypto.randomUUID() }, body: JSON.stringify({ format, ...f }) });
      if (!res.ok) { const j = await res.json().catch(() => null); throw new Error(typeof j?.detail === 'string' ? j.detail : `Export failed (${res.status})`); }
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement('a'); a.href = url; a.download = `${dash?.upload?.filename?.replace(/\.[^.]+$/, '') || 'report'}-filtered.${format}`; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    } catch (e: any) { setErr(e.message); }
  }

  const a = dash?.analytics;
  const cat = a?.categories?.[0];
  const series = a?.series?.[0];
  const numeric = a?.numeric?.[0];

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      {err && <div className="errorbox" role="alert"><span>{err}</span><button onClick={() => setErr('')}>×</button></div>}

      {canCreate && (
        <section className="panel">
          <div className="panelhead"><div><h2>Upload &amp; Analyze (CSV / PDF)</h2><p>Up to 25 MB. You'll preview the parsed data before anything is imported.</p></div></div>
          <div
            onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
            onDrop={(e) => { e.preventDefault(); setDrag(false); pick(e.dataTransfer.files?.[0]); }}
            onClick={() => input.current?.click()} role="button" tabIndex={0} onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && input.current?.click()}
            style={{ border: `2px dashed ${drag ? 'var(--green)' : 'var(--line)'}`, borderRadius: 14, padding: 28, textAlign: 'center', cursor: 'pointer', background: drag ? 'rgba(29,122,77,.06)' : 'var(--card-bg)' }}>
            <b>{busy ? progress || 'Working…' : 'Drop a .csv or .pdf here, or click to browse'}</b>
            <div><small className="muted">Duplicate rows and malformed lines are detected automatically.</small></div>
            <input ref={input} type="file" accept=".csv,.pdf,text/csv,application/pdf" hidden onChange={(e) => { pick(e.target.files?.[0]); e.target.value = ''; }} />
          </div>
        </section>
      )}

      {preview && (
        <section className="panel">
          <div className="panelhead"><div><h2>Import preview — {preview.filename}</h2>
            <p>{preview.row_count} row(s) · {preview.duplicate_rows} duplicate(s) · {preview.error_count} validation issue(s){preview.file_type === 'pdf' ? ` · ${preview.page_count} page(s)` : ''}</p></div></div>
          {preview.status === 'needs_ocr' ? (
            <div className="warnbox"><strong>No readable text found.</strong> {preview.message} No data was imported.</div>
          ) : (
            <>
              {preview.columns.length > 0 && (
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
                  {preview.columns.map((c: any) => (
                    <label key={c.name} style={{ display: 'grid', gap: 2, fontSize: 12 }}>
                      <span><b>{c.name}</b></span>
                      <select value={overrides[c.name] || c.type} onChange={(e) => setOverrides({ ...overrides, [c.name]: e.target.value })} aria-label={`Type of ${c.name}`}>
                        {TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
                      </select>
                    </label>))}
                </div>)}
              {preview.validation_errors?.length > 0 && (
                <details className="warnbox" style={{ marginBottom: 10 }} open><summary><b>{preview.error_count} issue(s) found</b></summary>
                  <ul style={{ margin: '6px 0 0 18px', maxHeight: 120, overflow: 'auto' }}>{preview.validation_errors.slice(0, 20).map((e: any, i: number) => <li key={i}>Row {e.row}: {e.error}</li>)}</ul></details>)}
              {preview.file_type === 'pdf' && preview.page_text?.length > 0 && (
                <details style={{ marginBottom: 10 }}><summary><b>Extracted text (first pages)</b></summary>
                  <pre style={{ whiteSpace: 'pre-wrap', maxHeight: 220, overflow: 'auto', fontSize: 12 }}>{preview.page_text.join('\n\n— page break —\n\n')}</pre></details>)}
              {preview.preview_rows.length > 0 ? (
                <div className="tablewrap"><table>
                  <thead><tr><th>#</th>{preview.columns.map((c: any) => <th key={c.name}>{c.name}</th>)}</tr></thead>
                  <tbody>{preview.preview_rows.map((r: any, i: number) => (
                    <tr key={i} style={preview.duplicate_flags[i] ? { background: 'rgba(217,164,65,.15)' } : undefined}>
                      <td>{i + 1}{preview.duplicate_flags[i] && <span className="pill warn" style={{ marginLeft: 4 }}>dup</span>}</td>
                      {preview.columns.map((c: any) => <td key={c.name}>{r[c.name]}</td>)}
                    </tr>))}</tbody></table></div>
              ) : <div className="empty"><b>No tabular data could be extracted from this PDF.</b><div><small className="muted">Only its text is available; nothing will be charted.</small></div></div>}
              <div className="btn-row" style={{ marginTop: 12, alignItems: 'center' }}>
                {preview.duplicate_rows > 0 && <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}><input type="checkbox" checked={skipDup} onChange={(e) => setSkipDup(e.target.checked)} /> Skip duplicate rows ({preview.duplicate_rows})</label>}
                <button className="primary" disabled={busy || preview.row_count === 0} onClick={confirm}>{busy ? 'Building…' : 'Confirm & Build Dashboard'}</button>
                <button className="secondary" disabled={busy} onClick={() => setPreview(null)}>Cancel</button>
              </div>
            </>)}
        </section>
      )}

      {dash && (
        <section className="panel">
          <div className="panelhead">
            <div><h2>{dash.upload.filename}</h2>
              <p>Uploaded by <Who name={dash.upload.uploaded_by_name} avatar={dash.upload.uploaded_by_avatar} /> · {fmtDateTime(dash.upload.confirmed_at || dash.upload.created_at, tz)}</p></div>
            {canExport && <div className="btn-row"><button className="secondary smallbtn" onClick={() => exportFiltered('csv')}>Export Filtered CSV</button><button className="secondary smallbtn" onClick={() => exportFiltered('pdf')}>Export Filtered PDF</button></div>}
          </div>
          <form className="toolbar" onSubmit={(e) => { e.preventDefault(); loadDash(dashId!, f, 1); }}>
            {dash.date_range.column && <><label>From <input type="date" value={f.date_from} min={dash.date_range.min || undefined} max={dash.date_range.max || undefined} onChange={(e) => setF({ ...f, date_from: e.target.value })} /></label>
              <label>To <input type="date" value={f.date_to} min={dash.date_range.min || undefined} max={dash.date_range.max || undefined} onChange={(e) => setF({ ...f, date_to: e.target.value })} /></label></>}
            {dash.category_options.length > 0 && <>
              <select value={f.category_col} onChange={(e) => setF({ ...f, category_col: e.target.value, category_val: '' })} aria-label="Category column"><option value="">Category…</option>{dash.category_options.map((c: any) => <option key={c.column} value={c.column}>{c.column}</option>)}</select>
              {f.category_col && <select value={f.category_val} onChange={(e) => setF({ ...f, category_val: e.target.value })} aria-label="Category value"><option value="">All</option>{(dash.category_options.find((c: any) => c.column === f.category_col)?.values || []).map((v: string) => <option key={v} value={v}>{v}</option>)}</select>}</>}
            <input placeholder="Search rows…" value={f.search} onChange={(e) => setF({ ...f, search: e.target.value })} />
            <button className="primary smallbtn">Apply</button>
            <button type="button" className="secondary smallbtn" onClick={() => { const z = { date_from: '', date_to: '', category_col: '', category_val: '', search: '' }; setF(z); loadDash(dashId!, z, 1); }}>Reset</button>
          </form>

          <div className="stats">
            <article className="stat"><span>Rows (filtered)</span><b>{dash.filtered_rows}</b><small>of {dash.total_rows} imported</small></article>
            <article className="stat"><span>Duplicates excluded</span><b>{a.duplicate_rows}</b><small>{a.error_count} validation issue(s)</small></article>
            {a.numeric.slice(0, 2).map((n: any) => <article key={n.column} className="stat"><span>{n.column} (total)</span><b>{n.sum}</b><small>avg {n.avg} · median {n.median} · max {n.max}</small></article>)}
          </div>

          <div className="grid-2" style={{ marginTop: 12 }}>
            <div className="card-sub">{cat ? <BarChart title={`${numeric && cat.sum_column ? cat.sum_column : 'Rows'} by ${cat.column}`} data={cat.items.map((i: any) => ({ label: i.label, value: cat.sum_column ? (i.sum ?? 0) : i.count, sub: `${i.count} rows` }))} /> : numeric ? <BarChart title="Column totals" data={a.numeric.map((n: any) => ({ label: n.column, value: n.sum }))} /> : <div className="empty"><b>No category or numeric columns to chart.</b></div>}</div>
            <div className="card-sub">{cat ? <DonutChart title={`${cat.column} share`} data={cat.items.map((i: any) => ({ label: i.label, value: i.count }))} /> : <div className="empty"><b>No category column detected.</b></div>}</div>
          </div>
          <div className="card-sub" style={{ marginTop: 12 }}>{series ? <LineChart title={`${series.value_column || 'Rows'} per ${series.bucket} (${series.column})`} points={series.points.map((p: any) => ({ x: p.x, y: series.value_column ? p.sum ?? 0 : p.count }))} /> : <div className="empty"><b>No date column detected, so no trend is shown.</b></div>}</div>

          <div className="card-sub" style={{ marginTop: 12 }}><h3 style={{ margin: '0 0 6px' }}>Important findings</h3><ul style={{ margin: '0 0 0 18px' }}>{a.findings.map((t: string, i: number) => <li key={i}>{t}</li>)}</ul></div>

          <div className="tablewrap" style={{ marginTop: 12 }}><table>
            <thead><tr>{dash.columns.map((c: any) => <th key={c.name}>{c.name}</th>)}</tr></thead>
            <tbody>{dash.rows.length === 0 ? <tr><td colSpan={dash.columns.length || 1}><div className="empty"><b>No rows match these filters.</b></div></td></tr> : dash.rows.map((r: any, i: number) => <tr key={i}>{dash.columns.map((c: any) => <td key={c.name}>{r[c.name]}</td>)}</tr>)}</tbody></table></div>
          <div className="btn-row" style={{ marginTop: 10, alignItems: 'center' }}>
            <button className="secondary smallbtn" disabled={page <= 1} onClick={() => loadDash(dashId!, f, page - 1)}>Previous</button>
            <small className="muted">Page {page} of {Math.max(1, Math.ceil(dash.filtered_rows / dash.limit))}</small>
            <button className="secondary smallbtn" disabled={page * dash.limit >= dash.filtered_rows} onClick={() => loadDash(dashId!, f, page + 1)}>Next</button>
          </div>
        </section>
      )}

      <section className="panel">
        <div className="panelhead"><div><h2>Upload history</h2></div></div>
        {history.length === 0 ? <div className="empty"><b>No uploads yet.</b></div> : (
          <div className="tablewrap"><table>
            <thead><tr><th>Uploaded by</th><th>File</th><th>Type</th><th>Rows</th><th>Duplicates</th><th>Status</th><th>When</th></tr></thead>
            <tbody>{history.map((h) => (
              <tr key={h.id} className={h.status === 'completed' ? 'clickrow' : undefined} onClick={() => h.status === 'completed' && (setPreview(null), loadDash(h.id, { date_from: '', date_to: '', category_col: '', category_val: '', search: '' }, 1), setF({ date_from: '', date_to: '', category_col: '', category_val: '', search: '' }))}>
                <td><Who name={h.uploaded_by_name} avatar={h.uploaded_by_avatar} /></td><td>{h.filename}</td><td>{h.file_type.toUpperCase()}</td><td>{h.row_count}</td><td>{h.duplicate_rows}</td>
                <td><span className={`pill ${h.status === 'failed' ? 'bad' : h.status === 'completed' ? '' : 'warn'}`}>{h.status === 'failed' && h.error_message ? 'needs OCR' : h.status}</span></td>
                <td>{fmtDateTime(h.created_at, tz)}</td></tr>))}</tbody></table></div>)}
      </section>
    </div>
  );
}
