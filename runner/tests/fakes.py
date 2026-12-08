"""In-memory stand-ins for Supabase, used by the runner tests (no network)."""
from __future__ import annotations

import copy
import threading


class FakeDB:
    """Mimics conditional updates atomically, like a single SQL UPDATE ... WHERE status IN (...)."""

    def __init__(self, rows):
        self.rows = {r["id"]: dict(r) for r in rows}
        self.lock = threading.Lock()
        self.projects: dict = {}
        self.uploads: dict = {}
        self.findings: dict = {}

    def next_queued(self):
        with self.lock:
            q = [r for r in self.rows.values() if r["status"] == "queued" and r["kind"] != "runner_heartbeat"]
            q.sort(key=lambda r: r["created_at"])
            return copy.deepcopy(q[0]) if q else None

    def update_if_status(self, run_id, expected, fields):
        with self.lock:
            r = self.rows.get(run_id)
            if not r or r["status"] not in expected:
                return False
            # runs_runner_update: the runner may only change a run that is still open
            if r["kind"] != "runner_heartbeat" and r["status"] not in ("queued", "running", "cancel_requested"):
                return False
            r.update(fields)
            return True

    def stale_running(self, runner_id, older_than_iso):
        return [dict(r) for r in self.rows.values()
                if r["status"] == "running" and r.get("claimed_by") == runner_id
                and r["kind"] != "runner_heartbeat" and (r.get("heartbeat_at") or "") < older_than_iso]

    def update_heartbeat(self, runner_id, at_iso, output=None):
        with self.lock:
            for r in self.rows.values():
                if r["kind"] == "runner_heartbeat" and r.get("claimed_by") == runner_id:
                    r["heartbeat_at"] = at_iso
                    if output is not None:
                        r["output"] = output
                    return True
            return False

    def get_status(self, run_id):
        return self.rows[run_id]["status"] if run_id in self.rows else None


    # Milestone 2 ---------------------------------------------------------------

    def get_project(self, project_id):
        return copy.deepcopy(self.projects.get(project_id))

    def project_targets(self):
        return [{"id": p["id"], "targets": p.get("targets", [])} for p in self.projects.values()]

    def upload(self, bucket, path, data, content_type):
        self.uploads[(bucket, path)] = data

    def download(self, bucket, path):
        if (bucket, path) not in self.uploads:
            raise FileNotFoundError(f"{bucket}/{path}")
        return self.uploads[(bucket, path)]

    # Milestone 4 ---------------------------------------------------------------

    RUNNER_COLUMNS = {"ai_verdict", "repro", "occurrences"}

    def find_finding(self, project_id, fingerprint):
        with self.lock:
            for f in self.findings.values():
                if f["project_id"] == project_id and f["fingerprint"] == fingerprint:
                    return copy.deepcopy(f)
            return None

    def insert_finding(self, row):
        from reprova_runner.db import DuplicateFinding
        with self.lock:
            if any(f["project_id"] == row["project_id"] and f["fingerprint"] == row["fingerprint"]
                   for f in self.findings.values()):
                raise DuplicateFinding(row["fingerprint"])
            fid = f"f{len(self.findings) + 1}"
            self.findings[fid] = {"id": fid, **copy.deepcopy(row)}
            return copy.deepcopy(self.findings[fid])

    def get_findings(self, project_id, ids):
        with self.lock:
            return [copy.deepcopy(f) for fid, f in self.findings.items()
                    if fid in ids and f["project_id"] == project_id]

    def get_run(self, run_id):
        return copy.deepcopy(self.rows.get(run_id))

    def run_findings(self, run_id):
        with self.lock:
            return [{"id": f["id"], "triage_status": f.get("triage_status")}
                    for f in self.findings.values() if f.get("run_id") == run_id]

    def record_notify(self, run_id, result):
        """The same rules as record_notify in supabase/m6.sql: a closed test run or retest, first call only."""
        with self.lock:
            r = self.rows[run_id]
            if r["kind"] not in ("test_run", "retest") or r["status"] not in ("done", "error", "cancelled"):
                raise PermissionError("record_notify: not a closed run")
            if r.get("output") is None:
                r["output"] = {}
            if "notify" not in r["output"]:
                r["output"]["notify"] = {"sent": bool(result.get("sent")),
                                         "error": (result.get("error") or None), "at": "now"}

    def record_retest(self, run_id):
        """The same rules as the SQL function in supabase/m6.sql."""
        with self.lock:
            r = self.rows[run_id]
            if r["kind"] != "retest" or r["status"] != "done":
                raise PermissionError("record_retest: not a done retest")
            ids = set((r.get("payload") or {}).get("finding_ids") or [])
            counts = {"fixed": 0, "still_failing": 0, "inconclusive": 0, "skipped": 0}
            for item in ((r.get("output") or {}).get("retest") or {}).get("results") or []:
                f = self.findings.get(item["finding_id"])
                if item["finding_id"] not in ids or not f or f["project_id"] != r["project_id"] \
                        or any(l["run_id"] == run_id for l in f.get("retest_links", [])):
                    counts["skipped"] += 1
                    continue
                f.setdefault("retest_links", []).append({"run_id": run_id, "result": item["result"],
                                                        "build": (r.get("build") or {}).get("version", "")})
                if item["result"] == "passed" and f["triage_status"] == "verified":
                    f["triage_status"] = "fixed"
                    counts["fixed"] += 1
                elif item["result"] == "still_failing":
                    if run_id not in f["occurrences"]:
                        f["occurrences"].append(run_id)
                    counts["still_failing"] += 1
                else:
                    counts["inconclusive"] += 1
            rt = (r.get("output") or {}).get("retest")
            if rt is not None and "applied" not in rt:
                rt["applied"] = {**counts, "at": "now"}
            return counts

    def update_finding(self, finding_id, fields):
        bad = set(fields) - self.RUNNER_COLUMNS      # the column guard trigger in policies.sql
        if bad:
            raise PermissionError(f"runner may only update ai_verdict, repro and occurrences, not {bad}")
        with self.lock:
            if finding_id not in self.findings:
                return False
            self.findings[finding_id].update(copy.deepcopy(fields))
            return True

    # Milestone 6: retention -------------------------------------------------------

    def retention_projects(self):
        return [{"id": p["id"], "client": copy.deepcopy(p.get("client") or {})} for p in self.projects.values()]

    def retention_runs(self, project_id, older_than_iso):
        with self.lock:
            return [copy.deepcopy({k: r.get(k) for k in ("id", "finished_at", "output")}) for r in self.rows.values()
                    if r.get("project_id") == project_id and r["kind"] in ("test_run", "retest")
                    and r["status"] in ("done", "error", "cancelled")
                    and r.get("finished_at") and r["finished_at"] < older_than_iso]

    def project_findings(self, project_id):
        with self.lock:
            return [copy.deepcopy(f) for f in self.findings.values() if f["project_id"] == project_id]

    def list_files(self, bucket, prefix):
        return [{"path": p, "size": len(d)} for (b, p), d in self.uploads.items()
                if b == bucket and p.startswith(prefix + "/")]

    def remove_files(self, bucket, paths):
        if bucket != "evidence":
            raise PermissionError("storage_runner_delete: evidence bucket only")
        for p in paths:
            self.uploads.pop((bucket, p), None)

    def record_retention(self, run_id, info):
        """The same rules as record_retention in supabase/m6.sql."""
        with self.lock:
            r = self.rows[run_id]
            if r["kind"] not in ("test_run", "retest") or r["status"] not in ("done", "error", "cancelled"):
                return
            out = r.setdefault("output", {}) or {}
            r["output"] = out
            prev = out.get("retention")
            if prev is None or prev.get("kept"):
                out["retention"] = {"purged_at": "now", "files": info.get("files", 0), "bytes": info.get("bytes", 0),
                                    "days": info.get("days", 30), "kept": list(info.get("kept") or [])}

