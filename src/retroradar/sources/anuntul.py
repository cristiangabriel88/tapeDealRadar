"""Anuntul.ro adapter (the classifieds site of the "Anunțul telefonic" newspaper).

robots.txt (`User-agent: *`) disallows only `/img/w75-h75*.jpeg`, `/opinii`, `/opinie/*` and `/docs/*`, so the
category page `/anunturi-electronice-electrocasnice/tv-audio-jocuri` ("TV, audio, video, foto", `?page=N`) and
keyword searches `/anunturi/?search[query]=…` are allowed. Both list newest first (by the ad's latest
(re)publication date, so an old ad can reappear on top) with 50 ads per page. Audio volume is small (~300 ads
in the whole TV/audio/video/foto subcategory; on 2026-11-17 "casetofon" found 17 ads site-wide, 3 of them real
tape gear, "walkman" none), so the feeds are cheap: about 1-2 + 3 requests a day.

Cards show title, price, a description snippet, tags ("Tip radiocasetofoane", "Stare Utilizat"), county and date
("azi; 14:42", "ieri; 15:30", "15 Noiembrie '26"; Bucharest time). Ad pages show the full description, photos and
"County, Town, date"; their contact buttons carry the seller's phone number and e-mail in data attributes, which
are never extracted. A removed or unknown ad answers 404 "Această pagină nu mai există". There is no structured
shipping field.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urljoin, urlsplit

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

BASE_URL = "https://www.anuntul.ro"
MAX_PHOTOS = 8


def _query(term: str) -> str:
    return "/anunturi/?" + quote("search[query]", safe="") + "=" + quote(term)


FEEDS = [
    Feed(
        "anuntul-tv-audio",
        "Electronice › TV, audio, video, foto",
        "/anunturi-electronice-electrocasnice/tv-audio-jocuri",
        max_pages=2,
    ),
    *(
        Feed(f"anuntul-q-{term}", f"Search: {term}", _query(term), max_pages=1, daily_only=True)
        # Search covers the whole site (incl. car radios). "deck" was tried and returned mostly terraces, parquet
        # and Steam Decks; the one real deck also matched "casetofon".
        for term in ("casetofon", "magnetofon", "walkman")
    ),
]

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
_DATE_RE = re.compile(r"(?:(azi|ieri);\s*(\d{1,2}):(\d{2}))|(?:(\d{1,2})\s+([A-Za-zăâîșțţş]+)\s+'(\d{2}))", re.I)
_GONE_MARKERS = ("această pagină nu mai există", "aceasta pagina nu mai exista")
# Notices an ad page could show instead of contact buttons once it is no longer active.
_EXPIRED_MARKERS = ("anuntul a expirat", "anunțul a expirat", "anunt expirat", "anunț expirat", "anunt inactiv")


def _text(node) -> str | None:
    if node is None:
        return None
    return " ".join(node.text(separator=" ").split()) or None


def clean_url(href: str) -> str:
    """Card links look like '/anunt-casetofon-…-zMO2DO#KybvEe ' (tracking fragment, trailing space)."""
    return urljoin(BASE_URL, href.strip().split("#", 1)[0])


def parse_price(text: str | None) -> tuple[float | None, str | None]:
    """'700 RON' -> (700, 'RON'); '1.200 EUR' -> (1200, 'EUR'); '12,50 lei' -> 12.5."""
    if not text:
        return None, None
    m = re.search(r"(\d[\d.\s]*(?:,\d+)?)\s*(RON|LEI|EUR|€)", text, re.I)
    if not m:
        return None, None
    number = re.sub(r"[.\s]", "", m.group(1)).replace(",", ".")
    try:
        return float(number), normalize_currency(m.group(2))
    except ValueError:
        return None, None


def parse_date(text: str | None, now: datetime | None = None) -> datetime | None:
    """'azi; 14:42', 'ieri; 15:30' or "15 Noiembrie '26" (Bucharest time, the latter date only) -> UTC."""
    m = _DATE_RE.search(text or "")
    if not m:
        return None
    if m.group(1):
        local_now = (now or utcnow()).astimezone(LOCAL_TZ)
        day = local_now.date() - timedelta(days=1 if m.group(1).lower() == "ieri" else 0)
        local = datetime(day.year, day.month, day.day, int(m.group(2)), int(m.group(3)), tzinfo=LOCAL_TZ)
        return local.astimezone(UTC)
    month = _MONTHS.get(m.group(5).lower())
    if not month:
        return None
    try:
        return datetime(2000 + int(m.group(6)), month, int(m.group(4)), tzinfo=LOCAL_TZ).astimezone(UTC)
    except ValueError:
        return None


def _place(text: str | None) -> tuple[str | None, str | None]:
    """'Mures, Targu Mures, 15 Noiembrie '26' -> (city, county); cards only have the county."""
    parts = [p.strip() for p in (text or "").split(",")]
    parts = [p for p in parts if p and not _DATE_RE.search(p) and not re.fullmatch(r"(azi|ieri)\b.*", p, re.I)]
    if not parts:
        return None, None
    county = parts[0]
    city = parts[1] if len(parts) > 1 else ("Bucuresti" if county.lower().startswith("bucuresti") else None)
    return city, county


def _condition(tags: list[str]) -> str | None:
    for tag in tags:
        if tag.lower().startswith("stare "):
            return tag[6:].strip() or None
        if tag.lower() in ("nou", "utilizat", "second hand", "defect"):
            return tag
    return None


