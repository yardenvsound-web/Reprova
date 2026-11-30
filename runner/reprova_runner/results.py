"""The engine-independent result contract (from the PoC), stored in runs.results.

An adapter returns one of five states. The runner adds the sixth, `flaky`, after re-running
a failed case (repro.py): a case that fails and then passes on a re-run is flaky, not failed.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

State = Literal["passed", "failed", "error", "blocked", "skipped", "flaky"]
STATES: tuple[str, ...] = ("passed", "failed", "error", "blocked", "skipped", "flaky")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class NormalizedTestResult:
    test_case_id: str
    target_id: str
    adapter: str
    access_mode: str
    state: State
    title: str = ""
    expected: str = ""
    actual: str = ""
    execution_error: str = ""          # set only when state == "error" (our engine, not the product)
    duration_ms: int = 0
    started_at: str = ""
    finished_at: str = ""
    evidence: list[str] = field(default_factory=list)   # local file names, then storage paths
    attempts: list[dict] = field(default_factory=list)  # [{n, state, actual, duration_ms}]

    def to_dict(self) -> dict:
        return asdict(self)


def summarize(results: list[dict]) -> dict[str, int]:
    summary = {s: 0 for s in STATES}
    for r in results:
        summary[r["state"]] = summary.get(r["state"], 0) + 1
    return summary


# ---------------------------------------------------------------- schema check (Milestone 3 DoD)
SCHEMA = json.loads((Path(__file__).with_name("normalized_result.schema.json")).read_text(encoding="utf-8"))
_TYPES = {"object": dict, "array": list, "string": str, "integer": int}


def _check(value: Any, schema: dict, where: str, out: list[str]) -> None:
    """The subset of JSON Schema the result schema uses: type, enum, required, properties,
    additionalProperties false, items, minimum, minLength."""
    kind = schema.get("type")
    if kind and (not isinstance(value, _TYPES[kind]) or (kind == "integer" and isinstance(value, bool))):
        out.append(f"{where}: expected {kind}, got {type(value).__name__}")
        return
    if "enum" in schema and value not in schema["enum"]:
        out.append(f"{where}: {value!r} is not one of {schema['enum']}")
    if "minimum" in schema and value < schema["minimum"]:
        out.append(f"{where}: {value} is below {schema['minimum']}")
    if "minLength" in schema and len(value) < schema["minLength"]:
        out.append(f"{where}: empty")
    if kind == "object":
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                out.append(f"{where}.{key}: missing")
        for key, item in value.items():
            if key in props:
                _check(item, props[key], f"{where}.{key}", out)
            elif schema.get("additionalProperties") is False:
                out.append(f"{where}.{key}: not in the schema")
    if kind == "array" and "items" in schema:
        for i, item in enumerate(value):
            _check(item, schema["items"], f"{where}[{i}]", out)


def validate_result(result: dict) -> list[str]:
    """Problems with one result; an empty list means it matches NormalizedTestResult."""
    problems: list[str] = []
    _check(result, SCHEMA, "result", problems)
    if not problems:
        has_error = bool(result["execution_error"].strip())
        if result["state"] == "error" and not has_error:
            problems.append("result.execution_error: required when state is error")
        if result["state"] != "error" and has_error:
            problems.append(f"result.execution_error: only an error carries one (state is {result['state']})")
    return problems
