"""F26: AI triage through the n8n `triage` webhook (Gemini), with the rules enforced in code.

Flow for one new failure (called by findings.record before the finding is inserted, because the
runner may not change triage_status afterwards):
  1. build the payload: redacted text excerpts (8,000 characters in all) and up to two screenshots,
     each with the evidence id the finding uses (ev1, ev2, ...);
  2. POST it to n8n with X-QA-Secret; n8n calls Gemini with triage_v1 and triage_schema.json;
  3. validate the answer against the schema;
  4. enforce the rules (`enforce`): the model only suggests, the code decides what is allowed.

Anything that goes wrong (n8n down, timeout, bad JSON, wrong structure, AI budget reached) gives
triage_status `needs_manual_triage` and an empty ai_verdict. The run itself never fails because of it.
When the project's AI switch is off, nothing is sent and the finding stays `pending`.
"""
from __future__ import annotations

import base64
import json
import logging
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from jsonschema import Draft202012Validator

from .redact import Redactor
from .results import now_iso

log = logging.getLogger("reprova_runner.triage")

PROMPT_VERSION = "triage_v1"
MAX_TEXT_CHARS = 8000
MAX_IMAGES = 2
TEXT_SUFFIXES = {".log", ".txt", ".json", ".xml", ".md", ".csv", ".html", ".py"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}

SCHEMA = json.loads(Path(__file__).with_name("triage_schema.json").read_text(encoding="utf-8"))
_VALIDATOR = Draft202012Validator(SCHEMA)


