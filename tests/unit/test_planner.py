import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from crawlr.geo import estimate_walk_min, format_hhmm, parse_hhmm  # noqa: E402
from crawlr.models import Bar, Prefs  # noqa: E402
from crawlr.planner import clusters, dedupe_bars, suggest_crawls  # noqa: E402

# Two tight groups of bars ~3 km apart (offsets in degrees; 0.001 lat ~ 111 m).
BASE_A = (43.650, -79.400)
BASE_B = (43.680, -79.360)


def make_bars():
    bars = []
    kinds = ["pub", "cocktail_bar", "wine_bar", "sports_bar", "bar"]
    for g, (lat0, lon0) in enumerate((BASE_A, BASE_B)):
        for i in range(5):
            bars.append(Bar(id=f"g{g}-{i}", name=f"Bar {g}-{i}", lat=lat0 + i * 0.002, lon=lon0, kind=kinds[i]))
    return bars


def test_every_hop_respects_max_walk():
    prefs = Prefs(stops=4, max_walk_min=5)
    sugs = suggest_crawls(make_bars(), prefs)
    assert sugs, "expected at least one suggestion"
    for s in sugs:
        assert len(s.stops) == 4
        assert all(st.walk_min_from_prev <= 5 for st in s.stops[1:])
        assert s.stops[0].walk_min_from_prev is None


def test_suggestions_do_not_share_bars():
    sugs = suggest_crawls(make_bars(), Prefs(stops=3, max_walk_min=5))
    seen = set()
    for s in sugs:
        ids = {st.bar_id for st in s.stops}
        assert not (ids & seen)
        seen |= ids


def test_impossible_limit_returns_nothing():
    assert suggest_crawls(make_bars(), Prefs(stops=4, max_walk_min=1)) == []


def test_kind_filter():
    sugs = suggest_crawls(make_bars(), Prefs(stops=2, max_walk_min=30, kinds=["pub", "wine_bar"]))
    for s in sugs:
        assert {st.bar.kind for st in s.stops} <= {"pub", "wine_bar"}


def test_start_point_prefers_nearby_group():
    prefs = Prefs(stops=3, max_walk_min=5, start_lat=BASE_B[0], start_lon=BASE_B[1])
    best = suggest_crawls(make_bars(), prefs)[0]
    assert all(st.bar_id.startswith("g1") for st in best.stops)


def test_times_follow_stays_and_walks():
    s = suggest_crawls(make_bars(), Prefs(stops=2, max_walk_min=5, start_time="21:30", minutes_per_stop=30))[0]
    assert s.stops[0].arrive_at == "21:30"
    assert s.stops[0].leave_at == "22:00"
    assert parse_hhmm(s.stops[1].arrive_at) >= parse_hhmm("22:00")


def test_clusters_find_both_groups():
    found = clusters(make_bars(), max_walk_min=5, min_size=3)
    assert sorted(c["size"] for c in found) == [5, 5]


def test_dedupe_same_name_close_by():
    a = Bar(id="1", name="The Pub", lat=43.65, lon=-79.4)
    b = Bar(id="2", name="the pub", lat=43.6501, lon=-79.4)
    c = Bar(id="3", name="The Pub", lat=43.70, lon=-79.4)
    assert [x.id for x in dedupe_bars([a, b, c])] == ["1", "3"]


def test_clock_helpers():
    assert format_hhmm(parse_hhmm("23:30") + 45) == "00:15"
    assert 1.0 < estimate_walk_min(43.65, -79.40, 43.651, -79.40) < 2.5
