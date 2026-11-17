"""Anuntul.ro parsing against recorded (sanitized) pages from 2026-11-17."""

from datetime import UTC, datetime
from pathlib import Path

from retroradar.models import Availability
from retroradar.sources import anuntul

FIX = Path(__file__).parents[1] / "fixtures" / "anuntul"
AD_URL = "https://www.anuntul.ro/anunt-casetofon-vintage-jvc-1982-cu-zMO2DO"
NOW = datetime(2026, 11, 17, 13, 0, tzinfo=UTC)


def read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def test_category_page():
    page = anuntul.parse_search(read("category_tv_audio.html"), page=1, now=NOW)
    assert len(page.listings) == 6
    assert page.has_next
    ad = next(r for r in page.listings if r.source_listing_id == "66544401")
    assert ad.url == AD_URL  # tracking fragment dropped
    assert ad.title == "Casetofon Vintage JVC 1982 cu radio cursor"
    assert (ad.price, ad.currency, ad.condition, ad.category) == (700, "RON", "Utilizat", "radiocasetofoane")
    assert (ad.city, ad.region) == (None, "Mures")
    assert ad.posted_at == datetime(2026, 11, 14, 22, 0, tzinfo=UTC)  # "15 Noiembrie '26", Bucharest
    assert ad.photos == ["https://stor0.anuntul.ro/media/foto/landscape/2025/11/20/440633941.jpg"]


def test_relative_dates_and_bucharest():
    page = anuntul.parse_search(read("category_tv_audio.html"), page=1, now=NOW)
    first = page.listings[0]
    assert (first.city, first.region) == ("Bucuresti", "Bucuresti")
    assert first.posted_at == datetime(2026, 11, 17, 12, 42, tzinfo=UTC)  # "azi; 14:42"
    ieri = next(r for r in page.listings if r.source_listing_id == "67110521")
    assert ieri.posted_at == datetime(2026, 11, 16, 14, 41, tzinfo=UTC)  # "ieri; 16:41"


def test_last_page_has_no_next():
    assert not anuntul.parse_search(read("category_tv_audio.html"), page=6, now=NOW).has_next


def test_parse_price():
    assert anuntul.parse_price("700 RON") == (700, "RON")
    assert anuntul.parse_price("1.200 EUR") == (1200, "EUR")
    assert anuntul.parse_price("Pret negociabil") == (None, None)


def test_active_ad_is_verified():
    result = anuntul.classify_ad(200, read("ad_active.html"), AD_URL, now=NOW)
    assert result.state == Availability.VERIFIED_ACTIVE
    raw = result.listing
    assert raw.source_listing_id == "66544401"
    assert (raw.price, raw.currency, raw.city, raw.region) == (700, "RON", "Targu Mures", "Mures")
    assert raw.description.startswith("Modelul RC-545L") and "Trimit si in tara prin curier" in raw.description
    assert len(raw.photos) == 3 and raw.photos[0].startswith("https://stor0.anuntul.ro/media/foto/orig/")


def test_ad_page_never_extracts_contacts():
    html = read("ad_active.html")
    assert "seller@example.com" in html and "0700 000 000" in html
    dumped = str(vars(anuntul.classify_ad(200, html, AD_URL, now=NOW).listing))
    assert "seller@example.com" not in dumped and "0700" not in dumped


def test_removed_ad():
    result = anuntul.classify_ad(404, read("ad_removed_404.html"), AD_URL)
    assert result.state == Availability.REMOVED


def test_ad_without_contact_button_is_not_verified():
    html = read("ad_active.html").replace("/cont/trimite-mesaj/66544401", "/cont/x")
    assert anuntul.classify_ad(200, html, AD_URL).state == Availability.UNKNOWN
    assert anuntul.classify_ad(200, "<html><body>Anuntul</body></html>", AD_URL).state == Availability.UNKNOWN


def test_feeds_and_paging():
    adapter = anuntul.AnuntulAdapter(client=None)
    feeds = {f.key: f for f in adapter.feeds()}
    query = feeds["anuntul-q-casetofon"]
    assert query.daily_only and query.max_pages == 1
    assert adapter.page_url(query, 1) == "https://www.anuntul.ro/anunturi/?search%5Bquery%5D=casetofon"
    cat = feeds["anuntul-tv-audio"]
    assert (
        adapter.page_url(cat, 2) == "https://www.anuntul.ro/anunturi-electronice-electrocasnice/tv-audio-jocuri?page=2"
    )
