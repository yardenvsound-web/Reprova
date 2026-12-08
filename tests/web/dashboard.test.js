// node --test tests/web/*.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { reportsAwaiting, riskReasons, projectsAtRisk, riskLink } from '../../assets/js/dashboard-logic.js';

const NOW = Date.parse('2026-12-07T12:00:00Z');
const hoursAgo = (h) => new Date(NOW - h * 3600000).toISOString();

function project(over = {}) {
  return { id: 'p1', name: 'Alpha', status: 'active', reports: [], ...over };
}
function finding(over = {}) {
  return { id: 'f1', project_id: 'p1', severity: 'high', triage_status: 'verified', created_at: hoursAgo(1), ...over };
}
function run(over = {}) {
  return { id: 'r1', project_id: 'p1', kind: 'test_run', status: 'done', created_at: hoursAgo(2), ...over };
}
const rules = (p, runs, findings) => riskReasons(p, runs, findings, NOW).map((r) => r.rule);

test('Reports awaiting approval counts projects whose latest version is a draft', () => {
  const ps = [
    project({ id: 'a', reports: [{ version: 1, status: 'approved' }, { version: 2, status: 'draft' }] }),
    project({ id: 'b', reports: [{ version: 1, status: 'draft' }, { version: 2, status: 'approved' }] }),
    project({ id: 'c', reports: [] }),
    project({ id: 'd', status: 'closed', reports: [{ version: 1, status: 'draft' }] }),
  ];
  assert.deepEqual(reportsAwaiting(ps).map((p) => p.id), ['a']);
});

test('rule 1: a verified Critical/High finding that no approved report includes', () => {
  assert.deepEqual(rules(project(), [], [finding()]), ['unreported_severe']);
  assert.deepEqual(rules(project(), [], [finding({ severity: 'critical' })]), ['unreported_severe']);
  assert.deepEqual(rules(project(), [], [finding({ severity: 'medium' })]), []);
  assert.deepEqual(rules(project(), [], [finding({ triage_status: 'rejected' })]), []);
  // in an approved version: fine; only in a draft: still at risk
  const approved = project({ reports: [{ version: 1, status: 'approved', snapshot: { findings: [{ id: 'f1' }] } }] });
  assert.deepEqual(rules(approved, [], [finding()]), []);
  const draft = project({ reports: [{ version: 1, status: 'draft', snapshot: { findings: [{ id: 'f1' }] } }] });
  assert.deepEqual(rules(draft, [], [finding()]), ['unreported_severe']);
  // another project's finding does not count
  assert.deepEqual(rules(project(), [], [finding({ project_id: 'p2' })]), []);
});

test('rule 2: only the latest test run counts, and PDF runs are not test runs', () => {
  assert.deepEqual(rules(project(), [run({ status: 'error' })], []), ['last_run_error']);
  const fixed = [run({ id: 'old', status: 'error', created_at: hoursAgo(5) }), run({ id: 'new', status: 'done', created_at: hoursAgo(1) })];
  assert.deepEqual(rules(project(), fixed, []), []);
  assert.deepEqual(rules(project(), [run({ kind: 'retest', status: 'error' })], []), ['last_run_error']);
  assert.deepEqual(rules(project(), [run({ kind: 'report_pdf', status: 'error' })], []), []);
  assert.equal(riskReasons(project(), [run({ id: 'r9', status: 'error' })], [], NOW)[0].run_id, 'r9');
});

test('rule 3: findings waiting for verification for more than 3 days', () => {
  const old = finding({ triage_status: 'pending', created_at: hoursAgo(73) });
  assert.deepEqual(rules(project(), [], [old]), ['stale_findings']);
  assert.deepEqual(rules(project(), [], [finding({ triage_status: 'needs_manual_triage', created_at: hoursAgo(100) })]), ['stale_findings']);
  assert.deepEqual(rules(project(), [], [finding({ triage_status: 'pending', created_at: hoursAgo(71) })]), []);
  assert.deepEqual(rules(project(), [], [finding({ triage_status: 'investigate', created_at: hoursAgo(200) })]), []);
  assert.equal(riskReasons(project(), [], [old, { ...old, id: 'f2' }], NOW)[0].n, 2);
});

