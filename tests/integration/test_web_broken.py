import re

from sqlalchemy import select

from retroradar.db import session_scope
from retroradar.models import JobRequest, Listing, ModelPriceSearch
from retroradar.pipeline.ingest import upsert_listing
from retroradar.pipeline.valuation import Assumptions
from retroradar.sources.base import RawListing
from retroradar.sources.registry import sync_sources
from retroradar.timeutil import utcnow
from tests.conftest import csrf_from


def _seed(app_client) -> dict[str, int]:
    """Two broken decks with prices for working units, one with an unclear model, one working deck."""
    factory = app_client.app.state.session_factory
    with session_scope(factory) as s:
        olx = sync_sources(s)["olx"]

        def add(n, title, price, description=None):
            url = f"https://www.olx.ro/d/oferta/x-ID{n}.html"
            raw = RawListing(str(n), url, title, description=description, price=price, currency="RON")
            listing, _ = upsert_listing(s, olx, raw)
            s.flush()
            return listing.id

        ids = {
            "akai": add(1, "Deck Akai GX-F91 defect", 650, "curea rupta, nu trage banda"),
            "sony": add(2, "SONY Walkman Professional WM-D6C DEFECT", 2200),
            "unclear": add(3, "Deck sony made in japan defect", 400),
            "working": add(4, "Akai GX-F91 impecabil", 1500),
        }
        s.add_all(
            [
                ModelPriceSearch(
                    model_key="akai gxf91", query="akai gx-f91", searched_at=utcnow(), status="OK",
                    comps=[{"title": "Akai GX-F91", "price": p, "currency": "RON", "url": f"https://olx.ro/a{p}"}
                           for p in (1400, 1600)],
                ),
                ModelPriceSearch(
                    model_key="sony wmd6c", query="sony wm-d6c", searched_at=utcnow(), status="OK",
                    comps=[{"title": "Sony WM-D6C", "price": p, "currency": "RON", "url": f"https://olx.ro/s{p}"}
                           for p in (2000, 2100, 2200)],
                ),
            ]
        )  # fmt: skip
    return ids


def _titles(html: str) -> list[str]:
    return re.findall(r'<h3 class="card-title"><a href="/listing/\d+">([^<]+)</a>', html)


def test_broken_tab_lists_only_broken_items_with_estimates(logged_in):
    _seed(logged_in)
    html = logged_in.get("/broken").text
    # Default sort: highest estimated profit first; no estimate last.
    assert _titles(html) == ["Deck Akai GX-F91 defect", "SONY Walkman Professional WM-D6C DEFECT",
                             "Deck sony made in japan defect"]  # fmt: skip
    # Akai: median 1500 → 1350 after haggle − 100 repair − 25 shipping − 650 = +575; max bid 1225 − 337.5 = 887.5
    assert "+575 RON" in html and "888 RON" in html
    assert "Easy · belts" in html
    assert "Model unclear" in html
    assert 'class="rail-link is-active"' in html and 'href="/broken"' in html
    # Deals is unchanged: working and broken listings alike, no estimates.
    deals = logged_in.get("/deals").text
    assert "Akai GX-F91 impecabil" in deals and "Deck Akai GX-F91 defect" in deals
    assert "Fix &amp; resell" not in deals


def test_profit_and_difficulty_filters(logged_in):
    _seed(logged_in)
    assert _titles(logged_in.get("/broken?min_profit=0").text) == ["Deck Akai GX-F91 defect"]
    assert _titles(logged_in.get("/broken?difficulty=easy").text) == ["Deck Akai GX-F91 defect"]
    assert _titles(logged_in.get("/broken?model=priced").text) == [
        "Deck Akai GX-F91 defect",
        "SONY Walkman Professional WM-D6C DEFECT",
    ]
    assert _titles(logged_in.get("/broken?sort=price_asc").text)[0] == "Deck sony made in japan defect"


def test_htmx_filter_and_more_button_stay_on_the_broken_tab(logged_in):
    _seed(logged_in)
    resp = logged_in.get("/broken?q=akai", headers={"HX-Request": "true"})
    assert resp.text.lstrip().startswith('<section id="results"')
    assert _titles(resp.text) == ["Deck Akai GX-F91 defect"]
    page = logged_in.get("/broken").text
    assert 'action="/broken"' in page and 'hx-get="/broken"' in page
    assert 'action="/deals"' in logged_in.get("/deals").text


def test_assumptions_need_csrf_and_change_the_numbers(logged_in):
    _seed(logged_in)
    assert logged_in.post("/broken/assumptions", data={"repair_cost": "0"}).status_code == 403
    token = csrf_from(logged_in.get("/broken").text)
    resp = logged_in.post(
        "/broken/assumptions",
        data={"csrf_token": token, "repair_cost": "0", "haggle_pct": "500", "back": "/broken?q=akai"},
        follow_redirects=False,
    )
    assert resp.status_code == 303 and resp.headers["location"] == "/broken?q=akai"
    with session_scope(logged_in.app.state.session_factory) as s:
        a = Assumptions.load(s)
        assert a.repair_cost == 0 and a.haggle_pct == 10  # out-of-range value ignored
    assert "+675 RON" in logged_in.get("/broken").text


def test_detail_page_shows_comparables_and_saves_overrides(logged_in):
    ids = _seed(logged_in)
    html = logged_in.get(f"/listing/{ids['akai']}").text
    assert "Repair estimate" in html and "← Broken" in html
    for url in ("https://olx.ro/a1400", "https://olx.ro/a1600", "https://www.olx.ro/d/oferta/x-ID4.html"):
        assert f'href="{url}"' in html
    assert "Repair estimate" not in logged_in.get(f"/listing/{ids['working']}").text

    token = csrf_from(html)
    logged_in.post(f"/listing/{ids['akai']}/repair", data={"csrf_token": token, "model": "Akai GX-F91",
                                                           "repair_cost": "300"})  # fmt: skip
    logged_in.post(f"/listing/{ids['unclear']}/repair", data={"csrf_token": token, "model": "Sony TC-K777ES"})
    with session_scope(logged_in.app.state.session_factory) as s:
        akai = s.get(Listing, ids["akai"])
        assert akai.model_override is None  # same as the title: nothing to override
        assert akai.repair_cost_override == 300
        assert s.get(Listing, ids["unclear"]).model_override == "Sony TC-K777ES"
        # A model never searched is looked up right away, once.
        jobs = s.scalars(select(JobRequest)).all()
        assert [(j.kind, j.payload) for j in jobs] == [("estimate_model", {"listing_id": ids["unclear"]})]
    assert "+375 RON" in logged_in.get(f"/listing/{ids['akai']}").text
    assert "Looking up working-unit prices for Sony TC-K777" in logged_in.get(f"/listing/{ids['unclear']}").text
