"""DBA.dk (DK) and Tori.fi (FI) adapters: one Vend "recommerce" platform, one parser, two sources.

Search pages (`/recommerce/forsale/search?q=...`) embed the result as base64 JSON in
`<script type="application/json" data-react-query-state>`: the query whose data has `docs` holds the ads
(~50 per page) and `metadata.paging` ({current, last}). Each doc has id, heading, price {amount, currency_code},
location, coordinates, image_urls, `timestamp` (ms, UTC) and `flags`: "shipping_exists" (the seller ships
through the platform's "Fiks færdig" / "ToriDiili"), "private" / "retailer". The docs carry no description.

Ad pages (`/recommerce/forsale/item/<id>`) have `window.__staticRouterHydrationData = JSON.parse("...")`, whose
loaderData["item-recommerce"] holds `itemData` (description, extras such as condition, images, location,
`disposed` = sold, `meta.isInactive`) and `transactableData.transactable` (shipping through the platform), plus a
schema.org Product/Offer with `availability`. Unknown or deleted ads answer HTTP 404.

Sorting: robots.txt (both sites, `User-agent: *`) has
    Disallow: /*?sort=      Disallow: /*&sort=
    Disallow: /map?* /profile* /contact* /report* /favorite-frontend-api/* /recommerce/buy/new ...
so no sort parameter is ever sent and search pages come in the default relevance order. The "published today"
filter (`published=1`, not a sort) is allowed, but a 07:00 sweep would only see ads posted since midnight, so it
is not used either. Instead the query feeds are daily, one page each (two for the main local term); most tape
queries return fewer than 60 hits on DBA, and Tori's relevance order puts recent ads first. `trade_type=1`
(for sale) keeps "wanted" ads out.

Blocket.se runs the same platform but is NOT automated: its robots.txt opens with "Crawling blocket.se is
prohibited unless you have written permission" (automated use of the content needs Blocket's prior written
consent), even though its machine-readable rules mirror the ones above.

Owner ids, retailer organisation names and contact links are present in the page data and never extracted.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import unicodedata
from datetime import UTC, datetime
from typing import ClassVar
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

SEARCH_PATH = "/recommerce/forsale/search"
ITEM_PATH = "/recommerce/forsale/item/"
FOR_SALE = "trade_type=1"

_QUERY_STATE_RE = re.compile(r'<script type="application/json" data-react-query-state>(.*?)</script>', re.S)
_HYDRATION_MARKER = "window.__staticRouterHydrationData = JSON.parse("
_LD_RE = re.compile(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', re.S)
_ID_RE = re.compile(r"/item/(\d+)")


# -- search pages -------------------------------------------------------------------------------------------------


def search_result(html: str) -> dict | None:
    """The decoded search response (docs + metadata) from the page's react-query state."""
    m = _QUERY_STATE_RE.search(html)
    if not m:
        return None
    try:
        state = json.loads(base64.b64decode(m.group(1).strip()))
    except (binascii.Error, ValueError):
        return None
    for query in state.get("queries") or []:
        data = (query.get("state") or {}).get("data")
        if isinstance(data, dict) and "docs" in data and "metadata" in data:
            return data
    return None


def _ms(value) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(value) / 1000, UTC)
    except (TypeError, ValueError, OverflowError):
        return None


def _city(location: str | None) -> str | None:
    # DBA: "Esbjerg", "København K"; Tori: "Reijola, Joensuu" (district, town).
    return location.rsplit(",", 1)[-1].strip() or None if location else None


