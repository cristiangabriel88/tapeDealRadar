from sqlalchemy import select

from retroradar.db import session_scope
from retroradar.jobs.sweep import SweepSettings
from retroradar.models import Source
from retroradar.pipeline.valuation import Assumptions
from retroradar.web.queries import DisplaySettings
from tests.conftest import csrf_from
from tests.integration.test_web_broken import _seed as seed_broken
from tests.integration.test_web_deals import _seed as seed_deals


def _post(client, path: str, data: dict):
    token = csrf_from(client.get("/settings").text)
    return client.post(path, data={"csrf_token": token} | data, follow_redirects=False)


def _load(client, cls):
    with session_scope(client.app.state.session_factory) as s:
        return cls.load(s)


def test_settings_page_has_every_section(logged_in):
    html = logged_in.get("/settings").text
    for section in ("costs", "sweep", "sources", "display"):
        assert f'id="{section}"' in html and f'action="/settings/{section}"' in html
    assert '<a href="/settings" class="rail-link is-active"' in html
    assert "Next sweep:" in html


def test_every_section_needs_csrf(logged_in):
    for section in ("costs", "sweep", "sources", "display"):
        assert logged_in.post(f"/settings/{section}", data={}).status_code == 403


def test_costs_change_the_broken_estimates(logged_in):
    seed_broken(logged_in)
    resp = _post(logged_in, "/settings/costs", {"repair_cost": "0", "haggle_pct": "500"})
    assert resp.status_code == 303 and resp.headers["location"] == "/settings?saved=costs#costs"
    a = _load(logged_in, Assumptions)
    assert a.repair_cost == 0 and a.haggle_pct == 10  # out-of-range value ignored
    assert "+675 RON" in logged_in.get("/broken").text
    assert "Saved" in logged_in.get("/settings?saved=costs").text


def test_sweep_settings_are_validated(logged_in):
    good = {"enabled": "1", "time": "06:30", "catchup_until": "10:00", "verify_cap": "10", "parallel": "2"}
    for bad in ({"time": "25:00"}, {"catchup_until": "06:00"}, {"parallel": "0"}, {"verify_cap": "2.5"}):
        resp = _post(logged_in, "/settings/sweep", good | bad)
        assert resp.status_code == 400 and 'class="settings-error"' in resp.text
        assert _load(logged_in, SweepSettings) == SweepSettings()  # nothing stored
    assert _post(logged_in, "/settings/sweep", good).status_code == 303
    assert _load(logged_in, SweepSettings) == SweepSettings(True, "06:30", "10:00", 10, 2)
    _post(logged_in, "/settings/sweep", {k: v for k, v in good.items() if k != "enabled"})
    assert _load(logged_in, SweepSettings).enabled is False
    assert "The daily sweep is off" in logged_in.get("/settings").text


def test_marketplaces_can_be_switched_off(logged_in):
    _post(logged_in, "/settings/sources", {"enabled": ["olx", "vinted"]})
    with session_scope(logged_in.app.state.session_factory) as s:
        on = {src.key for src in s.scalars(select(Source).where(Source.enabled.is_(True)))}
    assert on == {"olx", "vinted"}


def test_display_defaults_shape_a_fresh_deals_page(logged_in):
    seed_deals(logged_in)
    _post(logged_in, "/settings/display", {"region": "EU", "avail": "all", "sort": "price_asc", "relevant": "1"})
    assert _load(logged_in, DisplaySettings) == DisplaySettings("EU", "all", "price_asc", "1", False)
    html = logged_in.get("/deals").text
    assert "WM-DD9" in html and "Akai GX-F91" not in html  # Europe only
    assert 'class="quirk"' not in html  # quirk line switched off
    assert "Akai GX-F91" in logged_in.get("/deals?region=RO").text  # the URL still wins
