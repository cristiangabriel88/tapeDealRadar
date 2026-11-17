"""OLX.ro adapter.

OLX pages embed their data as `window.__PRERENDERED_STATE__ = "<json string>"`:
- search/category pages: state.listing.listing.ads (+ totalPages)
- ad pages: state.ad.ad (status "active", isActive) or state.ad.statusCode == 404 for removed ads.
robots.txt allows these HTML pages; /api/, */ajax/ and */rss/ are disallowed and never used.
Seller names, user ids and contact details are deliberately not extracted.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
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

BASE_URL = "https://www.olx.ro"
NEWEST = "search%5Border%5D=created_at:desc"

CATEGORY_FEEDS = [
    Feed(
        "olx-radio-casetofon",
        "Radio-casetofon",
        "/electronice-si-electrocasnice/home-cinema-si-audio/radio-casetofon/",
        max_pages=5,
    ),
    Feed(
        "olx-playere-receivere",
        "Playere & Receivere (Hi-Fi)",
        "/electronice-si-electrocasnice/audio-hi-fi-si-profesionale/playere-si-receivere/",
        max_pages=5,
    ),
]

# Daily, one page each: catches listings filed outside the audio categories.
DAILY_QUERIES = [
    "casetofon",
    "deck casete",
    "tape deck",
    "walkman",
    "minidisc",
    "nakamichi",
    "akai gx",
    "sony tc-k",
    "sony wm",
    "pioneer ct",
    "technics rs",
    "revox",
    "tandberg",
    "aiwa",
    "teac",
    "kenwood kx",
    "denon drm",
    "yamaha kx",
    "dual c",
    "marantz",
    "sansui",
    "jvc td",
    "tascam",
    "harman kardon",
    "onkyo ta",
    "casetofon defect",
    "deck defect",
]


def _query_feed(q: str) -> Feed:
    slug = quote(q.replace(" ", "-"))
    return Feed(f"olx-q-{q.replace(' ', '-')}", f'Search "{q}"', f"/oferte/q-{slug}/", max_pages=1, daily_only=True)


def extract_state(html: str) -> dict | None:
    marker = html.find("window.__PRERENDERED_STATE__")
    if marker < 0:
        return None
    start = html.find('"', marker)
    try:
        raw, _ = json.JSONDecoder().raw_decode(html[start:])
        return json.loads(raw)
    except (ValueError, json.JSONDecodeError):
        return None


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).astimezone(UTC)
    except ValueError:
        return None


def ad_to_raw(ad: dict) -> RawListing:
    price = (ad.get("price") or {}).get("regularPrice") or {}
    location = ad.get("location") or {}
    geo = ad.get("map") or {}
    contact = ad.get("contact") or {}
    params = {p.get("key"): p.get("value") for p in ad.get("params") or []}
    return RawListing(
        source_listing_id=str(ad["id"]),
        url=ad["url"],
        title=(ad.get("title") or "").strip(),
        description=ad.get("description"),
        price=price.get("value"),
        currency=normalize_currency(price.get("currencyCode")),
        negotiable=price.get("negotiable"),
        condition=ad.get("itemCondition") or params.get("state"),
        city=location.get("cityName"),
        region=location.get("regionName"),
        lat=geo.get("lat"),
        lon=geo.get("lon"),
        shipping_available=contact.get("courier"),
        category=str((ad.get("category") or {}).get("id") or "") or None,
        photos=[p.split(";")[0] + ";s=1000x700" for p in (ad.get("photos") or [])[:8]],
        posted_at=_dt(ad.get("createdTime")),
        valid_to=_dt(ad.get("validToTime")),
        is_business=ad.get("isBusiness"),
        is_promoted=ad.get("searchReason") == "promoted",
    )


def parse_search(html: str, page: int = 1) -> SearchPage:
    state = extract_state(html)
    if state is None or "listing" not in state:
        raise ValueError("OLX search page has no __PRERENDERED_STATE__ listing data (layout changed?)")
    listing = state["listing"]["listing"]
    ads = [ad_to_raw(ad) for ad in listing.get("ads", []) if not ad.get("isJob")]
    return SearchPage(ads, has_next=page < (listing.get("totalPages") or 1))


def classify_ad(status: int, html: str) -> AvailabilityResult:
    state = extract_state(html) or {}
    ad_state = state.get("ad") or {}
    if status in (404, 410) or ad_state.get("statusCode") in (404, 410):
        return AvailabilityResult(Availability.REMOVED, status, f"HTTP {status}; OLX reports the ad as not found")
    ad = ad_state.get("ad")
    if status == 200 and ad:
        raw = ad_to_raw(ad)
        if ad.get("isActive") is True and ad.get("status") == "active":
            raw.availability = Availability.VERIFIED_ACTIVE
            return AvailabilityResult(Availability.VERIFIED_ACTIVE, status, 'ad page: status "active"', raw)
        verdict = {
            "removed_by_user": Availability.REMOVED,
            "outdated": Availability.EXPIRED,
            "sold": Availability.SOLD,
        }.get(ad.get("status"), Availability.UNKNOWN)
        return AvailabilityResult(
            verdict, status, f"ad page: status {ad.get('status')!r}, isActive={ad.get('isActive')}", raw
        )
    return AvailabilityResult(Availability.UNKNOWN, status, f"HTTP {status}; no recognizable ad data")


class OlxAdapter(SourceAdapter):
    key = "olx"
    base_url = BASE_URL

    def feeds(self) -> list[Feed]:
        return CATEGORY_FEEDS + [_query_feed(q) for q in DAILY_QUERIES]

    def page_url(self, feed: Feed, page: int) -> str:
        url = f"{BASE_URL}{feed.path}?{NEWEST}"
        return url if page <= 1 else f"{url}&page={page}"

    def fetch_page(self, feed: Feed, page: int) -> SearchPage:
        resp = self.client.get(self.page_url(feed, page))
        if resp.status_code != 200:
            raise ValueError(f"OLX feed {feed.key} page {page}: HTTP {resp.status_code}")
        return parse_search(resp.text, page)

    def check(self, url: str) -> AvailabilityResult:
        resp = self.client.get(url)
        if resp.status_code in (301, 302, 307, 308):
            return AvailabilityResult(
                Availability.UNKNOWN, resp.status_code, f"redirected to {resp.headers.get('location')}"
            )
        return classify_ad(resp.status_code, resp.text)