def doc_to_raw(doc: dict, base_url: str) -> RawListing:
    price = doc.get("price") or {}
    coords = doc.get("coordinates") or {}
    flags = set(doc.get("flags") or [])
    photos = doc.get("image_urls") or ([doc["image"]["url"]] if (doc.get("image") or {}).get("url") else [])
    amount = price.get("amount")
    return RawListing(
        source_listing_id=str(doc["id"]),
        url=doc.get("canonical_url") or f"{base_url}{ITEM_PATH}{doc['id']}",
        title=(doc.get("heading") or "").strip(),
        description=None,
        description_complete=False,  # search docs have no description; the ad page fills it in
        price=float(amount) if amount is not None else None,
        currency=normalize_currency(price.get("currency_code")),
        city=_city(doc.get("location")),
        lat=coords.get("lat"),
        lon=coords.get("lon"),
        shipping_available=True if "shipping_exists" in flags else None,
        photos=photos[:8],
        posted_at=_ms(doc.get("timestamp")),
        is_business=True if "retailer" in flags else (False if "private" in flags else None),
    )


def parse_search(html: str, page: int = 1, base_url: str = "") -> SearchPage:
    result = search_result(html)
    if result is None:
        raise ValueError("recommerce search page has no react-query search result (layout changed?)")
    listings = [doc_to_raw(d, base_url) for d in result["docs"] if d.get("type", "bap") == "bap" and d.get("id")]
    paging = (result.get("metadata") or {}).get("paging") or {}
    has_next = (paging.get("current") or page) < (paging.get("last") or 1)
    return SearchPage(listings, has_next)


# -- ad pages -----------------------------------------------------------------------------------------------------


def item_page_data(html: str) -> dict | None:
    """loaderData["item-recommerce"] from the ad page's router hydration data."""
    start = html.find(_HYDRATION_MARKER)
    if start < 0:
        return None
    try:
        literal, _ = json.JSONDecoder().raw_decode(html[start + len(_HYDRATION_MARKER) :])
        data = json.loads(literal)
        return data["loaderData"]["item-recommerce"]
    except (ValueError, KeyError, TypeError):
        return None


def _product_ld(html: str) -> dict:
    for m in _LD_RE.finditer(html):
        try:
            ld = json.loads(m.group(1), strict=False)
        except json.JSONDecodeError:
            continue
        if isinstance(ld, dict) and ld.get("@type") == "Product":
            return ld
    return {}


def listing_id(url: str) -> str | None:
    m = _ID_RE.search(url)
    return m.group(1) if m else None


def _extra(item: dict, key: str) -> str | None:
    return next((e.get("value") for e in item.get("extras") or [] if e.get("id") == key), None)


def item_to_raw(page: dict, url: str, offer: dict | None = None) -> RawListing:
    item = page["itemData"]
    location = item.get("location") or {}
    position = location.get("position") or {}
    price = item.get("price")
    postal = location.get("postalName") or ""
    return RawListing(
        source_listing_id=str((item.get("meta") or {}).get("adId") or listing_id(url) or url),
        url=url,
        title=(item.get("title") or "").strip(),
        description=item.get("description") or None,
        price=float(price) if isinstance(price, int | float) else None,
        currency=normalize_currency((offer or {}).get("priceCurrency")),
        condition=_extra(item, "condition"),
        # Tori: "Joensuu, Reijola, Pohjois-Karjala" (town first); DBA: "Esbjerg".
        city=postal.split(",", 1)[0].strip() or None,
        country=location.get("countryCode") or None,
        lat=position.get("lat"),
        lon=position.get("lng"),
        shipping_available=True if (page.get("transactableData") or {}).get("transactable") else None,
        category=(item.get("category") or {}).get("value"),
        photos=[i["uri"] for i in item.get("images") or [] if i.get("uri")][:8],
    )


