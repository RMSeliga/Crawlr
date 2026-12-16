"""Preference layer: vibes, opening hours, end destination, must-include and swaps."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from crawlr.hours import open_status, weekly_spans  # noqa: E402
from crawlr.models import Bar, EndPref, Place, Prefs  # noqa: E402
from crawlr.planner import suggest_crawls, suggest_swaps  # noqa: E402
from crawlr.transit import merge_entrances  # noqa: E402

FRI = "2026-12-18"  # a Friday
D = 0.001  # ~111 m of latitude


def line_of_bars(kinds, lat0=43.65, lon0=-79.40, step=2 * D, hours=None):
    return [
        Bar(id=f"b{i}", name=f"Bar {i}", lat=lat0 + i * step, lon=lon0, kind=k,
            opening_hours=(hours or {}).get(i))
        for i, k in enumerate(kinds)
    ]


# ------------------------------------------------------------------ opening hours
def test_hours_simple_and_overnight():
    assert open_status("Mo-Su 16:00-02:00", 4, 20 * 60, 21 * 60) is True
    assert open_status("Mo-Su 16:00-02:00", 4, 25 * 60, 25 * 60 + 30) is True  # 01:00-01:30
    assert open_status("Mo-Su 16:00-02:00", 4, 26 * 60, 26 * 60 + 30) is False  # 02:00-02:30
    assert open_status("Mo-Th 16:00-23:00; Fr 16:00-02:00; Su off", 6, 20 * 60, 21 * 60) is False
    assert open_status("Mo-Th 16:00-23:00; Fr 16:00-02:00", 4, 23 * 60 + 30, 24 * 60 + 30) is True


def test_hours_24_7_crosses_midnight_and_unknown_is_none():
    assert open_status("24/7", 2, 23 * 60, 25 * 60) is True
    assert open_status(None, 2, 0, 60) is None
    assert open_status("Mo-Fr 12:00-23:00; PH off", 2, 0, 60) is None
    assert weekly_spans("Sa,Su 12:00-14:00,17:00-23:00")[5] == [(720, 840), (1020, 1380)]


def test_closed_bar_is_never_suggested():
    bars = line_of_bars(["pub"] * 5, hours={2: "Mo-Su 12:00-19:00"})
    for s in suggest_crawls(bars, Prefs(stops=3, max_walk_min=10, date=FRI)):
        assert "b2" not in {st.bar_id for st in s.stops}


# ------------------------------------------------------------------ vibes vs walking
def test_matching_vibe_beats_a_closer_bar():
    # b1 is a pub 1 min away, b2 a cocktail bar ~6 min away. With a cocktail vibe,
    # the better match should win even though it is a longer (allowed) walk.
    bars = [
        Bar(id="b0", name="Start", lat=43.65, lon=-79.40, kind="cocktail_bar"),
        Bar(id="b1", name="Near pub", lat=43.65 + 0.6 * D, lon=-79.40, kind="pub"),
        Bar(id="b2", name="Far cocktails", lat=43.65 - 3.3 * D, lon=-79.40, kind="cocktail_bar"),
    ]
    best = suggest_crawls(bars, Prefs(stops=2, max_walk_min=8, vibes=["cocktail_bar"]))[0]
    assert {st.bar_id for st in best.stops} == {"b0", "b2"}
    assert any("match your bar types" in r for r in best.reasons)


def test_strict_kinds_still_filter():
    bars = line_of_bars(["pub", "wine_bar", "pub", "wine_bar", "nightclub"])
    for s in suggest_crawls(bars, Prefs(stops=2, max_walk_min=30, kinds=["wine_bar"], vibes=["wine_bar"])):
        assert {st.bar.kind for st in s.stops} == {"wine_bar"}


# ------------------------------------------------------------------ end destination
def test_crawl_ends_near_the_end_point():
    bars = line_of_bars(["pub", "bar", "wine_bar", "pub", "bar", "cocktail_bar", "pub", "bar"])
    home = (bars[-1].lat + 2 * D, bars[-1].lon)
    prefs = Prefs(stops=3, max_walk_min=5, end=EndPref(kind="address", label="Home", lat=home[0], lon=home[1]))
    sugs = suggest_crawls(bars, prefs)
    assert sugs
    for s in sugs:
        assert s.end_leg is not None and s.end_leg.name == "Home"
        assert s.end_leg.walk_min <= 5
        assert all(st.walk_min_from_prev <= 5 for st in s.stops[1:])


def test_end_near_any_station():
    bars = line_of_bars(["pub", "bar", "wine_bar", "pub", "bar"])
    stations = [Place(name="Far", lat=44.0, lon=-79.0), Place(name="Spadina", lat=bars[0].lat - D, lon=bars[0].lon)]
    s = suggest_crawls(bars, Prefs(stops=3, max_walk_min=5, end=EndPref(kind="subway")), end_points=stations)[0]
    assert s.end_leg.name == "Spadina"
    assert s.stops[-1].bar_id == "b0"


def test_unreachable_end_returns_nothing():
    bars = line_of_bars(["pub", "bar", "wine_bar"])
    prefs = Prefs(stops=2, max_walk_min=5, end=EndPref(kind="point", lat=44.5, lon=-79.0))
    assert suggest_crawls(bars, prefs) == []


def test_station_entrances_merge():
    p = [Place(name="Union Station", lat=43.6453, lon=-79.3806), Place(name="Union", lat=43.6455, lon=-79.3810),
         Place(name="King", lat=43.6490, lon=-79.3778)]
    assert [x.name for x in merge_entrances(p)] == ["Union Station", "King"]


# ------------------------------------------------------------------ must include / exclude
def test_must_include_and_exclude():
    bars = line_of_bars(["pub", "bar", "wine_bar", "pub", "bar", "cocktail_bar"])
    sugs = suggest_crawls(bars, Prefs(stops=3, max_walk_min=5, must_include=["b3"], exclude=["b2"]))
    assert sugs
    for s in sugs:
        ids = {st.bar_id for st in s.stops}
        assert "b3" in ids and "b2" not in ids


def test_default_stay_is_30_minutes():
    s = suggest_crawls(line_of_bars(["pub", "bar"]), Prefs(stops=2, max_walk_min=5, start_time="20:00"))[0]
    assert (s.stops[0].arrive_at, s.stops[0].leave_at) == ("20:00", "20:30")


# ------------------------------------------------------------------ swaps
def test_swaps_keep_walks_within_limit_and_rank_similar_first():
    bars = line_of_bars(["pub", "bar", "pub"], step=3 * D)
    # Candidates next to the middle stop: a pub-like beer bar and a nightclub, plus one far away.
    bars += [
        Bar(id="beer", name="Beer", lat=bars[1].lat + 0.3 * D, lon=-79.40 + 0.5 * D, kind="bar"),
        Bar(id="club", name="Club", lat=bars[1].lat - 0.3 * D, lon=-79.40 - 0.5 * D, kind="nightclub"),
        Bar(id="far", name="Far", lat=43.80, lon=-79.40, kind="bar"),
    ]
    crawl = suggest_crawls(bars[:3], Prefs(stops=3, max_walk_min=6))[0]
    idx = [st.bar_id for st in crawl.stops].index("b1")
    opts = suggest_swaps(crawl.stops, idx, bars, Prefs(stops=3, max_walk_min=6))
    ids = [o.bar.id for o in opts]
    assert "far" not in ids and not set(ids) & {"b0", "b2"}
    assert ids[0] == "beer"  # same kind as the bar being swapped out
    assert all(o.fits for o in opts if o.bar.id in ("beer", "club"))


def test_swaps_flag_near_misses():
    bars = line_of_bars(["pub", "bar", "pub"], step=3 * D)
    bars.append(Bar(id="edge", name="Edge", lat=bars[1].lat, lon=-79.40 + 4.5 * D, kind="bar"))
    crawl = suggest_crawls(bars[:3], Prefs(stops=3, max_walk_min=6))[0]
    idx = [st.bar_id for st in crawl.stops].index("b1")
    opts = {o.bar.id: o for o in suggest_swaps(crawl.stops, idx, bars, Prefs(stops=3, max_walk_min=6))}
    assert "edge" in opts and opts["edge"].fits is False


# ------------------------------------------------------------------ from scratch: area only
def test_area_keeps_every_bar_inside_the_radius():
    near = line_of_bars(["pub", "bar", "wine_bar", "cocktail_bar"])
    far = line_of_bars(["pub", "bar", "wine_bar", "cocktail_bar"], lat0=43.70)
    far = [b.model_copy(update={"id": "f" + b.id}) for b in far]
    prefs = Prefs(stops=3, max_walk_min=5, area_lat=43.70, area_lon=-79.40, area_radius_m=1000)
    sugs = suggest_crawls(near + far, prefs)
    assert sugs
    for s in sugs:
        assert all(st.bar_id.startswith("f") for st in s.stops)
