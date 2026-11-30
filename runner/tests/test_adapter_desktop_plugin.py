"""Milestone 3: the Desktop/Plugin adapter against the demo Plugin fixture (fixtures/demo-plugin/).

The installer is built with macOS `pkgbuild` into a temp folder and only ever expanded into a
sandbox; nothing is installed on this Mac. Skipped where pkgbuild/pkgutil are missing.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

import pytest

from fakes import FakeDB
from reprova_runner.adapters import desktop_plugin
from reprova_runner.adapters.base import TestAdapter
from reprova_runner.adapters.desktop_plugin import DesktopPluginAdapter
from reprova_runner.queue import Queue
from reprova_runner.results import validate_result
from reprova_runner.worker import handle

REPO = Path(__file__).resolve().parents[2]
PLAN = json.loads((REPO / "fixtures" / "demo_plans.json").read_text())["plugin"]
sys.path.insert(0, str(REPO / "fixtures" / "demo-plugin"))

pytestmark = pytest.mark.skipif(not (shutil.which("pkgbuild") and shutil.which("pkgutil")),
                                reason="needs macOS pkgbuild and pkgutil")

EXPECTED = {
    "PLG-01": "passed", "PLG-02": "passed", "PLG-03": "failed", "PLG-04": "passed", "PLG-05": "passed",
    "PLG-06": "failed", "PLG-07": "passed", "PLG-08": "failed", "PLG-09": "passed", "PLG-10": "passed",
    "PLG-11": "passed", "PLG-12": "passed", "PLG-13": "passed", "PLG-14": "error", "PLG-15": "skipped",
}


@pytest.fixture(scope="module")
def pkg_dir(tmp_path_factory):
    import build_pkg
    out = tmp_path_factory.mktemp("demo-plugin-build")
    build_pkg.build(out)
    return out


def run_plan(location, work, cases=None, adapters=None):
    plan = {"version": 1, "status": "approved", "cases": cases if cases is not None else PLAN["cases"]}
    db = FakeDB([{"id": "hb", "kind": "runner_heartbeat", "status": "running", "claimed_by": "r", "created_at": "0"},
                 {"id": "run", "kind": "test_run", "status": "queued", "project_id": "p", "plan_version": 1,
                  "created_at": "1"}])
    db.projects["p"] = {"id": "p", "budget": {"max_minutes": 5, "repro_attempts": 3}, "test_plan": plan,
                        "targets": [{"id": "t-pkg", "kind": "installer", "access_mode": "black_box",
                                     "location": str(location), "secret_refs": []}]}
    q = Queue(db, "r")
    kw = {"adapters": adapters} if adapters else {}
    handle(q.claim_next(), q, str(work), secret_lookup=lambda pid, ref: None, **kw)
    row = db.rows["run"]
    return {r["test_case_id"]: r for r in row["results"]}, row, db


def one_case(steps, cid="X-01"):
    return {"id": cid, "target_id": "t-pkg", "adapter": "desktop_plugin", "title": cid, "selected": True,
            "steps": steps}


# ---------------------------------------------------------------- DoD: the catalog plan runs to the end
def test_demo_plan_runs_end_to_end(pkg_dir, tmp_path):
    results, row, db = run_plan(pkg_dir, tmp_path / "work")
    assert {k: v["state"] for k, v in results.items()} == EXPECTED
    assert row["status"] == "done"
    methods = {c["catalog_id"] for c in PLAN["cases"] if c["selected"]}
    assert {"smoke", "install", "functional", "boundary", "negative"} <= methods
    # a real product failure is re-run and stays failed on every attempt
    assert [a["state"] for a in results["PLG-06"]["attempts"]] == ["failed"] * 4
    assert "com.example.demoplugin.plist" in results["PLG-06"]["actual"]
    assert results["PLG-08"]["actual"].startswith("Expected 'audio: intro.WAV'")
    # an engine/test problem is an execution error and is not re-run
    assert results["PLG-14"]["execution_error"] and len(results["PLG-14"]["attempts"]) == 1
    # one log per attempt is uploaded, without the Mac's local paths
    assert any(p.endswith("t-pkg_PLG-01.log") for p in row["evidence_paths"])
    for (_, path), data in db.uploads.items():
        assert str(tmp_path).encode() not in data, path
        assert str(pkg_dir).encode() not in data, path


# ---------------------------------------------------------------- DoD: every result matches the schema
def test_every_result_matches_the_schema(pkg_dir, tmp_path):
    results, _, _ = run_plan(pkg_dir, tmp_path / "work")
    for r in results.values():
        assert validate_result(r) == [], r["test_case_id"]


def test_schema_rejects_malformed_results():
    good = {"test_case_id": "A", "target_id": "t", "adapter": "a", "access_mode": "black_box", "state": "passed",
            "title": "", "expected": "", "actual": "", "execution_error": "", "duration_ms": 1, "started_at": "",
            "finished_at": "", "evidence": [], "attempts": [{"n": 1, "state": "passed", "actual": "", "duration_ms": 1}]}
    assert validate_result(good) == []
    assert validate_result({**good, "state": "broken"})
    assert validate_result({**good, "duration_ms": -3})
    assert validate_result({**good, "extra": 1})
    assert validate_result({**good, "state": "error"})                      # error needs execution_error
    assert validate_result({**good, "execution_error": "boom"})             # only an error has one
    assert validate_result({k: v for k, v in good.items() if k != "evidence"})


class MalformedAdapter(TestAdapter):
    name = "desktop_plugin"

    def execute(self, case, attempt=1):
        r = self.result(case, "passed")
        r.duration_ms = -1
        return r


def test_a_malformed_result_is_stored_as_execution_error(tmp_path):
    results, _, _ = run_plan(tmp_path, tmp_path / "work", cases=[one_case([{"action": "install"}])],
                             adapters={"desktop_plugin": MalformedAdapter})
    r = results["X-01"]
    assert r["state"] == "error" and "NormalizedTestResult" in r["execution_error"]
    assert validate_result(r) == []


# ---------------------------------------------------------------- DoD: a crash of our side is error, not failed
def test_crash_inside_the_adapter_is_error(pkg_dir, tmp_path, monkeypatch):
    def boom(self, step, sbx, lines):
        raise RuntimeError("adapter bug")
    monkeypatch.setattr(DesktopPluginAdapter, "_step", boom)
    results, row, _ = run_plan(pkg_dir, tmp_path / "work", cases=[one_case([{"action": "install"}])])
    assert results["X-01"]["state"] == "error"
    assert "adapter bug" in results["X-01"]["execution_error"]
    assert row["status"] == "done"


def test_adapter_that_raises_out_of_execute_is_error(pkg_dir, tmp_path, monkeypatch):
    def boom(self, case, attempt=1):
        raise OSError("harness died")
    monkeypatch.setattr(DesktopPluginAdapter, "execute", boom)
    results, _, _ = run_plan(pkg_dir, tmp_path / "work", cases=[one_case([{"action": "install"}])])
    assert results["X-01"]["state"] == "error" and "harness died" in results["X-01"]["execution_error"]


def test_missing_macos_tool_is_error(pkg_dir, tmp_path, monkeypatch):
    real = shutil.which
    monkeypatch.setattr(desktop_plugin.shutil, "which", lambda name: None if name == "pkgutil" else real(name))
    results, _, _ = run_plan(pkg_dir, tmp_path / "work", cases=[one_case([{"action": "pkg_signed"}])])
    assert results["X-01"]["state"] == "error" and "pkgutil" in results["X-01"]["execution_error"]


def test_product_that_hangs_is_failed_not_error(pkg_dir, tmp_path, monkeypatch):
    real_run = desktop_plugin.subprocess.run

    def hang_engine(argv, *a, **kw):   # the engine never answers; everything else runs for real
        if str(argv[0]).endswith("demo-engine"):
            raise desktop_plugin.subprocess.TimeoutExpired(argv, kw.get("timeout", 30))
        return real_run(argv, *a, **kw)
    monkeypatch.setattr(desktop_plugin.subprocess, "run", hang_engine)
    steps = [{"action": "install", "scripts": False},
             {"action": "run", "path": "Library/Application Support/DemoPlugin/demo-engine", "args": ["--version"]}]
    results, _, _ = run_plan(pkg_dir, tmp_path / "work", cases=[one_case(steps)])
    assert results["X-01"]["state"] == "failed" and "Timed out" in results["X-01"]["actual"]


# ---------------------------------------------------------------- blocked and the sandbox
def test_missing_installer_is_blocked(tmp_path):
    empty = tmp_path / "no-installer"
    empty.mkdir()
    results, row, _ = run_plan(empty, tmp_path / "work")
    selected = {k: v["state"] for k, v in results.items() if k != "PLG-15"}
    assert set(selected.values()) == {"blocked"}
    assert "No installer" in results["PLG-01"]["actual"]
    assert row["status"] == "done"


@pytest.mark.parametrize("step", [
    {"action": "assert_exists", "paths": ["../../../../../../etc/hosts"]},
    {"action": "make_files", "dir": "/tmp/reprova-escape", "files": ["x.txt"]},
    {"action": "assert_absent", "paths": ["{root}/../../../outside"]},
])
def test_paths_outside_the_sandbox_are_refused(pkg_dir, tmp_path, step):
    results, _, _ = run_plan(pkg_dir, tmp_path / "work", cases=[one_case([step])])
    assert results["X-01"]["state"] == "error"
    assert "outside the sandbox" in results["X-01"]["execution_error"]
    assert not Path("/tmp/reprova-escape").exists()


def test_install_never_touches_the_real_home(pkg_dir, tmp_path):
    pref = Path.home() / "Library" / "Preferences" / "com.example.demoplugin.plist"
    existed = pref.exists()
    results, _, _ = run_plan(pkg_dir, tmp_path / "work", cases=[one_case([{"action": "install"}])])
    assert results["X-01"]["state"] == "passed"
    assert pref.exists() == existed


# ---------------------------------------------------------------- DoD: no fixed path or client detail
ABSOLUTE = re.compile(r"""["'](/Users/|/Applications/|/Library/|/Volumes/|/private/|~/)""")


def test_adapter_has_no_fixed_paths():
    source = Path(desktop_plugin.__file__).read_text(encoding="utf-8")
    assert not ABSOLUTE.findall(source)


def test_no_client_details_in_adapter_or_fixture():
    """Client names never go in this public repo, so the list of names to look for is kept outside it:
    one name per line in ~/Library/Application Support/Reprova/denylist.txt (optional)."""
    deny = Path.home() / "Library" / "Application Support" / "Reprova" / "denylist.txt"
    terms = [t.strip().lower() for t in deny.read_text(encoding="utf-8").splitlines()
             if t.strip()] if deny.is_file() else []
    if not terms:
        pytest.skip("no local denylist.txt")
    files = [Path(desktop_plugin.__file__)] + [p for p in (REPO / "fixtures" / "demo-plugin").rglob("*")
                                               if p.is_file() and "build" not in p.parts]
    files.append(REPO / "fixtures" / "demo_plans.json")
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace").lower()
        for term in terms:
            assert term not in text, f"{f.name} mentions a denylisted name"
