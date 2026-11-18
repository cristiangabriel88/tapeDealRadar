"""Display helpers used by templates, and parsing of numbers typed into forms."""

from __future__ import annotations

from retroradar.models import Availability

# label, tone (pill colour), one-line explanation shown as a tooltip
STATE_META: dict[str, tuple[str, str, str]] = {
    Availability.VERIFIED_ACTIVE: (
        "Verified active",
        "ok",
        "The ad page itself said active when we checked.",
    ),
    Availability.LIKELY_ACTIVE: (
        "Likely active",
        "info",
        "Seen in the marketplace's own feed; ad page not checked.",
    ),
    Availability.USER_CAPTURED: ("Captured", "info", "You captured this from the page you were viewing."),
    Availability.UNVERIFIED: ("Unverified", "warn", "Imported but never confirmed on the marketplace."),
    Availability.SOLD: ("Sold", "bad", "The marketplace marks it sold."),
    Availability.EXPIRED: ("Expired", "bad", "The ad expired."),
    Availability.REMOVED: ("Removed", "bad", "The ad page is gone (e.g. 404/410)."),
    Availability.ACCESS_BLOCKED: ("Access blocked", "warn", "The site refused our request; state unknown."),
    Availability.UNKNOWN: ("Unknown", "mute", "No reliable evidence either way."),
}


def state_meta(state) -> tuple[str, str, str]:
    return STATE_META.get(state, STATE_META[Availability.UNKNOWN])


def parse_number(value, low: float = 0, high: float = 1_000_000) -> float | None:
    """A number typed into a form ("12,5" works too), or None when it isn't one or is out of range."""
    try:
        number = float(str(value).replace(",", ".").strip())
    except ValueError:
        return None
    return number if low <= number <= high else None


def money(value: float | None, currency: str | None = None) -> str:
    if value is None:
        return "Price not stated"
    number = f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}"
    number = number.replace(",", " ")  # Romanian-style thousands separator
    return f"{number} {currency or ''}".strip()


def signed(value: float | None, currency: str = "RON") -> str:
    """Estimated profit: "+520 RON" / "−120 RON" (a real minus sign)."""
    if value is None:
        return ""
    sign = "+" if value >= 0 else "−"
    return f"{sign}{money(round(abs(value)), currency)}"
