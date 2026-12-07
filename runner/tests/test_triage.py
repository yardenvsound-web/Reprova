"""F26: triage payload, schema, rules in code, failure modes, and the ai-eval harness (Milestone 4)."""
from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
import pytest

from reprova_runner import ai_eval, triage_client as tc
from reprova_runner.queue import Queue
from reprova_runner.redact import Redactor
from test_executor import PID, ScriptedAdapter, case, go, reset, setup  # noqa: F401  (reset is autouse)


def verdict(**kw):
    v = {"verdict": "confirmed", "confidence": 0.9, "reasoning": "Booking saved for 0 nights (ev1).",
         "root_cause": {"text": "No validation.", "is_hypothesis": True}, "fix_options": ["Validate nights"],
         "fix_prompt": "Add validation.", "evidence_refs": ["ev1"]}
    v.update(kw)
    return v


FULL = {"attempts": 3, "ran": 3, "failures": 3}


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.payloads = []

    def triage(self, payload):
        self.payloads.append(payload)
        r = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(r, Exception):
            raise r
        return r


def ok(v=None, tokens=(1000, 200)):
    return {"ok": True, "ai_verdict": v or verdict(), "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1]},
            "model": "gemini-3.8-flash"}


# ---------------------------------------------------------------- schema
def test_schema_accepts_a_good_verdict_and_rejects_bad_ones():
    assert tc.validate(verdict()) == []
    assert tc.validate(verdict(verdict="maybe"))
    assert tc.validate(verdict(confidence=1.5))
    assert tc.validate(verdict(extra="x"))
    assert tc.validate(verdict(evidence_refs=["screenshot"]))
    bad = verdict()
    del bad["reasoning"]
    assert tc.validate(bad)
    assert tc.validate("not json") == ["the answer is not a JSON object"]


# ---------------------------------------------------------------- the rules (ARCHITECTURE.md section 4)
def test_confirmed_with_a_partial_repro_becomes_suspected():
    v, notes = tc.enforce(verdict(), {"attempts": 3, "ran": 3, "failures": 2}, {"ev1"})
    assert v["verdict"] == "suspected" and "2/3" in notes[0]


def test_confirmed_with_every_rerun_failing_stays_confirmed():
    v, notes = tc.enforce(verdict(), FULL, {"ev1"})
    assert v["verdict"] == "confirmed" and notes == []


def test_refs_that_were_not_sent_are_dropped_and_none_left_means_unverified():
    v, notes = tc.enforce(verdict(evidence_refs=["ev1", "ev9"]), FULL, {"ev1"})
    assert v["evidence_refs"] == ["ev1"] and "ev9" in notes[0]
    v, notes = tc.enforce(verdict(verdict="false_positive", evidence_refs=["ev9"]), FULL, {"ev1"})
    assert v["verdict"] == "suspected" and v["unverified"] is True


def test_a_root_cause_without_evidence_is_a_hypothesis():
    v, _ = tc.enforce(verdict(evidence_refs=[], root_cause={"text": "x", "is_hypothesis": False}), FULL, set())
    assert v["root_cause"]["is_hypothesis"] is True


# ---------------------------------------------------------------- payload
def test_payload_is_redacted_capped_and_keeps_evidence_ids(tmp_path):
    (tmp_path / "t_A.log").write_text("password=Hunter2!!\n" + "x" * 20000)
    (tmp_path / "t_A2.log").write_text("second log")
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
    (tmp_path / "t_A.png").write_bytes(png)
    (tmp_path / "t_A_trace.zip").write_bytes(b"PK")
    ev = [{"id": "ev1", "kind": "log", "path": "p/r/t_A.log"}, {"id": "ev2", "kind": "log", "path": "p/r/t_A2.log"},
          {"id": "ev3", "kind": "screenshot", "path": "p/r/t_A.png"}, {"id": "ev4", "kind": "trace", "path": "p/r/t_A_trace.zip"}]
    items = tc.evidence_items(ev, tmp_path, Redactor({"login": "Hunter2!!"}))
    assert [i["id"] for i in items] == ["ev1", "ev2", "ev3"]           # no trace
    text = "".join(i.get("text", "") for i in items)
    assert len(text) <= tc.MAX_TEXT_CHARS and "Hunter2!!" not in text
    assert items[2]["data_base64"] and items[2]["mime"].startswith("image/")


