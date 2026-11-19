"""Settings page: costs & fees, the daily sweep, which marketplaces are swept, Deals display defaults and appearance.

Each section is its own form. A good save redirects back with "Saved"; a bad one re-renders the page with the
problem shown on that section and nothing stored.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from retroradar.jobs.sweep import SweepSettings
from retroradar.jobs.worker import parse_hm, sweep_trigger
from retroradar.models import Source, SourceMode
from retroradar.pipeline.valuation import Assumptions, user_fields
from retroradar.timeutil import LOCAL_TZ, utcnow
from retroradar.web.appearance import ACCENT_PRESETS, COLOR_FIELDS, FONTS, HEX, THEMES, Appearance, css_var
from retroradar.web.auth import require_user, verify_csrf
from retroradar.web.deps import get_db, render
from retroradar.web.format import parse_number
from retroradar.web.queries import DEAL_SORT_LABELS, DisplaySettings
from retroradar.web.routes.pages import latest_runs

router = APIRouter(dependencies=[Depends(require_user)])

ASSUMPTION_FIELDS = [
    ("repair_cost", "Repair budget per item", "RON"),
    ("shipping", "Shipping to the buyer", "RON"),
    ("fee_pct", "Selling fee", "%"),
    ("haggle_pct", "Haggle discount off asking", "%"),
    ("margin_pct", "Target margin (for max bid)", "%"),
    ("eur_ron", "EUR → RON rate (until ECB rates arrive)", ""),
]
REGIONS = [("", "All"), ("RO", "Romania"), ("EU", "Europe")]
AVAILABILITY = [("live", "Live"), ("verified", "Verified only"), ("all", "All"), ("gone", "Gone")]
SECTIONS = ("costs", "sweep", "sources", "display", "appearance")


def _page(
    request: Request,
    session: Session,
    errors: dict[str, str] | None = None,
    status: int = 200,
    appearance: Appearance | None = None,
):
    sweep = SweepSettings.load(session)
    next_run = sweep_trigger(sweep).get_next_fire_time(None, utcnow().astimezone(LOCAL_TZ)) if sweep.enabled else None
    sources = list(session.scalars(select(Source).order_by(Source.sort_order)))
    saved = request.query_params.get("saved")
    return render(
        request,
        "pages/settings.html",
        {
            "nav": "settings",
            "saved": saved if saved in SECTIONS else None,
            "errors": errors or {},
            "assumptions": Assumptions.load(session),
            "assumption_fields": ASSUMPTION_FIELDS,
            "sweep": sweep,
            "next_run": next_run,
            "automated": [s for s in sources if s.mode == SourceMode.AUTO],
            "manual": [s for s in sources if s.mode != SourceMode.AUTO],
            "runs": latest_runs(session),
            "display": DisplaySettings.load(session),
            "regions": REGIONS,
            "availability": AVAILABILITY,
            "sorts": DEAL_SORT_LABELS,
            # A rejected appearance form re-renders with what was typed, so nothing has to be picked again.
            "appearance": appearance or Appearance.load(session),
            "fonts": FONTS,
            "themes": THEMES,
            "color_fields": COLOR_FIELDS,
            "css_var": css_var,
            "accent_presets": ACCENT_PRESETS,
        },
        status_code=status,
    )


def _saved(section: str) -> RedirectResponse:
    return RedirectResponse(f"/settings?saved={section}#{section}", status_code=303)


@router.get("/settings")
def settings_page(request: Request, session: Session = Depends(get_db)):
    return _page(request, session)


@router.post("/settings/costs", dependencies=[Depends(verify_csrf)])
async def save_costs(request: Request, session: Session = Depends(get_db)):
    form = await request.form()
    assumptions = Assumptions.load(session)
    for f in user_fields():
        high = 100 if f.name.endswith("_pct") else 1_000_000
        if (value := parse_number(form.get(f.name, ""), high=high)) is not None:
            setattr(assumptions, f.name, value)
    assumptions.save(session)
    return _saved("costs")


@router.post("/settings/sweep", dependencies=[Depends(verify_csrf)])
async def save_sweep(request: Request, session: Session = Depends(get_db)):
    form = await request.form()
    start, until = parse_hm(form.get("time", "")), parse_hm(form.get("catchup_until", ""))
    verify_cap, parallel = (
        parse_number(form.get("verify_cap", ""), high=100),
        parse_number(form.get("parallel", ""), 1, 8),
    )
    problem = None
    if start is None or until is None:
        problem = "Times must look like 07:00."
    elif until <= start:
        problem = "The catch-up limit must be later than the sweep time."
    elif verify_cap is None or not verify_cap.is_integer():
        problem = "Ad pages checked per source must be a whole number from 0 to 100."
    elif parallel is None or not parallel.is_integer():
        problem = "Sites swept at once must be a whole number from 1 to 8."
    if problem:
        return _page(request, session, errors={"sweep": problem}, status=400)
    SweepSettings(
        enabled=form.get("enabled") == "1",
        time=start.strftime("%H:%M"),
        catchup_until=until.strftime("%H:%M"),
        verify_cap=int(verify_cap),
        parallel=int(parallel),
    ).save(session)
    return _saved("sweep")


@router.post("/settings/sources", dependencies=[Depends(verify_csrf)])
async def save_sources(request: Request, session: Session = Depends(get_db)):
    form = await request.form()
    on = set(form.getlist("enabled"))
    for src in session.scalars(select(Source).where(Source.mode == SourceMode.AUTO)):
        src.enabled = src.key in on
    return _saved("sources")


@router.post("/settings/display", dependencies=[Depends(verify_csrf)])
async def save_display(request: Request, session: Session = Depends(get_db)):
    form = await request.form()
    region, avail, sort = form.get("region", ""), form.get("avail", ""), form.get("sort", "")
    display = DisplaySettings(
        region=region if region in dict(REGIONS) else DisplaySettings.region,
        avail=avail if avail in dict(AVAILABILITY) else DisplaySettings.avail,
        sort=sort if sort in DEAL_SORT_LABELS else DisplaySettings.sort,
        relevant="1" if form.get("relevant") == "1" else "",
        show_quirks=form.get("show_quirks") == "1",
    )
    display.save(session)
    request.app.state.show_quirks = display.show_quirks
    return _saved("display")


@router.post("/settings/appearance", dependencies=[Depends(verify_csrf)])
async def save_appearance(request: Request, session: Session = Depends(get_db)):
    form = await request.form()
    appearance = Appearance()
    if form.get("reset") != "1":
        font = form.get("font", "")
        appearance.font = font if font in FONTS else appearance.font
        bad = []
        for theme in THEMES:
            palette = appearance.palette(theme)
            for name in COLOR_FIELDS:
                value = str(form.get(f"{theme}_{name}", "")).strip().lower()
                if HEX.match(value):
                    palette[name] = value
                else:
                    bad.append(f"{COLOR_FIELDS[name][0]} ({theme})")
        if bad:
            problem = f"Colours look like #ffab38; check {', '.join(bad)}."
            return _page(request, session, errors={"appearance": problem}, status=400, appearance=appearance)
    appearance.save(session)
    request.app.state.appearance_css = appearance.stylesheet()
    return _saved("appearance")
