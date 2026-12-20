# Reprova

Operator console and local runner for a managed QA service.
Spec documents (PRD, ARCHITECTURE, DESIGN, MILESTONES) live outside this public repo.

**Current state: Milestone 3, Desktop/Plugin test plan end to end** (approved 01.12.2026). Milestone 2 (approved 01.12.2026) brought Project Setup with Intake and Readiness, the methodology
catalog, Test Plan & Run, the full queue, Keychain credential refs, secret/PII redaction, the Web and API
adapters and the first Dashboard. Milestone 3 adds the Desktop/Plugin adapter (macOS installers, tested in
a sandbox by the catalog methodologies), a demo Plugin, and a schema check on every result.

> This repo is public. Never commit keys, passwords, client names, URLs or files.
> Secrets live only in the macOS Keychain and in n8n Credentials.

## Layout

```
index.html                 Dashboard
project.html               Projects list and Project Setup (Targets, Intake, Readiness)
plan.html                  Test Plan & Run
login.html                 sign in
assets/  i18n/             CSS, JS modules, EN/HE strings
catalog/methodologies.json methodology catalog (F11)
supabase/                  schema.sql, policies.sql, seed.sql, m2.sql and m3.sql (migrations)
runner/                    Python runner (runs on the operator's Mac)
fixtures/                  local demo targets with seeded defects, and the demo Test Plans
fixtures/demo-plugin/      demo Plugin installer source (payload, scripts, build_pkg.py)
tests/web/                 Node tests for Intake and Readiness
n8n/                       exported workflows, without credentials
```

## Setup (one time)

### 1. Supabase
Done: project `reprova` (eu-central-1) exists, `schema.sql` and `policies.sql` are applied.
1. **Authentication > Users > Add user**, with **Auto Confirm User** checked: create `operator@…` and `runner@…`.
2. **Authentication > Sign In / Providers > Email**: turn off "Allow new users to sign up".
3. Set the roles and load the demo data (or ask Claude to do it with the two emails):
   ```sql
   update auth.users set raw_app_meta_data = raw_app_meta_data || '{"role":"admin"}'  where email = 'operator@…';
   update auth.users set raw_app_meta_data = raw_app_meta_data || '{"role":"runner"}' where email = 'runner@…';
   ```
   then run `supabase/seed.sql` (edit the operator email at its top first).

### 2. Website
1. `assets/js/config.js` already holds the project URL and the anon key (public by design).
2. Push to `main`, then **Settings > Pages > Deploy from branch > main / root**.
3. Open `https://<you>.github.io/<repo>/login.html` and sign in as the operator.

### 3. n8n (cloud instance)
The workflow **Reprova · triage (walking skeleton)** exists in the n8n instance `neonlamb.app.n8n.cloud`
(webhook path `reprova-triage`; moved there on 20.12.2026). To recreate it elsewhere, import `n8n/triage.json`,
set the webhook path back to `reprova-triage` (import replaces it with a random id), and change `n8n_triage_url` in `runner.json`.
1. **Credentials > New > Header Auth**, name `Reprova webhook secret`,
   header name `X-QA-Secret`, value: the runner's webhook secret
   (`security find-generic-password -s reprova -a webhook-secret -w`), or a new long random string that you
   also store with `python -m reprova_runner set-secret webhook-secret`.
2. Open the workflow, on the **Webhook triage** node set Authentication = **Header Auth** and pick that credential.
3. **Publish / Activate** the workflow.

### 4. Runner (on the Mac)
```bash
cd runner
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m reprova_runner init-config          # writes ~/Library/Application Support/Reprova/runner.json
# edit runner.json: runner_email (URL, anon key and n8n URL are prefilled)
python -m reprova_runner set-secret runner-password
python -m reprova_runner set-secret webhook-secret   # same value as the n8n credential
python -m reprova_runner check                # sign in, heartbeat, ping n8n
python -m reprova_runner run                  # keep it running
```

## Milestone 6 setup (once)
- Supabase: run `supabase/m6.sql` (the RPCs `record_retest`, `record_notify`, `record_retention`; same content
  as in `policies.sql` for a fresh install).
- n8n: import `n8n/run-finished.json` (or rebuild it from `n8n/run-finished.sdk.js`). On the webhook pick
  "Reprova webhook secret"; on *Send email* connect a Gmail credential and replace `RECIPIENT_PLACEHOLDER`
  with the one test address. The recipient lives only in n8n, never in a payload. Activate the workflow.
- n8n, both workflows (triage and run-finished), *Settings*: **Save successful production executions = Do not
  save**, failed ones = Save, manual ones = Do not save. n8n would otherwise keep the `X-QA-Secret` header and
  the caller's IP in every execution; execution-data redaction is Enterprise-only.
