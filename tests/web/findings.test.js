// node --test tests/web/*.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  verdictOf, hasEvidence, verifyBlock, checkAction, actionPatch, fieldPatch,
  readFilters, writeFilters, matches, sortFindings, reproLabel, seenCount, awaitingSummary, aiOff,
} from '../../assets/js/findings-logic.js';

const AT = '2026-12-07T10:00:00.000Z';
function finding(over = {}) {
  return {
    id: 'f1', project_id: 'p1', test_case_id: 'WEB-02', title: 'Booking saved for zero nights', fingerprint: 'abc123',
    severity: 'high', priority: null, triage_status: 'pending', duplicate_of: null,
    ai_verdict: { verdict: 'confirmed', evidence_refs: ['ev1'] },
    repro: { attempts: 3, failures: 3, evidence: [{ id: 'ev1', kind: 'screenshot', path: 'p/r/WEB-02.png' }] },
    occurrences: ['r1', 'r2'], audit_trail: [{ at: 'x', actor: 'system', action: 'created' }], created_at: '2026-12-01', ...over,
  };
}

test('Verify is blocked without evidence, without severity, and always for an execution error', () => {
  assert.equal(verifyBlock(finding()), null);
  const bare = finding({ ai_verdict: { verdict: 'suspected', evidence_refs: [] }, repro: { attempts: 3, failures: 3, evidence: [] } });
  assert.equal(hasEvidence(bare), false);
  assert.equal(verifyBlock(bare), 'no_evidence');
  assert.equal(verifyBlock(finding({ severity: null })), 'no_severity');
  assert.equal(verifyBlock(finding({ ai_verdict: { verdict: 'execution_error', evidence_refs: ['ev1'] } })), 'execution_error');
  assert.equal(verifyBlock(finding({ triage_status: 'verified' })), 'already');
  assert.equal(verifyBlock(finding({ triage_status: 'fixed' })), 'fixed');   // Milestone 6: a retest proved the fix
  // a file kept with the finding is evidence even when the AI listed no refs (manual triage)
  assert.equal(verifyBlock(finding({ ai_verdict: {} })), null);
});

test('Reject needs a note, Duplicate needs another finding, Defer does not need a note', () => {
  const f = finding();
  assert.equal(checkAction(f, 'reject', { note: '  ' }), 'note_required');
  assert.equal(checkAction(f, 'reject', { note: 'Test timing' }), null);
  assert.equal(checkAction(f, 'duplicate', {}), 'pick_duplicate');
  assert.equal(checkAction(f, 'duplicate', { duplicateOf: 'f1' }), 'pick_duplicate');
  assert.equal(checkAction(f, 'duplicate', { duplicateOf: 'f2' }), null);
  assert.equal(checkAction(f, 'defer', {}), null);
  assert.equal(checkAction(f, 'investigate'), null);
  assert.equal(checkAction(finding({ triage_status: 'deferred' }), 'defer'), 'already');
  assert.equal(checkAction(f, 'close'), 'unknown_action');
});

test('every decision is one patch that appends exactly one audit line', () => {
  const f = finding();
  const p = actionPatch(f, 'reject', 'op@example.com', { note: 'Test timing', at: AT });
  assert.equal(p.triage_status, 'rejected');
  assert.equal(p.audit_trail.length, 2);
  assert.deepEqual(p.audit_trail[0], f.audit_trail[0]);              // the old lines are kept
  assert.deepEqual(p.audit_trail[1], { at: AT, actor: 'op@example.com', action: 'reject', from: 'pending', to: 'rejected', note: 'Test timing' });
  assert.equal(f.audit_trail.length, 1);                              // the shown row is not mutated

  const d = actionPatch(f, 'duplicate', 'op', { duplicateOf: 'f2', at: AT });
  assert.equal(d.duplicate_of, 'f2');
  const back = actionPatch(finding({ triage_status: 'duplicate', duplicate_of: 'f2' }), 'defer', 'op', { at: AT });
  assert.equal(back.duplicate_of, null);                               // leaving duplicate clears the link

  const s = fieldPatch(f, 'severity', 'critical', 'op', AT);
  assert.equal(s.severity, 'critical');
  assert.deepEqual(s.audit_trail.at(-1), { at: AT, actor: 'op', action: 'set_severity', from: 'high', to: 'critical', note: '' });
  assert.equal(fieldPatch(f, 'priority', '', 'op', AT).priority, null);
});

