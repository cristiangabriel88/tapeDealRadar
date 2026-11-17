"""Turning adapter output into stored listings, idempotently.

- One row per (source, source_listing_id): re-collecting a listing never duplicates it.
- An observation row is written only when something meaningful changed (new, price, state, content).
- Availability changes go through `apply_availability`, which refuses to let "blocked"/"unknown"
  overwrite real evidence about the listing.
"""

from __future__ import annotations

import hashlib
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from retroradar.models import Availability, AvailabilityCheck, ChangeKind, Listing, ListingObservation, Source
from retroradar.pipeline.pickup import is_pickup_only
from retroradar.pipeline.relevance import is_relevant
from retroradar.pipeline.repair import identify, is_broken
from retroradar.sources.base import AvailabilityResult, RawListing
from retroradar.timeutil import utcnow

PRICE_DRIFT = 0.015  # smaller moves are currency conversion noise, not price changes


def content_hash(raw: RawListing, known_condition: str | None = None) -> str:
    """Title + condition only: feeds often carry truncated descriptions, which would look like edits.
    A card that simply omits the condition (e.g. LaJumate's promoted block) keeps the known one."""
    payload = f"{raw.title}\x1f{raw.condition or known_condition or ''}"
    return hashlib.sha256(payload.encode()).hexdigest()


def _observe(session: Session, listing: Listing, kind: ChangeKind, run_id: int | None, at: datetime) -> None:
    session.add(
        ListingObservation(
            listing=listing,
            kind=kind,
            price=listing.price,
            currency=listing.currency,
            availability=listing.availability,
            run_id=run_id,
            observed_at=at,
        )
    )


def apply_availability(
    session: Session,
    listing: Listing,
    result: AvailabilityResult,
    method: str,
    run_id: int | None = None,
    at: datetime | None = None,
) -> bool:
    """Record a check and update the listing's state if the result is real evidence. Returns True if applied."""
    at = at or utcnow()
    applied = result.state.is_evidence_of_listing
    # A search-result sighting must not downgrade a fresher, stronger verification of the same listing.
    if result.state == Availability.LIKELY_ACTIVE and listing.availability == Availability.VERIFIED_ACTIVE:
        applied = False
    session.add(
        AvailabilityCheck(
            listing=listing,
            checked_at=at,
            method=method,
            http_status=result.http_status,
            result=result.state,
            evidence=result.evidence[:300],
            applied=applied,
        )
    )
    listing.availability_checked_at = at
    if not applied:
        return False
    changed = listing.availability != result.state
    listing.availability = result.state
    listing.availability_evidence = result.evidence[:300]
    if result.state == Availability.VERIFIED_ACTIVE:
        listing.last_verified_at = at
    if changed:
        _observe(session, listing, ChangeKind.STATE, run_id, at)
    return True


