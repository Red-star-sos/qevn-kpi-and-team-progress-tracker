import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import ts from 'typescript';

const require = createRequire(import.meta.url);

function loadTsxModule(relPath, stubs = {}) {
  const fullPath = path.resolve(process.cwd(), relPath);
  const src = fs.readFileSync(fullPath, 'utf8');
  const compiled = ts.transpileModule(src, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2020,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
  });
  const mod = { exports: {} };
  const customRequire = (specifier) => {
    if (specifier in stubs) return stubs[specifier];
    if (specifier === 'react' || specifier === 'react/jsx-runtime') return require(specifier);
    if (specifier.startsWith('.')) {
      const target = path.resolve(path.dirname(fullPath), specifier);
      if (target.endsWith('StatusChip') || fs.existsSync(`${target}.tsx`)) {
        const tsxFile = fs.existsSync(`${target}.tsx`) ? `${target}.tsx` : `${target}.ts`;
        return loadTsxModule(path.relative(process.cwd(), tsxFile), stubs);
      }
    }
    return require(specifier);
  };
  const fn = new Function('require', 'module', 'exports', compiled.outputText);
  fn(customRequire, mod, mod.exports);
  return mod.exports;
}

const { default: StatusChip, getStatusMeta } = loadTsxModule('app/components/StatusChip.tsx');

const apiStub = {
  apiFetch: async () => {
    throw new Error('stub');
  },
  statusLabel: (s) => (s || '').replaceAll('_', ' '),
};
const linkStub = {
  __esModule: true,
  default: ({ href, children, ...rest }) => React.createElement('a', { href, ...rest }, children),
};
const { default: ForecastDrawer, formatForecastSummary } = loadTsxModule('app/components/ForecastDrawer.tsx', {
  '../lib/api': apiStub,
  'next/link': linkStub,
});

test('StatusChip renders icon, text label, and Projection disclaimer for every state', () => {
  const expected = [
    ['on_track', 'On track', '98%'],
    ['at_risk', 'At risk', '80%'],
    ['off_track', 'Off track', '60%'],
    ['not_enough_data', 'Not enough data', null],
  ];

  for (const [status, label, pctLabel] of expected) {
    const pctNum = pctLabel ? Number.parseInt(pctLabel, 10) : null;
    const html = renderToStaticMarkup(
      React.createElement(StatusChip, { status, projectedAttainment: pctNum, showValue: pctNum !== null })
    );
    assert.ok(html.includes('<svg'), `${status} must include an accessible icon SVG`);
    assert.ok(html.includes(label), `${status} must render text label "${label}"`);
    assert.ok(html.includes('Projection, not a rating'), `${status} must include disclaimer`);
    assert.ok(html.includes(`status-chip ${status}`), `${status} must include class`);
    if (pctLabel) {
      assert.ok(html.includes(pctLabel), `${status} must display projected attainment when requested`);
    }
    assert.equal(getStatusMeta(status).label, label);
  }
});

test('ForecastDrawer renders dialog accessibility chrome and formats projection summary', () => {
  const drawerHtml = renderToStaticMarkup(
    React.createElement(ForecastDrawer, { assignmentId: 'test-assignment-1', onClose: () => {} })
  );
  assert.ok(drawerHtml.includes('role="dialog"'));
  assert.ok(drawerHtml.includes('aria-modal="true"'));
  assert.ok(drawerHtml.includes('Projection, not a rating'));
  assert.ok(drawerHtml.includes('Close forecast drawer'));

  const summary = formatForecastSummary({
    disclaimer: 'Projection, not a rating',
    kpi_assignment_id: 'a1',
    cycle_id: 'c1',
    user_id: 'u1',
    kpi_id: 'k1',
    kpi_name: 'Deployments',
    kra_id: 'kr1',
    kra_name: 'Delivery',
    unit: 'deploys',
    direction: 'higher_is_better',
    aggregation: 'sum',
    target: 100,
    phasing_curve: 'linear',
    status: 'at_risk',
    confidence: 'high',
    actual_to_date: 40,
    projected_actual: 80,
    raw_projected_attainment: 80,
    projected_attainment: 80,
    gap_to_close: 60,
    run_rate_per_day: 8,
    elapsed_fraction: 0.5,
    working_days_elapsed: 5,
    working_days_total: 10,
    working_days_remaining: 5,
    computed_at: '2026-10-09T12:00:00Z',
    calc_version: 'forecast/1.0',
    explanation: { formula: 'linear sum' },
    linked_tasks: [],
  });

  assert.equal(summary.attainmentText, '80.0%');
  assert.equal(summary.projectedActualText, '80.00 deploys');
  assert.equal(summary.gapText, '60.00 deploys');
  assert.equal(summary.runRateText, '8.00 deploys/day');
});
