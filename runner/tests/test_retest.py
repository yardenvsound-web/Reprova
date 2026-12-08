"""Retest rules (F31) with a scripted adapter and the in-memory database (no browser, no network)."""
from __future__ import annotations

import pytest

from fakes import FakeDB
from reprova_runner import fingerprint as fp
from reprova_runner import repro
from reprova_runner.adapters.base import TestAdapter
from reprova_runner.queue import Queue
from reprova_runner.retest import ReproError, decide, parse_repro
from reprova_runner.worker import handle

PID = "p1"
SECRET = "S3cret-Pa55!"


class ScriptedAdapter(TestAdapter):
    """steps[0]["script"] says what happens per attempt, e.g. ["passed", "failed"] (it lives in
    steps because the repro file keeps the case's steps, as a real case would)."""
    name = "scripted"
    down = False
    calls: list = []

    def validate_configuration(self):
        return "Environment unreachable: ConnectError" if ScriptedAdapter.down else None

    def execute(self, case, attempt=1):
        ScriptedAdapter.calls.append((case["id"], attempt))
        script = case["steps"][0]["script"]
        state = script[min(attempt, len(script)) - 1]
        log = self.safe_name(case["id"], attempt, ".log")
        log.write_text(f"console: password={self.ctx.secrets.get('login', '')}\n")
        kw = {"execution_error": "selector timed out"} if state == "error" else {}
        return self.result(case, state, actual=f"{state} on try {attempt}", evidence=[log.name], **kw)


@pytest.fixture(autouse=True)
def reset():
    ScriptedAdapter.down = False
    ScriptedAdapter.calls = []


def case(cid, script=("passed",)):
    return {"id": cid, "target_id": "t1", "adapter": "scripted", "title": cid, "expected": f"{cid} works",
            "steps": [{"action": "scripted", "script": list(script)}]}


def original_fp(c):
    """The fingerprint the finding got when the case first failed."""
    return fp.for_result({"test_case_id": c["id"], "target_id": "t1", "expected": c["expected"],
                          "state": "failed", "actual": "failed on try 1"})


def setup(findings, *, payload_ids=None, refs=("login",)):
    """findings: list of (finding id, case dict or None, triage_status, repro file text or None)."""
    db = FakeDB([{"id": "hb", "kind": "runner_heartbeat", "status": "running", "claimed_by": "r", "created_at": "0"},
                 {"id": "rt1", "kind": "retest", "status": "queued", "project_id": PID, "retest_of": "run0",
                  "build": {"version": "1.4.1-fix"}, "created_at": "1",
                  "payload": {"finding_ids": payload_ids if payload_ids is not None else [f[0] for f in findings]}}])
    db.projects[PID] = {"id": PID, "targets": [{"id": "t1", "kind": "web", "access_mode": "black_box",
                                                "location": "http://localhost:1", "secret_refs": list(refs)}],
                        "budget": {"max_minutes": 60, "repro_attempts": 3},
                        "test_plan": {"version": 2, "status": "approved", "cases": []}}
    for fid, c, status, text in findings:
        path = f"{PID}/run0/{fid}.repro.py"
        if text is None and c is not None:
            text = repro.repro_file_text(c, PID, {"attempts": 3, "ran": 3, "failures": 3})
        if text is not None:
            db.uploads[("evidence", path)] = text.encode()
        db.findings[fid] = {"id": fid, "project_id": PID, "run_id": "run0", "test_case_id": (c or {}).get("id", fid),
                            "fingerprint": original_fp(c) if c else "x", "triage_status": status,
                            "repro": {"repro_file": path, "evidence": [{"id": "ev1", "kind": "repro", "path": path}]},
                            "occurrences": ["run0"], "retest_links": []}
    return db, Queue(db, "r")


def go(db, q, tmp_path):
    job = q.claim_next()
    return handle(job, q, str(tmp_path), secret_lookup=lambda pid, ref: {"login": SECRET}.get(ref),
                  adapters={"scripted": ScriptedAdapter})


def result_of(db, fid):
    return next(r for r in db.rows["rt1"]["output"]["retest"]["results"] if r["finding_id"] == fid)


# ---------------------------------------------------------------- outcomes

