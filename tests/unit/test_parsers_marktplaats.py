"""Marktplaats.nl / 2dehands.be parsing against recorded (trimmed, sanitized) pages from 2026-11-17."""

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from retroradar.models import Availability
from retroradar.sources import marktplaats as mp
from retroradar.sources.http import AccessBlocked, PoliteClient, RobotsDisallowed

FIX = Path(__file__).parents[1] / "fixtures"
NOW = datetime(2026, 11, 17, 13, 0, tzinfo=UTC)  # when the pages were recorded
MP = "https://www.marktplaats.nl"
TWH = "https://www.2dehands.be"


def read(*parts: str) -> str:
    return FIX.joinpath(*parts).read_text(encoding="utf-8")


def mp_page():
    return mp.parse_search(read("marktplaats", "category_cassettedecks.html"), 1, MP, now=NOW)


def by_id(page, item_id):
    return next(r for r in page.listings if r.source_listing_id == item_id)


# -- search pages -------------------------------------------------------------------------------------------------


def test_marktplaats_category_page():
    page = mp_page()
    # 10 listings + 2 topBlock items, one of which also appears in the listings (deduplicated).
    assert len(page.listings) == 11
    assert len({r.source_listing_id for r in page.listings}) == 11
    assert page.has_next
    ad = by_id(page, "m2466887934")
    assert ad.url == f"{MP}/v/audio-tv-en-foto/cassettedecks/m2466887934-akai-gxc-709d-cassette-deck"
    assert ad.title == "Akai GXC-709D Cassette deck"
    assert (ad.price, ad.currency, ad.negotiable) == (None, None, True)  # "Bieden"
    assert (ad.city, ad.country) == ("Zeeland", "NL")
    assert ad.lat and ad.lon
    assert ad.shipping_available is True  # "Ophalen of Verzenden"
    assert not ad.is_promoted
    assert ad.posted_at == datetime(2026, 11, 16, 23, 0, tzinfo=UTC)  # "Vandaag", Amsterdam midnight
    assert ad.description and not ad.description_complete
    assert 1 <= len(ad.photos) <= 8 and ad.photos[0].startswith("https://images.marktplaats.com/")


def test_marktplaats_prices_delivery_and_promotion():
    page = mp_page()
    fixed = by_id(page, "m2466877060")
    assert (fixed.price, fixed.currency, fixed.negotiable) == (100.0, "EUR", False)
    pickup = by_id(page, "m2466869942")  # "opknapper", Ophalen only, bidding from €125
    assert (pickup.price, pickup.negotiable, pickup.shipping_available) == (125.0, True, False)
    free = by_id(page, "m2466778737")
    assert (free.price, free.currency) == (0.0, "EUR")
    assert by_id(page, "m2466863395").shipping_available is None  # no delivery attribute
    assert by_id(page, "a1407662908").shipping_available is True  # "Verzenden"
    assert by_id(page, "m2466744454").posted_at == datetime(2026, 11, 15, 23, 0, tzinfo=UTC)  # "Gisteren"
    # Paid: Dagtopper, Topadvertentie (top block) and Admarkt items; their dates are bump dates.
    dagtopper = by_id(page, "m2466111879")
    assert dagtopper.is_promoted and dagtopper.posted_at is None
    top = by_id(page, "a1530785235")
    assert top.is_promoted and top.is_business
    admarkt = by_id(page, "a1507447522")
    assert admarkt.is_promoted and admarkt.price is None  # "Zie omschrijving"
    organic = [r for r in page.listings if not r.is_promoted]
    assert len(organic) == 6


def test_2dehands_search_page():
    page = mp.parse_search(read("2dehands", "search_cassettedeck.html"), 1, TWH, now=NOW)
    assert len(page.listings) == 6
    assert page.has_next
    ad = by_id(page, "m2433396277")
    assert ad.url.startswith(f"{TWH}/v/audio-tv-en-foto/cassettedecks/m2433396277-")
    assert (ad.price, ad.currency, ad.country) == (60.0, "EUR", "BE")
    assert ad.shipping_available is False  # "Ophalen"
    assert ad.posted_at == datetime(2026, 8, 20, 22, 0, tzinfo=UTC)  # "21 aug 26", CEST midnight
    catawiki = by_id(page, "a168894563")  # Admarkt lot without a location
    assert catawiki.is_promoted and catawiki.is_business
    assert (catawiki.city, catawiki.country, catawiki.lat) == (None, None, None)
    assert catawiki.photos[0].startswith("https://admarkt-cdn.2dehands.com/")


