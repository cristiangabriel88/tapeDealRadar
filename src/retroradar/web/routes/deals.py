"""Deals list, listing detail, and per-listing actions."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from retroradar.jobs.requests import enqueue
from retroradar.models import JobRequest, JobStatus, Listing, Source, SourceMode
from retroradar.pipeline.valuation import Assumptions, assess_all
from retroradar.sources.registry import adapter_classes
from retroradar.web.auth import require_user, verify_csrf
from retroradar.web.deps import get_db, is_htmx, render
from retroradar.web.queries import BRAND_OPTIONS, PAGE_SIZE, DealFilters, DisplaySettings, find_deals

router = APIRouter(dependencies=[Depends(require_user)])


def _source_options(session: Session) -> list[Source]:
    return list(session.scalars(select(Source).where(Source.mode == SourceMode.AUTO).order_by(Source.sort_order)))


@router.get("/deals")
def deals(request: Request, session: Session = Depends(get_db)):
    flt = DealFilters.from_query(request.query_params, DisplaySettings.load(session))
    listings, total = find_deals(session, flt)
    ctx = {
        "nav": "deals",
        "base_url": "/deals",
        "flt": flt,
        "listings": listings,
        "total": total,
        "page_size": PAGE_SIZE,
        "sources": _source_options(session),
        "brands": BRAND_OPTIONS,
        "rates": Assumptions.load(session).rate_table(),
    }
    if is_htmx(request):
        template = "partials/_deals_more.html" if flt.offset else "partials/_deals_results.html"
        return render(request, template, ctx)
    return render(request, "pages/deals.html", ctx)


@router.get("/listing/{listing_id}")
def listing_detail(listing_id: int, request: Request, session: Session = Depends(get_db)):
    listing = session.get(Listing, listing_id)
    if listing is None:
        raise HTTPException(404, "Listing not found")
    ctx = {
        "nav": "broken" if listing.is_broken else "deals",
        "l": listing,
        "can_recheck": listing.source.key in adapter_classes(),
        "recheck_pending": _recheck_pending(session, listing_id),
        "rates": Assumptions.load(session).rate_table(),
    }
    if listing.is_broken:
        assumptions = Assumptions.load(session)
        ctx |= {
            "a": assess_all(session, [listing], assumptions)[listing.id],
            "assumptions": assumptions,
            "estimate_pending": job_pending(session, "estimate_model", listing_id),
        }
    return render(request, "pages/listing.html", ctx)


def job_pending(session: Session, kind: str, listing_id: int) -> bool:
    jobs = session.scalars(
        select(JobRequest).where(
            JobRequest.kind == kind,
            JobRequest.status.in_([JobStatus.PENDING, JobStatus.RUNNING]),
        )
    ).all()
    return any(j.payload.get("listing_id") == listing_id for j in jobs)


def _recheck_pending(session: Session, listing_id: int) -> bool:
    return job_pending(session, "recheck_listing", listing_id)


@router.post("/listing/{listing_id}/recheck", dependencies=[Depends(verify_csrf)])
def recheck(listing_id: int, request: Request, session: Session = Depends(get_db)):
    listing = session.get(Listing, listing_id)
    if listing is None:
        raise HTTPException(404, "Listing not found")
    if listing.source.key in adapter_classes() and not _recheck_pending(session, listing_id):
        enqueue(session, "recheck_listing", {"listing_id": listing_id})
    return render(request, "partials/_recheck_button.html", {"l": listing, "queued": True, "can_recheck": True})


@router.get("/listing/{listing_id}/state")
def listing_state(listing_id: int, request: Request, session: Session = Depends(get_db)):
    """Polled by the recheck button until the worker has finished."""
    listing = session.get(Listing, listing_id)
    if listing is None:
        raise HTTPException(404, "Listing not found")
    pending = _recheck_pending(session, listing_id)
    return render(
        request,
        "partials/_recheck_button.html",
        {"l": listing, "queued": pending, "can_recheck": True, "done": not pending},
    )
