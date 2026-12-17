// node --test tests/web/*.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { resultTotals, dailyRates, ringArcs, trendPoints, pathFrom, pct, dayKey } from '../../assets/js/command-logic.js';

const NOW = new Date(2026, 11, 17, 12, 0, 0).getTime(); // local noon, 17.12.2026
const daysAgo = (d) => new Date(NOW - d * 24 * 3600 * 1000).toISOString();
const run = (over = {}) => ({ kind: 'test_run', status: 'done', finished_at: daysAgo(1), summary: {}, ...over });

test('ring totals count finished test runs of the last 30 days only', () => {
  const runs = [
    run({ summary: { passed: 8, failed: 1, flaky: 1, error: 0, blocked: 3, skipped: 2 } }),
    run({ summary: { passed: 2, failed: 0, error: 1 } }),
    run({ kind: 'retest', summary: { passed: 50 } }),
    run({ status: 'cancelled', summary: { passed: 50 } }),
    run({ finished_at: daysAgo(31), summary: { passed: 50 } }),
  ];
  const t = resultTotals(runs, NOW);
  assert.deepEqual(t, { passed: 10, failed: 1, flaky: 1, error: 1, executed: 13, rate: 10 / 13 });
});

test('no runs: rate is null, not 0', () => {
  assert.equal(resultTotals([], NOW).rate, null);
  assert.equal(pct(null), '–');
  assert.equal(pct(0.976), '98%');
});

test('daily rates: one entry per day, gaps stay null', () => {
  const days = dailyRates([
    run({ finished_at: daysAgo(0), summary: { passed: 3, failed: 1 } }),
    run({ finished_at: daysAgo(0), summary: { passed: 1 } }),
    run({ finished_at: daysAgo(2), summary: { failed: 2 } }),
  ], NOW, 7);
  assert.equal(days.length, 7);
  assert.equal(days[6].date, dayKey(NOW));
  assert.equal(days[6].rate, 0.8);
  assert.equal(days[5].rate, null);
  assert.equal(days[4].rate, 0);
});

test('ring arcs add up to the whole circle and skip empty results', () => {
  const arcs = ringArcs({ passed: 6, failed: 2, flaky: 0, error: 2, executed: 10 });
  assert.deepEqual(arcs.map((a) => a.key), ['passed', 'failed', 'error']);
  assert.equal(arcs[1].offset, 0.6);
  assert.equal(+arcs.reduce((s, a) => s + a.length, 0).toFixed(6), 1);
  assert.deepEqual(ringArcs({ executed: 0 }), []);
});

test('trend points: only days that ran, 100% at the top', () => {
  const pts = trendPoints([{ date: 'a', rate: 1 }, { date: 'b', rate: null }, { date: 'c', rate: 0 }], 100, 50, 0);
  assert.deepEqual(pts.map((p) => [p.x, p.y]), [[0, 0], [100, 50]]);
  assert.equal(pathFrom(pts), 'M0 0 L100 50');
  assert.deepEqual(trendPoints([], 100, 50), []);
});
