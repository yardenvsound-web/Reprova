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

function fillPicker(select) {
  const opt = (value, label, selected) => {
    const o = el('option', { value }, label);
    if (selected) o.selected = true;
    return o;
  };
  const items = [];
  if (state.isNew) items.push(opt('__new', t('flow.new'), true));
  items.push(opt('', t('flow.all'), !state.isNew && !state.selected));
  for (const g of groupProjects(state.projects, t('flow.noClient'))) {
    const group = el('optgroup', { label: g.client });
    for (const p of g.projects) {
      const label = p.status === 'closed' ? `${p.name} (${t('pstatus.closed')})` : p.name;
      group.append(opt(p.id, label, !state.isNew && p.id === state.selected));
    }
    items.push(group);
  }
  // while the list loads, the chosen project shows as "Loading…", never as its id; a project the
  // list does not have (deleted, no access) shows as its id
  if (state.selected && !state.projects.some((p) => p.id === state.selected)) {
    items.push(opt(state.selected, state.loaded ? state.selected : t('flow.loading'), true));
  }
  select.replaceChildren(...items);
  select.setAttribute('aria-label', t('flow.label'));
}

function picker() {
  const select = el('select', { id: 'flow-project', class: 'flow-select' });
  select.addEventListener('change', () => {
    if (select.value === '__new') return;
    window.location.href = pickUrl(state.page, state.step, select.value || null);
  });
  return el('label', { class: 'flow-pick' }, el('span', { class: 'visually-hidden flow-pick-label' }, t('flow.label')), select);
}

// One step: number and check live together in the circle, so a step turning done can
// transition (the check grows in, the line fills toward the next step) instead of being swapped.
function stepItem(step, i, enabled) {
  const mark = el('span', { class: 'flow-num', 'aria-hidden': 'true' }, el('span', { class: 'flow-n' }, String(i + 1)), icon('check', 16));
  const word = el('span', { class: 'flow-word' });
  const status = el('span', { class: 'flow-done' });
  const body = enabled ? el('a', {}, mark, word, status) : el('span', { 'aria-disabled': 'true' }, mark, word, status);
  return el('li', { class: 'flow-step', 'data-step': step }, body);
}

function paintSteps(nav) {
  nav.setAttribute('aria-label', t('flow.stepsLabel'));
  nav.querySelectorAll('.flow-step').forEach((li) => {
    const step = li.dataset.step;
    const current = step === state.step && Boolean(state.selected || (state.isNew && step === 'setup'));
    const done = Boolean(state.progress[step]);
    li.classList.toggle('current', current);
    li.classList.toggle('done', done);
    const body = li.firstElementChild;
    if (body.tagName === 'A') body.setAttribute('href', stepUrl(step, state.selected));
    if (current) body.setAttribute('aria-current', 'step'); else body.removeAttribute('aria-current');
    li.querySelector('.flow-word').textContent = t(`flow.step.${step}`);
    const status = li.querySelector('.flow-done');
    status.textContent = t('flow.done');
    status.hidden = !done;
  });
}

function steps() {
  const enabled = Boolean(state.selected);
  const list = el('ol', { class: 'flow-steps' }, STEPS.map((step, i) => stepItem(step, i, enabled)));
  return el('nav', { class: 'flow-nav', 'data-enabled': String(enabled) }, list);
}

// The bar sticks under the top bar; once content runs under it, it gets a soft edge shadow.
// Its height is shared (--flowbar-h) so other sticky parts (the report's section list) sit below it.
function watchBar(bar) {
  let ticking = false;
  const onScroll = () => {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(() => {
      bar.classList.toggle('is-stuck', bar.getBoundingClientRect().top <= 0 && window.scrollY > 0);
      ticking = false;
    });
  };
  window.addEventListener('scroll', onScroll, { passive: true });
  onScroll();
  const setHeight = () => document.documentElement.style.setProperty('--flowbar-h', `${bar.offsetHeight}px`);
  if ('ResizeObserver' in window) new ResizeObserver(setHeight).observe(bar);
  setHeight();
}

function render() {
  let bar = document.getElementById('flowbar');
  if (!bar) {
    bar = document.querySelector('header.top').insertAdjacentElement('afterend', el('div', { id: 'flowbar', class: 'flowbar' }));
    bar.append(picker());
    watchBar(bar);
  }
  fillPicker(bar.querySelector('#flow-project'));
  bar.querySelector('.flow-pick-label').textContent = t('flow.label');

  const showSteps = Boolean(state.selected) || state.isNew;
  let second = bar.children[1];
  if (showSteps) {
    // rebuild only when links appear or go (a project chosen or cleared); otherwise update in place
    if (!second || !second.matches('.flow-nav') || second.dataset.enabled !== String(Boolean(state.selected))) {
      const nav = steps();
      if (second) second.replaceWith(nav); else bar.append(nav);
      second = nav;
    }
    paintSteps(second);
  } else {
    const hint = el('span', { class: 'muted flow-hint' }, t('flow.hint'));
    if (second) second.replaceWith(hint); else bar.append(hint);
  }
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
