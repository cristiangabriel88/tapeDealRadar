"""Kleinanzeigen.de parsing against recorded (trimmed, sanitized) pages from 2026-11-17."""

from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

from retroradar.models import Availability
from retroradar.sources import kleinanzeigen as ka
from retroradar.sources.http import USER_AGENT, AccessBlocked
from retroradar.sources.robots import RobotsRules

FIX = Path(__file__).parents[1] / "fixtures" / "kleinanzeigen"
NOW = datetime(2026, 11, 17, 14, 0, tzinfo=UTC)
AD = "https://www.kleinanzeigen.de/s-anzeige/"
URLS = {
    "ad_jsp_active.html": AD + "denon-drs-810-stereo-kassettendeck-3-head-voll-funktionsfaehig/3574455331-172-1662",
    "ad_jsp_pickup.html": AD + "vintage-stereoanlage-mit-plattenspieler-und-kassettendeck/3574456887-172-2293",
    "ad_astro_active.html": AD + "technics-rs-tr-212-autoreverse-doppel-kassettendeck-neuwertig-/3574426775-172-9438",
    "ad_astro_wanted.html": AD + "suche-walkman/3528548894-172-7620",
    "ad_astro_giveaway.html": AD + "zu-verschenken-pioneer-kassettendeck/3574198836-192-9353",
}


def read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def classify(name: str):
    return ka.classify_ad(200, read(name), URLS[name])


# -- feeds & robots -------------------------------------------------------------------------------------------------


def test_every_feed_page_is_allowed_by_robots_and_page_six_is_not():
    rules = RobotsRules(read("robots.txt"), USER_AGENT)
    adapter = ka.KleinanzeigenAdapter(client=None)
    for feed in adapter.feeds():
        for page in range(1, feed.max_pages + 1):
            assert rules.allowed(urlsplit(adapter.page_url(feed, page)).path), (feed.key, page)
    core = adapter.feeds()[0]
    assert adapter.page_url(core, 1) == "https://www.kleinanzeigen.de/s-audio-hifi/kassettendeck/k0c172"
    assert adapter.page_url(core, 3) == "https://www.kleinanzeigen.de/s-audio-hifi/seite:3/kassettendeck/k0c172"
    assert not rules.allowed(urlsplit(adapter.page_url(core, 6)).path)
    assert not rules.allowed("/s-audio-hifi/sortierung:neuste/kassettendeck/k0c172")
    assert rules.allowed(urlsplit(URLS["ad_jsp_active.html"]).path)


def test_feed_budget():
    feeds = ka.KleinanzeigenAdapter(client=None).feeds()
    assert not feeds[0].daily_only and feeds[0].max_pages <= 5
    assert all(f.daily_only and f.max_pages == 1 for f in feeds[1:])
    assert sum(f.max_pages for f in feeds) + 1 <= 30  # + robots.txt
    assert len({f.key for f in feeds}) == len(feeds)


# -- search pages ---------------------------------------------------------------------------------------------------


def test_search_page():
    page = ka.parse_search(read("search_kassettendeck.html"), page=1, now=NOW)
    assert page.has_next
    assert len(page.listings) == 6  # the sponsored (external) entry is skipped
    assert not any(r.is_promoted for r in page.listings)
    ad = next(r for r in page.listings if r.source_listing_id == "3574455331")
    assert ad.url == URLS["ad_jsp_active.html"]
    assert ad.title == "Denon DRS-810 Stereo Kassettendeck 3 Head - voll funktionsfähig"
    assert (ad.price, ad.currency, ad.negotiable) == (160, "EUR", True)
    assert ad.city == "53343 Wachtberg"
    assert ad.shipping_available is True
    assert ad.category == "172"
    assert ad.posted_at == datetime(2026, 11, 17, 12, 38, tzinfo=UTC)  # "Heute, 13:38" Berlin time
    assert len(ad.photos) == 8 and ad.photos[0].startswith("https://img.kleinanzeigen.de/")
    assert ad.description.startswith("Ich verkaufe") and not ad.description_complete
    assert ad.is_business is False
    pickup_card = next(r for r in page.listings if r.source_listing_id == "3574456887")
    assert pickup_card.shipping_available is False  # no "Versand möglich" on the card means "Nur Abholung"
    assert (pickup_card.price, pickup_card.negotiable) == (199, False)


def test_wanted_ads_are_dropped():
    html = read("search_gesuche.html")
    assert html.count("Gesuch") >= 3
    page = ka.parse_search(html, page=1, now=NOW)
    assert page.listings == []  # "Gesuch" attribute, or an old "Suche …" title
    assert not page.has_next


def test_empty_result_page():
    page = ka.parse_search(read("search_empty.html"))
    assert page.listings == [] and not page.has_next


