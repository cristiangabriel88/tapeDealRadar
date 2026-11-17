"""Background worker process: APScheduler in the Europe/Bucharest timezone.

Scheduled jobs (morning sweep 07:00, digest 08:00, FX, backup) are added by later milestones.
Idempotency for those lives in our own tables, so the scheduler itself can use an in-memory job store.
"""

from __future__ import annotations

import logging
import signal

from apscheduler.schedulers.blocking import BlockingScheduler

from retroradar import __version__
from retroradar.config import Settings
from retroradar.db import make_engine, make_session_factory, session_scope
from retroradar.jobs.requests import process_pending
from retroradar.models.settings import set_value
from retroradar.timeutil import LOCAL_TZ, utcnow

log = logging.getLogger(__name__)

HEARTBEAT_KEY = "worker.heartbeat"
HEARTBEAT_SECONDS = 30


def write_heartbeat(factory) -> None:
    with session_scope(factory) as session:
        set_value(session, HEARTBEAT_KEY, {"at": utcnow().isoformat(), "version": __version__})


def build_scheduler(settings: Settings) -> BlockingScheduler:
    factory = make_session_factory(make_engine(settings))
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
        args=[factory],
        id="job_requests",
        coalesce=True,
        max_instances=1,
    )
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
