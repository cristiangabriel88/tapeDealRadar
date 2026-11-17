"""Does an ad say it's pickup only?

Listings from outside Romania that are pickup only are hidden: driving to Germany for a deck doesn't pay. A source's
structured delivery field wins (Kleinanzeigen "Nur Abholung", Marktplaats "Ophalen"); when the source says
nothing, the ad text decides. Only explicit wording counts: "Abholung oder Versand" is not pickup only, and
neither is an OLX ad without OLX delivery, since sellers there still ship by arrangement.
"""

from __future__ import annotations

import re

from retroradar.pipeline.relevance import fold

# Folded text (no diacritics): EN, RO, DE, PL, BG, PT, NL, CZ/SK, SE/DK/FI, HR/SI, LV.
_PICKUP_ONLY = re.compile(
    r"\b(pick ?up only|collection only|local pickup only|no shipping|"
    r"doar predare personala|nu (trimit|livrez)|fara livrare|"
    r"nur (selbst)?abholung|nur an selbstabholer|kein versand|"
    r"(tylko|wylacznie) odbior osobisty|nie wysylam|brak wysylki|"
    r"само (лично|на място)|не изпращам|без изпращане|"
    r"(so|apenas) entrega em mao|nao envio|(so|apenas) (recolha|levantamento)|"
    r"(alleen|enkel) (ophalen|afhalen)|niet verzenden|(wordt )?niet verzonden|geen verzending|"
    r"(pouze|jen|len|iba) osobn[iy] (odber|predani|prevzatie)|len osobne|neposilam|neposielam|"
    r"не отправляю|только самовывоз|"
    r"endast (upphamtning|avhamtning)|skickas ej|kun afhentning|sendes ikke|vain nouto\w*|noudettava|ei postitusta|"
    r"samo osobno preuzimanje|ne saljem|samo osebni prevzem|ne posiljam|nesutu"
    r")\b"
)


def says_pickup_only(title: str, description: str | None = None) -> bool:
    return bool(_PICKUP_ONLY.search(f"{fold(title)} {fold(description or '')}"))


def is_pickup_only(shipping_available: bool | None, title: str, description: str | None = None) -> bool:
    if shipping_available is not None:
        return not shipping_available
    return says_pickup_only(title, description)
