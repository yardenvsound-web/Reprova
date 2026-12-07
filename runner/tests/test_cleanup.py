"""Evidence retention (F37) with the in-memory database (no network)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from fakes import FakeDB
from reprova_runner.cleanup import Scheduler, repro_paths, retention_days, run_cleanup

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
PID = "p1"


def clock():
    return NOW


def run(rid, finished, kind="test_run", status="done", **kw):
    return {"id": rid, "kind": kind, "status": status, "project_id": PID, "created_at": "0",
            "finished_at": finished, "output": {}, **kw}


def files(db, rid, *names):
    for n in names:
        db.uploads[("evidence", f"{PID}/{rid}/{n}")] = b"x" * 100


def finding(fid, rid, status, names):
    return {"id": fid, "project_id": PID, "run_id": rid, "triage_status": status, "occurrences": [rid],
            "repro": {"repro_file": f"{PID}/{rid}/{fid}.repro.py",
                      "evidence": [{"id": f"ev{i}", "kind": "repro" if n.endswith(".repro.py") else "log",
                                    "path": f"{PID}/{rid}/{n}"} for i, n in enumerate(names, 1)]}}


@pytest.fixture
def db():
    d = FakeDB([run("old", "2026-10-01T10:00:00+00:00"),          # 67 days old
                run("new", "2026-12-01T10:00:00+00:00"),          # 6 days old
                run("open", None, status="running")])
    d.projects[PID] = {"id": PID, "client": {"retention_days": 30}}
    files(d, "old", "A.log", "A_trace.zip", "A.png", "f1.repro.py", "f2.repro.py")
    files(d, "new", "B.log", "B.png")
    d.uploads[("reports", f"{PID}/report-v1.pdf")] = b"%PDF"
    d.findings["f1"] = finding("f1", "old", "verified", ["A.log", "A.png", "f1.repro.py"])
    d.findings["f2"] = finding("f2", "old", "rejected", ["A_trace.zip", "f2.repro.py"])
    return d


def kept(d):
    return sorted(p for (b, p) in d.uploads if b == "evidence")


def test_old_run_is_deleted_new_run_is_not(db):
    report = run_cleanup(db, clock=clock)
    assert kept(db) == [f"{PID}/new/B.log", f"{PID}/new/B.png", f"{PID}/old/f1.repro.py"]
    assert [p.run_id for p in report.runs] == ["old"]
    assert report.files == 4 and report.bytes == 400
    ret = db.rows["old"]["output"]["retention"]
    assert ret["files"] == 4 and ret["bytes"] == 400 and ret["kept"] == [f"{PID}/old/f1.repro.py"]
    assert "retention" not in db.rows["new"]["output"]
    assert "retention" not in db.rows["open"]["output"]


def test_repro_of_an_open_finding_is_kept_and_evidence_marked(db):
    run_cleanup(db, clock=clock)
    ev1 = {e["path"].rsplit("/", 1)[-1]: e for e in db.findings["f1"]["repro"]["evidence"]}
    assert ev1["A.log"]["purged_at"] == NOW.isoformat() and ev1["A.png"]["purged_at"]
    assert "purged_at" not in ev1["f1.repro.py"]                     # verified -> Retest still possible
    ev2 = {e["path"].rsplit("/", 1)[-1]: e for e in db.findings["f2"]["repro"]["evidence"]}
    assert all(e.get("purged_at") for e in ev2.values())               # rejected -> its repro goes too
    # the finding itself stays, with its status
    assert db.findings["f1"]["triage_status"] == "verified" and db.findings["f2"]["triage_status"] == "rejected"


def test_dry_run_changes_nothing(db):
    before = (kept(db), dict(db.findings["f1"]["repro"]), dict(db.rows["old"]["output"]))
    report = run_cleanup(db, dry_run=True, clock=clock)
    assert report.files == 4 and "would delete 4 file(s)" in report.summary()
    assert (kept(db), dict(db.findings["f1"]["repro"]), dict(db.rows["old"]["output"])) == before


def test_reports_bucket_is_never_touched(db):
    run_cleanup(db, clock=clock)
    assert db.uploads[("reports", f"{PID}/report-v1.pdf")] == b"%PDF"


def test_second_run_does_nothing_until_the_finding_closes(db):
    run_cleanup(db, clock=clock)
    assert run_cleanup(db, clock=clock).runs == []
    db.findings["f1"]["triage_status"] = "fixed"
    report = run_cleanup(db, clock=clock)
    assert report.files == 1
    assert kept(db) == [f"{PID}/new/B.log", f"{PID}/new/B.png"]
    ret = db.rows["old"]["output"]["retention"]
    assert ret["files"] == 5 and ret["kept"] == []


def test_age_comes_from_finished_at_and_the_client_setting(db):
    db.projects[PID]["client"]["retention_days"] = 365
    assert run_cleanup(db, clock=clock).runs == []
    db.projects[PID]["client"]["retention_days"] = 7
    assert sorted(p.run_id for p in run_cleanup(db, dry_run=True, clock=clock).runs) == ["old"]   # 6 days < 7


@pytest.mark.parametrize("value,days", [(None, 30), (7, 7), (365, 365), (6, 30), (400, 30), (0, 30),
                                        ("14", 30), (14.5, 30), (True, 30), (14.0, 14)])
def test_retention_days_bounds(value, days):
    client = {} if value is None else {"retention_days": value}
    assert retention_days({"client": client}) == days


def test_repro_paths():
    f = finding("f9", "r", "pending", ["x.log", "f9.repro.py"])
    assert repro_paths(f) == {f"{PID}/r/f9.repro.py"}


def test_one_project_failing_does_not_stop_the_others(db):
    db.projects["p2"] = {"id": "p2", "client": {}}
    orig = db.project_findings
    db.project_findings = lambda pid: (_ for _ in ()).throw(RuntimeError("boom")) if pid == PID else orig(pid)
    report = run_cleanup(db, clock=clock)
    assert report.errors and "boom" in report.errors[0]


def test_scheduler_runs_on_start_then_every_24h(db):
    t = [0.0]
    s = Scheduler(db, clock=lambda: t[0])
    assert s.tick() is not None          # on start
    t[0] = 3600
    assert s.tick() is None              # an hour later: not yet
    t[0] = 24 * 3600 + 1
    assert s.tick() is not None
