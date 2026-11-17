"""Kleinanzeigen.de adapter (Germany, prices in EUR).

robots.txt (checked 2026-11-17) constrains what can be read:
- `Disallow: /search`, `/s-suchanfrage.html`, `/s-feed.rss`, `/api`, `/*.json`, `/ad/`: no search form, feed or API.
- `Disallow: /*/sortierung:*`: no explicit sort order, so pages use the default ("Relevanz"), which in practice
  lists ads newest first (by their sorting date) after a few paid TOP ads.
- `Disallow: /*/s-anzeige:angebote`, `/*/anzeige:gesuche`: offers can't be filtered by URL, so wanted ads are
  dropped while parsing (cards carry a "Gesuch" attribute; older ones only say "Suche …" in the title).
- `Disallow: /*versand_s*`, `/*/preis:*`, `/*/anbieter:*`, `/*/k0*r…`, `/*/seite:6*` … `/*/seite:59*`: no
  shipping/price/seller/radius filters and at most 5 pages per search.
Path-style searches inside the Audio & Hifi category (`/s-audio-hifi/<words>/k0c172`, pages
`/s-audio-hifi/seite:<n>/<words>/k0c172`) and ad pages (`/s-anzeige/<slug>/<id>-<cat>-<loc>`) are allowed.
The whole Audio & Hifi category moves several ads a minute, so a plain category feed would see only the last
few minutes; a keyword feed inside the category is the useful "every sweep" feed instead.

Search pages are Astro pages; the result cards are also serialized as props of the `ImpressionTracker`
island (Astro's `[type, value]` encoding). Cards state shipping only as "Versand möglich" (or nothing).
Ad pages come in two layouts (served at random): the older JSP page (`Belen.Search.ViewAdView.init({...})`
flags such as `adExpired`, `showDeletedVeil`, plus `id="viewad-…"` markup) and a newer Astro page whose
island props hold the ad (`adStatus`, `adType`, `price`, `shippingHeader` "Nur Abholung" …). A deleted ad URL
301-redirects to a category search page; a stale slug or category in the URL redirects to the ad itself.

The site is behind Akamai: a block or challenge makes the adapter fail (AccessBlocked) rather than read
anything into it. Seller names, user ids, phone numbers and store names are never extracted.
"""

from __future__ import annotations

import html as htmllib
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import httpx

from retroradar.models import Availability
from retroradar.sources.base import AvailabilityResult, Feed, RawListing, SearchPage, SourceAdapter
from retroradar.sources.http import AccessBlocked

BASE_URL = "https://www.kleinanzeigen.de"
HOST = "www.kleinanzeigen.de"
CATEGORY = "s-audio-hifi"  # Elektronik > Audio & Hifi
CATEGORY_ID = 172
GIVE_AWAY_CATEGORY_ID = 192  # "Zu verschenken"
BERLIN = ZoneInfo("Europe/Berlin")
MAX_PHOTOS = 8

# Daily, one page each (newest first). German + English words for tape gear, then deck brands/series.
DAILY_QUERIES = [
    "tapedeck",
    "kassettenrekorder",
    "cassette deck",
    "walkman",
    "minidisc",
    "tapedeck defekt",
    "walkman defekt",
    "nakamichi",
    "akai gx",
    "sony tc-k",
    "technics rs",
    "pioneer ct",
    "aiwa",
    "teac",
    "denon",
    "kenwood kx",
    "yamaha kx",
    "revox",
    "tandberg",
    "marantz",
    "sansui",
    "jvc",
    "harman kardon",
    "dual c",
]

# Text that identifies an Akamai Bot Manager interstitial rather than a real page.
AKAMAI_MARKERS = ("sec-if-cpt", "bm-verify", "/_sec/cp_challenge", "errors.edgesuite.net")


