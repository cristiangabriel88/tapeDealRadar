"""Dashboard, Sources (health + run sweep now) and the worker queue."""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from retroradar.jobs.requests import enqueue
from retroradar.jobs.sweep import last_sweep, sweep_running
from retroradar.jobs.worker import HEARTBEAT_KEY, HEARTBEAT_SECONDS
from retroradar.models import JobRequest, JobStatus, Source, SourceMode, SourceRun
from retroradar.models.settings import get_value
from retroradar.pipeline.valuation import Assumptions
from retroradar.timeutil import ensure_utc, utcnow
from retroradar.web.auth import require_user, verify_csrf
from retroradar.web.deps import get_db, render
from retroradar.web.queries import DealFilters, dashboard_stats, find_deals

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


def sweep_state(session: Session) -> dict:
    queued = session.scalar(
        select(func.count(JobRequest.id)).where(
            JobRequest.kind == "run_sweep", JobRequest.status.in_([JobStatus.PENDING, JobStatus.RUNNING])
        )
    )
    running = sweep_running(session)
    if running:
        running = {**running, "since_dt": ensure_utc(datetime.fromisoformat(running["since"]))}
    return {
        "running": running,
        "queued": bool(queued),
        "last": last_sweep(session),
        "worker": worker_status(session),
    }


def latest_runs(session: Session) -> dict[int, SourceRun]:
    newest = select(func.max(SourceRun.id)).group_by(SourceRun.source_id)
    return {r.source_id: r for r in session.scalars(select(SourceRun).where(SourceRun.id.in_(newest)))}


@router.get("/")
def dashboard(request: Request, session: Session = Depends(get_db)):
    sources = list(session.scalars(select(Source).order_by(Source.sort_order)))
    latest, _ = find_deals(session, DealFilters(sort="newest"))
    drops, _ = find_deals(session, DealFilters(sort="drop", drops="1"))
    return render(
        request,
        "pages/dashboard.html",
        {
            "nav": "dashboard",
            "worker": worker_status(session),
            "auto_sources": [s for s in sources if s.mode == SourceMode.AUTO],
            "capture_sources": [s for s in sources if s.mode == SourceMode.CAPTURE_ONLY],
            "stats": dashboard_stats(session),
            "latest": latest[:10],
            "drops": drops[:5],
            "rates": Assumptions.load(session).rate_table(),
            "sweep": sweep_state(session),
        },
    )


@router.get("/sources")
def sources_page(request: Request, session: Session = Depends(get_db)):
    sources = list(session.scalars(select(Source).order_by(Source.sort_order)))
    return render(
        request,
        "pages/sources.html",
        {
            "nav": "sources",
            "worker": worker_status(session),
            "groups": [
                ("Automated", [s for s in sources if s.mode == SourceMode.AUTO]),
                ("Capture only", [s for s in sources if s.mode == SourceMode.CAPTURE_ONLY]),
                ("Planned", [s for s in sources if s.mode == SourceMode.PLANNED]),
            ],
            "runs": latest_runs(session),
            "history": list(session.scalars(select(SourceRun).order_by(SourceRun.id.desc()).limit(15))),
            "jobs": recent_jobs(session),
            "sweep": sweep_state(session),
        },
    )


@router.get("/sweep/status")
def sweep_status(request: Request, session: Session = Depends(get_db)):
    return render(request, "partials/_sweep_status.html", {"sweep": sweep_state(session)})


@router.post("/sweep", dependencies=[Depends(verify_csrf)])
def start_sweep(request: Request, session: Session = Depends(get_db)):
    state = sweep_state(session)
    if not state["running"] and not state["queued"]:
        enqueue(session, "run_sweep", {})
        session.flush()
    return render(request, "partials/_sweep_status.html", {"sweep": sweep_state(session)})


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
