// F09 Findings & Triage: the rules, with no DOM and no Supabase, so they run in node --test.

export const STATUSES = ['pending', 'needs_manual_triage', 'verified', 'rejected', 'investigate', 'duplicate', 'deferred', 'fixed'];
export const VERDICTS = ['confirmed', 'suspected', 'false_positive', 'execution_error', 'manual'];
export const SEVERITIES = ['critical', 'high', 'medium', 'low'];
export const PRIORITIES = ['p1', 'p2', 'p3', 'p4'];
// "awaiting" is the Dashboard card's filter: findings nobody has decided on yet.
export const AWAITING = ['pending', 'needs_manual_triage'];

// The operator's buttons and the status each one sets.
export const ACTIONS = {
  verify: 'verified',
  reject: 'rejected',
  investigate: 'investigate',
  duplicate: 'duplicate',
  defer: 'deferred',
};

const SEV_RANK = { critical: 0, high: 1, medium: 2, low: 3 };

// The verdict shown on a finding: the AI's (or the code's), or "manual" when there is none.
export function verdictOf(f) {
  const v = f?.ai_verdict?.verdict;
  return VERDICTS.includes(v) && v !== 'manual' ? v : 'manual';
}

// F29: the client's AI switch. Missing means on, like the runner reads it.
export function aiOff(project) {
  return project?.client?.ai_enabled === false;
}

export function isExecutionError(f) {
  return verdictOf(f) === 'execution_error';
}

// F37: a file the retention cleanup deleted keeps its entry, with purged_at.
export function isPurged(ev) {
  return Boolean(ev && ev.purged_at);
}

// Every evidence file of the finding was deleted by the retention policy.
export function allPurged(f) {
  const files = Array.isArray(f?.repro?.evidence) ? f.repro.evidence.filter((e) => e && e.path) : [];
  return files.length > 0 && files.every(isPurged);
}

// Evidence the operator can open: files kept with the finding, or ids the AI pointed to.
// Files the retention policy deleted do not count; when all are gone the AI's refs point at nothing.
export function hasEvidence(f) {
  const files = Array.isArray(f?.repro?.evidence) ? f.repro.evidence.filter((e) => e && e.path) : [];
  const live = files.filter((e) => !isPurged(e));
  if (files.length && !live.length) return false;
  const refs = Array.isArray(f?.ai_verdict?.evidence_refs) ? f.ai_verdict.evidence_refs : [];
  return live.length > 0 || refs.length > 0;
}

// Why Verify is not allowed right now, or null when it is. An engine fault is never a product bug.
export function verifyBlock(f) {
  if (isExecutionError(f)) return 'execution_error';
  if (!hasEvidence(f)) return allPurged(f) ? 'evidence_purged' : 'no_evidence';
  if (!f.severity) return 'no_severity';
  if (f.triage_status === 'verified') return 'already';
  // A Retest proved the fix; Verify again would quietly undo that. Reject or Defer still work.
  if (f.triage_status === 'fixed') return 'fixed';
  return null;
}

// Checks an action before it is written. Returns an error key, or null.
export function checkAction(f, action, { note = '', duplicateOf = null } = {}) {
  if (!(action in ACTIONS)) return 'unknown_action';
  if (action === 'verify') return verifyBlock(f);
  if (action === 'reject' && !note.trim()) return 'note_required';
  if (action === 'duplicate') {
    if (!duplicateOf) return 'pick_duplicate';
    if (duplicateOf === f.id) return 'pick_duplicate';
  }
  if (f.triage_status === ACTIONS[action]) return 'already';
  return null;
}

export function auditEntry(actor, action, from, to, note = '', at = new Date().toISOString()) {
  return { at, actor, action, from: from ?? null, to: to ?? null, note: note || '' };
}

// The single update for one operator decision: the new columns plus the audit trail with one more line.
export function actionPatch(f, action, actor, { note = '', duplicateOf = null, at } = {}) {
  const to = ACTIONS[action];
  const patch = {
    triage_status: to,
    audit_trail: [...(f.audit_trail || []), auditEntry(actor, action, f.triage_status, to, note, at)],
  };
  if (action === 'duplicate') patch.duplicate_of = duplicateOf;
  else if (f.duplicate_of) patch.duplicate_of = null;
  return patch;
}

// Severity or priority change: also one audit line.
export function fieldPatch(f, field, value, actor, at) {
  const v = value || null;
  return {
    [field]: v,
    audit_trail: [...(f.audit_trail || []), auditEntry(actor, `set_${field}`, f[field] ?? null, v, '', at)],
  };
}

// ---------------------------------------------------------------- list, filters, URL
export function readFilters(params) {
  const get = (k) => (params.get(k) || '').trim();
  return { q: get('q'), project: get('project'), verdict: get('verdict'), status: get('status'), severity: get('severity'), id: get('id') };
}

export function writeFilters(filters) {
  const p = new URLSearchParams();
  for (const k of ['q', 'project', 'verdict', 'status', 'severity', 'id']) if (filters[k]) p.set(k, filters[k]);
  const s = p.toString();
  return s ? `?${s}` : '';
}

export function matches(f, filters) {
  if (filters.project && f.project_id !== filters.project) return false;
  if (filters.verdict && verdictOf(f) !== filters.verdict) return false;
  if (filters.status === 'awaiting') { if (!AWAITING.includes(f.triage_status)) return false; }
  else if (filters.status && f.triage_status !== filters.status) return false;
  if (filters.severity) {
    if (filters.severity === 'none' ? f.severity : f.severity !== filters.severity) return false;
  }
  const q = (filters.q || '').toLowerCase();
  if (q && !`${f.test_case_id} ${f.title} ${f.fingerprint}`.toLowerCase().includes(q)) return false;
  return true;
}

// Undecided first, then by severity (unset last), then newest.
export function sortFindings(list) {
  return [...list].sort((a, b) => {
    const wa = AWAITING.includes(a.triage_status) ? 0 : 1;
    const wb = AWAITING.includes(b.triage_status) ? 0 : 1;
    if (wa !== wb) return wa - wb;
    const sa = SEV_RANK[a.severity] ?? 9;
    const sb = SEV_RANK[b.severity] ?? 9;
    if (sa !== sb) return sa - sb;
    return String(b.created_at || '').localeCompare(String(a.created_at || ''));
  });
}

// "repro 3/3": failed re-runs out of the planned re-runs.
export function reproLabel(f) {
  const r = f?.repro || {};
  if (!r.attempts) return '';
  return `${r.failures ?? 0}/${r.attempts}`;
}

export function seenCount(f) {
  return Array.isArray(f?.occurrences) ? f.occurrences.length : 0;
}

export function confidencePct(f) {
  const c = Number(f?.ai_verdict?.confidence);
  return Number.isFinite(c) ? Math.round(c * 100) : null;
}

// Dashboard card: findings nobody has decided on yet, split by what the AI (or the code) said.
export function awaitingSummary(rows) {
  const out = { total: 0, confirmed: 0, suspected: 0, other: 0 };
  for (const f of rows || []) {
    if (!AWAITING.includes(f.triage_status)) continue;
    out.total += 1;
    const v = verdictOf(f);
    if (v === 'confirmed' || v === 'suspected') out[v] += 1; else out.other += 1;
  }
  return out;
}
