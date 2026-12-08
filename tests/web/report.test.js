// node --test tests/web/*.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  isReportable, decisionOf, buildSnapshot, coverage, untested, draftSections,
  latestVersion, latestApproved, newDraft, approveBlock, approvePatch, replaceVersion, exportBlock, renderContent,
} from '../../assets/js/report-logic.js';
import '../../report-template/render.js';

const { toHTML } = globalThis.ReprovaReport;
const NOW = '2026-12-07T10:00:00.000Z';
const CATALOG = [
  { id: 'smoke', name: 'Smoke', parts: ['gui', 'e2e'] },
  { id: 'negative', name: 'Negative', parts: ['gui'] },
  { id: 'security', name: 'Security', parts: ['auth'] },
];

const project = {
  name: 'Demo Booking Web', client: { name: 'Demo Hospitality Ltd.' }, product_type: 'web', parts: ['gui', 'e2e', 'performance'],
  targets: [{ id: 't-web', kind: 'web', access_mode: 'black_box', location: 'http://localhost:8765', environment: 'staging', secret_refs: ['demo_web_login'] }],
  test_plan: {
    version: 2,
    cases: [
      { id: 'WEB-01', catalog_id: 'smoke', title: 'Heading', selected: true },
      { id: 'WEB-02', catalog_id: 'negative', title: 'Zero nights', selected: true },
      { id: 'WEB-03', catalog_id: 'negative', title: 'Skipped one', selected: true },
      { id: 'WEB-04', catalog_id: 'smoke', title: 'Never ran', selected: true },
      { id: 'WEB-05', catalog_id: 'smoke', title: 'Not selected', selected: false },
    ],
  },
};

const runs = [
  { id: 'r-old', kind: 'test_run', status: 'done', plan_version: 1, finished_at: '2026-12-01', summary: { passed: 9 }, results: [] },
  { id: 'r1', kind: 'test_run', status: 'done', plan_version: 2, finished_at: '2026-12-02', build: { version: '1.4.0' },
    summary: { passed: 1, failed: 1, skipped: 1 },
    results: [{ test_case_id: 'WEB-01', state: 'passed' }, { test_case_id: 'WEB-02', state: 'failed' }, { test_case_id: 'WEB-03', state: 'skipped' }] },
  { id: 'r-err', kind: 'test_run', status: 'error', plan_version: 2, finished_at: '2026-12-03', summary: {}, results: [] },
  { id: 'r-pdf', kind: 'report_pdf', status: 'done', finished_at: '2026-12-04' },
];

function finding(over = {}) {
  return {
    id: 'f1', test_case_id: 'WEB-02', title: 'Booking saved for zero nights', severity: 'high', priority: 'p1',
    target_id: 't-web', triage_status: 'verified', duplicate_of: null, expected: 'An error', actual: 'Booking saved',
    ai_verdict: { verdict: 'confirmed', fix_prompt: 'Validate nights >= 1 in the booking form.' },
    repro: { steps: ['Open /', 'Type 0', 'Click Book'], evidence: [{ id: 'ev1', kind: 'screenshot', path: 'p/r/WEB-02.png' }, { id: 'ev2', kind: 'log', path: '' }] },
    occurrences: ['r1', 'r0'],
    audit_trail: [
      { at: '2026-12-02T09:00:00Z', actor: 'op@example.test', action: 'verify', note: 'first' },
      { at: '2026-12-02T08:00:00Z', actor: 'op@example.test', action: 'set_severity' },
      { at: '2026-12-02T10:00:00Z', actor: 'op@example.test', action: 'verify', note: 'again' },
    ],
    ...over,
  };
}

const findings = [
  finding(),
  finding({ id: 'f2', test_case_id: 'WEB-07', severity: 'critical', title: 'Critical one' }),
  finding({ id: 'f3', triage_status: 'pending' }),
  finding({ id: 'f4', triage_status: 'needs_manual_triage' }),
  finding({ id: 'f5', triage_status: 'verified', ai_verdict: { verdict: 'execution_error' } }),
  finding({ id: 'f6', triage_status: 'verified', duplicate_of: 'f1' }),
  finding({ id: 'f7', triage_status: 'rejected' }),
  finding({ id: 'f8', triage_status: 'investigate', ai_verdict: { verdict: 'suspected' } }),
  finding({ id: 'f9', triage_status: 'deferred' }),
  finding({ id: 'f10', triage_status: 'fixed' }),
];

