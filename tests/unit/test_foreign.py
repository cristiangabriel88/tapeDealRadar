"""Foreign sources: local-language matching, pickup-only detection, exchange rates, OLX outside Romania."""

from urllib.parse import urlsplit

import pytest

from retroradar.fx import parse_ecb
from retroradar.pipeline.pickup import is_pickup_only, says_pickup_only
from retroradar.pipeline.relevance import fold, is_relevant
from retroradar.pipeline.repair import is_broken
from retroradar.pipeline.valuation import Assumptions
from retroradar.sources import olx
from retroradar.sources.base import Feed
from retroradar.sources.robots import RobotsRules


def test_fold_maps_letters_without_accents():
    assert fold("Działa, Søger, Straße") == "dziala, soger, strasse"


@pytest.mark.parametrize(
    "title",
    [
        "Kassettendeck Technics RS-B605",
        "Magnetofon kasetowy Technics",
        "Касетъчен дек Sony",
        "Дек Pioneer",
        "Leitor de cassetes Sony",
        "Cassetterecorder Philips",
        "Kassettdäck Denon",
        "Kasettidekki Yamaha",
        "Kazetofon Grundig",
        "Kassettebåndoptager Bang & Olufsen",
        "Κασετόφωνο Sony",
        "Kazettás magnó Technics",
        "Odtwarzacz kasetowy Sony",
        "Kazetový přehrávač Aiwa",
    ],
)
def test_foreign_tape_gear_is_relevant(title):
    assert is_relevant(title)


@pytest.mark.parametrize("title", ["Декоративна лампа", "Декември календар", "Kaseta VHS", "Аудио касети 20 бр"])
def test_foreign_non_gear_is_not_relevant(title):
    assert not is_relevant(title)


@pytest.mark.parametrize(
    "title",
    [
        "Technics RS-B605 für Bastler",
        "Magnetofon Sansui D-90 uszkodzony",
        "Sony TC-K 61 nie działa",
        "Дек Akai за части",
        "Tape deck Aiwa avariado",
        "Cassettedeck Sony kapot",
        "Kazetový magnetofon nefunkční",
        "Kassettdäck Denon trasig",
        "Kazetofon Sony ne radi",
    ],
)
def test_foreign_broken_titles(title):
    assert is_broken(title)


@pytest.mark.parametrize("title", ["Дек Sony TC-K 61 без дефекти", "Technics RS-B605 ohne Defekte"])
def test_foreign_no_defects_is_not_broken(title):
    assert not is_broken(title)


@pytest.mark.parametrize(
    "text",
    [
        "Nur Abholung in Berlin",
        "Tylko odbiór osobisty, nie wysyłam",
        "Само лично предаване в София",
        "Só entrega em mão",
        "Alleen ophalen",
        "Pouze osobní odběr",
        "Endast upphämtning",
        "Pickup only",
    ],
)
def test_pickup_only_wording(text):
    assert says_pickup_only("Kassettendeck", text)


@pytest.mark.parametrize("text", ["Abholung oder Versand möglich", "Wysyłka OLX lub odbiór osobisty", ""])
def test_pickup_or_shipping_is_not_pickup_only(text):
    assert not says_pickup_only("Kassettendeck", text)


def test_structured_delivery_field_wins_over_text():
    assert is_pickup_only(False, "Kassettendeck", "Versand möglich")
    assert not is_pickup_only(True, "Kassettendeck", "Nur Abholung")
    assert is_pickup_only(None, "Kassettendeck", "Nur Abholung")


ECB = """<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01"
  xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
  <Cube><Cube time='2026-11-16'>
    <Cube currency='CZK' rate='24.428'/><Cube currency='PLN' rate='4.4030'/>
    <Cube currency='RON' rate='5.3493'/><Cube currency='SEK' rate='11.0950'/>
  </Cube></Cube>
</gesmes:Envelope>"""


def test_ecb_rates_become_ron_per_unit():
    date, rates = parse_ecb(ECB)
    assert date == "2026-11-16"
    assert rates["EUR"] == 5.3493
    assert rates["PLN"] == pytest.approx(5.3493 / 4.4030)
    assert "RON" not in rates


def test_conversion_uses_ecb_rates_with_eur_fallback():
    a = Assumptions(eur_ron=5.0)
    assert a.to_ron(100, "EUR") == 500 and a.to_ron(100, "PLN") is None
    a.rates = parse_ecb(ECB)[1]
    assert a.to_ron(100, "EUR") == pytest.approx(534.93)
    assert a.to_ron(100, "PLN") == pytest.approx(121.49, abs=0.01)
    assert a.to_ron(100, "USD") is None


def test_rates_are_not_saved_as_user_settings():
    a = Assumptions(rates={"PLN": 1.2})
    stored = {}

    class FakeSession:
        def get(self, _model, key):
            return None

        def add(self, row):
            stored[row.key] = row.value

    a.save(FakeSession())
    assert "rates" not in stored["repair.assumptions"]


@pytest.mark.parametrize(
    ("cls", "robots", "url"),
    [
        (olx.OlxBgAdapter, "Disallow: /*?q=\nDisallow: /api/", "https://www.olx.bg/ads/q-%D0%B4%D0%B5%D0%BA/"),
        (olx.OlxPlAdapter, "Disallow: /api/", "https://www.olx.pl/oferty/q-magnetofon-kasetowy/"),
        (olx.OlxPtAdapter, "Disallow: /*?q=\nDisallow: /api/", "https://www.olx.pt/ads/q-leitor-de-cassetes/"),
    ],
)
def test_foreign_olx_searches_once_a_day_on_allowed_pages(cls, robots, url):
    adapter = cls(client=None)
    feeds = adapter.feeds()
    assert feeds and all(f.daily_only and f.max_pages == 1 for f in feeds)
    assert len({f.key for f in feeds}) == len(feeds)
    urls = [adapter.page_url(f, 1) for f in feeds]
    assert any(u.startswith(url) for u in urls), urls
    rules = RobotsRules(f"User-agent: *\n{robots}\nAllow: /", "RetroRadar")
    assert all(rules.allowed(f"{urlsplit(u).path}?{urlsplit(u).query}") for u in urls)


def test_olx_ro_keeps_its_feeds():
    feeds = olx.OlxAdapter(client=None).feeds()
    assert feeds[0].key == "olx-radio-casetofon" and not feeds[0].daily_only
    assert olx.OlxAdapter(client=None).page_url(Feed("k", "l", "/oferte/q-deck/"), 2) == (
        "https://www.olx.ro/oferte/q-deck/?search%5Border%5D=created_at:desc&page=2"
    )


def _ad(**extra) -> dict:
    return {"id": 1, "url": "https://www.olx.pl/d/oferta/x-ID1.html", "title": "Magnetofon Technics", **extra}


def test_olx_delivery_offered_is_shipping_and_no_courier_is_not_stated():
    assert olx.ad_to_raw(_ad(contact={"courier": True})).shipping_available is True
    assert olx.ad_to_raw(_ad(delivery={"rock": {"active": True}})).shipping_available is True
    assert olx.ad_to_raw(_ad(contact={"courier": False})).shipping_available is None
