"""Thin database layer over Supabase, so queue logic can be tested with a fake."""
from __future__ import annotations

from typing import Any, Protocol

JOB_KINDS = ("test_run", "retest", "report_pdf")


class DuplicateFinding(Exception):
    """unique(project_id, fingerprint) was violated: the finding already exists."""


class Database(Protocol):
    def next_queued(self) -> dict[str, Any] | None: ...
    def update_if_status(self, run_id: str, expected: list[str], fields: dict[str, Any]) -> bool: ...
    def stale_running(self, runner_id: str, older_than_iso: str) -> list[dict[str, Any]]: ...
    def update_heartbeat(self, runner_id: str, at_iso: str, output: dict | None = None) -> bool: ...
    def get_status(self, run_id: str) -> str | None: ...
    def get_project(self, project_id: str) -> dict[str, Any] | None: ...
    def project_targets(self) -> list[dict[str, Any]]: ...
    def upload(self, bucket: str, path: str, data: bytes, content_type: str) -> None: ...
    def download(self, bucket: str, path: str) -> bytes: ...
    def find_finding(self, project_id: str, fingerprint: str) -> dict[str, Any] | None: ...
    def insert_finding(self, row: dict[str, Any]) -> dict[str, Any]: ...
    def update_finding(self, finding_id: str, fields: dict[str, Any]) -> bool: ...
    def get_findings(self, project_id: str, ids: list[str]) -> list[dict[str, Any]]: ...
    def record_retest(self, run_id: str) -> dict[str, Any]: ...
    def get_run(self, run_id: str) -> dict[str, Any] | None: ...
    def run_findings(self, run_id: str) -> list[dict[str, Any]]: ...
    def record_notify(self, run_id: str, result: dict[str, Any]) -> None: ...
    def retention_projects(self) -> list[dict[str, Any]]: ...
    def retention_runs(self, project_id: str, older_than_iso: str) -> list[dict[str, Any]]: ...
    def project_findings(self, project_id: str) -> list[dict[str, Any]]: ...
    def list_files(self, bucket: str, prefix: str) -> list[dict[str, Any]]: ...
    def remove_files(self, bucket: str, paths: list[str]) -> None: ...
    def record_retention(self, run_id: str, info: dict[str, Any]) -> None: ...


class SupabaseDatabase:
    def __init__(self, client: Any):
        self.c = client

    def next_queued(self):
        res = (
            self.c.table("runs").select("*")
            .eq("status", "queued").in_("kind", list(JOB_KINDS))
            .order("created_at").limit(1).execute()
        )
        return res.data[0] if res.data else None

    def update_if_status(self, run_id, expected, fields):
        # Conditional update: only rows still in an expected status change.
        res = (
            self.c.table("runs").update(fields)
            .eq("id", run_id).in_("status", expected).execute()
        )
        return bool(res.data)

    def stale_running(self, runner_id, older_than_iso):
        res = (
            self.c.table("runs").select("id, heartbeat_at, claimed_at")
            .eq("status", "running").eq("claimed_by", runner_id)
            .in_("kind", list(JOB_KINDS))
            .lt("heartbeat_at", older_than_iso).execute()
        )
        return res.data or []

    def update_heartbeat(self, runner_id, at_iso, output=None):
        fields = {"heartbeat_at": at_iso}
        if output is not None:
            fields["output"] = output
        res = (
            self.c.table("runs").update(fields)
            .eq("kind", "runner_heartbeat").eq("claimed_by", runner_id).execute()
        )
        return bool(res.data)

    def get_status(self, run_id):
        res = self.c.table("runs").select("status").eq("id", run_id).limit(1).execute()
        return res.data[0]["status"] if res.data else None

    def get_project(self, project_id):
        res = self.c.table("projects").select("*").eq("id", project_id).limit(1).execute()
        return res.data[0] if res.data else None

    def project_targets(self):
        res = self.c.table("projects").select("id, targets").neq("status", "closed").execute()
        return res.data or []

    def upload(self, bucket, path, data, content_type):
        self.c.storage.from_(bucket).upload(path, data, {"content-type": content_type, "upsert": "true"})

    def download(self, bucket, path):
        return self.c.storage.from_(bucket).download(path)

    # Milestone 4: findings. RLS + a trigger let the runner change only ai_verdict, repro, occurrences.
    def find_finding(self, project_id, fingerprint):
        res = (self.c.table("findings").select("*")
               .eq("project_id", project_id).eq("fingerprint", fingerprint).limit(1).execute())
        return res.data[0] if res.data else None

    def insert_finding(self, row):
        try:
            res = self.c.table("findings").insert(row).execute()
        except Exception as exc:
            if getattr(exc, "code", None) == "23505" or "23505" in str(exc):
                raise DuplicateFinding(row.get("fingerprint")) from exc
            raise
        return res.data[0]

    def update_finding(self, finding_id, fields):
        res = self.c.table("findings").update(fields).eq("id", finding_id).execute()
        return bool(res.data)

    # Milestone 6: Retest. Only record_retest (security definer, supabase/m6.sql) may mark a finding fixed.
    def get_findings(self, project_id, ids):
        if not ids:
            return []
        res = self.c.table("findings").select("*").eq("project_id", project_id).in_("id", list(ids)).execute()
        return res.data or []

    def record_retest(self, run_id):
        return self.c.rpc("record_retest", {"p_run_id": run_id}).execute().data

    def get_run(self, run_id):
        res = self.c.table("runs").select("*").eq("id", run_id).limit(1).execute()
        return res.data[0] if res.data else None

    # Milestone 6: the run-finished email (F30)
    def run_findings(self, run_id):
        res = self.c.table("findings").select("id, triage_status").eq("run_id", run_id).execute()
        return res.data or []

    def record_notify(self, run_id, result):
        self.c.rpc("record_notify", {"p_run_id": run_id, "p_result": result}).execute()

    # Milestone 6: evidence retention (F37)
    def retention_projects(self):
        res = self.c.table("projects").select("id, client").execute()
        return res.data or []

    def retention_runs(self, project_id, older_than_iso):
        res = (self.c.table("runs").select("id, finished_at, output")
               .eq("project_id", project_id).in_("kind", ["test_run", "retest"])
               .in_("status", ["done", "error", "cancelled"]).lt("finished_at", older_than_iso)
               .order("finished_at").execute())
        return res.data or []

    def project_findings(self, project_id):
        res = self.c.table("findings").select("id, triage_status, repro").eq("project_id", project_id).execute()
        return res.data or []

    def list_files(self, bucket, prefix):
        out, offset = [], 0
        while True:
            page = self.c.storage.from_(bucket).list(prefix, {"limit": 1000, "offset": offset}) or []
            for item in page:
                if item.get("id") is None:        # a sub-folder, not a file
                    continue
                out.append({"path": f"{prefix}/{item['name']}", "size": (item.get("metadata") or {}).get("size", 0)})
            if len(page) < 1000:
                return out
            offset += 1000

    def remove_files(self, bucket, paths):
        for i in range(0, len(paths), 100):
            self.c.storage.from_(bucket).remove(paths[i:i + 100])

    def record_retention(self, run_id, info):
        self.c.rpc("record_retention", {"p_run_id": run_id, "p_info": info}).execute()
