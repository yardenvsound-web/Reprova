"""Retest after a fix (F31): run the repro file of each chosen finding against the new build.

A retest job is a `runs` row with kind = 'retest', payload {finding_ids[]}, the new build, and
retest_of = the run the findings came from. For each finding:

  not verified                      -> left out (output.retest.skipped, with the reason)
  repro file missing or not data    -> inconclusive, with the reason
  every attempt passed              -> passed         (record_retest marks the finding fixed)
  any attempt failed                -> still_failing  (stays open; the run joins its occurrences)
  error or blocked, no failure      -> inconclusive   (the finding does not change)
  cancel or time budget before it   -> inconclusive, "not run"

The repro file is data, never code: CASE and PROJECT_ID are read with ast.literal_eval, and a file
that holds anything else in those names is refused. Nothing is sent to the AI: a retest creates no
findings. A failure with another fingerprint than the finding's stays still_failing, with a note.
The runner may not change triage_status itself, so after the run is done it calls the RPC
record_retest(run_id) (supabase/m6.sql), which applies output.retest to the findings.
"""
from __future__ import annotations

import ast
import logging
from typing import Any

from . import fingerprint as fp
from .adapters import RunContext, TestAdapter
from .budget import Budget
from .executor import EVIDENCE_BUCKET, Executor, _blocked, _error, _skipped
from .redact import Redactor
from .results import summarize

log = logging.getLogger("reprova_runner.retest")

PASSED, STILL_FAILING, INCONCLUSIVE = "passed", "still_failing", "inconclusive"
CASE_KEYS = ("id", "target_id", "adapter", "steps")


class ReproError(Exception):
    """The repro file cannot be used (missing, not plain data, or for another project or case)."""


def parse_repro(text: str) -> tuple[dict[str, Any], str]:
    """CASE and PROJECT_ID from a repro file, without running it."""
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise ReproError(f"repro file is not valid Python: {exc.msg}") from exc
    values: dict[str, Any] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                and node.targets[0].id in ("CASE", "PROJECT_ID"):
            try:
                values[node.targets[0].id] = ast.literal_eval(node.value)
            except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError) as exc:
                raise ReproError(f"{node.targets[0].id} in the repro file is not plain data") from exc
    case, pid = values.get("CASE"), values.get("PROJECT_ID")
    if not isinstance(case, dict) or any(k not in case for k in CASE_KEYS):
        raise ReproError("repro file has no usable CASE")
    if not isinstance(pid, str):
        raise ReproError("repro file has no PROJECT_ID")
    return case, pid


def repro_path(finding: dict) -> str:
    repro = finding.get("repro") or {}
    if repro.get("repro_file"):
        return repro["repro_file"]
    for e in repro.get("evidence") or []:
        if e.get("kind") == "repro" or str(e.get("path", "")).endswith(".repro.py"):
            return e["path"]
    return ""


def decide(states: list[str], planned: int) -> str:
    if "failed" in states:
        return STILL_FAILING
    if len(states) >= planned and all(s == "passed" for s in states):
        return PASSED
    return INCONCLUSIVE


