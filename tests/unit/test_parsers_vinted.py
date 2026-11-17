"""Vinted.ro parsing against recorded pages from 2026-11-17 (trimmed to a few items, seller data sanitized)."""

from pathlib import Path

import httpx
import pytest

from retroradar.models import Availability
from retroradar.sources import vinted
from retroradar.sources.http import PoliteClient
from retroradar.sources.robots import RobotsRules

FIX = Path(__file__).parents[1] / "fixtures" / "vinted"
RO_URL = "https://www.vinted.ro/items/10841933223-deck-casetofon-denon-dr-m07-dolby-bc-bias-fine-functional"
PL_URL = "https://www.vinted.ro/items/10851309090-akai-gx-75-wysokiej-klasy-magnetofon-kasetowy-deck-vintage"


def read(name: str) -> str:
    return FIX.joinpath(name).read_text(encoding="utf-8")


# -- catalog pages ------------------------------------------------------------------------------------------------


def test_category_page():
    page = vinted.parse_search(read("catalog_tape_minidisc_p2.html"), page=2)
    assert len(page.listings) == 10
    assert page.has_next
    ad = next(r for r in page.listings if r.source_listing_id == "10823803979")
    assert ad.url == "https://www.vinted.ro/items/10823803979-casetofon-portabil-retro-city-2800-cu-radio-fm"
    assert ad.title == "Casetofon portabil retro City 2800 cu Radio FM"
    assert (ad.price, ad.currency, ad.condition) == (70.0, "RON", "Foarte bună")
    assert ad.country is None  # listed in RON: Romania
    assert ad.shipping_available is True
    assert ad.photos and "/f800/" in ad.photos[0]
    assert ad.posted_at is None and ad.description is None


def test_category_page_marks_cross_border_items():
    by_id = {r.source_listing_id: r for r in vinted.parse_search(read("catalog_tape_minidisc_p2.html")).listings}
    assert by_id["10827115729"].country == "PL"  # "Słuchawki"
    assert by_id["10812364063"].country == "EU"  # 3931.44 RON: converted from another currency
    assert by_id["10812364063"].price == 3931.44
    assert by_id["10827446086"].country is None  # "Sony necesită curea", 40 RON


def test_last_page_has_no_next():
    assert not vinted.parse_search(read("catalog_tape_minidisc_p2.html"), page=10).has_next


def test_search_page():
    page = vinted.parse_search(read("search_casetofon.html"))
    assert len(page.listings) == 8
    by_id = {r.source_listing_id: r for r in page.listings}
    assert [r.source_listing_id for r in page.listings if r.is_promoted] == ["10837570663"]
    assert by_id["10842196377"].country == "GR"
    assert by_id["10849797113"].condition == "Nou cu etichetă"  # "18-24 luni / 86-92 cm · Nou cu etichetă"
    assert by_id["10851309090"].price == 2211.43


def test_never_extracts_seller_identity():
    for name in ("catalog_tape_minidisc_p2.html", "search_casetofon.html"):
        for raw in vinted.parse_search(read(name)).listings:
            assert not hasattr(raw, "seller") and "user" not in str(vars(raw))
    html = read("item_active_ro.html")
    assert '\\"name\\":\\"Seller\\"' in html  # the (sanitized) seller name is on the page
    listing = vinted.classify_ad(200, html, RO_URL).listing
    assert "Seller" not in str(vars(listing))


def test_page_without_items_raises():
    with pytest.raises(ValueError):
        vinted.parse_search("<html><body>nothing here</body></html>")


@pytest.mark.parametrize(
    ("title", "price", "country"),
    [
        ("Casetofon deck Philips FC-566 autoreverse", 350.0, None),
        ("Walkman Sony WM-EX 670", 550.0, None),
        ("Sony walkman", 49.46, "EU"),
        ("Magnetofon szpulowy Revox A77", 1720.0, "EU"),
        ("Technics RS-TR474 – Για επισκευή", 378.55, "GR"),
        ("magnetofon szpulowy Unitra ZRK M 2405 działa", 356.29, "PL"),
        ("Panasonic RQ-L349 Prémium minőségű walkman", 252.27, "HU"),
        ("Technics kazettás deck rs-m215", None, "EU"),
    ],
)
def test_guess_country(title, price, country):
    assert vinted.guess_country(title, price) == country


# -- item pages ---------------------------------------------------------------------------------------------------


def test_active_ro_item_is_verified():
    result = vinted.classify_ad(200, read("item_active_ro.html"), RO_URL)
    assert result.state == Availability.VERIFIED_ACTIVE
    raw = result.listing
    assert raw.availability == Availability.VERIFIED_ACTIVE
    assert raw.source_listing_id == "10841933223"
    assert raw.url == RO_URL
    assert (raw.price, raw.currency, raw.country) == (300.0, "RON", None)
    assert (raw.condition, raw.category) == ("Bună", "3703")
    assert raw.description.startswith("Vând deck casetofon DENON DR-M07")
    assert raw.description_complete
    assert len(raw.photos) == 5 and all("/f800/" in p for p in raw.photos)
    assert raw.is_business is False and raw.shipping_available is True


