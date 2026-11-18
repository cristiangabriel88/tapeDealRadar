import re

from sqlalchemy import select
from starlette.datastructures import QueryParams

from retroradar.db import session_scope
from retroradar.models import Availability, JobRequest, Listing
from retroradar.pipeline.ingest import apply_availability, upsert_listing
from retroradar.sources.base import AvailabilityResult, RawListing
from retroradar.sources.registry import sync_sources
from retroradar.web.queries import DealFilters
from tests.conftest import csrf_from


def _seed(app_client) -> dict[str, int]:
    factory = app_client.app.state.session_factory
    ids = {}
    with session_scope(factory) as s:
        src = sync_sources(s)
        ro, _ = upsert_listing(
            s,
            src["olx"],
            RawListing(
                "111",
                "https://www.olx.ro/d/oferta/deck-akai-gx-f91-ID111.html",
                "Deck Akai GX-F91 defect",
                price=650,
                currency="RON",
                city="Bucuresti",
            ),
        )
        eu, _ = upsert_listing(
            s,
            src["ebay"],
            RawListing(
                "222",
                "https://www.ebay.de/itm/222",
                "Sony Walkman WM-DD9 defekt",
                price=120,
                currency="EUR",
                country="DE",
            ),
            seen_state=Availability.USER_CAPTURED,
            method="USER_CAPTURE",
            evidence="captured",
        )
        gone, _ = upsert_listing(
            s,
            src["publi24"],
            RawListing(
                "a" * 32,
                f"https://www.publi24.ro/anunturi/x/anunt/y/{'a' * 32}.html",
                "Casetofon Pioneer CT-F1250",
                price=900,
                currency="RON",
            ),
        )
        apply_availability(s, gone, AvailabilityResult(Availability.REMOVED, 410, "HTTP 410"), "DETAIL_PAGE")
        speakers, _ = upsert_listing(
            s,
            src["lajumate"],
            RawListing("333", "https://lajumate.ro/ad/boxe-jbl-333", "Boxe JBL Charge 5", price=400, currency="RON"),
        )
        s.flush()
        ids = {"ro": ro.id, "eu": eu.id, "gone": gone.id, "speakers": speakers.id}
    return ids


def _card_links(html: str) -> list[str]:
    return re.findall(r'<a class="btn btn-primary btn-sm" href="([^"]+)" target="_blank"', html)


def test_cards_link_to_the_stored_original_url(logged_in):
    _seed(logged_in)
    html = logged_in.get("/deals?avail=all").text
    assert sorted(_card_links(html)) == sorted(
        [
            "https://www.olx.ro/d/oferta/deck-akai-gx-f91-ID111.html",
            "https://www.ebay.de/itm/222",
            f"https://www.publi24.ro/anunturi/x/anunt/y/{'a' * 32}.html",
        ]
    )
    assert 'rel="noopener noreferrer"' in html


def test_region_filter_separates_romania_and_europe(logged_in):
    _seed(logged_in)
    ro = logged_in.get("/deals?region=RO").text
    eu = logged_in.get("/deals?region=EU").text
    assert "Akai GX-F91" in ro and "WM-DD9" not in ro
    assert "WM-DD9" in eu and "Akai GX-F91" not in eu


def test_default_view_hides_gone_and_non_tape_listings(logged_in):
    _seed(logged_in)
    html = logged_in.get("/deals").text
    assert "Akai GX-F91" in html
    assert "CT-F1250" not in html  # removed
    assert "JBL" not in html  # not tape gear
    assert "JBL" in logged_in.get("/deals?relevant=&avail=all").text
    assert "CT-F1250" in logged_in.get("/deals?avail=gone").text


def test_unticking_tape_gear_only_sticks(logged_in):
    _seed(logged_in)
    # The filter form sends f=1 and leaves an unticked checkbox out entirely.
    assert "JBL" in logged_in.get("/deals?f=1&q=&avail=all&sort=newest").text
    assert "JBL" not in logged_in.get("/deals?avail=all").text  # no form involved: the default applies
    # "Show more" links are built with query_string and must keep the box unticked.
    flt = DealFilters.from_query(QueryParams("f=1&avail=all"))
    more = DealFilters.from_query(QueryParams(flt.query_string(offset=48)))
    assert flt.relevant == more.relevant == "" and more.offset == 48


