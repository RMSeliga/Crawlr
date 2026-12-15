"""Streets for the crawl map: WKB parsing, tiles and the on-disk cache."""
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from crawlr import roads  # noqa: E402
from crawlr.models import BBox, Road  # noqa: E402


def wkb_line(points, little=True, z=False):
    bo = "<" if little else ">"
    gtype = 1002 if z else 2
    out = bytes([1 if little else 0]) + struct.pack(bo + "II", gtype, len(points))
    for lon, lat in points:
        out += struct.pack(bo + ("ddd" if z else "dd"), lon, lat, *((5.0,) if z else ()))
    return out


def test_parse_linestring_both_byte_orders_and_z():
    pts = [(-79.42, 43.65), (-79.41, 43.651)]
    expect = [[[43.65, -79.42], [43.651, -79.41]]]
    assert roads.parse_wkb_lines(wkb_line(pts)) == expect
    assert roads.parse_wkb_lines(wkb_line(pts, little=False)) == expect
    assert roads.parse_wkb_lines(wkb_line(pts, z=True)) == expect


def test_parse_multilinestring():
    a, b = wkb_line([(0, 1), (2, 3)]), wkb_line([(4, 5), (6, 7)])
    multi = bytes([1]) + struct.pack("<II", 5, 2) + a + b
    assert roads.parse_wkb_lines(multi) == [[[1, 0], [3, 2]], [[5, 4], [7, 6]]]


def test_parse_rejects_points():
    with pytest.raises(ValueError):
        roads.parse_wkb_lines(bytes([1]) + struct.pack("<Idd", 1, 0.0, 0.0))


def test_tiles_cover_the_box():
    tiles = roads.tiles_for(BBox(south=43.645, west=-79.425, north=43.652, east=-79.405))
    assert len(tiles) == 3 * 2
    box = roads.union_bbox(roads.tile_bbox(t) for t in tiles)
    assert box.south <= 43.645 and box.north >= 43.652 and box.west <= -79.425 and box.east >= -79.405


class FakeSource:
    name = "fake"

    def __init__(self):
        self.calls = []

    def fetch_roads(self, bbox):
        self.calls.append(bbox)
        return [
            Road(id="queen", name="Queen Street West", cls="primary", coords=[[43.6455, -79.425], [43.6475, -79.405]]),
            Road(id="far", name="Far Road", cls="residential", coords=[[43.70, -79.30], [43.71, -79.29]]),
        ]


def test_cache_fetches_each_area_once(tmp_path):
    src = FakeSource()
    cache = roads.RoadCache(tmp_path, src)
    box = BBox(south=43.645, west=-79.425, north=43.648, east=-79.415)
    first = cache.roads(box)
    assert [r.id for r in first] == ["queen"]  # once, though it crosses several tiles
    assert len(src.calls) == 1
    assert cache.roads(box) == first
    assert len(src.calls) == 1  # second time straight from disk
    cache.roads(BBox(south=43.645, west=-79.425, north=43.648, east=-79.405))  # one new column of tiles
    assert len(src.calls) == 2
    assert src.calls[1].west >= -79.42  # only the missing tiles were asked for


def test_cache_refuses_huge_areas(tmp_path):
    with pytest.raises(ValueError):
        roads.RoadCache(tmp_path, FakeSource()).roads(BBox(south=43.0, west=-80.0, north=44.0, east=-79.0))
