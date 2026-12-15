import React from 'react';
import type { ForecastStatus } from '../lib/types';

export type StatusMeta = {
  label: string;
  className: string;
  symbol: 'check' | 'alert' | 'octagon' | 'help';
  description: string;
};

const STATUS_META: Record<ForecastStatus, StatusMeta> = {
  on_track: {
    label: 'On track',
    className: 'on_track',
    symbol: 'check',
    description: 'Projected attainment meets the cycle green threshold.',
  },
  at_risk: {
    label: 'At risk',
    className: 'at_risk',
    symbol: 'alert',
    description: 'Projected attainment is between amber and green thresholds.',
  },
  off_track: {
    label: 'Off track',
    className: 'off_track',
    symbol: 'octagon',
    description: 'Projected attainment is below the amber threshold.',
  },
  not_enough_data: {
    label: 'Not enough data',
    className: 'not_enough_data',
    symbol: 'help',
    description: 'More cycle time or approved data points are needed before projecting.',
  },
};

export function getStatusMeta(status?: string | null): StatusMeta {
  if (status && status in STATUS_META) {
    return STATUS_META[status as ForecastStatus];
  }
  return STATUS_META.not_enough_data;
}

function StatusIcon({ symbol }: { symbol: StatusMeta['symbol'] }) {
  if (symbol === 'check') {
    return (
      <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <circle cx="8" cy="8" r="6.5" stroke="currentColor" strokeWidth="1.5" />
        <path d="M5.2 8.2L7.1 10.1L11 6.2" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    );
  }
  if (symbol === 'alert') {
    return (
      <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <path d="M8 2.2L14 13H2L8 2.2Z" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
        <path d="M8 6.2V9.4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        <circle cx="8" cy="11.3" r="0.8" fill="currentColor" />
      </svg>
    );
  }
  if (symbol === 'octagon') {
    return (
      <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <circle cx="8" cy="8" r="6.5" stroke="currentColor" strokeWidth="1.5" />
        <path d="M5.8 5.8L10.2 10.2M10.2 5.8L5.8 10.2" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      </svg>
    );
  }
  return (
    <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <circle cx="8" cy="8" r="6.5" stroke="currentColor" strokeWidth="1.5" strokeDasharray="2.5 2" />
      <path d="M5.6 8H10.4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

type StatusChipProps = {
  status?: string | null;
  projectedAttainment?: number | null;
  showValue?: boolean;
};

export default function StatusChip({ status, projectedAttainment, showValue = false }: StatusChipProps) {
  const meta = getStatusMeta(status);
  const pct =
    showValue && projectedAttainment !== null && projectedAttainment !== undefined
      ? ` · ${Number(projectedAttainment).toFixed(0)}%`
      : '';
  return (
    <span
      className={`status-chip ${meta.className}`}
      title={`${meta.label}${pct} — Projection, not a rating`}
      aria-label={`KPI health status: ${meta.label}${pct}. Projection, not a rating.`}
    >
      <StatusIcon symbol={meta.symbol} />
      <span>{meta.label}{pct}</span>
    </span>
  );
}
