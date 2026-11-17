"""Shared types for marketplace adapters.

An adapter turns pages from one marketplace into `RawListing`s and classifies single-listing responses into an
`AvailabilityResult` with evidence. Parsing is kept in pure functions (HTML in, data out) so it can be tested
against recorded fixtures without network access.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import ClassVar

from retroradar.models import Availability
from retroradar.sources.http import PoliteClient


@dataclass
class RawListing:
    source_listing_id: str
    url: str
    title: str
    description: str | None = None
    description_complete: bool = True  # False for truncated feed snippets
    price: float | None = None
    currency: str | None = None
    negotiable: bool | None = None
    condition: str | None = None
    city: str | None = None
    region: str | None = None
    country: str | None = None  # ISO code; None = the source's own country
    lat: float | None = None
    lon: float | None = None
    # True: shipping offered; False: the ad explicitly says pickup only / no shipping; None: not stated.
    shipping_available: bool | None = None
    category: str | None = None
    photos: list[str] = field(default_factory=list)
    posted_at: datetime | None = None  # UTC
    valid_to: datetime | None = None  # UTC
    is_business: bool | None = None
    is_promoted: bool = False
    # Present when the data came from the listing's own page and it explicitly states availability.
    availability: Availability | None = None


@dataclass
class SearchPage:
    listings: list[RawListing]
    has_next: bool


@dataclass
class AvailabilityResult:
    state: Availability
    http_status: int | None
    evidence: str
    listing: RawListing | None = None  # refreshed data when the page was readable


@dataclass(frozen=True)
class Feed:
    """A newest-first listing feed: a category page or a search query."""

    key: str
    label: str
    path: str  # path relative to the source's base URL, without paging parameters
    max_pages: int = 5
    daily_only: bool = False  # query sweeps run once per local day; category feeds run on every sweep


class SourceAdapter:
    key: ClassVar[str]
    base_url: ClassVar[str]

    def __init__(self, client: PoliteClient):
        self.client = client

    def feeds(self) -> list[Feed]:
        raise NotImplementedError

    def fetch_page(self, feed: Feed, page: int) -> SearchPage:
        raise NotImplementedError

    def check(self, url: str) -> AvailabilityResult:
        raise NotImplementedError


def normalize_currency(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip().upper().rstrip(".")
    return {
        "LEI": "RON", "LEU": "RON", "RON": "RON", "€": "EUR", "EUR": "EUR", "EURO": "EUR",
        "ZŁ": "PLN", "ZL": "PLN", "KČ": "CZK", "LV": "BGN", "ЛВ": "BGN", "£": "GBP",
    }.get(v, v[:3])  # fmt: skip


def blocked_result(status: int, evidence: str) -> AvailabilityResult:
    return AvailabilityResult(Availability.ACCESS_BLOCKED, status, evidence)
