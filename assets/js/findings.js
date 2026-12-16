// F09 Findings & Triage: list, details, and the operator's decisions (every one goes to audit_trail).
import { supabase, boot, loadRunner, el, icon, fmtTime, toast, params, t, aiOffTag } from './ui.js';
import { apply as applyI18n } from './i18n.js';
import {
  STATUSES, VERDICTS, SEVERITIES, PRIORITIES, ACTIONS,
  verdictOf, isExecutionError, verifyBlock, isPurged, aiOff, checkAction, actionPatch, fieldPatch,
  readFilters, writeFilters, matches, sortFindings, reproLabel, seenCount, confidencePct,
} from './findings-logic.js';
import {
  retestBlock, canRetest, openRetests, retestHistory, passedRetest, latestRetestFor, retestState, resultFor,
} from './retest-logic.js';
import { openRetest } from './retest-dialog.js';
import { initFlowBar, setFlowProject, refreshFlow } from './flowbar.js';

const $ = (id) => document.getElementById(id);
const SIGNED_URL_SECONDS = 300;
const RETEST_POLL_MS = 5000;
const RECENT_MS = 10 * 60 * 1000;   // a finished Retest stays on the finding this long; then only its history shows

let session = null;
let projects = new Map();   // id -> {id, name, targets}
let findings = [];
let filters = readFilters(params);
let selectedId = filters.id || null;
let pending = null;          // {action} while the dialog is open
let busy = false;
let retests = [];            // retest runs, newest first
let picked = new Set();      // findings ticked for a Retest together
let runnerOnline = false;
let pollTimer = null;

// verdict / status -> [pill class, icon]; the word comes from i18n
const VERDICT_PILL = {
  confirmed: ['bad', 'alert'], suspected: ['warn', 'help'], false_positive: ['idle', 'slash'],
  execution_error: ['err', 'zap'], manual: ['info', 'help'],
};
const STATUS_PILL = {
  pending: ['idle', 'clock'], needs_manual_triage: ['info', 'help'], verified: ['ok', 'check'],
  rejected: ['idle', 'x'], investigate: ['ai', 'spark'], duplicate: ['idle', 'copy'],
  deferred: ['idle', 'clock'], fixed: ['ok', 'check'],
};

function fpill([cls, ic], label) {
  return el('span', { class: `pill ${cls}` }, el('span', { class: 'dot' }), icon(ic), el('span', {}, label));
}
const verdictPill = (f) => fpill(VERDICT_PILL[verdictOf(f)], t(`verdict.${verdictOf(f)}`));
const statusPill = (s) => fpill(STATUS_PILL[s] || ['idle', 'dot'], t(`fstatus.${s}`));
const selected = () => findings.find((f) => f.id === selectedId) || null;

// ---------------------------------------------------------------- data
async function load() {
  const [p, f] = await Promise.all([
    supabase.from('projects').select('id, name, targets, test_plan, client').order('name'),
    supabase.from('findings').select('*, runs(id, build, created_at)').order('created_at', { ascending: false }),
    loadRetests(),
  ]);
  if (p.error || f.error) {
    $('page-error').textContent = t('common.error', { msg: (p.error || f.error).message });
    return;
  }
  $('page-error').textContent = '';
  projects = new Map((p.data || []).map((x) => [x.id, x]));
  findings = f.data || [];
  picked = new Set([...picked].filter((id) => canRetest(findings.find((x) => x.id === id), retests)));
}

async function loadRetests() {
  const { data, error } = await supabase.from('runs')
    .select('id, project_id, kind, status, payload, build, retest_of, output, error, created_at, finished_at')
    .eq('kind', 'retest').order('created_at', { ascending: false }).limit(200);
  if (!error) retests = data || [];
}

// While a Retest is open the screen checks every 5 seconds; when one finishes, the findings reload.
function schedulePoll() {
  clearTimeout(pollTimer);
  if (!openRetests(retests).length) return;
  pollTimer = setTimeout(async () => {
    const before = new Set(openRetests(retests).map((r) => r.id));
    runnerOnline = (await loadRunner()).state === 'online';
    await loadRetests();
    const finished = retests.some((r) => before.has(r.id) && !openRetests([r]).length);
    if (finished) await load();
    render();
    schedulePoll();
  }, RETEST_POLL_MS);
}

