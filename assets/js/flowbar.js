// Project flow bar under the top bar: a project menu (grouped by client) and the steps
// Setup -> Test plan -> Findings -> Report, each with a mark when done. Rules: flow-logic.js.
import { supabase } from './supabase.js';
import { t } from './i18n.js';
import { el, icon } from './ui.js';
import { AWAITING } from './findings-logic.js';
import { STEPS, stepUrl, navUrls, resolveSelection, pickUrl, stepProgress, groupProjects } from './flow-logic.js';

// The last chosen project is a display preference (like the language), so localStorage is fine.
const KEY = 'reprova-project';
const readStored = () => { try { return localStorage.getItem(KEY); } catch { return null; } };
const writeStored = (id) => { try { if (id) localStorage.setItem(KEY, id); else localStorage.removeItem(KEY); } catch { /* ignore */ } };

const NAV = { 'nav.dashboard': 'dashboard', 'nav.projects': 'projects', 'nav.findings': 'findings', 'nav.reports': 'reports' };

let state = null; // { page, step, isNew, selected, projects, progress }

async function loadProgress(project) {
  if (!project) return stepProgress({});
  const [runs, waiting] = await Promise.all([
    supabase.from('runs').select('id').eq('project_id', project.id).eq('kind', 'test_run').eq('status', 'done').limit(1),
    supabase.from('findings').select('id', { count: 'exact', head: true }).eq('project_id', project.id).in('triage_status', AWAITING),
  ]);
  return stepProgress({
    project,
    testRunDone: !runs.error && (runs.data || []).length > 0,
    // a failed count is not "nothing waiting"
    awaiting: waiting.error ? Infinity : (waiting.count ?? 0),
  });
}

function updateNav() {
  const urls = navUrls(state.selected);
  document.querySelectorAll('header.top .nav a[data-i18n]').forEach((a) => {
    const key = NAV[a.dataset.i18n];
    if (key) a.setAttribute('href', urls[key]);
  });
}

function picker() {
  const select = el('select', { id: 'flow-project', class: 'flow-select', 'aria-label': t('flow.label') });
  const opt = (value, label, selected) => {
    const o = el('option', { value }, label);
    if (selected) o.selected = true;
    return o;
  };
  if (state.isNew) select.append(opt('__new', t('flow.new'), true));
  select.append(opt('', t('flow.all'), !state.isNew && !state.selected));
  for (const g of groupProjects(state.projects, t('flow.noClient'))) {
    const group = el('optgroup', { label: g.client });
    for (const p of g.projects) {
      const label = p.status === 'closed' ? `${p.name} (${t('pstatus.closed')})` : p.name;
      group.append(opt(p.id, label, !state.isNew && p.id === state.selected));
    }
    select.append(group);
  }
  // while the list loads, the chosen project shows as "Loading…", never as its id; a project the
  // list does not have (deleted, no access) shows as its id
  if (state.selected && !state.projects.some((p) => p.id === state.selected)) {
    select.append(opt(state.selected, state.loaded ? state.selected : t('flow.loading'), true));
  }
  select.addEventListener('change', () => {
    if (select.value === '__new') return;
    window.location.href = pickUrl(state.page, state.step, select.value || null);
  });
  return el('label', { class: 'flow-pick' }, el('span', { class: 'visually-hidden' }, t('flow.label')), select);
}

function steps() {
  const list = el('ol', { class: 'flow-steps' });
  STEPS.forEach((step, i) => {
    const current = step === state.step && (state.selected || (state.isNew && step === 'setup'));
    const done = Boolean(state.progress[step]);
    const enabled = Boolean(state.selected);
    const mark = el('span', { class: 'flow-num', 'aria-hidden': 'true' }, done ? icon('check', 16) : String(i + 1));
    const word = el('span', { class: 'flow-word' }, t(`flow.step.${step}`));
    const status = done ? el('span', { class: 'flow-done' }, t('flow.done')) : null;
    const cls = `flow-step${done ? ' done' : ''}${current ? ' current' : ''}`;
    const body = enabled
      ? el('a', { href: stepUrl(step, state.selected), 'aria-current': current ? 'step' : null }, mark, word, status)
      : el('span', { 'aria-disabled': 'true', 'aria-current': current ? 'step' : null }, mark, word, status);
    list.append(el('li', { class: cls }, body));
  });
  return el('nav', { class: 'flow-nav', 'aria-label': t('flow.stepsLabel') }, list);
}

function render() {
  const bar = document.getElementById('flowbar')
    || document.querySelector('header.top').insertAdjacentElement('afterend', el('div', { id: 'flowbar', class: 'flowbar' }));
  const showSteps = Boolean(state.selected) || state.isNew;
  bar.replaceChildren(picker(), showSteps ? steps() : el('span', { class: 'muted flow-hint' }, t('flow.hint')));
  updateNav();
}

// page: dashboard | project | plan | findings | report; step: the step this screen is (or null);
// projectId: the project the URL names ('' = all projects); isNew: the New Project form.
export async function initFlowBar({ page, step = null, projectId = '', isNew = false }) {
  const selected = isNew ? null : resolveSelection(page, projectId, readStored());
  if (page !== 'dashboard' && !isNew) writeStored(selected);
  state = { page, step, isNew, selected, projects: [], loaded: false, progress: stepProgress({}) };
  render();
  const { data } = await supabase.from('projects').select('id, name, status, client, reports');
  state.projects = data || [];
  state.loaded = true;
  state.progress = await loadProgress(state.projects.find((p) => p.id === selected));
  render();
  document.addEventListener('langchange', render);
}

// The Findings screen has its own project filter; keep the bar in step with it.
export async function setFlowProject(id) {
  if (!state || (id || null) === state.selected) return;
  state.selected = id || null;
  writeStored(state.selected);
  state.progress = stepProgress({});
  render();
  state.progress = await loadProgress(state.projects.find((p) => p.id === state.selected));
  render();
}

// After a save on a step screen (new status, approved report), the marks are refreshed.
export async function refreshFlow() {
  if (!state?.selected) return;
  const { data } = await supabase.from('projects').select('id, name, status, client, reports').eq('id', state.selected).maybeSingle();
  if (data) state.projects = state.projects.map((p) => (p.id === data.id ? data : p));
  state.progress = await loadProgress(data);
  render();
}
