"""Exchange rates for foreign listings: the ECB's daily reference rates, downloaded once per local day.

The ECB publishes euro rates for every currency the sources use (RON, PLN, CZK, SEK, DKK, ...), around 16:00 CET
on working days. RON per unit of X is RON/EUR ÷ X/EUR. One request a day; robots.txt allows the file. (BNR's own
XML feed now redirects to its homepage.)
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from collections.abc import Callable

from sqlalchemy.orm import Session, sessionmaker

from retroradar.db import session_scope
from retroradar.models.settings import get_value, set_value
from retroradar.sources.http import PoliteClient
from retroradar.timeutil import local_date

log = logging.getLogger(__name__)

ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
RATES_KEY = "fx.ecb"


def parse_ecb(xml: str) -> tuple[str, dict[str, float]]:
    """(rate date, RON per one unit of each currency, EUR included)."""
    root = ET.fromstring(xml)
    day = next(c for c in root.iter() if c.tag.endswith("Cube") and c.get("time"))
    per_eur = {c.get("currency"): float(c.get("rate")) for c in day if c.get("currency")}
    ron = per_eur["RON"]
    rates = {cur: round(ron / rate, 6) for cur, rate in per_eur.items() if cur != "RON"}
    rates["EUR"] = ron
    return day.get("time"), rates


def load_rates(session: Session) -> dict:
    """{"date": "2026-11-16", "fetched_on": "2026-11-17", "rates": {"EUR": 5.3493, ...}} or {}."""
    return get_value(session, RATES_KEY) or {}


def refresh_rates(
    factory: sessionmaker[Session],
    client_factory: Callable[[], PoliteClient] = PoliteClient,
    force: bool = False,
) -> dict | None:
    """Download today's rates unless already done today. Failures keep the previous rates."""
    today = local_date().isoformat()
    with session_scope(factory) as s:
        if not force and load_rates(s).get("fetched_on") == today:
            return None
    try:
        with client_factory() as client:
            resp = client.get(ECB_URL)
        resp.raise_for_status()
        date, rates = parse_ecb(resp.text)
    except Exception as exc:  # rates are a convenience; never fail a sweep over them
        log.warning("exchange rates not updated", extra={"error": str(exc)})
        return None
    value = {"date": date, "fetched_on": today, "rates": rates}
    with session_scope(factory) as s:
        set_value(s, RATES_KEY, value)
    return value