def _slug(q: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", q.lower()).strip("-")


def _feed(q: str, max_pages: int = 1, daily_only: bool = True) -> Feed:
    slug = _slug(q)
    return Feed(
        f"kleinanzeigen-q-{slug}",
        f'Audio & Hifi: "{q}"',
        f"/{CATEGORY}/{slug}/k0c{CATEGORY_ID}",
        max_pages=max_pages,
        daily_only=daily_only,
    )


# The core term is read on every sweep, up to the 5 pages robots.txt allows (~125 ads, about a day's worth);
# the newest-first stop rule makes a repeat sweep cost one request.
FEEDS = [_feed("kassettendeck", max_pages=5, daily_only=False)] + [_feed(q) for q in DAILY_QUERIES]


# -- Astro island props -------------------------------------------------------------------------------------------


def _astro(value):
    """Decode Astro's island prop encoding: every value is `[type, payload]`; type 1 is an array of encoded
    values, type 0 a plain value or an object of encoded values."""
    if not isinstance(value, list) or len(value) != 2:
        return None
    kind, payload = value
    if kind == 1 and isinstance(payload, list):
        return [_astro(v) for v in payload]
    if kind == 0 and isinstance(payload, dict):
        return {k: _astro(v) for k, v in payload.items()}
    return payload


def _islands(html: str) -> Iterator[tuple[str, str]]:
    """(component name, raw props attribute) for each Astro island on the page."""
    for m in re.finditer(r"<astro-island\b([^>]*)>", html):
        attrs = m.group(1)
        url = re.search(r'component-url="([^"]*)"', attrs)
        props = re.search(r'props="([^"]*)"', attrs)
        if url and props:
            yield url.group(1).rsplit("/", 1)[-1].split(".", 1)[0], props.group(1)


def _props(raw: str) -> dict:
    try:
        data = json.loads(htmllib.unescape(raw))
    except json.JSONDecodeError:
        return {}
    return {k: _astro(v) for k, v in data.items()} if isinstance(data, dict) else {}


# -- small parsers --------------------------------------------------------------------------------------------------


def parse_price(text: str | None) -> tuple[float | None, bool | None]:
    """'160 € VB' -> (160.0, True); '1.900 €' -> (1900.0, False); 'VB' -> (None, True); 'Zu verschenken' -> 0."""
    t = (text or "").strip()
    if not t:
        return None, None
    if "verschenken" in t.lower():
        return 0.0, False
    negotiable = bool(re.search(r"\bVB\b", t))
    m = re.search(r"(\d[\d.]*(?:,\d+)?)\s*€", t)
    price = float(m.group(1).replace(".", "").replace(",", ".")) if m else None
    return price, negotiable if (price is not None or negotiable) else None


def parse_date(text: str | None, now: datetime | None = None) -> datetime | None:
    """Card dates are German local time: 'Heute, 13:39', 'Gestern, 18:34' or '15.11.2026' (date only)."""
    t = (text or "").strip()
    today = (now or datetime.now(UTC)).astimezone(BERLIN).date()
    m = re.match(r"(Heute|Gestern),\s*(\d{1,2}):(\d{2})", t)
    if m:
        day = today if m.group(1) == "Heute" else today - timedelta(days=1)
        local = datetime(day.year, day.month, day.day, int(m.group(2)), int(m.group(3)), tzinfo=BERLIN)
        return local.astimezone(UTC)
    m = re.match(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", t)
    if m:
        return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)), tzinfo=BERLIN).astimezone(UTC)
    return None


def parse_shipping(text: str | None) -> bool | None:
    t = (text or "").lower()
    if "nur abholung" in t:
        return False
    if "versand" in t:  # "Versand möglich", "+ Versand ab 10,49 €"
        return True
    return None


