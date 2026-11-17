"""ss.com (Latvia) adapter.

ss.com serves plain HTML category tables. robots.txt (`User-agent: *`) disallows `/en/`, `/go/`, `/lv/contacts/`,
`/ru/contacts/`, `/*/photo/`, `/c/`, the `/*/<region>_f/` filters, posting/abuse/reminder paths and a few
encoded filter pages; the Latvian-language category paths used here (`/lv/…/<category>/sell/`, paged as
`…/sell/page2.html`) are allowed. Keyword search is a POST form, so there are no query feeds.

Feeds read the "Pārdod" (for sale) view of the newest-first audio subcategories "Magnetolas" (tape recorders,
decks, boomboxes, Walkmans) and "CD, MD atskaņotāji" (CD/MiniDisc players). Rows have no title (the start of the
ad text is shown instead) and no date; ad pages show "Datums: 17.11.2026 11:39" (Riga time). Sellers write in
Latvian or Russian.

Ad pages: a live ad shows the text (`#msg_div_msg`), price and "Datums"; a removed or unknown ad answers 404
"Sludinājums nav atrasts". Ad pages also carry a (masked) phone number and sometimes a street address; neither is
extracted. There is no structured shipping field.
"""

from __future__ import annotations

import html as htmllib
import re
from datetime import UTC, datetime
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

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

BASE_URL = "https://www.ss.com"
LOCAL_TZ = ZoneInfo("Europe/Riga")
MAX_PHOTOS = 8
TITLE_LEN = 120
FEEDS = [
    Feed(
        "sscom-tape-recorders",
        "Audio tehnika › Magnetolas",
        "/lv/electronics/audio-video-dvd-sat/audio/tape-recorders/sell/",
        max_pages=3,
    ),
    Feed(
        "sscom-cd-md-players",
        "Audio tehnika › CD, MD atskaņotāji",
        "/lv/electronics/audio-video-dvd-sat/audio/cd-md-players/sell/",
        max_pages=2,
    ),
]

_DATE_RE = re.compile(r"Datums:\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\s+(\d{1,2}):(\d{2})")
_NOT_FOUND = "sludinājums nav atrasts"


def _text(node) -> str | None:
    if node is None:
        return None
    return " ".join(node.text(separator=" ").split()) or None


def _title(text: str | None) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= TITLE_LEN else text[: TITLE_LEN - 1].rsplit(" ", 1)[0] + "…"


def parse_price(text: str | None) -> tuple[float | None, str | None]:
    """'130  €' -> (130, 'EUR'); '1,600  €' -> 1600; '2.50  €' -> 2.5; 'maiņai' (swap) -> (None, None)."""
    if not text:
        return None, None
    m = re.search(r"(\d[\d,\s]*(?:\.\d+)?)\s*(€|EUR)", text)
    if not m:
        return None, None
    try:
        return float(re.sub(r"[,\s]", "", m.group(1))), normalize_currency(m.group(2))
    except ValueError:
        return None, None


def parse_search(html: str, page: int = 1) -> SearchPage:
    tree = HTMLParser(html)
    head = tree.css_first("tr#head_line")
    if head is None:
        raise ValueError("ss.com category page has no listing table (layout changed?)")
    # Option columns differ per category (e.g. Marka / Stāv. / Cena); map them by header text.
    columns = [(_text(td) or "").rstrip(".").lower() for td in head.css("td.msg_column_td")]
    listings = []
    for row in tree.css('tr[id^="tr_"]'):
        row_id = row.attributes.get("id", "")[3:]
        link = row.css_first("a.am")
        if not row_id.isdigit() or link is None:
            continue  # banner rows (tr_bnr_…)
        values = dict(zip(columns, (_text(td) for td in row.css("td.msga2-o")), strict=False))
        price, currency = parse_price(values.get("cena"))
        snippet = _text(link)
        img = row.css_first("img.isfoto")
        listings.append(
            RawListing(
                source_listing_id=row_id,
                url=urljoin(BASE_URL, link.attributes.get("href") or ""),
                title=_title(snippet),
                description=snippet,
                description_complete=False,
                price=price,
                currency=currency,
                condition=values.get("stāv"),
                city=_text(row.css_first(".ads_region")),
                photos=[img.attributes["src"]] if img is not None and img.attributes.get("src") else [],
            )
        )
    has_next = re.search(rf'href="[^"]*/page{page + 1}\.html"', html) is not None
    return SearchPage(listings, has_next)


