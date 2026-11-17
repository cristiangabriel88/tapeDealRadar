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
        C,
        "https://www.vinted.ro",
        "Protected by DataDome anti-bot. Capture listings with the bookmarklet.",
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
        P,
        "https://www.anuntul.ro",
        "Allowed by robots.txt but low audio volume; planned.",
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
        C,
        "https://www.kleinanzeigen.de",
        "Akamai bot protection. Capture, or saved-search emails (planned).",
    ),
    SourceDef(
        "marktplaats",
        "Marktplaats.nl",
        "NL",
        "EU",
        P,
        "https://www.marktplaats.nl",
        "Search pages allowed by robots.txt; experimental adapter planned.",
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
    from retroradar.sources.lajumate import LaJumateAdapter
    from retroradar.sources.olx import OlxAdapter
    from retroradar.sources.publi24 import Publi24Adapter

    return {cls.key: cls for cls in (OlxAdapter, Publi24Adapter, LaJumateAdapter)}


def make_adapter(key: str, client: PoliteClient) -> SourceAdapter:
    return adapter_classes()[key](client)


def sync_sources(session: Session) -> dict[str, Source]:
    """Create or update source rows from SOURCE_DEFS. User choices (enabled) are preserved."""
    existing = {s.key: s for s in session.scalars(select(Source))}
    for order, d in enumerate(SOURCE_DEFS):
        src = existing.get(d.key)
        if src is None:
            src = Source(key=d.key, enabled=d.mode == SourceMode.AUTO)
            session.add(src)
            existing[d.key] = src
        src.name, src.country, src.region, src.mode = d.name, d.country, d.region, d.mode
        src.homepage, src.status_note, src.sort_order = d.homepage, d.note, order
    session.flush()
    return existing
