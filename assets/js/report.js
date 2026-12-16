// F10 Report: build a report version, preview it, approve it, and ask the runner for its PDF.
// report.html            -> list of projects and their latest report version (?status=draft filters)
// report.html?project=ID -> one project's report (&v=N opens a version)
import { supabase, boot, loadRunner, el, icon, fmtTime, toast, params, t } from './ui.js';
import {
  SECTION_KEYS, buildSnapshot, draftSections, latestVersion, latestApproved, newDraft,
  approveBlock, approvePatch, replaceVersion, exportBlock, renderContent, pdfRunFor, pdfUpdates, pdfState,
  pickShots,
} from './report-logic.js';
import { initFlowBar, refreshFlow } from './flowbar.js';

const $ = (id) => document.getElementById(id);
const SIGNED_URL_SECONDS = 300;
const POLL_MS = 5000;
const SHOTS_PER_FINDING = 2;   // as many as the runner embeds in the PDF

// The sections, in the order of DESIGN.md. "text" is written by the operator, "data" comes from the snapshot.
const SECTIONS = [
  { id: 'scope', src: 'text' }, { id: 'exclusions', src: 'text' }, { id: 'summary', src: 'data' },
  { id: 'coverage', src: 'data' }, { id: 'findings', src: 'data' }, { id: 'fixed', src: 'data', ifData: true },
  { id: 'clusters', src: 'off' },
  { id: 'risks', src: 'text' }, { id: 'recommendations', src: 'text' }, { id: 'untested', src: 'data' },
];

let session = null;
let runner = { state: 'unknown' };
let project = null;       // the row, incl. reports and updated_at
let runs = [];            // this project's runs (test runs and PDF requests)
let findings = [];
let catalog = [];
let work = null;          // the version on screen (a copy while it is a draft)
let dirty = false;
let current = 'scope';
let busy = false;
let images = {};          // "<finding id>/<evidence id>" -> signed URL, for the preview
let frameReady = false;
let pollTimer = null;

// ---------------------------------------------------------------- pills
const REPORT_PILL = { draft: ['warn', 'clock'], approved: ['ok', 'check'] };
function rpill(status, label) {
  const [cls, ic] = REPORT_PILL[status] || ['idle', 'dot'];
  return el('span', { class: `pill ${cls}` }, el('span', { class: 'dot' }), icon(ic), el('span', {}, label ?? t(`rp.st.${status}`)));
}

// ---------------------------------------------------------------- list view
async function showList() {
  $('list-view').hidden = false;
  const onlyDrafts = params.get('status') === 'draft';
  const { data, error } = await supabase.from('projects').select('id, name, client, reports, updated_at').order('name');
  if (error) { $('list-error').textContent = t('common.error', { msg: error.message }); return; }
  let rows = (data || []).map((p) => ({ p, last: latestVersion(p.reports), ok: latestApproved(p.reports) }));
  if (onlyDrafts) rows = rows.filter((r) => r.last?.status === 'draft');
  $('list-filter').hidden = !onlyDrafts;
  $('list-filter').textContent = t('rp.filterDrafts');
  $('list-empty').hidden = rows.length > 0;
  $('list-rows').replaceChildren(...rows.map(({ p, last, ok }) => {
    const tr = el('tr', { class: 'click', tabindex: '0' },
      el('td', {}, el('a', { href: `report.html?project=${p.id}` }, p.name)),
      el('td', { class: 'muted' }, p.client?.name || '–'),
      el('td', { class: 'mono' }, last ? `v${last.version}` : '–'),
      el('td', {}, last ? rpill(last.status) : el('span', { class: 'muted' }, t('rp.noReport'))),
      el('td', { class: 'muted' }, last ? fmtTime(last.updated_at || last.created_at) : '–'),
      el('td', { class: 'muted' }, ok ? `v${ok.version} · ${fmtTime(ok.approved_at, { dateStyle: 'short' })}` : '–'));
    const go = () => { location.href = `report.html?project=${p.id}`; };
    tr.addEventListener('click', (e) => { if (e.target.tagName !== 'A') go(); });
    tr.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
    return tr;
  }));
}

