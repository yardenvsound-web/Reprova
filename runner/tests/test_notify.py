"""Run-finished email (F30): payload shape, redaction, and a failed send that never fails the run."""
from __future__ import annotations

import httpx

from fakes import FakeDB
from reprova_runner.notify import NotifyClient, build_payload, notify_run, subject
from reprova_runner.queue import Queue
from reprova_runner.worker import handle

import test_retest as rt

PID = "p1"
URL = "https://n8n.example/webhook/reprova-run-finished"
ALLOWED = {"project", "client", "kind", "status", "build", "environment", "started_at", "finished_at",
           "summary", "findings", "retest", "link", "subject"}


class Recorder:
    """Stands in for httpx.post: records each call and answers with the scripted outcomes."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes) or [200]
        self.calls: list[dict] = []

    def __call__(self, url, json=None, headers=None, timeout=None):
        self.calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        out = self.outcomes[min(len(self.calls), len(self.outcomes)) - 1]
        if isinstance(out, Exception):
            raise out
        return httpx.Response(out, request=httpx.Request("POST", url))


def client(*outcomes):
    rec = Recorder(*outcomes)
    return NotifyClient(URL, "hook-secret", post=rec), rec


def closed_run(**kw):
    run = {"id": "r1", "kind": "test_run", "status": "done", "project_id": PID, "build": {"version": "1.4.1"},
           "started_at": "2026-12-07T09:00:00+00:00", "finished_at": "2026-12-07T09:04:00+00:00",
           "summary": {"passed": 5, "failed": 2, "error": 1, "blocked": 0, "skipped": 1, "flaky": 1},
           "results": [{"target_id": "t1", "state": "failed", "actual": "card 4111 1111 1111 1111 declined",
                        "steps": ["type password=hunter2"]}],
           "evidence_paths": ["p1/r1/case.log"], "output": {"findings": {"created": 2, "linked": 0}}}
    run.update(kw)
    return run


PROJECT = {"id": PID, "name": "Booking Web", "client": {"name": "Demo Travel", "contacts": ["ops@client.example"]},
           "targets": [{"id": "t1", "environment": "staging", "location": "https://staging.client.example"},
                       {"id": "t2", "environment": "prod", "location": "https://client.example"}]}


# ---------------------------------------------------------------- payload

def test_payload_has_counts_only():
    findings = [{"id": "f1", "triage_status": "pending"}, {"id": "f2", "triage_status": "needs_manual_triage"}]
    p = build_payload(closed_run(), PROJECT, findings, "http://localhost:8080/")
    assert set(p) <= ALLOWED
    assert p["project"] == "Booking Web" and p["client"] == "Demo Travel"
    assert p["kind"] == "test_run" and p["status"] == "done" and p["build"] == "1.4.1"
    assert p["environment"] == "staging"            # only targets the run touched, never their location
    assert p["summary"] == {"passed": 5, "failed": 2, "error": 1, "flaky": 1, "skipped": 1, "blocked": 0}
    assert p["findings"] == {"new": 2, "pending": 1, "needs_manual_triage": 1}
    assert p["link"] == "http://localhost:8080/plan.html?id=p1&run=r1"
    assert "retest" not in p
    text = str(p)
    for leak in ("4111", "hunter2", "declined", "case.log", "client.example", "ops@"):
        assert leak not in text


def test_free_text_is_redacted():
    project = {**PROJECT, "name": "Shop of jane@client.example", "client": {"name": "token=abc123secret"}}
    p = build_payload(closed_run(build={"version": "build by bob@x.io"}), project, [], "")
    assert "jane@" not in p["project"] and "[REDACTED:email]" in p["project"]
    assert "abc123secret" not in p["client"]
    assert "bob@" not in p["build"]
    assert p["link"] == ""


def test_retest_payload_and_subject():
    run = closed_run(kind="retest", output={"retest": {"passed": 1, "still_failing": 1, "inconclusive": 0,
                                                       "applied": {"fixed": 1, "still_failing": 1, "inconclusive": 0}}})
    p = build_payload(run, PROJECT, [], "http://app")
    assert p["retest"] == {"fixed": 1, "still_failing": 1, "inconclusive": 0}
    assert p["subject"] == "[Reprova] Booking Web · Retest done · 1 fixed, 1 still failing"


def test_subjects():
    assert subject({"project": "API", "kind": "test_run", "status": "done",
                    "summary": {"passed": 3, "failed": 1}}) == "[Reprova] API · Run done · 3 passed, 1 failed"
    assert subject({"project": "API", "kind": "test_run", "status": "error"}) == "[Reprova] API · Run error"
    assert subject({"project": "API", "kind": "retest", "status": "cancelled"}) == "[Reprova] API · Retest cancelled"


# ---------------------------------------------------------------- transport

def test_send_uses_the_secret_header_and_a_10s_timeout():
    c, rec = client(200)
    assert c.send({"a": 1}) == {"sent": True}
    assert rec.calls[0]["headers"] == {"X-QA-Secret": "hook-secret"}
    assert rec.calls[0]["timeout"] == 10.0


def test_one_retry_on_network_error_or_5xx_but_not_4xx():
    c, rec = client(httpx.ConnectError("down"), 200)
    assert c.send({}) == {"sent": True} and len(rec.calls) == 2
    c, rec = client(502, 503)
    assert c.send({}) == {"sent": False, "error": "HTTP 503"} and len(rec.calls) == 2
    c, rec = client(401)
    assert c.send({}) == {"sent": False, "error": "HTTP 401"} and len(rec.calls) == 1


# ---------------------------------------------------------------- with the worker

def _db(**kw):
    db = FakeDB([closed_run(**kw)])
    db.projects[PID] = PROJECT
    db.findings["f1"] = {"id": "f1", "project_id": PID, "run_id": "r1", "triage_status": "pending"}
    db.findings["f9"] = {"id": "f9", "project_id": PID, "run_id": "other", "triage_status": "pending"}
    return db


def test_notify_run_records_the_result_once():
    db = _db()
    c, rec = client(200)
    assert notify_run(db, c, "r1", "http://app") == {"sent": True}
    assert rec.calls[0]["json"]["findings"]["new"] == 1          # only findings of this run
    assert db.rows["r1"]["output"]["notify"]["sent"] is True
    assert db.rows["r1"]["output"]["findings"] == {"created": 2, "linked": 0}   # rest of output kept
    db.record_notify("r1", {"sent": False, "error": "late"})
    assert db.rows["r1"]["output"]["notify"]["sent"] is True     # first call wins


def test_network_error_is_recorded_and_does_not_raise():
    db = _db()
    c, rec = client(httpx.ConnectError("down"), httpx.ConnectError("down"))
    assert notify_run(db, c, "r1") == {"sent": False, "error": "ConnectError"}
    assert len(rec.calls) == 2
    assert db.rows["r1"]["status"] == "done"
    assert db.rows["r1"]["output"]["notify"] == {"sent": False, "error": "ConnectError", "at": "now"}


def test_nothing_sent_for_report_pdf_open_runs_or_no_client():
    c, rec = client(200)
    db = _db(kind="report_pdf")
    assert notify_run(db, c, "r1") is None
    db = _db(status="running")
    assert notify_run(db, c, "r1") is None
    assert notify_run(_db(), None, "r1") is None
    assert rec.calls == []


def test_a_failed_email_never_fails_the_retest(tmp_path):
    c1 = rt.case("WEB-02", ["passed"])
    db, q = rt.setup([("f1", c1, "verified", None)])
    db.projects[rt.PID]["name"] = "Booking Web"
    c, rec = client(httpx.ConnectError("down"), httpx.ConnectError("down"))
    job = q.claim_next()
    status = handle(job, q, str(tmp_path), notifier=c, app_url="http://app",
                    secret_lookup=lambda pid, ref: {"login": rt.SECRET}.get(ref),
                    adapters={"scripted": rt.ScriptedAdapter})
    assert status == "done"
    assert db.findings["f1"]["triage_status"] == "fixed"
    sent = rec.calls[0]["json"]
    assert sent["retest"] == {"fixed": 1, "still_failing": 0, "inconclusive": 0}
    assert sent["subject"] == "[Reprova] Booking Web · Retest done · 1 fixed, 0 still failing"
    assert rt.SECRET not in str(sent)
    assert db.rows["rt1"]["output"]["notify"]["sent"] is False


def test_an_execution_error_still_sends(tmp_path):
    db = FakeDB([{"id": "x1", "kind": "retest", "status": "queued", "project_id": "nope", "created_at": "1"}])
    q = Queue(db, "r")
    c, rec = client(200)
    assert handle(q.claim_next(), q, str(tmp_path), notifier=c) == "error"
    assert rec.calls[0]["json"]["status"] == "error"
    assert db.rows["x1"]["output"]["notify"]["sent"] is True
