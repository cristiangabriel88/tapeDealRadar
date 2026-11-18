"""The collection sweep: run at 07:00 by the worker, or on demand (Sources page button / `retroradar sweep`).

First the day's exchange rates (one ECB request, once a day), then per enabled automated source:
1. Read each newest-first feed page by page, stopping as soon as a page brings nothing new. A repeated sweep
   therefore costs about one request per feed.
2. Model/keyword query feeds run only on the first sweep of the local day.
3. Re-check relevant listings on their own ad pages (capped) to get VERIFIED/REMOVED evidence.

One source failing never stops the others, and a block is recorded as a block, not as listings disappearing.
Only one sweep runs at a time (a lock row in app_settings).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from retroradar.db import session_scope
from retroradar.fx import refresh_rates
from retroradar.models import (
    AppSetting,
    Availability,
    Listing,
    RunStatus,
    Source,
    SourceHealth,
    SourceMode,
    SourceRun,
)
from retroradar.models.settings import get_value, load_dataclass, save_dataclass, set_value
from retroradar.pipeline.ingest import apply_availability, upsert_listing
from retroradar.sources.base import AvailabilityResult, SourceAdapter
from retroradar.sources.http import AccessBlocked, PoliteClient, RobotsDisallowed
from retroradar.sources.registry import adapter_classes, make_adapter, sync_sources
from retroradar.timeutil import ensure_utc, local_date, utcnow

log = logging.getLogger(__name__)

LOCK_KEY = "sweep.lock"
LAST_DAILY_KEY = "sweep.last_daily_date"
LAST_SWEEP_KEY = "sweep.last"
STALE_LOCK = timedelta(hours=2)
REVERIFY_AFTER = timedelta(hours=20)


@dataclass
class SweepOptions:
    sources: list[str] | None = None  # None = all enabled automated sources
    include_daily: bool | None = None  # None = automatically, once per local day
    verify: bool = True
    verify_cap: int = 25  # ad-page checks per source per sweep
    trigger: str = "manual"
    parallel: int = 4  # sources swept at the same time (never two requests at once to one site)


SWEEP_SETTINGS_KEY = "sweep.settings"


@dataclass
class SweepSettings:
    """The daily sweep as set on the Settings page. Still once a day; the worker picks changes up within a minute."""

    enabled: bool = True
    time: str = "07:00"  # local time, HH:MM
    catchup_until: str = "11:00"  # a sweep missed while the machine was off runs on start-up until then
    verify_cap: int = 25
    parallel: int = 4

    @classmethod
    def load(cls, session: Session) -> SweepSettings:
        return load_dataclass(session, cls, SWEEP_SETTINGS_KEY)

    def save(self, session: Session) -> None:
        save_dataclass(session, self, SWEEP_SETTINGS_KEY)

    def options(self, **overrides) -> SweepOptions:
        return SweepOptions(verify_cap=self.verify_cap, parallel=self.parallel, **overrides)


@dataclass
class SourceSummary:
    key: str
    status: str = "SUCCESS"
    requests: int = 0
    seen: int = 0
    new: int = 0
    changed: int = 0
    verified: int = 0
    gone: int = 0
    errors: list[str] = field(default_factory=list)


class SweepAlreadyRunning(Exception):
    pass


# -- lock ---------------------------------------------------------------------------------------------------------


def _acquire_lock(factory: sessionmaker[Session], trigger: str) -> None:
    now = utcnow()
    try:
        with session_scope(factory) as s:
            s.add(AppSetting(key=LOCK_KEY, value={"since": now.isoformat(), "trigger": trigger}))
    except IntegrityError:
        with session_scope(factory) as s:
            row = s.get(AppSetting, LOCK_KEY)
            since = datetime.fromisoformat(row.value["since"])
            if now - since < STALE_LOCK:
                raise SweepAlreadyRunning(f"a sweep has been running since {since:%H:%M} UTC") from None
            log.warning("taking over a stale sweep lock", extra={"since": row.value["since"]})
            row.value = {"since": now.isoformat(), "trigger": trigger}


def _release_lock(factory: sessionmaker[Session]) -> None:
    with session_scope(factory) as s:
        row = s.get(AppSetting, LOCK_KEY)
        if row is not None:
            s.delete(row)


def sweep_running(session: Session) -> dict | None:
    return get_value(session, LOCK_KEY)


# -- sweep --------------------------------------------------------------------------------------------------------


def run_sweep(
    factory: sessionmaker[Session],
    options: SweepOptions | None = None,
    client_factory: Callable[[], PoliteClient] = PoliteClient,
    progress: Callable[[str], None] = lambda _msg: None,
) -> dict:
    options = options or SweepOptions()
    _acquire_lock(factory, options.trigger)
    started = utcnow()
    try:
        with session_scope(factory) as s:
            sources = sync_sources(s)
            include_daily = options.include_daily
            if include_daily is None:
                include_daily = get_value(s, LAST_DAILY_KEY) != local_date().isoformat()
            keys = [
                k
                for k, src in sources.items()
                if src.mode == SourceMode.AUTO
                and src.enabled
                and k in adapter_classes()
                and (options.sources is None or k in options.sources)
            ]
        progress(
            f"Sweep started: {', '.join(keys) or 'no enabled sources'}"
            f"{' (incl. daily searches)' if include_daily else ''}"
        )
        if fx := refresh_rates(factory, client_factory):
            progress(f"  Exchange rates: ECB {fx['date']}, 1 EUR = {fx['rates']['EUR']:.4f} RON")

        def sweep_one(key: str) -> SourceSummary | None:
            with client_factory() as client:
                adapter = make_adapter(key, client)
                # Sources with only daily searches (the foreign ones) have nothing to do on a later sweep that day.
                if not include_daily and all(feed.daily_only for feed in adapter.feeds()):
                    return None
                return _sweep_source(factory, key, adapter, client, options, include_daily, progress)

        # Every source is a different site, each with its own polite client, so a few run side by side.
        with ThreadPoolExecutor(max_workers=max(1, options.parallel)) as pool:
            summaries = [s for s in pool.map(sweep_one, keys) if s is not None]

        result = {
            "started_at": started.isoformat(),
            "finished_at": utcnow().isoformat(),
            "trigger": options.trigger,
            "daily": include_daily,
            "sources": [vars(s) for s in summaries],
            "new": sum(s.new for s in summaries),
            "requests": sum(s.requests for s in summaries),
        }
        with session_scope(factory) as s:
            set_value(s, LAST_SWEEP_KEY, result)
            if include_daily and any(sm.status != "FAILED" for sm in summaries):
                set_value(s, LAST_DAILY_KEY, local_date().isoformat())
        progress(f"Sweep finished: {result['new']} new listings, {result['requests']} requests")
        return result
    finally:
        _release_lock(factory)


def _sweep_source(
    factory: sessionmaker[Session],
    key: str,
    adapter: SourceAdapter,
    client: PoliteClient,
    options: SweepOptions,
    include_daily: bool,
    progress: Callable[[str], None],
) -> SourceSummary:
    summary = SourceSummary(key)
    with session_scope(factory) as s:
        source = s.scalar(select(Source).where(Source.key == key))
        run = SourceRun(source=source, trigger=options.trigger)
        s.add(run)
        s.flush()
        run_id, source_id = run.id, source.id

    pages_ok = 0
    blocked: AccessBlocked | None = None
    seen_ids: list[int] = []
    try:
        for feed in adapter.feeds():
            if feed.daily_only and not include_daily:
                continue
            for page in range(1, feed.max_pages + 1):
                try:
                    result = adapter.fetch_page(feed, page)
                except AccessBlocked:
                    raise
                except RobotsDisallowed as exc:
                    summary.errors.append(f"{feed.key}: {exc}")
                    break
                except Exception as exc:  # parsing/HTTP problem in one feed must not stop the others
                    log.exception("feed failed", extra={"source": key, "feed": feed.key, "page": page})
                    summary.errors.append(f"{feed.key} p{page}: {type(exc).__name__}: {exc}")
                    break
                pages_ok += 1
                new_organic = 0
                with session_scope(factory) as s:
                    source = s.get(Source, source_id)
                    for raw in result.listings:
                        if not raw.title or not raw.url:
                            continue
                        listing, change = upsert_listing(s, source, raw, run_id=run_id)
                        s.flush()
                        seen_ids.append(listing.id)
                        summary.seen += 1
                        if change is not None:
                            summary.changed += change != "NEW"
                            summary.new += change == "NEW"
                            new_organic += change == "NEW" and not raw.is_promoted
                progress(f"  {key} · {feed.label} p{page}: {len(result.listings)} listings, {new_organic} new")
                # Newest-first feed: once a page brings nothing new, the rest is already known.
                if not result.has_next or new_organic == 0:
                    break

        if options.verify:
            _verify(factory, key, adapter, source_id, run_id, options.verify_cap, summary, progress)
    except AccessBlocked as exc:
        blocked = exc
        summary.errors.append(str(exc))
        progress(f"  {key}: BLOCKED — {exc.reason}. Stopping this source; listing states are unchanged.")
    except Exception as exc:  # never leave a run half-recorded
        log.exception("source sweep failed", extra={"source": key})
        summary.errors.append(f"unexpected error: {type(exc).__name__}: {exc}")

    summary.requests = client.requests_made
    if blocked:
        summary.status = "FAILED" if pages_ok == 0 else "PARTIAL"
        health = SourceHealth.BLOCKED
    elif pages_ok == 0:
        summary.status, health = "FAILED", SourceHealth.DEGRADED
    elif summary.errors:
        summary.status, health = "PARTIAL", SourceHealth.DEGRADED
    else:
        health = SourceHealth.HEALTHY

    with session_scope(factory) as s:
        run = s.get(SourceRun, run_id)
        run.finished_at = utcnow()
        run.status = RunStatus(summary.status)
        run.requests, run.listings_seen = summary.requests, summary.seen
        run.listings_new, run.listings_changed = summary.new, summary.changed
        run.errors = summary.errors[:50]
        source = s.get(Source, source_id)
        source.health = health
        if pages_ok:
            source.last_success_at = run.finished_at
    return summary


def _verify(
    factory: sessionmaker[Session],
    key: str,
    adapter: SourceAdapter,
    source_id: int,
    run_id: int,
    cap: int,
    summary: SourceSummary,
    progress: Callable[[str], None],
) -> None:
    """Fetch the ad pages of the most interesting not-recently-verified listings."""
    cutoff = (utcnow() - REVERIFY_AFTER).replace(tzinfo=None)
    with session_scope(factory) as s:
        ids = s.scalars(
            select(Listing.id)
            .where(
                Listing.source_id == source_id,
                Listing.is_relevant.is_(True),
                Listing.availability.in_([Availability.LIKELY_ACTIVE, Availability.VERIFIED_ACTIVE]),
                or_(Listing.last_verified_at.is_(None), Listing.last_verified_at < cutoff),
            )
            .order_by(Listing.first_seen_at.desc())
            .limit(cap)
        ).all()
    for listing_id in ids:
        with session_scope(factory) as s:
            listing = s.get(Listing, listing_id)
            url = listing.canonical_url
        try:
            result = adapter.check(url)
        except AccessBlocked:
            raise  # stops this source; recorded by the caller
        except Exception as exc:
            summary.errors.append(f"check {url}: {type(exc).__name__}: {exc}")
            continue
        with session_scope(factory) as s:
            listing = s.get(Listing, listing_id)
            record_check(s, listing, result, "DETAIL_PAGE", run_id)
        summary.verified += result.state == Availability.VERIFIED_ACTIVE
        summary.gone += result.state.is_gone
    if ids:
        progress(f"  {key} · verified {len(ids)} ad pages: {summary.verified} active, {summary.gone} gone")


def record_check(s: Session, listing: Listing, result: AvailabilityResult, method: str, run_id: int | None = None):
    """Apply a detail-page check, refreshing listing data when the page was readable."""
    raw = result.listing
    if raw is not None and raw.source_listing_id == listing.source_listing_id:
        raw.url = listing.canonical_url  # keep the URL we already store
        upsert_listing(
            s,
            listing.source,
            raw,
            seen_state=result.state,
            method=method,
            evidence=result.evidence,
            run_id=run_id,
        )
        listing.last_seen_at = listing.availability_checked_at or utcnow()
    else:
        apply_availability(s, listing, result, method, run_id)


def recheck_listing(
    factory: sessionmaker[Session], listing_id: int, client_factory: Callable[[], PoliteClient] = PoliteClient
) -> dict:
    """User-triggered single-request availability check (only for automated sources)."""
    with session_scope(factory) as s:
        listing = s.get(Listing, listing_id)
        if listing is None:
            raise LookupError(f"listing {listing_id} not found")
        key, url = listing.source.key, listing.canonical_url
    if key not in adapter_classes():
        return {
            "state": None,
            "note": "This source can't be checked automatically. Open the listing to check.",
        }
    with client_factory() as client:
        try:
            result = make_adapter(key, client).check(url)
        except AccessBlocked as exc:
            result = AvailabilityResult(Availability.ACCESS_BLOCKED, exc.status, exc.reason)
    with session_scope(factory) as s:
        listing = s.get(Listing, listing_id)
        record_check(s, listing, result, "MANUAL_RECHECK")
        return {"state": str(listing.availability), "result": str(result.state), "evidence": result.evidence}


def last_sweep(session: Session) -> dict | None:
    data = get_value(session, LAST_SWEEP_KEY)
    if data:
        data = dict(data)
        data["finished_at_dt"] = ensure_utc(datetime.fromisoformat(data["finished_at"]))
    return data
