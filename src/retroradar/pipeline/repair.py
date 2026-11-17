"""Broken-item recognition for the Broken tab: is it broken, which model is it, and what's probably wrong.

All matching is on folded text (lowercase, no diacritics) and whole words. The rules come from real titles:
- "pt piese", "piese sau restaurare", "... Tehnoton piese" mean broken; "Linie Sony 3 piese" is a 3-piece system.
- Descriptions are noisy ("fara defecte ascunse", "20 de piese programabile", other items in the same ad), so a
  description only counts with an unambiguous phrase ("se vinde ca defect", "pentru piese", "necesita servisare").
- A model is "clear" only when the title names exactly one model code and the brand is stated or implied by it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from retroradar.pipeline.relevance import BRAND_RE, fold

_NEGATED = re.compile(
    r"\b(fara|nu are|niciun|nici un|zero|без|bez|ohne|zonder|sem|utan|uden|ilman) (\w+ )?"
    r"(defect\w*|defekt\w*|дефект\w*|reparati\w*)"
)

# Other languages, folded: DE, PL, BG, PT, NL, CZ/SK, SE/DK/FI, HR/SI, LV.
_FOREIGN_BROKEN = (
    r"fur bastler|bastler\w*|ohne funktion|ersatzteil\w*|"
    r"uszkodzon\w*|niesprawn\w*|na czesci|nie dziala\w*|"
    r"за части|не работи|повреден\w*|дефект\w*|"
    r"avariad\w*|para pecas|nao funciona|para (reparar|restauro)|"
    r"kapot\w*|voor onderdelen|werkt niet|niet werkend|opknapper|"
    r"nefunkcn\w*|na (dily|diely|opravu|nd)|treba opravit|vadn\w*|poskozen\w*|pokazen\w*|nefunguje|"
    r"не работает|на запчасти|"
    r"trasig\w*|for delar|fungerar inte|skal repareres|virker ikke|til reservedele|i stykker|"
    r"viallinen|pikkuvikainen|rikki|ei toimi|varaosi\w*|za popravilo|poskodovan\w*|"
    r"neispravan\w*|za dijelove|ne radi|pokvar\w*|za dele|ne deluje|bojat\w*|nestrada\w*|"
    r"για επισκευη|needs (a )?new belt|necesita cure\w*"
)

_TITLE_BROKEN = re.compile(
    r"\b(defect\w*|defekt\w*|nefunctional\w*|nu (merge|functioneaza|porneste)|broken|faulty|for parts|"
    r"(pentru|pt\.?|de) (piese|reparat\w*|restaurare|reconditionare)|piese sau|spares or repair|"
    + _FOREIGN_BROKEN
    + r")\b|(?<!\d )\bpiese$|\breparati[ie]$"
)

_DESCRIPTION_BROKEN = re.compile(
    r"\b(se vinde ca (fiind )?(defect\w*|nefunctional\w*)|(este|e) (defect\w*|nefunctional\w*)|"
    r"in stare (defecta|nefunctionala)|cu defect\b|(pentru|pt\.?) piese|piese sau (reparat\w*|restaur\w*|"
    r"recondition\w*)|(pentru|pt\.?) (reparat\w*|restaurare|reconditionare)|necesita (servisare|reparati\w*|"
    r"revizie)|for parts|spares or repair|fur bastler|als defekt|na czesci|за части|para pecas|voor onderdelen|"
    r"na (dily|diely)|for delar|til reservedele|varaosiksi|za dijelove)"
)
_DESCRIPTION_WORKS = re.compile(r"\b(functioneaza perfect|perfect functional\w*|100% functional\w*)\b")

# Repair shops, dismantlers and video recorders show up in tape-gear searches but aren't buy-fix-resell items.
_JUNK = re.compile(r"\b(service|dezmembr\w*|depan\w*|video ?casetofo\w*|videorecorder\w*|vhs)\b|^reparati\w*|^repar\b")

_LOT = re.compile(r"\b(lot|loturi|linie|set|pachet|bundle|colectie de)\b")

# Model codes: prefix, optional series letters, number, optional suffix ("GX-F91", "WM-D6C", "TC-K 890 ES").
# One-letter prefixes take no series letters and at least two digits, so "CDP-311" doesn't read as "C-311" and
# "anii 9" isn't a model; two-letter ones allow one digit (Nakamichi CR-7, Sony WM-2).
_CODE = re.compile(
    r"\b(?:(?P<prefix>tcd|tc|ct|gx|kx|rs|td|drm|bx|zx|cr|ad|xk|wm|mz|dx|sd|cx|rx|lx|ta)[ -]?(?P<series>[a-z]{0,2})"
    r"[ -]?(?P<num>\d{1,4})|(?P<single>[ckvb])[ -]?(?P<snum>\d{2,4}))(?P<suffix>[a-z]{0,3})\b"
)
# Prefixes only one watched brand uses, so "Walkman WM-D6C" is a Sony without saying so.
_IMPLIED_BRAND = {
    "wm": "sony", "mz": "sony", "tc": "sony", "tcd": "sony", "gx": "akai", "rs": "technics", "ct": "pioneer",
    "drm": "denon", "bx": "nakamichi", "zx": "nakamichi", "cr": "nakamichi", "ad": "aiwa", "td": "jvc",
}  # fmt: skip
_BRAND_LABEL = {"jvc": "JVC", "teac": "TEAC", "uher": "UHER"}


@dataclass(frozen=True)
class ModelId:
    brand: str | None
    code: str  # compact model code ("gxf91"); "" for a free-text model the user typed
    key: str  # what comparables are grouped by: "akai gxf91"
    label: str  # for display: "Akai GX-F91"

    @property
    def query(self) -> str:
        """Marketplace search words."""
        return self.label.lower()

    def matches(self, title: str) -> bool:
        if self.code:
            found = identify(title)
            return found is not None and found.key == self.key
        text = fold(title)
        return all(re.search(rf"\b{re.escape(w)}\b", text) for w in self.key.split())


def is_broken(title: str, description: str | None = None) -> bool:
    if _TITLE_BROKEN.search(_NEGATED.sub("", fold(title)).strip()):
        return True
    text = _NEGATED.sub("", fold(description or ""))
    return bool(_DESCRIPTION_BROKEN.search(text)) and not _DESCRIPTION_WORKS.search(text)


def is_junk(title: str) -> bool:
    return bool(_JUNK.search(fold(title)))


def _code(m: re.Match) -> tuple[str, str]:
    """(compact code, display code). A one-letter suffix is part of the model (WM-D6C); longer ones are
    variants that sell alike (KX-660HX, TC-K890ES)."""
    prefix = m["prefix"] or m["single"]
    series, num = m["series"] or "", m["num"] or m["snum"]
    suffix = m["suffix"] if len(m["suffix"] or "") == 1 else ""
    return f"{prefix}{series}{num}{suffix}", f"{prefix}-{series}{num}{suffix}".upper()


def identify(title: str) -> ModelId | None:
    text = fold(title)
    if _LOT.search(text):
        return None
    codes = {_code(m) for m in _CODE.finditer(text)}
    if len({c for c, _ in codes}) != 1:
        return None
    (code, display), *_ = codes
    prefix = next(_CODE.finditer(text))
    brand_m = BRAND_RE.search(text)
    brand = brand_m.group(1) if brand_m else _IMPLIED_BRAND.get(prefix["prefix"] or "")
    if brand is None:
        return None
    label = f"{_BRAND_LABEL.get(brand, brand.title())} {display}"
    return ModelId(brand, code, f"{brand} {code}", label)


def parse_model(text: str) -> ModelId | None:
    """A model the user typed: a recognised brand + code, or else free text matched word by word."""
    if found := identify(text):
        return found
    words = re.findall(r"[a-z0-9]+", fold(text))
    if not words:
        return None
    return ModelId(None, "", " ".join(words), text.strip())


# -- fault hints ----------------------------------------------------------------------------------------------

DIFFICULTY_ORDER = {"easy": 1, "medium": 2, "hard": 3}


@dataclass(frozen=True)
class Hint:
    symptom: str
    difficulty: str  # easy | medium | hard
    words: str  # the text that triggered it


_HINTS = [
    ("belts", "easy", r"curea|curele(le)?(?! (sunt )?(ok|noi|bune|schimbate|inlocuite))|belts?|nu trage banda|"
     r"nu (deruleaza|ruleaza|invarte)"),
    ("idler / pinch roller", "easy", r"mananca banda|roata de cauciuc|idler|rola de presiune|pinch roller"),
    ("power", "medium", r"nu porneste|nu se aprinde|nu da semn\w* de viata|sursa (defecta|arsa)|"
     r"(probleme?|defect) (la|de) alimentare|transformator(ul)? (ars|defect)"),
    ("sound / one channel", "medium", r"(pe )?un (singur )?canal|nu (reda|scoate) (semnal|sunet)|fara sunet|"
     r"nu are sunet|sunet (slab|distorsionat|infundat)|bazaie"),
    ("motor", "medium", r"motor(ul)? (defect|ars|blocat|zgomotos|nu)"),
    ("display", "medium", r"(display|afisaj)(ul)? (defect|nu)"),
    ("mechanism / buttons", "medium", r"mecanism(ul)? (defect|blocat)|butoan\w* (blocat|nu)|"
     r"nu (scoate|ejecteaza) caseta"),
    ("heads", "hard", r"cap(ul|ete(le)?)? (de (redare|inregistrare) )?(uzat|tocit)\w*|heads? (worn|uzat\w*)"),
    ("water / burn damage", "hard", r"(a )?luat apa|inundat|miros de ars|a ars|oxidat\w*"),
]  # fmt: skip
_HINT_RES = [(symptom, difficulty, re.compile(rf"\b({pattern})\b")) for symptom, difficulty, pattern in _HINTS]


def fault_hints(title: str, description: str | None = None) -> list[Hint]:
    """Likely faults, hardest first. Keyword rules only: a hint, not a diagnosis."""
    text = fold(f"{title}\n{description or ''}")
    hints = [Hint(s, d, m.group(0)) for s, d, rx in _HINT_RES if (m := rx.search(text))]
    return sorted(hints, key=lambda h: -DIFFICULTY_ORDER[h.difficulty])
