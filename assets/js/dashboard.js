// F06 Dashboard: Clients, Active projects, Runs, Findings and Reports cards, Projects at risk,
// Recent runs, runner status.
import { supabase, boot, loadRunner, pill, el, icon, fmtTime, t } from './ui.js';
import { REFRESH_SECONDS } from './config.js';
import { awaitingSummary, AWAITING } from './findings-logic.js';
import { reportsAwaiting, projectsAtRisk, riskLink, RISK_RULES } from './dashboard-logic.js';
import { lastRetestFixed } from './retest-logic.js';
import { initFlowBar } from './flowbar.js';
import { resultTotals, dailyRates, ringArcs, trendPoints, pathFrom, pct, RESULT_KEYS } from './command-logic.js';
import { currentLang } from './i18n.js';

// ---------------------------------------------------------------- Command Center (ring + trend)
const SVG = 'http://www.w3.org/2000/svg';
function svgEl(tag, attrs = {}, ...children) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== undefined && v !== null) node.setAttribute(k, v);
  for (const c of children) if (c) node.append(c);
  return node;
}
// The ring and the line draw in once, on the first render; refreshes and language changes repaint quietly.
function introOnce(svg) {
  svg.classList.toggle('cc-intro-anim', !svg.dataset.seen);
  svg.dataset.seen = '1';
}
const RESULT_ICON = { passed: 'check', failed: 'alert', flaky: 'wave', error: 'zap' };

function renderRing(totals) {
  const svg = document.getElementById('cc-ring');
  const R = 48;
  const C = 2 * Math.PI * R;
  const GAP = 2.5; // a hairline between segments, so neighbours read as separate results
  const arcs = ringArcs(totals);
  svg.replaceChildren(
    svgEl('circle', { class: 'cc-track', cx: 60, cy: 60, r: R }),
    ...arcs.map((a) => svgEl('circle', {
      class: `cc-seg seg-${a.key}`, cx: 60, cy: 60, r: R,
      'stroke-dasharray': `${Math.max(a.length * C - (arcs.length > 1 ? GAP : 0), 0.01)} ${C}`,
      'stroke-dashoffset': -a.offset * C,
      transform: 'rotate(-90 60 60)',
    })),
  );
  introOnce(svg);
  svg.setAttribute('aria-label', totals.executed
    ? t('cc.ringLabel', { rate: pct(totals.rate), n: totals.executed }) : t('cc.noRuns'));
  document.getElementById('cc-rate').textContent = pct(totals.rate);
  // legend: color + icon + word + number, for every result (also the ones at 0)
  const legend = document.getElementById('cc-legend');
  legend.replaceChildren(...RESULT_KEYS.map((k) => el('li', { class: `cc-li seg-${k}` },
    el('span', { class: 'cc-dot', 'aria-hidden': 'true' }), icon(RESULT_ICON[k], 13),
    el('span', { class: 'cc-word' }, t(`state.${k}`)),
    el('span', { class: 'cc-num' }, String(totals[k])))));
  if (!totals.executed) legend.append(el('li', { class: 'cc-empty' }, t('cc.noRuns')));
}

function fmtDay(date) {
  const [y, m, d] = date.split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(currentLang() === 'he' ? 'he-IL' : 'en-GB', { day: 'numeric', month: 'short' });
}

