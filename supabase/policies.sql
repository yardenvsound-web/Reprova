-- Reprova row-level security (Milestone 1)
-- Two roles, set by hand in the Supabase dashboard on each user's app_metadata:
--   operator: {"role": "admin"}
--   runner:   {"role": "runner"}
-- Anonymous visitors get nothing: there is no anon policy on any table.

create or replace function public.app_role()
returns text
language sql
stable
set search_path = ''
as $$
  select coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '');
$$;

alter table public.projects enable row level security;
alter table public.runs     enable row level security;
alter table public.findings enable row level security;

-- ---------------------------------------------------------------- projects
drop policy if exists projects_admin_all   on public.projects;
drop policy if exists projects_runner_read on public.projects;

create policy projects_admin_all on public.projects
  for all to authenticated
  using      ((select public.app_role()) = 'admin' and owner_id = (select auth.uid()))
  with check ((select public.app_role()) = 'admin' and owner_id = (select auth.uid()));

create policy projects_runner_read on public.projects
  for select to authenticated
  using ((select public.app_role()) = 'runner');

-- ---------------------------------------------------------------- runs
drop policy if exists runs_admin_all     on public.runs;
drop policy if exists runs_runner_read   on public.runs;
drop policy if exists runs_runner_update on public.runs;

create policy runs_admin_all on public.runs
  for all to authenticated
  using      ((select public.app_role()) = 'admin' and owner_id = (select auth.uid()))
  with check ((select public.app_role()) = 'admin' and owner_id = (select auth.uid()));

create policy runs_runner_read on public.runs
  for select to authenticated
  using ((select public.app_role()) = 'runner');

-- The runner may only touch jobs that are in flight, and its own heartbeat row.
-- It may move a job to running / done / error / cancelled, never back to queued.
create policy runs_runner_update on public.runs
  for update to authenticated
  using (
    (select public.app_role()) = 'runner'
    and (status in ('queued', 'running', 'cancel_requested') or kind = 'runner_heartbeat')
  )
  with check (
    (select public.app_role()) = 'runner'
    and (status in ('running', 'cancel_requested', 'done', 'error', 'cancelled') or kind = 'runner_heartbeat')
  );

-- ---------------------------------------------------------------- findings
drop policy if exists findings_admin_all     on public.findings;
drop policy if exists findings_runner_read   on public.findings;
drop policy if exists findings_runner_insert on public.findings;
drop policy if exists findings_runner_update on public.findings;

create policy findings_admin_all on public.findings
  for all to authenticated
  using      ((select public.app_role()) = 'admin' and owner_id = (select auth.uid()))
  with check ((select public.app_role()) = 'admin' and owner_id = (select auth.uid()));

create policy findings_runner_read on public.findings
  for select to authenticated
  using ((select public.app_role()) = 'runner');

create policy findings_runner_insert on public.findings
  for insert to authenticated
  with check ((select public.app_role()) = 'runner');

create policy findings_runner_update on public.findings
  for update to authenticated
  using      ((select public.app_role()) = 'runner')
  with check ((select public.app_role()) = 'runner');

-- The runner may change only ai_verdict, repro and occurrences on a finding.
-- RLS is row-level, so the column limit is enforced with a trigger.
-- Only direct updates are limited (current_user = authenticated). record_retest (Milestone 6) is a
-- security definer function, so it may mark a finding fixed after its own checks.
create or replace function public.findings_runner_columns_guard()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if public.app_role() = 'runner' and current_user = 'authenticated' then
    if (to_jsonb(new) - array['ai_verdict', 'repro', 'occurrences', 'updated_at'])
       is distinct from
       (to_jsonb(old) - array['ai_verdict', 'repro', 'occurrences', 'updated_at']) then
      raise exception 'runner may only update ai_verdict, repro and occurrences';
    end if;
  end if;
  return new;
end;
$$;

drop trigger if exists findings_runner_columns on public.findings;
create trigger findings_runner_columns before update on public.findings
  for each row execute function public.findings_runner_columns_guard();

