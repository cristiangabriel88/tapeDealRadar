"""Acceptance criteria 3-6: no duplicates, price drops detected, honest availability states."""

from sqlalchemy import func, select

from retroradar.db import session_scope
from retroradar.models import Availability, AvailabilityCheck, ChangeKind, Listing, ListingObservation, Source
from retroradar.pipeline.ingest import apply_availability, upsert_listing
from retroradar.sources.base import AvailabilityResult, RawListing
from retroradar.sources.registry import sync_sources


def _raw(price=500.0, title="Casetofon Akai GX-F91 defect") -> RawListing:
    return RawListing(
        source_listing_id="123",
        url="https://www.olx.ro/d/oferta/akai-ID123.html",
        title=title,
        price=price,
        currency="RON",
        city="Bucuresti",
    )


def _olx(s) -> Source:
    return sync_sources(s)["olx"]


def test_repeated_collection_creates_no_duplicates(session_factory):
    for _ in range(3):
        with session_scope(session_factory) as s:
            upsert_listing(s, _olx(s), _raw())
    with session_scope(session_factory) as s:
        assert s.scalar(select(func.count(Listing.id))) == 1
        assert s.scalar(select(func.count(ListingObservation.id))) == 1  # only the NEW observation
        listing = s.scalar(select(Listing))
        assert listing.is_relevant
        assert listing.availability == Availability.LIKELY_ACTIVE
        assert listing.canonical_url == "https://www.olx.ro/d/oferta/akai-ID123.html"


def test_price_reduction_is_detected(session_factory):
    with session_scope(session_factory) as s:
        upsert_listing(s, _olx(s), _raw(price=500))
    with session_scope(session_factory) as s:
        listing, change = upsert_listing(s, _olx(s), _raw(price=420))
        assert change == ChangeKind.PRICE
        assert listing.previous_price == 500 and listing.price == 420
        assert listing.price_dropped
    with session_scope(session_factory) as s:
        kinds = s.scalars(select(ListingObservation.kind).order_by(ListingObservation.id)).all()
        assert kinds == [ChangeKind.NEW, ChangeKind.PRICE]


def test_currency_switch_is_not_a_price_drop(session_factory):
    # Live case: Publi24's card showed 535 RON (converted) for an ad whose own page says 100 EUR.
    with session_scope(session_factory) as s:
        upsert_listing(s, _olx(s), _raw(price=535))
    with session_scope(session_factory) as s:
        eur = _raw(price=100)
        eur.currency = "EUR"
        listing, change = upsert_listing(s, _olx(s), eur)  # from a feed card: not allowed to switch currency
        assert change is None and (listing.price, listing.currency) == (535, "RON")
        listing, change = upsert_listing(s, _olx(s), eur, method="DETAIL_PAGE", evidence="ad page")
        assert change == ChangeKind.PRICE
        assert (listing.price, listing.currency) == (100, "EUR")
        assert listing.previous_price is None and not listing.price_dropped


def test_card_without_condition_is_not_an_edit(session_factory):
    # Live case: LaJumate's promoted block omits the condition that the normal list includes, and either
    # one may be seen first.
    full = _raw()
    full.condition = "Utilizat"
    with session_scope(session_factory) as s:
        upsert_listing(s, _olx(s), _raw())  # first seen without a condition
    for _ in range(3):
        with session_scope(session_factory) as s:
            for raw in (_raw(), full):
                _, change = upsert_listing(s, _olx(s), raw)
                assert change is None


def test_feed_snippet_does_not_replace_full_description(session_factory):
    with session_scope(session_factory) as s:
        full = _raw()
        full.description = "Full description from the ad page, with every detail about the fault."
        upsert_listing(s, _olx(s), full, method="DETAIL_PAGE", evidence="ad page")
    with session_scope(session_factory) as s:
        snippet = _raw()
        snippet.description, snippet.description_complete = "Full description from...", False
        listing, change = upsert_listing(s, _olx(s), snippet)
        assert change is None
        assert listing.description.startswith("Full description from the ad page")


def test_removed_listing_is_never_verified_active(session_factory):
    with session_scope(session_factory) as s:
        listing, _ = upsert_listing(s, _olx(s), _raw())
        apply_availability(s, listing, AvailabilityResult(Availability.REMOVED, 404, "HTTP 404"), "DETAIL_PAGE")
        assert listing.availability == Availability.REMOVED
        assert listing.last_verified_at is None


def test_block_does_not_overwrite_known_state(session_factory):
    with session_scope(session_factory) as s:
        listing, _ = upsert_listing(s, _olx(s), _raw())
        apply_availability(s, listing, AvailabilityResult(Availability.VERIFIED_ACTIVE, 200, "active"), "DETAIL_PAGE")
        applied = apply_availability(
            s, listing, AvailabilityResult(Availability.ACCESS_BLOCKED, 403, "challenge"), "DETAIL_PAGE"
        )
        assert not applied
        assert listing.availability == Availability.VERIFIED_ACTIVE
        s.flush()
        last = s.scalar(select(AvailabilityCheck).order_by(AvailabilityCheck.id.desc()))
        assert last.result == Availability.ACCESS_BLOCKED  # still recorded, as evidence of the block
        assert last.applied is False


def test_search_sighting_does_not_downgrade_verified(session_factory):
    with session_scope(session_factory) as s:
        listing, _ = upsert_listing(s, _olx(s), _raw())
        apply_availability(s, listing, AvailabilityResult(Availability.VERIFIED_ACTIVE, 200, "active"), "DETAIL_PAGE")
        upsert_listing(s, _olx(s), _raw())
        assert listing.availability == Availability.VERIFIED_ACTIVE


def test_sources_registry_lists_capture_only_with_reasons(session_factory):
    with session_scope(session_factory) as s:
        sources = sync_sources(s)
        assert sources["olx"].mode == "AUTO" and sources["olx"].enabled
        for key in ("okazii", "facebook", "blocket", "njuskalo"):
            assert sources[key].mode == "CAPTURE_ONLY"
            assert not sources[key].enabled
            assert sources[key].status_note


def test_a_source_that_becomes_automated_is_switched_on(session_factory):
    with session_scope(session_factory) as s:
        vinted = sync_sources(s)["vinted"]
        vinted.mode, vinted.enabled = "CAPTURE_ONLY", False  # as stored before its adapter existed
        s.flush()
        assert sync_sources(s)["vinted"].enabled
        vinted.enabled = False  # the user's own choice afterwards sticks
        s.flush()
        assert not sync_sources(s)["vinted"].enabled