def test_unrecognized_search_page_raises():
    with pytest.raises(ValueError):
        ka.parse_search("<html><body>Something else</body></html>")


def test_never_extracts_seller_identity():
    # The fixtures keep (sanitized) seller names, store names and user ids where the real pages have them.
    for name in ["search_gesuche.html", *URLS]:
        assert "Seller" in read(name)
    listings = ka.parse_search(read("search_kassettendeck.html"), now=NOW).listings
    listings += [classify(name).listing for name in URLS]
    for raw in listings:
        assert "Seller" not in str(vars(raw))


def test_prices_and_dates():
    assert ka.parse_price("160 € VB") == (160, True)
    assert ka.parse_price("1.900 €") == (1900, False)
    assert ka.parse_price("12,50 €") == (12.5, False)
    assert ka.parse_price(" VB") == (None, True)
    assert ka.parse_price("Zu verschenken") == (0, False)
    assert ka.parse_price("") == (None, None)
    assert ka.parse_date("Heute, 13:39", NOW) == datetime(2026, 11, 17, 12, 39, tzinfo=UTC)
    assert ka.parse_date("Gestern, 18:34", NOW) == datetime(2026, 11, 16, 17, 34, tzinfo=UTC)
    assert ka.parse_date("15.11.2026", NOW) == datetime(2026, 11, 14, 23, 0, tzinfo=UTC)
    assert ka.parse_date("15.07.2026", NOW) == datetime(2026, 7, 14, 22, 0, tzinfo=UTC)  # summer time
    assert ka.parse_date("bald", NOW) is None
    assert ka.parse_shipping("Versand möglich") is True
    assert ka.parse_shipping("+ Versand ab 1,99 €") is True
    assert ka.parse_shipping("Nur Abholung") is False
    assert ka.parse_shipping("") is None


# -- ad pages: old (JSP) layout ---------------------------------------------------------------------------------------


def test_jsp_active_ad_is_verified():
    result = classify("ad_jsp_active.html")
    assert result.state == Availability.VERIFIED_ACTIVE
    raw = result.listing
    assert raw.source_listing_id == "3574455331"
    assert (raw.price, raw.currency, raw.negotiable) == (160, "EUR", True)
    assert (raw.city, raw.region) == ("53343 Wachtberg", "Nordrhein-Westfalen")
    assert raw.lat and raw.lon
    assert raw.condition == "Sehr Gut"
    assert raw.shipping_available is True
    assert len(raw.photos) == 8
    assert raw.description.startswith("Ich verkaufe") and "\n" in raw.description and raw.description_complete
    assert raw.posted_at == datetime(2026, 11, 16, 23, 0, tzinfo=UTC)  # "17.11.2026", date only


def test_jsp_pickup_only():
    raw = classify("ad_jsp_pickup.html").listing
    assert raw.shipping_available is False  # versand_s:f, "Nur Abholung"
    assert (raw.price, raw.negotiable) == (199, False)


def test_jsp_status_flags():
    html = read("ad_jsp_active.html")
    url = URLS["ad_jsp_active.html"]
    deleted = ka.classify_ad(200, html.replace("showDeletedVeil: false", "showDeletedVeil: true"), url)
    assert deleted.state == Availability.REMOVED
    expired = ka.classify_ad(200, html.replace("adExpired:false", "adExpired:true"), url)
    assert expired.state == Availability.EXPIRED
    paused = ka.classify_ad(200, html.replace("showPausedVeil: false", "showPausedVeil: true"), url)
    assert paused.state == Availability.UNKNOWN
    wanted = ka.classify_ad(200, html.replace("isWantedAdType: false", "isWantedAdType: true"), url)
    assert wanted.state == Availability.UNKNOWN


# -- ad pages: new (Astro) layout -------------------------------------------------------------------------------------


def test_astro_active_ad_is_verified():
    result = classify("ad_astro_active.html")
    assert result.state == Availability.VERIFIED_ACTIVE
    raw = result.listing
    assert raw.source_listing_id == "3574426775"
    assert (raw.price, raw.currency, raw.negotiable) == (80, "EUR", False)
    assert (raw.city, raw.region) == ("22525 Hamburg Stellingen", "Hamburg")
    assert raw.shipping_available is True  # "+ Versand ab 1,99 €"
    assert raw.condition == "Sehr Gut"
    assert len(raw.photos) == 8  # capped
    assert raw.posted_at == datetime(2026, 11, 17, 12, 10, 15, tzinfo=UTC)
    assert raw.description_complete


def test_astro_wanted_ad_is_not_verified():
    result = classify("ad_astro_wanted.html")
    assert result.state == Availability.UNKNOWN
    assert "WANTED" in result.evidence
    assert result.listing.shipping_available is False  # "Nur Abholung"


