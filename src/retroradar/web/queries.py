"""Listing queries shared by the dashboard and the Deals page."""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import timedelta

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session, joinedload

from retroradar.models import Availability, Listing, Source
from retroradar.timeutil import utcnow

LIVE_STATES = (Availability.VERIFIED_ACTIVE, Availability.LIKELY_ACTIVE, Availability.USER_CAPTURED)
GONE_STATES = (Availability.SOLD, Availability.EXPIRED, Availability.REMOVED)
PAGE_SIZE = 48

SORTS = {
    "newest": (Listing.first_seen_at.desc(),),
    "posted": (Listing.posted_at.desc().nulls_last(),),
    "price_asc": (Listing.price.asc().nulls_last(),),
    "price_desc": (Listing.price.desc().nulls_last(),),
    "drop": ((Listing.previous_price - Listing.price).desc().nulls_last(),),
    "verified": (Listing.last_verified_at.desc().nulls_last(),),
}


@dataclass
class DealFilters:
    q: str = ""
    region: str = ""  # "", RO, EU
    source: str = ""
    state: str = "live"  # live | verified | all | gone
    relevant: str = "1"  # "1" = tape gear only, "" = everything collected
    drops: str = ""  # "1" = only listings whose price went down
    min_price: str = ""
    max_price: str = ""
    sort: str = "newest"
    offset: int = 0

    @classmethod
    def from_query(cls, params) -> DealFilters:
        values = {}
        for f in fields(cls):
            if f.name in params:
                raw = params.get(f.name)
                values[f.name] = int(raw) if f.name == "offset" and str(raw).isdigit() else raw
        flt = cls(**values)
        if flt.sort not in SORTS:
            flt.sort = "newest"
        return flt

    def query_string(self, **overrides) -> str:
        from urllib.parse import urlencode

        data = {f.name: getattr(self, f.name) for f in fields(self)} | overrides
        return urlencode({k: v for k, v in data.items() if v not in ("", 0, None)})


def _price(value: str) -> float | None:
    try:
        return float(value.replace(",", "."))
    except (AttributeError, ValueError):
        return None


def deals_query(flt: DealFilters) -> Select:
    stmt = select(Listing).join(Source).options(joinedload(Listing.source))
    if flt.relevant:
        stmt = stmt.where(Listing.is_relevant.is_(True))
    if flt.state == "live":
        stmt = stmt.where(Listing.availability.in_(LIVE_STATES))
    elif flt.state == "verified":
        stmt = stmt.where(Listing.availability == Availability.VERIFIED_ACTIVE)
    elif flt.state == "gone":
        stmt = stmt.where(Listing.availability.in_(GONE_STATES))
    if flt.region in ("RO", "EU"):
        stmt = stmt.where(Source.region == flt.region)
    if flt.source:
        stmt = stmt.where(Source.key == flt.source)
    if flt.drops:
        stmt = stmt.where(Listing.previous_price.is_not(None), Listing.price < Listing.previous_price)
    if (lo := _price(flt.min_price)) is not None:
        stmt = stmt.where(Listing.price >= lo)
    if (hi := _price(flt.max_price)) is not None:
        stmt = stmt.where(Listing.price <= hi)
    if flt.q.strip():
        for word in flt.q.split()[:6]:
            like = f"%{word}%"
            stmt = stmt.where(or_(Listing.title.ilike(like), Listing.description.ilike(like)))
    return stmt.order_by(*SORTS[flt.sort], Listing.id.desc())


def find_deals(session: Session, flt: DealFilters) -> tuple[list[Listing], int]:
    stmt = deals_query(flt)
    total = session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = session.scalars(stmt.offset(flt.offset).limit(PAGE_SIZE)).unique().all()
    return list(rows), total or 0


def dashboard_stats(session: Session) -> dict:
    since = (utcnow() - timedelta(hours=24)).replace(tzinfo=None)
    relevant = Listing.is_relevant.is_(True)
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
