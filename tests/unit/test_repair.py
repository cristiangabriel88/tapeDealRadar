import pytest

from retroradar.pipeline.relevance import is_relevant
from retroradar.pipeline.repair import fault_hints, identify, is_broken, is_junk, parse_model


@pytest.mark.parametrize(
    "title",
    [
        "Deck Kenwood KX-660 HX, casetofon cu defect",
        "casetofon deck Pioneer ct 540 pt piese sau restaurare",
        "Deck Cassette Player Toshiba PC-G35 - Defect, pentru piese sau reparat",
        "Casetofon Star Tehnoton piese",
        "Sony Walkman WM-DD9 defekt",
        "Radio românesc Expres nefuncțional",  # diacritics folded
        "CD player deck Auna reparații",
        "SIEMENS RC 555 cass deck , partial defect",
    ],
)
def test_broken_titles(title):
    assert is_broken(title)


@pytest.mark.parametrize(
    "title",
    [
        "Linie Sony 3 piese",  # a 3-piece system
        "Linie Audio Philips 5 Piese Amplificator FA 261 CD CD210 Pick-up Deck Tuner",
        "Deck Sony TC-K490 fara defecte",
        "Deck Pioneer CT-F1250",
    ],
)
def test_working_titles(title):
    assert not is_broken(title)


@pytest.mark.parametrize(
    ("description", "broken"),
    [
        ("deck pioneer ct-110 pentru reparat sau piese. nu are butonul de eject", True),
        ("Se vinde ca fiind defect, alteori nu apar digiti pe ecran", True),
        ("Defect. Necesita servisare. La apasarea tastei play se aude un zgomot", True),
        ("Nu are defecte ascunse, totul functioneaza perfect", False),
        ("Poze reale, totul original, fara reparatii sau defecte ascunse, stare foarte buna", False),
        ("Capacitate de programare a 20 de piese", False),
        ("Ambele aparate prezinta defecte estetice, dar sunt perfect functionale", False),
    ],
)
def test_description_needs_an_unambiguous_phrase(description, broken):
    assert is_broken("Deck audio", description) is broken


@pytest.mark.parametrize(
    "title",
    [
        "Service - Reparatii Casetofon Deck Sony Technics Kenwood Nakamichi",
        "Dezmembrari audio - piese Technics, Sony, Akai, Revox",
        "Video casetofon VHS Orion defect",
        "Depanez Reglez Cass-uri Deck-uri Mag-uri",
    ],
)
def test_service_and_video_ads_are_junk(title):
    assert is_junk(title)


def test_a_broken_deck_is_not_junk():
    assert not is_junk("Deck Akai GX-F91 defect")


def test_machinery_parts_are_not_tape_gear():
    # Part numbers like "KX033-4" look like a Kenwood deck code.
    assert not is_relevant("Injector Kubota KX033-4 U35-4 L2501D + piese Kubota")
    assert not is_relevant("Cale rulare Caterpillar 301.5 302.5 + piese CAT")


@pytest.mark.parametrize(
    ("title", "key", "label"),
    [
        ("Deck Akai GX-F91 defect", "akai gxf91", "Akai GX-F91"),
        ("akai gxf91 deck", "akai gxf91", "Akai GX-F91"),
        ("AKAI GX F91", "akai gxf91", "Akai GX-F91"),
        ("SONY Walkman Professional WM-D6C DEFECT", "sony wmd6c", "Sony WM-D6C"),
        ("Walkman WM-D6C", "sony wmd6c", "Sony WM-D6C"),  # brand implied by the code
        ("Sony TC-K 890 ES high end", "sony tck890", "Sony TC-K890"),  # long suffix: same model family
        ("Deck Kenwood KX-660 HX, casetofon cu defect", "kenwood kx660", "Kenwood KX-660"),
        ("Nakamichi CR-7 deck", "nakamichi cr7", "Nakamichi CR-7"),
        ("Dual C 919 deck", "dual c919", "Dual C-919"),
        ("Deck JVC TD-W503", "jvc tdw503", "JVC TD-W503"),
    ],
)
def test_identify_clear_models(title, key, label):
    model = identify(title)
    assert model is not None and (model.key, model.label) == (key, label)


@pytest.mark.parametrize(
    "title",
    [
        "Lot walkman Sony, defecte",
        "Deck KX-660 defect",  # Kenwood or Yamaha: needs the brand
        "Sony TC-K490 + Sony WM-DD9",  # two models
        "Cd player deck sony cdp-311 defect",
        "Linie Kenwood KX-660 + amplificator",
        "Deck sony made in japan",
    ],
)
def test_identify_unclear(title):
    assert identify(title) is None


def test_model_matches_same_model_only():
    model = identify("Akai GX-F91")
    assert model.matches("Deck AKAI GXF91 impecabil")
    assert not model.matches("Akai GX-F71")
    assert not model.matches("Akai GX-F91 si Sony TC-K777")  # unclear titles never match


def test_free_text_model_matches_by_words():
    model = parse_model("Nakamichi Dragon")
    assert model.key == "nakamichi dragon" and model.label == "Nakamichi Dragon"
    assert model.matches("NAKAMICHI DRAGON deck de colectie")
    assert not model.matches("Nakamichi BX-300")
    assert parse_model("  ") is None
    assert parse_model("sony wm-d6c").key == "sony wmd6c"  # recognised codes are normalised


def test_fault_hints_hardest_first():
    hints = fault_hints("Deck defect", "Capul de redare uzat, curea rupta")
    assert [(h.symptom, h.difficulty) for h in hints] == [("heads", "hard"), ("belts", "easy")]
    assert hints[1].words == "curea"


def test_fault_hints_ignore_parts_said_to_be_fine():
    hints = fault_hints("Deck audio JVC", "produs cu defect (nu reda semnal), curele sunt ok")
    assert [h.symptom for h in hints] == ["sound / one channel"]


def test_no_hint_when_the_fault_is_not_described():
    assert fault_hints("Casetofon profesional Barthe defect") == []
