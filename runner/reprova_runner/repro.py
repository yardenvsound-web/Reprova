"""F25 reproduction: re-run failed cases after the plan, and decide what the failure is.

The executor runs the whole plan once, then re-runs every `failed` case `attempts` times
(projects.budget.repro_attempts, default 3). The rules are code, never the model:

  any re-run is `error`    -> execution error (our engine), a finding the AI never sees
  any re-run is `blocked`  -> blocked (the environment went away), no finding
  any re-run passed        -> flaky, no finding, never sent to the AI
  every planned re-run failed -> consistent failure: goes on to fingerprint and triage
  stopped early (cancel or time budget) -> stays failed, but `failures < attempts`,
                                           so the verdict can never be confirmed

`attempts[]` on a result keeps the original run as n=1 and the re-runs as n=2.. .
"3 / 3 failed" counts re-runs only: `repro_summary()` gives {attempts, ran, failures}.
"""
from __future__ import annotations

import json
import pprint
from typing import Any

from .results import NormalizedTestResult

ERROR, BLOCKED, FLAKY, CONSISTENT, INCOMPLETE = "error", "blocked", "flaky", "consistent", "incomplete"


def attempt_record(n: int, r: NormalizedTestResult) -> dict:
    return {"n": n, "state": r.state, "actual": r.actual, "duration_ms": r.duration_ms}


def reruns(result: dict) -> list[dict]:
    return [a for a in result.get("attempts") or [] if a.get("n", 1) > 1]


def classify(rerun_states: list[str], planned: int) -> str:
    """What a failed case is after its re-runs. Order matters: an engine error hides everything
    else, and a pass proves the failure is not reliable."""
    if ERROR in rerun_states:
        return ERROR
    if BLOCKED in rerun_states:
        return BLOCKED
    if "passed" in rerun_states:
        return FLAKY
    if len(rerun_states) >= planned and all(s == "failed" for s in rerun_states):
        return CONSISTENT
    return INCOMPLETE


def repro_summary(result: dict, planned: int) -> dict[str, int]:
    """For findings.repro: `attempts` is what was planned, so a run cut short has
    failures < attempts and the triage rules downgrade it from confirmed."""
    runs = reruns(result)
    return {"attempts": planned, "ran": len(runs), "failures": sum(1 for a in runs if a["state"] == "failed")}


def apply(result: dict, planned: int, error_detail: str = "") -> str:
    """Set the result's final state from its re-runs. Returns the classification."""
    runs = reruns(result)
    kind = classify([a["state"] for a in runs], planned)
    if kind == ERROR:
        bad = next(a for a in runs if a["state"] == ERROR)
        result["state"] = "error"
        result["execution_error"] = (f"Re-run {bad['n'] - 1}: " + (error_detail or bad["actual"] or "engine error"))[:500]
    elif kind == BLOCKED:
        bad = next(a for a in runs if a["state"] == BLOCKED)
        result["state"] = "blocked"
        result["actual"] = f"Re-run {bad['n'] - 1} blocked: {bad['actual']}"
    elif kind == FLAKY:
        s = repro_summary(result, planned)
        result["state"] = "flaky"
        result["actual"] = f"{result['actual']} (failed {s['failures']} of {s['ran']} re-runs)"
    # CONSISTENT and INCOMPLETE stay `failed`, with `actual` untouched: the fingerprint reads it.
    return kind


def repro_file_name(case_id: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in case_id)
    return f"{safe}.repro.py"


def repro_file_text(case: dict[str, Any], project_id: str, summary: dict[str, int]) -> str:
    """A repro file derived from the Test Case (steps_origin = derived). It holds the case
    exactly as it ran, so Retest (F31, retest.py) can run it again: it fails while the bug
    exists and passes after the fix. Secret values are never in a case, only ref names."""
    keep = ("id", "target_id", "adapter", "title", "requirement", "preconditions", "expected", "steps")
    body = pprint.pformat({k: case[k] for k in keep if k in case}, sort_dicts=False, width=100)
    return (
        f'"""Reprova repro for {case.get("id", "?")}: {case.get("title", "")}\n\n'
        f"Derived from the Test Case (not walked by hand). On the original run it failed\n"
        f"{summary['failures']} of {summary['attempts']} re-runs.\n"
        f"Retest it from the Findings screen; the runner reads CASE as data and never runs this file.\n"
        f'"""\n'
        f"PROJECT_ID = {json.dumps(project_id)}\n"
        f"CASE = {body}\n"
    )
