// F31 Retest: the screen rules, with no DOM and no Supabase, so they run in node --test.
// The runner (runner/reprova_runner/retest.py) runs the repro file of each finding against the
// build the operator names; record_retest (supabase/m6.sql) is the only way a finding becomes fixed.

export const OPEN = ['queued', 'running', 'cancel_requested'];

// Same rule as repro_path() in retest.py.
export function reproFileOf(f) {
  const r = f?.repro || {};
  if (r.repro_file) return r.repro_file;
  for (const e of Array.isArray(r.evidence) ? r.evidence : []) {
    if (e && (e.kind === 'repro' || String(e.path || '').endsWith('.repro.py'))) return e.path;
  }
  return '';
}

// Why a finding cannot be retested, or null when it can. Only a finding the operator verified,
// with a repro file, is retested (decision 3 of the Milestone 6 plan).
export function retestBlock(f, runs = []) {
  if (f?.triage_status === 'fixed') return 'fixed';
  if (f?.triage_status !== 'verified') return 'not_verified';
  if (!reproFileOf(f)) return 'no_repro';
  if (busyIds(runs).has(f.id)) return 'already_queued';
  return null;
}

export const canRetest = (f, runs = []) => retestBlock(f, runs) === null;

export function openRetests(runs) {
  return (runs || []).filter((r) => r.kind === 'retest' && OPEN.includes(r.status));
}

// Findings that already have an open Retest request: no second one for the same finding.
export function busyIds(runs) {
  return new Set(openRetests(runs).flatMap((r) => r.payload?.finding_ids || []));
}

// The last run in which the finding was seen (occurrences grow with every failing run, retests included).
export function lastSeenRun(f) {
  const occ = Array.isArray(f?.occurrences) ? f.occurrences.filter(Boolean) : [];
  return occ.length ? occ[occ.length - 1] : f?.run_id || null;
}

export function buildLabel(build) {
  const b = build || {};
  return b.version || b.commit || (b.file_hash ? String(b.file_hash).slice(0, 12) : '') || '';
}

// Builds a finding is known to fail on: the build of the run that found it (when recorded) and
// every build an earlier Retest still failed on.
export function failedBuilds(f) {
  const out = new Set();
  const first = buildLabel(f?.runs?.build);
  if (first) out.add(first);
  for (const l of Array.isArray(f?.retest_links) ? f.retest_links : []) {
    if (l.result === 'still_failing' && l.build) out.add(l.build);
  }
  return out;
}

// Findings already known to fail on the build the operator typed: a Retest there proves nothing.
export function sameBuild(findings, build) {
  const want = String(build || '').trim();
  if (!want) return [];
  return (findings || []).filter((f) => failedBuilds(f).has(want));
}

// The runs rows to insert: one per project (a run belongs to one project).
// Returns { rows, error } where error is an i18n key suffix, or null.
export function retestRows(findings, { build, ownerId, runs = [], planVersion = {} } = {}) {
  const version = String(build || '').trim();
  const list = findings || [];
  if (!list.length) return { rows: [], error: 'none' };
  if (!version) return { rows: [], error: 'no_build' };
  const blocked = list.find((f) => retestBlock(f, runs));
  if (blocked) return { rows: [], error: retestBlock(blocked, runs) };
  const byProject = new Map();
  for (const f of list) {
    if (!byProject.has(f.project_id)) byProject.set(f.project_id, []);
    byProject.get(f.project_id).push(f);
  }
  const rows = [...byProject.entries()].map(([projectId, fs]) => ({
    owner_id: ownerId,
    project_id: projectId,
    kind: 'retest',
    status: 'queued',
    plan_version: planVersion[projectId] ?? null,
    build: { version },
    retest_of: lastSeenRun(fs[0]),
    payload: { finding_ids: fs.map((f) => f.id), total: fs.length },
  }));
  return { rows, error: null };
}

// Retest history of a finding, newest first.
export function retestHistory(f) {
  return [...(Array.isArray(f?.retest_links) ? f.retest_links : [])]
    .sort((a, b) => String(b.at || '').localeCompare(String(a.at || '')));
}

// The Retest that made a finding fixed: the latest passed link.
export function passedRetest(f) {
  return retestHistory(f).find((l) => l.result === 'passed') || null;
}

// The newest Retest run that names this finding, or null.
export function latestRetestFor(findingId, runs) {
  return (runs || [])
    .filter((r) => r.kind === 'retest' && (r.payload?.finding_ids || []).includes(findingId))
    .reduce((a, b) => (!a || String(b.created_at) > String(a.created_at) ? b : a), null);
}

// What the screen shows for a Retest run: queued / waiting (runner offline) / running / done / error / cancelled.
export function retestState(run, runnerOnline) {
  if (!run) return null;
  if (run.status === 'queued') return runnerOnline ? 'queued' : 'waiting';
  if (run.status === 'running' || run.status === 'cancel_requested') return 'running';
  if (run.status === 'done') return 'done';
  if (run.status === 'cancelled') return 'cancelled';
  return 'error';
}

// One finding's outcome in a finished Retest run, from output.retest.results.
export function resultFor(run, findingId) {
  return (run?.output?.retest?.results || []).find((r) => r.finding_id === findingId) || null;
}

// Dashboard: how many findings the latest applied Retest marked fixed.
export function lastRetestFixed(runs) {
  const last = (runs || [])
    .filter((r) => r.kind === 'retest' && r.status === 'done' && r.output?.retest?.applied)
    .reduce((a, b) => (!a || String(b.finished_at || b.created_at) > String(a.finished_at || a.created_at) ? b : a), null);
  return last ? Number(last.output.retest.applied.fixed || 0) : 0;
}
