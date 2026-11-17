"""Adapter parsing against recorded (sanitized) pages from 2026-11-17."""

from datetime import UTC, datetime
from pathlib import Path

from retroradar.models import Availability
from retroradar.sources import lajumate, olx, publi24

FIX = Path(__file__).parents[1] / "fixtures"


def read(*parts: str) -> str:
    return FIX.joinpath(*parts).read_text(encoding="utf-8")


# -- OLX ----------------------------------------------------------------------------------------------------------


def test_olx_search_page():
    page = olx.parse_search(read("olx", "search_casetofon.html"), page=1)
    assert len(page.listings) == 8
    assert page.has_next
    assert sum(r.is_promoted for r in page.listings) == 2
    ad = next(r for r in page.listings if r.source_listing_id == "299466459")
    assert ad.url == "https://www.olx.ro/d/oferta/vand-casetofon-original-IDkgvUb.html"
    assert (ad.price, ad.currency, ad.city) == (280, "RON", "Bucuresti")
    assert ad.lat and ad.lon
    assert ad.posted_at == datetime(2026, 2, 13, 10, 45, 40, tzinfo=UTC)
    assert ad.photos and ";s=1000x700" in ad.photos[0]


def test_olx_never_extracts_seller_identity():
    # The fixture's contact blocks carry a (sanitized) seller name; the parser must not pick it up.
    assert '\\"name\\": \\"Seller\\"' in read("olx", "search_casetofon.html")
    for raw in olx.parse_search(read("olx", "search_casetofon.html")).listings:
        assert "Seller" not in str(vars(raw))


def test_olx_last_page_has_no_next():
    assert not olx.parse_search(read("olx", "search_casetofon.html"), page=25).has_next


def test_olx_active_ad_is_verified():
    result = olx.classify_ad(200, read("olx", "ad_active.html"))
    assert result.state == Availability.VERIFIED_ACTIVE
    assert result.listing.source_listing_id == "248313496"
    assert result.listing.price == 180


def test_olx_removed_ad():
    result = olx.classify_ad(404, read("olx", "ad_removed_404.html"))
    assert result.state == Availability.REMOVED


def test_olx_200_without_ad_data_is_unknown_not_active():
    result = olx.classify_ad(200, "<html><body>Something else entirely</body></html>")
    assert result.state == Availability.UNKNOWN


def test_olx_inactive_status_is_not_active():
    html = read("olx", "ad_active.html")
    html = html.replace('\\"status\\": \\"active\\"', '\\"status\\": \\"removed_by_user\\"')
    html = html.replace('\\"isActive\\": true', '\\"isActive\\": false')
    assert olx.classify_ad(200, html).state == Availability.REMOVED


# -- Publi24 ------------------------------------------------------------------------------------------------------


def test_publi24_category_page():
    now = datetime(2026, 11, 17, 8, 0, tzinfo=UTC)
    page = publi24.parse_search(read("publi24", "category_audio_video.html"), page=1, now=now)
    assert len(page.listings) == 8
    assert page.has_next
    ad = next(r for r in page.listings if "combina" in r.title.lower())
    assert ad.source_listing_id == "d9f9egfg61e17644e6g277f711f6e055"
    assert ad.url.startswith("https://www.publi24.ro/anunturi/electronice/audio-video/")
    assert (ad.price, ad.currency) == (250, "RON")
    assert (ad.city, ad.region) == ("Chisineu Cris", "Arad")
    assert ad.title == "Vând combina muzicala stare perfecta"  # HTML entities decoded
    assert ad.posted_at is not None


def test_publi24_prices_and_dates():
    assert publi24.parse_price("1 200 RON") == (1200, "RON")
    assert publi24.parse_price("8 400 RON") == (8400, "RON")
    assert publi24.parse_price("45 EUR") == (45, "EUR")
    assert publi24.parse_price(None) == (None, None)
    now = datetime(2026, 11, 17, 10, 0, tzinfo=UTC)  # 12:00 in Bucharest
    assert publi24.parse_date("azi 09:44", now) == datetime(2026, 11, 17, 7, 44, tzinfo=UTC)
    assert publi24.parse_date("ieri 18:20", now) == datetime(2026, 11, 16, 16, 20, tzinfo=UTC)
    assert publi24.parse_date("12 noiembrie", now) == datetime(2026, 11, 11, 22, 0, tzinfo=UTC)
    assert publi24.parse_date("28 decembrie", datetime(2027, 1, 5, tzinfo=UTC)).year == 2026
    assert publi24.parse_date("demult", now) is None


def test_publi24_active_and_gone():
    url = "https://www.publi24.ro/anunturi/electronice/audio-video/combine-muzicale/anunt/vand-rostov-105-impecabil/d41eidedef2h7ieed0h00h0i289ife93.html"
    active = publi24.classify_ad(200, read("publi24", "ad_active.html"), url)
    assert active.state == Availability.VERIFIED_ACTIVE
    assert active.listing.source_listing_id == "d41eidedef2h7ieed0h00h0i289ife93"
    assert active.listing.price == 1990
    assert active.listing.title.startswith("Vând Rostov 105")
    gone = publi24.classify_ad(410, read("publi24", "ad_gone_410.html"), url)
    assert gone.state == Availability.REMOVED
    assert "nu mai este valabil" in gone.evidence


# -- LaJumate -----------------------------------------------------------------------------------------------------


def test_lajumate_category_page():
    page = lajumate.parse_search(read("lajumate", "category_audio_hifi.html"), page=1)
    assert len(page.listings) == 7
    assert page.has_next
    assert page.listings[0].is_promoted
    ad = next(r for r in page.listings if r.source_listing_id == "17121476")
    assert ad.url == "https://lajumate.ro/ad/boxe-hi-fi-monitor-audio-silver-100-17121476"
    assert ad.currency == "RON"  # "lei" normalized
    assert ad.posted_at == datetime(2026, 11, 17, 7, 37, 10, tzinfo=UTC)


def test_lajumate_active_ad_and_removed_redirect():
    active = lajumate.classify_ad(200, read("lajumate", "ad_active.html"))
    assert active.state == Availability.VERIFIED_ACTIVE
    assert active.listing.price == 3950
    assert active.listing.city == "Timisoara" and active.listing.lat
    # Live case: some ad pages have `offers: null`; the expiry date then decides.
    no_offer = read("lajumate", "ad_active.html").replace('"offers": {', '"offers_removed": {')
    live = lajumate.classify_ad(200, no_offer, now=datetime(2026, 11, 18, tzinfo=UTC))
    assert live.state == Availability.VERIFIED_ACTIVE and "valid until 2026-12-17" in live.evidence
    expired = lajumate.classify_ad(200, no_offer, now=datetime(2026, 12, 18, tzinfo=UTC))
    assert expired.state == Availability.EXPIRED
    removed = lajumate.classify_ad(307, "", "https://lajumate.ro/")
    assert removed.state == Availability.REMOVED
    other = lajumate.classify_ad(307, "", "https://lajumate.ro/ad/some-other-ad-123")
    assert other.state == Availability.UNKNOWN
