"""Runs an approved Test Plan for one claimed test_run (F03, F08, F15, F16).

Order of checks for every case:
  cancel requested        -> stop, keep what is done, mark the run cancelled
  not selected in the plan -> skipped
  time budget exceeded     -> skipped (the run stops; partial results are kept)
  missing credential ref   -> blocked
  environment unreachable  -> blocked (never failed)
  otherwise the adapter runs it once.
After the plan, the repro phase (F25, repro.py) re-runs every failed case and decides whether it is
a consistent failure, flaky, blocked or an execution error. Cancel and the time budget are checked
before every re-run; a case cut short stays failed with fewer re-runs.
Everything that leaves the Mac goes through the Redactor first (F05), and every result is checked
against the NormalizedTestResult schema: one that does not match is stored as an execution error.
"""
from __future__ import annotations

import logging
import mimetypes
import shutil
from pathlib import Path
from typing import Any, Callable

from . import secrets as secretsmod
from .adapters import ADAPTERS, RunContext, TestAdapter
from .budget import Budget
from .queue import Queue
from .redact import Redactor
from . import findings as findingsmod
from . import repro
from .triage_client import Prices, TriageClient, Triager
from .results import NormalizedTestResult, now_iso, summarize, validate_result

log = logging.getLogger("reprova_runner.executor")

EVIDENCE_BUCKET = "evidence"


class PlanError(Exception):
    """The job cannot run as queued (no approved plan, wrong version): an execution error."""


def _skipped(case: dict, target: dict | None, reason: str) -> NormalizedTestResult:
    return NormalizedTestResult(
        test_case_id=case["id"], target_id=case.get("target_id", ""), adapter=case.get("adapter", ""),
        access_mode=(target or {}).get("access_mode", "black_box"), state="skipped",
        title=case.get("title", ""), expected=case.get("expected", ""), actual=reason,
        started_at=now_iso(), finished_at=now_iso())


def _blocked(case: dict, target: dict | None, reason: str) -> NormalizedTestResult:
    r = _skipped(case, target, reason)
    r.state = "blocked"
    return r


def _error(case: dict, target: dict | None, detail: str) -> NormalizedTestResult:
    r = _skipped(case, target, "Execution error (engine)")
    r.state, r.execution_error = "error", detail[:500]
    return r


