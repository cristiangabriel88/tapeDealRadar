"""First-pass relevance filter (M1).

Category feeds and keyword searches also return speakers, DVD players, car radios and even cars. Until the model
catalog arrives (M2), a listing counts as relevant when its text names tape gear as a whole word, or a watched
brand together with a cassette-deck/Walkman style model code. This only decides the default view; nothing is
discarded.

Matching is on whole words: Romanian "caseta de viteze" (gearbox), "caseta de directie" (steering rack) and
"tapet" (upholstery) must not count as tape gear, and neither do services like "transfer casete video".
"""

from __future__ import annotations

import re
import unicodedata

TAPE_GEAR = re.compile(
    r"\b("
    r"(radio)?casetofo\w*|"  # casetofon, casetofoane, radiocasetofon
    r"(tape|cassette|kassetten?|casete?)[ -]?deck\w*|deck\w*|tapedeck\w*|"
    r"walkman\w*|discman|minidisc\w*|mini[ -]disc\w*|"
    r"reportofo\w*|magnetofo\w*|"
    r"cassette (player|recorder)|kassettenrekorder|platine cassette|registratore a cassette"
    r")\b"
)

# Phrases that mention cassettes but aren't equipment for sale, and construction-machinery parts ads whose part
# numbers look like deck model codes ("Injector Kubota KX033-4 ... + piese Kubota").
NOT_GEAR = re.compile(
    r"\btransfer\w* (de )?casete\b|\bcaseta de (viteze|directie)\b|"
    r"\b(kubota|komatsu|caterpillar|yanmar|lombardini|hatz|(mini|buldo)?excavat\w*|utilaj\w*|injector\w*)\b|\+ ?piese\b"
)

BRANDS = [
    "nakamichi", "sony", "pioneer", "akai", "aiwa", "technics", "panasonic", "kenwood", "trio", "dual", "revox",
    "studer", "yamaha", "denon", "jvc", "teac", "tascam", "marantz", "sansui", "onkyo", "harman kardon",
    "tandberg", "alpine", "luxman", "sharp", "toshiba", "philips", "grundig", "uher", "otari", "rotel",
]  # fmt: skip
BRAND_RE = re.compile(r"\b(" + "|".join(re.escape(b) for b in BRANDS) + r")\b")

# Model-code prefixes typical for cassette decks, Walkmans and MiniDisc units.
MODEL_CODE = re.compile(
    r"\b(tc-?[a-z]{0,3}\d{2,4}|ct-?[a-z]?\d{2,4}|gx-?[a-z]?\d{2,3}|kx-?\d{2,4}r?|rs-?[a-z]{0,2}\d{2,3}a?|"
    r"td-?[a-z]?\d{3,4}|drm-?\d{2,4}|dr-?m\d{2}|bx-?\d{3}|zx-?\d{1,3}|cr-?\d|ad-?f?\d{3,4}|xk-?[a-z]?\d{3,4}|"
    r"tcd-?\d{3,4}|b\s?215|b\s?710|wm-?[a-z]{0,3}\d{1,4}|tps-?l2|mz-?[a-z]{0,2}\d{2,4}|c-?\d{3}|"
    r"v-?\d{3,4}x?|dx-?\d{3,4}|k-?\d{3,4}|sd-?\d{3})\b"
)


def fold(text: str) -> str:
    """Lowercase and strip diacritics (ă→a, ș→s) so 'Casetofon'/'casetofón' match the same way."""
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def is_relevant(title: str, description: str | None = None) -> bool:
    title_f = fold(title)
    text = f"{title_f} {fold(description or '')}"
    if NOT_GEAR.search(title_f):
        return False
    if TAPE_GEAR.search(text):
        return True
    return bool(BRAND_RE.search(text)) and bool(MODEL_CODE.search(text))