test('only verified findings are reportable: no suspected, pending, execution error or duplicate', () => {
  const ids = findings.filter(isReportable).map((f) => f.id);
  assert.deepEqual(ids, ['f1', 'f2']);
});

test('the decision is the latest Verify in the audit trail', () => {
  assert.deepEqual(decisionOf(finding()), { actor: 'op@example.test', at: '2026-12-02T10:00:00Z', note: 'again' });
  assert.equal(decisionOf(finding({ audit_trail: [] })), null);
});

test('snapshot: runs of the plan version that finished, findings by severity, every finding with evidence and decision', () => {
  const s = buildSnapshot(project, runs, findings, CATALOG, NOW);
  assert.equal(s.generated_at, NOW);
  assert.equal(s.plan_version, 2);
  assert.deepEqual(s.runs.map((r) => r.id), ['r1']);
  assert.deepEqual(s.summary, { passed: 1, failed: 1, skipped: 1 });
  assert.equal(s.build.version, '1.4.0');
  assert.deepEqual(s.findings.map((f) => f.case_id), ['WEB-07', 'WEB-02']);
  for (const f of s.findings) {
    assert.ok(f.evidence.length > 0, 'every finding points to evidence');
    assert.ok(f.decision && f.decision.actor, 'every finding points to the operator decision');
  }
  assert.deepEqual(s.findings[1].evidence, [{ id: 'ev1', kind: 'screenshot', path: 'p/r/WEB-02.png' }]);
  assert.equal(s.findings[1].occurrences, 2);
});

test('snapshot keeps locations and credential refs out of the report', () => {
  const s = buildSnapshot(project, runs, findings, CATALOG, NOW);
  const text = JSON.stringify(s);
  assert.ok(!text.includes('localhost:8765'));
  assert.ok(!text.includes('demo_web_login'));
  assert.deepEqual(s.project.targets, [{ id: 't-web', kind: 'web', access_mode: 'black_box', environment: 'staging' }]);
});

test('coverage per methodology counts selected cases by their state in the latest run', () => {
  const rows = coverage(project, runs[1], CATALOG);
  assert.deepEqual(rows.map((r) => [r.methodology, r.cases, r.passed, r.failed, r.skipped, r.not_run]),
    [['smoke', 2, 1, 0, 0, 1], ['negative', 2, 0, 1, 1, 0]]);
});

test('untested: skipped, blocked and never-run cases, and parts no methodology covers', () => {
  const u = untested(project, runs[1], CATALOG);
  assert.deepEqual(u, [
    { case_id: 'WEB-03', title: 'Skipped one', reason: 'skipped' },
    { case_id: 'WEB-04', title: 'Never ran', reason: 'not_run' },
    { part: 'performance', reason: 'no_cases' },
  ]);
});

test('draft sections come from the data, in the report language', () => {
  const s = buildSnapshot(project, runs, findings, CATALOG, NOW);
  const en = draftSections(project, s, 'en');
  assert.match(en.scope, /Demo Booking Web for Demo Hospitality Ltd\./);
  assert.equal(en.risks, 'Verified findings that are Critical or High: 2.');
  const he = draftSections(project, s, 'he');
  assert.match(he.scope, /בדיקות ל-Demo Booking Web/);
});

test('versions: a new draft is max+1, copies text but never the approval or the snapshot', () => {
  const v1 = approvePatch({ ...newDraft([], { actor: 'a', now: NOW, language: 'he' }), snapshot: {}, sections: { scope: 'x' } }, 'a', NOW);
  assert.equal(v1.version, 1);
  assert.equal(v1.status, 'approved');
  const v2 = newDraft([v1], { actor: 'b', now: NOW, from: v1 });
  assert.equal(v2.version, 2);
  assert.equal(v2.status, 'draft');
  assert.equal(v2.language, 'he');
  assert.equal(v2.sections.scope, 'x');
  assert.equal(v2.snapshot, null);
  assert.equal(v2.approved_at, null);
  assert.equal(latestVersion([v1, v2]).version, 2);
  assert.equal(latestApproved([v1, v2]).version, 1);
});

