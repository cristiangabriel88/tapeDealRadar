"""Appearance: the UI font and every base colour of both themes, set on the Settings page.

The defaults here are the ones in static/css/app.css (a test keeps them equal). Only values that differ from a
default end up in the generated /appearance.css, which loads after app.css; tints, hover shades and borders are
derived from these base colours in app.css, so they follow automatically.
"""

from __future__ import annotations

import re
import zlib
from dataclasses import asdict, dataclass, field

from sqlalchemy.orm import Session

from retroradar.models.settings import get_value, set_value

APPEARANCE_KEY = "web.appearance"
THEMES = ("dark", "light")
HEX = re.compile(r"^#[0-9a-f]{6}$")

# key → (label, CSS family). All are self-hosted in static/fonts with Latin-Extended (ș ț ă â î, ř ž ł ő …).
FONTS = {
    "onest": ("Onest", '"Onest"'),
    "geist": ("Geist", '"Geist"'),
    "inter": ("Inter", '"Inter"'),
    "figtree": ("Figtree", '"Figtree"'),
    "manrope": ("Manrope", '"Manrope"'),
    "jakarta": ("Plus Jakarta Sans", '"Plus Jakarta Sans"'),
    "instrument": ("Instrument Sans", '"Instrument Sans"'),
    "bricolage": ("Bricolage Grotesque", '"Bricolage Grotesque"'),
    "system": ("This device's font", "system-ui"),
}
DEFAULT_FONT = "onest"
FALLBACK_STACK = 'ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif'

# field → (label, what it colours). The CSS variable is the field name with dashes.
COLOR_FIELDS = {
    "bg": ("Background", "Behind everything"),
    "surface": ("Panels and cards", "Filters, cards, settings groups"),
    "raised": ("Inputs and buttons", "Fields, secondary buttons, photo frames"),
    "border": ("Lines", "Borders and dividers"),
    "text": ("Text", "Titles and body text"),
    "text_muted": ("Secondary text", "Hints, dates, labels"),
    "accent": ("Accent", "Prices, primary buttons, the current page"),
    "ok": ("Good", "Verified active, profit, healthy sources"),
    "warn": ("Warning", "Degraded sources, medium faults"),
    "bad": ("Bad", "Sold or removed, losses, failures"),
    "info": ("Info", "Likely active, queued work"),
}
DEFAULT_COLORS = {
    "dark": {
        "bg": "#141416",
        "surface": "#1d1d20",
        "raised": "#28282c",
        "border": "#333338",
        "text": "#f3f3f5",
        "text_muted": "#a1a1a8",
        "accent": "#ffab38",
        "ok": "#3ecf82",
        "warn": "#ff8a50",
        "bad": "#ff5c5c",
        "info": "#6aa8ff",
    },
    "light": {
        "bg": "#e8e8ec",
        "surface": "#ffffff",
        "raised": "#f2f2f5",
        "border": "#d9d9df",
        "text": "#1d1d1f",
        "text_muted": "#6b6b73",
        "accent": "#b45f00",
        "ok": "#1d8a4c",
        "warn": "#c2541a",
        "bad": "#cf3339",
        "info": "#2563c4",
    },
}
# Quick accent picks for the Settings page: (name, dark-theme colour, light-theme colour).
ACCENT_PRESETS = [
    ("VU amber", "#ffab38", "#b45f00"),
    ("Chrome blue", "#5ea8ff", "#1f63c9"),
    ("Violet", "#b18cff", "#6b45d1"),
    ("Rose", "#ff7ab8", "#c22f78"),
    ("Teal", "#3fd0c9", "#0d7f7a"),
    ("Graphite", "#d6d6db", "#3a3a40"),
]


def accent_ink(hex_color: str) -> str:
    """Text colour for a filled accent button: near-black on a light accent, white on a dark one."""
    r, g, b = (int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    luminance = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    return "#161310" if luminance > 0.3 else "#ffffff"


def css_var(name: str) -> str:
    return "--" + name.replace("_", "-")


@dataclass
class Appearance:
    font: str = DEFAULT_FONT
    dark: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_COLORS["dark"]))
    light: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_COLORS["light"]))

    def palette(self, theme: str) -> dict[str, str]:
        return self.dark if theme == "dark" else self.light

    @classmethod
    def load(cls, session: Session) -> Appearance:
        """Stored values that are unknown or malformed are skipped, so a bad row can't break every page."""
        stored = get_value(session, APPEARANCE_KEY) or {}
        a = cls()
        if stored.get("font") in FONTS:
            a.font = stored["font"]
        for theme in THEMES:
            saved = stored.get(theme)
            if not isinstance(saved, dict):
                continue
            palette = a.palette(theme)
            for name, value in saved.items():
                if name in palette and isinstance(value, str) and HEX.match(value):
                    palette[name] = value
        return a

    def save(self, session: Session) -> None:
        set_value(session, APPEARANCE_KEY, asdict(self))

    def stylesheet(self) -> str:
        """CSS overriding app.css wherever this differs from the defaults (empty when nothing does)."""
        out = []
        if self.font != DEFAULT_FONT:
            out.append(f":root {{ --font-sans: {FONTS[self.font][1]}, {FALLBACK_STACK}; }}")
        for theme in THEMES:
            palette, default = self.palette(theme), DEFAULT_COLORS[theme]
            changed = {k: v for k, v in palette.items() if v != default[k]}
            if "accent" in changed:
                changed["accent_ink"] = accent_ink(changed["accent"])
            if changed:
                body = " ".join(f"{css_var(k)}: {v};" for k, v in changed.items())
                out.append(f':root[data-theme="{theme}"] {{ {body} }}')
        return "\n".join(out) + "\n"


def stylesheet_href(css: str) -> str:
    """URL of /appearance.css that changes with its content, so a saved change shows on the next page load."""
    return f"/appearance.css?v={zlib.crc32(css.encode()):x}"