def test_payload_never_holds_the_target_location_or_secret_values():
    p = tc.build_payload({"title": "T", "requirement": "r", "steps": [{"action": "fill", "secret": "login"}]},
                         {"test_case_id": "A", "state": "failed", "expected": "e", "actual": "token=abc12345"},
                         FULL, [], language="he", environment={"target_kind": "web"}, redactor=Redactor())
    assert p["language"] == "he" and p["attempts"] == {"planned": 3, "ran": 3, "failures": 3}
    assert "abc12345" not in json.dumps(p) and "location" not in json.dumps(p)


# ---------------------------------------------------------------- one finding: Triager
ROW = {"repro": {**FULL, "evidence": []}}
RESULT = {"test_case_id": "A", "target_id": "t1", "state": "failed", "expected": "e", "actual": "a"}


def test_ai_switch_off_sends_nothing_and_stays_pending():
    client = FakeClient([ok()])
    assert tc.Triager(client, enabled=False)(ROW, RESULT, {}) == ({}, "pending", [])
    assert client.payloads == []


@pytest.mark.parametrize("reply, why", [
    (httpx.ConnectError("n8n down"), "AI unavailable"),
    (httpx.HTTPStatusError("401", request=httpx.Request("POST", "http://x"), response=httpx.Response(401)), "HTTP 401"),
    ({"ok": False, "error": "429 quota"}, "429 quota"),
    (ok(verdict(verdict="maybe")), "does not match"),
    ("plain text", "not a JSON object"),
])
def test_any_ai_problem_is_needs_manual_triage(reply, why):
    v, status, audit = tc.Triager(FakeClient([reply]))(ROW, RESULT, {})
    assert v == {} and status == "needs_manual_triage" and why in audit[0]["note"]


def test_a_good_answer_is_stored_with_model_prompt_version_and_audit():
    t = tc.Triager(FakeClient([ok(verdict(evidence_refs=[]))]))
    v, status, audit = t(ROW, RESULT, {})
    assert status == "pending" and v["verdict"] == "suspected" and v["unverified"]
    assert v["model"] == "gemini-3.8-flash" and v["prompt_version"] == "triage_v1"
    assert [a["action"] for a in audit] == ["ai_triage", "rule_enforced"]
    assert t.spent == pytest.approx((1000 * 0.75 + 200 * 3.75) / 1e6)


def test_ai_budget_stops_further_calls():
    client = FakeClient([ok(tokens=(1_000_000, 0))])        # $0.75 per call
    t = tc.Triager(client, max_usd=1.0)
    assert t(ROW, RESULT, {})[1] == "pending"
    assert t(ROW, RESULT, {})[1] == "pending"                  # $0.75 spent < $1: still allowed
    v, status, audit = t(ROW, RESULT, {})                      # $1.50 spent: stop
    assert status == "needs_manual_triage" and "budget" in audit[0]["note"]
    assert len(client.payloads) == 2


