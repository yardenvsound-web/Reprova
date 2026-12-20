"""Reprova runner.

  python -m reprova_runner init-config        write an example runner.json (no secrets)
  python -m reprova_runner set-secret NAME    store a secret in the Keychain (runner-password, webhook-secret,
                                              or a client credential <project_id>/<ref>)
  python -m reprova_runner check              sign in, write one heartbeat, ping n8n
  python -m reprova_runner once               process at most one queued job
  python -m reprova_runner run                poll the queue until Ctrl+C
  python -m reprova_runner retest RUN_ID      process one queued retest now (F31)
  python -m reprova_runner cleanup [--dry-run]  delete evidence older than each client's retention_days (F37)
  python -m reprova_runner ai-eval            score ai-tests/cases.json against n8n (writes ai-tests.md)
"""
from __future__ import annotations

import argparse
import logging
import sys
import time

from . import config as cfgmod
from . import secrets
from .db import Database
from .db import SupabaseDatabase
from .cleanup import Scheduler, run_cleanup
from .notify import NotifyClient
from .queue import Queue
from .resilience import Recovery
from .triage_client import Prices, TriageClient
from .worker import handle

log = logging.getLogger("reprova_runner")


def sign_in(client, cfg: cfgmod.Config) -> None:
    """Sign in (again) on the same client; the client then sends the new token on every request."""
    client.auth.sign_in_with_password({"email": cfg.runner_email, "password": secrets.get(secrets.RUNNER_PASSWORD)})


def connect(cfg: cfgmod.Config):
    from supabase import create_client

    client = create_client(cfg.supabase_url, cfg.supabase_anon_key)
    sign_in(client, cfg)
    session = client.auth.get_session()
    role = (session.user.app_metadata or {}).get("role") if session and session.user else None
    if role != "runner":
        raise SystemExit(f'User {cfg.runner_email} must have app_metadata.role = "runner" (found: {role!r}).')
    return client


def cmd_check(cfg: cfgmod.Config) -> int:
    client = connect(cfg)
    db = SupabaseDatabase(client)
    q = Queue(db, cfg.runner_id)
    print("Supabase: signed in as runner")
    report = secret_report(db)
    print("Heartbeat:", "ok" if q.beat(output=report) else "row missing (run supabase/seed.sql)")
    if report:
        for account, ok in sorted(report["secret_refs"].items()):
            print(f"  Keychain {account}: {'found' if ok else 'MISSING'}")
    try:
        reply = TriageClient(cfg.n8n_triage_url, secrets.get(secrets.WEBHOOK_SECRET), timeout=10).ping()
        print("n8n triage:", reply)
    except Exception as exc:
        print("n8n triage: FAILED -", exc)
        return 1
    return 0


def make_notifier(cfg: cfgmod.Config) -> NotifyClient | None:
    """F30: the run-finished email client, or None when n8n_notify_url is not set."""
    if not cfg.n8n_notify_url:
        log.info("run-finished email off (no n8n_notify_url in runner.json)")
        return None
    try:
        return NotifyClient(cfg.n8n_notify_url, secrets.get(secrets.WEBHOOK_SECRET), timeout=10)
    except Exception as exc:   # no secret: runs go on, without the email
        log.warning("run-finished email off: %s", exc)
        return None