function startRetest(list) {
  openRetest({
    findings: list, projects, runs: retests, ownerId: session.user.id,
    onQueued: async (rows) => {
      retests = [...rows, ...retests];
      picked = new Set();
      render();
      schedulePoll();
    },
  });
}

// One decision = one update of the row. updated_at must still match what we showed,
// so a decision made meanwhile in another tab is never overwritten (and no audit line is lost).
async function save(f, patch, okMsg) {
  if (busy) return false;
  busy = true;
  try {
    const { data, error } = await supabase.from('findings').update(patch)
      .eq('id', f.id).eq('updated_at', f.updated_at)
      .select('*, runs(id, build, created_at)');
    if (error) { toast(t('common.error', { msg: error.message }), 'bad'); return false; }
    if (!data || data.length === 0) {
      toast(t('fd.conflict'), 'bad');
      await load();
      render();
      return false;
    }
    findings = findings.map((x) => (x.id === f.id ? data[0] : x));
    toast(okMsg);
    render();
    refreshFlow();
    return true;
  } finally {
    busy = false;
  }
}

// ---------------------------------------------------------------- filters
function option(value, label, current) {
  const o = el('option', { value }, label);
  if (value === current) o.selected = true;
  return o;
}

function renderFilters() {
  $('f-q').value = filters.q;
  $('f-project').replaceChildren(option('', t('fd.all'), filters.project),
    ...[...projects.values()].map((p) => option(p.id, p.name, filters.project)));
  $('f-verdict').replaceChildren(option('', t('fd.all'), filters.verdict),
    ...VERDICTS.map((v) => option(v, t(`verdict.${v}`), filters.verdict)));
  $('f-status').replaceChildren(option('', t('fd.all'), filters.status), option('awaiting', t('fd.awaiting'), filters.status),
    ...STATUSES.map((s) => option(s, t(`fstatus.${s}`), filters.status)));
  $('f-severity').replaceChildren(option('', t('fd.all'), filters.severity),
    ...SEVERITIES.map((s) => option(s, t(`prio.${s}`), filters.severity)), option('none', t('fd.notSet'), filters.severity));
}

function syncUrl() {
  history.replaceState(null, '', `findings.html${writeFilters({ ...filters, id: selectedId || '' })}`);
  // Build report opens the filtered project's report, or the list of reports.
  const proj = filters.project || selected()?.project_id;
  document.getElementById('to-report').href = proj ? `report.html?project=${proj}` : 'report.html';
}

function onFilter() {
  filters = { q: $('f-q').value.trim(), project: $('f-project').value, verdict: $('f-verdict').value,
    status: $('f-status').value, severity: $('f-severity').value };
  renderList();
  syncUrl();
  setFlowProject(filters.project);
}

// ---------------------------------------------------------------- list
function renderList() {
  const list = sortFindings(findings.filter((f) => matches(f, filters)));
  $('fd-count').textContent = t('fd.count', { n: list.length, total: findings.length });
  $('rows-empty').hidden = list.length > 0;
  $('rows').replaceChildren(...list.map((f) => {
    const on = f.id === selectedId;
    const tick = canRetest(f, retests) ? el('input', {
      type: 'checkbox', class: 'fpick', checked: picked.has(f.id), 'aria-label': t('rt.pick', { id: f.test_case_id }),
      onclick: (e) => e.stopPropagation(),
      onkeydown: (e) => e.stopPropagation(),
      onchange: (e) => { if (e.target.checked) picked.add(f.id); else picked.delete(f.id); renderPicked(); },
    }) : null;
    const li = el('li', { role: 'option', tabindex: '0', 'aria-selected': String(on), class: on ? 'on' : '' },
      el('div', { class: 'frow-top' }, tick, el('span', { class: 'mono' }, f.test_case_id), el('span', { class: 'ftitle' }, f.title)),
      el('div', { class: 'frow-meta' },
        el('span', { class: 'muted' }, projects.get(f.project_id)?.name || '–'),
        aiOff(projects.get(f.project_id)) ? aiOffTag() : null,
        el('span', { class: 'muted' }, '·'),
        el('span', { class: f.severity ? '' : 'muted' }, f.severity ? t(`prio.${f.severity}`) : t('fd.noSeverity')),
        el('span', { class: 'spacer' }),
        verdictPill(f), statusPill(f.triage_status)));
    const pick = () => { selectedId = f.id; syncUrl(); render(); $('detail').focus({ preventScroll: true }); };
    li.addEventListener('click', pick);
    li.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } });
    return li;
  }));
  renderPicked();
}