// ---------------------------------------------------------------- data
async function loadProject() {
  const id = params.get('project');
  const [p, r, f, c] = await Promise.all([
    supabase.from('projects').select('*').eq('id', id).maybeSingle(),
    supabase.from('runs')
      .select('id, kind, status, plan_version, build, summary, results, payload, output, error, started_at, finished_at, created_at')
      .eq('project_id', id).in('kind', ['test_run', 'retest', 'report_pdf']).order('created_at'),
    supabase.from('findings').select('*').eq('project_id', id),
    fetch('catalog/methodologies.json').then((x) => x.json()).catch(() => ({ methodologies: [] })),
  ]);
  const err = p.error || r.error || f.error;
  if (err) throw err;
  if (!p.data) throw new Error(t('rp.notFound'));
  project = p.data;
  runs = r.data || [];
  findings = f.data || [];
  catalog = c.methodologies || [];
}

const reports = () => project?.reports || [];
const pdfRuns = () => runs.filter((x) => x.kind === 'report_pdf');

// Picks the version to show (?v=N, else the latest) and makes a working copy of it.
function pickVersion() {
  const wanted = Number(params.get('v'));
  const v = reports().find((x) => x.version === wanted) || latestVersion(reports());
  work = v ? structuredClone(v) : null;
  dirty = false;
  // A draft opened without data gets its snapshot (and, if empty, a first text) now; Save keeps it.
  if (work && work.status === 'draft' && !work.snapshot) {
    work.snapshot = buildSnapshot(project, runs, findings, catalog);
    const empty = SECTION_KEYS.every((k) => !String(work.sections?.[k] || '').trim());
    if (empty) work.sections = { ...work.sections, ...draftSections(project, work.snapshot, work.language) };
    dirty = true;
  }
}

// One write of projects.reports. updated_at must still match what we loaded, so a change made
// meanwhile (another tab, the PDF sync) is never overwritten.
async function writeReports(next, okMsg) {
  if (busy) return false;
  busy = true;
  renderActions();
  try {
    const { data, error } = await supabase.from('projects').update({ reports: next })
      .eq('id', project.id).eq('updated_at', project.updated_at).select('*');
    if (error) { toast(t('common.error', { msg: error.message }), 'bad'); return false; }
    if (!data || !data.length) {
      toast(t('rp.conflict'), 'bad');
      await loadProject();
      pickVersion();
      renderAll();
      return false;
    }
    project = data[0];
    if (okMsg) toast(okMsg);
    return true;
  } finally {
    busy = false;
    renderActions();
  }
}

function openVersion(v) {
  const url = new URL(location.href);
  url.searchParams.set('v', String(v));
  history.replaceState(null, '', url);
  params.set('v', String(v));
  pickVersion();
  renderAll();
}

// ---------------------------------------------------------------- actions
async function onSave() {
  if (!work || work.status !== 'draft') return;
  const next = { ...work, updated_at: new Date().toISOString() };
  if (await writeReports(replaceVersion(reports(), next), t('rp.saved'))) {
    work = structuredClone(next);
    dirty = false;
    renderAll();
  }
}

async function onNew(from = null) {
  // A first draft takes the project's report language (English by default); Edit keeps the version's.
  const draft = newDraft(reports(), { actor: session.user.email, from, language: project.report_language || 'en' });
  draft.snapshot = buildSnapshot(project, runs, findings, catalog);
  if (!from) draft.sections = { ...draft.sections, ...draftSections(project, draft.snapshot, draft.language) };
  if (await writeReports([...reports(), draft], t('rp.created', { v: draft.version }))) openVersion(draft.version);
}

function onRefresh() {
  if (!work || work.status !== 'draft') return;
  work.snapshot = buildSnapshot(project, runs, findings, catalog);
  dirty = true;
  loadImages().then(sendPreview);
  renderAll();
  toast(t('rp.refreshed'));
}

function onApprove() {
  const why = approveBlock(work, { dirty });
  if (why) { toast(t(`rp.block.${why}`), 'bad'); return; }
  $('ap-text').textContent = t('rp.approveText', { v: work.version, n: work.snapshot.findings.length });
  $('approve-dialog').showModal();
}

