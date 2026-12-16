"""Vibe split: the crawl aims for about the chosen share of stops of each kind."""
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import pytest  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from crawlr.models import Bar, Prefs  # noqa: E402
from crawlr.planner import suggest_crawls  # noqa: E402


def make_bars():
    # A tight block of bars: mostly pubs, a few wine bars and craft beer spots, all a short walk apart.
    kinds = ["pub"] * 8 + ["wine_bar"] * 3 + ["craft_beer"] * 3 + ["lounge"] * 2 + ["cocktail_bar"] * 2
    return [Bar(id=f"b{i}", name=f"Spot {i}", lat=43.650 + (i % 4) * 0.0012, lon=-79.400 + (i // 4) * 0.0015,
                kind=k, confidence=0.9 if k == "pub" else 0.6) for i, k in enumerate(kinds)]


def kinds_of(sug, bars):
    by_id = {b.id: b.kind for b in bars}
    return Counter(by_id[s.bar_id] for s in sug.stops)


def test_split_shapes_the_crawl():
    bars = make_bars()
    prefs = Prefs(stops=4, max_walk_min=8, vibe_shares={"pub": 0.5, "wine_bar": 0.25, "craft_beer": 0.25})
    sugs = suggest_crawls(bars, prefs)
    assert sugs
    assert kinds_of(sugs[0], bars) == Counter({"pub": 2, "wine_bar": 1, "craft_beer": 1})
    assert "4 of 4 stops follow your bar type split" in sugs[0].reasons


def test_without_a_split_the_higher_rated_kind_wins():
    bars = make_bars()
    sugs = suggest_crawls(bars, Prefs(stops=4, max_walk_min=8, vibes=["pub", "wine_bar", "craft_beer"]))
    assert kinds_of(sugs[0], bars)["pub"] > 2


def test_shares_are_normalised_and_imply_vibes():
    p = Prefs(vibe_shares={"pub": 2, "brewery": 1, "beer_bar": 1})
    assert p.vibe_shares == {"pub": 0.5, "craft_beer": 0.5}
    assert set(p.vibes) == {"pub", "craft_beer"}
    assert Prefs(vibe_shares={}).vibe_shares is None
    with pytest.raises(ValidationError):
        Prefs(vibe_shares={"pub": -1})


def test_weights_still_count_with_more_kinds_than_stops():
    bars = make_bars()
    shares = {"pub": 0.4, "wine_bar": 0.3, "craft_beer": 0.2, "lounge": 0.05, "cocktail_bar": 0.05}
    sugs = suggest_crawls(bars, Prefs(stops=3, max_walk_min=8, vibe_shares=shares))
    assert kinds_of(sugs[0], bars) == Counter({"pub": 1, "wine_bar": 1, "craft_beer": 1})
    assert "Bar types picked to match your split as closely as the stops allow" in sugs[0].reasons
