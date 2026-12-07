-- Reprova demo data (Milestones 1 to 5). Dummy data only.
-- Before running: create the two users in Authentication > Users, then put the
-- operator's email below. The runner_id must match "runner_id" in runner.json.

do $$
declare
  operator_email text := 'yardenvsoundoperator@gmail.com';   -- <-- change to your operator user's email
  runner_id      text := 'runner-mac';
  op   uuid;
  p_web uuid; p_api uuid; p_plugin uuid; p_agent uuid; p_flow uuid;
  r1 uuid; r2 uuid; r3 uuid; f_api uuid;
begin
  select id into op from auth.users where email = operator_email;
  if op is null then
    raise exception 'operator user % not found. Create it in Authentication > Users first.', operator_email;
  end if;

  -- five demo projects
  insert into public.projects (owner_id, name, status, client, product_type, parts, targets, test_set, test_plan, budget)
  values
    (op, 'Demo Booking Web', 'setup',
     '{"name":"Demo Hospitality Ltd.","ai_enabled":true,"retention_days":30}', 'web', '["gui","e2e"]',
     '[{"id":"t-web","kind":"web","access_mode":"black_box","location":"http://localhost:8765","environment":"staging","is_production":false,"production_approved":false,"secret_refs":["demo_web_login"]}]',
     '["smoke","functional","negative","regression"]',
     '{"version":1,"status":"draft","cases":[{"id":"WEB-01","catalog_id":"smoke","target_id":"t-web","adapter":"web_playwright","selected":true,"title":"Booking page shows its heading","requirement":"The booking page loads","priority":"high","preconditions":"","expected":"Heading reads Demo Bookings","tags":["smoke"],"steps":[{"action":"goto","path":"/"},{"action":"assert_text","selector":"h1","contains":"Demo Bookings"}]},{"id":"WEB-02","catalog_id":"negative","target_id":"t-web","adapter":"web_playwright","selected":true,"title":"Zero nights is refused","requirement":"A booking needs at least one night","priority":"high","preconditions":"","expected":"An error asks for at least one night","tags":["negative"],"steps":[{"action":"goto","path":"/"},{"action":"fill","selector":"#nights","value":"0"},{"action":"click","selector":"button[type=submit]"},{"action":"assert_text","selector":"#message","contains":"at least one night"}]},{"id":"WEB-03","catalog_id":"functional","target_id":"t-web","adapter":"web_playwright","selected":true,"title":"Test user can sign in","requirement":"Signed-in users are greeted","priority":"medium","preconditions":"Credential ref demo_web_login in the Keychain","expected":"Welcome message","tags":["auth"],"steps":[{"action":"goto","path":"/login"},{"action":"fill","selector":"#password","secret":"demo_web_login"},{"action":"click","selector":"button[type=submit]"},{"action":"assert_text","selector":"#welcome","contains":"Welcome"}]},{"id":"WEB-04","catalog_id":"functional","target_id":"t-web","adapter":"web_playwright","selected":true,"title":"Price summary is shown","requirement":"The form shows a price summary","priority":"low","preconditions":"","expected":"A price summary next to the form","tags":["ui"],"steps":[{"action":"goto","path":"/"},{"action":"assert_text","selector":"#price-summary","contains":"Total"}]},{"id":"WEB-05","catalog_id":"regression","target_id":"t-web","adapter":"web_playwright","selected":false,"title":"Sign-in link is on the booking page","requirement":"Users can reach sign-in","priority":"low","preconditions":"","expected":"Link to /login","tags":["regression"],"steps":[{"action":"goto","path":"/"},{"action":"assert_text","selector":"p","contains":"Sign in"}]}]}'::jsonb,
     '{"max_minutes":15,"max_ai_usd":1,"repro_attempts":3}')
  returning id into p_web;

  insert into public.projects (owner_id, name, status, client, product_type, parts, targets, test_set, test_plan, budget)
  values
    (op, 'Demo Customer API', 'setup',
     '{"name":"Demo CRM Inc.","ai_enabled":true,"retention_days":30}', 'api', '["api","auth"]',
     '[{"id":"t-api","kind":"api","access_mode":"black_box","location":"http://localhost:8766","environment":"staging","is_production":false,"production_approved":false,"secret_refs":["demo_api_key"]}]',
     '["smoke","functional","negative","boundary","security"]',
     '{"version":1,"status":"draft","cases":[{"id":"API-01","catalog_id":"smoke","target_id":"t-api","adapter":"api_pytest","selected":true,"title":"Health endpoint is ok","requirement":"The API is up","priority":"high","preconditions":"","expected":"","tags":["smoke"],"steps":[{"action":"request","method":"GET","path":"/api/health","expected_status":200,"assert_json":{"status":"ok"}}]},{"id":"API-02","catalog_id":"negative","target_id":"t-api","adapter":"api_pytest","selected":true,"title":"Zero-night quote is refused","requirement":"A quote needs at least one night","priority":"high","preconditions":"","expected":"","tags":["negative"],"steps":[{"action":"request","method":"GET","path":"/api/quote?nights=0","expected_status":400}]},{"id":"API-03","catalog_id":"security","target_id":"t-api","adapter":"api_pytest","selected":true,"title":"Customers need a token","requirement":"Customer data needs authentication","priority":"high","preconditions":"","expected":"","tags":["auth"],"steps":[{"action":"request","method":"GET","path":"/api/customers","expected_status":401}]},{"id":"API-04","catalog_id":"functional","target_id":"t-api","adapter":"api_pytest","selected":true,"title":"Customers list with a test token","requirement":"Authenticated users list customers","priority":"medium","preconditions":"Credential ref demo_api_key in the Keychain","expected":"","tags":["auth"],"steps":[{"action":"request","method":"GET","path":"/api/customers","expected_status":200,"auth":"demo_api_key"}]},{"id":"API-05","catalog_id":"functional","target_id":"t-api","adapter":"api_pytest","selected":true,"title":"Availability answers","requirement":"Availability is always answered","priority":"medium","preconditions":"","expected":"","tags":["availability"],"steps":[{"action":"request","method":"GET","path":"/api/availability","expected_status":200}]},{"id":"API-06","catalog_id":"boundary","target_id":"t-api","adapter":"api_pytest","selected":false,"title":"Quote for 365 nights","requirement":"Long stays are quoted","priority":"low","preconditions":"","expected":"","tags":["boundary"],"steps":[{"action":"request","method":"GET","path":"/api/quote?nights=365","expected_status":200}]}]}'::jsonb,
     '{"max_minutes":15,"max_ai_usd":1,"repro_attempts":3}')
  returning id into p_api;

  insert into public.projects (owner_id, name, status, client, product_type, parts, targets, test_set, test_plan, budget)
  values
    (op, 'Demo Plugin', 'setup',
     '{"name":"Demo Audio Ltd.","ai_enabled":true,"retention_days":30}', 'desktop_plugin', '["gui","engine","install"]',
     '[{"id":"t-pkg","kind":"installer","access_mode":"black_box","location":"fixtures/demo-plugin/","environment":"local_mac","is_production":false,"production_approved":false,"secret_refs":[]}]',
     '["smoke","install","functional","boundary","negative","regression","performance"]',
     '{"version":1,"status":"draft","cases":[{"id":"PLG-01","catalog_id":"smoke","target_id":"t-pkg","adapter":"desktop_plugin","selected":true,"title":"Engine starts and reports its version","requirement":"The engine runs after install","priority":"high","preconditions":"","expected":"Exit 0 and version 1.0.0","tags":["smoke"],"steps":[{"action":"install"},{"action":"run","path":"Library/Application Support/DemoPlugin/demo-engine","args":["--version"]},{"action":"assert_exit","code":0},{"action":"assert_output","contains":"1.0.0"}]},{"id":"PLG-02","catalog_id":"install","target_id":"t-pkg","adapter":"desktop_plugin","selected":true,"title":"Installer matches its published checksum","requirement":"The delivered installer is intact","priority":"high","preconditions":"","expected":"SHA-256 equals SHA256.txt","tags":["install"],"steps":[{"action":"pkg_sha256","file":"SHA256.txt"}]},{"id":"PLG-03","catalog_id":"install","target_id":"t-pkg","adapter":"desktop_plugin","selected":true,"title":"Installer is signed","requirement":"The installer is signed with a Developer ID Installer certificate","priority":"high","preconditions":"","expected":"pkgutil reports a valid signature","tags":["install"],"steps":[{"action":"pkg_signed"}]},{"id":"PLG-04","catalog_id":"install","target_id":"t-pkg","adapter":"desktop_plugin","selected":true,"title":"Install puts every part in place","requirement":"Plug-in, engine, uninstaller and user settings are installed","priority":"high","preconditions":"","expected":"All four paths exist after install","tags":["install"],"steps":[{"action":"payload_contains","paths":["Library/Audio/Plug-Ins/VST3/DemoPlugin.vst3/Contents/Info.plist","Library/Application Support/DemoPlugin/demo-engine","Library/Application Support/DemoPlugin/uninstall.sh"]},{"action":"install"},{"action":"assert_exists","paths":["Library/Audio/Plug-Ins/VST3/DemoPlugin.vst3/Contents/Info.plist","Library/Application Support/DemoPlugin/demo-engine","Library/Application Support/DemoPlugin/uninstall.sh","{home}/Library/Preferences/com.example.demoplugin.plist"]}]},{"id":"PLG-05","catalog_id":"install","target_id":"t-pkg","adapter":"desktop_plugin","selected":true,"title":"Uninstall dry run changes nothing","requirement":"--dry-run only lists what would be removed","priority":"medium","preconditions":"","expected":"Lists items, disk unchanged","tags":["install"],"steps":[{"action":"install"},{"action":"snapshot","dir":"{root}"},{"action":"run","path":"Library/Application Support/DemoPlugin/uninstall.sh","args":["--root","{root}","--dry-run"]},{"action":"assert_exit","code":0},{"action":"assert_output","contains":"would remove"},{"action":"assert_unchanged","dir":"{root}"}]},{"id":"PLG-06","catalog_id":"install","target_id":"t-pkg","adapter":"desktop_plugin","selected":true,"title":"Uninstall removes everything and keeps user files","requirement":"Uninstall leaves nothing behind and never touches user files","priority":"high","preconditions":"","expected":"No plug-in, engine or settings left; Documents unchanged","tags":["install"],"steps":[{"action":"install"},{"action":"make_files","dir":"{home}/Documents","files":["notes.txt"]},{"action":"snapshot","dir":"{home}/Documents"},{"action":"run","path":"Library/Application Support/DemoPlugin/uninstall.sh","args":["--root","{root}"]},{"action":"assert_exit","code":0},{"action":"assert_absent","paths":["Library/Audio/Plug-Ins/VST3/DemoPlugin.vst3","Library/Application Support/DemoPlugin","{home}/Library/Preferences/com.example.demoplugin.plist"]},{"action":"assert_unchanged","dir":"{home}/Documents"}]},{"id":"PLG-07","catalog_id":"functional","target_id":"t-pkg","adapter":"desktop_plugin","selected":true,"title":"Files are grouped by type","requirement":"Audio, text and other files are listed in their groups","priority":"high","preconditions":"","expected":"audio, text and other lines","tags":["functional"],"steps":[{"action":"install"},{"action":"make_files","dir":"{work}/in","files":["intro.wav","notes.txt","cover.png"]},{"action":"run","path":"Library/Application Support/DemoPlugin/demo-engine","args":["scan","{work}/in"]},{"action":"assert_exit","code":0},{"action":"assert_output","contains":["audio: intro.wav","text: notes.txt","other: cover.png"]}]},{"id":"PLG-08","catalog_id":"functional","target_id":"t-pkg","adapter":"desktop_plugin","selected":true,"title":"Upper-case extension is still audio","requirement":"File types are recognised regardless of letter case","priority":"medium","preconditions":"","expected":"intro.WAV listed as audio","tags":["functional"],"steps":[{"action":"install"},{"action":"make_files","dir":"{work}/in","files":["intro.WAV"]},{"action":"run","path":"Library/Application Support/DemoPlugin/demo-engine","args":["scan","{work}/in"]},{"action":"assert_output","contains":"audio: intro.WAV"}]},{"id":"PLG-09","catalog_id":"boundary","target_id":"t-pkg","adapter":"desktop_plugin","selected":true,"title":"One file with a 200-character name","requirement":"Very long file names are handled","priority":"low","preconditions":"","expected":"The single file is listed","tags":["boundary"],"steps":[{"action":"install"},{"action":"make_files","dir":"{work}/in","files":["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.wav"]},{"action":"run","path":"Library/Application Support/DemoPlugin/demo-engine","args":["scan","{work}/in"]},{"action":"assert_exit","code":0},{"action":"assert_output","contains":"audio: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.wav"}]},{"id":"PLG-10","catalog_id":"boundary","target_id":"t-pkg","adapter":"desktop_plugin","selected":true,"title":"Empty folder","requirement":"An empty folder is reported, not an error","priority":"low","preconditions":"","expected":"\"no files\", exit 0","tags":["boundary"],"steps":[{"action":"install"},{"action":"make_files","dir":"{work}/empty","files":[]},{"action":"run","path":"Library/Application Support/DemoPlugin/demo-engine","args":["scan","{work}/empty"]},{"action":"assert_exit","code":0},{"action":"assert_output","contains":"no files"}]},{"id":"PLG-11","catalog_id":"negative","target_id":"t-pkg","adapter":"desktop_plugin","selected":true,"title":"Folder that does not exist is refused","requirement":"A wrong path gets a clear message","priority":"medium","preconditions":"","expected":"Exit 2 with \"folder not found\"","tags":["negative"],"steps":[{"action":"install"},{"action":"run","path":"Library/Application Support/DemoPlugin/demo-engine","args":["scan","{work}/does-not-exist"]},{"action":"assert_exit","code":2},{"action":"assert_output","stream":"stderr","contains":"folder not found"}]},{"id":"PLG-12","catalog_id":"regression","target_id":"t-pkg","adapter":"desktop_plugin","selected":true,"title":"Same folder gives the same result and is not modified","requirement":"Results are repeatable and input files are never changed","priority":"medium","preconditions":"","expected":"3 identical runs, input unchanged","tags":["regression"],"steps":[{"action":"install"},{"action":"make_files","dir":"{work}/in","files":["intro.wav","notes.txt"]},{"action":"snapshot","dir":"{work}/in"},{"action":"run","path":"Library/Application Support/DemoPlugin/demo-engine","args":["scan","{work}/in"]},{"action":"assert_deterministic","times":3},{"action":"assert_unchanged","dir":"{work}/in"}]},{"id":"PLG-13","catalog_id":"performance","target_id":"t-pkg","adapter":"desktop_plugin","selected":true,"title":"200 files are scanned within 3 seconds","requirement":"Scanning stays fast","priority":"low","preconditions":"","expected":"Under 3000 ms","tags":["performance"],"steps":[{"action":"install"},{"action":"make_files","dir":"{work}/in","count":200,"ext":"wav"},{"action":"run","path":"Library/Application Support/DemoPlugin/demo-engine","args":["scan","{work}/in"]},{"action":"assert_exit","code":0},{"action":"assert_duration","max_ms":3000}]},{"id":"PLG-14","catalog_id":"functional","target_id":"t-pkg","adapter":"desktop_plugin","selected":true,"title":"Render command answers","requirement":"The engine can render a preview","priority":"low","preconditions":"","expected":"Exit 0","tags":["functional"],"steps":[{"action":"install"},{"action":"run","path":"Library/Application Support/DemoPlugin/demo-render","args":["--preview"]},{"action":"assert_exit","code":0}]},{"id":"PLG-15","catalog_id":"install","target_id":"t-pkg","adapter":"desktop_plugin","selected":false,"title":"Gatekeeper accepts the installer","requirement":"The installer is notarized","priority":"medium","preconditions":"","expected":"spctl accepts it as Notarized Developer ID","tags":["install"],"steps":[{"action":"pkg_gatekeeper"}]}]}'::jsonb,
     '{"max_minutes":15,"max_ai_usd":1,"repro_attempts":3}')
  returning id into p_plugin;

  insert into public.projects (owner_id, name, status, client, product_type, parts, targets)
  values
    (op, 'Demo Support Agent', 'on_hold',
     '{"name":"Demo Retail","ai_enabled":false,"retention_days":30}', 'ai_agent', '["ai"]', '[]')
  returning id into p_agent;

  insert into public.projects (owner_id, name, status, client, product_type, parts, targets)
  values
    (op, 'Demo Lead Workflow', 'closed',
     '{"name":"Demo Agency","ai_enabled":true,"retention_days":30}', 'workflow', '["workflow"]', '[]')
  returning id into p_flow;

  -- the runner's heartbeat row (the runner can only update it, not create it)
  insert into public.runs (owner_id, project_id, kind, status, claimed_by)
  values (op, null, 'runner_heartbeat', 'running', runner_id)
  on conflict do nothing;

  -- five demo runs
  insert into public.runs (owner_id, project_id, kind, status, summary, started_at, finished_at)
  values (op, p_web, 'test_run', 'done', '{"passed":18,"failed":1,"error":0,"blocked":0,"skipped":0,"flaky":0}',
          now() - interval '2 days', now() - interval '2 days' + interval '6 minutes')
  returning id into r1;

  insert into public.runs (owner_id, project_id, kind, status, summary, error, started_at, finished_at)
  values
    (op, p_web, 'test_run', 'error', '{"passed":4,"failed":0,"error":3,"blocked":0,"skipped":0,"flaky":0}',
     'demo: browser crashed', now() - interval '1 day', now() - interval '1 day' + interval '2 minutes');

  insert into public.runs (owner_id, project_id, kind, status, summary, started_at, finished_at)
  values (op, p_api, 'test_run', 'done', '{"passed":24,"failed":3,"error":0,"blocked":0,"skipped":0,"flaky":0}',
          now() - interval '3 days', now() - interval '3 days' + interval '4 minutes')
  returning id into r2;

  insert into public.runs (owner_id, project_id, kind, status, summary, started_at, finished_at)
  values (op, p_plugin, 'test_run', 'done', '{"passed":51,"failed":2,"error":0,"blocked":0,"skipped":0,"flaky":1}',
          now() - interval '5 hours', now() - interval '5 hours' + interval '9 minutes')
  returning id into r3;

  -- an empty job for the Walking Skeleton: the runner should move it to done
  insert into public.runs (owner_id, project_id, kind, status)
  values (op, p_plugin, 'test_run', 'queued');

  -- demo findings: one in every triage_status and every AI verdict (Milestone 4).
  -- Test case ids 9x are not in the demo plans, and fingerprints start with demo-fp-,
  -- so a real run never links to these rows.
  insert into public.findings (owner_id, project_id, run_id, test_case_id, target_id, fingerprint, title,
                               severity, priority, triage_status, ai_verdict, repro, expected, actual,
                               occurrences, audit_trail)
  values
    (op, p_api, r2, 'API-91', 't-api', 'demo-fp-api-91', 'Viewer token can delete a customer', 'critical', 'p1', 'pending',
     '{"verdict":"confirmed","confidence":0.9,"reasoning":"All 3 re-runs got 204 for a viewer token; the requirement says 403.","root_cause":{"text":"The DELETE handler checks that a token exists, not its role.","is_hypothesis":true},"fix_options":["Check the role before deleting","Add a role test for every write endpoint"],"fix_prompt":"In the customers DELETE handler, return 403 unless the token role is admin. Add a test with a viewer token.","evidence_refs":["ev1","ev2"],"model":"demo","prompt_version":"triage_v1"}',
     '{"attempts":3,"failures":3,"steps":["Get a viewer token","DELETE /api/customers/2 with it","GET /api/customers"],"steps_origin":"derived","repro_file":"demo/API-91/API-91.repro.py","evidence":[{"id":"ev1","kind":"log","path":"demo/API-91/response.json"},{"id":"ev2","kind":"log","path":"demo/API-91/plan.log"}]}',
     '403 and the customer stays', '204 and the customer is deleted',
     jsonb_build_array(r2), '[]')
  returning id into f_api;

  insert into public.findings (owner_id, project_id, run_id, test_case_id, target_id, fingerprint, title,
                               severity, priority, triage_status, ai_verdict, repro, expected, actual,
                               occurrences, duplicate_of, retest_links, audit_trail)
  values
    (op, p_web, r1, 'WEB-91', 't-web', 'demo-fp-web-91', 'Booking saved with a negative night count', null, null, 'pending',
     '{"verdict":"confirmed","confidence":0.88,"reasoning":"The form shows Booking saved for -1 nights on every re-run (screenshot ev1).","root_cause":{"text":"The submit handler has no validation.","is_hypothesis":true},"fix_options":["Validate nights >= 1 in the form","Validate again on the server"],"fix_prompt":"Add validation to the booking form so nights must be a whole number of at least 1, and show an error otherwise.","evidence_refs":["ev1"],"model":"demo","prompt_version":"triage_v1"}',
     '{"attempts":3,"failures":3,"steps":["Open /","Type -1 in Nights","Click Book"],"steps_origin":"derived","repro_file":"demo/WEB-91/WEB-91.repro.py","evidence":[{"id":"ev1","kind":"screenshot","path":"demo/WEB-91/screenshot.png"}]}',
     'An error asks for at least one night', 'Booking saved',
     jsonb_build_array(r1), null, '[]', '[]'),

    (op, p_web, r1, 'WEB-92', 't-web', 'demo-fp-web-92', 'Double booking on the same night', 'high', 'p1', 'investigate',
     '{"verdict":"suspected","confidence":0.55,"reasoning":"Both bookings are accepted, but the log does not show whether the second one was stored.","root_cause":{"text":"Possibly no unique check on room and date.","is_hypothesis":true},"fix_options":["Add a unique constraint on room and night"],"fix_prompt":"","evidence_refs":["ev1"],"model":"demo","prompt_version":"triage_v1"}',
     '{"attempts":3,"failures":3,"steps":["Book room 1 for tonight","Book room 1 for tonight again"],"steps_origin":"derived","repro_file":"demo/WEB-92/WEB-92.repro.py","evidence":[{"id":"ev1","kind":"screenshot","path":"demo/WEB-92/screenshot.png"}]}',
     'Second booking is refused', 'Both bookings are accepted',
     jsonb_build_array(r1), null, '[]',
     '[{"at":"2026-11-30T10:12:00Z","actor":"operator","action":"investigate","from":"pending","to":"investigate","note":"Check the database side"}]'),

    (op, p_web, r1, 'WEB-93', 't-web', 'demo-fp-web-93', 'Title missing on reload', 'low', 'p4', 'rejected',
     '{"verdict":"false_positive","confidence":0.8,"reasoning":"The title appears 300 ms after load; the test checked too early.","root_cause":{"text":"The test has no wait for the title.","is_hypothesis":false},"fix_options":["Wait for the title in the test"],"fix_prompt":"","evidence_refs":["ev1"],"model":"demo","prompt_version":"triage_v1"}',
     '{"attempts":3,"failures":3,"steps":["Open /","Reload"],"steps_origin":"derived","repro_file":"demo/WEB-93/WEB-93.repro.py","evidence":[{"id":"ev1","kind":"screenshot","path":"demo/WEB-93/screenshot.png"}]}',
     'Page title is shown', 'Title appears after 300 ms',
     jsonb_build_array(r1), null, '[]',
     '[{"at":"2026-11-29T16:40:00Z","actor":"operator","action":"reject","from":"pending","to":"rejected","note":"Test timing, not a product bug"}]'),

    (op, p_web, r1, 'WEB-94', 't-web', 'demo-fp-web-94', 'Sign-in page has no label for the password field', 'medium', 'p2', 'verified',
     '{"verdict":"confirmed","confidence":0.92,"reasoning":"The password input has no accessible name on every re-run (ev1).","root_cause":{"text":"The label wraps the input without a for attribute and the input has no id match.","is_hypothesis":false},"fix_options":["Add an id and a matching for attribute"],"fix_prompt":"On /login, give the password input an id and point its label at it with for=.","evidence_refs":["ev1"],"model":"demo","prompt_version":"triage_v1"}',
     '{"attempts":3,"failures":3,"steps":["Open /login","Inspect the password field name"],"steps_origin":"derived","repro_file":"demo/WEB-94/WEB-94.repro.py","evidence":[{"id":"ev1","kind":"log","path":"demo/WEB-94/accessibility.json"}]}',
     'Password field has an accessible name', 'No accessible name',
     jsonb_build_array(r1), null, '[]',
     '[{"at":"2026-11-28T09:05:00Z","actor":"operator","action":"set_severity","from":null,"to":"medium","note":""},{"at":"2026-11-28T09:06:00Z","actor":"operator","action":"verify","from":"pending","to":"verified","note":""}]'),

    (op, p_api, r2, 'API-92', 't-api', 'demo-fp-api-92', 'Malformed JSON returns 500', 'medium', 'p3', 'needs_manual_triage',
     '{}',
     '{"attempts":3,"failures":3,"steps":["POST /api/customers with body {bad"],"steps_origin":"derived","repro_file":"demo/API-92/API-92.repro.py","evidence":[{"id":"ev1","kind":"log","path":"demo/API-92/response.json"}]}',
     '400 with an error message', '500',
     jsonb_build_array(r2), null, '[]',
     '[{"at":"2026-11-30T08:00:00Z","actor":"system","action":"triage_failed","from":"pending","to":"needs_manual_triage","note":"n8n did not answer within 60 s"}]'),

    (op, p_api, r2, 'API-93', 't-api', 'demo-fp-api-93', 'Viewer can delete a customer through the bulk endpoint', 'critical', 'p1', 'duplicate',
     '{"verdict":"confirmed","confidence":0.85,"reasoning":"Same missing role check as API-91, on the bulk endpoint.","root_cause":{"text":"Shared delete handler without a role check.","is_hypothesis":true},"fix_options":["Fix the shared handler"],"fix_prompt":"","evidence_refs":["ev1"],"model":"demo","prompt_version":"triage_v1"}',
     '{"attempts":3,"failures":3,"steps":["DELETE /api/customers?ids=2 with a viewer token"],"steps_origin":"derived","repro_file":"demo/API-93/API-93.repro.py","evidence":[{"id":"ev1","kind":"log","path":"demo/API-93/response.json"}]}',
     '403', '204',
     jsonb_build_array(r2), f_api, '[]',
     '[{"at":"2026-11-30T08:30:00Z","actor":"operator","action":"duplicate","from":"pending","to":"duplicate","note":"Same root cause as API-91"}]'),

    (op, p_api, r2, 'API-94', 't-api', 'demo-fp-api-94', 'Quote endpoint accepts letters as nights', 'medium', 'p2', 'fixed',
     '{"verdict":"confirmed","confidence":0.9,"reasoning":"nights=abc returned 200 with amount 0 on every re-run.","root_cause":{"text":"int() fallback to 0 on a parse error.","is_hypothesis":false},"fix_options":["Return 400 on a parse error"],"fix_prompt":"","evidence_refs":["ev1"],"model":"demo","prompt_version":"triage_v1"}',
     '{"attempts":3,"failures":3,"steps":["GET /api/quote?nights=abc"],"steps_origin":"derived","repro_file":"demo/API-94/API-94.repro.py","evidence":[{"id":"ev1","kind":"log","path":"demo/API-94/response.json"}]}',
     '400', '200 with amount 0',
     jsonb_build_array(r2), null, jsonb_build_array(jsonb_build_object('run_id', r2, 'result', 'passed')),
     '[{"at":"2026-11-25T12:00:00Z","actor":"operator","action":"verify","from":"pending","to":"verified","note":""},{"at":"2026-11-27T12:00:00Z","actor":"system","action":"retest_passed","from":"verified","to":"fixed","note":"Demo retest"}]'),

    (op, p_plugin, r3, 'PLG-91', 't-pkg', 'demo-fp-plg-91', 'Scan output order changes between runs', null, null, 'pending',
     '{"verdict":"suspected","confidence":0.4,"reasoning":"The order differed, but no evidence was attached, so this is not verified.","root_cause":{"text":"Directory listing order is not sorted.","is_hypothesis":true},"fix_options":["Sort the file list before printing"],"fix_prompt":"","evidence_refs":[],"model":"demo","prompt_version":"triage_v1","unverified":true}',
     '{"attempts":3,"failures":3,"steps":["Scan the same folder 3 times","Compare the output"],"steps_origin":"derived","repro_file":"","evidence":[]}',
     'Identical output', 'Order differs',
     jsonb_build_array(r3), null, '[]', '[]'),

    (op, p_plugin, r3, 'PLG-92', 't-pkg', 'demo-fp-plg-92', 'Render helper is missing from the build', null, null, 'pending',
     '{"verdict":"execution_error","confidence":1,"reasoning":"The adapter could not start the command (state error). Set by code, not sent to AI.","root_cause":{"text":"","is_hypothesis":true},"fix_options":[],"fix_prompt":"","evidence_refs":["ev1"],"model":"code","prompt_version":"none"}',
     '{"attempts":3,"failures":0,"steps":[],"steps_origin":"derived","repro_file":"","evidence":[{"id":"ev1","kind":"log","path":"demo/PLG-92/adapter.log"}]}',
     'Exit 0', 'Adapter error: file not found',
     jsonb_build_array(r3), null, '[]', '[]'),

    (op, p_plugin, r3, 'PLG-93', 't-pkg', 'demo-fp-plg-93', 'Uninstaller prints a typo in its summary', 'low', 'p4', 'deferred',
     '{"verdict":"confirmed","confidence":0.95,"reasoning":"The summary line reads \"removd\" on every re-run (ev1).","root_cause":{"text":"Typo in the uninstall script.","is_hypothesis":false},"fix_options":["Fix the string"],"fix_prompt":"In uninstall.sh, change \"removd\" to \"removed\".","evidence_refs":["ev1"],"model":"demo","prompt_version":"triage_v1"}',
     '{"attempts":3,"failures":3,"steps":["Run uninstall.sh --dry-run"],"steps_origin":"derived","repro_file":"demo/PLG-93/PLG-93.repro.py","evidence":[{"id":"ev1","kind":"log","path":"demo/PLG-93/stdout.txt"}]}',
     '"would remove"', '"would removd"',
     jsonb_build_array(r3), null, '[]',
     '[{"at":"2026-11-30T11:00:00Z","actor":"operator","action":"defer","from":"pending","to":"deferred","note":"Cosmetic, next release"}]');
