"""End-to-end sweep against recorded pages served by a mock transport (no network)."""

from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from retroradar.db import session_scope
from retroradar.jobs.sweep import (
    LOCK_KEY,
    SweepAlreadyRunning,
    SweepOptions,
    recheck_listing,
    run_sweep,
)
from retroradar.models import AppSetting, Availability, Listing, Source, SourceHealth, SourceRun
from retroradar.sources.http import PoliteClient

FIX = Path(__file__).parents[1] / "fixtures"
RO = ["olx", "publi24", "lajumate"]  # the sites FakeSites serves


def page(*parts) -> str:
    return FIX.joinpath(*parts).read_text(encoding="utf-8")


class FakeSites:
    """Routes requests to fixtures. `overrides` maps a URL substring to a (status, body, headers) response."""

    def __init__(self):
        self.overrides: dict[str, tuple[int, str, dict]] = {}
        self.requests: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append(url)
        for needle, (status, body, headers) in self.overrides.items():
            if needle in url:
                return httpx.Response(status, text=body, headers=headers)
        host, path = request.url.host, request.url.path
        if path == "/robots.txt":
            name = {"www.olx.ro": "olx", "www.publi24.ro": "p24", "lajumate.ro": "lj"}[host]
            return httpx.Response(200, text=page("robots", f"{name}.txt"))
        if host == "www.olx.ro":
            if path.startswith("/d/oferta/"):
                return httpx.Response(200, text=page("olx", "ad_active.html"))
            return httpx.Response(200, text=page("olx", "search_casetofon.html"))
        if host == "www.publi24.ro":
            if "/anunt/" in path:
                return httpx.Response(200, text=page("publi24", "ad_active.html"))
            return httpx.Response(200, text=page("publi24", "category_audio_video.html"))
        if host == "lajumate.ro":
            if path.startswith("/ad/"):
                return httpx.Response(200, text=page("lajumate", "ad_active.html"))
            return httpx.Response(200, text=page("lajumate", "category_audio_hifi.html"))
        return httpx.Response(404, text="not found")


@pytest.fixture
def sites():
    return FakeSites()


@pytest.fixture
def client_factory(sites):
    return lambda: PoliteClient(min_interval=0, jitter=0, transport=httpx.MockTransport(sites), sleep=lambda _s: None)


def test_sweep_collects_from_all_automated_sources(session_factory, client_factory, sites):
    result = run_sweep(session_factory, SweepOptions(sources=RO, include_daily=False, verify_cap=3), client_factory)
    by_key = {s["key"]: s for s in result["sources"]}
    assert set(by_key) == set(RO)
    assert all(s["status"] == "SUCCESS" for s in by_key.values()), by_key
    with session_scope(session_factory) as s:
        counts = dict(s.execute(select(Source.key, func.count(Listing.id)).join(Listing).group_by(Source.key)).all())
        assert counts["olx"] == 8 and counts["publi24"] == 8 and counts["lajumate"] == 7
        health = dict(s.execute(select(Source.key, Source.health)).all())
        assert all(health[key] == SourceHealth.HEALTHY for key in by_key)
        assert health["olx_pl"] == SourceHealth.UNKNOWN
    # Every request went to an allowed page; never to OLX's /api/ or a search URL that robots.txt forbids.
    assert not [u for u in sites.requests if "/api/" in u or "/search?" in u or "/anunturi/?" in u]


def test_second_sweep_stops_early_and_adds_nothing(session_factory, client_factory, sites):
    run_sweep(session_factory, SweepOptions(sources=RO, include_daily=False, verify=False), client_factory)
    first = len(sites.requests)
    result = run_sweep(session_factory, SweepOptions(sources=RO, include_daily=False, verify=False), client_factory)
    assert result["new"] == 0
    assert len(sites.requests) - first <= first  # stops after the first page of each feed
    with session_scope(session_factory) as s:
        assert s.scalar(select(func.count(Listing.id))) == 23


def test_blocked_source_does_not_stop_others_or_touch_listings(session_factory, client_factory, sites):
    run_sweep(session_factory, SweepOptions(sources=RO, include_daily=False, verify=False), client_factory)
    challenge = "<html><title>Just a moment...</title><script src='/cdn-cgi/challenge-platform/x'></script></html>"
    sites.overrides["publi24.ro/anunturi"] = (403, challenge, {})
    result = run_sweep(session_factory, SweepOptions(sources=RO, include_daily=False, verify=False), client_factory)
    by_key = {s["key"]: s for s in result["sources"]}
    assert by_key["publi24"]["status"] == "FAILED"
    assert by_key["olx"]["status"] == "SUCCESS" and by_key["lajumate"]["status"] == "SUCCESS"
    with session_scope(session_factory) as s:
        publi24 = s.scalar(select(Source).where(Source.key == "publi24"))
        assert publi24.health == SourceHealth.BLOCKED
        states = set(s.scalars(select(Listing.availability).where(Listing.source_id == publi24.id)))
        assert states == {Availability.LIKELY_ACTIVE}  # unchanged: a block says nothing about the listings


def test_verification_marks_removed_ads(session_factory, client_factory, sites):
    sites.overrides["/d/oferta/"] = (404, page("olx", "ad_removed_404.html"), {})
    run_sweep(session_factory, SweepOptions(sources=["olx"], include_daily=False, verify_cap=50), client_factory)
    with session_scope(session_factory) as s:
        relevant = s.scalars(select(Listing).where(Listing.is_relevant.is_(True))).all()
        assert relevant and all(lst.availability == Availability.REMOVED for lst in relevant)
        assert all(lst.last_verified_at is None for lst in relevant)


def test_recheck_one_listing(session_factory, client_factory):
    run_sweep(session_factory, SweepOptions(sources=["lajumate"], include_daily=False, verify=False), client_factory)
    with session_scope(session_factory) as s:
        listing_id = s.scalar(select(Listing.id).where(Listing.source_listing_id == "17121476"))
    out = recheck_listing(session_factory, listing_id, client_factory)
    assert out["state"] == Availability.VERIFIED_ACTIVE
    with session_scope(session_factory) as s:
        assert s.get(Listing, listing_id).last_verified_at is not None


def test_only_one_sweep_at_a_time(session_factory, client_factory):
    with session_scope(session_factory) as s:
        s.add(AppSetting(key=LOCK_KEY, value={"since": "2999-01-01T00:00:00+00:00", "trigger": "test"}))
    with pytest.raises(SweepAlreadyRunning):
        run_sweep(session_factory, SweepOptions(), client_factory)


def test_runs_are_recorded(session_factory, client_factory):
    options = SweepOptions(sources=RO, include_daily=False, verify=False, trigger="cli")
    run_sweep(session_factory, options, client_factory)
    with session_scope(session_factory) as s:
        runs = s.scalars(select(SourceRun)).all()
        assert len(runs) == 3
        assert all(r.finished_at and r.requests > 0 and r.trigger == "cli" for r in runs)
