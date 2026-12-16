// node --test tests/web/*.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  STEPS, stepUrl, listUrl, navUrls, resolveSelection, pickUrl, stepProgress, groupProjects,
} from '../../assets/js/flow-logic.js';

test('steps are in the order of the flow', () => {
  assert.deepEqual(STEPS, ['setup', 'plan', 'findings', 'report']);
});

test('each step opens its screen for the project', () => {
  assert.equal(stepUrl('setup', 'p1'), 'project.html?id=p1');
  assert.equal(stepUrl('plan', 'p1'), 'plan.html?id=p1');
  assert.equal(stepUrl('findings', 'p1'), 'findings.html?project=p1');
  assert.equal(stepUrl('report', 'p1'), 'report.html?project=p1');
  assert.equal(stepUrl('setup', 'a&b'), 'project.html?id=a%26b');
});

test('top navigation follows the selected project, Dashboard stays global', () => {
  assert.deepEqual(navUrls('p1'), {
    dashboard: 'index.html', projects: 'project.html?id=p1', findings: 'findings.html?project=p1', reports: 'report.html?project=p1',
  });
  assert.deepEqual(navUrls(null), { dashboard: 'index.html', projects: 'project.html', findings: 'findings.html', reports: 'report.html' });
});

test('a screen shows the project its URL names; only the Dashboard keeps the last choice', () => {
  assert.equal(resolveSelection('dashboard', '', 'p1'), 'p1');
  assert.equal(resolveSelection('dashboard', '', null), null);
  assert.equal(resolveSelection('findings', '', 'p1'), null);
  assert.equal(resolveSelection('plan', 'p2', 'p1'), 'p2');
});

test('picking a project keeps the step; from the Dashboard it starts at Setup', () => {
  assert.equal(pickUrl('dashboard', null, 'p1'), 'project.html?id=p1');
  assert.equal(pickUrl('project', null, 'p1'), 'project.html?id=p1');
  assert.equal(pickUrl('findings', 'findings', 'p2'), 'findings.html?project=p2');
  assert.equal(pickUrl('report', 'report', 'p2'), 'report.html?project=p2');
});

test('"All projects" opens the list of the same screen', () => {
  assert.equal(pickUrl('findings', 'findings', null), 'findings.html');
  assert.equal(pickUrl('plan', 'plan', null), 'project.html');
  assert.equal(pickUrl('dashboard', null, null), 'index.html');
  assert.equal(listUrl('report'), 'report.html');
});

test('progress: nothing is done without a project', () => {
  assert.deepEqual(stepProgress({}), { setup: false, plan: false, findings: false, report: false });
});

test('progress: setup is done once the project left status setup', () => {
  assert.equal(stepProgress({ project: { status: 'setup' } }).setup, false);
  for (const status of ['active', 'on_hold', 'closed']) assert.equal(stepProgress({ project: { status } }).setup, true);
});

test('progress: plan needs a finished test run; findings also need nothing awaiting', () => {
  const project = { status: 'active', reports: [] };
  assert.deepEqual(stepProgress({ project, testRunDone: false, awaiting: 0 }), { setup: true, plan: false, findings: false, report: false });
  assert.equal(stepProgress({ project, testRunDone: true, awaiting: 2 }).findings, false);
  assert.equal(stepProgress({ project, testRunDone: true, awaiting: Infinity }).findings, false);
  assert.equal(stepProgress({ project, testRunDone: true, awaiting: 0 }).findings, true);
});

test('progress: report is done only when the latest version is approved', () => {
  const p = (reports) => ({ status: 'active', reports });
  assert.equal(stepProgress({ project: p([{ version: 1, status: 'approved' }]) }).report, true);
  assert.equal(stepProgress({ project: p([{ version: 1, status: 'approved' }, { version: 2, status: 'draft' }]) }).report, false);
  assert.equal(stepProgress({ project: p([]) }).report, false);
});

test('menu groups projects by client; closed projects go last', () => {
  const groups = groupProjects([
    { id: '1', name: 'Web', status: 'active', client: { name: 'Zeta' } },
    { id: '2', name: 'Api', status: 'closed', client: { name: 'Alpha' } },
    { id: '3', name: 'Booking', status: 'active', client: { name: 'Alpha' } },
    { id: '4', name: 'Loose', status: 'setup', client: {} },
  ], 'No client');
  assert.deepEqual(groups.map((g) => g.client), ['Alpha', 'No client', 'Zeta']);
  assert.deepEqual(groups[0].projects.map((p) => p.id), ['3', '2']);
});