function renderTrend(days) {
  const svg = document.getElementById('cc-trend');
  const W = 320; const H = 120; const PAD = 8;
  const pts = trendPoints(days, W, H, PAD);
  const y = (rate) => PAD + (1 - rate) * (H - 2 * PAD);
  const defs = svgEl('defs', {},
    svgEl('linearGradient', { id: 'cc-line', x1: 0, x2: 1, y1: 0, y2: 0 },
      svgEl('stop', { offset: '0%', 'stop-color': '#A78BFA' }), svgEl('stop', { offset: '100%', 'stop-color': '#22D3EE' })),
    svgEl('linearGradient', { id: 'cc-area', x1: 0, x2: 0, y1: 0, y2: 1 },
      svgEl('stop', { offset: '0%', 'stop-color': '#8B5CF6', 'stop-opacity': '.35' }), svgEl('stop', { offset: '100%', 'stop-color': '#8B5CF6', 'stop-opacity': '0' })));
  const grid = [1, 0.5, 0].map((r) => svgEl('g', {},
    svgEl('line', { class: 'cc-grid', x1: PAD, x2: W - PAD, y1: y(r), y2: y(r) }),
    svgEl('text', { class: 'cc-axis', x: W - PAD, y: y(r) - 3, 'text-anchor': 'end' }, document.createTextNode(`${r * 100}%`))));
  const parts = [defs, ...grid];
  if (pts.length > 1) {
    const line = pathFrom(pts);
    parts.push(svgEl('path', { class: 'cc-area', d: `${line} L${pts.at(-1).x} ${H - PAD} L${pts[0].x} ${H - PAD} Z` }));
    parts.push(svgEl('path', { class: 'cc-line', d: line, pathLength: 1 }));
  }
  pts.forEach((p, i) => {
    const last = i === pts.length - 1;
    parts.push(svgEl('circle', { class: last ? 'cc-pt cc-pt-last' : 'cc-pt', cx: p.x, cy: p.y, r: last ? 4 : 2.5 },
      svgEl('title', {}, document.createTextNode(`${fmtDay(p.date)}: ${pct(p.rate)}`))));
  });
  svg.replaceChildren(...parts);
  introOnce(svg);
  const latest = pts.at(-1);
  const note = latest ? t('cc.trendNote', { days: pts.length, rate: pct(latest.rate), date: fmtDay(latest.date) }) : t('cc.noRuns');
  document.getElementById('cc-trend-note').textContent = note;
  svg.setAttribute('aria-label', latest ? t('cc.trendLabel', { days: pts.length, rate: pct(latest.rate) }) : t('cc.noRuns'));
}

async function loadCommand() {
  const since = new Date(Date.now() - 31 * 24 * 3600 * 1000).toISOString();
  const { data, error } = await supabase.from('runs')
    .select('kind, status, summary, finished_at, created_at')
    .eq('kind', 'test_run').eq('status', 'done').gte('created_at', since).limit(2000);
  const runs = error ? [] : data;
  renderRing(resultTotals(runs));
  renderTrend(dailyRates(runs));
}

async function loadCards() {
  const since = new Date(Date.now() - 30 * 24 * 3600 * 1000).toISOString();
  const [projects, runs, findings, jobs, lastRetest] = await Promise.all([
    supabase.from('projects').select('id, name, status, client, reports'),
    supabase.from('runs').select('id, status').neq('kind', 'runner_heartbeat').gte('created_at', since),
    supabase.from('findings').select('id, project_id, severity, triage_status, ai_verdict, created_at, occurrences, retest_links')
      .in('triage_status', [...AWAITING, 'verified', 'fixed']),
    supabase.from('runs').select('id, project_id, kind, status, created_at')
      .in('kind', ['test_run', 'retest', 'report_pdf']).order('created_at', { ascending: false }).limit(1000),
    supabase.from('runs').select('id, kind, status, output, created_at, finished_at')
      .eq('kind', 'retest').eq('status', 'done').order('finished_at', { ascending: false, nullsFirst: false }).limit(1),
  ]);
  const ps = projects.data || [];
  const rs = runs.data || [];
  const clients = new Set(ps.map((p) => p.client?.name).filter(Boolean));
  const active = ps.filter((p) => p.status === 'active').length;
  const setup = ps.filter((p) => p.status === 'setup').length;
  const running = rs.filter((r) => r.status === 'running' || r.status === 'cancel_requested').length;
  const queued = rs.filter((r) => r.status === 'queued').length;
  document.getElementById('kpi-clients').textContent = clients.size;
  document.getElementById('kpi-active').textContent = active;
  document.getElementById('kpi-active-sub').textContent = t('kpi.activeSub', { n: setup });
  document.getElementById('kpi-runs').textContent = rs.length;
  document.getElementById('kpi-runs-sub').textContent = t('kpi.runsSub', { running, queued });
  // F09 card: undecided findings, split by verdict; a click opens the same filter on the Findings screen
  const waiting = findings.error ? null : awaitingSummary(findings.data);
  document.getElementById('kpi-findings').textContent = waiting ? waiting.total : '–';
  document.getElementById('kpi-findings-sub').textContent = waiting
    ? t('kpi.findingsSub', { confirmed: waiting.confirmed, suspected: waiting.suspected }) : '';
  // F10 card: projects whose latest report version is a draft
  const drafts = projects.error ? null : reportsAwaiting(ps).length;
  document.getElementById('kpi-reports').textContent = drafts ?? '–';

  const parts = [];
  if (waiting && waiting.total) parts.push(t(waiting.total === 1 ? 'dash.findingsOne' : 'dash.findings', { n: waiting.total }));
  if (drafts) parts.push(t(drafts === 1 ? 'dash.reportsOne' : 'dash.reports', { n: drafts }));
  const fixed = lastRetest.error ? 0 : lastRetestFixed(lastRetest.data);
  if (fixed) parts.push(t(fixed === 1 ? 'dash.fixedOne' : 'dash.fixed', { n: fixed }));
  parts.push(t('dash.summary', { active, queue: running + queued, setup }));
  document.getElementById('dash-summary').textContent = parts.join(' · ');

  if (!projects.error && !findings.error && !jobs.error) renderRisk(projectsAtRisk(ps, jobs.data, findings.data));
}