def upsert_listing(
    session: Session,
    source: Source,
    raw: RawListing,
    *,
    seen_state: Availability = Availability.LIKELY_ACTIVE,
    method: str = "SEARCH_RESULT",
    evidence: str = "seen in the source's own listing feed",
    run_id: int | None = None,
    at: datetime | None = None,
) -> tuple[Listing, ChangeKind | None]:
    """Insert or update a listing from adapter data. Returns (listing, change kind or None if unchanged)."""
    at = at or utcnow()
    listing = session.scalar(
        select(Listing).where(Listing.source_id == source.id, Listing.source_listing_id == raw.source_listing_id)
    )
    digest = content_hash(raw)
    if listing is None:
        listing = Listing(
            source=source,
            source_listing_id=raw.source_listing_id,
            first_seen_at=at,
            availability=Availability.UNKNOWN,
            content_hash=digest,
        )
        _fill(listing, raw)
        listing.country = raw.country or source.country
        listing.last_seen_at = at
        session.add(listing)
        listing.availability = seen_state
        listing.availability_checked_at = at
        listing.availability_evidence = evidence
        if seen_state == Availability.VERIFIED_ACTIVE:
            listing.last_verified_at = at
        session.add(
            AvailabilityCheck(
                listing=listing,
                checked_at=at,
                method=method,
                result=seen_state,
                evidence=evidence,
                applied=True,
            )
        )
        _observe(session, listing, ChangeKind.NEW, run_id, at)
        return listing, ChangeKind.NEW

    change: ChangeKind | None = None
    listing.last_seen_at = at
    # Feed cards may show a converted price (Publi24 shows EUR ads in RON); only the ad page itself may
    # change a listing's currency.
    currency_switch = bool(raw.currency and listing.currency and raw.currency != listing.currency)
    authoritative = method != "SEARCH_RESULT"
    # Vinted shows foreign items converted to RON, so their price moves a little with the exchange rate.
    drift = (
        not currency_switch
        and raw.price is not None
        and bool(listing.price)
        and abs(raw.price - listing.price) < PRICE_DRIFT * listing.price
    )
    if drift:
        listing.price = raw.price  # silently: not a price change
    elif raw.price is not None and (raw.price != listing.price or raw.currency != listing.currency):
        if not currency_switch:
            if listing.price is not None:
                listing.previous_price = listing.price
                listing.price_changed_at = at
            listing.price, listing.currency = raw.price, raw.currency
            change = ChangeKind.PRICE
        elif authoritative:
            # A different currency is not a price drop: start the price history afresh.
            listing.previous_price, listing.price_changed_at = None, None
            listing.price, listing.currency = raw.price, raw.currency
            change = ChangeKind.PRICE
    # An edit is a changed title or a condition changed from one value to another. A terser card that omits
    # a field, or a fuller one that fills it in, is not an edit.
    edited = raw.title != listing.title or bool(
        raw.condition and listing.condition and raw.condition != listing.condition
    )
    _fill(listing, raw, only_missing=True, replace_description=raw.description_complete)
    if authoritative:
        # The ad page beats a feed card's guess about delivery and where the item is.
        if raw.shipping_available is not None:
            listing.shipping_available = raw.shipping_available
        if raw.country:
            listing.country = raw.country
        classify(listing)
    if raw.condition and raw.condition != listing.condition:
        listing.condition = raw.condition
    listing.content_hash = content_hash(raw, listing.condition)
    if edited:
        change = change or ChangeKind.CONTENT
    if change:
        _observe(session, listing, change, run_id, at)

    state_result = AvailabilityResult(seen_state, None, evidence)
    apply_availability(session, listing, state_result, method, run_id, at)
    return listing, change


def _fill(listing: Listing, raw: RawListing, only_missing: bool = False, replace_description: bool = True) -> None:
    """Copy adapter fields onto the listing. Search cards are terser than ad pages, so on updates only gaps
    are filled, plus the title, and the description when the new one is complete (not a feed snippet)."""
    values = {
        "canonical_url": raw.url,
        "title": raw.title[:300],
        "description": raw.description,
        "price": raw.price,
        "currency": raw.currency,
        "negotiable": raw.negotiable,
        "condition": raw.condition,
        "city": raw.city,
        "region": raw.region,
        "lat": raw.lat,
        "lon": raw.lon,
        "shipping_available": raw.shipping_available,
        "source_category": raw.category,
        "image_url": raw.photos[0] if raw.photos else None,
        "photos": raw.photos,
        "posted_at": _naive(raw.posted_at),
        "valid_to": _naive(raw.valid_to),
        "is_business": raw.is_business,
    }
    always_update = {"title", "valid_to", "canonical_url"} | ({"description"} if replace_description else set())
    for name, value in values.items():
        if value in (None, [], ""):
            continue
        if only_missing and name not in always_update and getattr(listing, name) not in (None, [], ""):
            continue
        setattr(listing, name, value)
    classify(listing)


def classify(listing: Listing) -> None:
    """Derived flags; recomputed on every upsert and by `retroradar reclassify` when the rules change."""
    listing.is_relevant = is_relevant(listing.title, listing.description)
    listing.is_broken = is_broken(listing.title, listing.description)
    listing.pickup_only = is_pickup_only(listing.shipping_available, listing.title, listing.description)
    model = identify(listing.title)
    listing.model_key = model.key if model else None


def _naive(dt: datetime | None) -> datetime | None:
    """SQLite stores naive datetimes; everything stored is UTC."""
    return dt.replace(tzinfo=None) if dt and dt.tzinfo else dt
