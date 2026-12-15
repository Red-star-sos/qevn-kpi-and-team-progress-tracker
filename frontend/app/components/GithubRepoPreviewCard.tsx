'use client';
import type { GithubRepoPreviewResponse } from '../lib/types';

interface Props {
  preview: GithubRepoPreviewResponse;
}

export default function GithubRepoPreviewCard({ preview }: Props) {
  const topLangs = Object.entries(preview.languages)
    .sort(([, a], [, b]) => b - a)
    .slice(0, 5);
  const totalBytes = topLangs.reduce((s, [, v]) => s + v, 0) || 1;

  return (
    <div className="github-preview-card" style={{ border: '1px solid var(--line)', borderRadius: 8, padding: '1rem', marginTop: '0.75rem', background: 'var(--surface)' }}>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', flexWrap: 'wrap', marginBottom: '0.5rem' }}>
        <span style={{ fontWeight: 700, fontSize: '0.95rem' }}>{preview.full_name}</span>
        <span
          style={{
            fontSize: '0.7rem', padding: '1px 6px', borderRadius: 10, fontWeight: 600,
            background: preview.visibility === 'private' ? 'var(--warn-soft,#fff3cd)' : 'var(--success-soft,#d4edda)',
            color: preview.visibility === 'private' ? '#856404' : '#155724',
          }}
        >
          {preview.visibility}
        </span>
        {preview.already_linked && (
          <span style={{ fontSize: '0.7rem', padding: '1px 6px', borderRadius: 10, background: 'var(--accent-soft,#e8e8ff)', color: 'var(--accent,#4f46e5)', fontWeight: 600 }}>
            Already linked
          </span>
        )}
      </div>

      {preview.description && (
        <p style={{ fontSize: '0.82rem', color: 'var(--muted)', margin: '0 0 0.5rem' }}>{preview.description}</p>
      )}

      {/* Stats row */}
      <div style={{ display: 'flex', gap: '1rem', fontSize: '0.78rem', color: 'var(--muted)', marginBottom: '0.6rem', flexWrap: 'wrap' }}>
        <span>⭐ {preview.stars.toLocaleString()}</span>
        <span>🍴 {preview.forks.toLocaleString()}</span>
        <span>🐛 {preview.open_issues} issues</span>
        <span>🌿 {preview.default_branch}</span>
        {preview.rate_limit_remaining != null && (
          <span style={{ marginLeft: 'auto' }}>GitHub rate limit: {preview.rate_limit_remaining}</span>
        )}
      </div>

      {/* Languages bar */}
      {topLangs.length > 0 && (
        <div style={{ marginBottom: '0.75rem' }}>
          <div style={{ display: 'flex', height: 6, borderRadius: 4, overflow: 'hidden', marginBottom: 4 }}>
            {topLangs.map(([lang, bytes]) => (
              <div
                key={lang}
                style={{ flex: bytes / totalBytes, background: langColor(lang), minWidth: 2 }}
                title={`${lang}: ${((bytes / totalBytes) * 100).toFixed(1)}%`}
              />
            ))}
          </div>
          <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', fontSize: '0.72rem', color: 'var(--muted)' }}>
            {topLangs.map(([lang, bytes]) => (
              <span key={lang} style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <span style={{ width: 8, height: 8, borderRadius: '50%', background: langColor(lang), display: 'inline-block' }} />
                {lang} {((bytes / totalBytes) * 100).toFixed(0)}%
              </span>
            ))}
          </div>
        </div>
      )}

      {/* Recent commits */}
      {preview.recent_commits.length > 0 && (
        <div style={{ marginBottom: '0.6rem' }}>
          <div style={{ fontSize: '0.75rem', fontWeight: 600, color: 'var(--muted)', marginBottom: 4 }}>Recent commits</div>
          {preview.recent_commits.slice(0, 4).map((c) => (
            <div key={c.sha} style={{ fontSize: '0.78rem', padding: '2px 0', borderBottom: '1px solid var(--line-faint,rgba(0,0,0,0.06))' }}>
              <code style={{ fontSize: '0.68rem', color: 'var(--muted)', marginRight: 6 }}>{c.sha.slice(0, 7)}</code>
              <span>{c.message.split('\n')[0].slice(0, 72)}</span>
              <span style={{ float: 'right', color: 'var(--muted)', fontSize: '0.7rem' }}>{c.author}</span>
            </div>
          ))}
        </div>
      )}

      {/* Recent PRs */}
      {preview.recent_prs.length > 0 && (
        <div>
          <div style={{ fontSize: '0.75rem', fontWeight: 600, color: 'var(--muted)', marginBottom: 4 }}>Recent pull requests</div>
          {preview.recent_prs.slice(0, 4).map((pr) => (
            <div key={pr.number} style={{ fontSize: '0.78rem', display: 'flex', gap: 6, alignItems: 'center', padding: '2px 0', borderBottom: '1px solid var(--line-faint,rgba(0,0,0,0.06))' }}>
              <span
                style={{
                  fontSize: '0.65rem', padding: '0 5px', borderRadius: 8,
                  background: pr.state === 'open' ? '#d4edda' : pr.state === 'merged' ? '#e1d7f7' : '#f8d7da',
                  color: pr.state === 'open' ? '#155724' : pr.state === 'merged' ? '#5a3e8b' : '#721c24',
                }}
              >
                {pr.state}
              </span>
              <span>#{pr.number} {pr.title.slice(0, 60)}</span>
              {pr.merged_at && <span style={{ fontSize: '0.68rem', color: 'var(--muted)', marginLeft: 'auto' }}>{pr.merged_at.slice(0, 10)}</span>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function langColor(lang: string): string {
  const palette: Record<string, string> = {
    TypeScript: '#3178c6', JavaScript: '#f7df1e', Python: '#3572a5', Go: '#00add8',
    Rust: '#dea584', Java: '#b07219', 'C++': '#f34b7d', CSS: '#563d7c',
    HTML: '#e34c26', Shell: '#89e051', Ruby: '#701516', Swift: '#fa7343',
    Kotlin: '#a97bff', Dart: '#00b4ab', PHP: '#4f5d95', Dockerfile: '#384d54',
  };
  return palette[lang] || '#8b8b8b';
}
