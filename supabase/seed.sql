-- Reprova demo data (Milestones 1 and 2). Dummy data only.
-- Before running: create the two users in Authentication > Users, then put the
-- operator's email below. The runner_id must match "runner_id" in runner.json.

do $$
declare
  operator_email text := 'yardenvsoundoperator@gmail.com';   -- <-- change to your operator user's email
  runner_id      text := 'runner-mac';
  op   uuid;
  p_web uuid; p_api uuid; p_plugin uuid; p_agent uuid; p_flow uuid;
  r1 uuid;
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
     'demo: browser crashed', now() - interval '1 day', now() - interval '1 day' + interval '2 minutes'),
    (op, p_api, 'test_run', 'done', '{"passed":24,"failed":3,"error":0,"blocked":0,"skipped":0,"flaky":0}',
     null, now() - interval '3 days', now() - interval '3 days' + interval '4 minutes'),
    (op, p_plugin, 'test_run', 'done', '{"passed":51,"failed":2,"error":0,"blocked":0,"skipped":0,"flaky":1}',
     null, now() - interval '5 hours', now() - interval '5 hours' + interval '9 minutes');

  -- an empty job for the Walking Skeleton: the runner should move it to done
  insert into public.runs (owner_id, project_id, kind, status)
  values (op, p_plugin, 'test_run', 'queued');

  -- five demo findings
  insert into public.findings (owner_id, project_id, run_id, test_case_id, target_id, fingerprint, title,
                               severity, priority, triage_status, ai_verdict, expected, actual)
  values
    (op, p_web, r1, 'WEB-03', 't-web', 'demo-fp-web-03', 'Double booking on the same night', 'high', 'p1', 'investigate',
     '{"verdict":"suspected","confidence":0.55}', 'Second booking is refused', 'Both bookings are accepted'),
    (op, p_web, r1, 'WEB-09', 't-web', 'demo-fp-web-09', 'Title missing on reload', 'low', 'p4', 'rejected',
     '{"verdict":"false_positive","confidence":0.8}', 'Page title is shown', 'Title appears after 300 ms'),
    (op, p_api, null, 'API-07', 't-api', 'demo-fp-api-07', 'Viewer can DELETE a customer', 'critical', 'p1', 'pending',
     '{"verdict":"confirmed","confidence":0.9}', '403 and no change', '204 and the customer is deleted'),
    (op, p_api, null, 'API-02', 't-api', 'demo-fp-api-02', 'Malformed JSON returns 500', 'medium', 'p3', 'needs_manual_triage',
     '{}', '400 with an error message', '500'),
    (op, p_plugin, null, 'ENG-04', 't-pkg', 'demo-fp-eng-04', 'Typo "Paino" goes to UNSORTED', 'high', 'p2', 'pending',
     '{"verdict":"confirmed","confidence":0.86}', '"Paino L" goes to KEYS', '"Paino L" goes to UNSORTED');
end;
$$;