function renderPicked() {
  const btn = $('retest-picked');
  btn.hidden = picked.size === 0;
  btn.textContent = `↻ ${t('rt.selected', { n: picked.size })}`;
}

// ---------------------------------------------------------------- details
const section = (title, ...children) => el('section', { class: 'fsec' }, el('h3', {}, title), ...children);
const tag = (text, cls = '') => el('span', { class: `tag ${cls}` }, text);

function monoLine(f) {
  const run = f.runs;
  const build = run?.build?.version || run?.build?.commit || run?.build?.file_hash?.slice(0, 12) || '–';
  const target = (projects.get(f.project_id)?.targets || []).find((x) => x.id === f.target_id);
  const parts = [
    `fp ${f.fingerprint}`,
    `run ${f.run_id ? f.run_id.slice(0, 8) : '–'}`,
    `build ${build}`,
    `env ${target?.environment || '–'}`,
    t(seenCount(f) === 1 ? 'fd.seenOnce' : 'fd.seen', { n: seenCount(f) }),
  ];
  const repro = reproLabel(f);
  if (repro) parts.push(`repro ${repro}`);
  return el('p', { class: 'mono fmono' }, parts.join('  ·  '));
}

async function signedUrl(path) {
  const { data, error } = await supabase.storage.from('evidence').createSignedUrl(path, SIGNED_URL_SECONDS);
  return error ? null : data.signedUrl;
}

function evidenceItem(ev) {
  const name = ev.path.split('/').pop();
  if (isPurged(ev)) {   // F37: deleted by the retention policy, no link to a missing file
    return el('div', { class: 'fev purged' }, el('div', { class: 'fev-head' },
      el('span', { class: 'mono' }, ev.id), el('span', { class: 'tag' }, t(`evkind.${ev.kind}`)),
      el('span', { class: 'mono muted' }, name)),
      el('p', { class: 'muted', style: 'margin:4px 0 0' }, t('ev.purged', { date: fmtTime(ev.purged_at, { dateStyle: 'medium' }) })));
  }
  const box = el('div', { class: 'fev' }, el('div', { class: 'fev-head' },
    el('span', { class: 'mono' }, ev.id), el('span', { class: 'tag' }, t(`evkind.${ev.kind}`)),
    el('button', { type: 'button', class: 'btn-link mono', onclick: async () => {
      const url = await signedUrl(ev.path);
      if (url) window.open(url, '_blank', 'noopener'); else toast(t('fd.evMissing', { name }), 'bad');
    } }, name)));
  if (ev.kind === 'screenshot') {
    const holder = el('div', { class: 'fev-img muted' }, t('common.loading'));
    box.append(holder);
    signedUrl(ev.path).then((url) => {
      if (!url) { holder.textContent = t('fd.evMissing', { name }); return; }
      const img = el('img', { src: url, alt: t('fd.screenshotAlt', { id: ev.id }), loading: 'lazy' });
      img.addEventListener('error', () => { holder.textContent = t('fd.evMissing', { name }); });
      holder.replaceChildren(img);
    });
  }
  return box;
}

function actionButtons(f) {
  const block = verifyBlock(f);
  const btn = (action, cls, label, extra = {}) => el('button', {
    type: 'button', class: `btn btn-sm ${cls}`, 'data-action': action, onclick: () => startAction(f, action), ...extra,
  }, label);
  const verify = isExecutionError(f) ? null
    : btn('verify', 'btn-primary', t('fd.act.verify'), block ? { disabled: true, title: t(`fd.block.${block}`), 'aria-describedby': 'verify-why' } : {});
  const sameStatus = (a) => f.triage_status === ACTIONS[a];
  return el('div', { class: 'stack', style: 'gap:8px' },
    el('div', { class: 'row' },
      verify,
      btn('reject', 'btn-danger', t('fd.act.reject'), sameStatus('reject') ? { disabled: true } : {}),
      btn('investigate', 'btn-ai', `✦ ${t('fd.act.investigate')}`, sameStatus('investigate') ? { disabled: true } : {}),
      btn('duplicate', 'btn-secondary', t('fd.act.duplicate')),
      btn('defer', 'btn-secondary', t('fd.act.defer'), sameStatus('defer') ? { disabled: true } : {}),
      retestButton(f)),
    block && !isExecutionError(f) && block !== 'already'
      ? el('p', { id: 'verify-why', class: 'hint-warn' }, `⚠ ${t(`fd.block.${block}`)}`) : null);
}

