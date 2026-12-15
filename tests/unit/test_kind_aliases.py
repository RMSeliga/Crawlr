"""Bar kinds: Beer bar and Brewery fold into Craft beer, and generic bars sort by name clues."""
from crawlr.kinds import refine_kind
from crawlr.models import Bar, Prefs


def bar(name, kind):
    return Bar(id="x", name=name, lat=0, lon=0, kind=kind)


def test_old_beer_kinds_fold_into_craft_beer():
    for old in ("beer_bar", "brewery"):
        assert bar("X", old).kind == "craft_beer"
    assert bar("X", "pub").kind == "pub"


def test_prefs_fold_and_dedupe_kinds():
    p = Prefs(vibes=["beer_bar", "brewery", "pub"], kinds=["brewery"])
    assert p.vibes == ["craft_beer", "pub"]
    assert p.kinds == ["craft_beer"]


def test_generic_bars_sort_by_name_clues():
    assert refine_kind("bar", "Dufferin Gate Tavern") == "pub"
    assert refine_kind("bar", "Home Base Bar & Grill") == "bar_grill"
    assert refine_kind("bar", "Elm Street Bar & Lounge") == "lounge"
    assert refine_kind("bar", "Kapital Sports Bar") == "sports_bar"
    assert refine_kind("bar", "Mill Street Brewery") == "craft_beer"
    assert refine_kind("bar", "Limelight Night Club") == "nightclub"
    assert refine_kind("bar", "The Pearl") == "bar"  # no clue: stays a Local bar


def test_name_clues_only_touch_generic_bars():
    assert refine_kind("cocktail_bar", "The Tavern") == "cocktail_bar"
    assert bar("The Grill Room", "wine_bar").kind == "wine_bar"
    assert bar("The Grill Room", "bar").kind == "bar_grill"  # also applied to cached bars on load