def test_passes_every_attempt_becomes_fixed(tmp_path):
    db, q = setup([("f1", case("WEB-02"), "verified", None)])
    assert go(db, q, tmp_path) == "done"
    assert ScriptedAdapter.calls == [("WEB-02", 1), ("WEB-02", 2), ("WEB-02", 3)]
    assert result_of(db, "f1") == {"finding_id": "f1", "case_id": "WEB-02", "result": "passed",
                                   "attempts": 3, "failures": 0, "reason": ""}
    assert db.findings["f1"]["triage_status"] == "fixed"
    assert db.findings["f1"]["retest_links"][0]["run_id"] == "rt1"
    out = db.rows["rt1"]["output"]["retest"]
    assert (out["passed"], out["still_failing"], out["inconclusive"]) == (1, 0, 0)
    assert out["applied"]["fixed"] == 1
    assert db.rows["rt1"]["summary"]["passed"] == 1


def test_one_failure_keeps_it_open_and_adds_the_occurrence(tmp_path):
    db, q = setup([("f1", case("WEB-02", ["passed", "failed"]), "verified", None)])
    assert go(db, q, tmp_path) == "done"
    r = result_of(db, "f1")
    assert (r["result"], r["attempts"], r["failures"]) == ("still_failing", 2, 1)
    assert ScriptedAdapter.calls == [("WEB-02", 1), ("WEB-02", 2)]   # stops at the first failure
    f = db.findings["f1"]
    assert f["triage_status"] == "verified"
    assert f["occurrences"] == ["run0", "rt1"]
    assert r["reason"] == ""       # the same failure as before


def test_another_failure_is_still_failing_with_a_note(tmp_path):
    c = case("WEB-02", ["failed"])
    c["expected"] = "a new message"   # changes the fingerprint
    db, q = setup([("f1", c, "verified", None)])
    db.findings["f1"]["fingerprint"] = original_fp(case("WEB-02"))
    go(db, q, tmp_path)
    assert result_of(db, "f1")["result"] == "still_failing"
    assert result_of(db, "f1")["reason"] == "different failure"
    assert len(db.findings) == 1       # no new finding from a retest


def test_error_is_inconclusive_and_changes_nothing(tmp_path):
    db, q = setup([("f1", case("WEB-02", ["error"]), "verified", None)])
    go(db, q, tmp_path)
    r = result_of(db, "f1")
    assert r["result"] == "inconclusive" and "selector timed out" in r["reason"]
    assert db.findings["f1"]["triage_status"] == "verified"
    assert db.findings["f1"]["occurrences"] == ["run0"]


def test_environment_down_is_inconclusive(tmp_path):
    ScriptedAdapter.down = True
    db, q = setup([("f1", case("WEB-02"), "verified", None)])
    go(db, q, tmp_path)
    assert result_of(db, "f1")["result"] == "inconclusive"
    assert ScriptedAdapter.calls == []
    assert db.findings["f1"]["triage_status"] == "verified"


def test_missing_credential_is_inconclusive(tmp_path):
    db, q = setup([("f1", case("WEB-02"), "verified", None)], refs=("other",))
    go(db, q, tmp_path)
    assert result_of(db, "f1")["result"] == "inconclusive"
    assert "Keychain" in result_of(db, "f1")["reason"]


# ---------------------------------------------------------------- the repro file

def test_missing_repro_file_is_inconclusive(tmp_path):
    db, q = setup([("f1", case("WEB-02"), "verified", None)])
    db.uploads.clear()
    go(db, q, tmp_path)
    r = result_of(db, "f1")
    assert r["result"] == "inconclusive" and "retention" in r["reason"]
    assert ScriptedAdapter.calls == []


def test_repro_file_with_code_is_refused_and_never_runs(tmp_path):
    hostile = 'PROJECT_ID = "p1"\nCASE = __import__("os").system("touch /tmp/reprova-pwned")\n'
    db, q = setup([("f1", case("WEB-02"), "verified", hostile)])
    go(db, q, tmp_path)
    r = result_of(db, "f1")
    assert r["result"] == "inconclusive" and "not plain data" in r["reason"]
    assert ScriptedAdapter.calls == []


