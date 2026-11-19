"""Listing queries shared by the dashboard, the Deals page and the Broken page."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from datetime import timedelta

from sqlalchemy import Select, and_, case, func, not_, or_, select
from sqlalchemy.orm import Session, joinedload

from retroradar.models import Availability, Listing, Source
from retroradar.models.settings import load_dataclass, save_dataclass
from retroradar.pipeline.relevance import BRANDS, is_relevant
from retroradar.pipeline.repair import is_junk
from retroradar.pipeline.valuation import Assessment, Assumptions, assess_all, difficulty_at_most
from retroradar.timeutil import utcnow

LIVE_STATES = (Availability.VERIFIED_ACTIVE, Availability.LIKELY_ACTIVE, Availability.USER_CAPTURED)
GONE_STATES = (Availability.SOLD, Availability.EXPIRED, Availability.REMOVED)
PAGE_SIZE = 50  # ten rows of five cards

# Pickup-only ads from outside Romania are never shown: collecting them in person doesn't pay.
VISIBLE = not_(and_(Listing.pickup_only.is_(True), Listing.country != "RO"))


def price_ron(rates: dict[str, float]):
    """The asking price in RON, so sorting and price filters work across currencies. Unknown currencies: as is."""
    whens = [(Listing.currency == cur, Listing.price * rate) for cur, rate in rates.items() if cur != "RON"]
    return case(*whens, else_=Listing.price) if whens else Listing.price


def _sorts(rates: dict[str, float]) -> dict:
    price = price_ron(rates)
    return {
        "newest": (Listing.first_seen_at.desc(),),
        "posted": (Listing.posted_at.desc().nulls_last(),),
        "price_asc": (price.asc().nulls_last(),),
        "price_desc": (price.desc().nulls_last(),),
        "drop": (((Listing.previous_price - Listing.price) * (price / Listing.price)).desc().nulls_last(),),
        "verified": (Listing.last_verified_at.desc().nulls_last(),),
    }


# Known brands for the Deals filter, until the M2 catalog replaces the relevance list. Value -> label.
_BRAND_CAPS = {"jvc": "JVC", "teac": "TEAC", "uher": "UHER"}
BRAND_OPTIONS = {b: _BRAND_CAPS.get(b, b.title()) for b in sorted(BRANDS)}


def _brand_pattern(brands: list[str]) -> str:
    # Whole words, so "sharp" doesn't match "sharpness"; "harman kardon" also matches "Harman/Kardon".
    words = (re.escape(b).replace(r"\ ", r"[\s/-]?") for b in brands)
    return r"(?i)\b(" + "|".join(words) + r")\b"  # inline flag: SQLite's REGEXP ignores regexp_match(flags=)


DISPLAY_KEY = "display.settings"


@dataclass
class DisplaySettings:
    """Defaults for a fresh Deals page (no filters in the URL), set on the Settings page."""

    region: str = ""  # "", RO, EU
    avail: str = "live"
    sort: str = "newest"
    relevant: str = "1"
    show_quirks: bool = True

    @classmethod
    def load(cls, session: Session) -> DisplaySettings:
        return load_dataclass(session, cls, DISPLAY_KEY)

    def save(self, session: Session) -> None:
        save_dataclass(session, self, DISPLAY_KEY)


# Checkboxes: a browser leaves an unticked one out of the query, so once the filter form (or a "Show more" link
# built from it, both carrying f=1) is in play, a missing checkbox means "off" rather than "use the default".
CHECKBOXES = ("relevant", "drops")


@dataclass
class DealFilters:
    q: str = ""
    region: str = ""  # "", RO, EU
    source: str = ""
    avail: str = "live"  # live | verified | all | gone  (not "state": password managers read that as an address field)
    relevant: str = "1"  # "1" = tape gear only, "" = everything collected
    drops: str = ""  # "1" = only listings whose price went down
    min_price: str = ""
    max_price: str = ""
    sort: str = "newest"
    brand: list[str] = field(default_factory=list)  # any of these; empty = no brand filter
    offset: int = 0

    @classmethod
    def from_query(cls, params, defaults: DisplaySettings | None = None) -> DealFilters:
        """Filters from the URL; whatever the URL doesn't set comes from `defaults` (then the class defaults)."""
        values: dict = {name: getattr(defaults, name) for name in cls.defaultable()} if defaults else {}
        submitted = "f" in params
        for f in fields(cls):
            if f.name == "brand":
                values["brand"] = [b for b in params.getlist("brand") if b in BRAND_OPTIONS]
            elif f.name in params:
                raw = params.get(f.name)
                values[f.name] = int(raw) if f.name == "offset" and str(raw).isdigit() else raw
            elif submitted and f.name in CHECKBOXES:
                values[f.name] = ""
        flt = cls(**values)
        if flt.sort not in cls.sorts():
            flt.sort = cls.sort
        return flt

    @classmethod
    def sorts(cls) -> dict[str, str]:
        return DEAL_SORT_LABELS

    @classmethod
    def defaultable(cls) -> tuple[str, ...]:
        """Fields whose default comes from the Settings page."""
        return ("region", "avail", "relevant", "sort")

    def query_string(self, **overrides) -> str:
        from urllib.parse import urlencode

        data = {f.name: getattr(self, f.name) for f in fields(self)} | overrides
        kept = {k: v for k, v in data.items() if v not in ("", 0, None, [])}
        return urlencode({"f": 1} | kept, doseq=True)


def _price(value: str) -> float | None:
    try:
        return float(value.replace(",", "."))
    except (AttributeError, ValueError):
        return None


