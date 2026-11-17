"""Bolha.com adapter (SI, EUR). Category feeds only.

Bolha runs on the same platform as Njuškalo.hr (both Styria). Njuškalo is not automated: on 2026-11-17 even
its robots.txt answered with a 302 to Radware/ShieldSquare's validate.perfdrive.com ("ssk=block@njuskalo.hr").

robots.txt (`User-agent: *`) disallows, among others:
    Disallow: /search           Disallow: /hitro-iskanje      Disallow: /brza-pretraga
    Disallow: /*ctl=browse_ads  Disallow: /*ctl=contact       Disallow: /*ctl=seller_contact
    Disallow: /papi/            Disallow: /ccap               Disallow: /image-w620 (and other image sizes)
Keyword search is therefore off limits (the old `/?ctl=search_ads&keywords=` URL just 301s to `/search/`), and
only the plain category paths and ad pages (`/<category>/<slug>-oglas-<id>`) are read. A stricter group for AI
crawlers (GPTBot, ClaudeBot, ...) also disallows `/*-oglas-`; it does not name this client's user agent.

Category pages embed `window.__INITIAL_STATE__ = {...}`; browseListingsStore.pageData holds `regularListings`
(newest first: `fields.sort == "new"`), the paid `promotedListings` / `superVauListings` / `userPromotedListings`,
and `totalPageCount`. Each listing has id, title, url, priceFormatted ("1.000 €", "59,90 €"), condition
("rabljeno", "novo", "poškodovano/pokvarjeno"), location ("Šmarje - Sap - Grosuplje"), createdAt (UTC),
`isOnlinePaymentEnabled` (Bolha's "Brez skrbi" escrow with delivery) and an `owner` block that is never read.

Ad pages have listingDetailStore.pageData.listing (state "ACTIVE", expiresAt, price) and a schema.org
Product/Offer; an unknown ad answers HTTP 404 with `main.error.code == 404`. The pages also load ShieldSquare's
script; a block shows up as a redirect to perfdrive.com, which is raised as AccessBlocked.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from retroradar.models import Availability
from retroradar.sources.base import AvailabilityResult, Feed, RawListing, SearchPage, SourceAdapter
from retroradar.sources.http import AccessBlocked

BASE_URL = "https://www.bolha.com"
CURRENCY = "EUR"
FEEDS = [
    Feed(
        "bolha-kasetna-komponenta",
        "Hi-Fi komponente › Kasetna komponenta",
        "/kasetna-komponenta-hi-fi-komponente",
        max_pages=4,
    ),
    # Walkmans and Discmans live among MP3 players and FM transmitters here; the relevance filter sorts them out.
    Feed("bolha-prenosni-predvajalniki", "Avdio › Prenosni predvajalniki", "/prenosni-predvajalniki", max_pages=2),
]

_STATE_MARKER = "window.__INITIAL_STATE__="
_ID_RE = re.compile(r"-oglas-(\d+)")
_PRICE_RE = re.compile(r"(\d[\d.]*(?:,\d+)?)\s*€")
_LD_RE = re.compile(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', re.S)
_GALLERY_RE = re.compile(r"https://www\.bolha\.com/image-w920x690/[^\"'\s]+?-slika-\d+\.jpg")
_GONE_STATES = {"SOLD": Availability.SOLD, "EXPIRED": Availability.EXPIRED}


def initial_state(html: str) -> dict | None:
    start = html.find(_STATE_MARKER)
    if start < 0:
        return None
    try:
        state, _ = json.JSONDecoder().raw_decode(html[start + len(_STATE_MARKER) :])
    except ValueError:
        return None
    return state if isinstance(state, dict) else None


def listing_id(url: str) -> str | None:
    m = _ID_RE.search(url)
    return m.group(1) if m else None


def parse_price(text: str | None) -> float | None:
    m = _PRICE_RE.search(text or "")
    if not m:
        return None
    return float(m.group(1).replace(".", "").replace(",", "."))


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _absolute(url: str) -> str:
    return url if url.startswith("http") else f"{BASE_URL}{url}"


def _photo(url: str | None) -> str | None:
    if not url:
        return None
    return re.sub(r"/image-[a-z0-9]+/", "/image-xlsize/", url, count=1) if "-slika-" in url else url


def item_to_raw(item: dict, promoted: bool = False) -> RawListing:
    location = item.get("location") or ""
    price = None if item.get("isPriceOnRequest") or item.get("hidePrice") else parse_price(item.get("priceFormatted"))
    photo = _photo(item.get("image"))
    return RawListing(
        source_listing_id=str(item["id"]),
        url=_absolute(item["url"]),
        title=(item.get("title") or "").strip(),
        description_complete=False,  # category cards carry no description
        price=price,
        currency=CURRENCY if price is not None else None,
        condition=item.get("condition"),
        city=location.rsplit(" - ", 1)[-1].strip() or None,
        shipping_available=True if item.get("isOnlinePaymentEnabled") else None,
        photos=[photo] if photo else [],
        posted_at=_dt(item.get("createdAt")),
        is_business=None if item.get("isOwnerResidentialSeller") is None else not item["isOwnerResidentialSeller"],
        is_promoted=promoted or bool(item.get("isPromoted")),
    )


def parse_search(html: str, page: int = 1) -> SearchPage:
    data = ((initial_state(html) or {}).get("browseListingsStore") or {}).get("pageData")
    if not data or "regularListings" not in data:
        raise ValueError("Bolha category page has no browseListingsStore listings (layout changed?)")
    listings = []
    for key in ("superVauListings", "promotedListings", "userPromotedListings"):
        listings += [item_to_raw(i, promoted=True) for i in data.get(key) or [] if i.get("id") and i.get("url")]
    listings += [item_to_raw(i) for i in data["regularListings"] if i.get("id") and i.get("url")]
    return SearchPage(listings, has_next=page < (data.get("totalPageCount") or 1))


def _offer(html: str) -> dict:
    for m in _LD_RE.finditer(html):
        try:
            ld = json.loads(m.group(1), strict=False)
        except json.JSONDecodeError:
            continue
        for node in ld.get("@graph", [ld]) if isinstance(ld, dict) else []:
            if isinstance(node, dict) and node.get("@type") == "Product":
                return node.get("offers") or {}
    return {}


def _text(node) -> str | None:
    return " ".join(node.text(separator=" ").split()) or None if node is not None else None


def _details(tree: HTMLParser) -> dict[str, str | None]:
    """The ad page's basic details list: "Lokacija", "Stanje" (condition), ..."""
    terms = tree.css(".ClassifiedDetailBasicDetails-listTerm")
    values = tree.css(".ClassifiedDetailBasicDetails-listDefinition")
    return {_text(t) or "": _text(v) for t, v in zip(terms, values, strict=False)}