- `runner.json`: `n8n_notify_url` (empty = no email) and `app_url` (the base of the link in the email).
- Fixed build for the Retest demo: `python fixtures/demo_targets.py --build 1.4.1-fix`.

## Milestone 6 walkthrough
1. Findings: tick verified findings (or *↻ Retest* in a finding, or *↻ Retest (N)* on Test Plan & Run),
   name the build, *Queue retest*. One `retest` run per project; with the runner off it waits.
2. `python -m reprova_runner run` (or `once`, or `retest <run_id>`): each finding's repro file runs up to
   3 times. All pass ► the finding becomes Fixed; a failure ► it stays open with a new occurrence;
   no repro file or an engine error ► inconclusive, nothing changes.
3. Every closed test run or retest sends one email with counts and a link (done, error or cancelled).
4. Project setup ► *AI triage* off: no finding of that client goes to n8n; the screens say "AI off".
5. `python -m reprova_runner cleanup --dry-run`, then without `--dry-run`: evidence of runs older than the
   client's retention (7–365 days, default 30) is deleted; repro files of open findings stay. The runner
   also does this on start and every 24 hours.
6. Report ► Edit makes a new draft with *Fixed since last report*.

## Milestone 6 Definition of Done
Checked on 07.12.2026 (acceptance, stage 7 of `MILESTONE-6-PLAN.md`). **Approved by the operator on 08.12.2026.**
- [x] Retest from the UI with the runner off: two `retest` runs stayed *queued*, then `once` ran them.
      API-02 (build 1.4.1-fix) ► still failing, a new occurrence, a `retest_links` entry; WEB-94 (a seeded
      finding with no repro file) ► inconclusive, unchanged. The fixed path ran live in stage 3: WEB-02 on
      1.4.1-fix passed 3/3 ► Fixed (run `1a14842e`). `runner/tests/test_retest.py` covers every outcome.
- [x] AI off (Booking Web, run `7a5ce48f`): `output.ai = off`, AI cost 0, and n8n *triage* shows only the
      runner's start-up pings, no triage call. The run had no new failure, so the proof that nothing is
      sent with a new failure is `runner/tests/test_ai_switch.py` (0 calls with 3 failures).
- [x] One email for each kind: test run (`7a5ce48f`), two retests (`46569601`, `1f38086d`) and a run
      cancelled while running (`f32e6f08`); each has `output.notify.sent = true`, and n8n's *Send email*
      succeeded. Wrong secret ► 403. `runner/tests/test_notify.py` covers the payload and failures.
- [x] Retention: `cleanup --dry-run` listed run `3ba79f34` (Demo Plugin; its dates were moved back 34 days
      to make it 40 days old for this test, original finish 2026-11-30 22:36 UTC) and changed nothing;
      the real run deleted its 23 files (19,902 bytes) and wrote `output.retention`; a second run found
      nothing; the newer run's 26 files and the `reports` bucket (6 files) were untouched. The run screen
      shows the files struck through, without links. Findings: deleted evidence shows "Deleted by retention
      policy on <date>" and Verify stays blocked when all of it is gone (checked on a demo finding,
      then restored). `runner/tests/test_cleanup.py` covers the repro-file rule.
- [x] Booking Web report v3 has *Fixed since last report* with WEB-02; approved by the operator 08.12.2026,
      PDF exported (`v3/report-en.pdf`, 2 pages, run done).
