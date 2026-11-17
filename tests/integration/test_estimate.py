"""Price lookups for broken listings against a mocked OLX search (no network)."""

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import time_machine
from sqlalchemy import select

from retroradar.db import session_scope
from retroradar.jobs.estimate import run_repair_estimates
from retroradar.models import Listing, ModelPriceSearch
from retroradar.pipeline.ingest import upsert_listing
from retroradar.pipeline.valuation import Assumptions, assess_all
from retroradar.sources.base import RawListing
from retroradar.sources.http import PoliteClient
from retroradar.sources.registry import sync_sources
from retroradar.timeutil import utcnow

FIX = Path(__file__).parents[1] / "fixtures"
COLLECTED_URL = "https://www.olx.ro/d/oferta/akai-gx-f91-impecabil-ID2.html"


def olx_search_page(*ads: tuple[str, float | None, str]) -> str:
    """A minimal OLX search page: the same __PRERENDERED_STATE__ JSON string the real pages embed."""
    state = {
        "listing": {
            "listing": {
                "totalPages": 1,
                "ads": [
                    {
                        "id": n,
                        "url": url,
                        "title": title,
                        "description": "",
                        "price": {"regularPrice": {"value": price, "currencyCode": "RON"}} if price else None,
                        "createdTime": "2026-11-10T10:00:00+02:00",
                    }
                    for n, (title, price, url) in enumerate(ads, start=100)
                ],
            }
        }
    }
    return f"<script>window.__PRERENDERED_STATE__ = {json.dumps(json.dumps(state))};</script>"


SEARCH = olx_search_page(
    ("Akai GX-F91 stare perfecta", 1400, "https://www.olx.ro/d/oferta/a-ID101.html"),
    ("Deck AKAI GXF91 3 capete", 1600, "https://www.olx.ro/d/oferta/b-ID102.html"),
    ("Akai GX-F91 impecabil", 1500, COLLECTED_URL),  # already collected: not counted twice
    ("Akai GX-F91 defect", 500, "https://www.olx.ro/d/oferta/c-ID103.html"),  # broken
    ("Akai GX-F71", 900, "https://www.olx.ro/d/oferta/d-ID104.html"),  # other model
    ("Akai GX-F91 schimb", None, "https://www.olx.ro/d/oferta/e-ID105.html"),  # no price
)


class FakeOlx:
    def __init__(self):
        self.requests: list[str] = []
        self.status, self.body = 200, SEARCH

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=(FIX / "robots" / "olx.txt").read_text(encoding="utf-8"))
        return httpx.Response(self.status, text=self.body)


@pytest.fixture
def olx():
    return FakeOlx()


@pytest.fixture
def client_factory(olx):
    return lambda: PoliteClient(min_interval=0, jitter=0, transport=httpx.MockTransport(olx), sleep=lambda _s: None)


def _seed(factory) -> int:
    with session_scope(factory) as s:
        olx_src = sync_sources(s)["olx"]
        add = lambda n, url, title, price: upsert_listing(  # noqa: E731
            s, olx_src, RawListing(n, url, title, price=price, currency="RON")
        )[0]
        broken = add("1", "https://www.olx.ro/d/oferta/x-ID1.html", "Deck Akai GX-F91 defect", 650)
        add("2", COLLECTED_URL, "Akai GX-F91 impecabil", 1500)
        add("3", "https://www.olx.ro/d/oferta/lot-ID3.html", "Lot walkman Sony, defecte", 150)
        s.flush()
        return broken.id


def test_searches_each_clear_model_once_and_keeps_matching_working_units(session_factory, client_factory, olx):
    broken_id = _seed(session_factory)
    result = run_repair_estimates(session_factory, client_factory)
    assert result == {"searched": 1, "comps": 3, "failed": 0, "blocked": False}
    assert [u for u in olx.requests if "/oferte/" in u] == [
        "https://www.olx.ro/oferte/q-akai-gx-f91/?search%5Border%5D=created_at:desc"
    ]
    with session_scope(session_factory) as s:
        search = s.get(ModelPriceSearch, "akai gxf91")
        assert search.status == "OK"
        assert sorted(c["price"] for c in search.comps) == [1400, 1500, 1600]
        # The search results are reference prices, not listings.
        assert len(s.scalars(select(Listing)).all()) == 3

        listing = s.get(Listing, broken_id)
        a = Assumptions.load(s)
        assessment = assess_all(s, [listing], a)[broken_id]
        assert [c.price for c in sorted(assessment.market.comps, key=lambda c: c.price)] == [1400, 1500, 1600]
        assert assessment.estimate.median == 1500
        assert assessment.profit == pytest.approx(1500 * 0.9 - a.repair_cost - a.shipping - 650)


def test_recent_searches_are_not_repeated(session_factory, client_factory, olx):
    _seed(session_factory)
    run_repair_estimates(session_factory, client_factory)
    assert run_repair_estimates(session_factory, client_factory)["searched"] == 0
    with time_machine.travel(utcnow() + timedelta(days=8)):
        assert run_repair_estimates(session_factory, client_factory)["searched"] == 1


def test_thin_results_are_retried_daily(session_factory, client_factory, olx):
    _seed(session_factory)
    olx.body = olx_search_page(("Akai GX-F91 stare perfecta", 1400, "https://www.olx.ro/d/oferta/a-ID101.html"))
    run_repair_estimates(session_factory, client_factory)
    assert run_repair_estimates(session_factory, client_factory)["searched"] == 0
    with time_machine.travel(utcnow() + timedelta(days=1, hours=1)):
        assert run_repair_estimates(session_factory, client_factory)["searched"] == 1


def test_block_is_recorded_and_keeps_previous_prices(session_factory, client_factory, olx):
    _seed(session_factory)
    run_repair_estimates(session_factory, client_factory)
    olx.status = 403
    olx.body = "<html><title>Just a moment...</title><script src='/cdn-cgi/challenge-platform/x'></script></html>"
    result = run_repair_estimates(session_factory, client_factory, force=True)
    assert result["blocked"] is True
    with session_scope(session_factory) as s:
        search = s.get(ModelPriceSearch, "akai gxf91")
        assert search.status == "BLOCKED" and search.error
        assert len(search.comps) == 3


def test_prices_accumulate_across_searches_for_half_a_year(session_factory, client_factory, olx):
    _seed(session_factory)
    run_repair_estimates(session_factory, client_factory)  # 3 prices
    olx.body = olx_search_page(("Akai GX-F91 revizuit", 1700, "https://www.olx.ro/d/oferta/f-ID106.html"))
    run_repair_estimates(session_factory, client_factory, force=True)
    with session_scope(session_factory) as s:
        assert sorted(c["price"] for c in s.get(ModelPriceSearch, "akai gxf91").comps) == [1400, 1500, 1600, 1700]
    with time_machine.travel(utcnow() + timedelta(days=181)):
        olx.body = olx_search_page(("Akai GX-F91", 1300, "https://www.olx.ro/d/oferta/g-ID107.html"))
        run_repair_estimates(session_factory, client_factory, force=True)
    with session_scope(session_factory) as s:
        assert [c["price"] for c in s.get(ModelPriceSearch, "akai gxf91").comps] == [1300]
