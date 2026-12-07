"""F37: evidence retention. Deletes a closed run's evidence files once the run is older than the
client's retention_days.

  python -m reprova_runner cleanup [--dry-run]

The worker also runs it when the runner starts and then every 24 hours, so a Mac that was off
catches up the next time the runner comes up.

Rules:
  - age is measured from the run's finished_at, never from the file's date in Storage;
  - only `test_run` and `retest` runs that are done, error or cancelled, and not cleaned before
    (runs.output.retention is empty), or cleaned before with repro files kept: once their finding is
    closed, the next cleanup deletes them too;
  - retention_days comes from projects.client; missing, not a whole number, or outside 7..365 -> 30;
  - kept: the *.repro.py files of open findings (verified, pending, needs_manual_triage, investigate,
    deferred), because a Retest needs them. The `reports` bucket (reports and PDFs) is never touched;
  - each finding's repro.evidence item whose file was deleted gets purged_at (the runner may update
    `repro`); the finding, its decisions and its audit_trail stay;
  - the run gets output.retention {purged_at, files, bytes, kept[]} through the RPC record_retention
    (the runner may not update a closed run).
--dry-run lists what would go and changes nothing.
"""
from __future__ import annotations

import copy
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

log = logging.getLogger("reprova_runner.cleanup")

EVIDENCE_BUCKET = "evidence"
DEFAULT_DAYS, MIN_DAYS, MAX_DAYS = 30, 7, 365
OPEN = ("verified", "pending", "needs_manual_triage", "investigate", "deferred")
EVERY_SECONDS = 24 * 3600


def retention_days(project: dict) -> int:
    value = (project.get("client") or {}).get("retention_days")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        return DEFAULT_DAYS
    value = int(value)
    return value if MIN_DAYS <= value <= MAX_DAYS else DEFAULT_DAYS


def repro_paths(finding: dict) -> set[str]:
    repro = finding.get("repro") or {}
    paths = {repro["repro_file"]} if repro.get("repro_file") else set()
    for e in repro.get("evidence") or []:
        p = str((e or {}).get("path") or "")
        if p.endswith(".repro.py") or (e or {}).get("kind") == "repro":
            paths.add(p)
    return paths


@dataclass
class RunPlan:
    run_id: str
    project_id: str
    finished_at: str
    delete: list[dict] = field(default_factory=list)   # [{path, size}]
    kept: list[str] = field(default_factory=list)

    @property
    def bytes(self) -> int:
        return sum(int(f.get("size") or 0) for f in self.delete)


@dataclass
class Report:
    dry_run: bool
    runs: list[RunPlan] = field(default_factory=list)
    findings_marked: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def files(self) -> int:
        return sum(len(r.delete) for r in self.runs)

    @property
    def bytes(self) -> int:
        return sum(r.bytes for r in self.runs)

    def summary(self) -> str:
        verb = "would delete" if self.dry_run else "deleted"
        return (f"retention: {len(self.runs)} run(s), {verb} {self.files} file(s), {self.bytes / 1_048_576:.1f} MB"
                f", {self.findings_marked} finding(s) marked" + (f", {len(self.errors)} error(s)" if self.errors else ""))


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))


def run_cleanup(db: Any, *, dry_run: bool = False, clock: Callable[[], datetime] = utcnow) -> Report:
    now = clock()
    report = Report(dry_run=dry_run)
    for project in db.retention_projects():
        pid = project["id"]
        days = retention_days(project)
        cutoff = now - timedelta(days=days)
        try:
            runs = [r for r in db.retention_runs(pid, cutoff.isoformat())
                    if r.get("finished_at") and _parse(r["finished_at"]) < cutoff]   # double-check the age
            if not runs:
                continue
            findings = db.project_findings(pid)
            protected = set().union(*[repro_paths(f) for f in findings if f.get("triage_status") in OPEN] or [set()])
            deleted: set[str] = set()
            for run in runs:
                plan = RunPlan(run["id"], pid, run["finished_at"])
                for f in db.list_files(EVIDENCE_BUCKET, f"{pid}/{run['id']}"):
                    (plan.kept.append(f["path"]) if f["path"] in protected else plan.delete.append(f))
                prior = (run.get("output") or {}).get("retention") or {}
                if prior and not plan.delete and sorted(plan.kept) == sorted(prior.get("kept") or []):
                    continue          # cleaned before; its repro files are still needed
                report.runs.append(plan)
                log.info("retention %s: run %s finished %s (> %d days): %d file(s) to delete, %d kept",
                         "dry-run" if dry_run else "", run["id"], run["finished_at"], days, len(plan.delete), len(plan.kept))
                if dry_run:
                    continue
                paths = [f["path"] for f in plan.delete]
                if paths:
                    db.remove_files(EVIDENCE_BUCKET, paths)
                deleted.update(paths)
                db.record_retention(run["id"], {"purged_at": now.isoformat(),
                                                "files": int(prior.get("files") or 0) + len(paths),
                                                "bytes": int(prior.get("bytes") or 0) + plan.bytes,
                                                "kept": plan.kept, "days": days})
            if not dry_run and deleted:
                report.findings_marked += _mark_findings(db, findings, deleted, now.isoformat())
        except Exception as exc:   # one project's trouble never stops the others
            log.exception("retention failed for project %s", pid)
            report.errors.append(f"{pid}: {type(exc).__name__}: {exc}"[:300])
    log.info(report.summary())
    return report


def _mark_findings(db: Any, findings: list[dict], deleted: set[str], at: str) -> int:
    marked = 0
    for f in findings:
        repro = copy.deepcopy(f.get("repro") or {})
        changed = False
        for e in repro.get("evidence") or []:
            if e and e.get("path") in deleted and not e.get("purged_at"):
                e["purged_at"] = at
                changed = True
        if changed:
            db.update_finding(f["id"], {"repro": repro})
            marked += 1
    return marked


class Scheduler:
    """Runs the cleanup when the runner starts and then every 24 hours (monotonic clock)."""

    def __init__(self, db: Any, every: float = EVERY_SECONDS, clock: Callable[[], float] | None = None):
        import time
        self.db, self.every, self.clock = db, every, clock or time.monotonic
        self.last: float | None = None

    def tick(self) -> Report | None:
        now = self.clock()
        if self.last is not None and now - self.last < self.every:
            return None
        self.last = now
        try:
            return run_cleanup(self.db)
        except Exception:
            log.exception("retention cleanup failed")
            return None