- [x] Projects at risk: "A fixed finding failed again" (decision 5), `tests/web/dashboard.test.js`.
- [x] Secret scan: the repo (Keychain values compared without printing; only the public anon key; the
      operator address in the seed SQL since Milestone 1), `n8n/run-finished.json` (no credentials, no
      address), the run-finished payloads and the email bodies in n8n (counts, client name, environment,
      link). n8n kept the `X-QA-Secret` header (and the caller's IP) in every execution of both workflows;
      redaction is Enterprise-only, so since 08.12.2026 both save no successful production executions
      (checked: a ping to each left no execution); the 70 older executions were deleted (n8n lists 0).
- [x] Tests: runner 156 passed, 1 skipped; `npm test` 54/54.

## Milestone 5 setup (once)
1. **Supabase:** run `supabase/m5.sql` in the SQL editor. It adds the trigger `projects_reports_locked`
   (an approved report version cannot be changed, only its PDF paths) and demo report versions.
   `schema.sql` and `seed.sql` hold the same, for a fresh project.
2. **Runner:** nothing new to install. `report_pdf` jobs use the Chromium that Playwright already has,
   and `report-template/` from this repo.

## Milestone 5 walkthrough
1. Findings: Verify the findings that belong in the report (a severity first).
2. Reports (or *Build report →* on Findings, or a Projects at risk line on the Dashboard): open the
   project. A draft is prefilled from the data; write Scope, Exclusions & limits, Risks and
   Recommendations. Options: report language (English by default, Hebrew right-to-left) and
   *Include fix prompts* (off by default). The preview is the same template as the PDF.
3. **Approve report** locks the version. **Edit** makes a new draft version; the approved one stays.
4. **Export PDF** queues a `report_pdf` run. With the runner off the screen shows
   *Queued · waiting for runner*; when it is up the PDF is made and **Download PDF** appears.
   Up to 2 screenshots per finding are embedded: first the screen at the moment of failure (the Web
   adapter scrolls to the failing step's element and outlines it in red, `<case>_failure.png`), then the
   top screen of the full-page capture (`<case>.png`), both as JPEG. The rest of the evidence is listed by name.
5. Dashboard: *Reports awaiting approval* counts projects whose latest version is a draft.
   *Projects at risk* lists, worst first: a verified Critical/High finding in no approved report;
   the last run ended in an execution error; findings waiting for verification over 3 days; a PDF
   request waiting over an hour.

## Milestone 5 Definition of Done
Checked on 07.12.2026 (the MVP acceptance test):
- [x] Only `verified` findings are issues in the report. Plugin v1 has PLG-03 and PLG-08; the suspected
      PLG-91 and the execution errors PLG-14 and PLG-92 are left out (`tests/web/report.test.js` too).
- [x] Every finding in the report lists its evidence and the decision line "Verified by … on …".
- [x] With *Include fix prompts* off there is no fix prompt in the PDF or its HTML (Plugin v1;
      `runner/tests/test_pdf.py`). With it on, it is there (Customer API v1, Booking Web v2).
- [x] The Hebrew report (Customer API v1) is right-to-left; IDs, targets, file names and the prompt
      stay left-to-right. A Latin client name ending in a period kept it in the wrong place; fixed.
- [x] Export PDF with the runner off showed *Queued · waiting for runner*; `python -m reprova_runner once`
      then made the PDF, and Download PDF returned the file.
- [x] An approved version is locked: an UPDATE as the operator role is refused by the trigger
      ("report version 1 is approved and locked"). Edit on Plugin v1 made a v2 draft with the same text;
      v1 stayed approved with its PDF.
- [x] A failed or errored Web case keeps the screen at the moment of failure (1280×720, the failing
      element scrolled into view and outlined), and the report and PDF show it first
      (`runner/tests/test_adapters_demo.py`, `test_pdf.py`, `report.test.js`). Added at the operator's
      request after the first acceptance round; findings created before it keep their full-page shots.
- [x] The three demo projects went through the whole flow: Booking Web v2 (English, fix prompts),
      Customer API v1 (Hebrew, fix prompts), Plugin v1 (English, no prompts), each with a PDF.
- [x] No credentials found: the repo (`git grep` for keys, tokens, passwords, JWTs; only the Supabase
      anon key, which is public by design), Supabase (`projects`, `runs`, `findings`; the heartbeat's
      `"api_key": true` is a presence flag), and the three PDFs and HTML files, also checked against the
      real Keychain values without printing them.

## Milestone 4 setup (once)
1. **Supabase:** run `supabase/m4.sql` in the SQL editor. It adds the findings index and 11 demo findings,
   one in every triage status and verdict (fingerprints `demo-fp-*`; running it again resets only those).
2. **n8n:** import `n8n/triage.json` (or update the existing *Reprova · triage* workflow from it). On the
   webhook pick the *Reprova webhook secret* credential; on the *Gemini* node pick a Google Gemini (PaLM)
   API credential. The key's Google AI Studio project needs billing: the Free tier allows 20 requests a
   day and its requests are often refused at busy times. Publish the workflow.
   `n8n/triage.json` is generated: after changing `n8n/prompts/triage_v1.md` or
   `runner/reprova_runner/triage_schema.json`, run `python n8n/build_triage.py` and update n8n again.
3. **Check it:** `python -m reprova_runner check` shows `stage: triage_v1`, and
   `python -m reprova_runner ai-eval` runs the 12 cases of `ai-tests.md` against the live model.

## Milestone 4 walkthrough
1. Run *Demo Booking Web*, *Demo Customer API* and *Demo Plugin* from their Test Plan pages.
   Every failed case runs 3 more times. A case that passes in one of them is Flaky (API-05) and gets
   no finding. A case that fails all 3 becomes a finding, and n8n / Gemini triages it before it is saved.
   An execution error (WEB-04, PLG-14) becomes a finding with a code verdict, never sent to the AI.
2. Dashboard: the *Findings awaiting verification* card counts them; a click opens Findings filtered to
   them (`findings.html?status=awaiting`).
3. Findings: pick a finding, read the evidence and the AI opinion (a suggestion only), choose a severity,
   then Verify, Reject (note required), Investigate, Duplicate or Defer. Each decision adds one audit line.
4. Run the same project again: the findings are linked (`seen 2 times`), not created again, and the AI
   is not called.

## Milestone 4 Definition of Done
Checked on 07.12.2026 (two rounds of the three demo projects, then one with n8n off):
- [x] A case that always fails gets 3 / 3 (WEB-02, API-02, PLG-03, PLG-06, PLG-08); API-05 is Flaky and is not sent to the AI (5 n8n calls for 5 consistent failures).
- [x] `confirmed` with a partial repro is saved as `suspected`: `runner/tests/test_triage.py`, and AI-07 in `ai-tests.md`.
- [x] With the n8n workflow off, the new finding is *Needs manual triage* and the run ends `done`.
- [x] The second round linked all 7 findings (`occurrences` of 2), created none, and made no n8n call.
- [x] Verify is blocked without evidence (and without a severity); every decision adds a line to `audit_trail`.
- [x] `ai-tests.md`: 12 / 12 (100%), $0.043.
- [x] AI cost of the three demo runs: $0.028 together.

## Milestone 3 setup (once)
1. **Supabase:** run `supabase/m3.sql` in the SQL editor. It gives *Demo Plugin* a draft Test Plan
   (15 cases) and adds Regression and Performance to its test set (it resets them if run again).
2. **Build the demo installer** (macOS `pkgbuild`; the `.pkg` is never committed):
   ```bash
   python3 fixtures/demo-plugin/build_pkg.py     # -> fixtures/demo-plugin/build/DemoPlugin-1.0.0.pkg + SHA256.txt
   ```
   The target `t-pkg` points at `fixtures/demo-plugin/`; the adapter takes the newest `.pkg` in that
   folder or one level down. A relative location is resolved from the repo root.
3. **Optional, client-name check:** list client names, one per line, in
   `~/Library/Application Support/Reprova/denylist.txt` (outside the repo, on purpose). The runner tests
   then fail if the adapter or the demo fixture mentions one of them.

**How the Desktop/Plugin adapter tests an installer.** Nothing is installed on the Mac. Each attempt
gets a sandbox in the run's work folder: the installer is expanded with `pkgutil --expand-full`, its
payload is copied into `<sandbox>/root`, and its pre/postinstall scripts run as you, with `HOME` set
to `<sandbox>/root/Users/tester`. Steps can only name paths inside the sandbox. A script that writes
to absolute paths could still reach the Mac, so run only installers you are authorised to test, or use
`{"action": "install", "scripts": false}`. Step reference: the top of
`runner/reprova_runner/adapters/desktop_plugin.py`, and the hint under Steps in the case editor.

## Milestone 3 walkthrough
1. Projects › *Demo Plugin*: in Intake mark the requirements document, written approval and installer
   Received (any dummy PDF for the uploads), and Save. Readiness becomes Ready.
2. Test Plan: approve the plan, then **Run**. The results use the same six states as Web and API.

| Case | Methodology | Expected state | Why |
|---|---|---|---|
| PLG-01 | Smoke | Passed | the engine reports version 1.0.0 |
| PLG-02 | Install | Passed | SHA-256 matches `SHA256.txt` |
| PLG-03 | Install | Failed | seeded: the installer is not signed |
| PLG-04 | Install | Passed | plug-in, engine, uninstaller and user settings are in place |
| PLG-05 | Install | Passed | uninstall `--dry-run` lists items and changes nothing |
| PLG-06 | Install | Failed | seeded: uninstall leaves the user preference file behind (user files are kept) |
| PLG-07 | Functional | Passed | files are grouped as audio, text and other |
| PLG-08 | Functional | Failed | seeded: `intro.WAV` is not recognised as audio (case-sensitive extension) |
| PLG-09, PLG-10 | Boundary | Passed | a 200-character file name; an empty folder |
| PLG-11 | Negative | Passed | a folder that does not exist gets exit 2 and a clear message |
| PLG-12 | Regression | Passed | three identical runs, input files unchanged |
| PLG-13 | Performance | Passed | 200 files scanned within 3 s (timing) |
| PLG-14 | Functional | Execution error | the case runs a program the installer does not contain: a test-definition problem |
| PLG-15 | Install | Skipped | Gatekeeper / notarization, not selected in the plan |
| any case, no `.pkg` at the location | | Blocked | the target is not there, which is not a failure |

## Milestone 3 Definition of Done
- [ ] A Test Plan built from the catalog (Smoke, Install, Functional, Boundary, Negative) runs to the end on the fixture.
- [ ] Every result is checked against the `NormalizedTestResult` schema (`runner/reprova_runner/normalized_result.schema.json`);
      one that does not match is stored as an execution error.
- [ ] The adapter holds no fixed path, real client file name or client detail.
- [ ] A crash of the adapter itself shows as `error` (execution error), not `failed`.

Automated checks: `runner/tests/test_adapter_desktop_plugin.py` (the demo plan end to end, schema,
crash and missing tool = error, hang = failed, missing installer = blocked, sandbox escape refused,
real home untouched, no fixed paths, optional denylist).

## Milestone 2 setup (once)
1. **Supabase:** run `supabase/m2.sql` in the SQL editor. It adds the Production-approval check and
   gives *Demo Booking Web* and *Demo Customer API* draft Test Plans (it resets them if run again).
2. **Runner:**
   ```bash
   cd runner && source .venv/bin/activate
   pip install -r requirements.txt && python -m playwright install chromium
   ```
3. **Demo credentials** (dummy values, any non-empty text). Copy each project's id from the address bar
   of its Project Setup page (`project.html?id=…`):
   ```bash
   python -m reprova_runner set-secret <web_project_id>/demo_web_login
   python -m reprova_runner set-secret <api_project_id>/demo_api_key
   python -m reprova_runner check     # lists every credential ref as found or MISSING
   ```
   The runner reports which refs exist (names only) on its heartbeat every 30 s, and Readiness shows them.
4. **Demo targets:** in a second terminal, `python fixtures/demo_targets.py` (Web on :8765, API on :8766).

## Milestone 2 walkthrough
1. Projects › *Demo Booking Web*: Readiness is **Not ready**. Upload a requirements document and a written
   approval in Intake (any dummy PDF), mark the test link and test users Received, and Save.
2. Go to Test Plan: approve the plan, then **Run**. Progress, events and results update every few seconds.
3. Same for *Demo Customer API*. Together the two runs show all six states.

| Case | Expected state | Why |
|---|---|---|
| WEB-01, API-01, API-03, API-04 | Passed | |
| WEB-02, API-02 | Failed | seeded bug: 0 nights is accepted |
| WEB-04 | Execution error | the step waits for an element that does not exist: a test-definition problem, not a product bug |
| API-05 | Flaky | fails every other call; the runner re-runs a failed case `repro_attempts` times |
| WEB-05, API-06 | Skipped | not selected in the plan |
| any case, demo targets stopped | Blocked | the environment is down, which is not a failure |

## Milestone 2 Definition of Done
- [ ] Run cannot be pressed while Readiness is incomplete or the plan is not approved.
- [ ] Without a requirements document and a written approval marked Received, Readiness shows Not ready.
- [ ] Adding a White Box target adds a read-only repo request to Intake; Copy request copies only the missing items.
- [ ] Deleting a `secret_ref` from the Keychain shows Not ready in the Keychain item (within ~30 s, with the runner online).
- [ ] The Web run and the API run finish, and all six states show as word and icon.
- [ ] A stopped demo environment returns `blocked`, not `failed`.
- [ ] Cancel during a run keeps what was completed and marks the run `cancelled`.
- [ ] A dummy password printed in a test log does not appear in the evidence in Storage (WEB-03 log shows `[REDACTED:demo_web_login]`).
- [ ] A Production target is not saved without the approval tick (also refused by the database).

Automated checks: `cd runner && pytest -q` (queue, executor, redaction, and both adapters against the
demo targets) and `npm test` (Intake and Readiness).

## Milestone 1 Definition of Done
- [ ] Sign-in as `operator` works; without a session `index.html` redirects to `login.html`.
- [ ] Reading `projects` with the anon key and no session returns no data
      (`curl "$URL/rest/v1/projects?select=id" -H "apikey: $ANON"` is refused with "permission denied": anon has no access at all).
- [ ] With the runner running the Dashboard shows "Runner online"; about 2 minutes after
      stopping it, "Runner offline".
- [ ] The seeded `queued` job moves to `done`; a job is claimed only once, even with two runners
      (`pytest runner/tests`).
- [ ] Searching the repo for key, token, password and secret finds no secret value.

## Tests
```bash
cd runner && pytest -q     # runner (the adapter tests drive Chromium, pytest and pkgbuild)
npm test                   # console logic (Node 20+)
```