def classify_ad(status: int, html: str, url: str, now: datetime | None = None) -> AvailabilityResult:
    state = initial_state(html) if html else None
    error = (((state or {}).get("main") or {}).get("error") or {}).get("code")
    if status in (404, 410) or error in (404, 410):
        return AvailabilityResult(Availability.REMOVED, status, f"HTTP {status}; Bolha says the ad does not exist")
    page = ((state or {}).get("listingDetailStore") or {}).get("pageData") or {}
    listing = page.get("listing")
    if status != 200 or not listing:
        return AvailabilityResult(Availability.UNKNOWN, status, f"HTTP {status}; no ad data on page")
    offer = _offer(html)
    tree = HTMLParser(html)
    price = listing.get("price")
    photos = list(dict.fromkeys(_GALLERY_RE.findall(html)))
    raw = RawListing(
        source_listing_id=str(listing.get("id") or listing_id(url) or url),
        url=url,
        title=(listing.get("title") or "").strip(),
        description=_text(tree.css_first(".ClassifiedDetailDescription-text")),
        price=float(price) if isinstance(price, int | float) else None,
        currency=offer.get("priceCurrency") or (CURRENCY if price is not None else None),
        condition=_details(tree).get("Stanje"),
        lat=(listing.get("coordinates") or {}).get("latitude"),
        lon=(listing.get("coordinates") or {}).get("longitude"),
        shipping_available=True if listing.get("isOnlinePaymentEnabled") else None,
        category=(listing.get("category") or {}).get("title"),
        photos=[_photo(p) for p in photos][:8],
        posted_at=_dt(listing.get("createdAt")),
        valid_to=_dt(listing.get("expiresAt")),
    )
    ad_state = listing.get("state")
    availability = str(offer.get("availability", "")).rsplit("/", 1)[-1] or None
    unavailable = bool((page.get("boxes") or {}).get("unavailableListingBox"))
    live = raw.valid_to is None or raw.valid_to > (now or datetime.now(UTC))
    if ad_state == "ACTIVE" and availability == "InStock" and not unavailable and live:
        verdict = Availability.VERIFIED_ACTIVE
    else:
        verdict = _GONE_STATES.get(ad_state, Availability.UNKNOWN)
    evidence = f"ad page: state {ad_state}, schema.org {availability}" + (", marked unavailable" if unavailable else "")
    raw.availability = verdict
    return AvailabilityResult(verdict, status, evidence, raw)


def _raise_if_challenge(url: str, resp: httpx.Response) -> None:
    """ShieldSquare blocks by redirecting to validate.perfdrive.com; PoliteClient doesn't follow redirects."""
    location = resp.headers.get("location") or ""
    if resp.status_code in (301, 302, 303, 307, 308) and "perfdrive.com" in urlsplit(location).netloc:
        raise AccessBlocked(url, resp.status_code, "bot challenge (ShieldSquare/perfdrive)")


class BolhaAdapter(SourceAdapter):
    key = "bolha"
    base_url = BASE_URL
    country = "SI"

    def feeds(self) -> list[Feed]:
        return FEEDS

    def page_url(self, feed: Feed, page: int) -> str:
        url = f"{BASE_URL}{feed.path}"
        return url if page <= 1 else f"{url}?page={page}"

    def fetch_page(self, feed: Feed, page: int) -> SearchPage:
        url = self.page_url(feed, page)
        resp = self.client.get(url)
        _raise_if_challenge(url, resp)
        if resp.status_code != 200:
            raise ValueError(f"Bolha feed {feed.key} page {page}: HTTP {resp.status_code}")
        return parse_search(resp.text, page)

    def check(self, url: str) -> AvailabilityResult:
        resp = self.client.get(url)
        _raise_if_challenge(url, resp)
        if resp.status_code in (301, 302, 307, 308):
            return AvailabilityResult(
                Availability.UNKNOWN, resp.status_code, f"redirected to {resp.headers.get('location')}"
            )
        return classify_ad(resp.status_code, resp.text, url)
