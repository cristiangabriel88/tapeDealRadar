"""Background worker process: APScheduler in the Europe/Bucharest timezone.

- Morning sweep, 07:00 by default (zoneinfo keeps it at local time across DST changes). If the Pi was off at that
  time, the sweep runs on start-up until the catch-up limit (11:00). Time, limit and on/off come from the Settings
  page; `sync_schedule` applies changes within a minute, no restart needed.
- After it, price lookups for broken listings (jobs.estimate).
- UI requests (run sweep now, recheck a listing, look up a model's prices, ping) are picked up from the
  job_requests table.
Idempotency lives in our own tables, so the scheduler itself can use an in-memory job store.
"""

from __future__ import annotations

import logging
import signal
from datetime import datetime, time

from apscheduler.schedulers.base import BaseScheduler
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.orm import Session, sessionmaker

from retroradar import __version__
from retroradar.config import Settings
from retroradar.db import make_engine, make_session_factory, session_scope
from retroradar.jobs.estimate import run_repair_estimates
from retroradar.jobs.requests import HANDLERS, Handler, process_pending
from retroradar.jobs.sweep import SweepAlreadyRunning, SweepSettings, recheck_listing, run_sweep
from retroradar.models.settings import get_value, set_value
from retroradar.timeutil import LOCAL_TZ, local_date, utcnow

log = logging.getLogger(__name__)

HEARTBEAT_KEY = "worker.heartbeat"
HEARTBEAT_SECONDS = 30
SCHEDULE_SYNC_SECONDS = 60
LAST_SCHEDULED_KEY = "sweep.last_scheduled_date"
SWEEP_JOB = "morning_sweep"


def parse_hm(text: str) -> time | None:
    """'07:00' -> time(7, 0); None for anything else."""
    try:
        hour, minute = (int(part) for part in str(text).split(":"))
        return time(hour, minute)
    except ValueError:
        return None


def sweep_trigger(cfg: SweepSettings) -> CronTrigger:
    at = parse_hm(cfg.time) or parse_hm(SweepSettings.time)
    return CronTrigger(hour=at.hour, minute=at.minute, timezone=LOCAL_TZ)


def write_heartbeat(factory) -> None:
    with session_scope(factory) as session:
        set_value(session, HEARTBEAT_KEY, {"at": utcnow().isoformat(), "version": __version__})


def scheduled_sweep(factory: sessionmaker[Session]) -> None:
    with session_scope(factory) as s:
        options = SweepSettings.load(s).options(trigger="scheduled")
    try:
        run_sweep(factory, options, progress=lambda m: log.info(m))
    except SweepAlreadyRunning as exc:
        log.warning("scheduled sweep skipped", extra={"reason": str(exc)})
        return
    with session_scope(factory) as s:
        set_value(s, LAST_SCHEDULED_KEY, local_date().isoformat())
    try:
        run_repair_estimates(factory, progress=lambda m: log.info(m))
    except Exception:  # the sweep itself succeeded; a lookup problem must not mark it failed
        log.exception("price lookups after the sweep failed")


def needs_catchup(factory: sessionmaker[Session], now: datetime | None = None) -> bool:
    local_now = (now or utcnow()).astimezone(LOCAL_TZ)
    with session_scope(factory) as s:
        cfg = SweepSettings.load(s)
        last = get_value(s, LAST_SCHEDULED_KEY)
    start, until = parse_hm(cfg.time), parse_hm(cfg.catchup_until)
    if not cfg.enabled or start is None or until is None or not start <= local_now.time() < until:
        return False
    return last != local_now.date().isoformat()


def sync_schedule(scheduler: BaseScheduler, factory: sessionmaker[Session]) -> None:
    """Apply the Settings page's sweep time and on/off to the running scheduler."""
    with session_scope(factory) as s:
        cfg = SweepSettings.load(s)
    job = scheduler.get_job(SWEEP_JOB)
    if job is None:
        return
    trigger = sweep_trigger(cfg)
    if str(job.trigger) != str(trigger):
        log.info("sweep time changed", extra={"time": cfg.time})
        job = scheduler.reschedule_job(SWEEP_JOB, trigger=trigger)
    paused = job.next_run_time is None
    if cfg.enabled and paused:
        log.info("daily sweep switched on")
        scheduler.resume_job(SWEEP_JOB)
    elif not cfg.enabled and not paused:
        log.info("daily sweep switched off")
        scheduler.pause_job(SWEEP_JOB)


def build_handlers(factory: sessionmaker[Session]) -> dict[str, Handler]:
    def _sweep(session, payload):
        options = SweepSettings.load(session).options(sources=payload.get("sources"), trigger="manual")
        try:
            result = run_sweep(factory, options, progress=lambda m: log.info(m))
        except SweepAlreadyRunning as exc:
            return {"skipped": str(exc)}
        return {
            "new": result["new"],
            "requests": result["requests"],
            "sources": {s["key"]: s["status"] for s in result["sources"]},
        }

    def _recheck(_session, payload):
        return recheck_listing(factory, int(payload["listing_id"]))

    def _estimate(_session, payload):
        return run_repair_estimates(factory, listing_ids=[int(payload["listing_id"])], force=True)

    return {**HANDLERS, "run_sweep": _sweep, "recheck_listing": _recheck, "estimate_model": _estimate}


def build_scheduler(settings: Settings) -> BlockingScheduler:
    factory = make_session_factory(make_engine(settings))
    handlers = build_handlers(factory)
    scheduler = BlockingScheduler(timezone=LOCAL_TZ)
    scheduler.add_job(
        write_heartbeat,
        "interval",
        seconds=HEARTBEAT_SECONDS,
        args=[factory],
        id="heartbeat",
        next_run_time=utcnow(),
        coalesce=True,
        max_instances=1,
    )
    scheduler.add_job(
        process_pending,
        "interval",
        seconds=5,
        args=[factory, handlers],
        id="job_requests",
        coalesce=True,
        max_instances=1,
    )
    with session_scope(factory) as s:
        cfg = SweepSettings.load(s)
    scheduler.add_job(
        scheduled_sweep,
        sweep_trigger(cfg),
        args=[factory],
        id=SWEEP_JOB,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=3600,
        **({} if cfg.enabled else {"next_run_time": None}),  # None = added paused
    )
    scheduler.add_job(
        sync_schedule,
        "interval",
        seconds=SCHEDULE_SYNC_SECONDS,
        args=[scheduler, factory],
        id="sync_schedule",
        coalesce=True,
        max_instances=1,
    )
    if needs_catchup(factory):
        log.info("morning sweep missed today; running it now")
        scheduler.add_job(scheduled_sweep, args=[factory], id="morning_sweep_catchup", next_run_time=utcnow())
    return scheduler


def run_worker(settings: Settings) -> None:
    for problem in settings.problems():
        log.warning("configuration problem", extra={"problem": problem})
    scheduler = build_scheduler(settings)

    def _stop(signum, _frame):
        log.info("worker stopping", extra={"signal": signum})
        scheduler.shutdown(wait=False)

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    log.info("worker started", extra={"db": str(settings.db_path), "demo": settings.demo})
    scheduler.start()
