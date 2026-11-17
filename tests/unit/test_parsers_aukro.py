"""Aukro.cz parsing against recorded (trimmed, sanitized) pages from 2026-11-17."""

from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

from retroradar.models import Availability
from retroradar.sources import aukro
from retroradar.sources.http import USER_AGENT
from retroradar.sources.robots import RobotsRules

FIX = Path(__file__).parents[1] / "fixtures"
NOW = datetime(2026, 11, 17, 13, 0, tzinfo=UTC)


def read(*parts: str) -> str:
    return FIX.joinpath(*parts).read_text(encoding="utf-8")


def test_category_page_newest_first():
    page = aukro.parse_search(read("aukro", "category_newest.html"), page=1)
    assert len(page.listings) == 5
    assert page.has_next
    times = [r.posted_at for r in page.listings]
    assert times == sorted(times, reverse=True)
    ad = page.listings[0]
    assert ad.source_listing_id == "7141842188"
    assert ad.url == "https://aukro.cz/jvc-v88-7141842188"
    assert (ad.price, ad.currency, ad.country) == (999, "CZK", "CZ")
    assert ad.condition == "Poškozeno"
    assert ad.category == "Kazetové magnetofony"
    assert ad.posted_at == datetime(2026, 11, 17, 11, 14, 0, 638000, tzinfo=UTC)
    assert ad.valid_to is not None
    assert ad.photos == ["https://cdn.aukro.cz/images/sk1794913469347/730x548/jvc-v88-309231991.jpeg"]


def test_search_page_auction_buy_now_and_shipping():
    page = aukro.parse_search(read("aukro", "search_kazetovy_magnetofon.html"))
    by_id = {r.source_listing_id: r for r in page.listings}
    auction = by_id["7141578497"]  # SK seller, for parts, current bid 624
    assert (auction.price, auction.country, auction.condition) == (624, "SK", "Nefunkční / na díly")
    assert auction.shipping_available is True  # price with shipping 723 > 624
    assert by_id["7139998684"].country == "HU"
    assert by_id["7141424851"].price == 45  # buy-now price
    # Same price with and without shipping, no free shipping: possibly pickup only, settled on the ad page.
    assert by_id["7131122347"].shipping_available is None
    assert by_id["7139686591"].shipping_available is True  # freeShipping


def test_aukro_never_extracts_seller_identity():
    for name in ("category_newest.html", "search_kazetovy_magnetofon.html"):
        html = read("aukro", name)
        assert '"sellerLogin":"Seller"' in html
        for raw in aukro.parse_search(html).listings:
            assert "Seller" not in str(vars(raw))
    result = aukro.classify_ad(200, read("aukro", "ad_auction.html"), "https://aukro.cz/x-7141578497", now=NOW)
    assert "Seller" not in str(vars(result.listing))


def test_search_page_without_state_raises():
    with pytest.raises(ValueError):
        aukro.parse_search("<html><body>no state</body></html>")


def test_active_auction_is_verified():
    url = "https://aukro.cz/kazetovy-magnetofon-tesla-m710a-7141578497"
    result = aukro.classify_ad(200, read("aukro", "ad_auction.html"), url, now=NOW)
    assert result.state == Availability.VERIFIED_ACTIVE
    raw = result.listing
    assert (raw.source_listing_id, raw.price, raw.currency) == ("7141578497", 624, "CZK")
    assert raw.description.startswith("Zapíná se")
    assert raw.shipping_available is True
    assert raw.city == "Borinka"
    assert 1 <= len(raw.photos) <= 8


def test_pickup_only_offer():
    url = "https://aukro.cz/hi-fi-kazetovy-magnetofon-jvc-kd-s201-7131122347"
    result = aukro.classify_ad(200, read("aukro", "ad_pickup_only.html"), url, now=NOW)
    assert result.state == Availability.VERIFIED_ACTIVE
    assert result.listing.shipping_available is False  # only "Osobní převzetí"


def test_buy_now_offer_price():
    url = "https://aukro.cz/kazetovy-magnetofon-sony-7141424851"
    result = aukro.classify_ad(200, read("aukro", "ad_buy_now.html"), url, now=NOW)
    assert result.state == Availability.VERIFIED_ACTIVE
    assert (result.listing.price, result.listing.shipping_available) == (45, True)


def test_ended_offers():
    html = read("aukro", "ad_auction.html")
    later = datetime(2026, 12, 1, tzinfo=UTC)
    assert aukro.classify_ad(200, html, "u", now=later).state == Availability.EXPIRED
    sold = html.replace('"soldQuantity":0', '"soldQuantity":1').replace('"state":"ACTIVE"', '"state":"ENDED"')
    assert aukro.classify_ad(200, sold, "u", now=NOW).state == Availability.SOLD


def test_removed_offer_redirects_to_404():
    assert aukro.classify_ad(301, "", "https://aukro.cz/x-1000000001", "/404").state == Availability.REMOVED
    assert aukro.classify_ad(301, "", "u", "/somewhere-else").state == Availability.UNKNOWN


def test_200_without_offer_data_is_unknown():
    assert aukro.classify_ad(200, "<html>maintenance</html>", "u").state == Availability.UNKNOWN


def test_feed_urls_are_allowed():
    rules = RobotsRules(read("robots", "aukro.txt"), USER_AGENT)
    adapter = aukro.AukroAdapter(client=None)
    feeds = adapter.feeds()
    daily = [f for f in feeds if f.daily_only]
    assert all(f.max_pages == 1 for f in daily)
    assert len(daily) + 3 <= 20  # requests per daily sweep (category reads up to 3 pages)
    for feed in feeds:
        url = adapter.page_url(feed, 2)
        assert "sort=startingTime:DESC" in url
        parts = urlsplit(url)
        assert rules.allowed(f"{parts.path}?{parts.query}")
    assert rules.allowed("/kazetovy-magnetofon-tesla-m710a-7141578497")


class _FakeClient:
    def __init__(self, responses: dict[str, httpx.Response]):
        self.responses, self.urls = responses, []

    def get(self, url: str) -> httpx.Response:
        self.urls.append(url)
        return self.responses[url]


def test_popular_keyword_follows_landing_page_redirect():
    rules = RobotsRules(read("robots", "aukro.txt"), USER_AGENT)
    search = "https://aukro.cz/vysledky-vyhledavani?text=walkman&sort=startingTime:DESC"
    landing = "https://aukro.cz/lp/walkman?sort=startingTime:DESC"
    client = _FakeClient(
        {
            search: httpx.Response(301, headers={"location": "/lp/walkman"}),
            landing: httpx.Response(200, text=read("aukro", "category_newest.html")),
        }
    )
    adapter = aukro.AukroAdapter(client)
    feed = next(f for f in adapter.feeds() if f.key == "aukro-q-walkman")
    page = adapter.fetch_page(feed, 1)
    assert client.urls == [search, landing]
    assert len(page.listings) == 5
    assert rules.allowed("/lp/walkman?sort=startingTime:DESC&page=2")


def test_other_redirects_are_errors():
    url = "https://aukro.cz/vysledky-vyhledavani?text=nakamichi&sort=startingTime:DESC"
    client = _FakeClient({url: httpx.Response(301, headers={"location": "https://elsewhere.example/"})})
    adapter = aukro.AukroAdapter(client)
    feed = next(f for f in adapter.feeds() if f.key == "aukro-q-nakamichi")
    with pytest.raises(ValueError):
        adapter.fetch_page(feed, 1)
