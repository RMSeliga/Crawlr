"""City overview: WKB polygons, clipping, simplifying, and naming where a crawl is."""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from crawlr.models import BBox, Road  # noqa: E402
from crawlr.overview import (Hood, Overview, clip_ring, describe, find_intersections,  # noqa: E402
                             parse_wkb, short_street, simplify)


def wkb_polygon(rings):
    out = struct.pack("<BII", 1, 3, len(rings))
    for ring in rings:
        out += struct.pack("<I", len(ring)) + b"".join(struct.pack("<dd", lon, lat) for lat, lon in ring)
    return out


def test_parse_polygon_and_multipolygon():
    sq = [[0, 0], [0, 1], [1, 1], [1, 0], [0, 0]]
    lines, polys = parse_wkb(wkb_polygon([sq]))
    assert lines == [] and polys == [[[[float(a), float(b)] for a, b in sq]]]
    multi = struct.pack("<BII", 1, 6, 2) + wkb_polygon([sq]) + wkb_polygon([sq])
    assert len(parse_wkb(multi)[1]) == 2


def test_clip_ring_to_box():
    big = [[-1, -1], [-1, 2], [2, 2], [2, -1]]
    clipped = clip_ring(big, BBox(south=0, west=0, north=1, east=1))
    assert {(round(a, 6), round(b, 6)) for a, b in clipped} == {(0, 0), (0, 1), (1, 1), (1, 0)}
    assert clip_ring([[5, 5], [5, 6], [6, 6]], BBox(south=0, west=0, north=1, east=1)) == []


def test_simplify_drops_straight_points():
    line = [[0, 0], [0, 0.5], [0, 1], [1, 1]]
    assert simplify(line, 0.01) == [[0, 0], [0, 1], [1, 1]]


def road(name, cls, a, b):
    return Road(id=name + str(a), name=name, cls=cls, coords=[a, b])


def test_intersections_and_describe():
    x = [43.6500, -79.4000]
    roads = [road("Queen Street West", "secondary", [43.6500, -79.4100], x),
             road("Queen Street West", "secondary", x, [43.6500, -79.3900]),
             road("Ossington Avenue", "primary", [43.6600, -79.4000], x),
             road("Side Lane", "secondary", [43.6400, -79.4000], [43.6450, -79.4000])]
    xs = find_intersections(roads)
    assert [(lat, lon, label) for lat, lon, label, _ in xs] == [(43.65, -79.4, "Ossington Ave & Queen St W")]
    hood = Hood(name="Trinity Bellwoods", lat=43.65, lon=-79.40,
                rings=[[[43.64, -79.41], [43.66, -79.41], [43.66, -79.39], [43.64, -79.39]]])
    ov = Overview(bbox=BBox(south=43, west=-80, north=44, east=-79), roads=roads, hoods=[hood], intersections=xs)
    assert describe(ov, [(43.651, -79.401), (43.649, -79.399)]) == "Trinity Bellwoods, near Ossington Ave & Queen St W"
    assert describe(ov, [(43.70, -79.30)]) is None


def test_short_street_leaves_other_languages_alone():
    assert short_street("King Street West") == "King St W"
    assert short_street("Rue Saint-Denis") == "Rue Saint-Denis"