test('Approve needs a saved draft with a snapshot and a scope', () => {
  const d = { version: 1, status: 'draft', snapshot: {}, sections: { scope: 'Web app' } };
  assert.equal(approveBlock(d), null);
  assert.equal(approveBlock(d, { dirty: true }), 'unsaved');
  assert.equal(approveBlock({ ...d, snapshot: null }), 'no_snapshot');
  assert.equal(approveBlock({ ...d, sections: { scope: '  ' } }), 'no_scope');
  assert.equal(approveBlock({ ...d, status: 'approved' }), 'already');
});

test('an approved version is locked: only the PDF and HTML paths may be filled in', () => {
  const v1 = { version: 1, status: 'approved', sections: { scope: 'x' }, pdf_path: null };
  const ok = replaceVersion([v1], { ...v1, pdf_path: 'p/v1/report-en.pdf', pdf_run_id: 'r9' });
  assert.equal(ok[0].pdf_path, 'p/v1/report-en.pdf');
  assert.throws(() => replaceVersion([v1], { ...v1, sections: { scope: 'changed' } }), /locked/);
});

test('Export PDF only for an approved version, and once while a request is open', () => {
  const v1 = { version: 1, status: 'approved' };
  assert.equal(exportBlock({ version: 2, status: 'draft' }), 'not_approved');
  assert.equal(exportBlock(v1, []), null);
  assert.equal(exportBlock(v1, [{ kind: 'report_pdf', status: 'queued', payload: { report_version: 1 } }]), 'already_queued');
  assert.equal(exportBlock(v1, [{ kind: 'report_pdf', status: 'done', payload: { report_version: 1 } }]), null);
  assert.equal(exportBlock(v1, [{ kind: 'report_pdf', status: 'queued', payload: { report_version: 2 } }]), null);
});

// ------------------------------------------------------------------ the template

function content(over = {}) {
  const snapshot = buildSnapshot(project, runs, findings, CATALOG, NOW);
  return renderContent({ version: 3, status: 'approved', language: 'en', include_fix_prompts: false,
    approved_at: NOW, approved_by: 'op@example.test', sections: { scope: 'Scope <b>text</b>' }, snapshot, ...over });
}

test('template: verified findings only, each with its evidence and decision', () => {
  const html = toHTML(content());
  assert.match(html, /Critical one/);
  assert.match(html, /Booking saved for zero nights/);
  assert.equal((html.match(/<article class="finding"/g) || []).length, 2);
  assert.match(html, /Verified by op@example\.test on/);
  assert.match(html, /WEB-02\.png/);
});

test('template: no fix prompt anywhere when the switch is off, and the prompt when it is on', () => {
  const prompt = 'Validate nights &gt;= 1';
  assert.ok(!toHTML(content()).includes(prompt));
  assert.ok(!toHTML(content()).includes('Fix prompt'));
  assert.ok(toHTML(content({ include_fix_prompts: true })).includes(prompt));
});

test('template: Hebrew text, with ids and paths kept left-to-right', () => {
  const html = toHTML(content({ language: 'he' }));
  assert.match(html, /ממצאים מאומתים/);
  assert.match(html, /<bdi dir="ltr" class="mono">WEB-02<\/bdi>/);
  assert.match(html, /<bdi dir="ltr" class="mono">WEB-02\.png<\/bdi>/);
  // a Latin name ending in a period keeps the period at its end in RTL (found in the acceptance PDF)
  const named = toHTML(content({ language: 'he', snapshot: { ...content().snapshot, project: { name: 'Demo API', client: 'Demo CRM Inc.' } } }));
  assert.match(named, /<dd><bdi>Demo CRM Inc\.<\/bdi><\/dd>/);
  assert.match(named, /<h1>[^<]* · <bdi>Demo API<\/bdi><\/h1>/);
});

test('template: text is escaped, a draft says so, and embedded screenshots appear', () => {
  const html = toHTML(content({ status: 'draft', approved_at: null }), { images: { 'f1/ev1': 'data:image/png;base64,AAAA' } });
  assert.ok(html.includes('Scope &lt;b&gt;text&lt;/b&gt;'));
  assert.match(html, /Draft — not approved/);
  assert.match(html, /<img class="shot" src="data:image\/png;base64,AAAA"/);
});

