"""Fix-and-resell estimates for broken listings.

Comparables are asking prices of working units of the same model: listings already collected in Romania (any
availability, so sold/removed ones count too) plus the cached OLX search for the model. Foreign asking prices
aren't comparables: the item is resold in Romania. Foreign prices are converted at the ECB's daily rates.
Asking prices are not sale prices, so the resale price is discounted by a haggle margin, and fewer than MIN_COMPS
prices give "insufficient data" rather than a guess. The result is an estimated contribution (before your time and
tax), never "net profit".
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field, fields
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from retroradar.fx import load_rates
from retroradar.models import Listing, ModelPriceSearch
from retroradar.models.settings import get_value, set_value
from retroradar.pipeline.repair import DIFFICULTY_ORDER, Hint, ModelId, fault_hints, identify, parse_model

ASSUMPTIONS_KEY = "repair.assumptions"
MIN_COMPS = 3


@dataclass
class Assumptions:
    repair_cost: float = 100.0  # RON per item: belts, cleaning, small parts
    shipping: float = 25.0  # RON, sending it to the buyer
    fee_pct: float = 0.0  # marketplace selling fee, % of the sale price
    haggle_pct: float = 10.0  # asking price → what it actually sells for
    margin_pct: float = 25.0  # target margin used for the max bid, % of the sale price
    eur_ron: float = 5.0  # EUR rate until the first ECB download
    # RON per unit, from fx.load_rates; not a user setting.
    rates: dict[str, float] = field(default_factory=dict, metadata={"stored": False})

    @classmethod
    def load(cls, session: Session) -> Assumptions:
        stored = get_value(session, ASSUMPTIONS_KEY) or {}
        a = cls(**{f.name: float(stored[f.name]) for f in user_fields() if f.name in stored})
        a.rates = load_rates(session).get("rates") or {}
        return a

    def save(self, session: Session) -> None:
        set_value(session, ASSUMPTIONS_KEY, {f.name: getattr(self, f.name) for f in user_fields()})

    def rate_table(self) -> dict[str, float]:
        """RON per unit of every convertible currency."""
        return {"EUR": self.eur_ron} | self.rates

    def rate(self, currency: str | None) -> float | None:
        """RON per unit of the currency, or None when it can't be converted."""
        return 1.0 if currency in (None, "RON") else self.rate_table().get(currency)

    def to_ron(self, price: float | None, currency: str | None) -> float | None:
        rate = self.rate(currency)
        return None if price is None or rate is None else price * rate


def user_fields():
    return [f for f in fields(Assumptions) if f.metadata.get("stored", True)]


@dataclass
class Comp:
    title: str
    price: float
    currency: str | None
    price_ron: float
    url: str
    origin: str  # "collected" (a listing we have) or "OLX search"
    listing_id: int | None = None
    when: datetime | None = None


@dataclass
class Market:
    comps: list[Comp] = field(default_factory=list)
    searched_at: datetime | None = None
    search_status: str | None = None  # None = never searched
    search_error: str | None = None


@dataclass
class Estimate:
    used: list[Comp]  # after outlier removal
    p25: float | None = None
    median: float | None = None
    p75: float | None = None
    resale: float | None = None
    repair: float = 0.0
    shipping: float = 0.0
    fees: float = 0.0
    profit: float | None = None
    profit_low: float | None = None
    profit_high: float | None = None
    max_bid: float | None = None

    @property
    def insufficient(self) -> bool:
        return self.median is None


@dataclass
class Assessment:
    model: ModelId | None
    hints: list[Hint]
    market: Market
    estimate: Estimate | None  # None when the model is unclear
    price_ron: float | None

    @property
    def difficulty(self) -> str | None:
        return self.hints[0].difficulty if self.hints else None

    @property
    def profit(self) -> float | None:
        return self.estimate.profit if self.estimate else None

    @property
    def bid_gap(self) -> float | None:
        """How far the asking price is under the max bid (positive = room to spare)."""
        if self.estimate is None or self.estimate.max_bid is None or self.price_ron is None:
            return None
        return self.estimate.max_bid - self.price_ron

    @property
    def searching(self) -> bool:
        return self.model is not None and self.market.search_status is None


def effective_model(listing: Listing) -> ModelId | None:
    return parse_model(listing.model_override) if listing.model_override else identify(listing.title)


