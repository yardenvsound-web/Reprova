// F10 Report: the rules, with no DOM and no Supabase, so they run in node --test.
import { passedRetest } from './retest-logic.js';
// A report version lives in projects.reports (shape in supabase/m5.sql). Its snapshot is built
// here from the project, its runs and its findings, and is stored with the version, so an
// approved version never changes when a finding does.

export const SECTION_KEYS = ['scope', 'exclusions', 'risks', 'recommendations'];
export const LANGUAGES = ['en', 'he'];
const RUN_KINDS = ['test_run', 'retest'];
const STATES = ['passed', 'failed', 'error', 'flaky', 'blocked', 'skipped'];
const SEV_RANK = { critical: 0, high: 1, medium: 2, low: 3 };

// ------------------------------------------------------------------ snapshot

// Only a verified finding is a proven issue. Suspected, pending, rejected, duplicates, deferred,
// fixed and execution errors never appear as issues in a report.
export function isReportable(f) {
  return f?.triage_status === 'verified'
    && f?.ai_verdict?.verdict !== 'execution_error'
    && !f?.duplicate_of;
}

// The operator's decision behind a finding: the latest Verify in its audit trail.
export function decisionOf(f) {
  const rows = (f?.audit_trail || []).filter((a) => a && a.action === 'verify');
  if (!rows.length) return null;
  const last = rows.reduce((a, b) => (String(b.at) > String(a.at) ? b : a));
  return { actor: last.actor || '', at: last.at || '', note: last.note || '' };
}

export function snapshotFinding(f) {
  return {
    id: f.id,
    case_id: f.test_case_id,
    title: f.title,
    severity: f.severity || null,
    priority: f.priority || null,
    target_id: f.target_id || null,
    steps: Array.isArray(f.repro?.steps) ? f.repro.steps : [],
    expected: f.expected || '',
    actual: f.actual || '',
    evidence: (Array.isArray(f.repro?.evidence) ? f.repro.evidence : [])
      .filter((e) => e && e.path)
      .map((e) => (e.purged_at ? { id: e.id, kind: e.kind, path: e.path, purged_at: e.purged_at }
        : { id: e.id, kind: e.kind, path: e.path })),
    decision: decisionOf(f),
    fix_prompt: f.ai_verdict?.fix_prompt || '',
    occurrences: Array.isArray(f.occurrences) ? f.occurrences.length : 0,
  };
}

function bySeverity(a, b) {
  const s = (SEV_RANK[a.severity] ?? 9) - (SEV_RANK[b.severity] ?? 9);
  return s || String(a.case_id).localeCompare(String(b.case_id));
}

// Finished runs of the approved plan version, oldest first.
export function reportRuns(project, runs) {
  const version = project?.test_plan?.version ?? null;
  return (runs || [])
    .filter((r) => RUN_KINDS.includes(r.kind) && r.status === 'done')
    .filter((r) => version === null || r.plan_version == null || r.plan_version === version)
    .sort((a, b) => String(a.finished_at || a.created_at).localeCompare(String(b.finished_at || b.created_at)));
}

function selectedCases(project) {
  return (project?.test_plan?.cases || []).filter((c) => c && c.selected !== false);
}

function stateByCase(run) {
  const map = new Map();
  for (const r of run?.results || []) if (r && r.test_case_id) map.set(r.test_case_id, r.state);
  return map;
}

// Per methodology: how many cases, and how each ended in the latest run.
export function coverage(project, latestRun, catalog = []) {
  const names = new Map((catalog || []).map((m) => [m.id, m.name]));
  const states = stateByCase(latestRun);
  const rows = new Map();
  for (const c of selectedCases(project)) {
    const id = c.catalog_id || 'other';
    if (!rows.has(id)) {
      rows.set(id, { methodology: id, name: names.get(id) || id, cases: 0, not_run: 0, ...Object.fromEntries(STATES.map((s) => [s, 0])) });
    }
    const row = rows.get(id);
    row.cases += 1;
    const s = states.get(c.id);
    if (STATES.includes(s)) row[s] += 1; else row.not_run += 1;
  }
  return [...rows.values()];
}

// What the client should know was not tested: cases that did not run to a result, and parts
// of the product that no methodology in the plan covers.
export function untested(project, latestRun, catalog = []) {
  const states = stateByCase(latestRun);
  const out = [];
  for (const c of selectedCases(project)) {
    const s = states.get(c.id);
    if (s === 'skipped' || s === 'blocked') out.push({ case_id: c.id, title: c.title, reason: s });
    else if (!s) out.push({ case_id: c.id, title: c.title, reason: 'not_run' });
  }
  const used = new Set(selectedCases(project).map((c) => c.catalog_id));
  const covered = new Set((catalog || []).filter((m) => used.has(m.id)).flatMap((m) => m.parts || []));
  for (const part of project?.parts || []) {
    if (!covered.has(part)) out.push({ part, reason: 'no_cases' });
  }
  return out;
}

