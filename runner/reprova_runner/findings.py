"""Turn a finished run's failures into findings (F48), after the repro phase (F25).

Which results become findings:
  failed -> a finding. A new one goes through AI triage (triage_client.Triager) BEFORE it is
            inserted, because the runner may not change triage_status afterwards
  error  -> a finding with verdict execution_error, set by code; it is never sent to the AI,
            has no Verify, and never goes into a report
  flaky, blocked, skipped, passed -> no finding

Same fingerprint already in the project -> the run is added to `occurrences` of that finding and
nothing else changes (not its triage_status, even when rejected; a fixed finding that comes back
is reopened by Retest in Milestone 6). The runner may only touch ai_verdict, repro and occurrences.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from . import fingerprint as fp
from . import repro
from .db import DuplicateFinding
from .results import now_iso

log = logging.getLogger("reprova_runner.findings")

KINDS = {".png": "screenshot", ".jpg": "screenshot", ".jpeg": "screenshot", ".zip": "trace", ".py": "repro"}


@dataclass
class Outcome:
    created: list[tuple[dict, dict]] = field(default_factory=list)   # (finding row, result) - triage input
    linked: list[str] = field(default_factory=list)                   # finding ids that got an occurrence

    def stats(self) -> dict[str, int]:
        return {"created": len(self.created), "linked": len(self.linked)}


def evidence_list(paths: list[str]) -> list[dict]:
    out = []
    for i, path in enumerate(paths, 1):
        ext = "." + path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""
        out.append({"id": f"ev{i}", "kind": KINDS.get(ext, "log"), "path": path})
    return out


def describe_steps(case: dict) -> list[str]:
    """Readable repro steps derived from the Test Case. Only ref names, never secret values."""
    steps = []
    for s in case.get("steps") or []:
        rest = ", ".join(f"{k}={v}" for k, v in s.items() if k != "action")
        steps.append(f"{s.get('action', '?')} {rest}".strip())
    return steps


def code_verdict(evidence: list[dict]) -> dict:
    return {"verdict": "execution_error", "confidence": 1.0,
            "reasoning": "The test engine failed (state error). This is not a product bug and is not sent to the AI.",
            "root_cause": {"text": "", "is_hypothesis": True}, "fix_options": [], "fix_prompt": "",
            "evidence_refs": [e["id"] for e in evidence], "model": "code", "prompt_version": "none"}


def new_row(project: dict, run_id: str, result: dict, case: dict, planned: int) -> dict:
    evidence = evidence_list(result.get("evidence") or [])
    repro_file = next((e["path"] for e in evidence if e["kind"] == "repro"), "")
    is_error = result["state"] == "error"
    return {
        "owner_id": project.get("owner_id"),
        "project_id": project["id"],
        "run_id": run_id,
        "test_case_id": result["test_case_id"],
        "target_id": result.get("target_id") or None,
        "fingerprint": fp.for_result(result),
        "title": result.get("title") or case.get("title") or result["test_case_id"],
        "triage_status": "pending",
        "ai_verdict": code_verdict(evidence) if is_error else {},
        "repro": {**repro.repro_summary(result, planned), "steps": describe_steps(case),
                  "steps_origin": "derived", "repro_file": repro_file, "evidence": evidence},
        "expected": result.get("expected", ""),
        "actual": result.get("execution_error") if is_error else result.get("actual", ""),
        "occurrences": [run_id],
        "audit_trail": [{"at": now_iso(), "actor": "system", "action": "created", "from": None,
                         "to": "pending", "note": f"run {run_id}"}],
    }


def _link(db, existing: dict, run_id: str, out: Outcome) -> None:
    occ = list(existing.get("occurrences") or [])
    if run_id not in occ:
        occ.append(run_id)
        db.update_finding(existing["id"], {"occurrences": occ})
    out.linked.append(existing["id"])


Triage = Callable[[dict, dict, dict], tuple[dict, str, list[dict]]]


def record(db, project: dict, run_id: str, results: list[dict], cases: list[dict], planned: int,
           triage: Triage | None = None) -> Outcome:
    """Duplicates are found first, so a known failure is never sent to the AI again."""
    by_id = {c["id"]: c for c in cases}
    out = Outcome()
    seen: set[str] = set()
    for result in results:
        if result.get("state") not in ("failed", "error"):
            continue
        row = new_row(project, run_id, result, by_id.get(result["test_case_id"], {}), planned)
        if row["fingerprint"] in seen:      # two results of one run with the same fingerprint
            continue
        seen.add(row["fingerprint"])
        existing = db.find_finding(project["id"], row["fingerprint"])
        if existing:
            _link(db, existing, run_id, out)
            continue
        if triage and result["state"] == "failed":
            verdict, status, audit = triage(row, result, by_id.get(result["test_case_id"], {}))
            row["ai_verdict"], row["triage_status"] = verdict, status
            row["audit_trail"] += audit
        try:
            out.created.append((db.insert_finding(row), result))
        except DuplicateFinding:            # another runner inserted it between our read and write
            _link(db, db.find_finding(project["id"], row["fingerprint"]), run_id, out)
    log.info("findings for run %s: %s", run_id, out.stats())
    return out
