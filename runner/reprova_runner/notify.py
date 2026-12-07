"""F30: one email when a test run or a retest closes, through the n8n `run-finished` webhook.

After a `test_run` or `retest` closes (done, error or cancelled), the worker calls `notify_run`:
  1. read the closed run, its project and the findings the run created;
  2. build a short payload: counts only. No steps, no `actual` values, no evidence, no addresses.
     Every free-text field goes through redact.py;
  3. POST it with X-QA-Secret (10 s timeout, one retry on a network error or a 5xx).
     The recipient is fixed inside the n8n workflow and is never part of the payload;
  4. store {sent, error, at} in runs.output.notify through the RPC record_notify (the runner may
     not update a run once it is closed).

A failure here never changes the run: it is logged and recorded as {sent: false, error}.
`report_pdf` runs send nothing.
"""
from __future__ import annotations

import logging
from typing import Any, Callable

import httpx

from .redact import Redactor

log = logging.getLogger("reprova_runner.notify")

KINDS = ("test_run", "retest")
FINAL = ("done", "error", "cancelled")
SUMMARY_KEYS = ("passed", "failed", "error", "flaky", "skipped", "blocked")
RETEST_KEYS = ("fixed", "still_failing", "inconclusive")
TEXT_KEYS = ("project", "client", "build", "environment")


class NotifyClient:
    def __init__(self, url: str, secret: str, timeout: float = 10.0,
                 post: Callable[..., httpx.Response] | None = None):
        self.url = url
        self.secret = secret
        self.timeout = timeout
        self._post = post or httpx.post

    def _once(self, payload: dict) -> None:
        r = self._post(self.url, json=payload, headers={"X-QA-Secret": self.secret}, timeout=self.timeout)
        r.raise_for_status()

    def send(self, payload: dict) -> dict[str, Any]:
        """{sent: True} or {sent: False, error}. One retry, only for a network error or a 5xx."""
        for attempt in (1, 2):
            try:
                self._once(payload)
                return {"sent": True}
            except httpx.HTTPStatusError as exc:
                error = f"HTTP {exc.response.status_code}"
                if exc.response.status_code < 500:
                    break
            except httpx.TransportError as exc:
                error = type(exc).__name__
            except Exception as exc:       # never let the email break the runner
                error = type(exc).__name__
                break
        return {"sent": False, "error": error}


def _int(v: Any) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _environment(run: dict, project: dict) -> str:
    """The environments of the targets this run touched (dev, staging, ...), never their location."""
    used = {r.get("target_id") for r in run.get("results") or []}
    envs = []
    for t in project.get("targets") or []:
        env = str(t.get("environment") or "")
        if t.get("id") in used and env and env not in envs:
            envs.append(env)
    return ", ".join(envs)


def build_payload(run: dict, project: dict, findings: list[dict], app_url: str,
                  redactor: Redactor | None = None) -> dict[str, Any]:
    redactor = redactor or Redactor()
    summary = run.get("summary") or {}
    output = run.get("output") or {}
    statuses = [f.get("triage_status") for f in findings]
    payload: dict[str, Any] = {
        "project": project.get("name") or "",
        "client": (project.get("client") or {}).get("name") or "",
        "kind": run.get("kind"),
        "status": run.get("status"),
        "build": (run.get("build") or {}).get("version") or "",
        "environment": _environment(run, project),
        "started_at": run.get("started_at") or run.get("claimed_at") or "",
        "finished_at": run.get("finished_at") or "",
        "summary": {k: _int(summary.get(k)) for k in SUMMARY_KEYS},
        "findings": {"new": len(findings),
                     "pending": statuses.count("pending"),
                     "needs_manual_triage": statuses.count("needs_manual_triage")},
        "link": f"{app_url.rstrip('/')}/plan.html?id={run.get('project_id')}&run={run.get('id')}" if app_url else "",
    }
    if run.get("kind") == "retest":
        rt = output.get("retest") or {}
        applied = rt.get("applied") or {}
        # applied (from record_retest) says what really changed; before it, the runner's own counts
        payload["retest"] = {
            "fixed": _int(applied.get("fixed", rt.get("passed"))),
            "still_failing": _int(applied.get("still_failing", rt.get("still_failing"))),
            "inconclusive": _int(applied.get("inconclusive", rt.get("inconclusive"))),
        }
    # free text typed by people goes through redact.py; ids, times and the link are made by the system
    # (number patterns would mangle them, e.g. the all-digit tail of a uuid)
    for key in TEXT_KEYS:
        payload[key] = redactor.text(str(payload[key]))
    payload["subject"] = subject(payload)
    return payload


def subject(p: dict) -> str:
    what = "Retest" if p.get("kind") == "retest" else "Run"
    head = f"[Reprova] {p.get('project') or 'Project'} · {what} {p.get('status')}"
    if p.get("kind") == "retest" and p.get("status") == "done":
        rt = p.get("retest") or {}
        parts = [f"{rt.get('fixed', 0)} fixed", f"{rt.get('still_failing', 0)} still failing"]
        if rt.get("inconclusive"):
            parts.append(f"{rt['inconclusive']} inconclusive")
        return f"{head} · " + ", ".join(parts)
    s = p.get("summary") or {}
    if p.get("status") == "done":
        return f"{head} · {s.get('passed', 0)} passed, {s.get('failed', 0)} failed"
    return head


def notify_run(db: Any, client: NotifyClient | None, run_id: str, app_url: str = "") -> dict | None:
    """Send the email for one closed run. Returns the recorded result, or None when nothing is sent."""
    if client is None:
        return None
    try:
        run = db.get_run(run_id)
        if not run or run.get("kind") not in KINDS or run.get("status") not in FINAL:
            return None
        project = db.get_project(run["project_id"]) or {}
        findings = db.run_findings(run_id) if run.get("kind") == "test_run" else []
        payload = build_payload(run, project, findings, app_url)
    except Exception as exc:
        log.exception("could not build the run-finished email for %s", run_id)
        result = {"sent": False, "error": f"payload: {type(exc).__name__}"}
    else:
        result = client.send(payload)
    if result.get("sent"):
        log.info("run-finished email sent for %s", run_id)
    else:
        log.warning("run-finished email for %s not sent: %s", run_id, result.get("error"))
    try:
        db.record_notify(run_id, result)
    except Exception:
        log.exception("record_notify failed for %s", run_id)
    return result
