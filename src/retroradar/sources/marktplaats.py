"""Marktplaats.nl (NL) and 2dehands.be (BE) adapters: one Adevinta platform, one parser, two sources.

Search and category pages are Next.js pages; `__NEXT_DATA__` → props.pageProps.searchRequestAndResponse holds
`listings` (30 per page), `topBlock` (paid "Topadvertentie" items, also repeated inside `listings`),
`totalResultCount` and `maxAllowedPageNumber`. Paging is a path segment: `<path>p/2/`.

Sorting: category pages without a query (`/l/<l1>/<l2>/`) come back newest-first. Query pages (`/q/<query>/`)
are relevance-sorted ("OPTIMIZED"), and the date sort exists only as a URL fragment (`#sortBy:SORT_INDEX|...`)
that the browser turns into a call to the disallowed `/lrp/api/search`; a `?sortBy=` parameter is ignored. So
the tape categories are the newest-first feeds read on every sweep, and query feeds are one relevance-sorted
page a day that catches gear filed in other categories.

Paid placements, marked `is_promoted` (kept, but they don't count as "new" for the sweep's stop logic):
`priorityProduct` TOPADVERTENTIE / DAGTOPPER (pinned to the top of the list), and Admarkt items (ids starting
with "a", trait ADMARKT_CONSOLE: commercial pay-per-click ads slotted between regular ones, Catawiki lots
among them). The list `date` ("Vandaag", "Gisteren", "14 nov 26") is the date the site sorts by, which
moves when a seller bumps an ad; ad pages carry the exact first-listed time (`stats.since`).

Ad pages (`/v/<l1>/<l2>/<id>-<slug>`) have `window.__CONFIG__ = {listing: ...}` plus a schema.org Product
whose Offer has `availability`. A removed ad answers HTTP 410 "Gone". `isReserved` ("Gereserveerd") is not
treated as active.

robots.txt (both sites, `User-agent: *`) has, among others:
    Disallow: /search?q=*            Disallow: /lrp/api/search*         Disallow: /lp/api/listings*
    Disallow: /v/*/*/m*?c=*          Disallow: /v/*/*/m*correlationId=* Disallow: /u/*/*/q/*
    Disallow: */n/*                  Disallow: /?type=*                 Disallow: /v/api/...
so only the plain paths `/l/<cat>/`, `/q/<query>/`, `.../p/<n>/` and `/v/...` ad URLs without parameters are
used. The ad pages also load an AWS WAF challenge script; a challenge served in place of the page raises
AccessBlocked.

Seller names, ids, profile links and contact data are present in the page data and deliberately not extracted.
"""

from __future__ import annotations

import html as htmllib
import json
import re
from datetime import UTC, date, datetime, timedelta
from typing import ClassVar
from urllib.parse import quote_plus, urlsplit
from zoneinfo import ZoneInfo

import httpx

from retroradar.models import Availability
from retroradar.sources.base import AvailabilityResult, Feed, RawListing, SearchPage, SourceAdapter
from retroradar.sources.http import AccessBlocked

