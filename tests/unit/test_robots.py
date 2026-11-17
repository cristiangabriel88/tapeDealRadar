from pathlib import Path

import pytest

from retroradar.sources.http import USER_AGENT
from retroradar.sources.robots import RobotsRules

FIX = Path(__file__).parents[1] / "fixtures" / "robots"


def rules(name: str) -> RobotsRules:
    return RobotsRules((FIX / f"{name}.txt").read_text(encoding="utf-8"), USER_AGENT)


@pytest.mark.parametrize(
    ("path", "allowed"),
    [
        ("/oferte/q-casetofon/?search%5Border%5D=created_at:desc", True),
        ("/electronice-si-electrocasnice/home-cinema-si-audio/radio-casetofon/?page=2", True),
        ("/d/oferta/casetofon-volksfagan-IDgNTGo.html", True),
        ("/api/v1/offers/", False),
        ("/oferte/ajax/something", False),
        ("/electronice/rss/", False),
    ],
)
def test_olx(path, allowed):
    assert rules("olx").allowed(path) is allowed


@pytest.mark.parametrize(
    ("path", "allowed"),
    [
        ("/anunturi/electronice/audio-video/", True),
        ("/anunturi/electronice/audio-video/?pag=2", True),
        ("/anunturi/?q=casetofon", False),  # keyword search is disallowed
        ("/Search/?q=deck", False),
        ("/DetailAd/123", False),
    ],
)
def test_publi24(path, allowed):
    assert rules("p24").allowed(path) is allowed


@pytest.mark.parametrize(
    ("path", "allowed"),
    [
        ("/anunturi/electronice-si-electrocasnice/audio-hi-fi-profesionale?page=3", True),
        ("/ad/boxe-hi-fi-monitor-audio-silver-100-17121476", True),
        ("/search?q=casetofon", False),
        ("/search?category=1&q=deck", False),
        ("/api/ads", False),
    ],
)
def test_lajumate(path, allowed):
    assert rules("lj").allowed(path) is allowed


def test_wildcards_and_longest_match():
    r = RobotsRules("User-agent: *\nDisallow: /a/*.php$\nDisallow: /b/\nAllow: /b/ok/\n", "x")
    assert not r.allowed("/a/x/y.php")
    assert r.allowed("/a/x/y.php?z=1")  # $ anchors the end
    assert not r.allowed("/b/nope")
    assert r.allowed("/b/ok/page")


def test_specific_group_overrides_star():
    text = "User-agent: *\nDisallow: /\n\nUser-agent: retroradar\nAllow: /\n"
    assert RobotsRules(text, USER_AGENT).allowed("/anything")
    assert not RobotsRules(text, "SomeOtherBot/1.0").allowed("/anything")
