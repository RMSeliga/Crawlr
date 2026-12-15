"""Vibe split: the crawl aims for about the chosen share of stops of each kind."""
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import pytest  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from crawlr.models import Bar, Prefs  # noqa: E402
from crawlr.planner import suggest_crawls, target_counts  # noqa: E402


def make_bars():
    # A tight block of bars: mostly pubs, a few wine bars and craft beer spots, all a short walk apart.
    kinds = ["pub"] * 8 + ["wine_bar"] * 3 + ["craft_beer"] * 3
    return [Bar(id=f"b{i}", name=f"Spot {i}", lat=43.650 + (i % 4) * 0.0012, lon=-79.400 + (i // 4) * 0.0015,
                kind=k, confidence=0.9 if k == "pub" else 0.6) for i, k in enumerate(kinds)]


def kinds_of(sug, bars):
    by_id = {b.id: b.kind for b in bars}
    return Counter(by_id[s.bar_id] for s in sug.stops)


def test_target_counts_round_to_whole_stops():
    assert target_counts({"pub": 0.5, "wine_bar": 0.25, "craft_beer": 0.25}, 4) == {"pub": 2, "wine_bar": 1, "craft_beer": 1}
    assert sum(target_counts({"a": 1 / 3, "b": 1 / 3, "c": 1 / 3}, 4).values()) == 4
    assert target_counts({"pub": 0.75, "wine_bar": 0.25}, 5) == {"pub": 4, "wine_bar": 1}


def test_split_shapes_the_crawl():
    bars = make_bars()
    prefs = Prefs(stops=4, max_walk_min=8, vibe_shares={"pub": 0.5, "wine_bar": 0.25, "craft_beer": 0.25})
    sugs = suggest_crawls(bars, prefs)
    assert sugs
    assert kinds_of(sugs[0], bars) == Counter({"pub": 2, "wine_bar": 1, "craft_beer": 1})
    assert "4 of 4 stops follow your vibe split" in sugs[0].reasons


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