def test_astro_give_away_is_free():
    result = classify("ad_astro_giveaway.html")
    assert result.state == Availability.VERIFIED_ACTIVE
    assert (result.listing.price, result.listing.currency) == (0, "EUR")


def test_astro_status_flags():
    html = read("ad_astro_active.html")
    url = URLS["ad_astro_active.html"]
    deleted = html.replace("&quot;deletedOrExpiredAd&quot;: [0, false]", "&quot;deletedOrExpiredAd&quot;: [0, true]")
    assert deleted != html
    assert ka.classify_ad(200, deleted, url).state == Availability.REMOVED
    expired = deleted.replace("&quot;expiredAd&quot;: [0, false]", "&quot;expiredAd&quot;: [0, true]")
    assert ka.classify_ad(200, expired, url).state == Availability.EXPIRED
    paused = html.replace("&quot;paused&quot;: [0, false]", "&quot;paused&quot;: [0, true]")
    assert ka.classify_ad(200, paused, url).state == Availability.UNKNOWN


def test_reserved_title_is_not_verified():
    html = read("ad_astro_active.html").replace("Technics RS-TR 212", "RESERVIERT Technics RS-TR 212")
    result = ka.classify_ad(200, html, URLS["ad_astro_active.html"])
    assert result.state == Availability.UNKNOWN
    assert "reserviert" in result.evidence


# -- ad pages: redirects and errors -----------------------------------------------------------------------------------


def test_deleted_ad_redirects_to_search_page():
    result = ka.classify_ad(
        301, "", AD + "kassettendeck/3400000000-172-1000", "/s-audio-hifi/nordrhein-westfalen/c172l928"
    )
    assert result.state == Availability.REMOVED
    assert "c172l928" in result.evidence


def test_other_redirects_and_errors_are_not_gone():
    url = URLS["ad_jsp_active.html"]
    assert ka.classify_ad(302, "", url, "https://www.kleinanzeigen.de/s-anzeige/x/3574455331-172-1662").state == (
        Availability.UNKNOWN
    )
    assert ka.classify_ad(302, "", url, "https://login.example/challenge").state == Availability.UNKNOWN
    assert ka.classify_ad(404, "", url).state == Availability.REMOVED
    assert ka.classify_ad(500, "", url).state == Availability.UNKNOWN
    assert ka.classify_ad(200, "<html>Wartungsarbeiten</html>", url).state == Availability.UNKNOWN


def test_page_for_another_ad_is_unknown():
    result = ka.classify_ad(200, read("ad_jsp_active.html"), AD + "something/3999999999-172-1662")
    assert result.state == Availability.UNKNOWN


# -- adapter (fake client) ------------------------------------------------------------------------------------------


class FakeClient:
    def __init__(self, responses: dict[str, httpx.Response]):
        self.responses, self.calls = responses, []

    def get(self, url: str) -> httpx.Response:
        self.calls.append(url)
        return self.responses[url]


def test_check_follows_a_redirect_to_the_same_ad_once():
    old = AD + "zu-verschenken-pioneer-kassettendeck/3574198836-172-1234"
    new = URLS["ad_astro_giveaway.html"]
    client = FakeClient(
        {
            old: httpx.Response(301, headers={"location": urlsplit(new).path}),
            new: httpx.Response(200, text=read("ad_astro_giveaway.html")),
        }
    )
    result = ka.KleinanzeigenAdapter(client).check(old)
    assert result.state == Availability.VERIFIED_ACTIVE
    assert client.calls == [old, new]


def test_check_maps_deleted_ad_redirect_without_following():
    url = AD + "kassettendeck/3400000000-172-1000"
    client = FakeClient({url: httpx.Response(301, headers={"location": "/s-audio-hifi/nordrhein-westfalen/c172l928"})})
    assert ka.KleinanzeigenAdapter(client).check(url).state == Availability.REMOVED
    assert client.calls == [url]


def test_akamai_challenge_raises_blocked():
    url = URLS["ad_jsp_active.html"]
    page = '<html><script src="/_sec/cp_challenge/sec-cpt-int-4-3.js"></script><div id="sec-if-cpt-container">'
    client = FakeClient({url: httpx.Response(200, text=page)})
    with pytest.raises(AccessBlocked):
        ka.KleinanzeigenAdapter(client).check(url)
    feed_url = "https://www.kleinanzeigen.de/s-audio-hifi/kassettendeck/k0c172"
    client = FakeClient({feed_url: httpx.Response(200, text=page)})
    adapter = ka.KleinanzeigenAdapter(client)
    with pytest.raises(AccessBlocked):
        adapter.fetch_page(adapter.feeds()[0], 1)
