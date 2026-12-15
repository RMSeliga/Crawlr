"""Beer bars and breweries share one "Craft beer" kind, including older cached data."""
from crawlr.models import Bar, Prefs


def test_old_beer_kinds_fold_into_craft_beer():
    for old in ("beer_bar", "brewery"):
        assert Bar(id="x", name="X", lat=0, lon=0, kind=old).kind == "craft_beer"
    assert Bar(id="x", name="X", lat=0, lon=0, kind="pub").kind == "pub"


def test_prefs_fold_and_dedupe_kinds():
    p = Prefs(vibes=["beer_bar", "brewery", "pub"], kinds=["brewery"])
    assert p.vibes == ["craft_beer", "pub"]
    assert p.kinds == ["craft_beer"]