def parse_date(text: str | None) -> datetime | None:
    m = _DATE_RE.search(text or "")
    if not m:
        return None
    day, month, year, hour, minute = (int(g) for g in m.groups())
    try:
        return datetime(year, month, day, hour, minute, tzinfo=LOCAL_TZ).astimezone(UTC)
    except ValueError:
        return None


def _ad_text(html: str) -> str | None:
    """The ad's free text: the start of #msg_div_msg up to the options table."""
    m = re.search(r'<div id="msg_div_msg">(.*?)(?:<table|<div id="tr_foto"|$)', html, re.S)
    if not m:
        return None
    body = re.sub(r"<div[^>]*></div>", "", m.group(1))
    body = re.sub(r"<br\s*/?>", "\n", body, flags=re.I)
    body = htmllib.unescape(re.sub(r"<[^>]+>", "", body))
    lines = [" ".join(line.split()) for line in body.splitlines()]
    return "\n".join(line for line in lines if line).strip() or None


def classify_ad(status: int, html: str, url: str) -> AvailabilityResult:
    low = (html or "").lower()
    if status in (404, 410):
        note = "page says 'Sludinājums nav atrasts'" if _NOT_FOUND in low else "ad not found"
        return AvailabilityResult(Availability.REMOVED, status, f"HTTP {status}; {note}")
    if status != 200 or 'id="msg_div_msg"' not in html:
        return AvailabilityResult(Availability.UNKNOWN, status, f"HTTP {status}; no ad on page")
    tree = HTMLParser(html)
    options = {}
    for name in tree.css("td.ads_opt_name"):
        value = name.next
        while value is not None and value.tag != "td":
            value = value.next
        options[(_text(name) or "").rstrip(":").lower()] = _text(value)
    price, currency = parse_price(_text(tree.css_first("td.ads_price")))
    city = None
    for row in tree.css("table.contacts_table tr"):
        cells = row.css("td")
        if len(cells) >= 2 and (_text(cells[0]) or "").startswith("Vieta"):
            city = _text(cells[1])  # town only; the street address row ("Adrese") is not read
    photos = [a.attributes["href"] for a in tree.css(".pic_dv_thumbnail a") if a.attributes.get("href")]
    footer = " ".join(_text(td) or "" for td in tree.css("td.msg_footer"))
    posted_at = parse_date(footer)
    m = re.search(r"af\('(\d+)'", html)
    description = _ad_text(html)
    raw = RawListing(
        source_listing_id=m.group(1) if m else urlsplit(url).path,
        url=url,
        title=_title(description),
        description=description,
        price=price,
        currency=currency,
        condition=options.get("stāvoklis"),
        city=city,
        photos=photos[:MAX_PHOTOS],
        posted_at=posted_at,
    )
    if posted_at is None and price is None:
        return AvailabilityResult(Availability.UNKNOWN, status, "ad page without date or price", raw)
    raw.availability = Availability.VERIFIED_ACTIVE
    return AvailabilityResult(Availability.VERIFIED_ACTIVE, status, "ad page served with text, price and date", raw)


class SsComAdapter(SourceAdapter):
    key = "sscom"
    base_url = BASE_URL
    country = "LV"
    currency = "EUR"

    def feeds(self) -> list[Feed]:
        return FEEDS

    def page_url(self, feed: Feed, page: int) -> str:
        url = f"{BASE_URL}{feed.path}"
        return url if page <= 1 else f"{url}page{page}.html"

    def fetch_page(self, feed: Feed, page: int) -> SearchPage:
        resp = self.client.get(self.page_url(feed, page))
        if resp.status_code != 200:
            raise ValueError(f"ss.com feed {feed.key} page {page}: HTTP {resp.status_code}")
        return parse_search(resp.text, page)

    def check(self, url: str) -> AvailabilityResult:
        resp = self.client.get(url)
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("location") or ""
            if urlsplit(urljoin(url, location)).path.rstrip("/") in ("", "/lv", "/ru"):
                return AvailabilityResult(Availability.REMOVED, resp.status_code, "ad URL redirects to the homepage")
            return AvailabilityResult(Availability.UNKNOWN, resp.status_code, f"redirected to {location}")
        return classify_ad(resp.status_code, resp.text, url)
