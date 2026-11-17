"""Background worker process: APScheduler in the Europe/Bucharest timezone.

- 07:00 morning sweep (zoneinfo keeps it at 07:00 local across DST changes). If the Pi was off at 07:00, the
  sweep runs on start-up until 11:00.
- After it, price lookups for broken listings (jobs.estimate).
- UI requests (run sweep now, recheck a listing, look up a model's prices, ping) are picked up from the
  job_requests table.
Idempotency lives in our own tables, so the scheduler itself can use an in-memory job store.
"""

from __future__ import annotations

import logging
import signal
from datetime import datetime, time

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.orm import Session, sessionmaker

from retroradar import __version__
from retroradar.config import Settings
from retroradar.db import make_engine, make_session_factory, session_scope
from retroradar.jobs.estimate import run_repair_estimates
from retroradar.jobs.requests import HANDLERS, Handler, process_pending
from retroradar.jobs.sweep import SweepAlreadyRunning, SweepOptions, recheck_listing, run_sweep
from retroradar.models.settings import get_value, set_value
from retroradar.timeutil import LOCAL_TZ, local_date, utcnow

log = logging.getLogger(__name__)

HEARTBEAT_KEY = "worker.heartbeat"
HEARTBEAT_SECONDS = 30
SWEEP_TIME = time(7, 0)
SWEEP_CATCHUP_UNTIL = time(11, 0)
LAST_SCHEDULED_KEY = "sweep.last_scheduled_date"


def write_heartbeat(factory) -> None:
    with session_scope(factory) as session:
        set_value(session, HEARTBEAT_KEY, {"at": utcnow().isoformat(), "version": __version__})


def scheduled_sweep(factory: sessionmaker[Session]) -> None:
    try:
        run_sweep(factory, SweepOptions(trigger="scheduled"), progress=lambda m: log.info(m))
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
    if not SWEEP_TIME <= local_now.time() < SWEEP_CATCHUP_UNTIL:
        return False
    with session_scope(factory) as s:
        return get_value(s, LAST_SCHEDULED_KEY) != local_now.date().isoformat()


def build_handlers(factory: sessionmaker[Session]) -> dict[str, Handler]:
    def _sweep(_session, payload):
        try:
            result = run_sweep(
                factory,
                SweepOptions(sources=payload.get("sources"), trigger="manual"),
                progress=lambda m: log.info(m),
            )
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
    scheduler.add_job(
        scheduled_sweep,
        CronTrigger(hour=SWEEP_TIME.hour, minute=SWEEP_TIME.minute, timezone=LOCAL_TZ),
        args=[factory],
        id="morning_sweep",
        coalesce=True,
        max_instances=1,
        misfire_grace_time=3600,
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