test('template: the seed snapshot shape (no project facts, no build) still renders', () => {
  const html = toHTML({ version: 1, status: 'approved', language: 'en', sections: { scope: 's' },
    snapshot: { runs: [], summary: {}, coverage: [], untested: [], findings: [] } });
  assert.match(html, /No verified findings in this version/);
});

// ------------------------------------------------------------------ PDF requests
import { pdfRunFor, pdfUpdates, pdfState } from '../../assets/js/report-logic.js';

test('a finished PDF is copied into its approved version once, and never into a draft', () => {
  const reports = [{ version: 1, status: 'approved', pdf_path: null, pdf_run_id: null }, { version: 2, status: 'draft' }];
  const runs = [
    { id: 'a', kind: 'report_pdf', status: 'done', created_at: '1', payload: { report_version: 1 }, output: { pdf_path: 'p/v1/a.pdf', html_path: 'p/v1/a.html' } },
    { id: 'b', kind: 'report_pdf', status: 'done', created_at: '2', payload: { report_version: 1 }, output: { pdf_path: 'p/v1/b.pdf' } },
    { id: 'c', kind: 'report_pdf', status: 'done', created_at: '3', payload: { report_version: 2 }, output: { pdf_path: 'p/v2/c.pdf' } },
  ];
  const up = pdfUpdates(reports, runs);
  assert.deepEqual(up.map((r) => [r.version, r.pdf_path, r.pdf_run_id]), [[1, 'p/v1/b.pdf', 'b']]);
  assert.deepEqual(pdfUpdates([{ ...reports[0], pdf_run_id: 'b', pdf_path: 'p/v1/b.pdf' }], runs), []);
  assert.equal(pdfRunFor(runs, 1).id, 'b');
});

test('PDF state: waiting when queued and the runner is offline, then ready', () => {
  const v = { version: 1, status: 'approved', pdf_path: null };
  const q = { id: 'r', status: 'queued' };
  assert.equal(pdfState(v, null, true), 'none');
  assert.equal(pdfState(v, q, false), 'waiting');
  assert.equal(pdfState(v, q, true), 'queued');
  assert.equal(pdfState(v, { id: 'r', status: 'running' }, true), 'running');
  assert.equal(pdfState(v, { id: 'r', status: 'error' }, true), 'error');
  assert.equal(pdfState({ ...v, pdf_path: 'x.pdf', pdf_run_id: 'r' }, { id: 'r', status: 'done', output: { pdf_path: 'x.pdf' } }, false), 'ready');
});

import { pickShots } from '../../assets/js/report-logic.js';

test('screenshots: the moment of failure first, then the full page (same rule as pdf.py)', () => {
  const ev = [{ id: 'a', kind: 'log', path: 'x/t_W.log' }, { id: 'b', kind: 'screenshot', path: 'x/t_W.png' },
    { id: 'c', kind: 'screenshot', path: 'x/t_W_failure.png' }, { id: 'd', kind: 'screenshot', path: 'x/t_W_try2.png' },
    { id: 'e', kind: 'screenshot', path: 'x/t_W_try2_failure.png' }];
  assert.deepEqual(pickShots(ev).map((e) => e.id), ['c', 'b']);
  assert.deepEqual(pickShots(ev, 4).map((e) => e.id), ['c', 'b', 'e', 'd']);
  assert.deepEqual(pickShots([ev[1], ev[3]]).map((e) => e.id), ['b', 'd']);
});

// ---------------------------------------------------------------- Milestone 6: Retest in the report
const fixedFinding = (over = {}) => finding({
  id: 'fx', test_case_id: 'WEB-02', triage_status: 'fixed',
  retest_links: [
    { run_id: 'rt-1', result: 'still_failing', build: '1.4.0', at: '2026-12-05T10:00:00+00:00' },
    { run_id: 'rt-2', result: 'passed', build: '1.4.1-fix', at: '2026-12-07T08:00:00+00:00' },
  ],
  ...over,
});

