"""Bazoš parsing against recorded (sanitized) pages from 2026-11-17."""

from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from retroradar.models import Availability
from retroradar.sources import bazos

FIX = Path(__file__).parents[1] / "fixtures" / "bazos"
CZ = "https://elektro.bazos.cz"
SK = "https://elektro.bazos.sk"
AD_URL = f"{CZ}/inzerat/226558675/technics-rs-bx747-kazetovy-magnetofon.php"


def read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def test_category_page():
    page = bazos.parse_search(read("category_hifi_cz.html"), page=1, base_url=CZ)
    assert len(page.listings) == 8
    assert page.has_next  # "/hifi/40/" link
    ad = next(r for r in page.listings if r.source_listing_id == "226562559")
    assert ad.url == f"{CZ}/inzerat/226562559/revox.php"
    assert (ad.title, ad.price, ad.currency, ad.city, ad.country) == ("REVOX", 2000, "CZK", "Kutná Hora", "CZ")
    assert ad.posted_at == datetime(2026, 11, 16, 23, 0, tzinfo=UTC)  # 17.11.2026, Prague midnight
    assert ad.photos == ["https://www.bazos.cz/img/1/559/226562559.jpg"]
    assert not ad.description_complete


def test_top_ads_are_promoted_without_posting_date():
    page = bazos.parse_search(read("category_hifi_cz.html"), page=1, base_url=CZ)
    top = [r for r in page.listings if r.is_promoted]
    assert len(top) == 4
    assert all(r.posted_at is None for r in top)  # the date shown is the paid bump, not the posting date


def test_last_page_has_no_next():
    assert not bazos.parse_search(read("category_hifi_cz.html"), page=130, base_url=CZ).has_next


def test_keyword_page_and_cross_listed_slovak_ad():
    page = bazos.parse_search(read("keyword_kazetovy_magnetofon_cz.html"), page=1, base_url=CZ)
    assert len(page.listings) == 4
    assert not page.has_next  # keyword pages only page through a POST form
    slovak = next(r for r in page.listings if r.source_listing_id == "226530753")
    assert (slovak.country, slovak.city) == ("SK", None)  # shown as "Slovensko 987 65"


def test_slovak_prices_and_cross_listed_czech_ad():
    page = bazos.parse_search(
        read("keyword_kazetovy_magnetofon_sk.html"), page=1, base_url=SK, tz=ZoneInfo("Europe/Bratislava")
    )
    by_id = {r.source_listing_id: r for r in page.listings}
    assert (by_id["197553474"].price, by_id["197553474"].currency) == (999, "EUR")
    assert by_id["197553474"].country == "SK"
    assert (by_id["197187147"].price, by_id["197187147"].negotiable) == (None, True)  # "Dohodou"
    assert (by_id["197278677"].price, by_id["197278677"].negotiable) == (None, True)  # "Ponúknite"
    assert (by_id["197139187"].price, by_id["197139187"].negotiable) == (None, None)  # "V texte"
    czech = by_id["197163454"]
    assert (czech.country, czech.city) == ("CZ", None)  # shown as "Česká republika"
    assert by_id["197601691"].url == f"{SK}/inzerat/197601691/kazetovy-magnetofon-sony-tc-w285.php"


def test_parse_price():
    assert bazos.parse_price("  6 900 Kč") == (6900, "CZK", None)
    assert bazos.parse_price("  1 950 €") == (1950, "EUR", None)
    assert bazos.parse_price("Dohodou") == (None, None, True)
    assert bazos.parse_price("Nabídněte") == (None, None, True)
    assert bazos.parse_price("V textu") == (None, None, None)
    assert bazos.parse_price("Zdarma") == (0, None, None)


def test_active_ad_is_verified():
    result = bazos.classify_ad(200, read("ad_active_cz.html"), AD_URL)
    assert result.state == Availability.VERIFIED_ACTIVE
    raw = result.listing
    assert raw.source_listing_id == "226558675"
    assert (raw.price, raw.currency, raw.city, raw.country) == (6900, "CZK", "Praha 8", "CZ")
    assert raw.lat == 50.148856 and raw.lon == 14.444017
    assert len(raw.photos) == 8 and raw.photos[0] == "https://www.bazos.cz/img/1/675/226558675.jpg"
    assert raw.description.startswith("Plně funkční.") and "\nDolby B a C" in raw.description
    assert raw.posted_at == datetime(2026, 11, 16, 23, 0, tzinfo=UTC)


def test_ad_page_never_extracts_seller_identity():
    html = read("ad_active_cz.html")
    assert "Seller" in html  # the (sanitized) seller name is on the page
    assert "Seller" not in str(vars(bazos.classify_ad(200, html, AD_URL).listing))


def test_outdated_slug_404_still_shows_the_ad():
    result = bazos.classify_ad(404, read("ad_active_cz.html"), f"{CZ}/inzerat/226558675/old-title.php")
    assert result.state == Availability.VERIFIED_ACTIVE
    assert result.listing.url == AD_URL  # canonical link


def test_sold_title_is_sold():
    html = read("ad_active_cz.html").replace(
        ">Technics RS-BX747 kazetový magnetofon</h1>", ">PRODÁNO - Technics RS-BX747 kazetový magnetofon</h1>"
    )
    assert bazos.classify_ad(200, html, AD_URL).state == Availability.SOLD


def test_deleted_ad_is_removed():
    result = bazos.classify_ad(410, read("ad_deleted_410_sk.html"), f"{SK}/inzerat/100000001/x.php")
    assert result.state == Availability.REMOVED
    assert "deleted" in result.evidence


def test_unrelated_page_is_unknown_not_active():
    assert bazos.classify_ad(200, "<html><body>Hlavní stránka</body></html>", AD_URL).state == Availability.UNKNOWN
    assert bazos.classify_ad(404, "<html><body>Not found</body></html>", AD_URL).state == Availability.UNKNOWN


def test_feeds_and_paging():
    cz = bazos.BazosCzAdapter(client=None)
    feeds = {f.key: f for f in cz.feeds()}
    hifi = feeds["bazos-cz-hifi"]
    assert not hifi.daily_only
    assert cz.page_url(hifi, 1) == f"{CZ}/hifi/"
    assert cz.page_url(hifi, 3) == f"{CZ}/hifi/80/"
    queries = [f for f in cz.feeds() if f.daily_only]
    assert all(f.max_pages == 1 and f.path.startswith("/inzeraty/") for f in queries)
    assert cz.page_url(feeds["bazos-cz-q-walkman"], 1) == f"{CZ}/inzeraty/walkman/"
    assert sum(f.max_pages for f in cz.feeds()) <= 20
    assert bazos.BazosSkAdapter.base_url == SK