test('rule 4: a PDF request waiting for more than an hour', () => {
  assert.deepEqual(rules(project(), [run({ kind: 'report_pdf', status: 'queued', created_at: hoursAgo(1.5) })], []), ['pdf_waiting']);
  assert.deepEqual(rules(project(), [run({ kind: 'report_pdf', status: 'running', created_at: hoursAgo(3) })], []), ['pdf_waiting']);
  assert.deepEqual(rules(project(), [run({ kind: 'report_pdf', status: 'queued', created_at: hoursAgo(0.5) })], []), []);
  assert.deepEqual(rules(project(), [run({ kind: 'report_pdf', status: 'done', created_at: hoursAgo(5) })], []), []);
});

test('reasons come most severe first, and projects are sorted by their worst reason', () => {
  const all = [finding(), run({ status: 'error' }), finding({ id: 'f2', triage_status: 'pending', created_at: hoursAgo(80) }),
    run({ id: 'r2', kind: 'report_pdf', status: 'queued', created_at: hoursAgo(2) })];
  assert.deepEqual(rules(project(), all.filter((x) => x.kind), all.filter((x) => !x.kind)),
    ['unreported_severe', 'last_run_error', 'stale_findings', 'pdf_waiting']);

  const ps = [project({ id: 'a', name: 'Zed' }), project({ id: 'b', name: 'Beta' }), project({ id: 'c', name: 'Calm' }),
    project({ id: 'd', name: 'Closed', status: 'closed' })];
  const runs = [run({ project_id: 'b', status: 'error' }), run({ id: 'x', project_id: 'd', status: 'error' })];
  const fs = [finding({ project_id: 'a' })];
  assert.deepEqual(projectsAtRisk(ps, runs, fs, NOW).map((x) => x.project.id), ['a', 'b']);
});

test('each reason opens the screen that fixes it', () => {
  const p = project();
  assert.equal(riskLink(p, { rule: 'unreported_severe' }), 'report.html?project=p1');
  assert.equal(riskLink(p, { rule: 'last_run_error', run_id: 'r1' }), 'plan.html?id=p1&run=r1');
  assert.equal(riskLink(p, { rule: 'stale_findings' }), 'findings.html?project=p1&status=awaiting');
  assert.equal(riskLink(p, { rule: 'pdf_waiting' }), 'report.html?project=p1');
});

// ---------------------------------------------------------------- Milestone 6, decision 5
import { failedAgain } from '../../assets/js/dashboard-logic.js';

test('a fixed finding that a later regular run saw failing again puts the project at risk', () => {
  const fixedAt = hoursAgo(5);
  const fixed = finding({ triage_status: 'fixed', severity: 'medium', occurrences: ['r0', 'rt1'],
    retest_links: [{ run_id: 'rt1', result: 'passed', at: fixedAt }] });
  const before = run({ id: 'r0', created_at: hoursAgo(10) });
  const retest = run({ id: 'rt1', kind: 'retest', created_at: hoursAgo(6) });
  const later = run({ id: 'r2', created_at: hoursAgo(2) });
  // only the runs before the fix: fine
  assert.equal(failedAgain(fixed, [before, retest, later]), false);
  assert.deepEqual(rules(project(), [before, retest, later], [fixed]), []);
  // the later run joined the occurrences: at risk, with a link to the finding
  const again = { ...fixed, occurrences: [...fixed.occurrences, 'r2'] };
  assert.equal(failedAgain(again, [before, retest, later]), true);
  const [reason] = riskReasons(project(), [before, retest, later], [again], NOW);
  assert.equal(reason.rule, 'fixed_failed_again');
  assert.equal(riskLink(project(), reason), 'findings.html?id=f1');
  // a still_failing retest or a finding that is not fixed does not count
  assert.equal(failedAgain({ ...again, triage_status: 'verified' }, [later]), false);
  assert.equal(failedAgain({ ...again, retest_links: [{ run_id: 'rt1', result: 'still_failing', at: fixedAt }] }, [later]), false);
  // ranked after unreported Critical/High findings, before an execution error
  const severe = finding({ id: 'f2' });
  assert.deepEqual(rules(project(), [before, retest, later, run({ id: 'r3', status: 'error', created_at: hoursAgo(1) })],
    [again, severe]), ['unreported_severe', 'fixed_failed_again', 'last_run_error']);
});