async function doApprove() {
  const next = approvePatch(work, session.user.email);
  if (await writeReports(replaceVersion(reports(), next), t('rp.approved', { v: next.version }))) {
    work = structuredClone(next);
    dirty = false;
    renderAll();
    refreshFlow();
  }
}

async function onExport() {
  const why = exportBlock(work, pdfRuns());
  if (why) { toast(t(`rp.block.${why}`), 'bad'); return; }
  const { data, error } = await supabase.from('runs').insert({
    owner_id: session.user.id, project_id: project.id, kind: 'report_pdf', status: 'queued',
    payload: { report_version: work.version },
  }).select('id, kind, status, payload, output, error, created_at').single();
  if (error) { toast(t('common.error', { msg: error.message }), 'bad'); return; }
  runs.push(data);
  toast(t('rp.queued'));
  renderPdf();
  renderActions();
  startPolling();
}

async function onDownload(path) {
  const { data, error } = await supabase.storage.from('reports').createSignedUrl(path, SIGNED_URL_SECONDS, { download: true });
  if (error) { toast(t('common.error', { msg: error.message }), 'bad'); return; }
  location.href = data.signedUrl;
}

// ---------------------------------------------------------------- PDF requests
// The runner may not write projects, so the screen copies a finished PDF's path into the version.
async function syncPdf() {
  const ups = pdfUpdates(reports(), runs);
  if (!ups.length) return;
  let next = reports();
  for (const u of ups) next = replaceVersion(next, u);
  if (await writeReports(next)) {
    const mine = ups.find((u) => u.version === work?.version);
    if (mine && !dirty) work = structuredClone(mine);
  }
}

async function poll() {
  const { data } = await supabase.from('runs').select('id, kind, status, payload, output, error, created_at')
    .eq('project_id', project.id).eq('kind', 'report_pdf').order('created_at');
  if (data) runs = [...runs.filter((x) => x.kind !== 'report_pdf'), ...data];
  runner = await loadRunner();
  await syncPdf();
  renderPdf();
  renderVersions();
  renderActions();
  if (!pdfRuns().some((x) => ['queued', 'running'].includes(x.status))) stopPolling();
}
function startPolling() { if (!pollTimer) pollTimer = setInterval(poll, POLL_MS); }
function stopPolling() { clearInterval(pollTimer); pollTimer = null; }

// ---------------------------------------------------------------- preview
// Signed URLs for the first screenshots of each finding, like the ones the runner embeds.
async function loadImages() {
  images = {};
  const want = [];
  for (const f of work?.snapshot?.findings || []) {
    for (const e of pickShots(f.evidence, SHOTS_PER_FINDING)) {
      want.push({ key: `${f.id}/${e.id}`, path: e.path });
    }
  }
  if (!want.length) return;
  const { data } = await supabase.storage.from('evidence').createSignedUrls(want.map((w) => w.path), SIGNED_URL_SECONDS);
  (data || []).forEach((d, i) => { if (d.signedUrl) images[want[i].key] = d.signedUrl; });
}

function sendPreview() {
  if (!frameReady || !work) return;
  const scrollTo = `sec-${current}`;
  $('preview').contentWindow.postMessage({ type: 'reprova-report', content: renderContent(work), images, scrollTo }, location.origin);
}

let previewTimer = null;
function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(sendPreview, 200);
}

// ---------------------------------------------------------------- render
function renderHead() {
  $('crumb-project').textContent = project.name;
  $('crumb-project').href = `project.html?id=${project.id}`;
  document.title = `Reprova · ${t('rp.title')} · ${project.name}`;
  const tag = $('rp-tag');
  tag.replaceChildren(work
    ? rpill(work.status, `v${work.version} · ${t(`rp.st.${work.status}`)}${dirty ? ` · ${t('rp.unsaved')}` : ''}`)
    : el('span', { class: 'tag' }, t('rp.noReport')));
}

