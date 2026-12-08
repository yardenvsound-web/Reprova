"""End to end: the real Web and API adapters against the local demo targets (fixtures/).

Needs Playwright's Chromium (python -m playwright install chromium); skipped otherwise.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from demo_targets import ApiHandler, WebHandler, serve
from fakes import FakeDB
from reprova_runner.queue import Queue
from reprova_runner.worker import handle

PLANS = json.loads((Path(__file__).resolve().parents[2] / "fixtures" / "demo_plans.json").read_text())
SECRETS = {"demo_web_login": "Demo-Pa55-7781", "demo_api_key": "demo-token-0042"}


def chromium_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch(headless=True).close()
        return True
    except Exception:
        return False


def run_plan(kind, location, tmp_path, *, port_server=None):
    plan = dict(PLANS[kind], status="approved")
    tid = "t-web" if kind == "web" else "t-api"
    ref = "demo_web_login" if kind == "web" else "demo_api_key"
    db = FakeDB([{"id": "hb", "kind": "runner_heartbeat", "status": "running", "claimed_by": "r", "created_at": "0"},
                 {"id": "run", "kind": "test_run", "status": "queued", "project_id": "p", "plan_version": 1,
                  "created_at": "1"}])
    db.projects["p"] = {"id": "p", "budget": {"max_minutes": 5, "repro_attempts": 3}, "test_plan": plan,
                        "targets": [{"id": tid, "kind": kind, "access_mode": "black_box", "location": location,
                                     "secret_refs": [ref]}]}
    q = Queue(db, "r")
    handle(q.claim_next(), q, str(tmp_path), secret_lookup=lambda pid, r: SECRETS.get(r))
    row = db.rows["run"]
    return {r["test_case_id"]: r["state"] for r in row["results"]}, row, db


@pytest.fixture
def api_server():
    ApiHandler.calls = 0
    s = serve(ApiHandler, 0)
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


@pytest.fixture
def web_server():
    s = serve(WebHandler, 0)
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


def test_api_plan_end_to_end(api_server, tmp_path):
    states, row, db = run_plan("api", api_server, tmp_path)
    assert states == {"API-01": "passed", "API-02": "failed", "API-03": "passed", "API-04": "passed",
                      "API-05": "flaky", "API-06": "skipped"}
    assert row["status"] == "done"
    flaky = next(r for r in row["results"] if r["test_case_id"] == "API-05")
    assert len(flaky["attempts"]) == 4
    assert all(b"demo-token-0042" not in data for data in db.uploads.values())


@pytest.mark.skipif(not chromium_available(), reason="Playwright Chromium is not installed")
def test_web_plan_end_to_end_and_password_is_redacted(web_server, tmp_path):
    states, row, db = run_plan("web", web_server, tmp_path)
    assert states == {"WEB-01": "passed", "WEB-02": "failed", "WEB-03": "passed", "WEB-04": "error",
                      "WEB-05": "skipped"}
    # the demo page prints the password to the console and the runner logs the fill step
    assert db.uploads, "evidence uploaded"
    for (_, path), data in db.uploads.items():
        assert b"Demo-Pa55-7781" not in data, path
        if path.endswith("WEB-03.log"):
            assert b"[REDACTED:demo_web_login]" in data
    assert any(p.endswith(".png") for p in row["evidence_paths"])   # screenshot for failed/error


def test_stopped_environment_is_blocked(tmp_path):
    s = serve(ApiHandler, 0)
    url = f"http://127.0.0.1:{s.server_port}"
    s.shutdown()
    s.server_close()
    states, row, _ = run_plan("api", url, tmp_path)
    selected = {k: v for k, v in states.items() if k != "API-06"}
    assert set(selected.values()) == {"blocked"}
    assert row["status"] == "done"


def test_api_failure_links_to_one_finding_across_two_runs(api_server, tmp_path):
    """Milestone 4 DoD: the same failure in a second run is an occurrence, not a new finding,
    and the flaky case never becomes a finding."""
    _, _, db = run_plan("api", api_server, tmp_path / "1")
    db.rows["run2"] = {"id": "run2", "kind": "test_run", "status": "queued", "project_id": "p",
                       "plan_version": 1, "created_at": "2"}
    q = Queue(db, "r")
    handle(q.claim_next(), q, str(tmp_path / "2"), secret_lookup=lambda pid, r: SECRETS.get(r))
    rows = list(db.findings.values())
    assert [f["test_case_id"] for f in rows] == ["API-02"]
    assert rows[0]["occurrences"] == ["run", "run2"]
    assert rows[0]["repro"]["attempts"] == 3 and rows[0]["repro"]["failures"] == 3


@pytest.mark.skipif(not chromium_available(), reason="Playwright Chromium is not installed")
def test_web_failure_keeps_the_screen_at_the_moment_of_failure(web_server, tmp_path):
    import struct
    _, row, db = run_plan("web", web_server, tmp_path)
    paths = row["evidence_paths"]
    moment = [p for p in paths if p.endswith("t-web_WEB-02_failure.png")]
    full = [p for p in paths if p.endswith("t-web_WEB-02.png")]
    assert moment and full
    assert paths.index(moment[0]) < paths.index(full[0])          # the moment comes first
    png = next(d for (_, p), d in db.uploads.items() if p == moment[0])
    width, height = struct.unpack(">II", png[16:24])
    assert (width, height) == (1280, 720)                          # one screen, not the whole page
    # F37: a case that passed keeps its log and one screen, and no trace (the heavy file);
    # a failure or an engine error keeps its trace
    passed = sorted(p.rsplit("/", 1)[-1] for p in paths if "WEB-01" in p)
    assert passed == ["t-web_WEB-01.log", "t-web_WEB-01.png"]
    assert not any(p.endswith("_trace.zip") for p in paths if "WEB-01" in p or "WEB-03" in p)
    assert any(p.endswith("t-web_WEB-02_trace.zip") for p in paths)
    assert any(p.endswith("t-web_WEB-04_trace.zip") for p in paths)


@pytest.mark.skipif(not chromium_available(), reason="Playwright Chromium is not installed")
def test_two_web_targets_in_one_run_share_one_browser(web_server, tmp_path):
    """A project with two Web targets (like a landing site and its app): every case runs, none fails to
    start Playwright, and the shared browser is closed when the run ends."""
    from reprova_runner.adapters import web_playwright

    def web_case(cid, tid):
        return {"id": cid, "target_id": tid, "adapter": "web_playwright", "selected": True, "title": cid,
                "steps": [{"action": "goto", "path": "/"},
                          {"action": "assert_text", "selector": "h1", "contains": "Demo Bookings"}]}

    plan = {"version": 1, "status": "approved",
            "cases": [web_case("A-01", "t-a"), web_case("B-01", "t-b"), web_case("A-02", "t-a")]}
    db = FakeDB([{"id": "hb", "kind": "runner_heartbeat", "status": "running", "claimed_by": "r", "created_at": "0"},
                 {"id": "run", "kind": "test_run", "status": "queued", "project_id": "p", "plan_version": 1,
                  "created_at": "1"}])
    db.projects["p"] = {"id": "p", "budget": {"max_minutes": 5, "repro_attempts": 0}, "test_plan": plan,
                        "targets": [{"id": tid, "kind": "web", "access_mode": "black_box", "location": web_server,
                                     "secret_refs": []} for tid in ("t-a", "t-b")]}
    q = Queue(db, "r")
    handle(q.claim_next(), q, str(tmp_path), secret_lookup=lambda pid, r: None)
    states = {r["test_case_id"]: r["state"] for r in db.rows["run"]["results"]}
    assert states == {"A-01": "passed", "B-01": "passed", "A-02": "passed"}
    assert web_playwright._SHARED.users == 0 and web_playwright._SHARED.browser is None