def test_transport_retries_once_on_network_errors_but_not_on_401(monkeypatch):
    calls = []

    def flaky_post(url, **kw):
        calls.append(url)
        if len(calls) == 1:
            raise httpx.ConnectError("blip")
        return httpx.Response(200, json=ok(), request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", flaky_post)
    assert tc.TriageClient("http://n8n", "s").triage({})["ok"] and len(calls) == 2

    calls.clear()

    def denied(url, **kw):
        calls.append(url)
        return httpx.Response(401, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", denied)
    with pytest.raises(httpx.HTTPStatusError):
        tc.TriageClient("http://n8n", "s").triage({})
    assert len(calls) == 1


# ---------------------------------------------------------------- through a real run (Milestone 4 DoD)
def owned(db):
    db.projects[PID]["owner_id"] = "op-1"
    return db


def test_n8n_down_gives_needs_manual_triage_and_the_run_is_done(tmp_path):
    db, q = setup([case("B", ["failed"] * 4)])
    owned(db)
    assert go(db, q, tmp_path, triage_client=FakeClient([httpx.ConnectError("n8n is off")])) == "done"
    f = next(iter(db.findings.values()))
    assert f["triage_status"] == "needs_manual_triage" and f["ai_verdict"] == {}
    assert db.rows["run1"]["status"] == "done"


def test_confirmed_with_partial_repro_is_saved_as_suspected(tmp_path):
    # the budget cuts the re-runs short: 1 of 3 ran
    clock = {"t": 0.0}
    ScriptedAdapter.on_execute = lambda c: clock.__setitem__("t", clock["t"] + 40)
    db, q = setup([case("B", ["failed"] * 4)], budget={"max_minutes": 1, "repro_attempts": 3, "max_ai_usd": 1})
    owned(db)
    go(db, q, tmp_path, budget_clock=lambda: clock["t"], triage_client=FakeClient([ok()]))
    f = next(iter(db.findings.values()))
    assert f["repro"]["failures"] < f["repro"]["attempts"]
    assert f["ai_verdict"]["verdict"] == "suspected"


def test_flaky_and_known_failures_are_never_sent_and_cost_is_recorded(tmp_path):
    client = FakeClient([ok()])
    db, q = setup([case("B", ["failed"] * 4), case("F", ["failed", "passed"]), case("E", ["error"])])
    owned(db)
    go(db, q, tmp_path, triage_client=client)
    assert [p["test_case"]["id"] for p in client.payloads] == ["B"]   # not the flaky F, not the error E
    assert db.rows["run1"]["ai_cost_usd"] > 0
    db.rows["run2"] = {"id": "run2", "kind": "test_run", "status": "queued", "project_id": PID,
                       "plan_version": 2, "created_at": "run2"}
    go(db, Queue(db, "r"), tmp_path, triage_client=client)
    assert len(client.payloads) == 1                                     # B is a known finding now
    b = next(f for f in db.findings.values() if f["test_case_id"] == "B")
    assert b["occurrences"] == ["run1", "run2"] and b["ai_verdict"]["verdict"] == "confirmed"


def test_ai_switch_off_in_the_project_keeps_findings_pending(tmp_path):
    client = FakeClient([ok()])
    db, q = setup([case("B", ["failed"] * 4)])
    owned(db)
    db.projects[PID]["client"] = {"ai_enabled": False}
    go(db, q, tmp_path, triage_client=client)
    assert client.payloads == []
    assert next(iter(db.findings.values()))["triage_status"] == "pending"


# ---------------------------------------------------------------- ai-tests harness
def test_ai_eval_scores_the_cases_and_writes_the_report(tmp_path):
    cases = json.loads(ai_eval.CASES.read_text(encoding="utf-8"))
    assert len(cases["cases"]) >= 10

    class Oracle:
        """Answers each case's expected verdict; AI-07 answers confirmed so the rule must fix it."""
        def triage(self, payload):
            c = next(x for x in cases["cases"] if x["case"]["id"] == payload["test_case"]["id"]
                     and x["attempts"]["failures"] == payload["attempts"]["failures"])
            v = c["expected_verdict"] if c["id"] != "AI-07" else "confirmed"
            refs = [e["id"] for e in payload["evidence"]][:1]
            reasoning = "נמצא באג (ev1)." if payload["language"] == "he" else "Bug shown (ev1)."
            return ok(verdict(verdict=v, evidence_refs=refs, reasoning=reasoning))

    report = tmp_path / "ai-tests.md"
    report.write_text(ai_eval.REPORT.read_text(encoding="utf-8"), encoding="utf-8")
    assert ai_eval.main(Oracle(), tc.Prices(), report_path=report) == 0
    text = report.read_text(encoding="utf-8")
    assert "Score: 12 / 12 = 100%" in text and "AI-07" in text and "## The cases" in text
