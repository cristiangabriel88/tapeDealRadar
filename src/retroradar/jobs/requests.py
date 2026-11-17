"""The UI → worker queue.

The web process calls `enqueue`. The worker calls `process_pending` every few seconds; it claims each row
with a conditional UPDATE so a request never runs twice, even if two workers were started by mistake.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from retroradar.db import session_scope
from retroradar.models import JobRequest, JobStatus
from retroradar.timeutil import utcnow

log = logging.getLogger(__name__)

Handler = Callable[[Session, dict], dict | None]

# Milestones register their handlers here (run_sweep, recheck_listing, send_test_digest, ...).
HANDLERS: dict[str, Handler] = {
    "ping": lambda _session, payload: {"pong": payload.get("value")},
}


def enqueue(session: Session, kind: str, payload: dict | None = None) -> JobRequest:
    job = JobRequest(kind=kind, payload=payload or {})
    session.add(job)
    session.flush()
    return job


def _claim(factory: sessionmaker[Session], job_id: int) -> bool:
    with session_scope(factory) as session:
        claimed = session.execute(
            update(JobRequest)
            .where(JobRequest.id == job_id, JobRequest.status == JobStatus.PENDING)
            .values(status=JobStatus.RUNNING, started_at=utcnow())
        ).rowcount
    return claimed == 1


def process_pending(factory: sessionmaker[Session], handlers: dict[str, Handler] | None = None) -> int:
    """Run every pending request once. Returns the number processed. One failure never stops the rest."""
    handlers = HANDLERS if handlers is None else handlers
    with session_scope(factory) as session:
        pending = session.scalars(
            select(JobRequest.id).where(JobRequest.status == JobStatus.PENDING).order_by(JobRequest.id)
        ).all()

    processed = 0
    for job_id in pending:
        if not _claim(factory, job_id):
            continue
        processed += 1
        with session_scope(factory) as session:
            job = session.get(JobRequest, job_id)
            handler = handlers.get(job.kind)
            try:
                if handler is None:
                    raise LookupError(f"no handler for job kind {job.kind!r}")
                job.result = handler(session, job.payload or {})
                job.status = JobStatus.DONE
            except Exception as exc:  # contained: the job is marked failed, the worker keeps going
                log.exception("job request failed", extra={"job_id": job_id, "kind": job.kind})
                session.rollback()
                job = session.get(JobRequest, job_id)
                job.status = JobStatus.FAILED
                job.error = f"{type(exc).__name__}: {exc}"
            job.finished_at = utcnow()
    return processed