def classify_ad(status: int, html: str, url: str) -> AvailabilityResult:
    if status in (404, 410):
        return AvailabilityResult(Availability.REMOVED, status, f"HTTP {status}; ad page not found")
    page = item_page_data(html) if status == 200 else None
    if not page or not page.get("itemData"):
        return AvailabilityResult(Availability.UNKNOWN, status, f"HTTP {status}; no ad data on page")
    offer = _product_ld(html).get("offers") or {}
    raw = item_to_raw(page, url, offer)
    item = page["itemData"]
    disposed, inactive = item.get("disposed"), (item.get("meta") or {}).get("isInactive")
    availability = str(offer.get("availability", "")).rsplit("/", 1)[-1] or None
    if disposed is True or availability == "SoldOut":
        state, evidence = Availability.SOLD, f"ad page: marked sold (disposed={disposed}, schema.org {availability})"
    elif inactive is True:
        state, evidence = Availability.REMOVED, "ad page: ad is inactive"
    elif disposed is False and inactive is False and availability == "InStock":
        state, evidence = Availability.VERIFIED_ACTIVE, "ad page: not disposed, not inactive, schema.org InStock"
    else:
        state, evidence = Availability.UNKNOWN, f"ad page: disposed={disposed}, inactive={inactive}, {availability}"
    raw.availability = state
    return AvailabilityResult(state, status, evidence, raw)


# -- adapters -----------------------------------------------------------------------------------------------------

ENGLISH_GEAR = ["tape deck", "cassette deck", "walkman", "minidisc"]
PLAIN_BRANDS = ["nakamichi", "revox", "tandberg", "teac", "aiwa"]
# Brands that make everything: pair them with the local word for a cassette deck.
MIXED_BRANDS = ["akai", "sony", "technics", "pioneer", "denon"]


def _slug(q: str) -> str:
    ascii_q = unicodedata.normalize("NFKD", q.replace("ø", "o").replace("æ", "ae")).encode("ascii", "ignore").decode()
    return ascii_q.replace(" ", "-")


class RecommerceAdapter(SourceAdapter):
    """Shared logic; subclasses set the site constants."""

    key: ClassVar[str]
    base_url: ClassVar[str]
    country: ClassVar[str]
    currency: ClassVar[str]
    deck_word: ClassVar[str]  # main local term, read two pages deep
    local_terms: ClassVar[list[str]]

    def queries(self) -> list[str]:
        return (
            [self.deck_word, *self.local_terms, *ENGLISH_GEAR, *PLAIN_BRANDS]
            + [f"{b} {self.deck_word}" for b in MIXED_BRANDS]
        )  # fmt: skip

    def feeds(self) -> list[Feed]:
        return [
            Feed(
                f"{self.key}-q-{_slug(q)}",
                f'Search "{q}"',
                f"{SEARCH_PATH}?q={quote(q)}&{FOR_SALE}",
                max_pages=2 if q == self.deck_word else 1,
                daily_only=True,
            )
            for q in self.queries()
        ]

    def page_url(self, feed: Feed, page: int) -> str:
        url = f"{self.base_url}{feed.path}"
        return url if page <= 1 else f"{url}&page={page}"

    def fetch_page(self, feed: Feed, page: int) -> SearchPage:
        resp = self.client.get(self.page_url(feed, page))
        if resp.status_code != 200:
            raise ValueError(f"{self.key} feed {feed.key} page {page}: HTTP {resp.status_code}")
        return parse_search(resp.text, page, self.base_url)

    def check(self, url: str) -> AvailabilityResult:
        resp = self.client.get(url)
        if resp.status_code in (301, 302, 307, 308):
            return AvailabilityResult(
                Availability.UNKNOWN, resp.status_code, f"redirected to {resp.headers.get('location')}"
            )
        return classify_ad(resp.status_code, resp.text, url)


class DbaAdapter(RecommerceAdapter):
    key = "dba"
    base_url = "https://www.dba.dk"
    country = "DK"
    currency = "DKK"
    deck_word = "kassettedeck"
    local_terms = ["kassettebåndoptager"]


class ToriAdapter(RecommerceAdapter):
    key = "tori"
    base_url = "https://www.tori.fi"
    country = "FI"
    currency = "EUR"
    deck_word = "kasettidekki"
    local_terms = ["kasettisoitin"]
