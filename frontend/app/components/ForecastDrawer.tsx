'use client';
import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { apiFetch, statusLabel } from '../lib/api';
import type { KpiForecastDetail } from '../lib/types';
import StatusChip from './StatusChip';

type Props = {
  assignmentId: string;
  onClose: () => void;
};

export function formatForecastSummary(data: KpiForecastDetail) {
  const unitSuffix = data.unit ? ` ${data.unit}` : '';
  return {
    attainmentText:
      data.projected_attainment !== null && data.projected_attainment !== undefined
        ? `${Number(data.projected_attainment).toFixed(1)}%`
        : 'Pending',
    projectedActualText:
      data.projected_actual !== null && data.projected_actual !== undefined
        ? `${Number(data.projected_actual).toFixed(2)}${unitSuffix}`
        : '—',
    actualText:
      data.actual_to_date !== null && data.actual_to_date !== undefined
        ? `${Number(data.actual_to_date).toFixed(2)}${unitSuffix}`
        : 'None',
    gapText:
      data.gap_to_close !== null && data.gap_to_close !== undefined
        ? `${Number(data.gap_to_close).toFixed(2)}${unitSuffix}`
        : '—',
    runRateText:
      data.run_rate_per_day !== null && data.run_rate_per_day !== undefined
        ? `${Number(data.run_rate_per_day).toFixed(2)}${unitSuffix}/day`
        : '—',
  };
}

export default function ForecastDrawer({ assignmentId, onClose }: Props) {
  const [data, setData] = useState<KpiForecastDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');

  useEffect(() => {
    let active = true;
    setLoading(true);
    setErr('');
    apiFetch<KpiForecastDetail>(`/kpi-assignments/${assignmentId}/forecast?refresh=true`)
      .then((res) => {
        if (active) setData(res);
      })
      .catch((e: any) => {
        if (active) setErr(e.message || 'Unable to load KPI forecast.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [assignmentId]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') onClose();
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const formatted = data ? formatForecastSummary(data) : null;

  return (
    <div className="drawerback" onClick={onClose}>
      <aside
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-label="KPI Health Forecast Details"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="panelhead" style={{ marginBottom: 4 }}>
          <div>
            <span className="projection-banner">{data?.disclaimer || 'Projection, not a rating'}</span>
            <h2 style={{ marginTop: 8 }}>{data ? data.kpi_name : 'KPI Forecast Drill-down'}</h2>
            {data && (
              <p>
                {data.owner_name} · {data.kra_name} · {data.cycle_name}
              </p>
            )}
          </div>
          <button type="button" className="secondary smallbtn" onClick={onClose} aria-label="Close forecast drawer">
            Close
          </button>
        </div>

        {loading ? (
          <div className="empty">
            <b>Calculating forecast...</b>
            <small>Evaluating working days, approved actuals, and phasing curve.</small>
          </div>
        ) : err ? (
          <div className="errorbox" role="alert">
            <span>{err}</span>
          </div>
        ) : data && formatted ? (
          <>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              <StatusChip status={data.status} projectedAttainment={data.projected_attainment} showValue />
              <small style={{ color: 'var(--muted)' }}>
                Confidence: <strong>{statusLabel(data.confidence)}</strong> · Phasing: <strong>{statusLabel(data.phasing_curve)}</strong>
              </small>
            </div>

            <div className="drawer-kpis">
              <div className="drawer-stat">
                <span>Projected attainment</span>
                <b>{formatted.attainmentText}</b>
                {data.raw_projected_attainment !== null &&
                  data.projected_attainment !== null &&
                  data.raw_projected_attainment !== data.projected_attainment && (
                    <small style={{ color: 'var(--muted)' }}>
                      Uncapped {Number(data.raw_projected_attainment).toFixed(1)}%
                    </small>
                  )}
              </div>
              <div className="drawer-stat">
                <span>Gap to close</span>
                <b>{formatted.gapText}</b>
                <small style={{ color: 'var(--muted)' }}>
                  Target: {data.target ?? 'Range / Binary'} {data.unit || ''}
                </small>
              </div>
              <div className="drawer-stat">
                <span>Current run rate</span>
                <b>{formatted.runRateText}</b>
                <small style={{ color: 'var(--muted)' }}>Actual to date: {formatted.actualText}</small>
              </div>
              <div className="drawer-stat">
                <span>Working days left</span>
                <b>{data.working_days_remaining} / {data.working_days_total}</b>
                <small style={{ color: 'var(--muted)' }}>
                  {data.working_days_elapsed} elapsed ({Math.round(data.elapsed_fraction * 100)}%)
                </small>
              </div>
            </div>

            <div className="card-sub" style={{ display: 'grid', gap: 6 }}>
              <strong>Projection Formula & Inputs</strong>
              <div style={{ fontSize: 12, color: 'var(--ink)' }}>
                Projected actual: <strong>{formatted.projectedActualText}</strong>
              </div>
              {data.explanation?.note && (
                <div style={{ fontSize: 12, color: '#395247' }}>{data.explanation.note}</div>
              )}
              {data.explanation?.formula && (
                <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>{data.explanation.formula}</div>
              )}
              {data.explanation?.thresholds && (
                <div style={{ fontSize: 11, color: 'var(--muted)' }}>
                  Guardrails: min elapsed {Math.round((data.explanation.thresholds.min_elapsed_fraction || 0) * 100)}%, min approved points {data.explanation.thresholds.min_data_points ?? 2}
                </div>
              )}
            </div>

            <div className="card-sub" style={{ display: 'grid', gap: 8 }}>
              <div className="panelhead" style={{ marginBottom: 0 }}>
                <strong>Linked Open Tasks ({data.linked_tasks.length})</strong>
                <Link href="/my-tasks" className="more">All tasks →</Link>
              </div>
              {data.linked_tasks.length === 0 ? (
                <small style={{ color: 'var(--muted)' }}>No open tasks linked to this KPI.</small>
              ) : (
                data.linked_tasks.map((t) => (
                  <Link
                    key={t.id}
                    href={`/my-tasks?task=${t.id}`}
                    className="checklist-item"
                    style={{ justifyContent: 'space-between', textDecoration: 'none', color: 'inherit' }}
                  >
                    <span>
                      <strong>{t.title}</strong>
                      <small style={{ display: 'block', color: 'var(--muted)' }}>
                        {statusLabel(t.status)} · Priority {t.priority}
                      </small>
                    </span>
                    {t.is_overdue ? (
                      <span className="pill bad">Overdue</span>
                    ) : t.due_soon ? (
                      <span className="pill warn">Due soon</span>
                    ) : (
                      <span className="pill neutral">Open</span>
                    )}
                  </Link>
                ))
              )}
            </div>
          </>
        ) : null}
      </aside>
    </div>
  );
}