function renderActions() {
  const draft = work?.status === 'draft';
  const approved = work?.status === 'approved';
  const newer = latestVersion(reports());
  $('btn-new').hidden = !!work;
  // Edit on an approved version makes a new draft, unless a newer draft already exists.
  $('btn-edit').hidden = !approved || (newer && newer.version > work.version && newer.status === 'draft');
  $('btn-save').hidden = !draft;
  $('btn-approve').hidden = !draft;
  $('btn-export').hidden = !approved;
  $('btn-save').disabled = busy || !dirty;
  $('btn-approve').disabled = busy;
  $('btn-export').disabled = busy || exportBlock(work, pdfRuns()) === 'already_queued';
  ['btn-new', 'btn-edit'].forEach((id) => { $(id).disabled = busy; });
  const why = draft ? approveBlock(work, { dirty }) : null;
  $('rp-why').hidden = !why || why === 'unsaved';
  $('rp-why').textContent = why ? t(`rp.block.${why}`) : '';
}

function renderSections() {
  // "Fixed since last report" is listed only when the snapshot has something in it (Milestone 6).
  const shown = SECTIONS.filter((s) => !s.ifData || (work?.snapshot?.[s.id] || []).length);
  if (!shown.some((s) => s.id === current)) current = 'scope';
  $('sections').replaceChildren(...shown.map((s) => {
    const b = el('button', { type: 'button', 'aria-current': String(s.id === current), disabled: s.src === 'off' },
      el('span', {}, t(`rp.sec.${s.id}`)),
      s.src === 'data' ? el('span', { class: 'src' }, t('rp.fromData')) : null,
      s.src === 'off' ? el('span', { class: 'src' }, t('rp.later')) : null);
    if (s.src === 'off') b.title = t('rp.clustersTip');
    b.addEventListener('click', () => { current = s.id; renderSections(); renderEditor(); sendPreview(); });
    return el('li', {}, b);
  }));
}

function renderEditor() {
  const s = SECTIONS.find((x) => x.id === current);
  const text = s?.src === 'text';
  $('editor').hidden = !work || !text;
  $('data-note').hidden = !work || s?.src !== 'data';
  if (!work) return;
  const draft = work.status === 'draft';
  if (text) {
    $('ed-label').textContent = t(`rp.sec.${current}`);
    $('ed-text').value = work.sections?.[current] || '';
    $('ed-text').dir = work.language === 'he' ? 'rtl' : 'ltr';   // the text is written in the report's language
    $('ed-text').disabled = !draft;
    $('ed-hint').textContent = draft ? t('rp.edHint') : t('rp.locked');
  } else {
    const snap = work.snapshot;
    $('data-text').textContent = snap
      ? t('rp.dataFrom', { at: fmtTime(snap.generated_at), n: (snap.findings || []).length, runs: (snap.runs || []).length })
      : t('rp.noData');
    $('btn-refresh').hidden = !draft;
  }
}

function renderOptions() {
  const locked = !work || work.status !== 'draft';
  $('opt-lang').value = work?.language === 'he' ? 'he' : 'en';
  $('opt-lang').disabled = locked;
  $('opt-fix').checked = !!work?.include_fix_prompts;
  $('opt-fix').disabled = locked;
}

function renderVersions() {
  const list = [...reports()].sort((a, b) => b.version - a.version);
  $('versions').replaceChildren(...list.map((r) => {
    const tr = el('tr', { class: `click${r.version === work?.version ? ' on' : ''}`, tabindex: '0' },
      el('td', { class: 'mono' }, `v${r.version}`),
      el('td', {}, rpill(r.status)),
      el('td', { class: 'muted', title: r.approved_by || '' }, r.approved_at ? fmtTime(r.approved_at, { dateStyle: 'short' }) : '–'));
    const go = () => {
      if (dirty && !confirm(t('rp.leaveUnsaved'))) return;
      openVersion(r.version);
    };
    tr.addEventListener('click', go);
    tr.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
    return tr;
  }));
  if (!list.length) $('versions').replaceChildren(el('tr', {}, el('td', { colspan: '3', class: 'muted' }, t('rp.noReport'))));
}