function runRow(r) {
  return {
    id: r.id, kind: r.kind, status: r.status, started_at: r.started_at || null, finished_at: r.finished_at || null,
    build: r.build || {}, summary: r.summary || {},
  };
}

// The project facts the report prints. Locations and credential refs stay out of it.
export function projectFacts(project) {
  return {
    name: project?.name || '',
    client: project?.client?.name || '',
    product_type: project?.product_type || '',
    parts: project?.parts || [],
    targets: (project?.targets || []).map((t) => ({
      id: t.id, kind: t.kind, access_mode: t.access_mode, environment: t.environment || '',
    })),
  };
}

// Findings a Retest marked fixed after the previous approved version (all of them when there is
// none). They are listed apart, never as verified findings.
export function fixedSince(findings, since = null) {
  const after = since ? Date.parse(since) : null;
  return (findings || [])
    .filter((f) => f?.triage_status === 'fixed' && !f.duplicate_of)
    .map((f) => {
      const pass = passedRetest(f);
      return {
        id: f.id, case_id: f.test_case_id, title: f.title, severity: f.severity || null,
        build: pass?.build || '', fixed_at: pass?.at || null, retest_run_id: pass?.run_id || null,
      };
    })
    .filter((x) => x.fixed_at && (after === null || Date.parse(x.fixed_at) > after))
    .sort(bySeverity);
}

export function buildSnapshot(project, runs, findings, catalog = [], now = new Date().toISOString()) {
  const done = reportRuns(project, runs);
  // Coverage, the summary and the build come from the latest full test run. A Retest runs only
  // the repro of a few findings, so it would show every other case as not run.
  const latest = [...done].reverse().find((r) => r.kind === 'test_run') || done[done.length - 1] || null;
  return {
    generated_at: now,
    plan_version: project?.test_plan?.version ?? null,
    project: projectFacts(project),
    runs: done.map(runRow),
    summary: latest?.summary || {},
    build: latest?.build || {},
    coverage: coverage(project, latest, catalog),
    untested: untested(project, latest, catalog),
    findings: (findings || []).filter(isReportable).map(snapshotFinding).sort(bySeverity),
    fixed: fixedSince(findings, latestApproved(project?.reports)?.approved_at || null),
  };
}

// ------------------------------------------------------------------ text sections

// A first draft of the text sections from the data, in the report's language. No AI (F28 is
// Should); the operator rewrites them before approving.
export function draftSections(project, snapshot, lang = 'en') {
  const he = lang === 'he';
  const facts = snapshot?.project || projectFacts(project);
  const targets = facts.targets.map((t) => `${t.kind} (${t.access_mode === 'white_box' ? 'White Box' : 'Black Box'}, ${t.environment || '-'})`).join(', ');
  const parts = facts.parts.join(', ');
  const counts = { critical: 0, high: 0, medium: 0, low: 0 };
  for (const f of snapshot?.findings || []) if (f.severity in counts) counts[f.severity] += 1;
  const serious = counts.critical + counts.high;
  const gaps = (snapshot?.untested || []).length;
  if (he) {
    return {
      scope: `בדיקות ל-${facts.name}${facts.client ? ` של ${facts.client}` : ''}: ${parts}. יעדים: ${targets}.`,
      exclusions: gaps ? `פריטים שלא נבדקו: ${gaps}. הפירוט בסעיף "מה לא נבדק".` : '',
      risks: serious ? `ממצאים מאומתים בחומרה Critical או High: ${serious}.` : '',
      recommendations: (snapshot?.findings || []).length ? 'לתקן את הממצאים המאומתים, ולהריץ Retest לפני השחרור הבא.' : '',
    };
  }
  return {
    scope: `Testing of ${facts.name}${facts.client ? ` for ${facts.client}` : ''}: ${parts}. Targets: ${targets}.`,
    exclusions: gaps ? `Items not tested: ${gaps}. See Untested areas.` : '',
    risks: serious ? `Verified findings that are Critical or High: ${serious}.` : '',
    recommendations: (snapshot?.findings || []).length ? 'Fix the verified findings and run a retest before the next release.' : '',
  };
}

// ------------------------------------------------------------------ versions

export function latestVersion(reports) {
  return (reports || []).reduce((a, b) => (!a || b.version > a.version ? b : a), null);
}

export function latestApproved(reports) {
  return latestVersion((reports || []).filter((r) => r.status === 'approved'));
}

