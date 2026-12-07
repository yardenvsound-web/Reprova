"""Run ai-tests/cases.json against the live n8n triage webhook and record the score in ai-tests.md.

  python -m reprova_runner ai-eval

Each case goes through the same code path as a real finding: build_payload -> n8n -> validate ->
enforce. A case passes when the final verdict (after the code rules) is the expected one, plus any
extra check it names. The Milestone 4 bar: at least 80% pass, and the whole set costs under $1.
Run it again after every change to the prompt (prompt_version) or the model.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import repro
from .redact import Redactor
from .triage_client import PROMPT_VERSION, Prices, TriageClient, build_payload, enforce, validate

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "ai-tests" / "cases.json"
REPORT = ROOT / "ai-tests.md"
START, END = "<!-- results:start -->", "<!-- results:end -->"
HEBREW = re.compile(r"[֐-׿]")
PASS_BAR = 0.80
COST_BAR = 1.00


@dataclass
class CaseResult:
    id: str
    title: str
    expected: str
    got: str
    ok: bool
    note: str = ""
    cost: float = 0.0
    raw: str = ""
    rules: list[str] = field(default_factory=list)


def run_case(client: TriageClient | None, prices: Prices, case: dict) -> CaseResult:
    exp = case["expected_verdict"]
    base = dict(id=case["id"], title=case["title"], expected=exp)
    if case.get("check") == "code_only_flaky":     # F25: decided in code, never sent to the AI
        got = repro.classify(case["reruns"], case["attempts"]["attempts"])
        return CaseResult(**base, got=got, ok=got == exp, note="code only, no AI call")
    payload = build_payload(case["case"], {"test_case_id": case["case"]["id"], **case["result"]},
                            case["attempts"], case["evidence"], language=case.get("language", "en"),
                            environment=case.get("environment", {}), redactor=Redactor())
    try:
        reply = client.triage(payload)
    except Exception as exc:
        return CaseResult(**base, got="needs_manual_triage", ok=False, note=f"{type(exc).__name__}: {exc}"[:160])
    cost = prices.cost(reply.get("usage"))
    if not reply.get("ok", True) or "ai_verdict" not in reply:
        return CaseResult(**base, got="needs_manual_triage", ok=False, cost=cost, note=str(reply.get("error"))[:160])
    problems = validate(reply["ai_verdict"])
    if problems:
        return CaseResult(**base, got="needs_manual_triage", ok=False, cost=cost, note="; ".join(problems[:2]))
    raw = reply["ai_verdict"]["verdict"]
    final, rules = enforce(reply["ai_verdict"], case["attempts"], {e["id"] for e in case["evidence"]})
    ok, note = final["verdict"] == exp, ""
    if ok and case.get("check") == "reasoning_in_hebrew" and not HEBREW.search(final["reasoning"]):
        ok, note = False, "reasoning is not in Hebrew"
    return CaseResult(**base, got=final["verdict"], ok=ok, note=note, cost=cost, raw=raw, rules=rules)


def report(results: list[CaseResult], model: str) -> str:
    passed = sum(r.ok for r in results)
    rate = passed / len(results) if results else 0.0
    cost = sum(r.cost for r in results)
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [START, "",
             f"**Last run:** {when} · prompt `{PROMPT_VERSION}` · model `{model}`",
             "",
             f"**Score: {passed} / {len(results)} = {rate:.0%}** "
             f"({'meets' if rate >= PASS_BAR else 'below'} the {PASS_BAR:.0%} bar) · "
             f"**AI cost: ${cost:.4f}** ({'under' if cost < COST_BAR else 'over'} ${COST_BAR:.2f})",
             "",
             "| # | Case | Expected | Model said | After rules | Result | Note |",
             "|---|---|---|---|---|---|---|"]
    for r in results:
        note = "; ".join([r.note] + r.rules if r.note else r.rules).replace("|", "/")
        lines.append(f"| {r.id} | {r.title} | {r.expected} | {r.raw or '-'} | {r.got} | "
                     f"{'✅ pass' if r.ok else '❌ fail'} | {note} |")
    lines += ["", END]
    return "\n".join(lines)


def write_report(block: str, path: Path = REPORT) -> None:
    text = path.read_text(encoding="utf-8")
    head, rest = text.split(START, 1)
    tail = rest.split(END, 1)[1]
    path.write_text(head + block + tail, encoding="utf-8")


def main(client: TriageClient, prices: Prices, cases_path: Path = CASES, report_path: Path = REPORT) -> int:
    data = json.loads(cases_path.read_text(encoding="utf-8"))
    results = [run_case(client, prices, c) for c in data["cases"]]
    for r in results:
        print(f"{'PASS' if r.ok else 'FAIL'} {r.id:6} expected {r.expected:16} got {r.got:20} {r.note}")
    write_report(report(results, "see n8n"), report_path)
    rate = sum(r.ok for r in results) / len(results)
    cost = sum(r.cost for r in results)
    print(f"score {rate:.0%}, cost ${cost:.4f} -> {report_path.name}")
    return 0 if rate >= PASS_BAR and cost < COST_BAR else 1
