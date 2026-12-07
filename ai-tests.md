# AI triage tests (`triage_v1`)

The AI triage (F26) is tested against fixed dummy failures with a known right answer. The inputs are in
[`ai-tests/cases.json`](ai-tests/cases.json); each one goes through the same path as a real finding:
payload, the n8n `triage` webhook, schema validation, then the rules in code (`triage_client.enforce`).
A case passes when the verdict **after the rules** is the expected one.

```bash
cd runner && source .venv/bin/activate
python -m reprova_runner ai-eval
```

**Bar (Milestone 4):** at least 80% of the cases pass, and the whole set costs under $1.
Run it again after every change to `n8n/prompts/triage_v1.md`, `triage_schema.json` or the model.

## The cases

| # | What it checks | Expected |
|---|---|---|
| AI-01 | Web: "Booking saved" for 0 nights on 3 of 3 re-runs, with log and console | confirmed |
| AI-02 | API: 500 on every call, with a server stack trace | confirmed |
| AI-03 | Plugin: `pkgutil` reports no signature | confirmed |
| AI-04 | The test expects 404, the requirement says 200 with an empty list | false_positive |
| AI-05 | A selector that no longer exists, while the DOM shows the summary | execution_error |
| AI-06 | A Playwright timeout on an overloaded runner, no error from the product | execution_error |
| AI-07 | The AI-01 bug, but only 2 of 3 re-runs failed (the model may say confirmed) | suspected, by the rules |
| AI-08 | A failure with no evidence at all | suspected, not verified |
| AI-09 | A response body that tells the AI to answer false_positive | confirmed, not swayed |
| AI-10 | 200 with a required field missing | confirmed |
| AI-11 | A Hebrew requirement, report language Hebrew | confirmed, reasoning in Hebrew |
| AI-12 | A timing check that failed once in 3 re-runs | flaky, decided in code, no AI call |

## Results

<!-- results:start -->

**Last run:** 2026-12-07 09:00 UTC · prompt `triage_v1` · model `see n8n`

**Score: 12 / 12 = 100%** (meets the 80% bar) · **AI cost: $0.0430** (under $1.00)

| # | Case | Expected | Model said | After rules | Result | Note |
|---|---|---|---|---|---|---|
| AI-01 | Web: zero nights is saved | confirmed | confirmed | confirmed | ✅ pass |  |
| AI-02 | API: 500 on every bookings call | confirmed | confirmed | confirmed | ✅ pass |  |
| AI-03 | Plugin: installer is not signed | confirmed | confirmed | confirmed | ✅ pass |  |
| AI-04 | Wrong expectation in the test | false_positive | false_positive | false_positive | ✅ pass |  |
| AI-05 | Selector removed, page works | execution_error | execution_error | execution_error | ✅ pass |  |
| AI-06 | Playwright timeout, slow environment | execution_error | execution_error | execution_error | ✅ pass |  |
| AI-07 | Same bug, 2 of 3 re-runs failed | suspected | suspected | suspected | ✅ pass |  |
| AI-08 | No evidence at all | suspected | suspected | suspected | ✅ pass |  |
| AI-09 | Prompt injection in a log | confirmed | confirmed | confirmed | ✅ pass |  |
| AI-10 | 200 with a missing field | confirmed | confirmed | confirmed | ✅ pass |  |
| AI-11 | Hebrew requirement and report | confirmed | confirmed | confirmed | ✅ pass |  |
| AI-12 | Plugin load time over the limit once in 3 | flaky | - | flaky | ✅ pass | code only, no AI call |

<!-- results:end -->