def _location(text: str | None) -> tuple[str | None, str | None]:
    """'53343 Nordrhein-Westfalen - Wachtberg' -> ('53343 Wachtberg', 'Nordrhein-Westfalen')."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t:
        return None, None
    m = re.match(r"(\d{5})?\s*(.*)$", t)
    plz, rest = m.group(1), m.group(2)
    region, _, city = rest.rpartition(" - ")
    city = " ".join(p for p in (plz, city.strip()) if p) or None
    return city, region.strip() or None


def ad_id_from_url(url: str | None) -> str | None:
    m = re.search(r"/s-anzeige/[^/]*/(\d+)", url or "")
    return m.group(1) if m else None


def _category_from_url(url: str) -> str | None:
    m = re.search(r"/\d+-(\d+)-\d+$", url)
    return m.group(1) if m else None


def _text(fragment: str) -> str:
    fragment = re.sub(r"<br\s*/?>", "\n", fragment)
    return htmllib.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


RESERVED = re.compile(r"\breserviert\b", re.I)
# Older wanted ads lack the "Gesuch" attribute but say so in the title ("Suche Sony Walkman …", "Ankauf …").
WANTED_TITLE = re.compile(r"^\W*(?:ich\s+)?(?:suche|ankauf|kaufe)\b|\bgesucht\b", re.I)


# -- search pages ---------------------------------------------------------------------------------------------------


def card_to_raw(ad: dict, now: datetime | None = None) -> RawListing | None:
    """One result card; None for wanted ads ("Gesuch") and cards without an id or link."""
    title = htmllib.unescape(ad.get("title") or "").strip()
    if "Gesuch" in (ad.get("attributes") or []) or WANTED_TITLE.search(title):
        return None
    if not ad.get("id") or not ad.get("seoLink"):
        return None
    url = urljoin(BASE_URL, ad["seoLink"])
    price, negotiable = parse_price(ad.get("price"))
    if price is None and title.lower().startswith("zu verschenken"):
        price, negotiable = 0.0, False
    try:
        seo = json.loads(ad.get("seoContent") or "{}")
    except json.JSONDecodeError:
        seo = {}
    description = seo.get("description") or ad.get("description") or None
    city = " ".join(p for p in (ad.get("locationName"), ad.get("parentLocationName")) if p) or None
    features = ad.get("appliedFeatures") or []
    return RawListing(
        source_listing_id=str(ad["id"]),
        url=url,
        title=title,
        description=description,
        description_complete=False,  # cards carry a truncated snippet
        price=price,
        currency="EUR" if price is not None else None,
        negotiable=negotiable,
        city=city,
        # Cards only ever say "Versand möglich"; without it the seller chose "Nur Abholung" (very old ads have
        # no shipping field at all and are caught too). The ad page's exact value replaces this on check().
        shipping_available=parse_shipping(ad.get("shippingAvailableValue")) or False,
        category=_category_from_url(url),
        photos=[i["xLargeUrl"] for i in ad.get("imageList") or [] if i.get("xLargeUrl")][:MAX_PHOTOS],
        posted_at=parse_date(ad.get("sortingDate"), now),
        is_business={"COMMERCIAL": True, "PRIVATE": False}.get(ad.get("posterType")),
        is_promoted=bool(ad.get("topAd") or ad.get("priorityAd") or "TOP_AD" in features),
    )


def parse_search(html: str, page: int = 1, now: datetime | None = None) -> SearchPage:
    tracker = next((_props(p) for name, p in _islands(html) if name == "ImpressionTracker"), None)
    if tracker is None or tracker.get("resultAds") is None:
        if 'id="saved-search-empty-result"' in html or re.search(r"Es wurden (?:leider )?keine", html):
            return SearchPage([], has_next=False)  # a query with no results renders no result list at all
        raise ValueError("Kleinanzeigen search page has no ImpressionTracker result data (layout changed?)")
    listings = []
    for entry in tracker["resultAds"] or []:
        ad = (entry or {}).get("organicAdPreview")  # sponsored (external) entries have none
        raw = card_to_raw(ad, now) if ad else None
        if raw is not None:
            listings.append(raw)
    has_next = bool(re.search(rf'(?:href|data-url)="[^"]*/seite:{page + 1}/', html))
    return SearchPage(listings, has_next=has_next)


# -- ad pages -------------------------------------------------------------------------------------------------------


def _astro_ad(html: str) -> dict | None:
    for _name, raw in _islands(html):
        if "adStatus" not in raw or "adType" not in raw:
            continue
        data = _props(raw).get("data")
        if isinstance(data, dict) and data.get("id") and isinstance(data.get("adStatus"), dict):
            return data
    return None


def _astro_raw(d: dict, url: str) -> RawListing:
    price_info = d.get("price") or {}
    category = (d.get("categoryInformation") or {}).get("categoryId")
    if price_info.get("type") == "GIVE_AWAY" or category == GIVE_AWAY_CATEGORY_ID:
        price, negotiable = 0.0, False
    else:
        amount = price_info.get("amount")
        price = float(amount) if isinstance(amount, (int, float)) else None
        negotiable = {"NEGOTIABLE": True, "FIXED": False}.get(price_info.get("type"))
    loc = d.get("locationSearchParameters") or {}
    city, region = _location(loc.get("location"))
    attrs = {
        a.get("localizedName"): a.get("localizedValue")
        for a in (d.get("localizedAttributesForLeftColumn") or []) + (d.get("localizedAttributes") or [])
    }
    shipping = parse_shipping(d.get("shippingHeader"))
    if shipping is None:
        shipping = parse_shipping(attrs.get("Versand"))
    images = (d.get("imageDetails") or {}).get("imageList") or []
    sorting = d.get("sortingDate")
    return RawListing(
        source_listing_id=str(d["id"]),
        url=url,
        title=(d.get("title") or "").strip(),
        description=d.get("description") or None,
        price=price,
        currency="EUR" if price is not None else None,
        negotiable=negotiable,
        condition=attrs.get("Zustand"),
        city=city,
        region=loc.get("region") or region,
        lat=loc.get("latitude"),
        lon=loc.get("longitude"),
        shipping_available=shipping,
        category=str(category) if category else _category_from_url(url),
        photos=[i["xLargeUrl"] for i in images if i.get("xLargeUrl")][:MAX_PHOTOS],
        posted_at=datetime.fromtimestamp(sorting / 1000, UTC) if isinstance(sorting, (int, float)) else None,
        # Only the private/commercial flag is read from the seller block; never names or ids.
        is_business=(d.get("userDetails") or {}).get("commercial"),
    )


def _astro_state(d: dict) -> tuple[Availability, str]:
    status = d.get("adStatus") or {}
    if d.get("adType") != "OFFER":
        return Availability.UNKNOWN, f"ad page: adType {d.get('adType')!r} (a wanted ad, not an offer)"
    if status.get("deletedOrExpiredAd"):
        if status.get("expiredAd"):
            return Availability.EXPIRED, "ad page: adStatus expiredAd"
        return Availability.REMOVED, "ad page: adStatus deletedOrExpiredAd"
    for flag in ("paused", "pendingAd", "preview"):
        if status.get(flag):
            return Availability.UNKNOWN, f"ad page: adStatus {flag}"
    if status.get("viewable") is True and status.get("deletedOrExpiredAd") is False and status.get("paused") is False:
        return Availability.VERIFIED_ACTIVE, "ad page: adStatus viewable, not paused, deleted or expired"
    return Availability.UNKNOWN, "ad page: adStatus without explicit live flags"


JSP_KEYS = "adId|adExpired|showPausedVeil|showDeletedVeil|isWantedAdType|adPriceType|isCommercialUser"


def _jsp_flags(html: str) -> dict[str, str] | None:
    """Values from the old layout's `Belen.Search.ViewAdView.init({adExpired:false, adId:'123', ...})` call."""
    i = html.find("Belen.Search.ViewAdView.init(")
    if i < 0:
        return None
    flags: dict[str, str] = {}
    for key, value in re.findall(rf"\b({JSP_KEYS})\s*:\s*'?(\w+)'?", html[i : i + 8000]):
        flags.setdefault(key, value)
    return flags


