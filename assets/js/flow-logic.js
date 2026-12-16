// Project flow (operator decision 17.12.2026): pick a client project in the header, then walk
// Setup -> Test plan -> Findings -> Report. Pure rules here (tested in tests/web/flow.test.js);
// the DOM part is flowbar.js.
import { latestVersion } from './report-logic.js';

export const STEPS = ['setup', 'plan', 'findings', 'report'];

// The screen of each step for one project. Every screen already took a project in its URL.
export function stepUrl(step, id) {
  const q = encodeURIComponent(id);
  switch (step) {
    case 'setup': return `project.html?id=${q}`;
    case 'plan': return `plan.html?id=${q}`;
    case 'findings': return `findings.html?project=${q}`;
    case 'report': return `report.html?project=${q}`;
    default: return 'index.html';
  }
}

// The same screen for all projects ("All projects" in the menu).
export function listUrl(page) {
  return { project: 'project.html', plan: 'project.html', findings: 'findings.html', report: 'report.html' }[page] || 'index.html';
}

// Top navigation: Projects, Findings and Reports follow the selected project; Dashboard stays global.
export function navUrls(id) {
  if (!id) return { dashboard: 'index.html', projects: 'project.html', findings: 'findings.html', reports: 'report.html' };
  return { dashboard: 'index.html', projects: stepUrl('setup', id), findings: stepUrl('findings', id), reports: stepUrl('report', id) };
}

// Which project a screen shows. A screen that shows one project says so in its URL; a list screen
// shows all projects (null). Only the Dashboard, which is always global, keeps the last choice.
export function resolveSelection(page, urlId, storedId) {
  if (page === 'dashboard') return storedId || null;
  return urlId || null;
}

// Where picking a project in the menu leads: the same step for the new project, or Setup
// when the current screen is not a step (Dashboard, project list). "All projects" -> the list.
export function pickUrl(page, step, id) {
  if (!id) return listUrl(page);
  if (page === 'dashboard') return stepUrl('setup', id);
  return stepUrl(step && STEPS.includes(step) ? step : 'setup', id);
}

// A step is done when:
//   setup    the project left status "setup" (active, on hold or closed)
//   plan     at least one test run finished (done)
//   findings a run finished and no finding of the project waits for a decision
//   report   the latest report version is approved
export function stepProgress({ project, testRunDone = false, awaiting = 0 } = {}) {
  if (!project) return { setup: false, plan: false, findings: false, report: false };
  return {
    setup: Boolean(project.status) && project.status !== 'setup',
    plan: Boolean(testRunDone),
    findings: Boolean(testRunDone) && awaiting === 0,
    report: latestVersion(project.reports)?.status === 'approved',
  };
}

// Menu options grouped by client, clients and projects by name; closed projects last in a group.
export function groupProjects(projects, noClient = '') {
  const groups = new Map();
  for (const p of projects || []) {
    const client = (p.client?.name || '').trim() || noClient;
    if (!groups.has(client)) groups.set(client, []);
    groups.get(client).push(p);
  }
  const byName = (a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' });
  return [...groups.entries()]
    .sort(([a], [b]) => byName(a, b))
    .map(([client, list]) => ({
      client,
      projects: list.sort((a, b) => ((a.status === 'closed') - (b.status === 'closed')) || byName(a.name || '', b.name || '')),
    }));
}