class Executor:
    def __init__(self, job: dict[str, Any], queue: Queue, work_dir: str | Path,
                 secret_lookup: Callable[[str, str], str | None] = secretsmod.get_client,
                 adapters: dict[str, type[TestAdapter]] | None = None,
                 budget_clock: Callable[[], float] | None = None,
                 triage_client: TriageClient | None = None, prices: Prices | None = None):
        self.job = job
        self.q = queue
        self.db = queue.db
        self.run_id = job["id"]
        self.root = Path(work_dir)
        self.secret_lookup = secret_lookup
        self.adapters = adapters or ADAPTERS
        self.budget_clock = budget_clock
        self.results: list[dict] = []
        self.evidence_paths: list[str] = []
        self.upload_failed = False
        self.triage_client = triage_client
        self.prices = prices
        self.triager: Triager | None = None
        self.redactor: Redactor | None = None
        self.findings: findingsmod.Outcome | None = None
        self.findings_error = ""

    # ---------------------------------------------------------------- setup
    def load_plan(self) -> tuple[dict, list[dict], dict[str, dict]]:
        project = self.db.get_project(self.job["project_id"])
        if not project:
            raise PlanError("project not found or not readable by the runner")
        plan = project.get("test_plan") or {}
        if plan.get("status") != "approved":
            raise PlanError("the Test Plan is not approved; only an approved plan runs")
        if self.job.get("plan_version") is not None and plan.get("version") != self.job["plan_version"]:
            raise PlanError(f"plan v{self.job['plan_version']} was queued but the approved plan is "
                            f"v{plan.get('version')}; queue the run again")
        targets = {t["id"]: t for t in project.get("targets") or []}
        return project, plan.get("cases") or [], targets

    # ---------------------------------------------------------------- run
    def run(self) -> str:
        try:
            project, cases, targets = self.load_plan()
        except PlanError as exc:
            self.q.fail(self.run_id, f"Execution error: {exc}")
            return "error"

        pid = project["id"]
        budget_cfg = project.get("budget") or {}
        budget = (Budget(budget_cfg.get("max_minutes", 60), self.budget_clock) if self.budget_clock
                  else Budget(budget_cfg.get("max_minutes", 60)))
        attempts = int(budget_cfg.get("repro_attempts", 3))

        used_targets = {c.get("target_id") for c in cases}
        found: dict[str, str] = {}
        missing: dict[str, list[str]] = {}
        for tid in used_targets:
            for ref in (targets.get(tid) or {}).get("secret_refs") or []:
                value = self.secret_lookup(pid, ref)
                if value:
                    found[ref] = value
                else:
                    missing.setdefault(tid, []).append(ref)
        redactor = Redactor(found)
        self.redactor = redactor

        work = self.root / pid / self.run_id
        work.mkdir(parents=True, exist_ok=True)
        ctx = RunContext(project_id=pid, run_id=self.run_id, work_dir=work, secrets=found)
        live: dict[str, TestAdapter] = {}
        blocked_reason: dict[str, str | None] = {}
        stop: str | None = None
        failed: list[tuple[int, dict, dict]] = []   # (index in self.results, case, target)
        log.info("run %s: %d case(s), budget %s min, %d repro attempt(s)",
                 self.run_id, len(cases), budget_cfg.get("max_minutes", 60), attempts)
        try:
            for case in cases:
                if self.q.cancel_requested(self.run_id):
                    stop = "cancelled"
                    break
                target = targets.get(case.get("target_id"))
                if not case.get("selected", True):
                    r = _skipped(case, target, "Not selected in the Test Plan")
                elif stop == "budget" or budget.exceeded():
                    stop = "budget"
                    r = _skipped(case, target, "Not run: the time budget was exceeded")
                elif target is None:
                    r = _error(case, None, f"case refers to unknown target {case.get('target_id')!r}")
                elif missing.get(target["id"]):
                    refs = ", ".join(missing[target["id"]])
                    r = _blocked(case, target, f"Credential ref not in the Keychain: {refs}")
                else:
                    adapter_cls = self.adapters.get(case.get("adapter", ""))
                    if adapter_cls is None:
                        r = _error(case, target, f"no adapter named {case.get('adapter')!r}")
                    else:
                        if target["id"] not in live:
                            live[target["id"]] = adapter_cls(target, ctx)
                            blocked_reason[target["id"]] = live[target["id"]].validate_configuration()
                        if blocked_reason[target["id"]]:
                            r = _blocked(case, target, blocked_reason[target["id"]])
                        else:
                            r = self._execute(live[target["id"]], case, target, 1, ctx, budget)
                r.attempts = [repro.attempt_record(1, r)] if r.state not in ("skipped", "blocked") else []
                self._record(r, redactor, work, pid)
                if r.state == "failed":
                    failed.append((len(self.results) - 1, case, target))
            if stop is None and attempts > 0 and failed:
                stop = self._repro_phase(failed, attempts, live, ctx, budget, redactor, work, pid)
        finally:
            for a in live.values():
                a.cleanup()

        self._save_findings(project, cases, attempts, targets, work)
        return self._close(stop, budget, work)

    # ---------------------------------------------------------------- F48 findings
    def _save_findings(self, project: dict, cases: list[dict], attempts: int,
                       targets: dict[str, dict], work: Path) -> None:
        """Failures become findings (or new occurrences of one). A database problem here never
        fails the run: the results are already saved, and the note goes into runs.error."""
        client = project.get("client") or {}
        self.triager = Triager(
            self.triage_client, enabled=client.get("ai_enabled", True) is not False,
            max_usd=(project.get("budget") or {}).get("max_ai_usd", 1), prices=self.prices,
            language=project.get("report_language") or "en", redactor=self.redactor, local_dir=work,
            environment={"build": self.job.get("build") or {},
                         "targets": {tid: {"target_kind": t.get("kind", ""), "environment": t.get("environment", ""),
                                           "access_mode": t.get("access_mode", "black_box")}
                                     for tid, t in targets.items()}})
        try:
            self.findings = findingsmod.record(self.db, project, self.run_id, self.results, cases, attempts,
                                               triage=self.triager)
        except Exception as exc:
            log.exception("could not save findings for run %s", self.run_id)
            self.findings_error = f"Findings could not be saved: {type(exc).__name__}: {exc}"[:400]

    # ---------------------------------------------------------------- per case
    def _execute(self, adapter: TestAdapter, case: dict, target: dict, attempt: int,
                 ctx: RunContext, budget: Budget) -> NormalizedTestResult:
        ctx.case_timeout_s = min(60.0, max(5.0, budget.remaining_seconds()))
        try:
            return adapter.execute(case, attempt)
        except Exception as exc:  # an adapter crash is our problem, not the product's
            log.exception("adapter crashed on %s (attempt %d)", case.get("id"), attempt)
            return _error(case, target, f"{type(exc).__name__}: {exc}")

    def _upload(self, names: list[str], redactor: Redactor, work: Path, pid: str) -> list[str]:
        uploaded = []
        for name in names:
            local = work / name
            if not local.exists():
                continue
            redactor.file(local)
            path = f"{pid}/{self.run_id}/{name}"
            try:
                ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
                if name.endswith(".py"):
                    ctype = "text/x-python"
                self.db.upload(EVIDENCE_BUCKET, path, local.read_bytes(), ctype)
                uploaded.append(path)
            except Exception as exc:
                self.upload_failed = True
                log.warning("evidence upload failed for %s: %s", name, exc)
        return uploaded

    # ---------------------------------------------------------------- F25 repro phase
    def _repro_phase(self, failed: list[tuple[int, dict, dict]], attempts: int, live: dict[str, TestAdapter],
                     ctx: RunContext, budget: Budget, redactor: Redactor, work: Path, pid: str) -> str | None:
        log.info("repro phase: %d failed case(s), %d re-run(s) each", len(failed), attempts)
        stop: str | None = None
        for idx, case, target in failed:
            data = self.results[idx]
            error_detail = ""
            for n in range(2, attempts + 2):
                if self.q.cancel_requested(self.run_id):
                    stop = "cancelled"
                    break
                if budget.exceeded():
                    stop = "budget"
                    break
                again = self._execute(live[target["id"]], case, target, n, ctx, budget)
                again.actual = redactor.text(again.actual)
                data["attempts"].append(redactor.obj(repro.attempt_record(n, again)))
                data["evidence"] += [p for p in self._upload(again.evidence, redactor, work, pid)
                                     if p not in data["evidence"]]
                if again.state == "error" and not error_detail:
                    error_detail = redactor.text(again.execution_error)
                self.q.beat()
            kind = repro.apply(data, attempts, error_detail)
            if data["state"] == "failed":   # consistent, or cut short: it becomes a finding
                name = repro.repro_file_name(case["id"])
                (work / name).write_text(repro.repro_file_text(case, pid, repro.repro_summary(data, attempts)),
                                         encoding="utf-8")
                data["evidence"] += self._upload([name], redactor, work, pid)
            self.evidence_paths = list(dict.fromkeys(self.evidence_paths + data["evidence"]))
            problems = validate_result(data)
            if problems:
                log.error("re-run result for %s does not match the schema: %s", case.get("id"), problems)
                evidence, tries = data["evidence"], data["attempts"]
                data.clear()
                data.update(_error(case, target, "Result does not match NormalizedTestResult: "
                                   + "; ".join(problems[:3])).to_dict(), evidence=evidence, attempts=tries)
            log.info("repro %s: %s (%s)", case.get("id"), kind, repro.repro_summary(data, attempts))
            self.q.progress(self.run_id, {"results": self.results, "summary": summarize(self.results),
                                          "evidence_paths": self.evidence_paths})
            if stop:
                break
        return stop

    def _record(self, r: NormalizedTestResult, redactor: Redactor, work: Path, pid: str) -> None:
        r.actual = redactor.text(r.actual)
        r.expected = redactor.text(r.expected)
        r.execution_error = redactor.text(r.execution_error)
        r.attempts = redactor.obj(r.attempts)
        uploaded = self._upload(r.evidence, redactor, work, pid)
        r.evidence = uploaded
        self.evidence_paths += uploaded
        data = r.to_dict()
        problems = validate_result(data)
        if problems:  # a malformed result is our engine's fault, never the product's
            log.error("result for %s does not match the schema: %s", data.get("test_case_id"), problems)
            case = {"id": str(data.get("test_case_id") or "?"), "target_id": str(data.get("target_id") or ""),
                    "adapter": str(data.get("adapter") or ""), "title": str(data.get("title") or ""),
                    "expected": str(data.get("expected") or "")}
            data = _error(case, None, "Result does not match NormalizedTestResult: " + "; ".join(problems[:3])).to_dict()
            data["evidence"] = uploaded
        self.results.append(data)
        self.q.progress(self.run_id, {"results": self.results, "summary": summarize(self.results),
                                      "evidence_paths": self.evidence_paths})
        self.q.beat()

    # ---------------------------------------------------------------- end of run
    def _output(self) -> dict:
        """What goes into runs.output when the run closes (a retest adds its own). "ai" says
        whether the client's AI switch was on for this run (F29), read once when it started."""
        out = {"findings": self.findings.stats()} if self.findings else {}
        if self.triager:
            out["ai"] = "on" if self.triager.enabled else "off"
        return out

    def _close(self, stop: str | None, budget: Budget, work: Path) -> str:
        fields = {"results": self.results, "summary": summarize(self.results),
                  "evidence_paths": self.evidence_paths}
        output = self._output()
        if output:
            fields["output"] = output
        if self.triager:
            fields["ai_cost_usd"] = round(self.triager.spent, 4)
        if not self.upload_failed:
            shutil.rmtree(work, ignore_errors=True)   # evidence is in Storage now
        if stop == "cancelled" or self.q.cancel_requested(self.run_id):
            self.q.mark_cancelled(self.run_id, fields)
            log.info("run %s cancelled after %d case(s)", self.run_id, len(self.results))
            return "cancelled"
        if stop == "budget":
            fields["error"] = (f"Stopped: time budget of {budget.max_seconds / 60:.0f} min exceeded "
                               f"after {budget.elapsed_minutes():.1f} min; partial results kept")
        if self.upload_failed:
            fields["error"] = ((fields.get("error") or "") + " Some evidence could not be uploaded; "
                               "it is kept in the runner's work folder.").strip()
        if self.findings_error:
            fields["error"] = ((fields.get("error") or "") + " " + self.findings_error).strip()
        if not self.q.finish(self.run_id, summary=fields.pop("summary"), results=fields.pop("results"),
                             extra=fields):
            if self.q.cancel_requested(self.run_id):
                self.q.mark_cancelled(self.run_id, {"results": self.results, "summary": summarize(self.results),
                                                    "evidence_paths": self.evidence_paths})
                return "cancelled"
        log.info("run %s done: %s", self.run_id, summarize(self.results))
        return "done"
