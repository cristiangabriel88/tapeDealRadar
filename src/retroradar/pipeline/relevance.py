"""First-pass relevance filter (M1).

Category feeds and keyword searches also return speakers, DVD players, car radios and even cars. Until the model
catalog arrives (M2), a listing counts as relevant when its title names tape gear as a whole word, or a watched
brand together with a cassette-deck/Walkman style model code. This only decides the default view; nothing is
discarded.

The description only counts when the title itself looks like audio gear: car ads list "casetofon" among their
equipment, amplifier ads mention their "tape deck" input, and "deck" alone is also a longboard or a pizza oven.
Titles naming a car, a car head unit or another product (amplifier, CD player, speakers) are out, unless the title
names tape gear itself or the ad is a system ("linie", "sistem").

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
    r"walkman\w*|wakman|discman|minidisc\w*|mini[ -]disc\w*|player( de)? caset\w*|beocord|boombox\w*|"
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

# Cars and car audio (car ads list "casetofon" among their equipment; head units aren't resold as decks), and
# things called "deck" that aren't tape decks. Mitsubishi and Daewoo also made hi-fi, so they stay out of this list.
VEHICLE = re.compile(
    r"\b(bmw|audi|mercedes\w*|volkswagen|vw|opel|dacia|logan|sandero|dokker|duster|ford|renault|skoda|toyota|"
    r"peugeot|citroen|fiat|alfa romeo|volvo|hyundai|kia|nissan|mazda|honda|suzuki|kawasaki|ducati|chevrolet|"
    r"lada|trabant|porsche|jeep|rulot\w*|tractor\w*|autoturism\w*|autoradio\w*|blaupunkt|becker|clarion|"
    r"tdi|dci|cdi|hdi|benzina|motorina|diesel|[12] ?din)\b|"
    r"\b(casetofon\w*|radio\w*|player|minidisc|md|cd|caset\w*)\W+auto\b(?!\W?revers)|\bautovintage\b|"
    r"\b(stream ?deck|decksaver|skate\w*|longboard\w*|compact disc deck)\b"
)

# The title names a different product; its text may still mention a deck input or a deck in the same room.
OTHER_PRODUCT = re.compile(
    r"\b(amplif\w*|amplituner\w*|receiver|reciver|receptor|statie|tuner\w*|cd|cd-?player\w*|playere|"
    r"compact disc|boxe|egalizator\w*|telecomand\w*|pick-?up|dac|preamp\w*|televizor|tv|casti|casca|casete audio|"
    r"discuri|vinyl|condensator\w*|telefon|suport|pinioane|role|magazie)\b|^caset[ae]\b"
)
SYSTEM = re.compile(r"\b(linie|line|sistem|combina|set|colectie|ansamblu)\b")

# Titles that look like audio gear, so a tape word in the description is believable.
AUDIO_TITLE = re.compile(
    r"\b(audio|hi-?fi|stereo|vintage|linie|line|sistem|combina|radio\w*|mag|magnefon|mahnetofon|dek|d\.e\.c\.k|"
    r"recorder|tape|bobin\w*|capete|head|"
    r"rostov|tesla|unitra|rft|tehnoton|elektronika|vilma|maiak|mayak|jupiter|telefunken|saba|braun|thomson|"
    r"hitachi|sanyo|nad|bang|fisher|universum|schneider|siemens|itt|crown|bush|mitsubishi)\b"
)

BRANDS = [
    "nakamichi", "sony", "pioneer", "akai", "aiwa", "technics", "panasonic", "kenwood", "trio", "dual", "revox",
    "studer", "yamaha", "denon", "jvc", "teac", "tascam", "marantz", "sansui", "onkyo", "harman kardon",
    "tandberg", "alpine", "luxman", "sharp", "toshiba", "philips", "grundig", "uher", "otari", "rotel",
]  # fmt: skip
BRAND_RE = re.compile(r"\b(" + "|".join(re.escape(b) for b in BRANDS) + r")\b")

# Model-code prefixes typical for cassette decks, Walkmans and MiniDisc units. Not the tail of another code
# ("RX-V863" is a receiver, "WF-C500" earbuds); multi-letter prefixes may be spaced ("Denon DRM 500").
MODEL_CODE = re.compile(
    r"(?<![-\w])(tc[ -]?[a-z]{0,3}\d{2,4}|ct[ -]?[a-z]?\d{2,4}|gx[ -]?[a-z]?\d{2,3}|kx[ -]?\d{2,4}r?|"
    r"rs[ -]?[a-z]{0,2}\d{2,3}a?|td[ -]?[a-z]?\d{3,4}|drm[ -]?\d{2,4}|dr[ -]?m\d{2}|bx[ -]?\d{3}|zx[ -]?\d{1,3}|"
    r"cr[ -]?\d|ad[ -]?f?\d{3,4}|xk[ -]?[a-z]?\d{3,4}|tcd[ -]?\d{3,4}|b\s?215|b\s?710|wm[ -]?[a-z]{0,3}\d{1,4}|"
    r"tps[ -]?l2|mz[ -]?[a-z]{0,2}\d{2,4}|c-?\d{3}|v-?\d{3,4}x?|dx[ -]?\d{3,4}|k-?\d{3,4}|sd[ -]?\d{3})\b"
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
    if NOT_GEAR.search(title_f) or VEHICLE.search(title_f):
        return False
    if TAPE_GEAR.search(title_f):
        return True
    if OTHER_PRODUCT.search(title_f) and not SYSTEM.search(title_f):
        return False
    has_brand = bool(BRAND_RE.search(title_f))
    if has_brand and MODEL_CODE.search(title_f):
        return True
    if not (has_brand or AUDIO_TITLE.search(title_f)):
        return False
    return bool(TAPE_GEAR.search(fold(description or "")))
