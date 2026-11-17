"""Bazoš adapters (bazos.cz, bazos.sk): one parser, one adapter class per country.

Both sites serve plain HTML from per-section subdomains; all audio gear lives on `elektro.bazos.<tld>`.
robots.txt (`User-agent: *`) disallows `/search.php` (sk), `/*hledat=`, `/*order=`, `/*cenaod=`, `/*cenado=`,
`/*rubriky=`, `/*category=`, `/ad-phone.php`, `/ad-mail.php` and similar; category paths (`/hifi/`, paged as
`/hifi/40/`, `/hifi/80/` …) and path-style keyword pages (`/inzeraty/<keyword>/`) are allowed. Both list newest
first; "TOP" (paid) ads are bumped to the top with today's date, so their date is not a posting date.
Keyword pages page through a POST form, so only their first page (40 ads) is read.

The bazos.pl and bazos.at mirrors exist but are tiny (163 / 25 ads in the whole Elektro section on
2026-11-17), so they have no adapters.

Ad pages: a live ad page shows the title (`h1.nadpisdetail`), price and photos. A deleted ad answers HTTP 410
with "Inzerát je již vymazán." (cz) / "Inzerát je už vymazaný." (sk). A wrong slug answers 404 but still shows
the ad, so the status alone is not evidence. Seller name, phone and user ids appear on the pages; they are never
extracted. There is no structured shipping field.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import ClassVar
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from retroradar.models import Availability
from retroradar.sources.base import (
    AvailabilityResult,
    Feed,
    RawListing,
    SearchPage,
    SourceAdapter,
    normalize_currency,
)

PAGE_SIZE = 40
MAX_PHOTOS = 8

_ID_RE = re.compile(r"/inzerat/(\d+)/")
_DATE_RE = re.compile(r"\[(\d{1,2})\.(\d{1,2})\.\s*(\d{4})\]")
_GEO_RE = re.compile(r"maps/place/(-?\d+\.\d+),(-?\d+\.\d+)")
_DELETED = ("inzerát je již vymazán", "inzerát je už vymazaný")
# Price texts without a number. "Dohodou" = by agreement, "Nabídněte"/"Ponúknite" = make an offer.
_NEGOTIABLE = ("dohodou", "nabídněte", "ponúknite")
_SOLD_RE = re.compile(r"\b(prod[aá]no|predan[éeýyáa])\b", re.I)


# Cross-listed ads from the other country show the country name instead of a town.
_COUNTRY_PLACES = {"slovensko": "SK", "česká republika": "CZ", "česko": "CZ"}


def location_country(place: str | None, postcode: str | None) -> str | None:
    """Ads are cross-listed between bazos.cz and bazos.sk: bazos.cz shows a Slovak ad as "Slovensko 987 65",
    bazos.sk a Czech one as "Česká republika". Otherwise the postcode tells: Czech ones start with 1-7, Slovak
    ones with 0, 8 or 9."""
    country = _COUNTRY_PLACES.get((place or "").strip().lower())
    if country:
        return country
    digits = re.sub(r"\D", "", postcode or "")
    if len(digits) == 5:
        return "SK" if digits[0] in "089" else "CZ"
    return None


def _town(place: str | None) -> str | None:
    place = (place or "").strip()
    return None if place.lower() in _COUNTRY_PLACES else place or None


def _make_feeds(prefix: str, queries: list[tuple[str, str]], hifi_pages: int) -> list[Feed]:
    feeds = [Feed(f"{prefix}-hifi", "Elektro › Hifi systémy, Rádia", "/hifi/", max_pages=hifi_pages)]
    feeds += [
        Feed(f"{prefix}-q-{slug}", f"Search: {label}", f"/inzeraty/{slug}/", max_pages=1, daily_only=True)
        for slug, label in queries
    ]
    return feeds


_BRANDS = [("nakamichi", "Nakamichi"), ("akai", "Akai"), ("teac", "TEAC"), ("aiwa", "Aiwa"), ("revox", "Revox")]
CZ_FEEDS = _make_feeds(
    "bazos-cz",
    [
        ("kazetovy-magnetofon", "kazetový magnetofon"),
        ("kazetovy-deck", "kazetový deck"),
        ("kazetak", "kazeťák"),
        ("tape-deck", "tape deck"),
        ("walkman", "walkman"),
        ("minidisc", "minidisc"),
        *_BRANDS,
    ],
    hifi_pages=5,
)
SK_FEEDS = _make_feeds(
    "bazos-sk",
    [
        ("kazetovy-magnetofon", "kazetový magnetofón"),
        ("kazetovy-deck", "kazetový deck"),
        ("tape-deck", "tape deck"),
        ("walkman", "walkman"),
        ("minidisc", "minidisc"),
        *_BRANDS,
    ],
    hifi_pages=4,
)


def listing_id(url: str) -> str | None:
    m = _ID_RE.search(url)
    return m.group(1) if m else None


def _text(node) -> str | None:
    if node is None:
        return None
    return " ".join(node.text(separator=" ").split()) or None


def _lines(node) -> str | None:
    """Text with line breaks kept (descriptions use <br>), whitespace inside lines collapsed."""
    if node is None:
        return None
    lines = (" ".join(line.split()) for line in node.text().splitlines())
    return "\n".join(line for line in lines if line) or None


def parse_price(text: str | None) -> tuple[float | None, str | None, bool | None]:
    """'6 900 Kč' -> (6900, 'CZK', None); '150 €' -> (150, 'EUR', None); 'Dohodou' -> (None, None, True).

    'V textu' / 'V texte' (price is in the description) gives no price and leaves negotiability unknown.
    """
    if not text:
        return None, None, None
    t = " ".join(text.split())
    low = t.lower()
    if any(word in low for word in _NEGOTIABLE):
        return None, None, True
    if "zdarma" in low or "zadarmo" in low:
        return 0.0, None, None
    m = re.search(r"(\d[\d ]*(?:[.,]\d+)?)\s*(Kč|€|EUR|CZK)", t, re.I)
    if not m:
        return None, None, None
    number = m.group(1).replace(" ", "").replace(",", ".")
    try:
        return float(number), normalize_currency(m.group(2)), None
    except ValueError:
        return None, None, None


def parse_date(text: str | None, tz: ZoneInfo) -> datetime | None:
    """'[17.11. 2026]' (date only, local) -> local midnight in UTC."""
    m = _DATE_RE.search(text or "")
    if not m:
        return None
    day, month, year = (int(g) for g in m.groups())
    try:
        return datetime(year, month, day, tzinfo=tz).astimezone(UTC)
    except ValueError:
        return None


def _full_size(src: str) -> str:
    return re.sub(r"/img/(\d+)t/", r"/img/\1/", src.split("?", 1)[0])


def parse_search(html: str, page: int = 1, base_url: str = "", tz: ZoneInfo | None = None) -> SearchPage:
    """Parse a category page or a `/inzeraty/<keyword>/` page."""
    tz = tz or ZoneInfo("Europe/Prague")
    tree = HTMLParser(html)
    items = tree.css("div.inzeraty.inzeratyflex")
    if not items and "inzeratynadpis" not in html:
        raise ValueError("Bazos list page has no ad rows (layout changed?)")
    listings = []
    for item in items:
        link = item.css_first("h2.nadpis a")
        if link is None:
            continue
        url = urljoin(base_url + "/", link.attributes.get("href") or "")
        lid = listing_id(url)
        if not lid:
            continue
        header = item.css_first(".inzeratynadpis")
        promoted = item.css_first(".ztop") is not None
        price, currency, negotiable = parse_price(_text(item.css_first(".inzeratycena")))
        loc = item.css_first(".inzeratylok")
        place, _, postcode = (loc.text(separator="\n").strip() if loc is not None else "").partition("\n")
        place = place.strip()
        img = item.css_first("img.obrazek")
        src = img.attributes.get("src") if img is not None else None
        listings.append(
            RawListing(
                source_listing_id=lid,
                url=url,
                title=_text(link) or "",
                description=_text(item.css_first(".popis")),
                description_complete=False,  # list rows show a snippet ending in "..."
                price=price,
                currency=currency,
                negotiable=negotiable,
                city=_town(place),
                country=location_country(place, postcode),
                photos=[_full_size(src)] if src else [],
                # A TOP ad's date is its latest paid bump, not when it was posted.
                posted_at=None if promoted else parse_date(_text(header), tz),
                is_promoted=promoted,
            )
        )
    has_next = re.search(rf'href="[^"]*/{page * PAGE_SIZE}/"', html) is not None
    return SearchPage(listings, has_next)


def classify_ad(status: int, html: str, url: str, tz: ZoneInfo | None = None) -> AvailabilityResult:
    tz = tz or ZoneInfo("Europe/Prague")
    low = html.lower() if html else ""
    if any(marker in low for marker in _DELETED):
        return AvailabilityResult(Availability.REMOVED, status, f"HTTP {status}; page says the ad was deleted")
    if status == 410:
        return AvailabilityResult(Availability.REMOVED, status, "HTTP 410 Gone")
    tree = HTMLParser(html) if status in (200, 404) and html else None
    title = _text(tree.css_first("h1.nadpisdetail")) if tree is not None else None
    if not title:
        return AvailabilityResult(Availability.UNKNOWN, status, f"HTTP {status}; no ad on page")
    # The ad itself is served (deleted ads are 410 with a notice), so it is live. A 404 here only means the
    # slug in the URL is outdated; the canonical link gives the current one.
    canonical = tree.css_first('link[rel="canonical"]')
    canonical_url = canonical.attributes.get("href") if canonical is not None else None
    price = city = country = None
    currency = negotiable = None
    lat = lon = None
    for row in tree.css("td.listadvlevo tr"):
        cells = row.css("td")
        if len(cells) < 2:
            continue
        label = (_text(cells[0]) or "").rstrip(":").lower()
        if label == "cena":
            price, currency, negotiable = parse_price(_text(cells[-1]))
        elif label == "lokalita":
            links = cells[-1].css("a")
            towns = [a for a in links if "maps" not in (a.attributes.get("href") or "")]
            postcodes = [a for a in links if "maps" in (a.attributes.get("href") or "")]
            place = _text(towns[-1]) if towns else None
            country = location_country(place, _text(postcodes[0]) if postcodes else None)
            city = _town(place)
            geo = _GEO_RE.search(row.html or "")
            if geo:
                lat, lon = float(geo.group(1)), float(geo.group(2))
    photos = []
    for img in tree.css(".carousel img"):
        src = img.attributes.get("data-flickity-lazyload") or img.attributes.get("src")
        if src and src not in photos:
            photos.append(src)
    header = tree.css_first(".inzeratydetnadpis")
    promoted = header is not None and header.css_first(".ztop") is not None
    raw = RawListing(
        source_listing_id=listing_id(url) or url,
        url=canonical_url or url,
        title=title,
        description=_lines(tree.css_first(".popisdetail")),
        price=price,
        currency=currency,
        negotiable=negotiable,
        city=city,
        country=country,
        lat=lat,
        lon=lon,
        photos=photos[:MAX_PHOTOS],
        posted_at=None if promoted else parse_date(_text(header), tz),
        is_promoted=promoted,
    )
    if _SOLD_RE.search(title):
        raw.availability = Availability.SOLD
        return AvailabilityResult(Availability.SOLD, status, "ad title marked as sold", raw)
    raw.availability = Availability.VERIFIED_ACTIVE
    note = "" if status == 200 else f" (HTTP {status}: outdated slug)"
    return AvailabilityResult(
        Availability.VERIFIED_ACTIVE, status, f"ad page shows the ad (deleted ads are 410){note}", raw
    )


class _BazosAdapter(SourceAdapter):
    country: ClassVar[str]
    currency: ClassVar[str]
    tz: ClassVar[ZoneInfo]
    feed_list: ClassVar[list[Feed]]

    def feeds(self) -> list[Feed]:
        return self.feed_list

    def page_url(self, feed: Feed, page: int) -> str:
        url = f"{self.base_url}{feed.path}"
        return url if page <= 1 else f"{url}{(page - 1) * PAGE_SIZE}/"

    def fetch_page(self, feed: Feed, page: int) -> SearchPage:
        resp = self.client.get(self.page_url(feed, page))
        if resp.status_code != 200:
            raise ValueError(f"{self.key} feed {feed.key} page {page}: HTTP {resp.status_code}")
        result = parse_search(resp.text, page, self.base_url, self.tz)
        if feed.path.startswith("/inzeraty/"):
            result.has_next = False  # keyword pages page through a POST form only
        return result

    def check(self, url: str) -> AvailabilityResult:
        resp = self.client.get(url)
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("location") or ""
            if urlsplit(urljoin(url, location)).path in ("", "/"):
                return AvailabilityResult(Availability.REMOVED, resp.status_code, "ad URL redirects to the homepage")
            return AvailabilityResult(Availability.UNKNOWN, resp.status_code, f"redirected to {location}")
        return classify_ad(resp.status_code, resp.text, url, self.tz)


class BazosCzAdapter(_BazosAdapter):
    key = "bazos_cz"
    base_url = "https://elektro.bazos.cz"
    country = "CZ"
    currency = "CZK"
    tz = ZoneInfo("Europe/Prague")
    feed_list = CZ_FEEDS


class BazosSkAdapter(_BazosAdapter):
    key = "bazos_sk"
    base_url = "https://elektro.bazos.sk"
    country = "SK"
    currency = "EUR"
    tz = ZoneInfo("Europe/Bratislava")
    feed_list = SK_FEEDS
