"""Vinted.ro adapter.

Vinted pages are Next.js App Router pages: the data is streamed in `self.__next_f.push([1, "<chunk>"])` scripts
whose string chunks, joined, form the "flight" payload with plain JSON objects inside.
- catalog pages (`/catalog?...&order=newest_first`): flight `"items":{"items":[...],"pagination":{...}}`, 96 cards
  per page, capped by Vinted at 10 pages. Cards carry no location, date or description.
- item pages (`/items/<id>-<slug>`): a schema.org Product JSON-LD (name, full description, the seller's own price
  and currency, `availability`), plus flight data: gallery photos, `is_closed`, `can_buy`, `is_reserved`,
  `is_hidden`, the condition attribute and `originalAskingAmount` (price converted to RON). Unknown ids give 404.
  The upload date is only shown relatively ("acum 19 ore"), so posted_at is left empty.

The vinted.ro catalog is not Romania-only: it lists every item a Romanian account can buy, i.e. the cross-border
pool (seen 2026-11: RO, PL, CZ, HU, GR, HR, FI, ... priced in RON after conversion; no DE/FR/IT/ES/NL items).
Cards don't say where an item is, so `guess_country` marks a card foreign when its RON price is a converted one
(odd cents) or its title is written in a pool language; the item page gives the seller's own currency.
`country` is "EU" when the item is foreign but the exact country is unknown.

robots.txt (User-agent: *) disallows /checkout, /util, /apipie/, /admin_alert/new, /member/ and /inbox, and
allows the rest (`Allow: /`), so /catalog and /items pages, including `order=newest_first`, may be fetched.
The /api/v2 endpoints, session cookies and CSRF tokens are never used. DataDome answers a challenge with 403,
which PoliteClient raises as AccessBlocked. Seller names, ids, avatars and "last seen" data are never extracted.
Vinted always ships (shipping_available=True).
"""

from __future__ import annotations

import json
import re
from urllib.parse import quote

from retroradar.models import Availability
from retroradar.sources.base import (
    AvailabilityResult,
    Feed,
    RawListing,
    SearchPage,
    SourceAdapter,
    normalize_currency,
)

BASE_URL = "https://www.vinted.ro"
NEWEST = "order=newest_first"
TAPE_CATEGORIES = {
    3703: "Casete și casetofoane",  # home cassette decks and reel-to-reels
    3690: "Casetofoane portabile",  # walkmans
    3705: "MiniDisc playere și înregistratoare",
    3691: "MiniDisc playere portabile",
}
AUDIO_CATEGORY = 3566  # "Audio, căști și hi-fi": brand queries stay inside it (clothing shares brand names)

CATEGORY_FEEDS = [
    Feed(
        "vinted-tape-minidisc",
        "Casetofoane, deck-uri & MiniDisc",
        "/catalog?" + "&".join(f"catalog%5B%5D={c}" for c in TAPE_CATEGORIES),
        max_pages=5,
    ),
]

# Daily, one page each: catch items filed outside the tape/MiniDisc categories.
WORD_QUERIES = ["casetofon", "magnetofon", "tape deck", "cassette deck", "walkman", "minidisc", "kasetowy"]
BRAND_QUERIES = [
    "nakamichi",
    "akai",
    "sony tc-k",
    "technics rs",
    "pioneer ct",
    "aiwa",
    "teac",
    "denon",
    "kenwood",
    "yamaha kx",
    "revox",
    "tandberg",
    "marantz",
    "sansui",
    "jvc",
    "harman kardon",
    "dual",
]