def test_repro_file_of_another_project_is_refused(tmp_path):
    c = case("WEB-02")
    db, q = setup([("f1", c, "verified", repro.repro_file_text(c, "other-project", {"attempts": 3, "ran": 3, "failures": 3}))])
    go(db, q, tmp_path)
    assert "another project" in result_of(db, "f1")["reason"]
    assert ScriptedAdapter.calls == []


def test_parse_repro_reads_data_only():
    c = case("API-02")
    got, pid = parse_repro(repro.repro_file_text(c, "p9", {"attempts": 3, "ran": 3, "failures": 3}))
    assert pid == "p9" and got["id"] == "API-02" and got["steps"] == c["steps"]
    for bad in ("CASE = {'id': 'x'}\nPROJECT_ID = 'p'",          # not a usable case
                "PROJECT_ID = 'p'",                                # no CASE
                "CASE = (lambda: 1)()\nPROJECT_ID = 'p'",           # code
                "def x(:"):                                         # not Python
        with pytest.raises(ReproError):
            parse_repro(bad)


# ---------------------------------------------------------------- which findings

def test_only_verified_findings_run(tmp_path):
    db, q = setup([("f1", case("WEB-02"), "verified", None), ("f2", case("WEB-03"), "investigate", None),
                   ("f3", case("WEB-04"), "fixed", None)], payload_ids=["f1", "f2", "f3", "nope"])
    go(db, q, tmp_path)
    out = db.rows["rt1"]["output"]["retest"]
    assert [r["finding_id"] for r in out["results"]] == ["f1"]
    assert {s["finding_id"] for s in out["skipped"]} == {"f2", "f3", "nope"}
    assert db.findings["f2"]["triage_status"] == "investigate"
    assert {c[0] for c in ScriptedAdapter.calls} == {"WEB-02"}


def test_no_finding_ids_is_an_execution_error(tmp_path):
    db, q = setup([], payload_ids=[])
    assert go(db, q, tmp_path) == "error"
    assert "finding_ids" in db.rows["rt1"]["error"]


# ---------------------------------------------------------------- safety and failures around it

def test_evidence_is_redacted(tmp_path):
    db, q = setup([("f1", case("WEB-02"), "verified", None)])
    go(db, q, tmp_path)
    logs = [v for (b, p), v in db.uploads.items() if p.startswith(f"{PID}/rt1/")]
    assert logs and all(SECRET.encode() not in v for v in logs)
    assert db.rows["rt1"]["evidence_paths"]


def test_record_retest_failure_keeps_the_run_done(tmp_path, monkeypatch):
    db, q = setup([("f1", case("WEB-02"), "verified", None)])

    def broken(run_id):
        raise RuntimeError("network down")
    monkeypatch.setattr(db, "record_retest", broken)
    assert go(db, q, tmp_path) == "done"
    assert db.rows["rt1"]["status"] == "done"
    assert "applied" not in db.rows["rt1"]["output"]["retest"]   # the UI shows "not applied yet"
    assert db.rows["rt1"]["output"]["retest"]["passed"] == 1   # saved, so it can be applied again
    assert db.findings["f1"]["triage_status"] == "verified"
    monkeypatch.undo()
    db.record_retest("rt1")                                    # a later call still works
    assert db.findings["f1"]["triage_status"] == "fixed"
    assert db.rows["rt1"]["output"]["retest"]["applied"]["fixed"] == 1


def test_cancel_before_a_finding_leaves_it_not_run(tmp_path):
    db, q = setup([("f1", case("WEB-02"), "verified", None), ("f2", case("WEB-03"), "verified", None)])
    real = ScriptedAdapter.execute

    def cancel_after_first(self, c, attempt=1):
        r = real(self, c, attempt)
        db.rows["rt1"]["status"] = "cancel_requested"
        return r
    ScriptedAdapter.execute = cancel_after_first
    try:
        assert go(db, q, tmp_path) == "cancelled"
    finally:
        ScriptedAdapter.execute = real
    assert ScriptedAdapter.calls == [("WEB-02", 1)]
    assert db.findings["f1"]["triage_status"] == "verified"   # a cancelled retest marks nothing


def test_decide():
    assert decide(["passed"] * 3, 3) == "passed"
    assert decide(["passed", "passed"], 3) == "inconclusive"     # cut short
    assert decide(["passed", "failed"], 3) == "still_failing"
    assert decide(["blocked"], 3) == "inconclusive"
