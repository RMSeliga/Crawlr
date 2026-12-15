"""Walking directions: OSRM steps -> plain English, and the straight-line fallback."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from crawlr import directions  # noqa: E402
from crawlr.models import Step  # noqa: E402
from crawlr.routing import EstimateRouter, parse_osrm  # noqa: E402


def osrm_step(mtype, name, dist, modifier=None, loc=(-79.42, 43.65), coords=None, **extra):
    man = {"type": mtype, "location": list(loc), **extra}
    if modifier:
        man["modifier"] = modifier
    return {"name": name, "distance": dist, "duration": dist / 1.4, "maneuver": man,
            "geometry": {"coordinates": coords or [list(loc), [loc[0] + 0.001, loc[1]]]}}


def test_compass_points():
    assert directions.compass(0) == "north"
    assert directions.compass(93) == "east"
    assert directions.compass(181) == "south"
    assert directions.compass(314) == "northwest"
    assert directions.compass(359) == "north"


def test_instruction_sentences():
    f = directions.instruction
    assert f("depart", "", "Ossington Avenue", bearing_after=178) == "Head south on Ossington Avenue"
    assert f("turn", "left", "Queen Street West") == "Turn left onto Queen Street West"
    assert f("turn", "slight right", "Dundas Street") == "Bear right onto Dundas Street"
    assert f("turn", "straight", "King Street") == "Continue straight onto King Street"
    assert f("new name", "straight", "Shaw Street") == "Continue onto Shaw Street"
    assert f("end of road", "right", "Argyle Street") == "At the end of the road, turn right onto Argyle Street"
    assert f("fork", "slight left", "") == "Keep left at the fork"
    assert f("roundabout", "", "Main Street", exit_no=2) == "At the roundabout, take exit 2 onto Main Street"
    assert f("arrive", "right", "") == "Arrive at the next stop on your right"
    assert f("turn", "left", "") == "Turn left"


def test_parse_osrm_builds_steps_and_merges_tiny_ones():
    leg = {
        "distance": 640, "duration": 460,
        "steps": [
            osrm_step("depart", "Ossington Avenue", 300, bearing_after=180),
            osrm_step("new name", "", 15, "straight"),  # an unnamed bit of path: folded in
            osrm_step("turn", "Queen Street West", 320, "left"),
            osrm_step("continue", "Queen Street West", 5, "straight"),  # same street: folded in
            osrm_step("arrive", "", 0, "right"),
        ],
    }
    route = parse_osrm({"routes": [{"legs": [leg], "geometry": {"coordinates": [[-79.42, 43.65], [-79.41, 43.645]]}}]})
    steps = route.legs[0].steps
    assert [s.text for s in steps] == [
        "Head south on Ossington Avenue",
        "Turn left onto Queen Street West",
        "Arrive at the next stop on your right",
    ]
    assert steps[0].distance_m == 315 and steps[1].distance_m == 325
    assert steps[1].street == "Queen Street West" and steps[1].modifier == "left"
    assert steps[0].path[0] == [43.65, -79.42]  # [lat, lon]
    assert route.legs[0].walk_min == round(460 / 60, 1) and route.source == "osrm"


def test_a_real_turn_is_never_folded_even_when_short():
    steps = [
        Step(text="a", maneuver="depart", street="A", distance_m=100, lat=0, lon=0),
        Step(text="b", maneuver="turn", modifier="right", street="B", distance_m=10, lat=0, lon=0),
    ]
    assert len(directions.tidy(steps)) == 2


def test_estimate_router_gives_a_compass_heading():
    route = EstimateRouter().route([(43.650, -79.420), (43.660, -79.420)])
    steps = route.legs[0].steps
    assert steps[0].text.startswith("Head north toward the next stop")
    assert steps[-1].maneuver == "arrive"
    assert route.source == "estimate"
