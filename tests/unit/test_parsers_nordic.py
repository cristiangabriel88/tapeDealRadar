"""DBA.dk / Tori.fi parsing against recorded (trimmed, sanitized) pages from 2026-11-17."""

import base64
import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from retroradar.models import Availability
from retroradar.sources import nordic
from retroradar.sources.http import USER_AGENT
from retroradar.sources.robots import RobotsRules

FIX = Path(__file__).parents[1] / "fixtures"
DBA = "https://www.dba.dk"
TORI = "https://www.tori.fi"


def read(*parts: str) -> str:
    return FIX.joinpath(*parts).read_text(encoding="utf-8")


# -- search pages -------------------------------------------------------------------------------------------------


def test_dba_search_page():
    page = nordic.parse_search(read("dba", "search_kassettedeck.html"), page=1, base_url=DBA)
    assert len(page.listings) == 6
    assert not page.has_next  # paging {current: 1, last: 1}
    ad = next(r for r in page.listings if r.source_listing_id == "24036908")
    assert ad.url == "https://www.dba.dk/recommerce/forsale/item/24036908"
    assert ad.title == "Mitsubishi DT-4550S Kassettedeck - defekt"
    assert (ad.price, ad.currency, ad.city) == (390, "DKK", "Esbjerg")
    assert ad.shipping_available is True  # "shipping_exists" flag (Fiks færdig)
    assert ad.is_business is False
    assert ad.posted_at == datetime(2026, 8, 18, 8, 14, 9, tzinfo=UTC)
    assert ad.lat and ad.lon
    assert len(ad.photos) == 6
    assert ad.country is None  # the source's own country
    assert ad.description is None and ad.description_complete is False


def test_dba_search_shipping_not_stated_is_none():
    page = nordic.parse_search(read("dba", "search_kassettedeck.html"), base_url=DBA)
    no_flag = next(r for r in page.listings if r.source_listing_id == "24089141")
    assert no_flag.shipping_available is None
    retailer = next(r for r in page.listings if r.source_listing_id == "26718961")
    assert retailer.is_business is True


def test_tori_search_page_has_next_and_city():
    page = nordic.parse_search(read("tori", "search_kasettidekki.html"), page=1, base_url=TORI)
    assert len(page.listings) == 6
    assert page.has_next  # paging {current: 1, last: 6}
    ad = next(r for r in page.listings if r.source_listing_id == "50034528")
    assert (ad.price, ad.currency) == (50, "EUR")
    assert ad.city == "Joensuu"  # "Reijola, Joensuu"
    assert ad.shipping_available is True


def test_nordic_never_extracts_seller_identity():
    for site, name in (("dba", "search_kassettedeck.html"), ("tori", "search_kasettidekki.html")):
        html = read(site, name)
        blob = html.split("data-react-query-state>")[1].split("<")[0]
        assert '"organisation_name": "Seller"' in base64.b64decode(blob).decode()
        for raw in nordic.parse_search(html).listings:
            assert "Seller" not in str(vars(raw))


def test_search_page_without_state_raises():
    with pytest.raises(ValueError):
        nordic.parse_search("<html><body>Nothing here</body></html>")


# -- ad pages -----------------------------------------------------------------------------------------------------


def test_dba_active_ad_is_verified():
    url = "https://www.dba.dk/recommerce/forsale/item/24036908"
    result = nordic.classify_ad(200, read("dba", "ad_active.html"), url)
    assert result.state == Availability.VERIFIED_ACTIVE
    raw = result.listing
    assert raw.source_listing_id == "24036908"
    assert (raw.price, raw.currency, raw.country) == (390, "DKK", "DK")
    assert raw.condition == "Skal repareres"
    assert raw.shipping_available is True  # transactable through Fiks færdig
    assert raw.description.startswith("Varebeskrivelse")
    assert raw.availability == Availability.VERIFIED_ACTIVE


def test_dba_ad_without_platform_shipping_is_not_stated():
    url = "https://www.dba.dk/recommerce/forsale/item/24089141"
    result = nordic.classify_ad(200, read("dba", "ad_no_shipping.html"), url)
    assert result.state == Availability.VERIFIED_ACTIVE
    assert result.listing.shipping_available is None  # "eligibleForShipping" alone is not an offer to ship


def test_tori_active_ad():
    url = "https://www.tori.fi/recommerce/forsale/item/49835874"
    result = nordic.classify_ad(200, read("tori", "ad_active.html"), url)
    assert result.state == Availability.VERIFIED_ACTIVE
    raw = result.listing
    assert (raw.price, raw.currency, raw.city, raw.country) == (580, "EUR", "Helsinki", "FI")
    assert raw.condition == "Hyvä"
    assert raw.shipping_available is None  # no ToriDiili; the text's "postitus" is for the pickup filter to read


def _patch_item(html: str, **changes) -> str:
    marker = "window.__staticRouterHydrationData = JSON.parse("
    start = html.index(marker) + len(marker)
    literal, end = json.JSONDecoder().raw_decode(html[start:])
    data = json.loads(literal)
    item = data["loaderData"]["item-recommerce"]["itemData"]
    for key, value in changes.items():
        if key == "isInactive":
            item["meta"]["isInactive"] = value
        else:
            item[key] = value
    return html[:start] + json.dumps(json.dumps(data)) + html[start + end :]


def test_disposed_ad_is_sold():
    html = _patch_item(read("dba", "ad_active.html"), disposed=True)
    assert nordic.classify_ad(200, html, "https://www.dba.dk/recommerce/forsale/item/24036908").state == (
        Availability.SOLD
    )


def test_inactive_ad_is_removed():
    html = _patch_item(read("dba", "ad_active.html"), isInactive=True)
    assert nordic.classify_ad(200, html, "u").state == Availability.REMOVED


def test_missing_ad_is_removed():
    assert nordic.classify_ad(404, read("dba", "ad_not_found_404.html"), "u").state == Availability.REMOVED


def test_200_without_ad_data_is_unknown_not_active():
    assert nordic.classify_ad(200, "<html><body>Something else</body></html>", "u").state == Availability.UNKNOWN


# -- feeds and robots ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("adapter", "robots"), [(nordic.DbaAdapter, "dba.txt"), (nordic.ToriAdapter, "tori.txt")])
def test_feed_urls_are_allowed_and_never_sorted(adapter, robots):
    rules = RobotsRules(read("robots", robots), USER_AGENT)
    a = adapter(client=None)
    feeds = a.feeds()
    assert 14 <= sum(f.max_pages for f in feeds) <= 20  # requests per daily sweep
    assert all(f.daily_only for f in feeds)
    for feed in feeds:
        for page in (1, 2):
            parts = urlsplit(a.page_url(feed, page))
            assert "sort=" not in parts.query
            assert rules.allowed(f"{parts.path}?{parts.query}")
    assert rules.allowed("/recommerce/forsale/item/24036908")
    assert not rules.allowed("/recommerce/forsale/search?q=x&sort=PUBLISHED_DESC")


def test_blocket_is_not_automated():
    # The machine rules would allow search, but the file states crawling needs Blocket's written permission.
    assert "Crawling blocket.se is prohibited" in read("robots", "blocket.txt")
    assert not hasattr(nordic, "BlocketAdapter")