test('filters come from the URL, so the Dashboard card can open a filtered list', () => {
  const filters = readFilters(new URLSearchParams('?status=awaiting&project=p1&q=web'));
  assert.equal(filters.status, 'awaiting');
  assert.equal(writeFilters({ ...filters, id: '' }), '?q=web&project=p1&status=awaiting');
  assert.equal(writeFilters({}), '');

  const list = [
    finding({ id: 'a', triage_status: 'pending' }),
    finding({ id: 'b', triage_status: 'needs_manual_triage', ai_verdict: {} }),
    finding({ id: 'c', triage_status: 'verified', project_id: 'p2' }),
    finding({ id: 'd', triage_status: 'rejected', severity: null, title: 'Title missing on reload', test_case_id: 'WEB-93' }),
  ];
  const ids = (f) => list.filter((x) => matches(x, { q: '', project: '', verdict: '', status: '', severity: '', ...f })).map((x) => x.id);
  assert.deepEqual(ids({ status: 'awaiting' }), ['a', 'b']);
  assert.deepEqual(ids({ status: 'pending' }), ['a']);
  assert.deepEqual(ids({ project: 'p2' }), ['c']);
  assert.deepEqual(ids({ verdict: 'manual' }), ['b']);
  assert.deepEqual(ids({ severity: 'none' }), ['d']);
  assert.deepEqual(ids({ q: 'web-93' }), ['d']);
  assert.deepEqual(ids({ q: 'ABC1' }), ['a', 'b', 'c', 'd']);         // fingerprint search
});

test('undecided findings come first, then by severity', () => {
  const sorted = sortFindings([
    finding({ id: 'low', severity: 'low' }),
    finding({ id: 'done', triage_status: 'verified', severity: 'critical' }),
    finding({ id: 'crit', severity: 'critical' }),
    finding({ id: 'none', severity: null }),
  ]);
  assert.deepEqual(sorted.map((f) => f.id), ['crit', 'low', 'none', 'done']);
});

test('labels for the detail line', () => {
  assert.equal(reproLabel(finding()), '3/3');
  assert.equal(reproLabel(finding({ repro: {} })), '');
  assert.equal(seenCount(finding()), 2);
  assert.equal(verdictOf(finding({ ai_verdict: {} })), 'manual');
  assert.equal(verdictOf(finding({ ai_verdict: { verdict: 'nonsense' } })), 'manual');
});

test('the Dashboard card counts only undecided findings, split by verdict', () => {
  const s = awaitingSummary([
    finding({ triage_status: 'pending' }),
    finding({ triage_status: 'pending', ai_verdict: { verdict: 'suspected' } }),
    finding({ triage_status: 'needs_manual_triage', ai_verdict: {} }),
    finding({ triage_status: 'pending', ai_verdict: { verdict: 'execution_error' } }),
    finding({ triage_status: 'verified' }),
    finding({ triage_status: 'rejected', ai_verdict: { verdict: 'suspected' } }),
  ]);
  assert.deepEqual(s, { total: 4, confirmed: 1, suspected: 1, other: 2 });
  assert.deepEqual(awaitingSummary(null), { total: 0, confirmed: 0, suspected: 0, other: 0 });
});

test('F29: AI is off only when the client switch is explicitly false (missing means on, as in the runner)', () => {
  assert.equal(aiOff({ client: { ai_enabled: false } }), true);
  assert.equal(aiOff({ client: { ai_enabled: true } }), false);
  assert.equal(aiOff({ client: {} }), false);
  assert.equal(aiOff({}), false);
  assert.equal(aiOff(undefined), false);
});

// ---------------------------------------------------------------- Milestone 6: evidence retention (F37)
import { isPurged, allPurged } from '../../assets/js/findings-logic.js';

test('Verify stays blocked once the retention policy deleted all the evidence', () => {
  const gone = { id: 'ev1', kind: 'screenshot', path: 'p/r/WEB-02.png', purged_at: AT };
  const keep = { id: 'ev2', kind: 'repro', path: 'p/r/f1.repro.py' };
  assert.equal(isPurged(gone), true);
  assert.equal(isPurged(keep), false);
  const allGone = finding({ repro: { evidence: [gone] } });
  assert.equal(allPurged(allGone), true);
  assert.equal(hasEvidence(allGone), false);            // the AI's refs point at deleted files
  assert.equal(verifyBlock(allGone), 'evidence_purged');
  const someLeft = finding({ repro: { evidence: [gone, keep] } });
  assert.equal(allPurged(someLeft), false);
  assert.equal(verifyBlock(someLeft), null);
});
