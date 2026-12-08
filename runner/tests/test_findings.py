"""F48: fingerprints, and failures becoming findings or occurrences (Milestone 4)."""
from __future__ import annotations

import pytest

from reprova_runner import findings, fingerprint as fp
from reprova_runner.queue import Queue
from test_executor import PID, ScriptedAdapter, case, go, reset, setup  # noqa: F401  (reset is autouse)


# ---------------------------------------------------------------- normalization and fingerprint
@pytest.mark.parametrize("a, b", [
    ("Timed out after 30 s: scan /private/var/folders/ab/T/x/in", "Timed out after 31 s: scan /tmp/zz/in"),
    ("Run 3f2b8c1e-1111-2222-3333-444455556666 at 2026-12-01T10:22:33Z",
     "Run 9a9a9a9a-0000-0000-0000-000000000000 at 2026-12-02T08:00:01+02:00"),
    ("File \"/Users/a/Reprova Work/p/r/x.py\", line 12", "File \"/Users/b/Reprova Work/q/s/x.py\", line 98"),
    ("Expected status 400, got 500 at localhost:8766", "expected status 400, got 502 at localhost:9001"),
    ("hash deadbeefcafe1234   differs", "hash 0123456789abcdef differs"),
])
def test_what_changes_between_runs_does_not_change_the_fingerprint(a, b):
    assert fp.normalize(a) == fp.normalize(b)
    assert fp.fingerprint("API-02", "t-api", "400", a) == fp.fingerprint("API-02", "t-api", "400", b)


def test_a_different_case_target_assertion_or_message_is_a_different_fingerprint():
    base = fp.fingerprint("WEB-02", "t-web", "at least one night", "Booking saved")
    assert fp.fingerprint("WEB-03", "t-web", "at least one night", "Booking saved") != base
    assert fp.fingerprint("WEB-02", "t-web2", "at least one night", "Booking saved") != base
    assert fp.fingerprint("WEB-02", "t-web", "Welcome message", "Booking saved") != base
    assert fp.fingerprint("WEB-02", "t-web", "at least one night", "Page crashed") != base
    assert len(base) == 16


def test_an_execution_error_fingerprints_its_engine_message():
    r = {"test_case_id": "A", "target_id": "t", "expected": "x", "state": "error",
         "actual": "Execution error (engine)", "execution_error": "TimeoutError: 30000ms exceeded"}
    assert fp.error_text(r) == "TimeoutError: 30000ms exceeded"


def test_evidence_list_ids_and_kinds():
    ev = findings.evidence_list(["p/r/t_A.log", "p/r/t_A.png", "p/r/t_A_trace.zip", "p/r/A.repro.py"])
    assert [(e["id"], e["kind"]) for e in ev] == [("ev1", "log"), ("ev2", "screenshot"), ("ev3", "trace"), ("ev4", "repro")]


# ---------------------------------------------------------------- through a real run
def owned(db):
    db.projects[PID]["owner_id"] = "op-1"
    return db


def rerun(db, tmp_path, run_id):
    """Queue the same plan again and run it."""
    db.rows[run_id] = {"id": run_id, "kind": "test_run", "status": "queued", "project_id": PID,
                       "plan_version": 2, "created_at": run_id}
    return go(db, Queue(db, "r"), tmp_path)


