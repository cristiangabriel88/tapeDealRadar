"""One 'worth knowing' line per listing card, from the hand-written `catalog/quirks.yaml`.

Rules are matched against the folded title, first match wins. Computed when a page renders, so editing the file
needs a restart but no reclassify.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml

from retroradar.pipeline.relevance import fold

QUIRKS_FILE = Path(__file__).resolve().parent.parent / "catalog" / "quirks.yaml"


@lru_cache
def rules() -> list[tuple[re.Pattern, str]]:
    entries = yaml.safe_load(QUIRKS_FILE.read_text(encoding="utf-8"))
    return [(re.compile(e["match"]), e["note"].strip()) for e in entries]


def quirk(title: str) -> str | None:
    text = fold(title)
    return next((note for rx, note in rules() if rx.search(text)), None)