# ---------------------------------------------------------------- transport
class TriageClient:
    def __init__(self, url: str, secret: str, timeout: float = 60.0):
        self.url = url
        self.secret = secret
        self.timeout = timeout

    def post(self, payload: dict[str, Any]) -> dict[str, Any]:
        r = httpx.post(self.url, json=payload, headers={"X-QA-Secret": self.secret}, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def ping(self) -> dict[str, Any]:
        return self.post({"ping": True})

    def triage(self, payload: dict[str, Any]) -> dict[str, Any]:
        """One retry, only for a network error or a 5xx. A 401 or a 4xx is not retried."""
        try:
            return self.post(payload)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code < 500:
                raise
        except httpx.TransportError:
            pass
        return self.post(payload)


# ---------------------------------------------------------------- payload
def _tail(text: str, limit: int) -> str:
    return text if len(text) <= limit else "[...] " + text[-(limit - 6):]


def _image(path: Path) -> tuple[str, str] | None:
    """A screenshot as JPEG, at most 1024 px on its long side (macOS sips), in base64."""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "shot.jpg"
            subprocess.run(["sips", "-Z", "1024", "-s", "format", "jpeg", str(path), "--out", str(out)],
                           capture_output=True, timeout=20, check=True)
            return base64.b64encode(out.read_bytes()).decode("ascii"), "image/jpeg"
    except Exception:
        if path.stat().st_size <= 1_500_000:
            mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
            return base64.b64encode(path.read_bytes()).decode("ascii"), mime
        return None


def evidence_items(evidence: list[dict], local_dir: Path | None, redactor: Redactor) -> list[dict]:
    """Evidence the model can read, keeping each item's id. Text first (newest lines kept), then
    screenshots. Traces and binaries are not sent. Files on disk were already redacted on upload;
    the text is redacted again here, so nothing unredacted can reach the AI."""
    items: list[dict] = []
    if local_dir is None:
        return items
    budget, images = MAX_TEXT_CHARS, 0
    for ev in evidence:
        local = local_dir / ev["path"].rsplit("/", 1)[-1]
        suffix = local.suffix.lower()
        if not local.is_file():
            continue
        if suffix in TEXT_SUFFIXES and budget > 200:
            text = redactor.text(local.read_text(encoding="utf-8", errors="replace"))
            text = _tail(text, min(budget, 4000))
            budget -= len(text)
            items.append({"id": ev["id"], "kind": ev["kind"], "name": local.name, "text": text})
    for ev in evidence:
        local = local_dir / ev["path"].rsplit("/", 1)[-1]
        if images < MAX_IMAGES and local.suffix.lower() in IMAGE_SUFFIXES and local.is_file():
            img = _image(local)
            if img:
                images += 1
                items.append({"id": ev["id"], "kind": "screenshot", "name": local.name,
                              "mime": img[1], "data_base64": img[0]})
    return items


def build_payload(case: dict, result: dict, attempts: dict, evidence: list[dict], *, language: str,
                  environment: dict, redactor: Redactor) -> dict:
    is_error = result.get("state") == "error"
    return {
        "prompt_version": PROMPT_VERSION,
        "language": language if language in ("en", "he") else "en",
        "test_case": {
            "id": result.get("test_case_id") or case.get("id"),
            "title": case.get("title") or result.get("title", ""),
            "requirement": redactor.text(case.get("requirement", "")),
            "preconditions": redactor.text(case.get("preconditions", "")),
            "steps": redactor.obj(case.get("steps") or []),
            "expected": redactor.text(result.get("expected") or case.get("expected", "")),
        },
        "result": {
            "state": result.get("state"),
            "actual": redactor.text(result.get("actual", "")),
            "execution_error": redactor.text(result.get("execution_error", "")) if is_error else "",
        },
        "attempts": {"planned": attempts.get("attempts", 0), "ran": attempts.get("ran", 0),
                     "failures": attempts.get("failures", 0)},
        "environment": environment,
        "evidence": evidence,
    }


# ---------------------------------------------------------------- rules
def validate(verdict: Any) -> list[str]:
    if not isinstance(verdict, dict):
        return ["the answer is not a JSON object"]
    return [f"{'/'.join(map(str, e.path)) or 'verdict'}: {e.message}"[:200]
            for e in sorted(_VALIDATOR.iter_errors(verdict), key=str)]


def enforce(raw: dict, attempts: dict, sent_ids: set[str]) -> tuple[dict, list[str]]:
    """The rules from ARCHITECTURE.md section 4, applied after the model answers.
    Returns the verdict the runner stores, and one note per rule that changed it."""
    v = json.loads(json.dumps(raw))
    notes: list[str] = []
    refs = [r for r in v["evidence_refs"] if r in sent_ids]
    if len(refs) != len(v["evidence_refs"]):
        dropped = sorted(set(v["evidence_refs"]) - set(refs))
        notes.append(f"evidence_refs not sent to the AI were removed: {', '.join(dropped)}")
    v["evidence_refs"] = list(dict.fromkeys(refs))
    if not v["evidence_refs"]:
        v["unverified"] = True
        if v["verdict"] != "suspected":
            notes.append(f"no evidence reference: {v['verdict']} -> suspected (not verified)")
            v["verdict"] = "suspected"
    if v["verdict"] == "confirmed" and attempts.get("failures", 0) < attempts.get("attempts", 0):
        notes.append(f"confirmed needs every re-run to fail ({attempts.get('failures', 0)}/"
                     f"{attempts.get('attempts', 0)}): -> suspected")
        v["verdict"] = "suspected"
    if not v["root_cause"]["is_hypothesis"] and not v["evidence_refs"]:
        v["root_cause"]["is_hypothesis"] = True
        notes.append("root cause has no evidence: marked as a hypothesis")
    return v, notes


# ---------------------------------------------------------------- one finding
@dataclass
class Prices:
    input_usd_per_m: float = 0.75     # Gemini 3.7 Flash prices until 3.8 is verified (ARCHITECTURE.md, 9)
    output_usd_per_m: float = 3.75

    def cost(self, usage: dict | None) -> float:
        usage = usage or {}
        return (float(usage.get("input_tokens", 0)) * self.input_usd_per_m
                + float(usage.get("output_tokens", 0)) * self.output_usd_per_m) / 1_000_000


def _audit(action: str, to: str, note: str) -> dict:
    return {"at": now_iso(), "actor": "system", "action": action, "from": "pending", "to": to, "note": note[:300]}


class Triager:
    """Decides ai_verdict, triage_status and the system audit lines for one new failure."""

    def __init__(self, client: TriageClient | None, *, enabled: bool = True, max_usd: float = 1.0,
                 prices: Prices | None = None, language: str = "en", environment: dict | None = None,
                 redactor: Redactor | None = None, local_dir: Path | None = None):
        self.client = client
        self.enabled = enabled
        self.max_usd = float(max_usd)
        self.prices = prices or Prices()
        self.language = language
        self.environment = environment or {}
        self.redactor = redactor or Redactor()
        self.local_dir = local_dir
        self.spent = 0.0
        self.calls = 0

    def payload(self, row: dict, result: dict, case: dict) -> tuple[dict, set[str]]:
        items = evidence_items(row["repro"].get("evidence") or [], self.local_dir, self.redactor)
        env = dict(self.environment)
        env.update({k: v for k, v in (self.environment.get("targets", {}).get(result.get("target_id")) or {}).items()})
        env.pop("targets", None)
        p = build_payload(case, result, row["repro"], items, language=self.language, environment=env,
                          redactor=self.redactor)
        return p, {i["id"] for i in items}

    def manual(self, note: str) -> tuple[dict, str, list[dict]]:
        log.warning("triage -> needs_manual_triage: %s", note)
        return {}, "needs_manual_triage", [_audit("triage_failed", "needs_manual_triage", note)]

    def __call__(self, row: dict, result: dict, case: dict) -> tuple[dict, str, list[dict]]:
        if not self.enabled:
            return {}, "pending", []           # AI switch off: nothing is sent (F29)
        if self.client is None:
            return self.manual("the AI triage webhook is not configured")
        if self.spent >= self.max_usd:
            return self.manual(f"AI budget of ${self.max_usd:.2f} reached for this run")
        payload, sent = self.payload(row, result, case)
        try:
            self.calls += 1
            reply = self.client.triage(payload)
        except httpx.HTTPStatusError as exc:
            return self.manual(f"AI unavailable: HTTP {exc.response.status_code}")
        except Exception as exc:
            return self.manual(f"AI unavailable: {type(exc).__name__}: {exc}")
        if not isinstance(reply, dict):
            return self.manual("AI answer is not a JSON object")
        self.spent += self.prices.cost(reply.get("usage"))
        if not reply.get("ok", True) or "ai_verdict" not in reply:
            return self.manual(f"AI answered with an error: {str(reply.get('error') or 'no ai_verdict')[:200]}")
        problems = validate(reply["ai_verdict"])
        if problems:
            return self.manual("AI answer does not match triage_schema: " + "; ".join(problems[:3]))
        verdict, notes = enforce(reply["ai_verdict"], row["repro"], sent)
        verdict["model"] = str(reply.get("model") or "unknown")
        verdict["prompt_version"] = PROMPT_VERSION
        audit = [_audit("ai_triage", "pending", f"AI suggests {verdict['verdict']} "
                                                f"({verdict['confidence']:.2f}), {verdict['model']}")]
        audit += [_audit("rule_enforced", "pending", n) for n in notes]
        return verdict, "pending", audit
