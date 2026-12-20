# Reprova: instructions for Claude Code

Reprova is a managed-QA suite: an operator console (static site), a local Python runner on the
operator's Mac, Supabase, and n8n. The operator approves every finding and report.

## Where the spec lives
The spec is **not** in this repo (this repo is public). It is in the sibling folder
`../Reprova/` on the operator's Mac. Start Claude Code with:

```bash
cd ~/Documents/Claude/My\ Projects/reprova-app
claude --add-dir ../Reprova
```

Source of truth, in this order: `../Reprova/product-10-definitions.md`, `../Reprova/MVP.md`,
then `PRD.md`, `tech-stack.md`, `ARCHITECTURE.md`, `DESIGN.md` (with `wireframes.png`,
`mockups.png`, `style-guide.png`), `MILESTONES.md`, and `course-stack.md`.
If code and spec disagree, stop and ask. Never invent a requirement that is not in the spec.

## Status
- Milestone 1 (Walking Skeleton): **done** on 17.11.2026, all Definition of Done checks passed. Login, Dashboard,
  Supabase schema/RLS/seed, runner queue + heartbeat, n8n triage webhook all verified end to end.
- Milestone 2 (Web and API test plan end to end): **approved by the operator on 01.12.2026.**
- Milestone 3 (Desktop/Plugin test plan end to end): **approved by the operator on 01.12.2026** after a
  run from the UI (10 passed, 3 failed, 1 error, 1 skipped, as planned). Steps and the DoD are in `README.md`.
- n8n moved to the instance `mimog.app.n8n.cloud` on 01.12.2026; that trial expired (gone by 19.12.2026). On 20.12.2026
  both workflows were imported into the new trial instance `neonlamb.app.n8n.cloud` (trial ends ~03.01.2027).
  Import replaces the webhook path with a random id: set it back to `reprova-triage` / `reprova-run-finished`.
  Copy the webhook secret without a trailing newline, or the right secret gets 403.
