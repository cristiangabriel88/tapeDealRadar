"""Broken page: the Deals list narrowed to broken items, with a fix-and-resell estimate on each card."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from retroradar.jobs.requests import enqueue
from retroradar.models import Listing, ModelPriceSearch
from retroradar.pipeline.repair import identify
from retroradar.pipeline.valuation import Assumptions, effective_model, user_fields
from retroradar.web.auth import require_user, verify_csrf
from retroradar.web.deps import get_db, is_htmx, render
from retroradar.web.queries import BRAND_OPTIONS, PAGE_SIZE, BrokenFilters, find_broken
from retroradar.web.routes.deals import _source_options, job_pending

router = APIRouter(dependencies=[Depends(require_user)])

ASSUMPTION_FIELDS = [
    ("repair_cost", "Repair budget per item", "RON"),
    ("shipping", "Shipping to the buyer", "RON"),
    ("fee_pct", "Selling fee", "%"),
    ("haggle_pct", "Haggle discount off asking", "%"),
    ("margin_pct", "Target margin (for max bid)", "%"),
    ("eur_ron", "EUR → RON rate (until ECB rates arrive)", ""),
]


def _number(value, low: float = 0, high: float = 1_000_000) -> float | None:
    try:
        number = float(str(value).replace(",", ".").strip())
    except ValueError:
        return None
    return number if low <= number <= high else None


@router.get("/broken")
def broken(request: Request, session: Session = Depends(get_db)):
    flt = BrokenFilters.from_query(request.query_params)
    assumptions = Assumptions.load(session)
    listings, assessments, total = find_broken(session, flt, assumptions)
    ctx = {
        "nav": "broken",
        "base_url": "/broken",
        "flt": flt,
        "listings": listings,
        "assessments": assessments,
        "total": total,
        "page_size": PAGE_SIZE,
        "sources": _source_options(session),
        "brands": BRAND_OPTIONS,
        "assumptions": assumptions,
        "assumption_fields": ASSUMPTION_FIELDS,
        "rates": assumptions.rate_table(),
    }
    if is_htmx(request):
        template = "partials/_deals_more.html" if flt.offset else "partials/_deals_results.html"
        return render(request, template, ctx)
    return render(request, "pages/broken.html", ctx)


@router.post("/broken/assumptions", dependencies=[Depends(verify_csrf)])
async def save_assumptions(request: Request, session: Session = Depends(get_db)):
    form = await request.form()
    assumptions = Assumptions.load(session)
    for f in user_fields():
        high = 100 if f.name.endswith("_pct") else 1_000_000
        if (value := _number(form.get(f.name, ""), high=high)) is not None:
            setattr(assumptions, f.name, value)
    assumptions.save(session)
    back = str(form.get("back", ""))
    return RedirectResponse(back if back.startswith("/broken") else "/broken", status_code=303)


@router.post("/listing/{listing_id}/repair", dependencies=[Depends(verify_csrf)])
async def save_repair(listing_id: int, request: Request, session: Session = Depends(get_db)):
    listing = session.get(Listing, listing_id)
    if listing is None:
        raise HTTPException(404, "Listing not found")
    form = await request.form()
    model_text = str(form.get("model", "")).strip()[:80]
    auto = identify(listing.title)
    listing.model_override = model_text if model_text and (auto is None or model_text != auto.label) else None
    repair = str(form.get("repair_cost", "")).strip()
    listing.repair_cost_override = _number(repair) if repair else None
    model = effective_model(listing)
    # A model nobody has searched yet gets looked up now instead of waiting for tomorrow's sweep.
    if (
        model is not None
        and session.get(ModelPriceSearch, model.key) is None
        and not job_pending(session, "estimate_model", listing_id)
    ):
        enqueue(session, "estimate_model", {"listing_id": listing_id})
    return RedirectResponse(f"/listing/{listing_id}", status_code=303)