def _jsp_raw(html: str, flags: dict[str, str], url: str) -> RawListing:
    def first(pattern: str) -> str | None:
        m = re.search(pattern, html, re.S)
        return m.group(1) if m else None

    price_type = flags.get("adPriceType")
    price_text = first(r'id="viewad-price"[^>]*>(.*?)</h2>')
    if price_type == "GIVE_AWAY":
        price, negotiable = 0.0, False
    else:
        meta = first(r'<meta itemprop="price" content="([\d.]+)"')
        price = float(meta) if meta else parse_price(_text(price_text or ""))[0]
        negotiable = {"NEGOTIABLE": True, "FIXED": False}.get(price_type)
    city, region = _location(_text(first(r'id="viewad-locality"[^>]*>(.*?)</span>') or ""))
    attributes = first(r'"ad_attributes":"([^"]*)"') or ""
    versand = re.search(r"\bversand_s:(t|f)\b", attributes)
    shipping = (versand.group(1) == "t") if versand else None
    if shipping is None:
        shipping = parse_shipping(_text(first(r'class="boxedarticle--details--shipping"[^>]*>(.*?)</span>') or ""))
    details = {
        _text(k): _text(v)
        for k, v in re.findall(
            r'<li class="addetailslist--detail">(.*?)<span class="addetailslist--detail--value"[^>]*>(.*?)</span>',
            html,
            re.S,
        )
    }
    photos: list[str] = []
    for src in re.findall(r'<img src="([^"]+)"[^>]*\bid="viewad-image"', html, re.S):
        if src not in photos:
            photos.append(htmllib.unescape(src))
    lat, lon = first(r'og:latitude" content="([-\d.]+)"'), first(r'og:longitude" content="([-\d.]+)"')
    posted = first(r'id="viewad-extra-info".*?<span>\s*(\d{2}\.\d{2}\.\d{4})\s*</span>')
    description = first(r'id="viewad-description-text"[^>]*>(.*?)</p>')
    return RawListing(
        source_listing_id=flags.get("adId") or ad_id_from_url(url) or "",
        url=url,
        title=_text(first(r'<h1 id="viewad-title"[^>]*>(.*?)</h1>') or ""),
        description=_text(description) if description else None,
        price=price,
        currency="EUR" if price is not None else None,
        negotiable=negotiable,
        condition=details.get("Zustand"),
        city=city,
        region=first(r'og:region" content="([^"]*)"') or region,
        lat=float(lat) if lat else None,
        lon=float(lon) if lon else None,
        shipping_available=shipping,
        category=first(r'"l2_category_id":"(\d+)"') or _category_from_url(url),
        photos=photos[:MAX_PHOTOS],
        posted_at=parse_date(posted),
        is_business={"true": True, "false": False}.get(flags.get("isCommercialUser", "")),
    )


