from datetime import datetime

import pytest
from apscheduler.schedulers.background import BackgroundScheduler

from retroradar.db import session_scope
from retroradar.jobs.sweep import SweepSettings
from retroradar.jobs.worker import LAST_SCHEDULED_KEY, SWEEP_JOB, needs_catchup, parse_hm, sweep_trigger, sync_schedule
from retroradar.models.settings import set_value
from retroradar.timeutil import LOCAL_TZ


def _save(factory, **values):
    with session_scope(factory) as s:
        SweepSettings(**values).save(s)


@pytest.fixture
def scheduler():
    sched = BackgroundScheduler(timezone=LOCAL_TZ)
    sched.add_job(lambda: None, sweep_trigger(SweepSettings()), id=SWEEP_JOB)
    sched.start(paused=True)  # jobs get their next run time, nothing executes
    yield sched
    sched.shutdown(wait=False)


def test_parse_hm():
    assert parse_hm("07:00").hour == 7 and parse_hm("23:59").minute == 59
    assert parse_hm("25:00") is None and parse_hm("7") is None and parse_hm("") is None


def test_sync_schedule_moves_pauses_and_resumes_the_sweep(session_factory, scheduler):
    _save(session_factory, time="06:15")
    sync_schedule(scheduler, session_factory)
    job = scheduler.get_job(SWEEP_JOB)
    assert (job.next_run_time.hour, job.next_run_time.minute) == (6, 15)

    _save(session_factory, time="06:15", enabled=False)
    sync_schedule(scheduler, session_factory)
    assert scheduler.get_job(SWEEP_JOB).next_run_time is None

    _save(session_factory, time="06:15", enabled=True)
    sync_schedule(scheduler, session_factory)
    assert scheduler.get_job(SWEEP_JOB).next_run_time is not None


def test_catchup_follows_the_stored_window(session_factory):
    at_nine = datetime(2026, 11, 18, 9, 0, tzinfo=LOCAL_TZ)
    assert needs_catchup(session_factory, at_nine)  # default 07:00–11:00, not run today
    _save(session_factory, time="07:00", catchup_until="08:30")
    assert not needs_catchup(session_factory, at_nine)
    _save(session_factory, enabled=False)
    assert not needs_catchup(session_factory, at_nine)
    _save(session_factory)
    with session_scope(session_factory) as s:
        set_value(s, LAST_SCHEDULED_KEY, "2026-11-18")
    assert not needs_catchup(session_factory, at_nine)  # already ran today