// A new draft. From an existing version (Edit after approval) it copies the text and options,
// never the approval; the snapshot is rebuilt by the screen.
export function newDraft(reports, { actor, now = new Date().toISOString(), from = null, language = 'en' } = {}) {
  const base = from || null;
  const version = ((latestVersion(reports)?.version) || 0) + 1;
  return {
    version, status: 'draft',
    created_at: now, created_by: actor || '', updated_at: now,
    approved_at: null, approved_by: null,
    language: base?.language || language,
    include_fix_prompts: base?.include_fix_prompts ?? false,
    sections: { ...Object.fromEntries(SECTION_KEYS.map((k) => [k, ''])), ...(base?.sections || {}) },
    snapshot: null,
    html_path: null, pdf_path: null, pdf_run_id: null,
  };
}

// Why Approve is not allowed, or null when it is.
export function approveBlock(report, { dirty = false } = {}) {
  if (!report) return 'no_report';
  if (report.status === 'approved') return 'already';
  if (dirty) return 'unsaved';
  if (!report.snapshot) return 'no_snapshot';
  if (!String(report.sections?.scope || '').trim()) return 'no_scope';
  return null;
}

export function approvePatch(report, actor, now = new Date().toISOString()) {
  return { ...report, status: 'approved', approved_at: now, approved_by: actor || '', updated_at: now };
}

// Replace one version in the list. An approved version is never replaced (the database trigger
// refuses it too); only its PDF and HTML paths may be filled in.
const FREE = ['html_path', 'pdf_path', 'pdf_run_id'];
export function replaceVersion(reports, next) {
  return (reports || []).map((r) => {
    if (r.version !== next.version) return r;
    if (r.status === 'approved') {
      const changed = Object.keys({ ...r, ...next }).some((k) => !FREE.includes(k) && JSON.stringify(r[k]) !== JSON.stringify(next[k]));
      if (changed) throw new Error(`report version ${r.version} is approved and locked`);
    }
    return next;
  });
}

// Why Export PDF is not allowed, or null when it is. One open request per version.
export function exportBlock(report, runs = []) {
  if (!report) return 'no_report';
  if (report.status !== 'approved') return 'not_approved';
  const open = (runs || []).some((r) => r.kind === 'report_pdf'
    && ['queued', 'running'].includes(r.status)
    && r.payload?.report_version === report.version);
  return open ? 'already_queued' : null;
}

// What render() in report-template/render.js needs.
// The screenshots a report shows: the screen at the moment of failure first, then the full page.
// Same rule as pick_shots() in runner/reprova_runner/pdf.py.
export function pickShots(evidence, n = 2) {
  const shots = (evidence || []).filter((e) => e.kind === 'screenshot' && !e.purged_at);   // F37: deleted = missing
  const moment = shots.filter((e) => String(e.path || '').endsWith('_failure.png'));
  const full = shots.filter((e) => !moment.includes(e));
  return [...moment.slice(0, 1), ...full.slice(0, 1), ...moment.slice(1), ...full.slice(1)].slice(0, n);
}

export function renderContent(report) {
  return {
    version: report.version, status: report.status, language: report.language,
    include_fix_prompts: !!report.include_fix_prompts,
    approved_at: report.approved_at, approved_by: report.approved_by, created_at: report.created_at,
    sections: report.sections || {},
    snapshot: report.snapshot || null,
  };
}

// ------------------------------------------------------------------ PDF requests

// The latest report_pdf request for a version, or null.
export function pdfRunFor(runs, version) {
  return (runs || [])
    .filter((r) => r.kind === 'report_pdf' && r.payload?.report_version === version)
    .reduce((a, b) => (!a || String(b.created_at) > String(a.created_at) ? b : a), null);
}

// The runner may not write projects, so the screen copies a finished PDF's paths into the
// version (allowed by the lock trigger). Returns the versions that need it.
export function pdfUpdates(reports, runs) {
  const out = [];
  for (const r of reports || []) {
    if (r.status !== 'approved') continue;
    const run = pdfRunFor((runs || []).filter((x) => x.status === 'done' && x.output?.pdf_path), r.version);
    if (run && r.pdf_run_id !== run.id) {
      out.push({ ...r, pdf_path: run.output.pdf_path, html_path: run.output.html_path || null, pdf_run_id: run.id });
    }
  }
  return out;
}

// What the PDF box shows for a version: none / queued / waiting (runner offline) / running / ready / error.
export function pdfState(report, run, runnerOnline) {
  if (report?.pdf_path && (!run || run.id === report.pdf_run_id || run.status === 'done')) {
    if (!run || run.status === 'done' || run.id === report.pdf_run_id) return 'ready';
  }
  if (!run) return 'none';
  if (run.status === 'queued') return runnerOnline ? 'queued' : 'waiting';
  if (run.status === 'running') return 'running';
  if (run.status === 'done') return run.output?.pdf_path ? 'ready' : 'error';
  return 'error';
}