function retestButton(f) {
  const why = retestBlock(f, retests);
  return el('button', {
    type: 'button', class: 'btn btn-sm btn-secondary', 'data-action': 'retest',
    disabled: Boolean(why), title: why ? t(`rt.err.${why}`) : t('rt.tip'),
    onclick: () => startRetest([f]),
  }, `↻ ${t('fd.act.retest')}`);
}

const runLink = (f, runId) => el('a', { class: 'mono', href: `plan.html?id=${f.project_id}&run=${runId}` }, String(runId).slice(0, 8));

// The latest Retest request for this finding while it is open or just finished.
function retestStatus(f) {
  const run = latestRetestFor(f.id, retests);
  const state = retestState(run, runnerOnline);
  if (!state) return null;
  const open = openRetests([run]).length > 0;
  if (!open && Date.now() - Date.parse(run.finished_at || run.created_at) > RECENT_MS) return null;
  const res = state === 'done' ? resultFor(run, f.id) : null;
  const text = res ? t(`rt.result.${res.result}`) : t(`rt.state.${state}`);
  const cls = res?.result === 'passed' ? 'ok' : res?.result === 'still_failing' || state === 'error' ? 'bad' : 'info';
  return el('p', { class: `fnote ${cls}`, role: 'status' }, `↻ ${t('rt.status', { build: run.build?.version || '–' })} `,
    el('strong', {}, text), ' · ', runLink(f, run.id),
    res?.reason ? el('span', { class: 'muted' }, ` · ${res.reason}`) : null,
    state === 'done' && !run.output?.retest?.applied ? el('span', { class: 'muted' }, ` · ${t('rt.notApplied')}`) : null);
}

function retestSection(f) {
  const rows = retestHistory(f);
  if (!rows.length) return null;
  return section(t('rt.history'), el('table', { class: 'rt-hist' },
    el('thead', {}, el('tr', {}, el('th', {}, t('rt.col.at')), el('th', {}, t('rt.col.build')), el('th', {}, t('rt.col.result')),
      el('th', {}, t('rt.col.attempts')), el('th', {}, t('rt.col.run')))),
    el('tbody', {}, rows.map((l) => el('tr', {},
      el('td', {}, fmtTime(l.at)), el('td', { class: 'mono' }, l.build || '–'),
      el('td', {}, fpill(l.result === 'passed' ? ['ok', 'check'] : l.result === 'still_failing' ? ['bad', 'alert'] : ['idle', 'help'], t(`rt.result.${l.result}`))),
      el('td', { class: 'num' }, `${l.failures ?? 0}/${l.attempts ?? 0}`),
      el('td', {}, runLink(f, l.run_id)))))));
}

function fixedNote(f) {
  if (f.triage_status !== 'fixed') return null;
  const pass = passedRetest(f);
  return el('p', { class: 'fnote ok' }, fpill(['ok', 'check'], t('rt.fixedVerified')), ' ',
    pass ? t('rt.fixedOn', { build: pass.build || '–', at: fmtTime(pass.at) }) : '', ' ',
    f.run_id ? [t('rt.original'), ' ', runLink(f, f.run_id)] : null,
    pass ? [' · ', t('rt.passedRun'), ' ', runLink(f, pass.run_id)] : null);
}

function fieldSelect(f, field, values, labelKey) {
  const id = `fd-${field}`;
  const sel = el('select', { id },
    el('option', { value: '' }, t('fd.notSet')),
    ...values.map((v) => { const o = el('option', { value: v }, field === 'severity' ? t(`prio.${v}`) : v.toUpperCase()); if (f[field] === v) o.selected = true; return o; }));
  sel.addEventListener('change', async () => {
    const ok = await save(f, fieldPatch(f, field, sel.value, session.user.email), t('fd.saved'));
    if (!ok) sel.value = f[field] || '';
  });
  return el('div', { class: 'field' }, el('label', { for: id }, t(labelKey)), sel);
}

