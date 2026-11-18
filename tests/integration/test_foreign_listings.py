"""Foreign listings in the web app: pickup-only ads from abroad are hidden, prices compare in RON, and foreign asking
prices are never comparables for a Romanian resale."""

from retroradar.db import session_scope
from retroradar.fx import RATES_KEY
from retroradar.models.settings import set_value
from retroradar.pipeline.ingest import upsert_listing
from retroradar.pipeline.valuation import Assumptions, markets
from retroradar.sources.base import RawListing
from retroradar.sources.registry import sync_sources


def _add(s, src, sid, title, price, currency, **kw):
    listing, _ = upsert_listing(s, src, RawListing(sid, f"https://example.test/{sid}", title, price=price,
                                                   currency=currency, **kw))  # fmt: skip
    return listing


def _seed(factory):
    with session_scope(factory) as s:
        set_value(s, RATES_KEY, {"date": "2026-11-16", "fetched_on": "2026-11-17", "rates": {"EUR": 5.0, "PLN": 1.2}})
        src = sync_sources(s)
        _add(s, src["olx"], "ro1", "Deck Akai GX-F91 doar predare personala", 700, "RON", shipping_available=False)
        _add(s, src["olx_pl"], "pl1", "Magnetofon Technics RS-B605", 400, "PLN", description="Nur Abholung")
        _add(s, src["olx_pl"], "pl2", "Magnetofon Sony TC-K 61, tylko odbiór osobisty", 300, "PLN")
        _add(s, src["olx_bg"], "bg1", "Дек Pioneer CT-S620", 90, "EUR", shipping_available=True)


def test_foreign_pickup_only_ads_are_hidden(logged_in):
    _seed(logged_in.app.state.session_factory)
    html = logged_in.get("/deals").text
    assert "Akai GX-F91" in html  # Romania: pickup is fine
    assert "CT-S620" in html  # abroad, ships
    assert "≈ 450 RON" in html  # 90 EUR at 5.0
    assert html.index("≈ 450 RON") < html.index('<span class="price-orig">90')  # lei first, original after
    assert "RS-B605" not in html  # abroad, the ad says pickup only (ad text in German is still caught)
    assert "TC-K 61" not in html  # abroad, pickup only in the title


def test_price_sort_and_filter_compare_in_ron(logged_in):
    factory = logged_in.app.state.session_factory
    _seed(factory)
    with session_scope(factory) as s:
        _add(s, sync_sources(s)["olx_pl"], "pl3", "Magnetofon Aiwa AD-F770", 500, "PLN")  # 600 RON
    html = logged_in.get("/deals?sort=price_asc").text
    order = [html.index(t) for t in ("CT-S620", "AD-F770", "Akai GX-F91")]  # 450, 600, 700 RON
    assert order == sorted(order)
    filtered = logged_in.get("/deals?min_price=500&max_price=650").text
    assert "AD-F770" in filtered and "CT-S620" not in filtered and "Akai GX-F91" not in filtered


def test_comparables_come_from_romania_only(session_factory):
    with session_scope(session_factory) as s:
        src = sync_sources(s)
        _add(s, src["olx"], "ro1", "Deck Akai GX-F91", 1500, "RON")
        _add(s, src["olx_pl"], "pl1", "Magnetofon Akai GX-F91", 3000, "PLN")
        s.flush()
        comps = markets(s, {"akai gxf91"}, Assumptions.load(s))["akai gxf91"].comps
        assert [c.price for c in comps] == [1500]


def test_ad_page_delivery_replaces_the_feed_cards_guess(session_factory):
    with session_scope(session_factory) as s:
        src = sync_sources(s)["kleinanzeigen"]
        card = RawListing(
            "k1", "https://www.kleinanzeigen.de/s-anzeige/x/k1", "Kassettendeck Sony", shipping_available=False
        )
        listing, _ = upsert_listing(s, src, card)
        assert listing.pickup_only
        upsert_listing(s, src, card)  # another card sighting changes nothing
        page = RawListing("k1", card.url, card.title, shipping_available=True)
        upsert_listing(s, src, page, method="DETAIL_PAGE")
        assert listing.shipping_available is True and not listing.pickup_only
        upsert_listing(s, src, card)  # a later card doesn't undo what the ad page said
        assert not listing.pickup_only


def test_conversion_drift_is_not_a_price_change_and_ad_page_sets_country(session_factory):
    with session_scope(session_factory) as s:
        src = sync_sources(s)["vinted"]
        url = "https://www.vinted.ro/items/1"
        listing, _ = upsert_listing(
            s, src, RawListing("1", url, "Magnetofon kasetowy Technics", price=430.0, currency="RON")
        )
        assert listing.country == "RO"  # a card that looked Romanian
        _, change = upsert_listing(s, src, RawListing("1", url, listing.title, price=432.6, currency="RON"))
        assert change is None and listing.price == 432.6 and listing.previous_price is None
        _, change = upsert_listing(s, src, RawListing("1", url, listing.title, price=390.0, currency="RON"))
        assert change == "PRICE" and listing.previous_price == 432.6
        page = RawListing("1", url, listing.title, price=390.0, currency="RON", country="PL")
        upsert_listing(s, src, page, method="DETAIL_PAGE")
        assert listing.country == "PL"
