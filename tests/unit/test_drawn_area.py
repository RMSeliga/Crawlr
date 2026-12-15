"""Planning inside an area drawn on the map."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from crawlr.geo import in_polygon  # noqa: E402
from crawlr.models import Bar, Prefs  # noqa: E402
from crawlr.planner import suggest_crawls  # noqa: E402

SQUARE = [[43.0, -79.0], [43.0, -78.0], [44.0, -78.0], [44.0, -79.0]]


def test_point_in_polygon():
    assert in_polygon(43.5, -78.5, SQUARE)
    assert not in_polygon(44.5, -78.5, SQUARE)
    # An L shape: the notch is outside.
    ell = [[0, 0], [0, 2], [1, 2], [1, 1], [2, 1], [2, 0]]
    assert in_polygon(0.5, 1.5, ell)
    assert not in_polygon(1.5, 1.5, ell)


def make_bars():
    # Two groups of five bars about 3 km apart.
    return [Bar(id=f"g{g}-{i}", name=f"Bar {g}-{i}", lat=lat + i * 0.002, lon=lon, kind="pub")
            for g, (lat, lon) in enumerate(((43.650, -79.400), (43.680, -79.360))) for i in range(5)]


def test_only_bars_inside_the_drawn_area():
    around_b = [[43.675, -79.365], [43.675, -79.355], [43.695, -79.355], [43.695, -79.365]]
    sugs = suggest_crawls(make_bars(), Prefs(stops=3, max_walk_min=5, area_polygon=around_b))
    assert sugs
    assert all(st.bar_id.startswith("g1-") for s in sugs for st in s.stops)
    assert "All bars inside the area you drew" in sugs[0].reasons


def test_drawn_area_wins_over_the_circle():
    around_b = [[43.675, -79.365], [43.675, -79.355], [43.695, -79.355], [43.695, -79.365]]
    prefs = Prefs(stops=3, max_walk_min=5, area_polygon=around_b, area_lat=43.65, area_lon=-79.40, area_radius_m=500)
    assert all(st.bar_id.startswith("g1-") for s in suggest_crawls(make_bars(), prefs) for st in s.stops)