class Retest(Executor):
    def run(self) -> str:
        project = self.db.get_project(self.job["project_id"])
        if not project:
            self.q.fail(self.run_id, "Execution error: project not found or not readable by the runner")
            return "error"
        pid = project["id"]
        ids = [str(i) for i in (self.job.get("payload") or {}).get("finding_ids") or []]
        if not ids:
            self.q.fail(self.run_id, "Execution error: the retest has no finding_ids")
            return "error"
        found = {f["id"]: f for f in self.db.get_findings(pid, ids)}
        targets = {t["id"]: t for t in project.get("targets") or []}
        budget_cfg = project.get("budget") or {}
        planned = max(1, int(budget_cfg.get("repro_attempts", 3)))
        budget = (Budget(budget_cfg.get("max_minutes", 60), self.budget_clock) if self.budget_clock
                  else Budget(budget_cfg.get("max_minutes", 60)))

        outcome: list[dict] = []
        skipped: list[dict] = []
        jobs: list[tuple[dict, dict]] = []          # (finding, case)
        for fid in ids:
            f = found.get(fid)
            if not f:
                skipped.append({"finding_id": fid, "reason": "finding not found in this project"})
            elif f.get("triage_status") != "verified":
                skipped.append({"finding_id": fid, "reason": f"finding is {f.get('triage_status')}, not verified"})
            else:
                try:
                    case = self._load_case(f, pid)
                    jobs.append((f, case))
                except ReproError as exc:
                    outcome.append(self._entry(f, INCONCLUSIVE, 0, 0, str(exc)))

        # credentials for the targets these cases use (same rule as a test run)
        secrets: dict[str, str] = {}
        missing: dict[str, list[str]] = {}
        for tid in {c.get("target_id") for _, c in jobs}:
            for ref in (targets.get(tid) or {}).get("secret_refs") or []:
                value = self.secret_lookup(pid, ref)
                if value:
                    secrets[ref] = value
                else:
                    missing.setdefault(tid, []).append(ref)
        redactor = Redactor(secrets)
        self.redactor = redactor
        work = self.root / pid / self.run_id
        work.mkdir(parents=True, exist_ok=True)
        ctx = RunContext(project_id=pid, run_id=self.run_id, work_dir=work, secrets=secrets)
        live: dict[str, TestAdapter] = {}
        blocked_reason: dict[str, str | None] = {}
        stop: str | None = None
        log.info("retest %s: %d finding(s), %d attempt(s) each", self.run_id, len(jobs), planned)
        try:
            for f, case in jobs:
                if stop is None and self.q.cancel_requested(self.run_id):
                    stop = "cancelled"
                if stop is None and budget.exceeded():
                    stop = "budget"
                target = targets.get(case.get("target_id"))
                if stop:
                    r = _skipped(case, target, "Not run: the retest was cancelled" if stop == "cancelled"
                                 else "Not run: the time budget was exceeded")
                    self._record(r, redactor, work, pid)
                    outcome.append(self._entry(f, INCONCLUSIVE, 0, 0, "not run"))
                    continue
                r, states = self._attempts(f, case, target, planned, missing, live, blocked_reason, ctx, budget)
                self._record(r, redactor, work, pid)
                result = decide(states, planned)
                failures = states.count("failed")
                reason = ""
                if result == STILL_FAILING:
                    data = self.results[-1]
                    if fp.for_result(data) != f.get("fingerprint"):
                        reason = "different failure"
                elif result == INCONCLUSIVE:
                    reason = self.results[-1].get("execution_error") or self.results[-1].get("actual") or ""
                outcome.append(self._entry(f, result, len(states), failures, reason))
                log.info("retest %s: %s (%d attempt(s), %d failed)", case.get("id"), result, len(states), failures)
        finally:
            for a in live.values():
                a.cleanup()

        retest = {"results": outcome, "skipped": skipped,
                  PASSED: sum(1 for o in outcome if o["result"] == PASSED),
                  STILL_FAILING: sum(1 for o in outcome if o["result"] == STILL_FAILING),
                  INCONCLUSIVE: sum(1 for o in outcome if o["result"] == INCONCLUSIVE)}
        self.retest_output = retest
        status = self._close(stop, budget, work)
        if status == "done":
            self._apply(retest)
        return status

    # ---------------------------------------------------------------- helpers
    def _load_case(self, finding: dict, pid: str) -> dict:
        path = repro_path(finding)
        if not path:
            raise ReproError("no repro file on this finding")
        try:
            raw = self.db.download(EVIDENCE_BUCKET, path)
        except Exception as exc:
            raise ReproError(f"repro file could not be read ({type(exc).__name__}); "
                             "it may have been deleted by the retention policy") from exc
        text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
        case, file_pid = parse_repro(text)
        if file_pid != pid:
            raise ReproError("repro file belongs to another project")
        if case.get("id") != finding.get("test_case_id"):
            raise ReproError(f"repro file is for case {case.get('id')}, not {finding.get('test_case_id')}")
        return case

    def _attempts(self, finding: dict, case: dict, target: dict | None, planned: int,
                  missing: dict[str, list[str]], live: dict[str, TestAdapter],
                  blocked_reason: dict[str, str | None], ctx: RunContext, budget: Budget):
        """Run the case up to `planned` times. Stops at the first attempt that is not a pass:
        one failure already means still failing, and an error or block makes it inconclusive."""
        if target is None:
            return _error(case, None, f"case refers to unknown target {case.get('target_id')!r}"), ["error"]
        if missing.get(target["id"]):
            return _blocked(case, target, "Credential ref not in the Keychain: " + ", ".join(missing[target["id"]])), ["blocked"]
        adapter_cls = self.adapters.get(case.get("adapter", ""))
        if adapter_cls is None:
            return _error(case, target, f"no adapter named {case.get('adapter')!r}"), ["error"]
        if target["id"] not in live:
            live[target["id"]] = adapter_cls(target, ctx)
            blocked_reason[target["id"]] = live[target["id"]].validate_configuration()
        if blocked_reason[target["id"]]:
            return _blocked(case, target, blocked_reason[target["id"]]), ["blocked"]

        states: list[str] = []
        tries: list[dict] = []
        evidence: list[str] = []
        last = None
        for n in range(1, planned + 1):
            if n > 1 and (budget.exceeded() or self.q.cancel_requested(self.run_id)):
                break
            last = self._execute(live[target["id"]], case, target, n, ctx, budget)
            states.append(last.state)
            tries.append({"n": n, "state": last.state, "actual": last.actual, "duration_ms": last.duration_ms})
            evidence += [e for e in last.evidence if e not in evidence]
            self.q.beat(self.run_id)
            if last.state != "passed":
                break
        last.evidence = evidence
        last.attempts = tries
        return last, states

    @staticmethod
    def _entry(finding: dict, result: str, attempts: int, failures: int, reason: str) -> dict:
        return {"finding_id": finding["id"], "case_id": finding.get("test_case_id", ""), "result": result,
                "attempts": attempts, "failures": failures, "reason": reason[:300]}

    def _output(self) -> dict:
        # saved with the run, before record_retest reads it
        return {"retest": getattr(self, "retest_output", {})}

    def _apply(self, retest: dict) -> None:
        """record_retest marks the findings and stores its counts in output.retest.applied (the
        runner may not update a run once it is done). A failure here never changes the run's
        status: the results are saved, applied stays empty, and calling record_retest again later
        is safe (it is idempotent)."""
        try:
            applied = self.db.record_retest(self.run_id)
            log.info("retest %s applied: %s", self.run_id, applied)
        except Exception:
            log.exception("record_retest failed for %s; the findings were not updated", self.run_id)