def markets(session: Session, keys: set[str], assumptions: Assumptions) -> dict[str, Market]:
    """Comparables for all requested models in two queries."""
    result = {key: Market() for key in keys}
    if not keys:
        return result
    collected = session.scalars(
        select(Listing).where(
            Listing.model_key.in_(keys),
            Listing.country == "RO",
            Listing.is_relevant.is_(True),
            Listing.is_broken.is_(False),
            Listing.price.is_not(None),
        )
    ).all()
    seen_urls: set[str] = set()
    for row in collected:
        price_ron = assumptions.to_ron(row.price, row.currency)
        if price_ron is None or not price_ron > 0:
            continue
        seen_urls.add(row.canonical_url)
        result[row.model_key].comps.append(
            Comp(row.title, row.price, row.currency, price_ron, row.canonical_url, "collected",
                 listing_id=row.id, when=row.posted_at or row.first_seen_at)
        )  # fmt: skip
    for search in session.scalars(select(ModelPriceSearch).where(ModelPriceSearch.model_key.in_(keys))):
        market = result[search.model_key]
        market.searched_at, market.search_status = search.searched_at, search.status
        market.search_error = search.error
        for c in search.comps or []:
            price_ron = assumptions.to_ron(c.get("price"), c.get("currency"))
            if price_ron is None or not price_ron > 0 or c["url"] in seen_urls:
                continue
            seen_urls.add(c["url"])
            posted = datetime.fromisoformat(c["posted_at"]) if c.get("posted_at") else None
            market.comps.append(
                Comp(c["title"], c["price"], c.get("currency"), price_ron, c["url"], "OLX search", when=posted)
            )
    return result


def _without_outliers(comps: list[Comp]) -> list[Comp]:
    """Tukey fences (1.5×IQR): drops the 'just the remote' and 'museum piece' prices."""
    if len(comps) < 4:
        return comps
    q1, _, q3 = statistics.quantiles([c.price_ron for c in comps], n=4, method="inclusive")
    lo, hi = q1 - 1.5 * (q3 - q1), q3 + 1.5 * (q3 - q1)
    return [c for c in comps if lo <= c.price_ron <= hi]


def estimate(
    price_ron: float | None, comps: list[Comp], a: Assumptions, repair_override: float | None = None
) -> Estimate:
    used = sorted(_without_outliers(comps), key=lambda c: c.price_ron)
    est = Estimate(used, repair=a.repair_cost if repair_override is None else repair_override, shipping=a.shipping)
    if len(used) < MIN_COMPS:
        return est
    prices = [c.price_ron for c in used]
    q1, median, q3 = statistics.quantiles(prices, n=4, method="inclusive")
    est.p25, est.median, est.p75 = q1, median, q3

    def contribution(asking: float) -> tuple[float, float]:
        resale = asking * (1 - a.haggle_pct / 100)
        fees = resale * a.fee_pct / 100
        return resale, resale - fees - est.repair - est.shipping

    est.resale, after_costs = contribution(median)
    est.fees = est.resale * a.fee_pct / 100
    est.max_bid = max(0.0, after_costs - est.resale * a.margin_pct / 100)
    if price_ron is not None:
        est.profit = after_costs - price_ron
        est.profit_low = contribution(q1)[1] - price_ron
        est.profit_high = contribution(q3)[1] - price_ron
    return est


def assess_all(session: Session, listings: list[Listing], a: Assumptions) -> dict[int, Assessment]:
    models = {listing.id: effective_model(listing) for listing in listings}
    by_key = markets(session, {m.key for m in models.values() if m}, a)
    result = {}
    for listing in listings:
        model = models[listing.id]
        price_ron = a.to_ron(listing.price, listing.currency)
        market = by_key[model.key] if model else Market()
        result[listing.id] = Assessment(
            model=model,
            hints=fault_hints(listing.title, listing.description),
            market=market,
            estimate=estimate(price_ron, market.comps, a, listing.repair_cost_override) if model else None,
            price_ron=price_ron,
        )
    return result


def difficulty_at_most(assessment: Assessment, level: str) -> bool:
    """Filter helper: 'unknown' fault counts as matching only the 'unknown' filter and no filter."""
    if level == "unknown":
        return assessment.difficulty is None
    return assessment.difficulty is not None and DIFFICULTY_ORDER[assessment.difficulty] <= DIFFICULTY_ORDER[level]