def test_foreign_item_uses_ron_price_and_seller_country():
    result = vinted.classify_ad(200, read("item_active_pl.html"), PL_URL)
    assert result.state == Availability.VERIFIED_ACTIVE
    # Same converted RON price as the catalog card; the seller's own 1800 PLN gives the country.
    assert (result.listing.price, result.listing.currency, result.listing.country) == (2211.43, "RON", "PL")


def test_closed_item_is_sold():
    html = read("item_active_ro.html").replace('\\"is_closed\\":false', '\\"is_closed\\":true')
    result = vinted.classify_ad(200, html, RO_URL)
    assert result.state == Availability.SOLD
    assert result.listing.availability == Availability.SOLD


def test_sold_out_offer_is_sold():
    html = read("item_active_ro.html").replace('"availability":"InStock"', '"availability":"SoldOut"')
    assert vinted.classify_ad(200, html, RO_URL).state == Availability.SOLD


def test_reserved_item_is_not_verified():
    html = read("item_active_ro.html").replace('\\"is_reserved\\":false', '\\"is_reserved\\":true')
    assert vinted.classify_ad(200, html, RO_URL).state == Availability.UNKNOWN


def test_item_that_cannot_be_bought_is_not_verified():
    html = read("item_active_ro.html").replace('\\"can_buy\\":true', '\\"can_buy\\":false')
    assert vinted.classify_ad(200, html, RO_URL).state == Availability.UNKNOWN


def test_missing_item_is_removed():
    result = vinted.classify_ad(404, read("item_not_found_404.html"), "https://www.vinted.ro/items/10999999999-x")
    assert result.state == Availability.REMOVED


def test_200_without_item_data_is_unknown_not_active():
    assert vinted.classify_ad(200, read("item_not_found_404.html"), RO_URL).state == Availability.UNKNOWN
    assert vinted.classify_ad(200, "<html><body>Something else</body></html>", RO_URL).state == Availability.UNKNOWN


def test_redirect_is_unknown():
    result = vinted.classify_ad(302, "", RO_URL, location="https://www.vinted.ro/catalog")
    assert result.state == Availability.UNKNOWN


# -- adapter ------------------------------------------------------------------------------------------------------


def test_feeds_and_urls_respect_robots():
    adapter = vinted.VintedAdapter(client=None)
    feeds = adapter.feeds()
    category, queries = feeds[0], feeds[1:]
    assert not category.daily_only and category.max_pages == 5
    assert all(f.daily_only and f.max_pages == 1 for f in queries)
    assert len(feeds) <= 26  # daily sweep stays around 30 requests with robots.txt and a 2nd category page
    assert len({f.key for f in feeds}) == len(feeds)
    assert adapter.page_url(category, 2) == (
        "https://www.vinted.ro/catalog?catalog%5B%5D=3703&catalog%5B%5D=3690&catalog%5B%5D=3705"
        "&catalog%5B%5D=3691&order=newest_first&page=2"
    )
    sony = next(f for f in queries if f.key == "vinted-q-sony-tc-k")
    assert adapter.page_url(sony, 1) == (
        "https://www.vinted.ro/catalog?search_text=sony%20tc-k&catalog%5B%5D=3566&order=newest_first"
    )
    rules = RobotsRules(read("robots.txt"), "RetroRadar/0.1")
    for feed in feeds:
        for page in (1, 2):
            assert rules.allowed(adapter.page_url(feed, page).removeprefix("https://www.vinted.ro"))
    assert rules.allowed("/items/10841933223-deck-casetofon-denon-dr-m07-dolby-bc-bias-fine-functional")
    assert not rules.allowed("/member/123")


def test_adapter_over_http():
    pages = {
        "/robots.txt": (200, read("robots.txt")),
        "/catalog": (200, read("catalog_tape_minidisc_p2.html")),
        "/items/10841933223-deck-casetofon-denon-dr-m07-dolby-bc-bias-fine-functional": (
            200,
            read("item_active_ro.html"),
        ),
        "/items/10999999999-x": (404, read("item_not_found_404.html")),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        status, body = pages[request.url.path]
        return httpx.Response(status, text=body)

    client = PoliteClient(min_interval=0, jitter=0, transport=httpx.MockTransport(handler), sleep=lambda _s: None)
    adapter = vinted.VintedAdapter(client)
    assert len(adapter.fetch_page(adapter.feeds()[0], 1).listings) == 10
    assert adapter.check(RO_URL).state == Availability.VERIFIED_ACTIVE
    assert adapter.check("https://www.vinted.ro/items/10999999999-x").state == Availability.REMOVED