def deals_query(flt: DealFilters, rates: dict[str, float] | None = None) -> Select:
    """Filters with prices in RON (`rates`: RON per unit of each currency, see Assumptions.rates)."""
    rates = rates or {}
    price = price_ron(rates)
    stmt = select(Listing).join(Source).options(joinedload(Listing.source)).where(VISIBLE)
    if flt.relevant:
        stmt = stmt.where(Listing.is_relevant.is_(True))
    if flt.avail == "live":
        stmt = stmt.where(Listing.availability.in_(LIVE_STATES))
    elif flt.avail == "verified":
        stmt = stmt.where(Listing.availability == Availability.VERIFIED_ACTIVE)
    elif flt.avail == "gone":
        stmt = stmt.where(Listing.availability.in_(GONE_STATES))
    if flt.region in ("RO", "EU"):
        stmt = stmt.where(Source.region == flt.region)
    if flt.source:
        stmt = stmt.where(Source.key == flt.source)
    if flt.brand:
        stmt = stmt.where(Listing.title.regexp_match(_brand_pattern(flt.brand)))
    if flt.drops:
        stmt = stmt.where(Listing.previous_price.is_not(None), Listing.price < Listing.previous_price)
    if (lo := _price(flt.min_price)) is not None:
        stmt = stmt.where(price >= lo)
    if (hi := _price(flt.max_price)) is not None:
        stmt = stmt.where(price <= hi)
    if flt.q.strip():
        for word in flt.q.split()[:6]:
            like = f"%{word}%"
            stmt = stmt.where(or_(Listing.title.ilike(like), Listing.description.ilike(like)))
    sorts = _sorts(rates)
    return stmt.order_by(*sorts.get(flt.sort, sorts["newest"]), Listing.id.desc())


DEAL_SORT_LABELS = {
    "newest": "Newest found",
    "posted": "Newest posted",
    "price_asc": "Lowest price",
    "price_desc": "Highest price",
    "drop": "Largest price drop",
    "verified": "Recently verified",
}
BROKEN_SORT_LABELS = {
    "profit": "Highest estimated profit",
    "bid_gap": "Most under max bid",
    "newest": "Newest found",
    "posted": "Newest posted",
    "price_asc": "Lowest price",
}


@dataclass
class BrokenFilters(DealFilters):
    sort: str = "profit"
    min_profit: str = ""
    difficulty: str = ""  # "" | easy | medium | hard (at most) | unknown
    model: str = ""  # "" | clear | priced

    @classmethod
    def sorts(cls) -> dict[str, str]:
        return BROKEN_SORT_LABELS

    @classmethod
    def defaultable(cls) -> tuple[str, ...]:
        return ("region", "avail", "relevant")  # the Broken tab keeps its own sort


def find_broken(
    session: Session, flt: BrokenFilters, assumptions: Assumptions
) -> tuple[list[Listing], dict[int, Assessment], int]:
    """Broken listings with their fix-and-resell assessment. There are at most a few hundred, so estimates,
    the estimate-based filters and sorting happen in Python."""
    rows = session.scalars(deals_query(flt, assumptions.rate_table()).where(Listing.is_broken.is_(True))).unique().all()
    # Multi-item ads and car/amp ads can mention a broken deck in passing; the title has to be tape gear.
    rows = [r for r in rows if not is_junk(r.title) and (not flt.relevant or is_relevant(r.title))]
    assessed = assess_all(session, rows, assumptions)
    if flt.model == "clear":
        rows = [r for r in rows if assessed[r.id].model is not None]
    elif flt.model == "priced":
        rows = [r for r in rows if assessed[r.id].profit is not None]
    if (lo := _price(flt.min_profit)) is not None:
        rows = [r for r in rows if (assessed[r.id].profit or float("-inf")) >= lo]
    if flt.difficulty in ("easy", "medium", "hard", "unknown"):
        rows = [r for r in rows if difficulty_at_most(assessed[r.id], flt.difficulty)]
    if flt.sort in ("profit", "bid_gap"):
        metric = (lambda r: assessed[r.id].profit) if flt.sort == "profit" else (lambda r: assessed[r.id].bid_gap)
        rows.sort(key=lambda r: (metric(r) is None, -(metric(r) or 0)))  # stable: ties keep the SQL order
    page = rows[flt.offset : flt.offset + PAGE_SIZE]
    return page, {r.id: assessed[r.id] for r in page}, len(rows)


def find_deals(session: Session, flt: DealFilters) -> tuple[list[Listing], int]:
    stmt = deals_query(flt, Assumptions.load(session).rate_table())
    total = session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = session.scalars(stmt.offset(flt.offset).limit(PAGE_SIZE)).unique().all()
    return list(rows), total or 0


def dashboard_stats(session: Session) -> dict:
    since = (utcnow() - timedelta(hours=24)).replace(tzinfo=None)
    relevant = and_(Listing.is_relevant.is_(True), VISIBLE)
    count = lambda *conds: session.scalar(select(func.count(Listing.id)).where(*conds)) or 0  # noqa: E731
    return {
        "new_24h": count(relevant, Listing.first_seen_at >= since),
        "live": count(relevant, Listing.availability.in_(LIVE_STATES)),
        "verified": count(relevant, Listing.availability == Availability.VERIFIED_ACTIVE),
        "drops": count(
            relevant,
            Listing.availability.in_(LIVE_STATES),
            Listing.previous_price.is_not(None),
            Listing.price < Listing.previous_price,
        ),
        "total": count(),
    }