end;
$$;

-- Milestone 5: report versions of the three demo projects (same block as in m5.sql).
-- ---------------------------------------------------------------- demo reports
do $$
declare
  operator_email text := 'yardenvsoundoperator@gmail.com';   -- <-- same as above
  op uuid; p_web uuid; p_api uuid; p_plugin uuid;
  r1 jsonb; web_findings jsonb; web_v1 jsonb;
begin
  select id into op from auth.users where email = operator_email;
  if op is null then
    raise exception 'operator user % not found', operator_email;
  end if;
  select id into p_web    from public.projects where owner_id = op and name = 'Demo Booking Web';
  select id into p_api    from public.projects where owner_id = op and name = 'Demo Customer API';
  select id into p_plugin from public.projects where owner_id = op and name = 'Demo Plugin';
  if p_web is null or p_api is null or p_plugin is null then
    raise exception 'demo projects not found. Run seed.sql (or m2.sql to m4.sql) first.';
  end if;

  -- the run behind the demo findings of Booking Web
  select jsonb_build_object('id', r.id, 'kind', r.kind, 'status', r.status, 'started_at', r.started_at,
                            'finished_at', r.finished_at, 'summary', r.summary)
    into r1
    from public.runs r
    join public.findings f on f.run_id = r.id
   where f.owner_id = op and f.fingerprint = 'demo-fp-web-94';
  if r1 is null then
    raise exception 'demo finding WEB-94 not found. Run m4.sql first.';
  end if;

  -- verified findings of Booking Web, in the snapshot shape (only demo-fp-* rows, so this is stable)
  select coalesce(jsonb_agg(jsonb_build_object(
           'id', f.id, 'case_id', f.test_case_id, 'title', f.title, 'severity', f.severity,
           'priority', f.priority, 'target_id', f.target_id,
           'steps', coalesce(f.repro -> 'steps', '[]'::jsonb),
           'expected', f.expected, 'actual', f.actual,
           'evidence', coalesce(f.repro -> 'evidence', '[]'::jsonb),
           'decision', (select jsonb_build_object('actor', a ->> 'actor', 'at', a ->> 'at', 'note', a ->> 'note')
                          from jsonb_array_elements(f.audit_trail) a
                         where a ->> 'action' = 'verify'
                         order by a ->> 'at' desc limit 1),
           'fix_prompt', coalesce(f.ai_verdict ->> 'fix_prompt', ''),
           'occurrences', jsonb_array_length(f.occurrences)
         ) order by f.test_case_id), '[]'::jsonb)
    into web_findings
    from public.findings f
   where f.project_id = p_web and f.triage_status = 'verified' and f.fingerprint like 'demo-fp-%';

  web_v1 := jsonb_build_object(
    'version', 1, 'status', 'approved',
    'created_at', '2026-11-28T10:00:00Z', 'created_by', operator_email,
    'updated_at', '2026-11-28T10:20:00Z',
    'approved_at', '2026-11-28T10:20:00Z', 'approved_by', operator_email,
    'language', 'en', 'include_fix_prompts', false,
    'sections', jsonb_build_object(
      'scope', 'Black-box testing of the Demo Booking Web staging site: sign-in, search and booking (GUI and end-to-end).',
      'exclusions', 'No load testing. No payment provider. Production was not touched.',
      'risks', 'Accessibility gaps on the sign-in page can block screen-reader users.',
      'recommendations', 'Fix the verified finding and run a retest before the next release.'),
    'snapshot', jsonb_build_object(
      'generated_at', '2026-11-28T10:00:00Z',
      'plan_version', (select test_plan -> 'version' from public.projects where id = p_web),
      'runs', jsonb_build_array(r1),
      'summary', r1 -> 'summary',
      'coverage', '[]'::jsonb,
      'untested', '[]'::jsonb,
      'findings', web_findings),
    'html_path', null, 'pdf_path', null, 'pdf_run_id', null);

  -- Booking Web: v1 approved, v2 a draft made by editing it (snapshot rebuilt by the Report screen)
  update public.projects set reports = jsonb_build_array(
    web_v1,
    web_v1 || jsonb_build_object(
      'version', 2, 'status', 'draft',
      'created_at', '2026-12-01T09:00:00Z', 'updated_at', '2026-12-01T09:00:00Z',
      'approved_at', null, 'approved_by', null, 'snapshot', null))
  where id = p_web;

  -- Customer API: one draft in Hebrew, with fix prompts
  update public.projects set reports = jsonb_build_array(jsonb_build_object(
    'version', 1, 'status', 'draft',
    'created_at', '2026-12-02T09:00:00Z', 'created_by', operator_email, 'updated_at', '2026-12-02T09:00:00Z',
    'approved_at', null, 'approved_by', null,
    'language', 'he', 'include_fix_prompts', true,
    'sections', jsonb_build_object(
      'scope', 'בדיקות Black Box ל-Demo Customer API בסביבת staging: הרשאות, ולידציה ושגיאות.',
      'exclusions', 'בלי בדיקות עומס, ובלי גישה לקוד.',
      'risks', '',
      'recommendations', ''),
    'snapshot', null, 'html_path', null, 'pdf_path', null, 'pdf_run_id', null))
  where id = p_api;

  -- Plugin: one empty draft in English
  update public.projects set reports = jsonb_build_array(jsonb_build_object(
    'version', 1, 'status', 'draft',
    'created_at', '2026-12-03T09:00:00Z', 'created_by', operator_email, 'updated_at', '2026-12-03T09:00:00Z',
    'approved_at', null, 'approved_by', null,
    'language', 'en', 'include_fix_prompts', false,
    'sections', jsonb_build_object('scope', '', 'exclusions', '', 'risks', '', 'recommendations', ''),
    'snapshot', null, 'html_path', null, 'pdf_path', null, 'pdf_run_id', null))
  where id = p_plugin;
end;
$$;
