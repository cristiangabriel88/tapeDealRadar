"""Dashboard and Sources pages (M0: health information only; listings arrive in M1)."""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from retroradar.jobs.requests import enqueue
from retroradar.jobs.worker import HEARTBEAT_KEY, HEARTBEAT_SECONDS
from retroradar.models import JobRequest, JobStatus, Source, SourceMode
from retroradar.models.settings import get_value
from retroradar.timeutil import ensure_utc, utcnow
from retroradar.web.auth import require_user, verify_csrf
from retroradar.web.deps import get_db, render

router = APIRouter(dependencies=[Depends(require_user)])


def worker_status(session: Session) -> dict:
    beat = get_value(session, HEARTBEAT_KEY)
    if not beat:
        return {"ok": False, "label": "Worker has never run", "at": None}
    at = ensure_utc(datetime.fromisoformat(beat["at"]))
    ok = utcnow() - at < timedelta(seconds=HEARTBEAT_SECONDS * 4)
    return {"ok": ok, "label": "Worker running" if ok else "Worker not responding", "at": at}


def recent_jobs(session: Session, limit: int = 8) -> list[JobRequest]:
    return list(session.scalars(select(JobRequest).order_by(JobRequest.id.desc()).limit(limit)))


@router.get("/")
def dashboard(request: Request, session: Session = Depends(get_db)):
    sources = list(session.scalars(select(Source).order_by(Source.region, Source.name)))
    return render(
        request,
        "pages/dashboard.html",
        {
            "nav": "dashboard",
            "worker": worker_status(session),
            "sources": sources,
            "auto_sources": [s for s in sources if s.mode == SourceMode.AUTO],
        },
    )


@router.get("/sources")
def sources_page(request: Request, session: Session = Depends(get_db)):
    sources = list(session.scalars(select(Source).order_by(Source.region, Source.name)))
    return render(
        request,
        "pages/sources.html",
        {
            "nav": "sources",
            "worker": worker_status(session),
            "sources": sources,
            "jobs": recent_jobs(session),
        },
    )


@router.get("/jobs/table")
def jobs_table(request: Request, session: Session = Depends(get_db)):
    return render(request, "partials/_jobs_table.html", {"jobs": recent_jobs(session)})


@router.post("/jobs/ping", dependencies=[Depends(verify_csrf)])
def ping_worker(request: Request, session: Session = Depends(get_db)):
    enqueue(session, "ping", {"value": utcnow().isoformat()})
    session.flush()
    return render(request, "partials/_jobs_table.html", {"jobs": recent_jobs(session)})


def has_pending(jobs: list[JobRequest]) -> bool:
    return any(j.status in (JobStatus.PENDING, JobStatus.RUNNING) for j in jobs)