-- ---------------------------------------------------------------- record_retest
-- Applies a finished retest to its findings:
--   passed + verified   -> fixed, audit_trail {actor: system, action: retest_passed}
--   still_failing       -> stays open; the run is added to occurrences
--   inconclusive        -> no status change
--   every result        -> one retest_links entry {run_id, result, build, attempts, failures, at}
-- Only findings listed in payload.finding_ids of the same project are touched. Calling it twice for
-- one run changes nothing the second time (a finding that already links the run is skipped).
-- Returns {fixed, still_failing, inconclusive, skipped}; the first call also stores them in
-- runs.output.retest.applied (with "at").
create or replace function public.record_retest(p_run_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  r        public.runs%rowtype;
  item     jsonb;
  f        public.findings%rowtype;
  res      text;
  link     jsonb;
  now_ts   timestamptz := now();
  build_v  text;
  counts   jsonb := '{"fixed":0,"still_failing":0,"inconclusive":0,"skipped":0}'::jsonb;
  ids      jsonb;
begin
  if public.app_role() not in ('runner', 'admin') then
    raise exception 'record_retest: not allowed';
  end if;

  select * into r from public.runs where id = p_run_id;
  if not found then
    raise exception 'record_retest: run % not found', p_run_id;
  end if;
  if r.kind <> 'retest' then
    raise exception 'record_retest: run % is not a retest', p_run_id;
  end if;
  if r.status <> 'done' then
    raise exception 'record_retest: run % is %, not done', p_run_id, r.status;
  end if;
  if public.app_role() = 'admin' and r.owner_id <> auth.uid() then
    raise exception 'record_retest: not allowed';
  end if;

  ids     := coalesce(r.payload -> 'finding_ids', '[]'::jsonb);
  build_v := coalesce(r.build ->> 'version', '');

  for item in select value from jsonb_array_elements(coalesce(r.output -> 'retest' -> 'results', '[]'::jsonb))
  loop
    res := item ->> 'result';
    if res not in ('passed', 'still_failing', 'inconclusive') or not (ids ? (item ->> 'finding_id')) then
      counts := jsonb_set(counts, '{skipped}', to_jsonb((counts ->> 'skipped')::int + 1));
      continue;
    end if;

    select * into f from public.findings
     where id = (item ->> 'finding_id')::uuid and project_id = r.project_id
     for update;
    if not found or jsonb_path_exists(f.retest_links, '$[*] ? (@.run_id == $id)',
                                      jsonb_build_object('id', p_run_id::text)) then
      counts := jsonb_set(counts, '{skipped}', to_jsonb((counts ->> 'skipped')::int + 1));
      continue;
    end if;

    link := jsonb_build_object('run_id', p_run_id, 'result', res, 'build', build_v,
                               'attempts', coalesce((item ->> 'attempts')::int, 0),
                               'failures', coalesce((item ->> 'failures')::int, 0),
                               'at', now_ts);

    if res = 'passed' and f.triage_status = 'verified' then
      update public.findings
         set triage_status = 'fixed',
             retest_links  = retest_links || jsonb_build_array(link),
             audit_trail   = audit_trail || jsonb_build_array(jsonb_build_object(
                               'at', now_ts, 'actor', 'system', 'action', 'retest_passed',
                               'from', 'verified', 'to', 'fixed',
                               'note', 'Retest ' || p_run_id::text || case when build_v <> '' then ' · build ' || build_v else '' end)),
             updated_at    = now_ts
       where id = f.id;
      counts := jsonb_set(counts, '{fixed}', to_jsonb((counts ->> 'fixed')::int + 1));
    elsif res = 'still_failing' then
      update public.findings
         set retest_links = retest_links || jsonb_build_array(link),
             occurrences  = case when occurrences ? p_run_id::text then occurrences
                                 else occurrences || jsonb_build_array(p_run_id::text) end,
             audit_trail  = audit_trail || jsonb_build_array(jsonb_build_object(
                               'at', now_ts, 'actor', 'system', 'action', 'retest_failed',
                               'from', f.triage_status, 'to', f.triage_status,
                               'note', 'Retest ' || p_run_id::text || case when build_v <> '' then ' · build ' || build_v else '' end)),
             updated_at   = now_ts
       where id = f.id;
      counts := jsonb_set(counts, '{still_failing}', to_jsonb((counts ->> 'still_failing')::int + 1));
    else
      -- inconclusive, or passed on a finding that is no longer verified: link only
      update public.findings
         set retest_links = retest_links || jsonb_build_array(link),
             updated_at   = now_ts
       where id = f.id;
      counts := jsonb_set(counts, '{inconclusive}', to_jsonb((counts ->> 'inconclusive')::int + 1));
    end if;
  end loop;

  -- The runner may not update a run once it is done (runs_runner_update), so the summary is
  -- written here. Only the first call writes it; a repeat call would count everything as skipped.
  update public.runs
     set output = jsonb_set(output, '{retest,applied}', counts || jsonb_build_object('at', now_ts))
   where id = r.id and output -> 'retest' is not null and output #> '{retest,applied}' is null;

  return counts;
end;
$$;

revoke all on function public.record_retest(uuid) from public, anon;
grant execute on function public.record_retest(uuid) to authenticated;

-- ---------------------------------------------------------------- storage
drop policy if exists storage_admin_read    on storage.objects;
drop policy if exists storage_runner_read   on storage.objects;
drop policy if exists storage_runner_write  on storage.objects;
drop policy if exists storage_runner_update on storage.objects;
drop policy if exists storage_runner_delete on storage.objects;

create policy storage_admin_read on storage.objects
  for select to authenticated
  using (bucket_id in ('evidence', 'reports') and (select public.app_role()) = 'admin');

create policy storage_runner_read on storage.objects
  for select to authenticated
  using (bucket_id in ('evidence', 'reports') and (select public.app_role()) = 'runner');

create policy storage_runner_write on storage.objects
  for insert to authenticated
  with check (bucket_id in ('evidence', 'reports') and (select public.app_role()) = 'runner');

create policy storage_runner_update on storage.objects
  for update to authenticated
  using (bucket_id in ('evidence', 'reports') and (select public.app_role()) = 'runner');

-- Retention cleanup (Milestone 6) deletes old evidence.
create policy storage_runner_delete on storage.objects
  for delete to authenticated
  using (bucket_id = 'evidence' and (select public.app_role()) = 'runner');

-- anon gets nothing on these tables
revoke all on public.projects, public.runs, public.findings from anon;

-- ---------------------------------------------------------------- intake bucket (F49): operator only
drop policy if exists storage_admin_intake_read   on storage.objects;
drop policy if exists storage_admin_intake_write  on storage.objects;
drop policy if exists storage_admin_intake_update on storage.objects;
drop policy if exists storage_admin_intake_delete on storage.objects;
create policy storage_admin_intake_read on storage.objects
  for select to authenticated
  using (bucket_id = 'intake' and (select public.app_role()) = 'admin');
create policy storage_admin_intake_write on storage.objects
  for insert to authenticated
  with check (bucket_id = 'intake' and (select public.app_role()) = 'admin');
create policy storage_admin_intake_update on storage.objects
  for update to authenticated
  using (bucket_id = 'intake' and (select public.app_role()) = 'admin');
create policy storage_admin_intake_delete on storage.objects
  for delete to authenticated
  using (bucket_id = 'intake' and (select public.app_role()) = 'admin');

-- ---------------------------------------------------------------- record_notify (F30)
-- The runner may not update a run once it is closed (runs_runner_update), so the outcome of the
-- run-finished email is stored here: output.notify {sent, error, at}. Only for a closed test_run or
-- retest (runner role only); only the first call writes. The error is cut to 200 characters.
create or replace function public.record_notify(p_run_id uuid, p_result jsonb)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if public.app_role() <> 'runner' then
    raise exception 'record_notify: not allowed';
  end if;
  update public.runs
     set output = coalesce(output, '{}'::jsonb) || jsonb_build_object('notify', jsonb_build_object(
                    'sent',  coalesce((p_result ->> 'sent')::boolean, false),
                    'error', left(p_result ->> 'error', 200),
                    'at',    now()))
   where id = p_run_id
     and kind in ('test_run', 'retest')
     and status in ('done', 'error', 'cancelled')
     and output -> 'notify' is null;
end;
$$;

revoke all on function public.record_notify(uuid, jsonb) from public, anon;
grant execute on function public.record_notify(uuid, jsonb) to authenticated;

-- ---------------------------------------------------------------- record_retention (F37)
-- The retention cleanup stores what it deleted from a closed run: output.retention
-- {purged_at, files, bytes, kept[], days}. Runner role only; test_run or retest that is done, error or
-- cancelled. Written the first time, and again only while the last record kept repro files (they are
-- deleted once their finding is closed).
create or replace function public.record_retention(p_run_id uuid, p_info jsonb)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  kept jsonb := coalesce((select jsonb_agg(left(v, 300)) from jsonb_array_elements_text(
                  case when jsonb_typeof(p_info -> 'kept') = 'array' then p_info -> 'kept' else '[]'::jsonb end) v),
                '[]'::jsonb);
begin
  if public.app_role() <> 'runner' then
    raise exception 'record_retention: not allowed';
  end if;
  update public.runs
     set output = coalesce(output, '{}'::jsonb) || jsonb_build_object('retention', jsonb_build_object(
                    'purged_at', now(),
                    'files',     greatest(coalesce((p_info ->> 'files')::bigint, 0), 0),
                    'bytes',     greatest(coalesce((p_info ->> 'bytes')::bigint, 0), 0),
                    'days',      coalesce((p_info ->> 'days')::int, 30),
                    'kept',      kept))
   where id = p_run_id
     and kind in ('test_run', 'retest')
     and status in ('done', 'error', 'cancelled')
     and (output -> 'retention' is null
          or jsonb_array_length(coalesce(output -> 'retention' -> 'kept', '[]'::jsonb)) > 0);
end;
$$;

revoke all on function public.record_retention(uuid, jsonb) from public, anon;
grant execute on function public.record_retention(uuid, jsonb) to authenticated;
