"""Price lookups for the Broken tab: one OLX search per model, run after the 07:00 sweep or on demand.

For each clearly identified model among live broken listings, search OLX (the same /oferte/q-.../ pages the
daily sweep already reads; robots.txt allows them) and keep the results that are the same model, not broken,
and priced. A model is searched again after a week, or after a day when it still has too few prices; earlier
results are kept for half a year, so thin models gather prices over time.
Results are stored as comparables only, never as listings, so they don't show up in Deals.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from retroradar.db import session_scope
from retroradar.models import Listing, ModelPriceSearch
from retroradar.pipeline.repair import ModelId, is_broken, is_junk
from retroradar.pipeline.valuation import MIN_COMPS, effective_model
from retroradar.sources.http import AccessBlocked, PoliteClient
from retroradar.sources.olx import OlxAdapter, _query_feed
from retroradar.timeutil import ensure_utc, utcnow
from retroradar.web.queries import LIVE_STATES, VISIBLE

log = logging.getLogger(__name__)

REFRESH_AFTER = timedelta(days=7)
RETRY_THIN_AFTER = timedelta(days=1)
KEEP_FOUND_FOR = timedelta(days=180)


def _wanted_models(session: Session, listing_ids: list[int] | None) -> list[ModelId]:
    stmt = select(Listing).where(Listing.is_broken.is_(True))
    if listing_ids:
        stmt = stmt.where(Listing.id.in_(listing_ids))
    else:
        stmt = stmt.where(Listing.is_relevant.is_(True), Listing.availability.in_(LIVE_STATES), VISIBLE)
    models: dict[str, ModelId] = {}
    for listing in session.scalars(stmt.order_by(Listing.first_seen_at.desc())):
        model = effective_model(listing)
        if model and not is_junk(listing.title):
            models.setdefault(model.key, model)
    return list(models.values())


def _merge(previous: list[dict], fresh: list[dict]) -> list[dict]:
    """Fresh results, plus earlier ones not seen this time (sold or expired ads still show what the model asks)
    for KEEP_FOUND_FOR. OLX has only a handful of ads per model at any moment, so prices build up over time."""
    cutoff = utcnow() - KEEP_FOUND_FOR
    fresh_urls = {c["url"] for c in fresh}
    kept = [
        c
        for c in previous
        if c["url"] not in fresh_urls
        and c.get("found_at")
        and ensure_utc(datetime.fromisoformat(c["found_at"])) > cutoff
    ]
    return fresh + kept


def _due(search: ModelPriceSearch | None, now) -> bool:
    if search is None:
        return True
    age = now - search.searched_at
    return age >= REFRESH_AFTER or (len(search.comps or []) < MIN_COMPS and age >= RETRY_THIN_AFTER)


def run_repair_estimates(
    factory: sessionmaker[Session],
    client_factory: Callable[[], PoliteClient] = PoliteClient,
    cap: int = 30,
    listing_ids: list[int] | None = None,
    force: bool = False,
    progress: Callable[[str], None] = lambda _msg: None,
) -> dict:
    now = utcnow().replace(tzinfo=None)
    with session_scope(factory) as s:
        searches = {row.model_key: row for row in s.scalars(select(ModelPriceSearch))}
        todo = [m for m in _wanted_models(s, listing_ids) if force or _due(searches.get(m.key), now)][:cap]
        s.expunge_all()
    progress(f"Price lookups: {len(todo)} model(s) to search on OLX")

    done = {"searched": 0, "comps": 0, "failed": 0, "blocked": False}
    with client_factory() as client:
        adapter = OlxAdapter(client)
        for model in todo:
            status, error, comps = "OK", None, []
            try:
                page = adapter.fetch_page(_query_feed(model.query), 1)
                comps = [
                    {
                        "title": raw.title,
                        "price": raw.price,
                        "currency": raw.currency,
                        "url": raw.url,
                        "posted_at": raw.posted_at.isoformat() if raw.posted_at else None,
                        "found_at": utcnow().isoformat(),
                    }
                    for raw in page.listings
                    if raw.price and model.matches(raw.title) and not is_broken(raw.title, raw.description)
                    and not is_junk(raw.title)
                ]  # fmt: skip
            except AccessBlocked as exc:
                status, error = "BLOCKED", str(exc)[:300]
            except Exception as exc:  # one model failing must not stop the rest
                log.exception("price search failed", extra={"model": model.key})
                status, error = "FAILED", f"{type(exc).__name__}: {exc}"[:300]
            with session_scope(factory) as s:
                row = s.get(ModelPriceSearch, model.key) or ModelPriceSearch(model_key=model.key)
                row.query, row.searched_at, row.status, row.error = model.query, utcnow(), status, error
                row.comps = _merge(row.comps or [], comps)
                s.add(row)
                total = len(row.comps)
            done["searched"] += 1
            done["comps"] += len(comps)
            progress(f"  {model.label}: {status}, {len(comps)} prices found, {total} kept")
            if status == "BLOCKED":
                done["blocked"] = True
                break  # stop asking a site that refuses us
            done["failed"] += status == "FAILED"
    return done
