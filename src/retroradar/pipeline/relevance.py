"""First-pass relevance filter (M1).

Category feeds and keyword searches also return speakers, DVD players, car radios and even cars. Until the model
catalog arrives (M2), a listing counts as relevant when its text names tape gear as a whole word, or a watched
brand together with a cassette-deck/Walkman style model code. This only decides the default view; nothing is
discarded.

Matching is on whole words: Romanian "caseta de viteze" (gearbox), "caseta de directie" (steering rack) and
"tapet" (upholstery) must not count as tape gear, and neither do services like "transfer casete video".
Foreign sources add their own words (Kassettendeck, magnetofon kasetowy, касетъчен дек, kasettidekki, ...).
"""

from __future__ import annotations

import re
import unicodedata

TAPE_GEAR = re.compile(
    r"\b("
    r"(radio)?casetofo\w*|"  # casetofon, casetofoane, radiocasetofon
    r"(tape|cassette|kassetten?|casete?)[ -]?deck\w*|deck\w*|tapedeck\w*|"
    r"walkman\w*|discman|minidisc\w*|mini[ -]disc\w*|"
    r"reportofo\w*|(radio)?magnetofo\w*|kazetofo\w*|kazetak\w*|magnetol\w*|prehravac kaziet|"
    r"cassette ?(player|recorder|speler)|kassettenrekorder|kassettenspieler|platine cassette|"
    r"registratore a cassette|(leitor|gravador)( de)? (cassetes?|k7)|"
    r"kassettda?ck\w*|kassett\w*(bandspelare|bandoptager|spiller|spelare)|kasettidekki\w*|kasettisoitin\w*|"
    r"kassettedaek\w*|kassetteafspiller\w*|kasetnik\w*|kasetar\w*|kasetn[ia] (dek|enota)\w*|"
    r"(odtwarzacz|deck) kasetow\w*|kazetov\w* (prehravac|deck)|kazettas (magno|deck)\w*|"
    r"касетофон\w*|касет(ен|ъч)\w*|дек(ове|а|ът)?|уокмен\w*|κασετοφων\w*|магнитол\w*|магнитофон\w*|кассетн\w* дек\w*"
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


# Letters that don't decompose into a base letter + accent.
_UNDECOMPOSABLE = str.maketrans({"ł": "l", "ø": "o", "đ": "d", "ß": "ss", "æ": "ae", "œ": "oe"})


def fold(text: str) -> str:
    """Lowercase and strip diacritics (ă→a, ș→s, ł→l) so 'Casetofon'/'casetofón' match the same way.
    Cyrillic stays Cyrillic."""
    text = unicodedata.normalize("NFKD", text.lower().translate(_UNDECOMPOSABLE))
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def is_relevant(title: str, description: str | None = None) -> bool:
    title_f = fold(title)
    text = f"{title_f} {fold(description or '')}"
    if NOT_GEAR.search(title_f):
        return False
    if TAPE_GEAR.search(text):
        return True
    return bool(BRAND_RE.search(text)) and bool(MODEL_CODE.search(text))