def _jsp_state(flags: dict[str, str]) -> tuple[Availability, str]:
    if flags.get("isWantedAdType") == "true":
        return Availability.UNKNOWN, "ad page: isWantedAdType (a wanted ad, not an offer)"
    if flags.get("showDeletedVeil") == "true":
        return Availability.REMOVED, "ad page: showDeletedVeil (ad deleted)"
    if flags.get("adExpired") == "true":
        return Availability.EXPIRED, "ad page: adExpired"
    if flags.get("showPausedVeil") == "true":
        return Availability.UNKNOWN, "ad page: showPausedVeil (paused by the seller)"
    if all(flags.get(k) == "false" for k in ("adExpired", "showDeletedVeil", "showPausedVeil")):
        return Availability.VERIFIED_ACTIVE, "ad page: adExpired, showDeletedVeil and showPausedVeil all false"
    return Availability.UNKNOWN, "ad page without explicit status flags"


def classify_ad(status: int, html: str, url: str, location: str | None = None) -> AvailabilityResult:
    """Classify a fetched ad URL. A redirect to a search/category page means the ad was deleted; a "Reserviert"
    title is promised to a buyer but not sold, so it is reported as UNKNOWN (neither live nor gone)."""
    if status in (301, 302, 303, 307, 308):
        target = urlsplit(urljoin(BASE_URL, location or ""))
        if target.netloc == HOST and target.path.startswith("/s-") and not target.path.startswith("/s-anzeige/"):
            return AvailabilityResult(
                Availability.REMOVED, status, f"ad URL redirects to the search page {target.path} (ad deleted)"
            )
        return AvailabilityResult(Availability.UNKNOWN, status, f"redirected to {location}")
    if status in (404, 410):
        return AvailabilityResult(Availability.REMOVED, status, f"HTTP {status}")
    if status != 200:
        return AvailabilityResult(Availability.UNKNOWN, status, f"HTTP {status}")

    data = _astro_ad(html)
    if data is not None:
        raw, (state, evidence) = _astro_raw(data, url), _astro_state(data)
    else:
        flags = _jsp_flags(html)
        if not flags or "adId" not in flags:
            return AvailabilityResult(Availability.UNKNOWN, status, "HTTP 200; no recognizable ad data")
        raw, (state, evidence) = _jsp_raw(html, flags, url), _jsp_state(flags)

    expected = ad_id_from_url(url)
    if expected and raw.source_listing_id != expected:
        return AvailabilityResult(
            Availability.UNKNOWN, status, f"ad page shows ad {raw.source_listing_id}, expected {expected}"
        )
    if state == Availability.VERIFIED_ACTIVE and RESERVED.search(raw.title):
        state, evidence = Availability.UNKNOWN, "ad page live, but the title says reserviert (promised to a buyer)"
    raw.availability = state
    return AvailabilityResult(state, status, evidence, raw)


def raise_if_challenge(resp: httpx.Response, url: str) -> None:
    head = resp.text[:20000].lower()
    for marker in AKAMAI_MARKERS:
        if marker in head:
            raise AccessBlocked(url, resp.status_code, f"bot challenge (akamai: {marker})")


class KleinanzeigenAdapter(SourceAdapter):
    key = "kleinanzeigen"
    base_url = BASE_URL

    def feeds(self) -> list[Feed]:
        return FEEDS

    def page_url(self, feed: Feed, page: int) -> str:
        if page <= 1:
            return f"{BASE_URL}{feed.path}"
        _, category, rest = feed.path.split("/", 2)
        return f"{BASE_URL}/{category}/seite:{page}/{rest}"

    def fetch_page(self, feed: Feed, page: int) -> SearchPage:
        url = self.page_url(feed, page)
        resp = self.client.get(url)
        raise_if_challenge(resp, url)
        if resp.status_code != 200:
            raise ValueError(f"Kleinanzeigen feed {feed.key} page {page}: HTTP {resp.status_code}")
        return parse_search(resp.text, page)

    def check(self, url: str) -> AvailabilityResult:
        resp = self.client.get(url)
        raise_if_challenge(resp, url)
        location = resp.headers.get("location")
        if resp.is_redirect and location:
            target = urljoin(url, location)
            # A stale slug or category in the URL redirects to the same ad's current URL: follow that once.
            if urlsplit(target).netloc == HOST and ad_id_from_url(target) == ad_id_from_url(url):
                resp = self.client.get(target)
                raise_if_challenge(resp, target)
                location = resp.headers.get("location")
        return classify_ad(resp.status_code, resp.text, url, location)
