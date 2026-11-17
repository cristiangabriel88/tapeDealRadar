"""Bolha.com parsing against recorded (trimmed, sanitized) pages from 2026-11-17."""

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from retroradar.models import Availability
from retroradar.sources import bolha
from retroradar.sources.http import USER_AGENT, AccessBlocked
from retroradar.sources.robots import RobotsRules

FIX = Path(__file__).parents[1] / "fixtures"
NOW = datetime(2026, 11, 17, 13, 0, tzinfo=UTC)
AD_URL = "https://www.bolha.com/kasetna-komponenta-hi-fi-komponente/fisher-cr-w81r-oglas-16627249"


def read(*parts: str) -> str:
    return FIX.joinpath(*parts).read_text(encoding="utf-8")


def test_category_page():
    page = bolha.parse_search(read("bolha", "category_kasetna_komponenta.html"), page=1)
    assert len(page.listings) == 6
    assert page.has_next  # 4 pages
    times = [r.posted_at for r in page.listings]
    assert times == sorted(times, reverse=True)  # fields.sort == "new"
    ad = page.listings[0]
    assert ad.source_listing_id == "16627249"
    assert ad.url == AD_URL
    assert (ad.title, ad.price, ad.currency) == ("FISHER CR-W81", 50, "EUR")
    assert ad.city == "Ljubljana Moste Polje"
    assert ad.condition == "rabljeno"
    assert ad.posted_at == datetime(2026, 11, 17, 12, 28, 41, tzinfo=UTC)
    assert ad.shipping_available is None
    assert ad.is_business is False
    assert ad.photos[0].startswith("https://www.bolha.com/image-xlsize/")


def test_category_page_prices_condition_and_escrow_shipping():
    by_id = {
        r.source_listing_id: r for r in bolha.parse_search(read("bolha", "category_kasetna_komponenta.html")).listings
    }
    revox = by_id["14483644"]
    assert revox.price == 1000  # "1.000 €"
    assert revox.shipping_available is True  # "Brez skrbi" (online payment + delivery)
    assert by_id["16377481"].condition == "poškodovano/pokvarjeno"


@pytest.mark.parametrize(("text", "price"), [("1.000 €", 1000), ("59,90 €", 59.9), ("50 €", 50), ("", None)])
def test_parse_price(text, price):
    assert bolha.parse_price(text) == price


def test_bolha_never_extracts_seller_identity():
    html = read("bolha", "category_kasetna_komponenta.html")
    assert '"profileName":"Seller"' in html
    for raw in bolha.parse_search(html).listings:
        assert "Seller" not in str(vars(raw))
    result = bolha.classify_ad(200, read("bolha", "ad_active.html"), AD_URL, now=NOW)
    assert "Seller" not in str(vars(result.listing))


def test_page_without_state_raises():
    with pytest.raises(ValueError):
        bolha.parse_search("<html><body>nothing</body></html>")


def test_active_ad_is_verified():
    result = bolha.classify_ad(200, read("bolha", "ad_active.html"), AD_URL, now=NOW)
    assert result.state == Availability.VERIFIED_ACTIVE
    raw = result.listing
    assert (raw.source_listing_id, raw.price, raw.currency) == ("16627249", 50, "EUR")
    assert raw.description == "RABLJEN NOVI JERMENI"
    assert raw.condition == "rabljeno"
    assert len(raw.photos) == 3 and all("/image-xlsize/" in p for p in raw.photos)
    assert raw.valid_to == datetime(2026, 11, 26, 7, 49, 27, tzinfo=UTC)


def test_expired_or_closed_ads():
    html = read("bolha", "ad_active.html")
    assert bolha.classify_ad(200, html, AD_URL, now=datetime(2026, 12, 1, tzinfo=UTC)).state == Availability.UNKNOWN
    sold = html.replace('"state":"ACTIVE"', '"state":"SOLD"')
    assert bolha.classify_ad(200, sold, AD_URL, now=NOW).state == Availability.SOLD
    unknown = html.replace('"state":"ACTIVE"', '"state":"SOMETHING_NEW"')
    assert bolha.classify_ad(200, unknown, AD_URL, now=NOW).state == Availability.UNKNOWN


def test_missing_ad_is_removed():
    result = bolha.classify_ad(404, read("bolha", "ad_not_found_404.html"), AD_URL)
    assert result.state == Availability.REMOVED


def test_200_without_ad_data_is_unknown():
    assert bolha.classify_ad(200, "<html>other</html>", AD_URL).state == Availability.UNKNOWN


def test_shieldsquare_redirect_is_a_block():
    resp = httpx.Response(302, headers={"location": "https://validate.perfdrive.com/abc/?ssk=block@bolha.com"})
    with pytest.raises(AccessBlocked):
        bolha._raise_if_challenge(AD_URL, resp)
    bolha._raise_if_challenge(AD_URL, httpx.Response(301, headers={"location": "/search/?keywords=x"}))


def test_feed_urls_are_allowed_and_search_is_not():
    rules = RobotsRules(read("robots", "bolha.txt"), USER_AGENT)
    adapter = bolha.BolhaAdapter(client=None)
    for feed in adapter.feeds():
        assert not feed.daily_only
        for page in (1, 2):
            url = adapter.page_url(feed, page).removeprefix(bolha.BASE_URL)
            assert rules.allowed(url)
    assert rules.allowed("/kasetna-komponenta-hi-fi-komponente/fisher-cr-w81r-oglas-16627249")
    assert not rules.allowed("/search/?keywords=kasetofon")
    assert not rules.allowed("/?ctl=browse_ads&categoryId=13612")