function auditList(f) {
  const rows = [...(f.audit_trail || [])].reverse();
  if (!rows.length) return el('p', { class: 'muted' }, t('fd.noAudit'));
  return el('ol', { class: 'faudit' }, rows.map((a) => el('li', {},
    el('span', { class: 'muted' }, fmtTime(a.at)), ' ',
    el('strong', {}, a.actor || '–'), ' ',
    el('span', {}, t(`audit.${a.action}`) === `audit.${a.action}` ? a.action : t(`audit.${a.action}`)),
    a.from !== undefined || a.to ? el('span', { class: 'mono muted' }, ` ${a.from ?? '–'} → ${a.to ?? '–'}`) : null,
    a.note ? el('div', { class: 'muted' }, `“${a.note}”`) : null)));
}

function renderDetail() {
  const f = selected();
  $('detail-empty').hidden = Boolean(f);
  const body = $('detail-body');
  body.hidden = !f;
  if (!f) { body.replaceChildren(); return; }

  const v = f.ai_verdict || {};
  const verdict = verdictOf(f);
  const conf = confidencePct(f);
  const fromAI = verdict !== 'manual' && v.model !== 'code';
  const noAI = aiOff(projects.get(f.project_id));
  const steps = Array.isArray(f.repro?.steps) ? f.repro.steps : [];
  const evidence = Array.isArray(f.repro?.evidence) ? f.repro.evidence.filter((e) => e && e.path) : [];
  const dupOf = f.duplicate_of ? findings.find((x) => x.id === f.duplicate_of) : null;

  body.replaceChildren(...[
    el('div', { class: 'fhead' },
      el('div', {}, el('span', { class: 'mono muted' }, f.test_case_id), el('h2', { class: 'ftitle-lg' }, f.title)),
      el('div', { class: 'row' }, noAI ? aiOffTag() : null, verdictPill(f), conf !== null && fromAI ? tag(t('fd.confidence', { n: conf })) : null,
        statusPill(f.triage_status))),
    monoLine(f),
    fixedNote(f),
    retestStatus(f),
    isExecutionError(f) ? el('p', { class: 'fnote err' }, `⚡ ${t('fd.execNote')}`) : null,
    verdict === 'manual' ? el('p', { class: 'fnote info' }, t(noAI ? 'ai.offNote' : 'fd.manualNote')) : null,
    v.unverified ? el('p', { class: 'fnote warn' }, `⚠ ${t('fd.unverified')}`) : null,
    dupOf ? el('p', { class: 'fnote' }, t('fd.isDup'), ' ', el('a', { href: `findings.html?id=${dupOf.id}` }, `${dupOf.test_case_id} · ${dupOf.title}`)) : null,

    el('div', { class: 'grid cols-2' },
      section(t('fd.expected'), el('p', { class: 'fbox' }, f.expected || '–')),
      section(t('fd.actual'), el('p', { class: 'fbox bad' }, f.actual || '–'))),

    fromAI ? el('section', { class: 'ai-card' },
      el('div', { class: 'ai-label' }, `✦ ${t('fd.aiLabel')}`),
      el('p', {}, v.reasoning || ''),
      el('p', { class: 'mono muted', style: 'margin:0' }, `${v.model || ''} · ${v.prompt_version || ''}${(v.evidence_refs || []).length ? ` · refs ${v.evidence_refs.join(', ')}` : ''}`)) : null,

    section(t('fd.steps'), tag(t('fd.derived')),
      steps.length ? el('ol', { class: 'fsteps' }, steps.map((s) => el('li', {}, typeof s === 'string' ? s : JSON.stringify(s))))
        : el('p', { class: 'muted' }, '–')),

    v.root_cause?.text ? section(t('fd.rootCause'), v.root_cause.is_hypothesis ? tag(t('fd.hypothesis'), 'ai') : null,
      el('p', {}, v.root_cause.text)) : null,

    (v.fix_options || []).length ? section(t('fd.fixOptions'), el('ul', {}, v.fix_options.map((o) => el('li', {}, o)))) : null,

    v.fix_prompt ? section(t('fd.fixPrompt'),
      el('div', { class: 'codeblock' }, el('pre', {}, v.fix_prompt),
        el('button', { type: 'button', class: 'btn btn-sm btn-secondary copy', onclick: async () => {
          try { await navigator.clipboard.writeText(v.fix_prompt); toast(t('fd.copied')); }
          catch { toast(t('fd.copyFailed'), 'bad'); }
        } }, t('fd.copy')))) : null,

    section(t('fd.evidence'),
      evidence.length ? el('div', { class: 'fevs' }, evidence.map(evidenceItem)) : el('p', { class: 'muted' }, t('fd.noEvidence')),
      f.repro?.repro_file ? el('p', { class: 'muted', style: 'margin:8px 0 0' }, t('fd.reproFile'), ' ',
        el('button', { type: 'button', class: 'btn-link mono', onclick: async () => {
          const url = await signedUrl(f.repro.repro_file);
          if (url) window.open(url, '_blank', 'noopener'); else toast(t('fd.evMissing', { name: f.repro.repro_file.split('/').pop() }), 'bad');
        } }, f.repro.repro_file.split('/').pop())) : null),

    section(t('fd.decision'),
      el('div', { class: 'grid cols-2', style: 'gap:12px;max-width:420px' },
        fieldSelect(f, 'severity', SEVERITIES, 'fd.severity'), fieldSelect(f, 'priority', PRIORITIES, 'fd.priority')),
      actionButtons(f)),

    retestSection(f),

    section(t('fd.audit'), auditList(f)),
  ].filter(Boolean));   // replaceChildren would print a null as text
}

