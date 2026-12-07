"""F25: the repro phase and its rules (Milestone 4)."""
from __future__ import annotations

import ast

import pytest

from reprova_runner import repro
from test_executor import PID, ScriptedAdapter, case, go, reset, setup, states  # noqa: F401  (reset is autouse)


# ---------------------------------------------------------------- rules, no runner
@pytest.mark.parametrize("states_, planned, kind", [
    (["failed", "failed", "failed"], 3, repro.CONSISTENT),
    (["failed", "passed", "failed"], 3, repro.FLAKY),
    (["passed", "error", "failed"], 3, repro.ERROR),          # an engine error hides everything else
    (["failed", "blocked", "passed"], 3, repro.BLOCKED),
    (["failed"], 3, repro.INCOMPLETE),                        # cut short by cancel or budget
    ([], 3, repro.INCOMPLETE),
])
def test_classify(states_, planned, kind):
    assert repro.classify(states_, planned) == kind


def result_with(*rerun_states, original="failed"):
    attempts = [{"n": 1, "state": original, "actual": "500", "duration_ms": 1}]
    attempts += [{"n": i + 2, "state": s, "actual": f"try {i + 2}", "duration_ms": 1} for i, s in enumerate(rerun_states)]
    return {"state": original, "actual": "Expected 400, got 500", "execution_error": "", "attempts": attempts}


def test_summary_counts_reruns_only_and_keeps_the_planned_number():
    assert repro.repro_summary(result_with("failed", "failed", "failed"), 3) == {"attempts": 3, "ran": 3, "failures": 3}
    # cut short after one re-run: 1 of 3 failed, so the verdict can never be confirmed
    assert repro.repro_summary(result_with("failed"), 3) == {"attempts": 3, "ran": 1, "failures": 1}


def test_apply_keeps_actual_for_a_consistent_failure():
    r = result_with("failed", "failed", "failed")
    assert repro.apply(r, 3) == repro.CONSISTENT
    assert r["state"] == "failed" and r["actual"] == "Expected 400, got 500"


def test_apply_flaky_error_and_blocked():
    r = result_with("failed", "passed", "failed")
    repro.apply(r, 3)
    assert r["state"] == "flaky" and "failed 2 of 3 re-runs" in r["actual"]

    r = result_with("failed", "error")
    repro.apply(r, 3, "TimeoutError: browser closed")
    assert r["state"] == "error" and r["execution_error"] == "Re-run 2: TimeoutError: browser closed"

    r = result_with("blocked")
    repro.apply(r, 3)
    assert r["state"] == "blocked" and r["actual"].startswith("Re-run 1 blocked")


def test_repro_file_is_valid_python_with_the_case():
    c = {"id": "API-02", "title": "Zero-night quote", "steps": [{"action": "request", "auth": None, "ok": True}],
         "target_id": "t-api", "adapter": "api_pytest", "selected": True, "script": ["x"]}
    text = repro.repro_file_text(c, "proj-1", {"attempts": 3, "ran": 3, "failures": 3})
    tree = ast.parse(text)
    values = {n.targets[0].id: ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)}
    assert values["PROJECT_ID"] == "proj-1"
    assert values["CASE"]["steps"] == c["steps"]
    assert "selected" not in values["CASE"] and "script" not in values["CASE"]
    assert repro.repro_file_name("WEB/02 x") == "WEB_02_x.repro.py"


# ---------------------------------------------------------------- the repro phase in the executor
def row(db):
    return db.rows["run1"]


def by_id(db, cid):
    return next(r for r in row(db)["results"] if r["test_case_id"] == cid)


def test_reruns_happen_after_the_whole_plan(tmp_path):
    db, q = setup([case("A", ["failed"] * 4), case("B"), case("C", ["failed", "passed"])])
    assert go(db, q, tmp_path) == "done"
    assert ScriptedAdapter.calls[:3] == [("A", 1), ("B", 1), ("C", 1)]
    assert ScriptedAdapter.calls[3:] == [("A", 2), ("A", 3), ("A", 4), ("C", 2), ("C", 3), ("C", 4)]


def test_always_failing_is_3_of_3_and_gets_a_repro_file(tmp_path):
    db, q = setup([case("A", ["failed"] * 4)])
    go(db, q, tmp_path)
    a = by_id(db, "A")
    assert a["state"] == "failed"
    assert repro.repro_summary(a, 3) == {"attempts": 3, "ran": 3, "failures": 3}
    assert f"{PID}/run1/A.repro.py" in a["evidence"]
    assert f"{PID}/run1/A.repro.py" in row(db)["evidence_paths"]
    assert ("evidence", f"{PID}/run1/A.repro.py") in db.uploads


def test_flaky_has_no_repro_file_and_counts_as_flaky(tmp_path):
    db, q = setup([case("A", ["failed", "failed", "passed", "failed"])])
    go(db, q, tmp_path)
    a = by_id(db, "A")
    assert a["state"] == "flaky" and "failed 2 of 3 re-runs" in a["actual"]
    assert not any(p.endswith(".repro.py") for p in a["evidence"])
    assert row(db)["summary"]["flaky"] == 1 and row(db)["summary"]["failed"] == 0


def test_error_on_a_rerun_is_an_execution_error(tmp_path):
    db, q = setup([case("A", ["failed", "failed", "error", "failed"])])
    go(db, q, tmp_path)
    a = by_id(db, "A")
    assert a["state"] == "error" and a["execution_error"].startswith("Re-run 2")
    assert row(db)["summary"]["error"] == 1


def test_blocked_on_a_rerun_is_blocked_not_failed(tmp_path):
    db, q = setup([case("A", ["failed", "blocked"])])
    go(db, q, tmp_path)
    assert states(db) == {"A": "blocked"}


def test_budget_during_repro_keeps_the_failure_but_cuts_the_reruns(tmp_path):
    # the plan pass fits in the budget; the budget runs out after the first re-run
    clock = {"t": 0.0}

    def advance(c):
        clock["t"] += 25
    ScriptedAdapter.on_execute = advance
    db, q = setup([case("A", ["failed"] * 4)], budget={"max_minutes": 1, "repro_attempts": 3})
    assert go(db, q, tmp_path, budget_clock=lambda: clock["t"]) == "done"
    a = by_id(db, "A")
    assert a["state"] == "failed"
    s = repro.repro_summary(a, 3)
    assert s["ran"] < 3 and s["failures"] < s["attempts"]
    assert "time budget" in row(db)["error"]


def test_cancel_during_repro_keeps_results_and_stops(tmp_path):
    def cancel_on_second_try(c):
        if ScriptedAdapter.calls[-1] == ("A", 2):
            db.rows["run1"]["status"] = "cancel_requested"
    ScriptedAdapter.on_execute = cancel_on_second_try
    db, q = setup([case("A", ["failed"] * 4), case("B", ["failed"] * 4)])
    assert go(db, q, tmp_path) == "cancelled"
    assert ("A", 3) not in ScriptedAdapter.calls and ("B", 2) not in ScriptedAdapter.calls
    assert states(db) == {"A": "failed", "B": "failed"}


def test_zero_repro_attempts_skips_the_phase(tmp_path):
    db, q = setup([case("A", ["failed", "passed"])], budget={"max_minutes": 60, "repro_attempts": 0})
    go(db, q, tmp_path)
    assert ScriptedAdapter.calls == [("A", 1)]
    assert states(db) == {"A": "failed"}
