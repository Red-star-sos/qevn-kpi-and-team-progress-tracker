'use client';
import { useState } from 'react';

const PALETTE = ['#1d7a4d', '#3b82a0', '#d9a441', '#c0504d', '#7b6bb3', '#5b9b8f', '#9aa5b1', '#b5651d'];
const compact = (n: number) => (Math.abs(n) >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : Math.abs(n) >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : String(Math.round(n * 100) / 100));

export type BarDatum = { label: string; value: number; sub?: string };

/** Horizontal bar chart (labels stay readable for long category names). */
export function BarChart({ data, title, unit = '' }: { data: BarDatum[]; title?: string; unit?: string }) {
  const rows = data.slice(0, 10);
  const max = Math.max(1, ...rows.map((d) => d.value));
  const rowH = 26;
  const W = 520;
  const labelW = 150;
  const H = rows.length * rowH + 8;
  if (!rows.length) return <div className="empty"><b>No data to chart.</b></div>;
  return (
    <figure style={{ margin: 0 }}>
      {title && <figcaption style={{ fontWeight: 600, marginBottom: 6 }}>{title}</figcaption>}
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', height: 'auto' }} role="img" aria-label={title || 'Bar chart'}>
        {rows.map((d, i) => {
          const w = Math.max(2, ((W - labelW - 70) * Math.max(0, d.value)) / max);
          const y = i * rowH + 4;
          return (
            <g key={d.label + i}>
              <text x={labelW - 8} y={y + 15} textAnchor="end" fontSize="11" fill="var(--ink)">{d.label.length > 22 ? d.label.slice(0, 21) + '…' : d.label}</text>
              <rect x={labelW} y={y} width={w} height={18} rx={4} fill={PALETTE[i % PALETTE.length]}><title>{`${d.label}: ${d.value}${unit}${d.sub ? ` (${d.sub})` : ''}`}</title></rect>
              <text x={labelW + w + 6} y={y + 14} fontSize="11" fill="var(--muted)">{compact(d.value)}{unit}</text>
            </g>
          );
        })}
      </svg>
    </figure>
  );
}

/** Time-series line/area chart with hover read-out. */
export function LineChart({ points, title }: { points: { x: string; y: number }[]; title?: string }) {
  const [hover, setHover] = useState<number | null>(null);
  if (points.length < 1) return <div className="empty"><b>No dated data to chart.</b></div>;
  const W = 520, H = 190, L = 44, R = 12, T = 12, B = 26;
  const ys = points.map((p) => p.y);
  const max = Math.max(1, ...ys), min = Math.min(0, ...ys);
  const span = max - min || 1;
  const X = (i: number) => L + (points.length === 1 ? (W - L - R) / 2 : (i / (points.length - 1)) * (W - L - R));
  const Y = (v: number) => T + (1 - (v - min) / span) * (H - T - B);
  const line = points.map((p, i) => `${i ? 'L' : 'M'}${X(i).toFixed(1)} ${Y(p.y).toFixed(1)}`).join(' ');
  const area = `${line} L${X(points.length - 1).toFixed(1)} ${Y(min).toFixed(1)} L${X(0).toFixed(1)} ${Y(min).toFixed(1)} Z`;
  const ticks = [0, 0.5, 1].map((t) => min + span * t);
  const step = Math.max(1, Math.ceil(points.length / 6));
  return (
    <figure style={{ margin: 0 }}>
      {title && <figcaption style={{ fontWeight: 600, marginBottom: 6 }}>{title}</figcaption>}
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', height: 'auto' }} role="img" aria-label={title || 'Trend chart'} onMouseLeave={() => setHover(null)}>
        {ticks.map((t, i) => (<g key={i}><line x1={L} x2={W - R} y1={Y(t)} y2={Y(t)} stroke="var(--line)" strokeDasharray="3 3" /><text x={L - 6} y={Y(t) + 4} textAnchor="end" fontSize="10" fill="var(--muted)">{compact(t)}</text></g>))}
        <path d={area} fill="#1d7a4d" opacity="0.12" />
        <path d={line} fill="none" stroke="#1d7a4d" strokeWidth="2.2" strokeLinejoin="round" />
        {points.map((p, i) => (
          <g key={p.x}>
            <circle cx={X(i)} cy={Y(p.y)} r={hover === i ? 5 : 3} fill="#1d7a4d" />
            <rect x={X(i) - 10} y={T} width={20} height={H - T - B} fill="transparent" onMouseEnter={() => setHover(i)} />
            {i % step === 0 && <text x={X(i)} y={H - 8} textAnchor="middle" fontSize="10" fill="var(--muted)">{p.x.length > 7 ? p.x.slice(5) : p.x}</text>}
          </g>))}
        {hover !== null && (<g><rect x={Math.min(W - 130, Math.max(L, X(hover) - 55))} y={4} width={110} height={30} rx={6} fill="var(--ink)" /><text x={Math.min(W - 130, Math.max(L, X(hover) - 55)) + 55} y={16} textAnchor="middle" fontSize="10" fill="#fff">{points[hover].x}</text><text x={Math.min(W - 130, Math.max(L, X(hover) - 55)) + 55} y={28} textAnchor="middle" fontSize="11" fontWeight="700" fill="#fff">{compact(points[hover].y)}</text></g>)}
      </svg>
    </figure>
  );
}

/** Category breakdown donut with legend. */
export function DonutChart({ data, title }: { data: { label: string; value: number }[]; title?: string }) {
  const rows = data.filter((d) => d.value > 0).slice(0, 8);
  const total = rows.reduce((a, d) => a + d.value, 0);
  if (!total) return <div className="empty"><b>No data to chart.</b></div>;
  const R = 52, C = 2 * Math.PI * R;
  let off = 0;
  return (
    <figure style={{ margin: 0 }}>
      {title && <figcaption style={{ fontWeight: 600, marginBottom: 6 }}>{title}</figcaption>}
      <div style={{ display: 'flex', gap: 14, alignItems: 'center', flexWrap: 'wrap' }}>
        <svg viewBox="0 0 140 140" style={{ width: 140, height: 140 }} role="img" aria-label={title || 'Breakdown'}>
          <g transform="rotate(-90 70 70)">
            {rows.map((d, i) => { const len = (d.value / total) * C; const el = <circle key={d.label} cx="70" cy="70" r={R} fill="none" stroke={PALETTE[i % PALETTE.length]} strokeWidth="22" strokeDasharray={`${len} ${C - len}`} strokeDashoffset={-off}><title>{`${d.label}: ${d.value}`}</title></circle>; off += len; return el; })}
          </g>
          <text x="70" y="68" textAnchor="middle" fontSize="18" fontWeight="700" fill="var(--ink)">{compact(total)}</text>
          <text x="70" y="84" textAnchor="middle" fontSize="10" fill="var(--muted)">total</text>
        </svg>
        <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: 4, fontSize: 12 }}>
          {rows.map((d, i) => (<li key={d.label} style={{ display: 'flex', gap: 6, alignItems: 'center' }}><i style={{ width: 10, height: 10, borderRadius: 3, background: PALETTE[i % PALETTE.length], display: 'inline-block' }} />{d.label.length > 24 ? d.label.slice(0, 23) + '…' : d.label}<b style={{ marginLeft: 'auto' }}>{Math.round((d.value / total) * 100)}%</b></li>))}
        </ul>
      </div>
    </figure>
  );
}