def _category(tags: list[str]) -> str | None:
    for tag in tags:
        if tag.lower().startswith("tip "):
            return tag[4:].strip() or None
    return None


def parse_search(html: str, page: int = 1, now: datetime | None = None) -> SearchPage:
    tree = HTMLParser(html)
    lista = tree.css_first("#lista")
    if lista is None:
        raise ValueError("Anuntul list page has no #lista (layout changed?)")
    listings = []
    for card in lista.css('div.card[id^="aid-"]'):
        lid = card.attributes.get("id", "")[4:]
        link = card.css_first(".card-title a")
        if not lid.isdigit() or link is None:
            continue
        tags = [_text(t) or "" for t in card.css(".anunt-etichete span")]
        footer = _text(card.css_first(".text-muted span.float-end")) or _text(card.css_first(".text-muted"))
        city, county = _place(footer)
        price, currency = parse_price(_text(card.css_first(".card-text")))
        img = card.css_first("img")
        src = img.attributes.get("src") if img is not None else None
        listings.append(
            RawListing(
                source_listing_id=lid,
                url=clean_url(link.attributes.get("href") or ""),
                title=_text(link) or "",
                description=_text(card.css_first(".card-body p")),
                description_complete=False,
                price=price,
                currency=currency,
                condition=_condition(tags),
                city=city,
                region=county,
                category=_category(tags),
                photos=[urljoin("https:", src)] if src else [],
                posted_at=parse_date(footer, now),
            )
        )
    has_next = f"page={page + 1}" in html
    return SearchPage(listings, has_next)


def classify_ad(status: int, html: str, url: str, now: datetime | None = None) -> AvailabilityResult:
    low = (html or "").lower()
    if status in (404, 410):
        note = "page says 'Această pagină nu mai există'" if any(m in low for m in _GONE_MARKERS) else "not found"
        return AvailabilityResult(Availability.REMOVED, status, f"HTTP {status}; {note}")
    if status != 200:
        return AvailabilityResult(Availability.UNKNOWN, status, f"HTTP {status}")
    tree = HTMLParser(html)
    title_node = tree.css_first("h2.text-blue700")
    if title_node is None:
        return AvailabilityResult(Availability.UNKNOWN, status, "HTTP 200; no ad on page")
    m = re.search(r'data-anunt="(\d+)"', html) or re.search(r"/anunt-nav-list/(\d+)", html)
    tags = [_text(t) or "" for t in tree.css(".anunt-etichete span")]
    footer = _text(tree.css_first(".hstack span.ms-auto"))
    city, county = _place((footer or "").split("Actualizat", 1)[0])
    description = None
    for heading in tree.css(".at-bg-gray"):
        if (_text(heading) or "").lower() == "descriere":
            body = heading.parent.next
            while body is not None and body.tag != "div":
                body = body.next
            lines = (" ".join(line.split()) for line in body.text().splitlines()) if body is not None else ()
            description = "\n".join(line for line in lines if line) or None
    photos = [urljoin("https:", a.attributes["href"]) for a in tree.css("#imageGallery a") if a.attributes.get("href")]
    price, currency = parse_price(_text(tree.css_first("div.text-red-at.fs-2")))
    raw = RawListing(
        source_listing_id=m.group(1) if m else urlsplit(url).path,
        url=url,
        title=_text(title_node) or "",
        description=description,
        price=price,
        currency=currency,
        condition=_condition(tags),
        city=city,
        region=county,
        category=_category(tags),
        photos=photos[:MAX_PHOTOS],
        posted_at=parse_date(footer, now),
    )
    if any(marker in low for marker in _EXPIRED_MARKERS):
        raw.availability = Availability.EXPIRED
        return AvailabilityResult(Availability.EXPIRED, status, "ad page says the ad has expired", raw)
    # Removed ads are 404s; a served ad with its "Trimite mesaj" contact button is open for replies.
    if f"/cont/trimite-mesaj/{raw.source_listing_id}" not in html:
        return AvailabilityResult(Availability.UNKNOWN, status, "ad page without a contact button", raw)
    raw.availability = Availability.VERIFIED_ACTIVE
    return AvailabilityResult(Availability.VERIFIED_ACTIVE, status, "ad page served with contact button", raw)


class AnuntulAdapter(SourceAdapter):
    key = "anuntul"
    base_url = BASE_URL
    country = "RO"
    currency = "RON"

    def feeds(self) -> list[Feed]:
        return FEEDS

    def page_url(self, feed: Feed, page: int) -> str:
        url = f"{BASE_URL}{feed.path}"
        return url if page <= 1 else f"{url}{'&' if '?' in url else '?'}page={page}"

    def fetch_page(self, feed: Feed, page: int) -> SearchPage:
        resp = self.client.get(self.page_url(feed, page))
        if resp.status_code != 200:
            raise ValueError(f"Anuntul feed {feed.key} page {page}: HTTP {resp.status_code}")
        return parse_search(resp.text, page)

    def check(self, url: str) -> AvailabilityResult:
        resp = self.client.get(url)
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("location") or ""
            if urlsplit(urljoin(url, location)).path in ("", "/"):
                return AvailabilityResult(Availability.REMOVED, resp.status_code, "ad URL redirects to the homepage")
            return AvailabilityResult(Availability.UNKNOWN, resp.status_code, f"redirected to {location}")
        return classify_ad(resp.status_code, resp.text, url)
