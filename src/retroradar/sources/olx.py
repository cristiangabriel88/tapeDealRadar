"""OLX adapters: OLX.ro, plus OLX.bg, OLX.pl and OLX.pt, which run on the same platform and page format.

OLX pages embed their data as `window.__PRERENDERED_STATE__ = "<json string>"`:
- search/category pages: state.listing.listing.ads (+ totalPages)
- ad pages: state.ad.ad (status "active", isActive) or state.ad.statusCode == 404 for removed ads.
robots.txt allows these HTML pages; /api/, */ajax/ and */rss/ are disallowed and never used. OLX.bg and OLX.pt
also disallow `?q=` query parameters, which is why searches use the path form (/ads/q-<words>/).
The other countries are searched once a day with local-language queries; their category feeds aren't read.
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


# Brands and series searched in every country, after the local words for tape gear.
BRAND_QUERIES = [
    "nakamichi", "akai gx", "sony tc-k", "technics rs", "pioneer ct", "aiwa", "teac", "denon", "kenwood kx",
    "yamaha kx", "revox", "tandberg", "marantz", "sansui", "jvc td", "harman kardon", "walkman", "minidisc",
]  # fmt: skip


def _query_feed(q: str, search_path: str = "/oferte/q-{}/", prefix: str = "olx") -> Feed:
    slug = quote(q.replace(" ", "-"))
    return Feed(
        f"{prefix}-q-{q.replace(' ', '-')}", f'Search "{q}"', search_path.format(slug), max_pages=1, daily_only=True
    )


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
        # Only an offered delivery is a statement; no courier just means OLX's own delivery isn't used.
        shipping_available=True
        if contact.get("courier") or ((ad.get("delivery") or {}).get("rock") or {}).get("active")
        else None,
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
    search_path = "/oferte/q-{}/"
    queries = DAILY_QUERIES

    def feeds(self) -> list[Feed]:
        category = CATEGORY_FEEDS if self.key == "olx" else []
        return category + [_query_feed(q, self.search_path, self.key.replace("_", "-")) for q in self.queries]

    def page_url(self, feed: Feed, page: int) -> str:
        url = f"{self.base_url}{feed.path}?{NEWEST}"
        return url if page <= 1 else f"{url}&page={page}"

    def fetch_page(self, feed: Feed, page: int) -> SearchPage:
        resp = self.client.get(self.page_url(feed, page))
        if resp.status_code != 200:
            raise ValueError(f"{self.key} feed {feed.key} page {page}: HTTP {resp.status_code}")
        return parse_search(resp.text, page)

    def check(self, url: str) -> AvailabilityResult:
        resp = self.client.get(url)
        if resp.status_code in (301, 302, 307, 308):
            return AvailabilityResult(
                Availability.UNKNOWN, resp.status_code, f"redirected to {resp.headers.get('location')}"
            )
        return classify_ad(resp.status_code, resp.text)


class OlxBgAdapter(OlxAdapter):
    key = "olx_bg"
    base_url = "https://www.olx.bg"
    search_path = "/ads/q-{}/"
    # Bulgarian titles mix Cyrillic and Latin ("Дек Technics", "касетъчен дек"). Prices are in EUR since 2026.
    queries = ["касетъчен дек", "дек", "касетофон", "tape deck", "cassette deck", "уокмен", *BRAND_QUERIES]


class OlxPlAdapter(OlxAdapter):
    key = "olx_pl"
    base_url = "https://www.olx.pl"
    search_path = "/oferty/q-{}/"
    queries = ["magnetofon kasetowy", "deck kasetowy", "magnetofon", "tape deck", *BRAND_QUERIES]


class OlxPtAdapter(OlxAdapter):
    key = "olx_pt"
    base_url = "https://www.olx.pt"
    search_path = "/ads/q-{}/"
    queries = ["leitor de cassetes", "deck cassetes", "tape deck", "gravador cassetes", *BRAND_QUERIES]