def test_cards_show_a_quirk_for_tape_gear_only(logged_in):
    ids = _seed(logged_in)
    html = logged_in.get("/deals?relevant=&avail=all").text
    assert html.count('class="quirk"') == 3  # Akai, Walkman, Pioneer; not the JBL speaker
    assert "Glass-ferrite GX heads" in html
    assert "Disc Drive" in logged_in.get(f"/listing/{ids['eu']}").text


def test_brand_filter_matches_any_ticked_brand(logged_in):
    _seed(logged_in)
    both = logged_in.get("/deals?avail=all&brand=akai&brand=sony").text
    assert "Akai GX-F91" in both and "WM-DD9" in both and "CT-F1250" not in both
    only_sony = logged_in.get("/deals?avail=all&brand=sony").text
    assert "WM-DD9" in only_sony and "Akai GX-F91" not in only_sony
    # nothing ticked (or only unknown values) means no brand filter
    assert "CT-F1250" in logged_in.get("/deals?avail=all&brand=nosuchbrand").text


def test_show_more_keeps_brand_filter():
    from retroradar.web.queries import DealFilters

    qs = DealFilters(brand=["akai", "sony"]).query_string(offset=48)
    assert "brand=akai&brand=sony" in qs and "offset=48" in qs


def test_htmx_filter_returns_partial(logged_in):
    _seed(logged_in)
    resp = logged_in.get("/deals?q=akai", headers={"HX-Request": "true"})
    assert resp.status_code == 200
    assert resp.text.lstrip().startswith('<section id="results"')
    assert "Akai GX-F91" in resp.text and "WM-DD9" not in resp.text


def test_listing_detail_shows_evidence(logged_in):
    ids = _seed(logged_in)
    html = logged_in.get(f"/listing/{ids['gone']}").text
    assert "Removed" in html and "HTTP 410" in html
    assert logged_in.get("/listing/999999").status_code == 404


def test_listing_detail_photo_carousel(logged_in):
    ids = _seed(logged_in)
    photos = [f"https://img.example/{n}.jpg" for n in range(3)]
    with session_scope(logged_in.app.state.session_factory) as s:
        s.get(Listing, ids["ro"]).photos = photos
        s.get(Listing, ids["gone"]).photos = photos[:1]
    html = logged_in.get(f"/listing/{ids['ro']}").text
    assert "data-gallery-main" in html and "1 / 3" in html
    assert re.findall(r'<a href="([^"]+)" class="gallery-thumb', html) == photos
    single = logged_in.get(f"/listing/{ids['gone']}").text
    assert "data-gallery-main" in single and "gallery-thumb" not in single and "gallery-arrow" not in single


def test_recheck_and_sweep_buttons_enqueue_jobs(logged_in):
    ids = _seed(logged_in)
    token = csrf_from(logged_in.get("/sources").text)
    headers = {"X-CSRF-Token": token, "HX-Request": "true"}
    assert "Re-checking" in logged_in.post(f"/listing/{ids['ro']}/recheck", headers=headers).text
    logged_in.post(f"/listing/{ids['ro']}/recheck", headers=headers)  # no duplicate while pending
    assert "Sweep queued" in logged_in.post("/sweep", headers=headers).text
    logged_in.post("/sweep", headers=headers)
    factory = logged_in.app.state.session_factory
    with session_scope(factory) as s:
        kinds = sorted(j.kind for j in s.scalars(select(JobRequest)))
        assert kinds == ["recheck_listing", "run_sweep"]
        # captured listings from capture-only sources can't be re-checked automatically
        assert s.get(Listing, ids["eu"]).source.key == "ebay"
    assert "isn't possible" in logged_in.get(f"/listing/{ids['eu']}").text


def test_sources_page_lists_capture_only_reasons(logged_in):
    html = logged_in.get("/sources").text
    for name in ("OLX.ro", "Publi24.ro", "LaJumate.ro", "Okazii.ro", "Vinted.ro", "Facebook Marketplace"):
        assert name in html
    assert "DataDome" in html and "Cloudflare challenge" in html