// ---------------------------------------------------------------- actions
function startAction(f, action) {
  if (action === 'verify' || action === 'investigate') {
    const err = checkAction(f, action);
    if (err) { toast(t(`fd.block.${err}`), 'bad'); return; }
    save(f, actionPatch(f, action, session.user.email), t(`fd.done.${action}`));
    return;
  }
  pending = { action, id: f.id };
  $('act-h').textContent = t(`fd.act.${action}`);
  $('act-help').textContent = t(`fd.help.${action}`);
  $('act-note').value = '';
  $('act-error').textContent = '';
  $('act-note-label').textContent = action === 'reject' ? t('fd.noteRequired') : t('fd.noteOptional');
  $('act-note').required = action === 'reject';
  const dup = action === 'duplicate';
  $('act-dup-field').hidden = !dup;
  if (dup) {
    const others = findings.filter((x) => x.project_id === f.project_id && x.id !== f.id);
    $('act-dup').replaceChildren(el('option', { value: '' }, t('fd.pickDup')),
      ...others.map((x) => { const o = el('option', { value: x.id }, `${x.test_case_id} · ${x.title}`); if (x.id === f.duplicate_of) o.selected = true; return o; }));
  }
  $('act-dialog').showModal();
  (dup ? $('act-dup') : $('act-note')).focus();
}

async function submitAction(e) {
  e.preventDefault();
  if (!pending) return;
  const f = findings.find((x) => x.id === pending.id);
  const opts = { note: $('act-note').value, duplicateOf: pending.action === 'duplicate' ? $('act-dup').value || null : null };
  const err = checkAction(f, pending.action, opts);
  if (err) { $('act-error').textContent = `⚠ ${t(`fd.block.${err}`)}`; return; }
  const ok = await save(f, actionPatch(f, pending.action, session.user.email, opts), t(`fd.done.${pending.action}`));
  if (ok) { $('act-dialog').close(); pending = null; }
}

// ---------------------------------------------------------------- page
function render() {
  renderList();
  renderDetail();
}

async function refreshAll() {
  const [runner] = await Promise.all([loadRunner(), load()]);
  runnerOnline = runner.state === 'online';
  if (selectedId && !findings.some((f) => f.id === selectedId)) selectedId = null;
  if (!selectedId) {
    const first = sortFindings(findings.filter((f) => matches(f, filters)))[0];
    selectedId = first?.id || null;
  }
  renderFilters();
  render();
  syncUrl();
  schedulePoll();
}

session = await boot();
if (session) {
  initFlowBar({ page: 'findings', step: 'findings', projectId: filters.project });
  for (const id of ['f-project', 'f-verdict', 'f-status', 'f-severity']) $(id).addEventListener('change', onFilter);
  $('f-q').addEventListener('input', onFilter);
  $('filters').addEventListener('submit', (e) => e.preventDefault());
  $('f-clear').addEventListener('click', () => {
    filters = { q: '', project: '', verdict: '', status: '', severity: '' };
    renderFilters(); renderList(); syncUrl(); setFlowProject('');
  });
  $('act-form').addEventListener('submit', submitAction);
  $('retest-picked').addEventListener('click', () => {
    const list = findings.filter((f) => picked.has(f.id));
    if (list.length) startRetest(list);
  });
  $('act-cancel').addEventListener('click', () => { $('act-dialog').close(); pending = null; });
  document.addEventListener('langchange', () => { applyI18n(); renderFilters(); render(); });
  await refreshAll();
}
