import pytest

from retroradar.pipeline.quirks import quirk, rules


def test_every_rule_has_a_short_note():
    assert len(rules()) > 50
    for rx, note in rules():
        assert note and len(note) <= 160, rx.pattern


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Sony Walkman WM-D6C", "Walkman Professional"),  # the model, not the generic Walkman line
        ("Walkman Sony vechi", "Walkman: belts"),
        ("Sony WM-EX364 Mega Bass", "Late budget Walkman"),
        ("Deck Pioneer CT-W504R", "Dual-well"),
        ("Dublu casetofon JVC TD-W218", "Dual-well"),
        ("Deck Dual C-819", "European brand"),  # the brand Dual, not a dual-well deck
        ("Casetofon Akai GX-F91 defect", "Glass-ferrite GX heads"),
        ("Akai GX 630 D magnetofon", "Akai reel-to-reel"),
        ("Nakamichi Dragon", "NAAC"),
        ("Sony TC-K 890 ES high end", "Sony ES deck"),
        ("Casetofón vechi", "Most 'not working' decks"),
    ],
)
def test_most_specific_note_wins(title, expected):
    assert expected in quirk(title)


def test_no_note_for_unknown_gear():
    assert quirk("Boxe JBL Charge 5") is None