test('Fixed since last report: fixed findings after the previous approved version, never as verified findings', () => {
  const approvedBefore = { ...project, reports: [{ version: 1, status: 'approved', approved_at: '2026-12-06T00:00:00.000Z' }] };
  const snap = buildSnapshot(approvedBefore, runs, [...findings, fixedFinding()], CATALOG, NOW);
  assert.deepEqual(snap.fixed.map((f) => [f.case_id, f.build, f.retest_run_id]), [['WEB-02', '1.4.1-fix', 'rt-2']]);
  assert.ok(!snap.findings.some((f) => f.id === 'fx'));
  // fixed before the last approved version: already reported, so not listed again
  const approvedAfter = { ...project, reports: [{ version: 1, status: 'approved', approved_at: '2026-12-07T09:00:00.000Z' }] };
  assert.equal(buildSnapshot(approvedAfter, runs, [fixedFinding()], CATALOG, NOW).fixed.length, 0);
  // no approved version yet: every fixed finding is listed; a draft does not count
  const draftOnly = { ...project, reports: [{ version: 1, status: 'draft', approved_at: null }] };
  assert.equal(buildSnapshot(draftOnly, runs, [fixedFinding()], CATALOG, NOW).fixed.length, 1);
  // a fixed finding with no passed retest (fixed by hand in the past) has no date and is left out
  assert.equal(buildSnapshot(project, runs, [fixedFinding({ retest_links: [] })], CATALOG, NOW).fixed.length, 0);
});

test('coverage comes from the latest full test run, not from a later retest', () => {
  const withRetest = [...runs, { id: 'rt-2', kind: 'retest', status: 'done', plan_version: 2, finished_at: '2026-12-07',
    build: { version: '1.4.1-fix' }, summary: { passed: 1 }, results: [{ test_case_id: 'WEB-02', state: 'passed' }] }];
  const snap = buildSnapshot(project, withRetest, findings, CATALOG, NOW);
  assert.equal(snap.build.version, '1.4.0');
  assert.deepEqual(snap.summary, { passed: 1, failed: 1, skipped: 1 });
  assert.ok(snap.untested.some((u) => u.case_id === 'WEB-03' && u.reason === 'skipped'));
  assert.ok(snap.runs.some((r) => r.id === 'rt-2' && r.kind === 'retest'));   // still listed among the runs
});

test('template: the Fixed section appears only when there is something to list, in both languages', () => {
  const snap = buildSnapshot(project, runs, [...findings, fixedFinding()], CATALOG, NOW);
  const report = { version: 2, status: 'draft', language: 'en', sections: { scope: 'x' }, snapshot: snap };
  const html = toHTML(renderContent(report));
  assert.match(html, /id="sec-fixed"/);
  assert.match(html, /Fixed since last report/);
  assert.match(html, /1\.4\.1-fix/);
  assert.match(toHTML(renderContent({ ...report, language: 'he' })), /תוקנו מאז הדו״ח הקודם/);
  const none = toHTML(renderContent({ ...report, snapshot: { ...snap, fixed: [] } }));
  assert.doesNotMatch(none, /sec-fixed/);
});

// ---------------------------------------------------------------- Milestone 6: evidence retention (F37)
test('a screenshot deleted by retention is missing from the report, and listed as deleted', () => {
  const ev = [{ id: 'b', kind: 'screenshot', path: 'x/t_W.png' },
    { id: 'c', kind: 'screenshot', path: 'x/t_W_failure.png', purged_at: '2026-12-07T10:00:00Z' }];
  assert.deepEqual(pickShots(ev).map((e) => e.id), ['b']);
  assert.deepEqual(pickShots([ev[1]]), []);
});

test('snapshot keeps purged_at, and the template marks the file as deleted', () => {
  const gone = findings.map((f) => (f.test_case_id === 'WEB-02'
    ? { ...f, repro: { ...f.repro, evidence: [{ id: 'ev1', kind: 'screenshot', path: 'p/r/WEB-02.png', purged_at: NOW }] } } : f));
  const snapshot = buildSnapshot(project, runs, gone, CATALOG, NOW);
  const f = snapshot.findings.find((x) => x.case_id === 'WEB-02');
  assert.deepEqual(f.evidence, [{ id: 'ev1', kind: 'screenshot', path: 'p/r/WEB-02.png', purged_at: NOW }]);
  const html = toHTML(content({ snapshot }));
  assert.match(html, /WEB-02\.png.*deleted by retention policy on/s);
});