// The PDF box is about the latest approved version (the one the client gets), or the one on screen if it is approved.
function renderPdf() {
  const box = $('pdf-box');
  const target = work?.status === 'approved' ? work : latestApproved(reports());
  if (!target) { box.replaceChildren(el('p', { class: 'muted', style: 'margin:0' }, t('rp.pdfNeedsApproval'))); return; }
  const saved = reports().find((r) => r.version === target.version) || target;
  const run = pdfRunFor(pdfRuns(), target.version);
  const state = pdfState(saved, run, runner.state === 'online');
  const STATE = {
    none: ['idle', 'dot'], queued: ['idle', 'clock'], waiting: ['warn', 'clock'], running: ['info', 'spin'],
    ready: ['ok', 'check'], error: ['bad', 'alert'],
  };
  const [cls, ic] = STATE[state];
  const row = el('div', { class: 'pdf-row' }, el('span', { class: 'mono' }, `v${target.version}`),
    el('span', { class: `pill ${cls}` }, el('span', { class: 'dot' }), icon(ic), el('span', {}, t(`rp.pdf.${state}`))));
  const parts = [row];
  if (state === 'error' && run?.error) parts.push(el('p', { class: 'fnote err', style: 'margin:0' }, run.error));
  const path = saved.pdf_path || (run?.status === 'done' ? run.output?.pdf_path : null);
  if (path) {
    parts.push(el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => onDownload(path) }, t('rp.download')));
    if (run?.finished_at || saved.pdf_run_id) parts.push(el('p', { class: 'muted', style: 'margin:0;font-size:12px' }, path.split('/').pop()));
  }
  box.replaceChildren(...parts);
}

function renderAll() {
  renderHead();
  renderActions();
  renderSections();
  renderEditor();
  renderOptions();
  renderVersions();
  renderPdf();
  schedulePreview();
}

// ---------------------------------------------------------------- wiring
function wire() {
  $('ed-text').addEventListener('input', () => {
    if (!work || work.status !== 'draft') return;
    work.sections = { ...work.sections, [current]: $('ed-text').value };
    if (!dirty) { dirty = true; renderHead(); renderActions(); }
    $('btn-save').disabled = busy;
    schedulePreview();
  });
  $('opt-lang').addEventListener('change', () => {
    if (!work || work.status !== 'draft') return;
    work.language = $('opt-lang').value === 'he' ? 'he' : 'en';
    dirty = true;
    $('ed-text').dir = work.language === 'he' ? 'rtl' : 'ltr';
    renderHead(); renderActions(); schedulePreview();
  });
  $('opt-fix').addEventListener('change', () => {
    if (!work || work.status !== 'draft') return;
    work.include_fix_prompts = $('opt-fix').checked;
    dirty = true;
    renderHead(); renderActions(); schedulePreview();
  });
  $('btn-save').addEventListener('click', onSave);
  $('btn-new').addEventListener('click', () => onNew());
  $('btn-edit').addEventListener('click', () => onNew(work));
  $('btn-approve').addEventListener('click', onApprove);
  $('btn-export').addEventListener('click', onExport);
  $('btn-refresh').addEventListener('click', onRefresh);
  $('approve-dialog').addEventListener('close', () => { if ($('approve-dialog').returnValue === 'ok') doApprove(); });
  // The template may finish loading before this script listens, so check it directly as well.
  const ready = () => { frameReady = true; sendPreview(); };
  window.addEventListener('message', (e) => {
    if (e.origin === location.origin && e.data?.type === 'reprova-report-ready') ready();
  });
  $('preview').addEventListener('load', ready);
  if ($('preview').contentWindow?.ReprovaReport) frameReady = true;
  window.addEventListener('beforeunload', (e) => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });
  document.addEventListener('langchange', () => { if (project) renderAll(); });
}

async function main() {
  session = await boot();
  if (!session) return;
  initFlowBar({ page: 'report', step: 'report', projectId: params.get('project') || '' });
  runner = await loadRunner();
  if (!params.get('project')) { await showList(); return; }
  $('report-view').hidden = false;
  wire();
  try {
    await loadProject();
  } catch (err) {
    $('page-error').textContent = t('common.error', { msg: err.message });
    return;
  }
  pickVersion();
  await syncPdf();
  await loadImages();
  renderAll();
  if (pdfRuns().some((x) => ['queued', 'running'].includes(x.status))) startPolling();
}

main();
