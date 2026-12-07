-- Reprova Milestone 4 migration. Run once in the Supabase SQL editor, after m3.sql.
-- Idempotent: running it again replaces the demo findings (fingerprints demo-fp-*) and nothing else.
-- seed.sql already contains the same data for a fresh install.
-- RLS for findings (runner read, insert, and the column guard trigger) is already in policies.sql
-- since Milestone 1, so there is no policy change here.

-- The Findings screen and the Dashboard card filter by project and triage_status.
create index if not exists findings_project_status_idx on public.findings (project_id, triage_status);

do $$
declare
  operator_email text := 'yardenvsoundoperator@gmail.com';   -- <-- same as in seed.sql
  op uuid; p_web uuid; p_api uuid; p_plugin uuid;
  r1 uuid; r2 uuid; r3 uuid; f_api uuid;
begin
  select id into op from auth.users where email = operator_email;
  if op is null then
    raise exception 'operator user % not found', operator_email;
  end if;
  select id into p_web    from public.projects where owner_id = op and name = 'Demo Booking Web';
  select id into p_api    from public.projects where owner_id = op and name = 'Demo Customer API';
  select id into p_plugin from public.projects where owner_id = op and name = 'Demo Plugin';
  if p_web is null or p_api is null or p_plugin is null then
    raise exception 'demo projects not found. Run seed.sql (or m2.sql and m3.sql) first.';
  end if;
  -- the latest finished test run of each demo project (null if there is none yet)
  select id into r1 from public.runs where project_id = p_web    and kind = 'test_run' and status = 'done' order by created_at desc limit 1;
  select id into r2 from public.runs where project_id = p_api    and kind = 'test_run' and status = 'done' order by created_at desc limit 1;
  select id into r3 from public.runs where project_id = p_plugin and kind = 'test_run' and status = 'done' order by created_at desc limit 1;

  if r1 is null or r2 is null or r3 is null then
    raise exception 'each demo project needs one finished test run (seed.sql adds them).';
  end if;

  delete from public.findings where owner_id = op and fingerprint like 'demo-fp-%';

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
