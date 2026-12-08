// node --test tests/web/*.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  reproFileOf, retestBlock, busyIds, lastSeenRun, sameBuild, retestRows, retestHistory, passedRetest,
  latestRetestFor, retestState, resultFor, lastRetestFixed,
} from '../../assets/js/retest-logic.js';

const REPRO = 'p1/r1/WEB-02.repro.py';
function finding(over = {}) {
  return {
    id: 'f1', project_id: 'p1', test_case_id: 'WEB-02', title: 'Zero nights', target_id: 't-web', run_id: 'r1',
    triage_status: 'verified', occurrences: ['r1'], runs: { build: { version: '1.4.0' } },
    repro: { repro_file: REPRO, evidence: [] }, retest_links: [], ...over,
  };
}
const openRun = (ids, status = 'queued') => ({ id: 'q1', kind: 'retest', status, payload: { finding_ids: ids }, created_at: '2026-12-07T10:00:00Z' });

test('the repro file is found the same way the runner finds it', () => {
  assert.equal(reproFileOf(finding()), REPRO);
  assert.equal(reproFileOf(finding({ repro: { evidence: [{ id: 'ev9', kind: 'repro', path: 'a/b.repro.py' }] } })), 'a/b.repro.py');
  assert.equal(reproFileOf(finding({ repro: { evidence: [{ id: 'ev9', kind: 'log', path: 'a/WEB-02.repro.py' }] } })), 'a/WEB-02.repro.py');
  assert.equal(reproFileOf(finding({ repro: { evidence: [{ id: 'ev1', kind: 'log', path: 'a/x.log' }] } })), '');
});

test('only a verified finding with a repro file and no open request can be retested', () => {
  assert.equal(retestBlock(finding()), null);
  assert.equal(retestBlock(finding({ triage_status: 'pending' })), 'not_verified');
  assert.equal(retestBlock(finding({ triage_status: 'rejected' })), 'not_verified');
  assert.equal(retestBlock(finding({ triage_status: 'fixed' })), 'fixed');
  assert.equal(retestBlock(finding({ repro: {} })), 'no_repro');
  assert.equal(retestBlock(finding(), [openRun(['f1'])]), 'already_queued');
  assert.equal(retestBlock(finding(), [openRun(['f1'], 'running')]), 'already_queued');
  assert.equal(retestBlock(finding(), [openRun(['f1'], 'done')]), null);
  assert.equal(retestBlock(finding(), [openRun(['f2'])]), null);
  assert.deepEqual([...busyIds([openRun(['f1', 'f2']), { ...openRun(['f3']), kind: 'test_run' }])], ['f1', 'f2']);
});

test('one run row per project, with the build, the last run the finding was seen in and the finding ids', () => {
  const a = finding({ occurrences: ['r1', 'r5'] });
  const b = finding({ id: 'f2', test_case_id: 'WEB-07' });
  const c = finding({ id: 'f3', project_id: 'p2', run_id: 'r9', occurrences: [] });
  const { rows, error } = retestRows([a, b, c], { build: ' 1.4.1-fix ', ownerId: 'u1', planVersion: { p1: 2 } });
  assert.equal(error, null);
  assert.equal(rows.length, 2);
  assert.deepEqual(rows[0], {
    owner_id: 'u1', project_id: 'p1', kind: 'retest', status: 'queued', plan_version: 2, build: { version: '1.4.1-fix' },
    retest_of: 'r5', payload: { finding_ids: ['f1', 'f2'], total: 2 },
  });
  assert.equal(rows[1].retest_of, 'r9');
  assert.equal(rows[1].plan_version, null);
  assert.equal(lastSeenRun(finding({ occurrences: [] })), 'r1');
});

test('the request is refused without a build, without findings, or with a finding that cannot be retested', () => {
  assert.equal(retestRows([finding()], { build: '  ' }).error, 'no_build');
  assert.equal(retestRows([], { build: '1.5' }).error, 'none');
  assert.equal(retestRows([finding(), finding({ id: 'f2', triage_status: 'pending' })], { build: '1.5' }).error, 'not_verified');
  assert.equal(retestRows([finding()], { build: '1.5', runs: [openRun(['f1'])] }).error, 'already_queued');
});

test('a warning when the build is the one the finding was found on', () => {
  assert.deepEqual(sameBuild([finding(), finding({ id: 'f2', runs: { build: { version: '1.3' } } })], '1.4.0').map((f) => f.id), ['f1']);
  assert.deepEqual(sameBuild([finding()], '1.4.1-fix'), []);
  assert.deepEqual(sameBuild([finding()], ''), []);
  // the original run often has no build; a build an earlier Retest still failed on counts too
  const failedBefore = finding({ runs: { build: {} }, retest_links: [
    { result: 'still_failing', build: '1.4.1-fix' }, { result: 'inconclusive', build: '1.4.2' }] });
  assert.deepEqual(sameBuild([failedBefore], '1.4.1-fix').map((f) => f.id), ['f1']);
  assert.deepEqual(sameBuild([failedBefore], '1.4.2'), []);
});

test('history newest first, the passing retest, and the latest request for a finding', () => {
  const f = finding({ retest_links: [
    { run_id: 'a', result: 'still_failing', at: '2026-12-05T10:00:00Z' },
    { run_id: 'b', result: 'passed', at: '2026-12-07T10:00:00Z' },
    { run_id: 'c', result: 'inconclusive', at: '2026-12-06T10:00:00Z' },
  ] });
  assert.deepEqual(retestHistory(f).map((l) => l.run_id), ['b', 'c', 'a']);
  assert.equal(passedRetest(f).run_id, 'b');
  assert.equal(passedRetest(finding()), null);
  const runs = [{ ...openRun(['f1'], 'done'), id: 'old', created_at: '2026-12-06' }, { ...openRun(['f1'], 'queued'), id: 'new', created_at: '2026-12-07' }];
  assert.equal(latestRetestFor('f1', runs).id, 'new');
  assert.equal(latestRetestFor('f9', runs), null);
});

test('the run state follows the PDF pattern: queued, waiting for the runner, running, done', () => {
  assert.equal(retestState(openRun([]), true), 'queued');
  assert.equal(retestState(openRun([]), false), 'waiting');
  assert.equal(retestState(openRun([], 'running'), false), 'running');
  assert.equal(retestState(openRun([], 'cancel_requested'), true), 'running');
  assert.equal(retestState(openRun([], 'done'), true), 'done');
  assert.equal(retestState(openRun([], 'error'), true), 'error');
  assert.equal(retestState(null, true), null);
  const run = { output: { retest: { results: [{ finding_id: 'f1', result: 'passed' }] } } };
  assert.equal(resultFor(run, 'f1').result, 'passed');
  assert.equal(resultFor(run, 'f2'), null);
});

test('Dashboard: findings fixed in the latest applied retest', () => {
  const done = (id, at, fixed, applied = true) => ({ id, kind: 'retest', status: 'done', finished_at: at,
    output: { retest: applied ? { applied: { fixed } } : {} } });
  assert.equal(lastRetestFixed([done('a', '2026-12-06', 3), done('b', '2026-12-07', 1)]), 1);
  assert.equal(lastRetestFixed([done('a', '2026-12-06', 3), done('b', '2026-12-07', 0, false)]), 3);
  assert.equal(lastRetestFixed([]), 0);
});