- Milestone 4 (finding verification): **approved by the operator and merged to `main` (#3) on 07.12.2026.** Plan: `../Reprova/MILESTONE-4-PLAN.md`.
  Stage 1 (data) done: `supabase/m4.sql` (index + demo findings in every status and verdict, ids `*-9x`,
  fingerprints `demo-fp-*`, so real runs never link to them). Runner RLS + column guard already existed since M1.
  Shape detail: a finding keeps its evidence list in `repro.evidence` (`[{id, kind, path}]`), and
  `ai_verdict.evidence_refs` point at those ids. Verify needs at least one item there.
  Stage 2 (F25) done: the executor runs the plan once, then a repro phase re-runs every failed case
  (`repro.py`). Re-run error -> `error`, re-run blocked -> `blocked`, any pass -> `flaky`, all failed -> `failed`
  with `<case>.repro.py` uploaded as evidence. `repro_summary()` gives `{attempts: planned, ran, failures}`:
  a run cut short by cancel or budget keeps `failures < attempts`, so it can never be confirmed.
  Stage 3 (F48) done: `fingerprint.py` (sha256 of case | target | expected | normalized error, 16 hex; every
  number is normalized, so "got 500" and "got 502" on one case are one finding) and `findings.py`: after the repro
  phase, `failed` -> finding `pending`, `error` -> finding with a code verdict `execution_error`; flaky, blocked,
  skipped -> none. A known fingerprint only appends the run to `occurrences`. Counts go to `runs.output.findings`.
  A database problem there never fails the run; it is noted in `runs.error`.
  Stage 4 (F26) code done: `triage_client.py` (payload, n8n call, `jsonschema` check against `triage_schema.json`,
  `enforce()` rules, cost vs `budget.max_ai_usd`). Triage runs BEFORE a new finding is inserted (the runner may not
  change triage_status later); any AI problem -> `needs_manual_triage`, run still `done`. Prompt:
  `n8n/prompts/triage_v1.md`; `python n8n/build_triage.py` regenerates `n8n/triage.json` from prompt + schema.
  `python -m reprova_runner ai-eval` scores `ai-tests/cases.json` and writes `ai-tests.md`.
  The n8n workflow runs `triage_v1` live since 02.12.2026 (Gemini credential attached, model id `gemini-3.8-flash` verified, ping ok). Billing is on for the AI Studio project. ai-eval on 07.12.2026: 12/12 (100%), AI cost $0.043 (see ai-tests.md). Stage 4 done.
- Milestone 4 stage 5 (F09) done 07.12.2026: `findings.html`, `assets/js/findings.js`, rules in `assets/js/findings-logic.js` (tested in `tests/web/findings.test.js`). Filter `?status=awaiting` = pending + needs_manual_triage (for the Dashboard card). Decisions save with `.eq('updated_at', …)`, so a change made meanwhile is never overwritten. `m4.sql` ran in Supabase (column order and the API demo run ids were fixed first).
- Milestone 4 stage 6 done 07.12.2026: Dashboard card "Findings awaiting verification" (count, confirmed / suspected split, opens `findings.html?status=awaiting`) and the hero line "N findings are waiting for verification". The Flaky column in Recent runs already came from `runs.summary`. The Reports card waits for Milestone 5.
- Milestone 4 stage 7 done 07.12.2026: every DoD item checked live (README, "Milestone 4 Definition of Done"). Approved; Milestone 5 builds on it.
- Milestone 5 (approved report, end of the MVP): **approved by the operator on 07.12.2026** (branch `milestone-5`). The MVP is complete.
  Operator decision at approval: a finding linked to a new run keeps the evidence it was created with (only `occurrences` grows). Plan: `../Reprova/MILESTONE-5-PLAN.md`.
  Decisions taken with the operator on 07.12.2026: the operator writes the text sections (code prefills a draft from data, no AI);
  up to 2 screenshots embedded per finding in the PDF, other evidence listed; PDF only for an approved version;
  Projects at risk = the four rules in the plan; an approved version is locked by a trigger, not only by the UI.
  Report language: English by default (from `projects.report_language`), Hebrew (RTL) as an option per version.
  (For a short while on 07.12.2026 reports were English only; the operator reversed that the same day.)
  Stage 3 done 07.12.2026: `report.html` + `assets/js/report.js` (list view; ?project=ID&v=N; Save with
  `.eq('updated_at', …)`; Approve dialog; Edit = new draft; Export inserts `runs` kind=report_pdf; polling every 5 s;
  the screen copies a finished PDF's path into the version, since the runner may not write projects).
  Demo state: Booking Web v1 and v2 approved; v2 has a PDF (reports/<project>/v2/report-en.pdf, made in stage 4).
  Stage 4 done 07.12.2026: `runner/reprova_runner/pdf.py` handles kind=report_pdf (approved versions only; up to 2
  screenshots per finding from the evidence bucket as data URIs, a missing one is listed in output, not an error;
  each screenshot is cropped to its top screen (1280x720 ratio) and shrunk to a 1200-wide JPEG q85 in Chromium,
  so long full-page captures stay readable; operator decision 07.12.2026;
  free text redacted, IDs/dates/approver kept; fix prompt removed when the switch is off; Chromium renders
  report-template/report.html from file://; uploads report-<lang>.pdf and a standalone .html to the reports bucket;
  output {pdf_path, html_path, pages, bytes, language, screenshots, missing_screenshots}). `db.download()` added.
  Stage 5 done 07.12.2026: Dashboard card "Reports awaiting approval" (projects whose latest version is a draft),
  Projects at risk (`assets/js/dashboard-logic.js`, the 4 rules, worst reason first, closed projects left out; "last run"
  = latest test_run/retest; tests in tests/web/dashboard.test.js) and the hero line. The demo data has no project at risk.
  Stage 6 done 07.12.2026 (MVP acceptance, README "Milestone 5 Definition of Done"): with the operator's approval
  API-91, PLG-03 (High) and PLG-08 (Medium) were verified, Customer API v1 (he, prompts) and Plugin v1 (en, no
  prompts) approved and exported. Demo state now: Booking Web v1+v2 approved (PDF v2), Customer API v1 approved
  (PDF he), Plugin v1 approved (PDF) + v2 draft (from the Edit test). Fixed on the way: <bdi> on client/product
  names (RTL period), headings kept with their content in print.
  Added after acceptance at the operator's request (07.12.2026): the Web adapter also saves `<case>_failure.png`
  (the viewport at the moment of failure, failing element scrolled into view and outlined red); report and PDF
  pick it first (pickShots / pick_shots). Existing findings keep their evidence (linking only adds occurrences).
  Stage 1 done 07.12.2026: `supabase/m5.sql` (trigger `projects_reports_locked`, demo reports) ran in Supabase.
- Milestone 6 (Retest, AI switch, run-finished mail, evidence retention; first of the Should): **approved by the operator on 08.12.2026** (redaction step done as "no saved successful executions", report v3 approved + PDF) on branch
  `milestone-6`. Plan: `../Reprova/MILESTONE-6-PLAN.md`, approved by the operator on 07.12.2026 with every recommendation
  in its section 4 (record_retest RPC marks fixed; 3 attempts, all must pass; only verified findings; a different failure
  stays still_failing, no new finding; a fixed finding that fails again in a normal run only gets an occurrence plus a
  Projects at risk rule; mail to one fixed test address set in n8n, English, test_run and retest only; repro files of open
  findings and the reports bucket are never purged; trace only for failed/error; "Fixed since last report" section).
  Stage 1 done 07.12.2026: `supabase/m6.sql` (same in policies.sql) applied in Supabase. The runner column guard now applies
  to direct updates only (`current_user = authenticated`); `record_retest(run_id)` is security definer, accepts only a
  `retest` run that is `done`, touches only `payload.finding_ids` of that project, is idempotent per run, and is the only
  way a finding becomes `fixed`. Fixture: `python fixtures/demo_targets.py --build 1.4.1-fix` fixes the zero-nights booking
  bug only. The 40-day-old demo run for retention moved to stage 6.
  Stage 2 code done 07.12.2026: `retest.py` (class Retest(Executor); repro file read with ast.literal_eval, never run;
  attempts stop at the first non-pass; output.retest saved on close via Executor._output(), then db.record_retest();
  the RPC itself writes output.retest.applied on its first call, because runs_runner_update forbids the runner to update a
  done run; an RPC failure leaves applied empty and the run done). Worker routes retest before the plan check. CLI
  `python -m reprova_runner retest <run_id>` (queue.claim). Tests: tests/test_retest.py (16); runner 121 passed, 1 skipped.
  FakeDB.update_if_status mirrors runs_runner_update. Stage 2 done 07.12.2026, live: WEB-02 and API-02 verified High;
  against build 1.4.1-fix WEB-02 became fixed, API-02 stayed verified with an occurrence.
  Stage 3 done 07.12.2026: assets/js/retest-logic.js (rules, tested) and retest-dialog.js (shared by findings.js and
  plan.js; one retest run per project; build required; warns when a finding already failed on that build). Findings:
  Retest button, multi-select, status line polled every 5s, Retest history, Fixed (Verified). Verify is blocked on a fixed
  finding. Plan: ↻ Retest (N) and per-finding outcomes. Dashboard: ↻ in Recent runs, "N findings fixed in the last
  retest". Report: buildSnapshot takes coverage, summary and build from the latest test_run (never a retest) and adds
  `fixed` (fixedSince the previous approved version); render.js prints "Fixed since last report" only when non-empty.
  npm test 49/49.
  Stage 4 done 07.12.2026 (F29): runs.output.ai = on/off; tests/test_ai_switch.py proves 0 webhook calls with the
  switch off (read once at run start; missing = on). UI: aiOff() in findings-logic.js, aiOffTag() in ui.js, shown in the
  project header, the Run card and on Findings (row and detail, with "Verify manually" note). The Findings page must
  select projects.client for this. Demo project with AI off: Demo Support Agent (client "Demo Retail", no plan).
  Stage 5 code done 07.12.2026 (F30): runner/reprova_runner/notify.py; worker.handle calls notify_run after every
  test_run/retest (done, error, cancelled), never raises. Payload = counts only (no steps, actual, evidence, contacts or
  target locations); free text (project, client, build, environment) through Redactor.text, ids/times/link untouched
  (number patterns would mangle uuids). 10 s timeout, one retry on network error or 5xx. Result stored by the RPC
  record_notify(run_id, result) (security definer, runner only, closed runs, first call only) in output.notify
  {sent, error, at}. runner.json: n8n_notify_url (empty = off), app_url (link base). n8n workflow "Reprova ·
  run-finished (F30)" id 3aXQH9ry8Zv34TOu, path reprova-run-finished, Header Auth = "Reprova webhook secret"; source
  n8n/run-finished.sdk.js, export n8n/run-finished.json (python n8n/export_run_finished.py; no credentials, recipient
  RECIPIENT_PLACEHOLDER). The Code node rebuilds subject and HTML itself, escapes everything, drops non-http links,
  and never reads a recipient from the payload. Tests: tests/test_notify.py (11); runner 136 passed, 1 skipped.
  Live 07.12.2026: workflow active (Gmail credential and recipient set by the operator in n8n only); ping 200, wrong
  secret 403; retest d048dd7c sent the email, n8n execution success, output.notify {sent: true}.
  Stage 6 done 07.12.2026 (F37): web adapter keeps the trace only for failed/error (passed = log + one viewport
  screenshot). runner/reprova_runner/cleanup.py: run_cleanup(db, dry_run) by finished_at vs client.retention_days
  (invalid or outside 7..365 -> 30); lists Storage under project/run; keeps *.repro.py of open findings and revisits
  such runs until the finding closes; marks repro.evidence[].purged_at; RPC record_retention writes
  output.retention {purged_at, files, bytes, days, kept}. CLI `cleanup [--dry-run]`; loop runs Scheduler (start + 24 h,
  not in `once`). UI: findings-logic isPurged/allPurged, verifyBlock 'evidence_purged'; plan.js strikes deleted files;
  pickShots and pdf.pick_shots skip purged shots; render.js labels them.
  Stage 7 (acceptance) 07.12.2026, results in README "Milestone 6 Definition of Done". Added decision 5:
  dashboard-logic failedAgain() and risk rule fixed_failed_again (a fixed finding seen by a later test_run;
  stays fixed, ranked after unreported_severe). Live retention: run 3ba79f34 (Demo Plugin) was moved back 34
  days and cleaned (23 files). Report v3 of Booking Web approved by the operator 08.12.2026, PDF exported (2 pages);
  n8n stored the X-QA-Secret header in executions; redaction is Enterprise-only, so since 08.12.2026 both
  workflows save no successful production executions (the 70 older ones were deleted, 0 left).
  The trigger skips the SQL editor (`app_role() = ''`), so seed files can reset demo reports.
  Stage 2 done 07.12.2026: `assets/js/report-logic.js` (buildSnapshot: verified, non-duplicate, non-execution-error
  findings only, each with evidence and the latest Verify from audit_trail; coverage per methodology; untested cases and
  parts; draftSections; version rules) and `report-template/` (report.html, report.css, render.js). render.js is a
  classic script (no import/export) with the en/he strings inside, so the same file runs in a page, in Playwright from
  file:// and in node --test. `toHTML(content, {images})` is pure; with fix prompts off the prompt is never built.
- Demo prep (after Milestone 6, branch `web-step-timeout`, 08.12.2026; demo on 18.12, plan `../Reprova/DEMO-PLAN.md`):
  Web adapter steps may carry `timeout_ms` (500-60000; default 4 s, goto 8 s); a bad value is an execution error.
  assert_text now waits for the element, then re-reads its text until it contains the value or the wait ends
  (element never there = error, text never matches = failed). Needed for Hostly's demo sign-in (5-8 s).
  Tests: `runner/tests/test_web_timeout.py`. Hint text in i18n `f.stepsHint.web_playwright`.
  Fixed 08.12.2026 (branch `web-shared-browser`, found by the first Hostly run): a project with two Web targets
  errored on every case of the second target (Playwright sync API allows one instance per thread). All Web
  targets of a run now share one browser (`_SharedBrowser`, ref-counted, closed by the last cleanup); each case
  still gets its own context. Test: test_adapters_demo `test_two_web_targets_in_one_run_share_one_browser`.
  Added 08.12.2026 (branch `web-select-viewport`, for CartWise): Web steps `select` {selector, value: option
  value or label}, `assert_no_text` {selector, contains} (reads once when the element exists, so put an
  assert_text first that proves the content loaded) and `viewport` {width, height: 200-4000}. A bad viewport
  is an execution error. Tests: `runner/tests/test_web_select_viewport.py`.
- Project flow (operator decision 17.12.2026, branch `project-flow`, before the demo): a bar under the top bar on
  every screen with a project menu (grouped by client, "All projects") and steps Setup -> Test plan -> Findings ->
  Report (DESIGN.md "ניווט בין המסכים"). Rules in `assets/js/flow-logic.js` (tests/web/flow.test.js), DOM in
  `assets/js/flowbar.js`. A step gets a check when done (setup: status not `setup`; plan: a done test_run;
  findings: a done test_run and nothing awaiting; report: latest version approved). With a project chosen, the top
  nav Projects/Findings/Reports open that project; the Dashboard stays global and alone remembers the last choice
  (localStorage `reprova-project`); every other screen shows what its URL names.
- Dashboard Command Center (operator request 17.12.2026, branch `dashboard-command-center`): the dark greeting strip
  restyled after the Reprova key visual (navy, violet/cyan glow, glass panels; CSS only, no photo), with the 30-day
  results ring from DESIGN.md (Passed, Failed, Flaky, Execution error; "Suspected" in the old spec is a finding
  verdict, runs have no such field) and a pass-rate-per-day line. Data: finished `test_run` runs only (no retests;
  blocked/skipped not counted; a day without runs is a gap, not 0%). Rules in `assets/js/command-logic.js`
  (tests/web/command.test.js), drawing in dashboard.js. Ring and line animate once, on the first render.
- Decisions taken with the operator for Milestone 2 (not spelled out in the spec):
  1. The runner reports which client `secret_refs` exist in the Keychain (names only) on its
     heartbeat row, in `runs.output`; Readiness reads it. Runner offline means "not checked".
  2. A minimal re-run of failed cases (`budget.repro_attempts`) decides Flaky now. AI triage,
     fingerprints and findings stay in Milestone 4.
  3. Test case steps are edited by the operator in plan.html (PoC step format). Demo plans: `fixtures/demo_plans.json`.
  4. SQL changes are files the operator runs by hand (`supabase/m2.sql`, `supabase/m3.sql`).
- Decisions taken with the operator for Milestone 3:
  1. Reprova's engines come from general QA methodologies so it can test any kind of software. The
     operator's other QA projects are separate and are not a source of code or tests (spec updated 01.12.2026).
  2. "timing" is the `assert_duration` step (Performance). Checks that need a DAW wait for F39 (Milestone 7).
  3. A missing installer is `blocked` at run time; Readiness does not check the path.
  4. Installers are only expanded into a per-attempt sandbox, never installed on the Mac.

## Rules
- **Stop at the end of every Milestone** and wait for the operator's explicit approval.
- Course stack only (`../Reprova/course-stack.md`). Approved exceptions: the local Python runner,
  and client credentials in the macOS Keychain.
- **No secrets in this repo, ever.** The browser holds only the Supabase anon key. The Gemini key
  and webhook secret live in n8n Credentials; the runner password, webhook secret and client
  credentials live in the Keychain (service `reprova`). No client names, URLs or files in the repo.
- Three Supabase tables only: `projects`, `runs`, `findings` (lists in jsonb columns).
  Keep `supabase/schema.sql` and `policies.sql` in sync with what is applied.
- The AI never closes a finding. Confirmed requires a failing repro on every attempt; an engine
  problem is `error` (execution error), never a product bug.
- UI is English by default with Hebrew (RTL) as an option; every status is color + icon + word.

## Live services
- Supabase project `reprova` (ref `wnqxqtbmadoetwwyceun`, eu-central-1). Users:
  operator (`app_metadata.role = admin`) and runner (`role = runner`).
- n8n Cloud instance `neonlamb.app.n8n.cloud`, workflows "Reprova · triage (triage_v1)" (webhook path
  `reprova-triage`) and "Reprova · run-finished (F30)" (`reprova-run-finished`), Header Auth `X-QA-Secret` (credential "Reprova webhook secret").
- Site: GitHub Pages from `main` / root.

## Run and test
```bash
cd runner && source .venv/bin/activate
pytest -q                          # runner unit tests
python -m reprova_runner check     # sign in, heartbeat, ping n8n
python -m reprova_runner run       # keep the runner going
```
