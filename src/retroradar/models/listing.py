"""Listings, their change history and every availability check (with evidence)."""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import (
    JSON,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from retroradar.models.base import Base
from retroradar.models.source import Source
from retroradar.timeutil import utcnow


class Availability(enum.StrEnum):
    VERIFIED_ACTIVE = "VERIFIED_ACTIVE"  # we fetched the listing itself and it explicitly says active
    LIKELY_ACTIVE = "LIKELY_ACTIVE"  # seen in the source's own search results / alert at a known time
    USER_CAPTURED = "USER_CAPTURED"  # captured by the user from a page they were viewing
    UNVERIFIED = "UNVERIFIED"  # imported URL, never fetched from the source
    SOLD = "SOLD"
    EXPIRED = "EXPIRED"
    REMOVED = "REMOVED"
    ACCESS_BLOCKED = "ACCESS_BLOCKED"  # the source refused us; says nothing about the listing itself
    UNKNOWN = "UNKNOWN"

    @property
    def is_gone(self) -> bool:
        return self in (Availability.SOLD, Availability.EXPIRED, Availability.REMOVED)

    @property
    def is_evidence_of_listing(self) -> bool:
        """BLOCKED/UNKNOWN describe our access, not the listing, so they never replace a known state."""
        return self not in (Availability.ACCESS_BLOCKED, Availability.UNKNOWN)


AVAILABILITY_ENUM = Enum(Availability, native_enum=False, length=20)


class ChangeKind(enum.StrEnum):
    NEW = "NEW"
    PRICE = "PRICE"
    STATE = "STATE"
    CONTENT = "CONTENT"


class Listing(Base):
    __tablename__ = "listings"
    __table_args__ = (UniqueConstraint("source_id", "source_listing_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    source_listing_id: Mapped[str] = mapped_column(String(80))
    # Always the URL the source itself gave us; never constructed or taken from a search engine.
    canonical_url: Mapped[str] = mapped_column(String(600))
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)
    price: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(3))
    previous_price: Mapped[float | None] = mapped_column(Float)
    price_changed_at: Mapped[datetime | None] = mapped_column(DateTime)
    negotiable: Mapped[bool | None]
    condition: Mapped[str | None] = mapped_column(String(60))
    city: Mapped[str | None] = mapped_column(String(120))
    region: Mapped[str | None] = mapped_column(String(120))
    country: Mapped[str] = mapped_column(String(2), default="RO")
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    shipping_available: Mapped[bool | None]
    # Derived (pipeline.pickup): the source or the ad text says pickup only. Hidden when outside Romania.
    pickup_only: Mapped[bool] = mapped_column(default=False, server_default=false())
    source_category: Mapped[str | None] = mapped_column(String(120))
    image_url: Mapped[str | None] = mapped_column(String(600))
    photos: Mapped[list] = mapped_column(JSON, default=list)
    is_business: Mapped[bool | None]
    is_relevant: Mapped[bool] = mapped_column(default=False, index=True)
    # Broken tab: set by the pipeline on every upsert (pipeline.repair) ...
    is_broken: Mapped[bool] = mapped_column(default=False, server_default=false(), index=True)
    model_key: Mapped[str | None] = mapped_column(String(80), index=True)  # "akai gxf91" when the title is clear
    # ... and edited only by the user on the listing page.
    model_override: Mapped[str | None] = mapped_column(String(80))
    repair_cost_override: Mapped[float | None] = mapped_column(Float)

    posted_at: Mapped[datetime | None] = mapped_column(DateTime)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    availability: Mapped[Availability] = mapped_column(AVAILABILITY_ENUM, default=Availability.UNKNOWN, index=True)
    availability_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    availability_evidence: Mapped[str | None] = mapped_column(String(300))
    content_hash: Mapped[str] = mapped_column(String(64))

    source: Mapped[Source] = relationship()
    observations: Mapped[list[ListingObservation]] = relationship(
        back_populates="listing", cascade="all, delete-orphan", order_by="ListingObservation.id"
    )
    checks: Mapped[list[AvailabilityCheck]] = relationship(
        back_populates="listing", cascade="all, delete-orphan", order_by="AvailabilityCheck.id.desc()"
    )

    @property
    def price_dropped(self) -> bool:
        return self.previous_price is not None and self.price is not None and self.price < self.previous_price


class ListingObservation(Base):
    """One row per meaningful change (new, price, state, content), not per sighting."""

    __tablename__ = "listing_observations"

    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("listings.id", ondelete="CASCADE"), index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    kind: Mapped[ChangeKind] = mapped_column(Enum(ChangeKind, native_enum=False, length=10))
    price: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(3))
    availability: Mapped[Availability] = mapped_column(AVAILABILITY_ENUM)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("source_runs.id", ondelete="SET NULL"))

    listing: Mapped[Listing] = relationship(back_populates="observations")


class AvailabilityCheck(Base):
    __tablename__ = "availability_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("listings.id", ondelete="CASCADE"), index=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    method: Mapped[str] = mapped_column(String(30))  # SEARCH_RESULT, DETAIL_PAGE, USER_CAPTURE, MANUAL_RECHECK
    http_status: Mapped[int | None] = mapped_column(Integer)
    result: Mapped[Availability] = mapped_column(AVAILABILITY_ENUM)
    evidence: Mapped[str | None] = mapped_column(String(300))
    applied: Mapped[bool] = mapped_column(default=True)  # False when the result couldn't change the state

    listing: Mapped[Listing] = relationship(back_populates="checks")
