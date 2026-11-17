"""ss.com parsing against recorded (sanitized) pages from 2026-11-17."""

from datetime import UTC, datetime
from pathlib import Path

from retroradar.models import Availability
from retroradar.sources import sscom

FIX = Path(__file__).parents[1] / "fixtures" / "sscom"
AD_URL = "https://www.ss.com/msg/lv/electronics/audio-video-dvd-sat/audio/tape-recorders/dkxfk.html"


def read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def test_category_page():
    page = sscom.parse_search(read("category_tape_recorders.html"), page=1)
    assert len(page.listings) == 6  # banner rows skipped
    assert page.has_next
    ad = next(r for r in page.listings if r.source_listing_id == "57902199")
    assert ad.url == AD_URL
    assert ad.title.startswith("Продаю отличную двух кассетную deka CT W530R")
    assert (ad.price, ad.currency, ad.condition, ad.city) == (130, "EUR", "lietota", "Rīga")
    assert ad.photos == ["https://i.ss.com/gallery/8/1526/381284/76256614.th2.jpg"]
    assert not ad.description_complete
    assert ad.posted_at is None  # list rows carry no date


def test_last_page_has_no_next():
    assert not sscom.parse_search(read("category_tape_recorders.html"), page=14).has_next


def test_parse_price():
    assert sscom.parse_price("130  €") == (130, "EUR")
    assert sscom.parse_price("1,600  €") == (1600, "EUR")
    assert sscom.parse_price("2.50  €") == (2.5, "EUR")
    assert sscom.parse_price("maiņai") == (None, None)


def test_active_ad_is_verified():
    result = sscom.classify_ad(200, read("ad_active.html"), AD_URL)
    assert result.state == Availability.VERIFIED_ACTIVE
    raw = result.listing
    assert raw.source_listing_id == "57902199"
    assert (raw.price, raw.currency, raw.condition, raw.city) == (130, "EUR", "lietota", "Rīga")
    assert raw.posted_at == datetime(2026, 11, 17, 9, 39, tzinfo=UTC)  # "Datums: 17.11.2026 11:39" Riga time
    assert len(raw.photos) == 8 and raw.photos[0].endswith("76256614.800.jpg")
    assert raw.description.endswith("Омнива+10€")
    assert "Marka" not in raw.description


def test_ad_page_never_extracts_contacts():
    raw = sscom.classify_ad(200, read("ad_active.html"), AD_URL).listing
    dumped = str(vars(raw))
    assert "Street 1" not in dumped and "00-00" not in dumped


def test_missing_ad_is_removed():
    result = sscom.classify_ad(404, read("ad_not_found_404.html"), AD_URL)
    assert result.state == Availability.REMOVED
    assert "nav atrasts" in result.evidence


def test_unrelated_page_is_unknown_not_active():
    assert sscom.classify_ad(200, "<html><body>SS.COM</body></html>", AD_URL).state == Availability.UNKNOWN


def test_feeds_and_paging():
    adapter = sscom.SsComAdapter(client=None)
    feed = adapter.feeds()[0]
    assert feed.path.startswith("/lv/") and feed.path.endswith("/sell/")
    assert adapter.page_url(feed, 1) == f"https://www.ss.com{feed.path}"
    assert adapter.page_url(feed, 2) == f"https://www.ss.com{feed.path}page2.html"
