"""Every marketplace RetroRadar knows about, including the ones it may not automate, and why.

Access notes reflect checks of each site's robots.txt and anti-bot behaviour made on 2026-11-17 (see
docs/PLAN.md). A source is only AUTO when its public pages are allowed by robots.txt and reachable
without bypassing any protection.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from retroradar.models import Source, SourceMode
from retroradar.sources.base import SourceAdapter
from retroradar.sources.http import PoliteClient


@dataclass(frozen=True)
class SourceDef:
    key: str
    name: str
    country: str
    region: str
    mode: SourceMode
    homepage: str
    note: str


A, C, P = SourceMode.AUTO, SourceMode.CAPTURE_ONLY, SourceMode.PLANNED

SOURCE_DEFS: list[SourceDef] = [
    SourceDef(
        "olx",
        "OLX.ro",
        "RO",
        "RO",
        A,
        "https://www.olx.ro",
        "Audio category feeds + daily model searches. robots.txt allows these pages.",
    ),
    SourceDef(
        "publi24",
        "Publi24.ro",
        "RO",
        "RO",
        A,
        "https://www.publi24.ro",
        "Audio-Video category feed only: robots.txt disallows keyword search (/anunturi/?, /Search/).",
    ),
    SourceDef(
        "lajumate",
        "LaJumate.ro",
        "RO",
        "RO",
        A,
        "https://lajumate.ro",
        "Audio category feeds only: robots.txt disallows search (/search?q=).",
    ),
    SourceDef(
        "okazii",
        "Okazii.ro",
        "RO",
        "RO",
        C,
        "https://www.okazii.ro",
        "Serves a Cloudflare challenge to automated clients. Capture listings with the bookmarklet.",
    ),
    SourceDef(
        "vinted",
        "Vinted.ro",
        "RO",
        "RO",
        A,
        "https://www.vinted.ro",
        "Tape/Walkman/MiniDisc categories + daily searches. Includes items from PL, CZ, HU, GR, HR you can buy "
        "from Romania (Vinted ships everything). DataDome-protected: a challenge stops the source, never bypassed.",
    ),
    SourceDef(
        "facebook",
        "Facebook Marketplace",
        "RO",
        "RO",
        C,
        "https://www.facebook.com/marketplace",
        "robots.txt disallows everything and the terms forbid automated collection. Capture only.",
    ),
    SourceDef(
        "retrospace",
        "Retrospace.ro (dealer)",
        "RO",
        "RO",
        P,
        "https://retrospace.ro",
        "Vintage hi-fi shop: planned as a source of dealer reference prices (retail ceiling).",
    ),
    SourceDef(
        "anuntul",
        "Anuntul.ro",
        "RO",
        "RO",
        A,
        "https://www.anuntul.ro",
        "TV/audio category + daily casetofon/magnetofon/walkman searches. Low volume.",
    ),
    SourceDef(
        "olx_bg",
        "OLX.bg",
        "BG",
        "EU",
        A,
        "https://www.olx.bg",
        "Daily searches (Bulgarian + brands). Same platform as OLX.ro; robots.txt allows /ads/q-…/ pages.",
    ),
    SourceDef(
        "olx_pl",
        "OLX.pl",
        "PL",
        "EU",
        A,
        "https://www.olx.pl",
        "Daily searches (Polish + brands). Same platform as OLX.ro; robots.txt allows /oferty/q-…/ pages.",
    ),
    SourceDef(
        "olx_pt",
        "OLX.pt",
        "PT",
        "EU",
        A,
        "https://www.olx.pt",
        "Daily searches (Portuguese + brands). Same platform as OLX.ro; robots.txt allows /ads/q-…/ pages.",
    ),
    SourceDef(
        "ebay",
        "eBay (DE/FR/IT/ES/UK)",
        "EU",
        "EU",
        C,
        "https://www.ebay.de",
        "Official API is partner-gated. Saved-search alert emails (planned IMAP import) or capture.",
    ),
    SourceDef(
        "kleinanzeigen",
        "Kleinanzeigen.de",
        "DE",
        "EU",
        A,
        "https://www.kleinanzeigen.de",
        "Audio & Hifi keyword searches (≤5 pages). robots.txt disallows /search, sorting and filter paths. "
        'Cards without "Versand möglich" count as pickup only until the ad page is checked.',
    ),
    SourceDef(
        "marktplaats",
        "Marktplaats.nl",
        "NL",
        "EU",
        A,
        "https://www.marktplaats.nl",
        "Cassettedecks + Walkman/MiniDisc categories (newest first) + daily searches (relevance order: robots.txt "
        "only allows sorting through a disallowed API).",
    ),
    SourceDef(
        "2dehands",
        "2dehands.be",
        "BE",
        "EU",
        A,
        "https://www.2dehands.be",
        "Same platform as Marktplaats: Cassettedecks + Walkman/MiniDisc categories + daily searches.",
    ),
    SourceDef(
        "bazos_cz",
        "Bazoš.cz",
        "CZ",
        "EU",
        A,
        "https://elektro.bazos.cz",
        "Hifi category (newest first) + daily keyword pages. robots.txt disallows its search, sorting and filters.",
    ),
    SourceDef(
        "bazos_sk",
        "Bazoš.sk",
        "SK",
        "EU",
        A,
        "https://elektro.bazos.sk",
        "Same as Bazoš.cz. Some ads appear on both sites under different ids.",
    ),
    SourceDef(
        "sscom",
        "ss.com (Latvia)",
        "LV",
        "EU",
        A,
        "https://www.ss.com",
        "Tape recorders + CD/MD players for-sale categories (newest first). Its keyword search is a form only.",
    ),
    SourceDef(
        "aukro",
        "Aukro.cz",
        "CZ",
        "EU",
        A,
        "https://aukro.cz",
        "Cassette-deck category + daily searches, newest first. Auctions show the current bid. "
        "Sellers from CZ/SK/HU/HR.",
    ),
    SourceDef(
        "bolha",
        "Bolha.com (Slovenia)",
        "SI",
        "EU",
        A,
        "https://www.bolha.com",
        "Cassette-deck + portable-player categories only: robots.txt disallows its search. ShieldSquare-protected.",
    ),
    SourceDef(
        "dba",
        "DBA.dk",
        "DK",
        "EU",
        A,
        "https://www.dba.dk",
        "Daily searches in relevance order (robots.txt disallows the sort parameter).",
    ),
    SourceDef(
        "tori",
        "Tori.fi",
        "FI",
        "EU",
        A,
        "https://www.tori.fi",
        "Daily searches in relevance order (robots.txt disallows the sort parameter).",
    ),
    SourceDef(
        "blocket",
        "Blocket.se",
        "SE",
        "EU",
        C,
        "https://www.blocket.se",
        "robots.txt: crawling is prohibited without written permission. Capture only.",
    ),
    SourceDef(
        "njuskalo",
        "Njuškalo.hr",
        "HR",
        "EU",
        C,
        "https://www.njuskalo.hr",
        "ShieldSquare blocks automated clients (even robots.txt). Capture only.",
    ),
    SourceDef(
        "leboncoin",
        "Leboncoin.fr",
        "FR",
        "EU",
        C,
        "https://www.leboncoin.fr",
        "robots.txt forbids automated access; DataDome. Capture only.",
    ),
    SourceDef(
        "willhaben",
        "Willhaben.at",
        "AT",
        "EU",
        C,
        "https://www.willhaben.at",
        "robots.txt forbids robots. Capture only.",
    ),
    SourceDef(
        "subito",
        "Subito.it",
        "IT",
        "EU",
        C,
        "https://www.subito.it",
        "Akamai blocks automated clients. Capture only.",
    ),
    SourceDef(
        "allegro",
        "Allegro.pl",
        "PL",
        "EU",
        C,
        "https://allegro.pl",
        "Listing search is not in the public API; DataDome. Capture only.",
    ),
    SourceDef(
        "wallapop",
        "Wallapop",
        "ES",
        "EU",
        C,
        "https://es.wallapop.com",
        "robots.txt disallows search. Capture only.",
    ),
    SourceDef(
        "reverb",
        "Reverb",
        "US",
        "EU",
        P,
        "https://reverb.com",
        "Public listings API exists; international prices. Planned (optional).",
    ),
    SourceDef(
        "capture",
        "Captured / imported",
        "RO",
        "RO",
        C,
        "",
        "Listings you captured with the bookmarklet from any other site.",
    ),
]


def adapter_classes() -> dict[str, type[SourceAdapter]]:
    from retroradar.sources.anuntul import AnuntulAdapter
    from retroradar.sources.aukro import AukroAdapter
    from retroradar.sources.bazos import BazosCzAdapter, BazosSkAdapter
    from retroradar.sources.bolha import BolhaAdapter
    from retroradar.sources.kleinanzeigen import KleinanzeigenAdapter
    from retroradar.sources.lajumate import LaJumateAdapter
    from retroradar.sources.marktplaats import MarktplaatsAdapter, TweedehandsAdapter
    from retroradar.sources.nordic import DbaAdapter, ToriAdapter
    from retroradar.sources.olx import OlxAdapter, OlxBgAdapter, OlxPlAdapter, OlxPtAdapter
    from retroradar.sources.publi24 import Publi24Adapter
    from retroradar.sources.sscom import SsComAdapter
    from retroradar.sources.vinted import VintedAdapter

    adapters = (
        OlxAdapter, Publi24Adapter, LaJumateAdapter, VintedAdapter, AnuntulAdapter,
        OlxBgAdapter, OlxPlAdapter, OlxPtAdapter, KleinanzeigenAdapter, MarktplaatsAdapter, TweedehandsAdapter,
        BazosCzAdapter, BazosSkAdapter, AukroAdapter, BolhaAdapter, SsComAdapter, DbaAdapter, ToriAdapter,
    )  # fmt: skip
    return {cls.key: cls for cls in adapters}


def make_adapter(key: str, client: PoliteClient) -> SourceAdapter:
    return adapter_classes()[key](client)


def sync_sources(session: Session) -> dict[str, Source]:
    """Create or update source rows from SOURCE_DEFS. User choices (enabled) are preserved, except that a source
    which just became automated (an adapter was built) is switched on once."""
    existing = {s.key: s for s in session.scalars(select(Source))}
    for order, d in enumerate(SOURCE_DEFS):
        src = existing.get(d.key)
        if src is None:
            src = Source(key=d.key, enabled=d.mode == SourceMode.AUTO)
            session.add(src)
            existing[d.key] = src
        elif src.mode != d.mode and d.mode == SourceMode.AUTO:
            src.enabled = True
        src.name, src.country, src.region, src.mode = d.name, d.country, d.region, d.mode
        src.homepage, src.status_note, src.sort_order = d.homepage, d.note, order
    session.flush()
    return existing
