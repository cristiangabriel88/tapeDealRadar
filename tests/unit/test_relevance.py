import pytest

from retroradar.pipeline.relevance import is_relevant


@pytest.mark.parametrize(
    "title",
    [
        "Casetofon Akai GX-F91 defect",
        "Deck Pioneer CT-F1250",
        "Sony Walkman WM-DD33",
        "Kenwood KX-603 functional",
        "Technics RS-B965",
        "Dual C 919 deck",
        "Casetofón vechi",  # diacritics folded
        "Technics RS-676A",
        "Kenwood KX-74R Autoreverse",
    ],
)
def test_tape_gear_is_relevant(title):
    assert is_relevant(title)


@pytest.mark.parametrize(
    "title",
    [
        "Boxe JBL Charge 5",
        "Soundbar Samsung HW-Q600",
        "Televizor Sony Bravia 55",
        "Telefon Sony Xperia 10",
        "Transfer casete video VHS, 8 mm, MiniDv, pe Stick USB",
        "Casete video VHS sigilate",
    ],
)
def test_other_audio_is_not(title):
    assert not is_relevant(title)


def test_car_ads_mentioning_gearbox_or_upholstery_are_not_tape_gear():
    # Found in a live sweep: Romanian "caseta de viteze" (gearbox) and "tapet" (upholstery).
    assert not is_relevant("Mercedes-Benz CLA 220", "caseta de viteze automata, tapet piele, impecabil")
    assert not is_relevant("BMW X5 xDrive", "caseta de directie noua")


def test_description_counts():
    assert is_relevant("Aparat vechi Sony", "Merge doar pe un canal, casetofon din anii 80")