def test_last_page_has_no_next():
    assert not mp.parse_search(read("marktplaats", "category_cassettedecks.html"), 48, MP).has_next


def test_layout_change_is_an_error_not_an_empty_page():
    with pytest.raises(ValueError):
        mp.parse_search("<html><body>Er ging iets mis</body></html>", 1, MP)


def test_never_extracts_seller_identity():
    html = read("marktplaats", "category_cassettedecks.html")
    assert '"sellerName": "Seller"' in html
    for raw in mp.parse_search(html, 1, MP).listings:
        assert "Seller" not in str(vars(raw))
    ad = mp.classify_ad(200, read("2dehands", "ad_active.html"), f"{TWH}/v/x/y/m2466033489-technics").listing
    assert "Seller" not in str(vars(ad)) and "/u/" not in str(vars(ad))


def test_parse_helpers():
    assert mp.parse_price({"priceType": "NOTK", "priceCents": 0}) == (None, True)
    assert mp.parse_price({"priceType": "MIN_BID", "priceCents": 0}) == (None, True)
    assert mp.parse_price({"priceType": "EXCHANGE", "priceCents": 0}) == (None, None)
    assert mp.parse_delivery("Ophalen") is False
    assert mp.parse_delivery("Ophalen of Verzenden") is True
    assert mp.parse_delivery("Verzenden") is True
    assert mp.parse_delivery(None) is None
    assert mp.parse_date("Eergisteren", NOW) == datetime(2026, 11, 14, 23, 0, tzinfo=UTC)
    assert mp.parse_date("3 mrt 25", NOW) == datetime(2025, 3, 2, 23, 0, tzinfo=UTC)
    assert mp.parse_date("ooit", NOW) is None


# -- ad pages -----------------------------------------------------------------------------------------------------


def test_marktplaats_active_ad_is_verified():
    url = f"{MP}/v/audio-tv-en-foto/cassettedecks/m2466869942-opknapper-s"
    result = mp.classify_ad(200, read("marktplaats", "ad_active.html"), url)
    assert result.state == Availability.VERIFIED_ACTIVE
    assert "InStock" in result.evidence
    raw = result.listing
    assert raw.source_listing_id == "m2466869942" and raw.url == url
    assert (raw.price, raw.currency, raw.negotiable) == (125.0, "EUR", True)
    assert (raw.city, raw.country) == ("Eindhoven", "NL")
    assert raw.shipping_available is False  # deliveryType "Ophalen", despite the generic shipping options block
    assert raw.posted_at == datetime(2026, 11, 17, 11, 40, 32, tzinfo=UTC)
    assert raw.description.startswith("een nett uitziende marantz dubbelcasettedeck")
    assert raw.description_complete
    assert raw.is_business is False
    assert raw.photos and all("$_85." in p for p in raw.photos)


def test_2dehands_active_ad_is_verified():
    url = f"{TWH}/v/audio-tv-en-foto/cassettedecks/m2466033489-technics-deck-vintage-tape"
    result = mp.classify_ad(200, read("2dehands", "ad_active.html"), url)
    assert result.state == Availability.VERIFIED_ACTIVE
    raw = result.listing
    assert (raw.city, raw.country, raw.price) == ("Maurage", "BE", 1.0)
    assert raw.shipping_available is False
    assert raw.description == "zie foto's\nDoe een bod\nGoed voor jou"


