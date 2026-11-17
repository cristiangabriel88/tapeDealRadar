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


# Found further down the Deals page: listings that were relevant only through their description or a stray code.
@pytest.mark.parametrize(
    ("title", "description"),
    [
        ("BMW Seria 7 E32 735i / 1990 / 3.5 Benzină", "Dotari: geamuri electrice, casetofon original"),
        ("2003 Audi A4 1.9 Tdi 131cp", "clima, casetofon, jante"),
        ("Dacia Logan", "casetofon, carlig remorcare"),
        ("casetofon bmw business rds", None),
        ("Radio casetofon retro OPEL SC-202, automobile clasice", None),
        ("Minidisc auto Pioneer MEH P 5000R Mosfet", None),
        ("Casetofon auto vintage anii 80", None),
        ("Server Dell PowerEdge R640 Rack 1U", "Dual PSU, chipset C620"),
        ("Amplificator Denon DRA-55 Made in Japan Receiver Stereo", "intrari phono, tape deck, cd"),
        ("Yamaha RX-V863 amplificator, reciver, cinema DSP", None),
        ("Longboards Quest", "deck din bambus"),
        ("Cuptor pizza profesional Moretti Forni", "deck din piatra"),
        ("Casti SONY WF-C500 (impecabile)", None),
        ("Caseta audio Yamaha", "pentru magnetofon"),
        ("Piese motor Kawasaki Kx 85", "yamaha"),
        ("Stream Deck xxl NOU", None),
    ],
)
def test_cars_car_radios_and_other_products_are_not(title, description):
    assert not is_relevant(title, description)


@pytest.mark.parametrize(
    ("title", "description"),
    [
        ("Kenwood KX-74R Autoreverse + 18 casete pentru reimprimare", None),
        ("Denon DRM 500,stereo,cu casetă", None),
        ("Deck Onkyo TA-2640 Auto-Reverse. Dolby B, C, HX Pro.", None),
        ("Casetofon Auto-Reverse Sony", None),
        ("Bang & Olufsen Beocord 1500 – Defect pt Receiver", None),
        ("Rostov 105 functional", "magnetofon sovietic cu benzi"),
        ("Linie audio Technics", "amplificator, deck, tuner"),
        ("Pioneer Ct-W504R", "deck dublu"),
        ("Sony TPS-L2", None),
        ("Radio CD Casetofon Dublu Daewoo ACD-4310 Boombox", None),
    ],
)
def test_tape_gear_survives_the_stricter_rules(title, description):
    assert is_relevant(title, description)