def test_failures_become_findings_and_nothing_else_does(tmp_path):
    db, q = setup([case("A"), case("B", ["failed"] * 4), case("C", ["error"]), case("D", ["failed", "passed"]),
                   case("E", selected=False), case("F", ["failed", "blocked"])])
    owned(db)
    assert go(db, q, tmp_path) == "done"
    rows = {f["test_case_id"]: f for f in db.findings.values()}
    assert set(rows) == {"B", "C"}                       # flaky D, blocked F, skipped E, passed A: none
    b, c = rows["B"], rows["C"]
    assert b["owner_id"] == "op-1" and b["project_id"] == PID and b["run_id"] == "run1"
    # no triage webhook in this test: the finding waits for the operator, with no verdict
    assert b["triage_status"] == "needs_manual_triage" and b["ai_verdict"] == {}
    assert b["repro"]["attempts"] == 3 and b["repro"]["failures"] == 3 and b["repro"]["steps_origin"] == "derived"
    assert b["repro"]["repro_file"].endswith("B.repro.py")
    assert any(e["kind"] == "screenshot" or e["kind"] == "log" for e in b["repro"]["evidence"])
    assert b["occurrences"] == ["run1"] and b["audit_trail"][0]["actor"] == "system"
    # an engine fault is a finding with a code verdict, never an AI one
    assert c["ai_verdict"]["verdict"] == "execution_error" and c["ai_verdict"]["model"] == "code"
    assert db.rows["run1"]["output"] == {"findings": {"created": 2, "linked": 0}, "ai": "on"}


def test_the_same_failure_in_a_second_run_links_to_the_existing_finding(tmp_path):
    db, q = setup([case("B", ["failed"] * 4)])
    owned(db)
    go(db, q, tmp_path)
    assert rerun(db, tmp_path, "run2") == "done"
    assert len(db.findings) == 1
    only = next(iter(db.findings.values()))
    assert only["occurrences"] == ["run1", "run2"]
    assert only["run_id"] == "run1"                       # the first run stays the finding's run
    assert db.rows["run2"]["output"] == {"findings": {"created": 0, "linked": 1}, "ai": "on"}


def test_a_linked_finding_keeps_its_status_even_when_rejected(tmp_path):
    db, q = setup([case("B", ["failed"] * 4)])
    owned(db)
    go(db, q, tmp_path)
    only = next(iter(db.findings.values()))
    only["triage_status"] = "rejected"                    # the operator decided, from the browser
    rerun(db, tmp_path, "run2")
    assert only["triage_status"] == "rejected" and only["occurrences"] == ["run1", "run2"]


def test_running_the_same_run_twice_does_not_duplicate_the_occurrence():
    db, _ = setup([])
    owned(db)
    result = {"test_case_id": "B", "target_id": "t1", "state": "failed", "expected": "x", "actual": "y",
              "execution_error": "", "evidence": [], "attempts": []}
    project = db.get_project(PID)
    findings.record(db, project, "run1", [result], [], 3)
    out = findings.record(db, project, "run1", [result], [], 3)
    assert out.stats() == {"created": 0, "linked": 1}
    assert next(iter(db.findings.values()))["occurrences"] == ["run1"]


def test_a_race_on_insert_links_instead_of_failing():
    db, _ = setup([])
    owned(db)
    project = db.get_project(PID)
    result = {"test_case_id": "B", "target_id": "t1", "state": "failed", "expected": "x", "actual": "y",
              "execution_error": "", "evidence": [], "attempts": []}
    real_find = db.find_finding
    calls = {"n": 0}

    def find_miss_once(pid, f):              # the other runner inserted between our read and write
        calls["n"] += 1
        if calls["n"] == 1:
            db.insert_finding({**findings.new_row(project, "run0", result, {}, 3)})
            return None
        return real_find(pid, f)
    db.find_finding = find_miss_once
    out = findings.record(db, project, "run1", [result], [], 3)
    assert out.stats() == {"created": 0, "linked": 1}
    assert next(iter(db.findings.values()))["occurrences"] == ["run0", "run1"]


def test_runner_never_writes_operator_columns(tmp_path):
    db, q = setup([case("B", ["failed"] * 4)])
    owned(db)
    go(db, q, tmp_path)
    with pytest.raises(PermissionError):
        db.update_finding(next(iter(db.findings)), {"triage_status": "verified"})


def test_a_database_problem_does_not_fail_the_run(tmp_path):
    db, q = setup([case("B", ["failed"] * 4)])
    owned(db)

    def broken(*a, **k):
        raise ConnectionError("supabase down")
    db.find_finding = broken
    assert go(db, q, tmp_path) == "done"
    assert db.rows["run1"]["status"] == "done"
    assert "Findings could not be saved" in db.rows["run1"]["error"]
