// Dashboard "Command Center" strip (operator request 17.12.2026): the 30-day results ring from
// DESIGN.md and a pass-rate trend, both from real runs. Pure rules, tested in tests/web/command.test.js.
//
// Counted: finished test runs (kind test_run, status done) in the window. Retests only re-check
// findings, so they are left out. Blocked and skipped cases did not run, so they are not counted.

export const RESULT_KEYS = ['passed', 'failed', 'flaky', 'error'];
const DAY = 24 * 3600 * 1000;

const whenOf = (r) => Date.parse(r.finished_at || r.created_at || '');
const counts = (r) => Object.fromEntries(RESULT_KEYS.map((k) => [k, Math.max(0, Number(r.summary?.[k]) || 0)]));

function inWindow(runs, now, days) {
  const since = now - days * DAY;
  return (runs || []).filter((r) => r.kind === 'test_run' && r.status === 'done' && whenOf(r) >= since && whenOf(r) <= now);
}

// Totals for the ring. rate = passed / executed (0..1), null when nothing ran.
export function resultTotals(runs, now = Date.now(), days = 30) {
  const t = { passed: 0, failed: 0, flaky: 0, error: 0 };
  for (const r of inWindow(runs, now, days)) {
    const c = counts(r);
    for (const k of RESULT_KEYS) t[k] += c[k];
  }
  const executed = RESULT_KEYS.reduce((a, k) => a + t[k], 0);
  return { ...t, executed, rate: executed ? t.passed / executed : null };
}

// Local calendar day as YYYY-MM-DD (the operator reads the chart in their own time zone).
export function dayKey(ms) {
  const d = new Date(ms);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

// One entry per day, oldest first. A day without runs has rate null: it is a gap, never 0%.
export function dailyRates(runs, now = Date.now(), days = 30) {
  const byDay = new Map();
  for (let i = days - 1; i >= 0; i -= 1) byDay.set(dayKey(now - i * DAY), { passed: 0, executed: 0 });
  for (const r of inWindow(runs, now, days)) {
    const slot = byDay.get(dayKey(whenOf(r)));
    if (!slot) continue;
    const c = counts(r);
    slot.passed += c.passed;
    slot.executed += RESULT_KEYS.reduce((a, k) => a + c[k], 0);
  }
  return [...byDay.entries()].map(([date, s]) => ({ date, executed: s.executed, rate: s.executed ? s.passed / s.executed : null }));
}

// Ring arcs: each result's share of the circle, in RESULT_KEYS order, as [offset, length] in 0..1.
export function ringArcs(totals) {
  if (!totals?.executed) return [];
  let at = 0;
  return RESULT_KEYS.filter((k) => totals[k] > 0).map((k) => {
    const len = totals[k] / totals.executed;
    const arc = { key: k, offset: at, length: len };
    at += len;
    return arc;
  });
}

// SVG points for the trend: x spreads the days across the width, y maps 0..100% to bottom..top.
// Only days that ran get a point; the line joins them in order.
export function trendPoints(days, width, height, pad = 6) {
  const n = days.length;
  if (!n) return [];
  const step = n > 1 ? (width - 2 * pad) / (n - 1) : 0;
  return days
    .map((d, i) => (d.rate === null ? null : {
      x: +(pad + i * step).toFixed(2),
      y: +(pad + (1 - d.rate) * (height - 2 * pad)).toFixed(2),
      date: d.date, rate: d.rate,
    }))
    .filter(Boolean);
}

export function pathFrom(points) {
  return points.map((p, i) => `${i ? 'L' : 'M'}${p.x} ${p.y}`).join(' ');
}

export function pct(rate) {
  return rate === null || rate === undefined ? '–' : `${Math.round(rate * 100)}%`;
}