def secret_report(db: Database) -> dict | None:
    """Names of client credential refs found in the Keychain (F04), shown by Readiness."""
    try:
        return {"secret_refs": secrets.presence(db.project_targets()), "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    except Exception as exc:
        log.warning("could not check credential refs: %s", exc)
        return None


def loop(cfg: cfgmod.Config, once: bool) -> int:
    client = connect(cfg)
    db = SupabaseDatabase(client)
    q = Queue(db, cfg.runner_id)
    q.recover_stale(cfg.stale_seconds)
    triage = None
    try:
        triage = TriageClient(cfg.n8n_triage_url, secrets.get(secrets.WEBHOOK_SECRET),
                              timeout=cfg.triage_timeout_seconds)
        triage.ping()
        log.info("n8n triage webhook reachable")
    except Exception as exc:   # findings still get saved, as needs_manual_triage
        log.warning("n8n triage webhook not reachable: %s", exc)
    prices = Prices(cfg.ai_input_usd_per_m, cfg.ai_output_usd_per_m)
    notifier = make_notifier(cfg)
    retention = None if once else Scheduler(db)   # on start, then every 24 hours (F37)

    last_beat = 0.0
    log.info("runner %s started (poll %ss, heartbeat %ss)", cfg.runner_id, cfg.poll_seconds, cfg.heartbeat_seconds)
    recovery = Recovery(lambda: sign_in(client, cfg))

    def step() -> bool:
        """One poll; True when a job was handled."""
        nonlocal last_beat
        now = time.monotonic()
        if now - last_beat >= cfg.heartbeat_seconds:
            q.beat(output=secret_report(db))
            last_beat = now
        if retention:
            retention.tick()
        job = q.claim_next()
        if not job:
            return False
        handle(job, q, cfg.work_dir, triage_client=triage, prices=prices, notifier=notifier, app_url=cfg.app_url)
        q.beat(output=secret_report(db))
        last_beat = time.monotonic()
        return True

    while True:
        if once:   # a one-off run reports errors instead of waiting them out
            if step():
                return 0
            log.info("no queued job")
            return 0
        ran, _ = recovery.run(step)
        if ran:   # after a transient error Recovery has already waited
            time.sleep(cfg.poll_seconds)


def cmd_retest(cfg: cfgmod.Config, run_id: str) -> int:
    db = SupabaseDatabase(connect(cfg))
    q = Queue(db, cfg.runner_id)
    job = q.claim(run_id)
    if not job or job.get("kind") != "retest":
        print(f"Run {run_id} is not a queued retest (or another runner took it).")
        return 1
    status = handle(job, q, cfg.work_dir, notifier=make_notifier(cfg), app_url=cfg.app_url)
    run = db.get_run(run_id) or {}
    print(f"Retest {run_id}: {status}", (run.get("output") or {}).get("retest", {}).get("applied", ""))
    return 0 if status == "done" else 1


def cmd_cleanup(cfg: cfgmod.Config, dry_run: bool) -> int:
    db = SupabaseDatabase(connect(cfg))
    report = run_cleanup(db, dry_run=dry_run)
    for plan in report.runs:
        print(f"  run {plan.run_id} (finished {plan.finished_at}): {len(plan.delete)} file(s), "
              f"{plan.bytes / 1024:.0f} KB" + (f", kept {len(plan.kept)} repro file(s)" if plan.kept else ""))
    print(report.summary())
    for err in report.errors:
        print("  ERROR", err)
    return 1 if report.errors else 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="python -m reprova_runner")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-config")
    s = sub.add_parser("set-secret")
    s.add_argument("name", help="runner-password | webhook-secret | <project_id>/<ref>")
    sub.add_parser("check")
    sub.add_parser("once")
    sub.add_parser("run")
    r = sub.add_parser("retest", help="process one queued retest run now")
    r.add_argument("run_id")
    c = sub.add_parser("cleanup", help="delete evidence older than retention_days (F37)")
    c.add_argument("--dry-run", action="store_true", help="list what would be deleted; change nothing")
    sub.add_parser("ai-eval", help="run ai-tests/cases.json against the n8n triage webhook")
    args = p.parse_args(argv)

    if args.cmd == "init-config":
        print("Wrote", cfgmod.write_example())
        return 0
    if args.cmd == "set-secret":
        secrets.set_interactive(args.name)
        return 0
    cfg = cfgmod.load()
    if args.cmd == "check":
        return cmd_check(cfg)
    if args.cmd == "ai-eval":
        from . import ai_eval
        client = TriageClient(cfg.n8n_triage_url, secrets.get(secrets.WEBHOOK_SECRET), timeout=cfg.triage_timeout_seconds)
        return ai_eval.main(client, Prices(cfg.ai_input_usd_per_m, cfg.ai_output_usd_per_m))
    if args.cmd == "retest":
        return cmd_retest(cfg, args.run_id)
    if args.cmd == "cleanup":
        return cmd_cleanup(cfg, args.dry_run)
    try:
        return loop(cfg, once=args.cmd == "once")
    except KeyboardInterrupt:
        log.info("stopped")
        return 0


if __name__ == "__main__":
    sys.exit(main())