function reasonText(r) {
  const key = `risk.${r.rule}`;
  return r.n === 1 && t(`${key}One`) !== `${key}One` ? t(`${key}One`) : t(key, { n: r.n });
}

// Projects at risk: the worst reason first, with a link to the screen that deals with it.
export function renderRisk(list) {
  const ul = document.getElementById('risk-list');
  ul.replaceChildren();
  document.getElementById('risk-empty').hidden = list.length > 0;
  for (const { project, reasons } of list) {
    const top = reasons[0];
    const level = RISK_RULES.indexOf(top.rule) < 2 ? 'bad' : 'warn';
    const more = reasons.length > 1
      ? el('span', { class: 'muted risk-more', title: reasons.slice(1).map(reasonText).join('\n') }, t('risk.more', { n: reasons.length - 1 }))
      : null;
    ul.append(el('li', {},
      el('span', { class: `pill ${level}`, 'aria-hidden': 'true' }, el('span', { class: 'dot' })),
      el('a', { class: 'risk-name', href: `project.html?id=${project.id}` }, project.name),
      el('span', { class: 'risk-why' }, el('a', { href: riskLink(project, top) }, reasonText(top))),
      more));
  }
}

async function loadRuns() {
  const body = document.getElementById('runs-body');
  const empty = document.getElementById('runs-empty');
  const { data, error } = await supabase
    .from('runs').select('id, kind, status, summary, created_at, started_at, project_id, projects(name, product_type)')
    .neq('kind', 'runner_heartbeat')
    .order('created_at', { ascending: false })
    .limit(10);
  const rows = error ? [] : data;
  body.replaceChildren();
  empty.hidden = rows.length > 0;
  for (const r of rows) {
    const s = r.summary || {};
    const n = (k) => (r.status === 'queued' ? '–' : String(s[k] ?? 0));
    const tr = el('tr', { class: 'click', tabindex: '0', title: r.projects?.name || '' },
      el('td', { style: 'font-weight:600' }, r.projects?.name ?? '–'),
      el('td', { class: 'muted' }, r.projects ? t(`ptype.${r.projects.product_type}`) : '–'),
      r.kind === 'retest' ? el('td', {}, el('span', { class: 'tag' }, `↻ ${t('rt.short')}`)) : el('td', { class: 'mono' }, r.kind),
      el('td', {}, pill(r.status)),
      el('td', { class: 'num' }, n('passed')),
      el('td', { class: 'num' }, n('failed')),
      el('td', { class: 'num' }, n('error')),
      el('td', { class: 'num' }, n('flaky')),
      el('td', { class: 'muted' }, fmtTime(r.started_at || r.created_at)));
    // A run row opens the project's Test Plan & Run screen.
    const open = () => { window.location.href = `plan.html?id=${r.project_id}&run=${r.id}`; };
    tr.addEventListener('click', open);
    tr.addEventListener('keydown', (e) => { if (e.key === 'Enter') open(); });
    body.append(tr);
  }
}

async function refresh() {
  const runner = await loadRunner();
  document.getElementById('last-seen').textContent =
    runner.heartbeat_at ? t('dash.lastSeen', { when: fmtTime(runner.heartbeat_at, { dateStyle: 'short', timeStyle: 'medium' }) }) : '';
  await Promise.all([loadCards(), loadRuns(), loadCommand()]);
}

if (await boot()) {
  initFlowBar({ page: 'dashboard' });
  document.addEventListener('langchange', refresh);
  await refresh();
  setInterval(refresh, REFRESH_SECONDS * 1000);
}
