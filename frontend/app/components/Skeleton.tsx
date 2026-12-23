/** Page-level loading placeholder using the shared shimmer styles. */
export default function Skeleton({ rows = 4, label = 'Loading' }: { rows?: number; label?: string }) {
  return (
    <div role="status" aria-live="polite" aria-label={label} style={{ display: 'grid', gap: 12 }}>
      <div className="skel-card" style={{ height: 44, maxWidth: 360 }} />
      {Array.from({ length: rows }).map((_, i) => <div key={i} className="skel-card" style={{ height: 56 }} />)}
      <span className="sr-only" style={{ position: 'absolute', left: -9999 }}>{label}…</span>
    </div>
  );
}
