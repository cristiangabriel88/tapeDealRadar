"""LaJumate.ro adapter.

robots.txt disallows `/search?*q=` and `/api/`, so only category pages are read. They are Next.js pages whose
`__NEXT_DATA__` JSON holds the ads (newest first). Ad pages have schema.org Product/Offer JSON-LD; a removed or
unknown ad redirects (307) to the homepage. The page data also contains seller phone numbers and names;
those are never extracted.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from retroradar.models import Availability
from retroradar.sources.base import (
    AvailabilityResult,
    Feed,
    RawListing,
    SearchPage,
    SourceAdapter,
    normalize_currency,
)

BASE_URL = "https://lajumate.ro"
IMAGE_BASE = "https://api-preprod.lajumate.ro/opt-image/"
FEEDS = [
    Feed(
        "lajumate-audio-hifi",
        "Audio Hi-Fi & Profesionale",
        "/anunturi/electronice-si-electrocasnice/audio-hi-fi-profesionale",
        max_pages=9,
    ),
    Feed(
        "lajumate-home-cinema-audio",
        "Home Cinema & Audio",
        "/anunturi/electronice-si-electrocasnice/home-cinema-audio",
        max_pages=5,
    ),
]


def next_data(html: str) -> dict | None:
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))["props"]["pageProps"]
    except (json.JSONDecodeError, KeyError):
        return None


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        # List pages use "2026-11-17 07:46:12", ad pages ISO with Z; both are UTC.
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=UTC)
    except ValueError:
        return None


def _field(ad: dict, key: str) -> str | None:
    return next(
        (f.get("value") for f in ad.get("ad_fields") or ad.get("fields") or [] if f.get("field_key") == key),
        None,
    )


def ad_to_raw(ad: dict, promoted: bool = False) -> RawListing:
    city = ad.get("city") or {}
    image = (ad.get("mainImage") or {}).get("path")
    try:
        price = float(ad["price"]) if ad.get("price") not in (None, "") else None
    except (TypeError, ValueError):
        price = None
    negotiable = _field(ad, "Pret Negociabil")
    return RawListing(
        source_listing_id=str(ad["id"]),
        url=f"{BASE_URL}/ad/{ad['slug']}-{ad['id']}",
        title=(ad.get("title") or "").strip(),
        description=ad.get("description") or None,
        price=price,
        currency=normalize_currency(ad.get("currency")),
        negotiable=None if negotiable is None else negotiable == "1",
        condition=_field(ad, "Stare"),
        city=city.get("name"),
        region=city.get("county_code"),
        lat=float(city["lat"]) if city.get("lat") else None,
        lon=float(city["lng"]) if city.get("lng") else None,
        category=str(ad.get("category_id") or "") or None,
        photos=[IMAGE_BASE + image] if image else [],
        posted_at=_dt(ad.get("listed_at")),
        is_business=(_field(ad, "Tip vanzator") or "").lower().startswith("firm") or None,
        is_promoted=promoted,
    )


def parse_search(html: str, page: int = 1) -> SearchPage:
    data = next_data(html)
    if data is None or "adsServer" not in data:
        raise ValueError("LaJumate category page has no __NEXT_DATA__ ads (layout changed?)")
    listings = [ad_to_raw(ad, promoted=True) for ad in data.get("premiumAdsServer") or []]
    listings += [ad_to_raw(ad) for ad in data["adsServer"]]
    total_pages = (data.get("paginationServer") or {}).get("totalPages") or 1
    return SearchPage(listings, has_next=page < total_pages)


def classify_ad(status: int, html: str, location: str | None = None, now: datetime | None = None) -> AvailabilityResult:
    if status in (301, 302, 307, 308):
        if location and location.rstrip("/") in ("", BASE_URL, "/"):
            return AvailabilityResult(Availability.REMOVED, status, "ad URL redirects to the homepage (ad not found)")
        return AvailabilityResult(Availability.UNKNOWN, status, f"redirected to {location}")
    if status in (404, 410):
        return AvailabilityResult(Availability.REMOVED, status, f"HTTP {status}")
    data = next_data(html) if status == 200 else None
    ad = (data or {}).get("adData")
    offer = {}
    for m in re.finditer(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S):
        try:
            ld = json.loads(m.group(1), strict=False)
        except json.JSONDecodeError:
            continue
        if isinstance(ld, dict) and ld.get("@type") == "Product":
            offer = ld.get("offers") or {}
    availability = str(offer.get("availability", "")).rsplit("/", 1)[-1]
    if not ad:
        return AvailabilityResult(Availability.UNKNOWN, status, f"HTTP {status}; no ad data on page")
    raw = ad_to_raw(ad)
    if availability:
        state = {"InStock": Availability.VERIFIED_ACTIVE, "SoldOut": Availability.SOLD}.get(
            availability, Availability.UNKNOWN
        )
        evidence = f"ad page: schema.org availability {availability}"
    else:
        # Some ad pages omit the offer. Removed ads redirect home, so a served ad page with the source's own
        # expiry date still ahead is evidence it is live; a past expiry date means it has expired.
        valid_to = _dt(ad.get("valid_to"))
        if valid_to is None:
            return AvailabilityResult(Availability.UNKNOWN, status, "ad page without offer or expiry date", raw)
        live = valid_to > (now or datetime.now(UTC))
        state = Availability.VERIFIED_ACTIVE if live else Availability.EXPIRED
        evidence = f"ad page served; valid until {valid_to:%Y-%m-%d %H:%M} UTC"
        raw.valid_to = valid_to
    raw.availability = state
    return AvailabilityResult(state, status, evidence, raw)


class LaJumateAdapter(SourceAdapter):
    key = "lajumate"
    base_url = BASE_URL

    def feeds(self) -> list[Feed]:
        return FEEDS

    def page_url(self, feed: Feed, page: int) -> str:
        url = f"{BASE_URL}{feed.path}"
        return url if page <= 1 else f"{url}?page={page}"

    def fetch_page(self, feed: Feed, page: int) -> SearchPage:
        resp = self.client.get(self.page_url(feed, page))
        if resp.status_code != 200:
            raise ValueError(f"LaJumate feed {feed.key} page {page}: HTTP {resp.status_code}")
        return parse_search(resp.text, page)

    def check(self, url: str) -> AvailabilityResult:
        resp = self.client.get(url)
        return classify_ad(resp.status_code, resp.text, resp.headers.get("location"))
