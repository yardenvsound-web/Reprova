"""F48: a stable fingerprint for a failure, so the same bug in another run links to one finding.

fingerprint = sha256(test_case_id | target_id | failed assertion | normalized error), first 16 hex.

- failed assertion: the case's `expected` (fixed text from the Test Plan).
- error: `actual` for a product failure, `execution_error` for an engine fault. It is normalized so
  that what changes from run to run does not change the fingerprint: dates and times, UUIDs, long
  hex, temporary paths and all other numbers (ports, line:column, durations) become fixed markers.
  So "got 500" and "got 502" on the same case and assertion are one finding.
"""
from __future__ import annotations

import hashlib
import re

_RULES: list[tuple[re.Pattern, str]] = [
    # ISO and common date-times, then bare dates and times
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(z|[+-]\d{2}:?\d{2})?\b", re.I), "<ts>"),
    (re.compile(r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\b|\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b"), "<date>"),
    (re.compile(r"\b\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?\b"), "<time>"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    (re.compile(r"\b0x[0-9a-f]+\b|\b[0-9a-f]{8,}\b", re.I), "<hex>"),
    # temporary and per-machine paths (the Mac's work folder, sandboxes, system temp)
    (re.compile(r"(?:/private)?/var/folders/\S+|(?:/private)?/tmp/\S+|~?/[^\s'\"]*reprova work/\S+|/users/[^/\s]+/\S*", re.I), "<path>"),
    (re.compile(r"\{(?:sandbox|pkg_dir|work|root|home)\}\S*"), "<path>"),
    # every other number, ports and line:column included
    (re.compile(r"\d+(\.\d+)?"), "<n>"),
]


def normalize(text: str) -> str:
    out = (text or "").strip()
    for pattern, marker in _RULES:
        out = pattern.sub(marker, out)
    return re.sub(r"\s+", " ", out).lower()


def error_text(result: dict) -> str:
    return result.get("execution_error") if result.get("state") == "error" else result.get("actual", "")


def fingerprint(test_case_id: str, target_id: str, assertion: str, error: str) -> str:
    key = "|".join([test_case_id or "", target_id or "", (assertion or "").strip(), normalize(error)])
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def for_result(result: dict) -> str:
    return fingerprint(result.get("test_case_id", ""), result.get("target_id", ""),
                       result.get("expected", ""), error_text(result) or "")
