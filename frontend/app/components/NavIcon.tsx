import React from 'react';

const ICON_MAP: Record<string, string> = {
  'my-dashboard': 'dashboard',
  'my-tasks': 'check_circle',
  'my-goals': 'track_changes',
  'my-attendance': 'schedule',
  'my-reports': 'bar_chart',
  'team-collab': 'forum',
  'team-workspace': 'groups',
  'review-inbox': 'rate_review',
  'people-organization': 'badge',
  'role-library': 'library_books',
  'performance-cycles': 'event_repeat',
  'attendance-administration': 'edit_calendar',
  'reports-audit': 'summarize',
  'plan-billing': 'credit_card',
};

export function NavIcon({ slug }: { slug: string }) {
  return (
    <span className="material-symbols-outlined" style={{ fontSize: 20 }} aria-hidden="true">
      {ICON_MAP[slug] || 'article'}
    </span>
  );
}
