// F06 Dashboard: the Milestone 5 rules (Reports awaiting approval, Projects at risk),
// with no DOM and no Supabase, so they run in node --test.
import { AWAITING } from './findings-logic.js';
import { latestVersion } from './report-logic.js';

export const AWAITING_DAYS = 3;   // rule 3: findings waiting longer than this
export const PDF_WAIT_HOURS = 1;  // rule 4: a PDF request waiting longer than this
export const RISK_RULES = ['unreported_severe', 'fixed_failed_again', 'last_run_error', 'stale_findings', 'pdf_waiting']; // most severe first

const TEST_KINDS = ['test_run', 'retest'];
const PENDING_RUN = ['queued', 'running', 'cancel_requested'];

// Projects whose latest report version is a draft (operator decision: the card counts projects).
export function reportsAwaiting(projects) {
  return (projects || []).filter((p) => p.status !== 'closed' && latestVersion(p.reports)?.status === 'draft');
}

function approvedFindingIds(project) {
  const ids = new Set();
  for (const r of project.reports || []) {
    if (r.status !== 'approved') continue;
    for (const f of r.snapshot?.findings || []) ids.add(f.id);
  }
  return ids;
}

// Milestone 6, decision 5: a finding a Retest proved fixed that a later regular run saw failing again.
// It stays `fixed` (reopening it is the operator's decision); the runner only added the run to occurrences.
export function failedAgain(f, runs) {
  if (f.triage_status !== 'fixed') return false;
  const passed = (Array.isArray(f.retest_links) ? f.retest_links : []).filter((l) => l && l.result === 'passed');
  if (!passed.length) return false;
  const fixedAt = passed.map((l) => String(l.at || '')).sort().pop();
  const byId = new Map((runs || []).map((r) => [r.id, r]));
  return (Array.isArray(f.occurrences) ? f.occurrences : []).some((id) => {
    const r = byId.get(id);
    return r && r.kind === 'test_run' && Date.parse(r.created_at) > Date.parse(fixedAt);
  });
}

function hoursSince(iso, now) {
  const t = Date.parse(iso);
  return Number.isNaN(t) ? 0 : (now - t) / 3600000;
}

// The reasons one project is at risk, most severe first. Each reason: { rule, n?, run_id? }.
export function riskReasons(project, runs, findings, now = Date.now()) {
  const out = [];
  const mine = (findings || []).filter((f) => f.project_id === project.id);
  const myRuns = (runs || []).filter((r) => r.project_id === project.id);

  // 1. A verified Critical/High finding that no approved report includes.
  const inReport = approvedFindingIds(project);
  const severe = mine.filter((f) => f.triage_status === 'verified' && (f.severity === 'critical' || f.severity === 'high')
    && !inReport.has(f.id));
  if (severe.length) out.push({ rule: 'unreported_severe', n: severe.length });

  // 1b. A fixed finding failed again in a later regular run (decision 5).
  const again = mine.filter((f) => failedAgain(f, myRuns));
  if (again.length) out.push({ rule: 'fixed_failed_again', n: again.length, finding_id: again[0].id });

  // 2. The last test run ended in an execution error.
  const last = myRuns.filter((r) => TEST_KINDS.includes(r.kind))
    .reduce((a, b) => (!a || String(b.created_at) > String(a.created_at) ? b : a), null);
  if (last?.status === 'error') out.push({ rule: 'last_run_error', run_id: last.id });

  // 3. Findings waiting for verification for more than 3 days.
  const stale = mine.filter((f) => AWAITING.includes(f.triage_status) && hoursSince(f.created_at, now) > AWAITING_DAYS * 24);
  if (stale.length) out.push({ rule: 'stale_findings', n: stale.length });

  // 4. A PDF request still waiting after an hour.
  const pdf = myRuns.filter((r) => r.kind === 'report_pdf' && PENDING_RUN.includes(r.status)
    && hoursSince(r.created_at, now) > PDF_WAIT_HOURS);
  if (pdf.length) out.push({ rule: 'pdf_waiting', n: pdf.length });

  return out;
}

// Projects at risk, the most severe first, then by name. Closed projects are left out.
export function projectsAtRisk(projects, runs, findings, now = Date.now()) {
  return (projects || [])
    .filter((p) => p.status !== 'closed')
    .map((p) => ({ project: p, reasons: riskReasons(p, runs, findings, now) }))
    .filter((x) => x.reasons.length)
    .sort((a, b) => RISK_RULES.indexOf(a.reasons[0].rule) - RISK_RULES.indexOf(b.reasons[0].rule)
      || String(a.project.name).localeCompare(String(b.project.name)));
}

// Where a click on a reason goes.
export function riskLink(project, reason) {
  switch (reason.rule) {
    case 'unreported_severe': return `report.html?project=${project.id}`;
    case 'fixed_failed_again': return reason.n === 1 ? `findings.html?id=${reason.finding_id}` : `findings.html?project=${project.id}&status=fixed`;
    case 'last_run_error': return `plan.html?id=${project.id}&run=${reason.run_id}`;
    case 'stale_findings': return `findings.html?project=${project.id}&status=awaiting`;
    case 'pdf_waiting': return `report.html?project=${project.id}`;
    default: return `project.html?id=${project.id}`;
  }
}