def test_reserved_or_unclear_ad_is_not_active():
    url = f"{MP}/v/audio-tv-en-foto/cassettedecks/m2466869942-opknapper-s"
    html = read("marktplaats", "ad_active.html")
    reserved = mp.classify_ad(200, html.replace('"isReserved": false', '"isReserved": true'), url)
    assert reserved.state == Availability.UNKNOWN and "reserved" in reserved.evidence
    no_offer = mp.classify_ad(200, html.replace("schema.org/InStock", "schema.org/Whatever"), url)
    assert no_offer.state == Availability.UNKNOWN
    sold = mp.classify_ad(200, html.replace("schema.org/InStock", "schema.org/SoldOut"), url)
    assert sold.state == Availability.SOLD
    other_ad = mp.classify_ad(200, html, f"{MP}/v/audio-tv-en-foto/cassettedecks/m1234567890-iets")
    assert other_ad.state == Availability.UNKNOWN
    assert mp.classify_ad(200, "<html>onderhoud</html>", url).state == Availability.UNKNOWN
    assert mp.classify_ad(301, "", url, f"{MP}/l/audio-tv-en-foto/").state == Availability.UNKNOWN


def test_gone_ad_is_removed():
    # Recorded: a removed ad answers 410 with the body "Gone" on both sites.
    result = mp.classify_ad(410, "Gone", f"{MP}/v/audio-tv-en-foto/cassettedecks/m2300000000-cassettedeck")
    assert result.state == Availability.REMOVED


# -- adapters -----------------------------------------------------------------------------------------------------


def test_feeds_and_urls():
    for cls, base in ((mp.MarktplaatsAdapter, MP), (mp.TweedehandsAdapter, TWH)):
        adapter = cls(client=None)
        assert adapter.base_url == base
        feeds = adapter.feeds()
        keys = [f.key for f in feeds]
        assert len(keys) == len(set(keys))
        categories = [f for f in feeds if not f.daily_only]
        queries = [f for f in feeds if f.daily_only]
        assert len(categories) == 2 and all(f.max_pages == 1 for f in queries)
        assert len(feeds) <= 30
        cat = categories[0]
        assert adapter.page_url(cat, 1) == f"{base}/l/audio-tv-en-foto/cassettedecks/"
        assert adapter.page_url(cat, 3) == f"{base}/l/audio-tv-en-foto/cassettedecks/p/3/"
        q = next(f for f in queries if f.key.endswith("sony-tc-k"))
        assert adapter.page_url(q, 1) == f"{base}/q/sony+tc-k/"
    assert mp.MarktplaatsAdapter.country == "NL" and mp.TweedehandsAdapter.country == "BE"
    assert mp.TweedehandsAdapter.key == "2dehands"


def _client(handler) -> PoliteClient:
    return PoliteClient(transport=httpx.MockTransport(handler), sleep=lambda _s: None)


@pytest.mark.parametrize("cls", [mp.MarktplaatsAdapter, mp.TweedehandsAdapter])
def test_feed_urls_are_allowed_by_recorded_robots(cls):
    robots = read("robots", f"{cls.key}.txt")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots)
        return httpx.Response(200, text=read("marktplaats", "category_cassettedecks.html"))

    adapter = cls(_client(handler))
    for feed in adapter.feeds():
        assert adapter.client.allowed(adapter.page_url(feed, 1)), feed.path
        assert adapter.client.allowed(adapter.page_url(feed, 2)), feed.path
    assert adapter.client.allowed(f"{cls.base_url}/v/audio-tv-en-foto/cassettedecks/m2466869942-opknapper-s")
    for blocked in ("/lrp/api/search?query=cassettedeck", "/search?q=cassettedeck"):
        with pytest.raises(RobotsDisallowed):
            adapter.client.get(cls.base_url + blocked)
    assert len(adapter.fetch_page(adapter.feeds()[0], 1).listings) == 11


def test_waf_challenge_is_a_block_not_a_missing_ad():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /mymp/\n")
        return httpx.Response(202, text='<html><script src="https://x.edge.sdk.awswaf.com/challenge.js"></script>')

    adapter = mp.TweedehandsAdapter(_client(handler))
    with pytest.raises(AccessBlocked):
        adapter.check(f"{TWH}/v/audio-tv-en-foto/cassettedecks/m2466033489-technics-deck-vintage-tape")
    with pytest.raises(AccessBlocked):
        adapter.fetch_page(adapter.feeds()[0], 1)