SITE_TZ = ZoneInfo("Europe/Amsterdam")  # NL and BE share CET/CEST
CURRENCY = "EUR"
PROMOTED_PRODUCTS = {"TOPADVERTENTIE", "DAGTOPPER"}
COUNTRIES = {"nederland": "NL", "belgie": "BE", "belgië": "BE", "belgique": "BE", "deutschland": "DE"}
_MONTHS = {
    "jan": 1, "feb": 2, "mrt": 3, "mar": 3, "apr": 4, "mei": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "okt": 10, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip
_RELATIVE_DAYS = {"vandaag": 0, "gisteren": 1, "eergisteren": 2}

# Tape gear filed outside the two tape categories. NL + EN terms, then deck brands/series.
GEAR_QUERIES = [
    "cassettedeck",
    "tapedeck",
    "cassetterecorder",
    "cassettespeler",
    "walkman",
    "minidisc",
    "cassettedeck defect",
]
BRAND_QUERIES = [
    "nakamichi",
    "akai gx",
    "sony tc-k",
    "technics rs",
    "pioneer ct",
    "aiwa",
    "teac",
    "denon drm",
    "kenwood kx",
    "yamaha kx",
    "revox",
    "tandberg",
    "marantz cassette",
    "sansui cassette",
    "jvc td",
    "harman kardon cassette",
    "dual c",
]


# -- parsing ------------------------------------------------------------------------------------------------------


def next_data(html: str) -> dict | None:
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))["props"]["pageProps"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return None


def ad_config(html: str) -> dict | None:
    marker = html.find("window.__CONFIG__")
    if marker < 0:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(html[html.find("{", marker) :])
    except (ValueError, json.JSONDecodeError):
        return None
    return data.get("listing") if isinstance(data, dict) else None


def parse_price(info: dict | None) -> tuple[float | None, bool | None]:
    """(price, negotiable) from priceInfo. "Bieden"/NOTK -> (None, True); "Gratis" -> (0, None)."""
    info = info or {}
    kind = info.get("priceType")
    cents = info.get("priceCents") or 0
    if kind == "FIXED":
        return (cents / 100 if cents else None), False
    if kind == "MIN_BID":  # an asking price that buyers may bid on
        return (cents / 100 if cents else None), True
    if kind in ("FAST_BID", "NOTK", "BID"):  # "Bieden", "N.o.t.k."
        return None, True
    if kind == "FREE":
        return 0.0, None
    return None, None  # SEE_DESCRIPTION, EXCHANGE, ON_REQUEST, RESERVED, ...


def parse_delivery(value: str | None) -> bool | None:
    """Delivery attribute: 'Ophalen' (pickup) -> False; 'Verzenden' / 'Ophalen of Verzenden' -> True; absent -> None."""
    if not value:
        return None
    v = value.strip().lower()
    if "verzend" in v or "envoi" in v or "bezorg" in v:
        return True
    if v in ("ophalen", "enlèvement", "enlevement"):
        return False
    return None


def parse_date(text: str | None, now: datetime | None = None) -> datetime | None:
    """'Vandaag', 'Gisteren', 'Eergisteren', '14 nov 26' (site-local day) -> UTC midnight of that local day."""
    if not text:
        return None
    text = text.strip().lower()
    today = (now or datetime.now(UTC)).astimezone(SITE_TZ).date()
    day: date | None = None
    if text in _RELATIVE_DAYS:
        day = today - timedelta(days=_RELATIVE_DAYS[text])
    else:
        m = re.fullmatch(r"(\d{1,2})\s+([a-z]{3})[a-z]*\.?\s+'?(\d{2}|\d{4})", text)
        if m and m.group(2) in _MONTHS:
            year = int(m.group(3))
            year = year + 2000 if year < 100 else year
            try:
                day = date(year, _MONTHS[m.group(2)], int(m.group(1)))
            except ValueError:
                return None
    if day is None:
        return None
    return datetime(day.year, day.month, day.day, tzinfo=SITE_TZ).astimezone(UTC)


def _iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _country(location: dict) -> str | None:
    abbr = (location.get("countryAbbreviation") or "").strip().upper()
    if abbr:
        return abbr
    return COUNTRIES.get((location.get("countryName") or "").strip().lower())


def _coord(value) -> float | None:
    return float(value) if value not in (None, "", 0) else None


def _attr(item: dict, key: str) -> str | None:
    for attr in (item.get("extendedAttributes") or []) + (item.get("attributes") or []):
        if attr.get("key") == key:
            return attr.get("value")
    return None


def _photo(url: str | None) -> str | None:
    if not url:
        return None
    url = "https:" + url if url.startswith("//") else url
    return url.replace("$_#.", "$_85.")  # "#" is the size placeholder; 85 = XXL


def _is_admarkt(item: dict) -> bool:
    return str(item.get("itemId", "")).startswith("a") or "ADMARKT_CONSOLE" in (item.get("traits") or [])


def item_to_raw(item: dict, base_url: str, top_block: bool = False, now: datetime | None = None) -> RawListing:
    price, negotiable = parse_price(item.get("priceInfo"))
    location = item.get("location") or {}
    pictures = item.get("pictures") or []
    photos = [p.get("extraExtraLargeUrl") or _photo(p.get("url")) for p in pictures] or [
        _photo(u) for u in item.get("imageUrls") or []
    ]
    pinned = top_block or item.get("priorityProduct") in PROMOTED_PRODUCTS
    admarkt = _is_admarkt(item)
    return RawListing(
        source_listing_id=str(item["itemId"]),
        url=base_url + item["vipUrl"],
        title=(item.get("title") or "").strip(),
        description=item.get("description") or None,
        description_complete=False,  # list cards carry a ~200 character snippet
        price=price,
        currency=CURRENCY if price is not None else None,
        negotiable=negotiable,
        condition=_attr(item, "condition"),
        city=location.get("cityName") or None,
        country=_country(location),
        lat=_coord(location.get("latitude")),
        lon=_coord(location.get("longitude")),
        shipping_available=parse_delivery(_attr(item, "delivery")),
        category=str(item.get("categoryId") or "") or None,
        photos=[p for p in photos if p][:8],
        # A pinned ad shows the date of its paid bump, not of the listing.
        posted_at=None if pinned else parse_date(item.get("date"), now),
        is_business=True if admarkt else None,
        is_promoted=pinned or admarkt,
    )


def parse_search(html: str, page: int = 1, base_url: str = "", now: datetime | None = None) -> SearchPage:
    data = next_data(html)
    result = (data or {}).get("searchRequestAndResponse")
    if not result or "listings" not in result:
        raise ValueError("search page has no __NEXT_DATA__ searchRequestAndResponse (layout changed?)")
    listings: list[RawListing] = []
    seen: set[str] = set()
    for top, items in ((True, result.get("topBlock") or []), (False, result["listings"])):
        for item in items:
            if item.get("itemId") in seen or not item.get("vipUrl"):
                continue
            seen.add(item["itemId"])
            listings.append(item_to_raw(item, base_url, top_block=top, now=now))
    total = result.get("totalResultCount") or 0
    limit = ((result.get("searchRequest") or {}).get("pagination") or {}).get("limit") or 30
    max_page = result.get("maxAllowedPageNumber") or 1
    return SearchPage(listings, has_next=page < max_page and page * limit < total)


def _description(html: str) -> str | None:
    m = re.search(r'<div data-collapsable="description">(.*?)</div>', html, re.S)
    if not m:
        return None
    text = re.sub(r"<br\s*/?>", "\n", m.group(1))
    text = htmllib.unescape(re.sub(r"<[^>]+>", "", text))
    return "\n".join(line.strip() for line in text.splitlines()).strip() or None


def _offer_availability(html: str) -> str | None:
    for m in re.finditer(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S):
        try:
            ld = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(ld, dict) and ld.get("@type") == "Product":
            return str((ld.get("offers") or {}).get("availability") or "").rsplit("/", 1)[-1] or None
    return None


def ad_to_raw(ad: dict, url: str, html: str) -> RawListing:
    price, negotiable = parse_price(ad.get("priceInfo"))
    location = (ad.get("seller") or {}).get("location") or {}  # only the location is read from the seller block
    seller_type = (ad.get("seller") or {}).get("sellerType")
    delivery = ((ad.get("shippingInformation") or {}).get("deliveryType") or {}).get("attributeValueKey")
    flags = ad.get("flags") or {}
    return RawListing(
        source_listing_id=str(ad["itemId"]),
        url=url.split("?", 1)[0].split("#", 1)[0],
        title=(ad.get("title") or "").strip(),
        description=_description(html),
        price=price,
        currency=CURRENCY if price is not None else None,
        negotiable=negotiable,
        city=location.get("cityName") or None,
        country=_country(location),
        lat=_coord(location.get("latitude")),
        lon=_coord(location.get("longitude")),
        shipping_available=parse_delivery(delivery),
        category=str((ad.get("category") or {}).get("id") or "") or None,
        photos=[p for p in (_photo(u) for u in (ad.get("gallery") or {}).get("imageUrls") or []) if p][:8],
        posted_at=_iso((ad.get("stats") or {}).get("since")),
        is_business=True if flags.get("isAdmarkt") else (seller_type != "CONSUMER" if seller_type else None),
    )


def _item_id(url: str) -> str | None:
    m = re.search(r"/([am]\d+)(?:-[^/]*)?/?$", urlsplit(url).path)
    return m.group(1) if m else None


def classify_ad(status: int, html: str, url: str, location: str | None = None) -> AvailabilityResult:
    if status in (404, 410):
        return AvailabilityResult(Availability.REMOVED, status, f"HTTP {status}: the site reports the ad as gone")
    if status in (301, 302, 303, 307, 308):
        return AvailabilityResult(Availability.UNKNOWN, status, f"redirected to {location}")
    ad = ad_config(html) if status == 200 else None
    if not ad or not ad.get("itemId"):
        return AvailabilityResult(Availability.UNKNOWN, status, f"HTTP {status}; no recognizable ad data")
    wanted = _item_id(url)
    if wanted and ad["itemId"] != wanted:
        return AvailabilityResult(Availability.UNKNOWN, status, f"page shows ad {ad['itemId']}, not {wanted}")
    raw = ad_to_raw(ad, url, html)
    availability = _offer_availability(html)
    if ad.get("isReserved"):
        state, evidence = Availability.UNKNOWN, 'ad page: marked reserved ("Gereserveerd")'
    elif availability == "InStock":
        state, evidence = Availability.VERIFIED_ACTIVE, "ad page: schema.org availability InStock"
    elif availability in ("SoldOut", "Discontinued"):
        state, evidence = Availability.SOLD, f"ad page: schema.org availability {availability}"
    else:
        state, evidence = Availability.UNKNOWN, f"ad page without a clear availability ({availability})"
    if state != Availability.UNKNOWN:
        raw.availability = state
    return AvailabilityResult(state, status, evidence, raw)


# -- adapters -----------------------------------------------------------------------------------------------------


def _raise_if_challenge(url: str, resp: httpx.Response) -> None:
    """AWS WAF answers a challenge with 202/405 and a JS page; PoliteClient only knows 401/403/429/503."""
    if resp.status_code in (202, 405) and "awswaf" in resp.text[:20000].lower():
        raise AccessBlocked(url, resp.status_code, "bot challenge (AWS WAF)")


class AdevintaAdapter(SourceAdapter):
    """Shared logic; subclasses set the site constants."""

    key: ClassVar[str]
    base_url: ClassVar[str]
    country: ClassVar[str]
    category_feeds: ClassVar[list[tuple[str, str, int]]]  # (path, label, max_pages)
    queries: ClassVar[list[str]]

    def feeds(self) -> list[Feed]:
        feeds = [
            Feed(f"{self.key}-{path.strip('/').rsplit('/', 1)[-1]}", label, path, max_pages=pages)
            for path, label, pages in self.category_feeds
        ]
        for q in self.queries:
            slug = q.replace(" ", "-")
            path = f"/q/{quote_plus(q)}/"
            feeds.append(Feed(f"{self.key}-q-{slug}", f'Search "{q}"', path, max_pages=1, daily_only=True))
        return feeds

    def page_url(self, feed: Feed, page: int) -> str:
        url = f"{self.base_url}{feed.path}"
        return url if page <= 1 else f"{url}p/{page}/"

    def fetch_page(self, feed: Feed, page: int) -> SearchPage:
        url = self.page_url(feed, page)
        resp = self.client.get(url)
        _raise_if_challenge(url, resp)
        if resp.status_code != 200:
            raise ValueError(f"{self.key} feed {feed.key} page {page}: HTTP {resp.status_code}")
        return parse_search(resp.text, page, self.base_url)

    def check(self, url: str) -> AvailabilityResult:
        resp = self.client.get(url)
        _raise_if_challenge(url, resp)
        return classify_ad(resp.status_code, resp.text, url, resp.headers.get("location"))


TAPE_CATEGORIES = [
    ("/l/audio-tv-en-foto/cassettedecks/", "Cassettedecks", 4),
    ("/l/audio-tv-en-foto/walkmans-discmans-en-minidiscspelers/", "Walkmans, Discmans en Minidiscspelers", 4),
]


class MarktplaatsAdapter(AdevintaAdapter):
    key = "marktplaats"
    base_url = "https://www.marktplaats.nl"
    country = "NL"
    category_feeds = TAPE_CATEGORIES
    queries = GEAR_QUERIES + BRAND_QUERIES


class TweedehandsAdapter(AdevintaAdapter):
    key = "2dehands"
    base_url = "https://www.2dehands.be"
    country = "BE"
    category_feeds = TAPE_CATEGORIES
    # 2dehands is bilingual; French-speaking sellers write "platine cassette".
    queries = GEAR_QUERIES + ["platine cassette"] + BRAND_QUERIES
