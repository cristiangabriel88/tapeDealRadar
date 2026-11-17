from retroradar.db import session_scope
from retroradar.jobs.requests import enqueue, process_pending
from retroradar.jobs.worker import HEARTBEAT_KEY, write_heartbeat
from retroradar.models import JobRequest, JobStatus
from retroradar.models.settings import get_value


def _boom(_session, _payload):
    raise RuntimeError("adapter exploded")


def test_requests_run_once_and_failures_are_contained(session_factory):
    with session_scope(session_factory) as s:
        ok_id = enqueue(s, "ping", {"value": 7}).id
        bad_id = enqueue(s, "boom").id
        unknown_id = enqueue(s, "no-such-job").id

    handlers = {"ping": lambda _s, p: {"pong": p["value"]}, "boom": _boom}
    assert process_pending(session_factory, handlers) == 3
    assert process_pending(session_factory, handlers) == 0  # nothing runs twice

    with session_scope(session_factory) as s:
        ok, bad, unknown = (s.get(JobRequest, i) for i in (ok_id, bad_id, unknown_id))
        assert ok.status == JobStatus.DONE and ok.result == {"pong": 7}
        assert bad.status == JobStatus.FAILED and "adapter exploded" in bad.error
        assert unknown.status == JobStatus.FAILED and "no handler" in unknown.error
        assert all(j.finished_at for j in (ok, bad, unknown))


def test_heartbeat_is_recorded(session_factory):
    write_heartbeat(session_factory)
    with session_scope(session_factory) as s:
        assert "at" in get_value(s, HEARTBEAT_KEY)
