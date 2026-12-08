"""F29: with the client's AI switch off, nothing is sent to the triage webhook."""
from __future__ import annotations

from test_executor import ScriptedAdapter, case, go, setup, reset  # noqa: F401  (reset is an autouse fixture)


class CountingClient:
    """Stands in for TriageClient: counts calls and answers like a working n8n."""
    def __init__(self):
        self.calls = 0

    def triage(self, payload):
        self.calls += 1
        return {"ok": True, "model": "fake", "usage": {}, "ai_verdict": {}}


def three_failures(ai_enabled):
    db, q = setup([case("A", ("failed",)), case("B", ("failed",)), case("C", ("failed",)), case("D")],
                  budget={"max_minutes": 60, "repro_attempts": 1, "max_ai_usd": 5})
    db.projects["p1"]["client"] = {"name": "Demo", "ai_enabled": ai_enabled}
    return db, q


def test_ai_off_sends_nothing_and_leaves_every_finding_pending(tmp_path):
    db, q = three_failures(False)
    client = CountingClient()
    assert go(db, q, tmp_path, triage_client=client) == "done"
    assert client.calls == 0
    found = list(db.findings.values())
    assert len(found) == 3
    assert all(f["triage_status"] == "pending" for f in found)
    assert all(not f.get("ai_verdict") for f in found)
    assert all(a["action"] == "created" for f in found for a in f["audit_trail"])   # no AI line at all
    assert db.rows["run1"]["output"]["ai"] == "off"
    assert db.rows["run1"]["ai_cost_usd"] == 0


def test_ai_on_calls_the_webhook_once_per_new_finding(tmp_path):
    db, q = three_failures(True)
    client = CountingClient()
    assert go(db, q, tmp_path, triage_client=client) == "done"
    assert client.calls == 3
    assert db.rows["run1"]["output"]["ai"] == "on"


def test_the_switch_is_read_when_the_run_starts(tmp_path):
    db, q = three_failures(False)
    client = CountingClient()

    def turn_ai_on_mid_run(c):   # the operator flips the switch while the run is going
        if c["id"] == "B":
            db.projects["p1"]["client"]["ai_enabled"] = True
    ScriptedAdapter.on_execute = turn_ai_on_mid_run
    assert go(db, q, tmp_path, triage_client=client) == "done"
    assert client.calls == 0 and db.rows["run1"]["output"]["ai"] == "off"


def test_missing_switch_means_on(tmp_path):
    db, q = three_failures(True)
    del db.projects["p1"]["client"]
    client = CountingClient()
    go(db, q, tmp_path, triage_client=client)
    assert client.calls == 3
