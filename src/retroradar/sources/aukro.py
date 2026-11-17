"""Aukro.cz adapter (CZ, CZK): auctions and buy-now offers, sellers from CZ, SK and HU.

The site is server-rendered Angular. Every page carries `<script id="ng-state" type="application/json">`, whose
`aukCache` holds the backend responses the server used to render it, keyed by request:
- search/category pages: the key containing "searchItemsCommon" → {"b": {"content": [...], "page": {number,
  totalPages}}}, 60 offers per page. Each offer has itemId, itemName, seoUrl, price (current bid for auctions,
  fixed price for buy-now), priceWithShipping (price plus the cheapest delivery), freeShipping, personalPickup,
  startingTime/endingTime, attributes ("Stav zboží" = condition), location and the seller's
  `registrationDomain` (CZ/SK/HU). Empty searches add unrelated `fallbackItems`, which are ignored.
- ad pages (`/<seo-url>-<itemId>`): the key containing "offerDetail" → offer with `state` ("ACTIVE"),
  endingTime, soldQuantity, descriptionStripped, images and `shippingOptions` (each with `personalPickup`).
Nothing here calls the backend API; only the HTML pages are fetched. An unknown or deleted offer answers
301 → /404.

robots.txt (`User-agent: *`) disallows only account/checkout/listing-tool paths (/registrace*, /kosik*,
/zaplatit*, /vystavit*, /zacit-konverzaci/, ...) and the promo lists /nove-nabidky, /zhave-aukce,
/premiove-nabidky, /specialni-od-1kc (each with parameters only); search (/vysledky-vyhledavani), category pages
and offer pages are allowed, including `sort`. A separate group disallows everything for "ClaudeBot"
(Anthropic's crawler), which is not this client's user agent.

Feeds: the "Kazetové magnetofony" category sorted by start time (`sort=startingTime:DESC`, newest first) on every
sweep, plus daily one-page searches, also newest first. Popular keywords ("walkman", "tape deck", "revox",
...) answer the search URL with a 301 to a landing page `/lp/<slug>` that takes the same sort/page parameters and
carries the same data (`/lp/` is not disallowed); fetch_page follows that one redirect, costing one extra request
per such query (5 of 15 today: tape deck, walkman, minidisc, revox, aiwa).

Seller logins, ids and names are in the page data and never extracted; `registrationDomain` is used only as the
listing's country.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from urllib.parse import quote, urljoin, urlsplit

from retroradar.models import Availability
from retroradar.sources.base import (
    AvailabilityResult,
    Feed,
    RawListing,
    SearchPage,
    SourceAdapter,
    normalize_currency,
)

BASE_URL = "https://aukro.cz"
NEWEST = "sort=startingTime:DESC"
CONDITION_ATTRIBUTE = 48  # "Stav zboží"

CATEGORY_FEEDS = [
    Feed("aukro-kazetove-magnetofony", "Elektro › Hi-Fi › Kazetové magnetofony", "/kazetove-magnetofony", max_pages=3),
]
DAILY_QUERIES = [
    "kazetový deck",
    "kazetový přehrávač",
    "tape deck",
    "walkman",
    "minidisc",
    "nakamichi",
    "revox",
    "tandberg",
    "teac",
    "aiwa",
    "akai gx",
    "sony tc",
    "technics rs",
    "pioneer ct",
    "denon drm",
]

_STATE_RE = re.compile(r'<script id="ng-state" type="application/json">(.*?)</script>', re.S)
_ID_RE = re.compile(r"-(\d{6,})/?$")


def ng_cache(html: str) -> dict | None:
    m = _STATE_RE.search(html)
    if not m:
        return None
    try:
        return json.loads(m.group(1)).get("aukCache")
    except (json.JSONDecodeError, AttributeError):
        return None


def _cached(cache: dict, marker: str) -> dict | None:
    for key, value in cache.items():
        if marker in key and isinstance(value, dict) and isinstance(value.get("b"), dict):
            return value["b"]
    return None


def listing_id(url: str) -> str | None:
    m = _ID_RE.search(urlsplit(url).path)
    return m.group(1) if m else None


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).astimezone(UTC)
    except ValueError:
        return None


def _amount(money: dict | None) -> float | None:
    value = (money or {}).get("amount")
    return float(value) if isinstance(value, int | float) else None


def _condition(attributes: list | None) -> str | None:
    return next(
        (a.get("attributeValue") for a in attributes or [] if a.get("attributeId") == CONDITION_ATTRIBUTE), None
    )


def _country(seller: dict | None) -> str | None:
    domain = str((seller or {}).get("registrationDomain") or "").upper()
    return domain if re.fullmatch(r"[A-Z]{2}", domain) else None


def _large(url: str) -> str:
    return url.replace("/thumbnail/", "/730x548/")


def item_to_raw(item: dict) -> RawListing:
    price = _amount(item.get("price"))
    with_shipping = _amount(item.get("priceWithShipping"))
    ships = item.get("freeShipping") is True or (
        price is not None and with_shipping is not None and with_shipping > price
    )
    category = (item.get("categoryPath") or [{}])[-1]
    image = item.get("titleImageUrl") or (item.get("titleImage") or {}).get("url")
    return RawListing(
        source_listing_id=str(item["itemId"]),
        url=f"{BASE_URL}/{item.get('seoUrl') or 'x'}-{item['itemId']}",
        title=(item.get("itemName") or "").strip(),
        description_complete=False,  # search results carry no description
        price=price,
        currency=normalize_currency((item.get("price") or {}).get("currency")),
        condition=_condition(item.get("attributes")),
        city=(item.get("location") or "").strip() or None,
        country=_country(item.get("seller")),
        # Delivery cost above the item price means a shipping method exists. Equal prices may be free
        # shipping or pickup only; that is settled on the ad page.
        shipping_available=True if ships else None,
        category=category.get("name"),
        photos=[_large(image)] if image else [],
        posted_at=_dt(item.get("startingTime")),
        valid_to=_dt(item.get("endingTime")),
        is_business=(item.get("seller") or {}).get("companyAccount"),
    )


def parse_search(html: str, page: int = 1) -> SearchPage:
    cache = ng_cache(html)
    result = _cached(cache, "searchItemsCommon") if cache else None
    if result is None or "content" not in result:
        raise ValueError("Aukro page has no searchItemsCommon data in ng-state (layout changed?)")
    listings = [item_to_raw(i) for i in result["content"] if i.get("itemId")]
    paging = result.get("page") or {}
    has_next = page < (paging.get("totalPages") or 1)
    return SearchPage(listings, has_next)


def _shipping(options: list | None) -> bool | None:
    if not options:
        return None
    return any(not o.get("personalPickup") for o in options)


def offer_to_raw(offer: dict, url: str) -> RawListing:
    images = offer.get("images") or {}
    photos = [i["url"] for i in images.get("large") or images.get("original") or [] if i.get("url")]
    buy_now = offer.get("itemType") == "BUYNOW"
    money = offer.get("buyNowPrice") if buy_now else offer.get("price")
    return RawListing(
        source_listing_id=str(offer.get("itemId") or listing_id(url) or url),
        url=url,
        title=(offer.get("name") or "").strip(),
        description=offer.get("descriptionStripped") or None,
        price=_amount(money),
        currency=normalize_currency((money or {}).get("currency")),
        condition=_condition(offer.get("attributes")),
        city=(offer.get("itemLocation") or "").split(",", 1)[0].strip() or None,
        country=_country(offer.get("seller")),
        shipping_available=_shipping(offer.get("shippingOptions")),
        category=((offer.get("category") or [{}])[-1]).get("name"),
        photos=photos[:8],
        posted_at=_dt(offer.get("startingTime")),
        valid_to=_dt(offer.get("endingTime")),
        is_business=(offer.get("seller") or {}).get("companyAccount"),
    )


def classify_ad(
    status: int, html: str, url: str, location: str | None = None, now: datetime | None = None
) -> AvailabilityResult:
    if status in (301, 302, 307, 308):
        if location and urlsplit(location).path.rstrip("/") == "/404":
            return AvailabilityResult(Availability.REMOVED, status, "offer URL redirects to /404")
        return AvailabilityResult(Availability.UNKNOWN, status, f"redirected to {location}")
    if status in (404, 410):
        return AvailabilityResult(Availability.REMOVED, status, f"HTTP {status}")
    cache = ng_cache(html) if status == 200 else None
    offer = _cached(cache, "offerDetail") if cache else None
    if not offer:
        return AvailabilityResult(Availability.UNKNOWN, status, f"HTTP {status}; no offer data on page")
    raw = offer_to_raw(offer, url)
    now = now or datetime.now(UTC)
    state_name, ends, sold = offer.get("state"), raw.valid_to, offer.get("soldQuantity") or 0
    if state_name == "ACTIVE" and not offer.get("itemArchived") and ends and ends > now:
        state = Availability.VERIFIED_ACTIVE
    elif state_name != "ACTIVE" or (ends and ends <= now):
        if sold > 0:
            state = Availability.SOLD
        elif ends and ends <= now:
            state = Availability.EXPIRED
        else:
            state = Availability.UNKNOWN
    else:
        state = Availability.UNKNOWN
    ending = f"ends {ends:%Y-%m-%d %H:%M} UTC" if ends else "no end time"
    evidence = f"offer page: state {state_name}, {ending}, sold {sold}"
    raw.availability = state
    return AvailabilityResult(state, status, evidence, raw)


def _query_feed(q: str) -> Feed:
    slug = re.sub(r"[^a-z0-9]+", "-", q.lower().translate(str.maketrans("ýřáíéěčšžůú", "yraieecszuu"))).strip("-")
    return Feed(f"aukro-q-{slug}", f'Search "{q}"', f"/vysledky-vyhledavani?text={quote(q)}", 1, daily_only=True)


class AukroAdapter(SourceAdapter):
    key = "aukro"
    base_url = BASE_URL
    country = "CZ"

    def feeds(self) -> list[Feed]:
        return CATEGORY_FEEDS + [_query_feed(q) for q in DAILY_QUERIES]

    @staticmethod
    def _paged(url: str, page: int) -> str:
        url = f"{url}{'&' if '?' in url else '?'}{NEWEST}"
        return url if page <= 1 else f"{url}&page={page}"

    def page_url(self, feed: Feed, page: int) -> str:
        return self._paged(f"{BASE_URL}{feed.path}", page)

    def fetch_page(self, feed: Feed, page: int) -> SearchPage:
        url = self.page_url(feed, page)
        resp = self.client.get(url)
        if resp.status_code in (301, 302, 307, 308):
            target = urlsplit(urljoin(url, resp.headers.get("location") or ""))
            if target.netloc == urlsplit(BASE_URL).netloc and target.path.startswith("/lp/"):
                resp = self.client.get(self._paged(f"{BASE_URL}{target.path}", page))
        if resp.status_code != 200:
            raise ValueError(f"Aukro feed {feed.key} page {page}: HTTP {resp.status_code}")
        return parse_search(resp.text, page)

    def check(self, url: str) -> AvailabilityResult:
        resp = self.client.get(url)
        return classify_ad(resp.status_code, resp.text, url, resp.headers.get("location"))