PUSH_RE = re.compile(r"self\.__next_f\.push\((\[.*?\])\)</script>", re.S)
LD_RE = re.compile(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', re.S)
ITEM_ID_RE = re.compile(r"/items/(\d+)")

# Seller currency -> country. Only Romania uses RON; EUR covers several pool countries.
CURRENCY_COUNTRY = {"RON": None, "PLN": "PL", "CZK": "CZ", "HUF": "HU", "SEK": "SE", "DKK": "DK"}
GREEK_RE = re.compile("[Ͱ-Ͽ]")
LETTER_COUNTRY = [("PL", set("łąęśźżń")), ("CZ", set("řěů")), ("HU", set("őű"))]
FOREIGN_LETTERS = set("áéíóúýčšžćđ")  # not Romanian; ö/ü/ä left out because German brand names use them
FOREIGN_WORD_RE = re.compile(r"[a-z](?:sz|cz)|(?:sz|cz)[a-z]|\b(?:kasetow|kazet|odtwarz|przeno|sprawn)", re.I)


def _query_feed(q: str, category: int | None = None) -> Feed:
    path = f"/catalog?search_text={quote(q)}"
    if category:
        path += f"&catalog%5B%5D={category}"
    return Feed(f"vinted-q-{q.replace(' ', '-')}", f'Search "{q}"', path, max_pages=1, daily_only=True)


def flight_data(html: str) -> str:
    """Join the Next.js flight chunks into one string."""
    parts = []
    for m in PUSH_RE.finditer(html):
        try:
            arr = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        if len(arr) > 1 and isinstance(arr[1], str):
            parts.append(arr[1])
    return "".join(parts)


def _json_at(text: str, marker: str) -> object | None:
    """Decode the JSON value that follows `marker`."""
    i = text.find(marker)
    if i < 0:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(text, i + len(marker))
    except json.JSONDecodeError:
        return None
    return value


def _float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def guess_country(title: str, price_ron: float | None = None) -> str | None:
    """Best guess for a catalog card: None = Romania, an ISO code, or "EU" (foreign, country unknown)."""
    if GREEK_RE.search(title):
        return "GR"
    letters = set(title.lower())
    for country, marks in LETTER_COUNTRY:
        if letters & marks:
            return country
    converted = price_ron is not None and round(price_ron * 100) % 100 not in (0, 50, 90, 99)
    if converted or letters & FOREIGN_LETTERS or FOREIGN_WORD_RE.search(title):
        return "EU"
    return None


def _country_from_currency(seller_currency: str | None, title: str) -> str | None:
    if seller_currency in CURRENCY_COUNTRY:
        return CURRENCY_COUNTRY[seller_currency]
    return guess_country(title) or "EU"


def _condition(second_line: str | None) -> str | None:
    # "Foarte bună", or "Mărime universală · Foarte bună" for sized items: the condition comes last.
    if not second_line:
        return None
    return second_line.split("·")[-1].strip() or None


def card_to_raw(card: dict) -> RawListing:
    item = card.get("productItem") or card
    price = item.get("price") or {}
    amount = _float(price.get("amount"))
    title = (item.get("title") or "").strip()
    return RawListing(
        source_listing_id=str(item["id"]),
        url=BASE_URL + item["url"].split("?")[0],
        title=title,
        price=amount,
        currency=normalize_currency(price.get("currencyCode")),
        condition=_condition((item.get("itemBox") or {}).get("secondLine")),
        country=guess_country(title, amount),
        shipping_available=True,
        photos=[p["url"] for p in item.get("photos") or [] if p.get("url")][:8],
        is_business=(item.get("user") or {}).get("isBusiness"),
        is_promoted=bool(item.get("isPromoted")),
    )


def parse_search(html: str, page: int = 1) -> SearchPage:
    flight = flight_data(html)
    start = flight.find('"items":{"items":[')
    container = _json_at(flight[start:], '"items":') if start >= 0 else None
    if not isinstance(container, dict) or "items" not in container:
        raise ValueError("Vinted catalog page has no flight items data (layout changed?)")
    listings = [card_to_raw(card) for card in container["items"] if (card.get("productItem") or card).get("url")]
    total_pages = (container.get("pagination") or {}).get("total_pages") or 1
    return SearchPage(listings, has_next=page < total_pages)


def _product_ld(html: str) -> dict:
    for m in LD_RE.finditer(html):
        try:
            ld = json.loads(m.group(1), strict=False)
        except json.JSONDecodeError:
            continue
        if isinstance(ld, dict) and ld.get("@type") == "Product":
            return ld
    return {}


def _flags(flight: str, name: str) -> set[bool]:
    return {v == "true" for v in re.findall(rf'"{name}":(true|false)', flight)}


def item_to_raw(item_id: str, url: str, ld: dict, flight: str) -> RawListing:
    offer = ld.get("offers") or {}
    title = (ld.get("name") or "").strip()
    asking = _json_at(flight, '"originalAskingAmount":') or {}
    seller_asking = _json_at(flight, '"sellerOriginalAskingAmount":') or {}
    seller_currency = normalize_currency(seller_asking.get("currencyCode") or offer.get("priceCurrency"))
    if asking.get("amount"):
        price, currency = _float(asking["amount"]), normalize_currency(asking.get("currencyCode"))
    else:
        price, currency = _float(offer.get("price")), normalize_currency(offer.get("priceCurrency"))
    photos = _json_at(flight, f'"item_id":"{item_id}","photos":') or []
    urls = [p["url"] for p in photos if isinstance(p, dict) and p.get("url")]
    if not urls and ld.get("image"):
        urls = [ld["image"]]
    condition = re.search(r'\{"code":"status","data":\{[^{}]*?"value":"([^"]*)"', flight)
    category = re.search(r'"catalog_id":"(\d+)"', flight)
    business = re.search(r'"business":(true|false)', flight)
    return RawListing(
        source_listing_id=item_id,
        url=url.split("?")[0],
        title=title,
        description=ld.get("description") or None,
        price=price,
        currency=currency,
        condition=condition.group(1) if condition else None,
        country=_country_from_currency(seller_currency, title),
        shipping_available=True,
        category=category.group(1) if category else None,
        photos=urls[:8],
        is_business=business.group(1) == "true" if business else None,
    )


def classify_ad(status: int, html: str, url: str, location: str | None = None) -> AvailabilityResult:
    if status in (404, 410):
        return AvailabilityResult(Availability.REMOVED, status, f"HTTP {status}; Vinted reports the item as not found")
    if status in (301, 302, 307, 308):
        return AvailabilityResult(Availability.UNKNOWN, status, f"redirected to {location}")
    if status != 200:
        return AvailabilityResult(Availability.UNKNOWN, status, f"HTTP {status}")
    ld = _product_ld(html)
    flight = flight_data(html)
    m = ITEM_ID_RE.search(url) or ITEM_ID_RE.search((ld.get("offers") or {}).get("url") or "")
    if not ld or not m:
        return AvailabilityResult(Availability.UNKNOWN, status, "HTTP 200; no recognizable item data")
    raw = item_to_raw(m.group(1), url, ld, flight)
    ld_state = str((ld.get("offers") or {}).get("availability", "")).rsplit("/", 1)[-1]
    closed = _flags(flight, "is_closed") | _flags(flight, "isClosed")
    can_buy, reserved, hidden = _flags(flight, "can_buy"), _flags(flight, "is_reserved"), _flags(flight, "is_hidden")
    if True in closed:
        state, evidence = Availability.SOLD, "item page: is_closed=true"
    elif True in reserved:
        state, evidence = Availability.UNKNOWN, "item page: reserved for a buyer"
    elif True in hidden:
        state, evidence = Availability.UNKNOWN, "item page: hidden by the seller"
    elif ld_state in ("SoldOut", "OutOfStock"):
        state, evidence = Availability.SOLD, f"item page: schema.org availability {ld_state}"
    elif ld_state == "InStock" and closed == {False} and can_buy == {True}:
        state, evidence = Availability.VERIFIED_ACTIVE, "item page: schema.org InStock, is_closed=false, can_buy=true"
    else:
        state = Availability.UNKNOWN
        evidence = f"item page: availability {ld_state or '?'}, is_closed={closed or '?'}, can_buy={can_buy or '?'}"
    raw.availability = state
    return AvailabilityResult(state, status, evidence, raw)


class VintedAdapter(SourceAdapter):
    key = "vinted"
    base_url = BASE_URL

    def feeds(self) -> list[Feed]:
        return (
            CATEGORY_FEEDS
            + [_query_feed(q) for q in WORD_QUERIES]
            + [_query_feed(q, AUDIO_CATEGORY) for q in BRAND_QUERIES]
        )

    def page_url(self, feed: Feed, page: int) -> str:
        url = f"{BASE_URL}{feed.path}&{NEWEST}"
        return url if page <= 1 else f"{url}&page={page}"

    def fetch_page(self, feed: Feed, page: int) -> SearchPage:
        resp = self.client.get(self.page_url(feed, page))
        if resp.status_code != 200:
            raise ValueError(f"Vinted feed {feed.key} page {page}: HTTP {resp.status_code}")
        return parse_search(resp.text, page)

    def check(self, url: str) -> AvailabilityResult:
        resp = self.client.get(url)
        return classify_ad(resp.status_code, resp.text, url, resp.headers.get("location"))
