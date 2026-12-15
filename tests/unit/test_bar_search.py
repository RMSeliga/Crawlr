"""Finding bars by name for the build-your-own crawl flow."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from crawlr.models import Bar  # noqa: E402
from crawlr.search import (  # noqa: E402
    ADDRESS, CLOSE_SPELLING, EXACT, PREFIX, SUBSTRING, WORD_PREFIXES, fold, match_rank, search_bars,
)


def bar(id, name, lat=43.65, lon=-79.40, address=None):
    return Bar(id=id, name=name, lat=lat, lon=lon, address=address)


def test_fold_ignores_case_accents_and_punctuation():
    assert fold("  Café   L'Express! ") == "cafe lexpress"
    assert fold("Bar & Grill") == "bar and grill"
    assert fold("O’Grady’s") == "ogradys"


def test_match_ranks():
    dakota = bar("d", "The Dakota Tavern", address="249 Ossington Ave")
    assert match_rank("the dakota tavern", dakota) == EXACT
    assert match_rank("Dakota Tavern", dakota) == EXACT  # "the" is optional
    assert match_rank("the dak", dakota) == PREFIX
    assert match_rank("dak tav", dakota) == WORD_PREFIXES
    assert match_rank("akota", dakota) == SUBSTRING
    assert match_rank("dakotta", dakota) == CLOSE_SPELLING
    assert match_rank("dakota ossington", dakota) == ADDRESS
    assert match_rank("pilot", dakota) is None
    assert match_rank("   ", dakota) is None


def test_best_match_first_then_nearest():
    bars = [
        bar("far", "Pint House", lat=43.70),
        bar("near", "Pint House", lat=43.651),
        bar("inside", "The Old Pint"),
        bar("exact", "Pint"),
        bar("other", "Wine Bar"),
    ]
    ids = [b.id for b, _, _ in search_bars(bars, "pint", near=(43.65, -79.40))]
    assert ids == ["exact", "near", "far", "inside"]


def test_exclude_and_limit():
    bars = [bar(f"b{i}", f"Bar {i}") for i in range(10)]
    hits = search_bars(bars, "bar", exclude=["b0", "b1"], limit=3)
    assert len(hits) == 3 and all(b.id not in ("b0", "b1") for b, _, _ in hits)
    assert all(d is None for _, _, d in hits)
