"""Publi24.ro adapter.

robots.txt disallows `/Search/`, `/anunturi/?` (keyword search) and `/DetailAd/`, so this adapter only reads
category pages (`/anunturi/electronice/audio-video/?pag=N`, newest first) and the public ad pages.
Ad pages carry schema.org Product/Offer JSON-LD with `availability`; removed ads return HTTP 410.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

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
from retroradar.timeutil import LOCAL_TZ, utcnow

BASE_URL = "https://www.publi24.ro"
FEEDS = [Feed("publi24-audio-video", "Electronice › Audio-Video", "/anunturi/electronice/audio-video/", max_pages=8)]

_ID_RE = re.compile(r"/([0-9a-z]{32})\.html")
_MONTHS = {
    "ianuarie": 1,
    "februarie": 2,
    "martie": 3,
    "aprilie": 4,
    "mai": 5,
    "iunie": 6,
    "iulie": 7,
    "august": 8,
    "septembrie": 9,
    "octombrie": 10,
    "noiembrie": 11,
    "decembrie": 12,
}


def listing_id(url: str) -> str | None:
    m = _ID_RE.search(url)
    return m.group(1) if m else None


def parse_price(text: str | None) -> tuple[float | None, str | None]:
    if not text:
        return None, None
    m = re.search(r"([\d .]+(?:,\d+)?)\s*([A-Za-z€]+)", text.strip())
    if not m:
        return None, None
    number = m.group(1).replace(" ", "").replace(".", "").replace(",", ".")
    try:
        return float(number), normalize_currency(m.group(2))
    except ValueError:
        return None, None


def parse_date(text: str | None, now: datetime | None = None) -> datetime | None:
    """'azi 09:44', 'ieri 18:20', '12 noiembrie' (local time) -> UTC."""
    if not text:
        return None
    text = text.strip().lower()
    local_now = (now or utcnow()).astimezone(LOCAL_TZ)
    m = re.fullmatch(r"(azi|ieri)\s+(\d{1,2}):(\d{2})", text)
    if m:
        day = local_now.date() - timedelta(days=1 if m.group(1) == "ieri" else 0)
        local = datetime(day.year, day.month, day.day, int(m.group(2)), int(m.group(3)), tzinfo=LOCAL_TZ)
        return local.astimezone(UTC)
    m = re.fullmatch(r"(\d{1,2})\s+([a-zăâîșţț]+)(?:\s+(\d{4}))?", text)
    if m and m.group(2) in _MONTHS:
        year = int(m.group(3)) if m.group(3) else local_now.year
        local = datetime(year, _MONTHS[m.group(2)], int(m.group(1)), tzinfo=LOCAL_TZ)
        if local > local_now:  # "28 decembrie" seen in January belongs to last year
            local = local.replace(year=year - 1)
        return local.astimezone(UTC)
    return None


def _text(node) -> str | None:
    if node is None:
        return None
    return " ".join(node.text(separator=" ").split()) or None


def parse_search(html: str, page: int = 1, now: datetime | None = None) -> SearchPage:
    tree = HTMLParser(html)
    items = tree.css("div.article-item")
    if not items and "article-item" not in html:
        raise ValueError("Publi24 category page has no article items (layout changed?)")
    listings = []
    for item in items:
        link = item.css_first("h2.article-title a")
        if link is None:
            continue
        url = link.attributes.get("href") or ""
        lid = listing_id(url)
        if not lid:
            continue
        price, currency = parse_price(_text(item.css_first(".article-price")))
        location = _text(item.css_first(".article-location span"))
        city, _, county = (location or "").partition(",")
        img = item.css_first(".art-img img")
        listings.append(
            RawListing(
                source_listing_id=lid,
                url=url,
                title=_text(link) or "",
                description=_text(item.css_first(".article-description")),
                description_complete=False,  # cards show a snippet ending in "..."
                price=price,
                currency=currency,
                city=city.strip() or None,
                region=county.strip() or None,
                photos=[img.attributes["src"]] if img is not None and img.attributes.get("src") else [],
                posted_at=parse_date(_text(item.css_first(".article-date span")), now),
                category="audio-video",
                is_promoted=item.css_first(".art-promoted") is not None,
            )
        )
    has_next = f"pag={page + 1}" in html
    return SearchPage(listings, has_next)


def _product_ld(html: str) -> dict | None:
    for m in re.finditer(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            data = json.loads(m.group(1), strict=False)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("@type") == "Product":
            return data
    return None


def classify_ad(status: int, html: str, url: str) -> AvailabilityResult:
    if status in (404, 410):
        note = "page says 'nu mai este valabil'" if "nu mai este valabil" in html else "ad not found"
        return AvailabilityResult(Availability.REMOVED, status, f"HTTP {status}; {note}")
    product = _product_ld(html) if status == 200 else None
    if not product:
        return AvailabilityResult(Availability.UNKNOWN, status, f"HTTP {status}; no Product data on page")
    offer = product.get("offers") or {}
    availability = str(offer.get("availability", "")).rsplit("/", 1)[-1]
    state = {
        "InStock": Availability.VERIFIED_ACTIVE,
        "SoldOut": Availability.SOLD,
        "OutOfStock": Availability.REMOVED,
        "Discontinued": Availability.REMOVED,
    }.get(availability, Availability.UNKNOWN)
    tree = HTMLParser(html)
    description = _text(tree.css_first(".article-description")) or _text(tree.css_first("[itemprop=description]"))
    raw = RawListing(
        source_listing_id=listing_id(url) or url,
        url=url,
        title=_text(HTMLParser(product.get("name") or "").body) or "",  # names arrive HTML-escaped
        description=description,
        price=float(offer["price"]) if offer.get("price") else None,
        currency=normalize_currency(offer.get("priceCurrency")),
        condition=next(
            (p.get("value") for p in product.get("additionalProperty", []) if p.get("name") == "Stare"), None
        ),
        availability=state,
    )
    return AvailabilityResult(state, status, f"ad page: schema.org availability {availability or 'missing'}", raw)


class Publi24Adapter(SourceAdapter):
    key = "publi24"
    base_url = BASE_URL

    def feeds(self) -> list[Feed]:
        return FEEDS

    def page_url(self, feed: Feed, page: int) -> str:
        url = f"{BASE_URL}{feed.path}"
        return url if page <= 1 else f"{url}?pag={page}"

    def fetch_page(self, feed: Feed, page: int) -> SearchPage:
        resp = self.client.get(self.page_url(feed, page))
        if resp.status_code != 200:
            raise ValueError(f"Publi24 feed {feed.key} page {page}: HTTP {resp.status_code}")
        return parse_search(resp.text, page)

    def check(self, url: str) -> AvailabilityResult:
        resp = self.client.get(url)
        if resp.status_code in (301, 302, 307, 308):
            return AvailabilityResult(
                Availability.UNKNOWN, resp.status_code, f"redirected to {resp.headers.get('location')}"
            )
        return classify_ad(resp.status_code, resp.text, url)
