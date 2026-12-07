-- Reprova Milestone 5 migration. Run once in the Supabase SQL editor, after m4.sql.
-- Idempotent: running it again replaces the trigger and the reports of the three demo projects, nothing else.
-- schema.sql and seed.sql contain the same for a fresh install.
--
-- A report version lives in projects.reports (no new table):
--   {version, status: draft/approved, created_at, created_by, approved_at, approved_by, updated_at,
--    language: en/he, include_fix_prompts,
--    sections: {scope, exclusions, risks, recommendations},        written by the operator
--    snapshot: {generated_at, plan_version, runs[], summary, coverage[], untested[], findings[]} or null,
--    html_path, pdf_path, pdf_run_id}
-- snapshot.findings[]: {id, case_id, title, severity, priority, target_id, steps[], expected, actual,
--                       evidence[{id, kind, path}], decision{actor, at, note}, fix_prompt, occurrences}
-- The snapshot is stored inside the version, so an approved version never changes when a finding does.

-- ---------------------------------------------------------------- lock approved versions
-- An approved version may not be changed or removed. Only html_path, pdf_path and pdf_run_id may be
-- filled in later (the UI writes them after the runner makes the PDF).
-- The check runs for the signed-in roles (admin, runner). The SQL editor (no JWT, app_role() = '')
-- is not checked, so seed and migration files can reset demo data.
create or replace function public.projects_reports_lock()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  old_v jsonb;
  new_v jsonb;
  free  text[] := array['html_path', 'pdf_path', 'pdf_run_id'];
begin
  if public.app_role() = '' then
    return new;
  end if;
  for old_v in select value from jsonb_array_elements(coalesce(old.reports, '[]'::jsonb))
  loop
    continue when old_v ->> 'status' is distinct from 'approved';
    select value into new_v
      from jsonb_array_elements(coalesce(new.reports, '[]'::jsonb))
     where value -> 'version' = old_v -> 'version'
     limit 1;
    if new_v is null then
      raise exception 'report version % is approved and cannot be removed', old_v ->> 'version';
    end if;
    if (new_v - free) is distinct from (old_v - free) then
      raise exception 'report version % is approved and locked. Edit it to create a new version.', old_v ->> 'version';
    end if;
  end loop;
  return new;
end;
$$;

drop trigger if exists projects_reports_locked on public.projects;
create trigger projects_reports_locked before update of reports on public.projects
  for each row execute function public.projects_reports_lock();

-- ---------------------------------------------------------------- demo reports
do $$
declare
  operator_email text := 'yardenvsoundoperator@gmail.com';   -- <-- same as in seed.sql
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
