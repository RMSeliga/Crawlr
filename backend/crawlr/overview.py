"""A city-wide map overview from Overture: major roads, water and neighbourhoods.

Used for two things:

* the "draw your area" map, which needs enough context (the lake, the big roads and
  their names, neighbourhood names) to tell where you are drawing;
* naming where a suggested crawl is, e.g. "Trinity Bellwoods, near Queen St W & Ossington Ave".

One Overture query per layer for the whole city box (a few seconds each), then cached
as one JSON file per city. Everything here is city-agnostic.
"""
from __future__ import annotations

import json
import logging
import math
import re
import struct
import threading
from pathlib import Path
from typing import Optional, Protocol

from pydantic import BaseModel

from . import config
from .geo import haversine_m, in_polygon
from .models import BBox, Road

log = logging.getLogger(__name__)

CACHE_VERSION = 1
MAJOR_CLASSES = ("motorway", "trunk", "primary", "secondary")
WATER_SUBTYPES = ("lake", "ocean", "river", "reservoir", "water", "pond", "canal")
HOOD_SUBTYPES = ("neighborhood", "macrohood")
ROAD_RANK = {"motorway": 1, "trunk": 2, "primary": 4, "secondary": 3}  # motorways rarely make good landmarks
INTERSECTION_RADIUS_M = 450

S3 = "s3://overturemaps-us-west-2/release/{release}/theme={theme}/type={type}/*"


class Hood(BaseModel):
    name: str
    subtype: str = "neighborhood"
    lat: float  # label point
    lon: float
    rings: list[list[list[float]]]  # outer rings of [lat, lon]


class Overview(BaseModel):
    bbox: BBox
    roads: list[Road] = []
    water: list[list[list[float]]] = []  # polygon rings of [lat, lon], clipped to the box
    hoods: list[Hood] = []
    # Crossings of two differently named major roads: [lat, lon, "A & B", rank].
    intersections: list[tuple[float, float, str, int]] = []


class OverviewSourceError(RuntimeError):
    pass


class OverviewSource(Protocol):
    name: str

    def fetch(self, bbox: BBox) -> Overview: ...


# --------------------------------------------------------------------------- geometry
def parse_wkb(blob: bytes) -> tuple[list[list[list[float]]], list[list[list[list[float]]]]]:
    """WKB -> (lines, polygons), points as [lat, lon]. Handles (Multi)LineString,
    (Multi)Polygon and collections, 2D or with Z/M."""
    lines: list = []
    polys: list = []

    def coords(offset: int, bo: str, dims: int) -> tuple[list[list[float]], int]:
        (n,) = struct.unpack_from(bo + "I", blob, offset)
        offset += 4
        pts = struct.unpack_from(bo + "d" * (n * dims), blob, offset)
        return [[pts[i + 1], pts[i]] for i in range(0, n * dims, dims)], offset + 8 * n * dims

    def read(offset: int) -> int:
        bo = "<" if blob[offset] == 1 else ">"
        (gtype,) = struct.unpack_from(bo + "I", blob, offset + 1)
        offset += 5
        has_z = bool(gtype & 0x80000000) or 1000 <= gtype % 4000 < 2000 or gtype % 4000 >= 3000
        has_m = bool(gtype & 0x40000000) or 2000 <= gtype % 4000 < 4000
        base = (gtype & 0xFFFF) % 1000
        dims = 2 + has_z + has_m
        if base == 1:
            return offset + 8 * dims
        if base == 2:
            line, offset = coords(offset, bo, dims)
            lines.append(line)
            return offset
        if base == 3:
            (n,) = struct.unpack_from(bo + "I", blob, offset)
            offset += 4
            rings = []
            for _ in range(n):
                ring, offset = coords(offset, bo, dims)
                rings.append(ring)
            polys.append(rings)
            return offset
        if base in (4, 5, 6, 7):
            (n,) = struct.unpack_from(bo + "I", blob, offset)
            offset += 4
            for _ in range(n):
                offset = read(offset)
            return offset
        raise ValueError(f"Unsupported WKB geometry type {gtype}")

    read(0)
    return lines, polys


def simplify(points: list[list[float]], tol: float) -> list[list[float]]:
    """Douglas-Peucker in degrees (fine at city scale), iterative so long rings are safe."""
    if len(points) < 3 or tol <= 0:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (ay, ax), (by, bx) = points[a][:2], points[b][:2]
        dx, dy = bx - ax, by - ay
        norm = math.hypot(dx, dy)
        best, idx = -1.0, -1
        for i in range(a + 1, b):
            py, px = points[i][:2]
            d = abs(dy * (px - ax) - dx * (py - ay)) / norm if norm else math.hypot(px - ax, py - ay)
            if d > best:
                best, idx = d, i
        if best > tol:
            keep[idx] = True
            stack += [(a, idx), (idx, b)]
    return [p for p, k in zip(points, keep) if k]


def clip_ring(ring: list[list[float]], box: BBox) -> list[list[float]]:
    """Sutherland-Hodgman clip of a polygon ring to a lat/lon box."""
    edges = [
        (lambda p: p[1] >= box.west, lambda a, b: _cross_lon(a, b, box.west)),
        (lambda p: p[1] <= box.east, lambda a, b: _cross_lon(a, b, box.east)),
        (lambda p: p[0] >= box.south, lambda a, b: _cross_lat(a, b, box.south)),
        (lambda p: p[0] <= box.north, lambda a, b: _cross_lat(a, b, box.north)),
    ]
    out = ring
    for inside, cross in edges:
        if not out:
            break
        src, out = out, []
        prev = src[-1]
        for cur in src:
            if inside(cur):
                if not inside(prev):
                    out.append(cross(prev, cur))
                out.append(cur)
            elif inside(prev):
                out.append(cross(prev, cur))
            prev = cur
    return out


def _cross_lon(a, b, lon):
    t = (lon - a[1]) / (b[1] - a[1])
    return [a[0] + t * (b[0] - a[0]), lon]


def _cross_lat(a, b, lat):
    t = (lat - a[0]) / (b[0] - a[0])
    return [lat, a[1] + t * (b[1] - a[1])]


def _r(points: list[list[float]]) -> list[list[float]]:
    return [[round(p[0], 5), round(p[1], 5)] for p in points]


# Common English street suffixes, shortened for card headers. Other languages pass through.
_SHORT = [(r"\bStreet\b", "St"), (r"\bAvenue\b", "Ave"), (r"\bRoad\b", "Rd"), (r"\bBoulevard\b", "Blvd"),
          (r"\bDrive\b", "Dr"), (r"\bWest\b", "W"), (r"\bEast\b", "E"), (r"\bNorth\b", "N"), (r"\bSouth\b", "S")]


def short_street(name: str) -> str:
    for rx, sub in _SHORT:
        name = re.sub(rx, sub, name)
    return name


def find_intersections(roads: list[Road]) -> list[tuple[float, float, str, int]]:
    """Points where two differently named major roads meet (Overture splits roads at
    every crossing, so crossings are shared segment end points)."""
    ends: dict[tuple[float, float], dict[str, int]] = {}
    for r in roads:
        if not r.name:
            continue
        for p in (r.coords[0], r.coords[-1]):
            key = (round(p[0], 5), round(p[1], 5))
            names = ends.setdefault(key, {})
            names[r.name] = max(names.get(r.name, 0), ROAD_RANK.get(r.cls, 0))
    out = []
    seen: set[str] = set()
    for (lat, lon), names in ends.items():
        if len(names) < 2:
            continue
        top = sorted(names.items(), key=lambda kv: -kv[1])[:2]
        label = " & ".join(short_street(n) for n, _ in top)
        key = f"{label}@{round(lat, 3)},{round(lon, 3)}"  # one per crossing, not per lane
        if key in seen:
            continue
        seen.add(key)
        out.append((lat, lon, label, top[0][1] + top[1][1]))
    return out


# --------------------------------------------------------------------------- source
class OvertureOverview:
    name = "overture"

    def _query(self, con, theme: str, type_: str, where: str, cols: str, bbox: BBox):
        from .providers.overture import latest_release

        src = S3.format(release=latest_release(), theme=theme, type=type_)
        sql = f"""
            SELECT {cols}, {{wkb}} AS wkb
            FROM read_parquet('{src}', hive_partitioning = 1)
            WHERE bbox.xmin <= ? AND bbox.xmax >= ? AND bbox.ymin <= ? AND bbox.ymax >= ? AND {where}
        """
        params = [bbox.east, bbox.west, bbox.north, bbox.south]
        errors = []
        for wkb in ("ST_AsWKB(geometry)", "CAST(geometry AS BLOB)"):  # DuckDB 1.x / 2.x
            try:
                return con.execute(sql.format(wkb=wkb), params).fetchall()
            except Exception as exc:  # noqa: BLE001 - duckdb.Error, but keep the import lazy
                errors.append(f"{wkb}: {exc}")
        raise OverviewSourceError("; ".join(errors))

    def fetch(self, bbox: BBox) -> Overview:
        try:
            import duckdb
        except ImportError as exc:  # pragma: no cover
            raise OverviewSourceError("duckdb is not installed") from exc
        # Simplify to roughly a pixel of a phone-sized map of the whole box.
        tol = max(bbox.north - bbox.south, bbox.east - bbox.west) / 3000
        try:
            con = duckdb.connect()
            con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region = 'us-west-2';")
            try:
                con.execute("INSTALL spatial; LOAD spatial;")
            except Exception as exc:  # noqa: BLE001
                log.info("DuckDB spatial extension unavailable (%s)", exc)
            q = lambda vals: ", ".join(f"'{v}'" for v in vals)  # noqa: E731
            road_rows = self._query(con, "transportation", "segment",
                                    f"subtype = 'road' AND class IN ({q(MAJOR_CLASSES)})",
                                    'id, names."primary", class', bbox)
            water_rows = self._query(con, "base", "water", f"subtype IN ({q(WATER_SUBTYPES)})", "subtype", bbox)
            hood_rows = self._query(con, "divisions", "division_area",
                                    f"subtype IN ({q(HOOD_SUBTYPES)}) AND class = 'land'",
                                    'names."primary", subtype', bbox)
            con.close()
        except OverviewSourceError:
            raise
        except Exception as exc:
            raise OverviewSourceError(f"Overture overview query failed: {exc}") from exc

        roads: list[Road] = []
        for rid, name, cls, wkb in road_rows:
            try:
                lines, _ = parse_wkb(bytes(wkb))
            except (ValueError, struct.error, TypeError):
                continue
            for n, line in enumerate(lines):
                if len(line) >= 2:
                    roads.append(Road(id=f"{rid}" + (f"#{n}" if n else ""), name=name or "", cls=cls,
                                      coords=_r(simplify(line, tol / 4))))
        water: list[list[list[float]]] = []
        for _subtype, wkb in water_rows:
            try:
                _, polys = parse_wkb(bytes(wkb))
            except (ValueError, struct.error, TypeError):
                continue
            for rings in polys:
                for ring in rings:  # holes (islands) are drawn as their own rings, see crawlmap even-odd fill
                    clipped = clip_ring(simplify(ring, tol), bbox)
                    if len(clipped) >= 3:
                        water.append(_r(clipped))
        hoods: list[Hood] = []
        for name, subtype, wkb in hood_rows:
            if not name:
                continue
            try:
                _, polys = parse_wkb(bytes(wkb))
            except (ValueError, struct.error, TypeError):
                continue
            rings = [_r(simplify(p[0], tol)) for p in polys if p and len(p[0]) >= 3]
            if not rings:
                continue
            big = max(rings, key=len)
            lat = sum(p[0] for p in big) / len(big)
            lon = sum(p[1] for p in big) / len(big)
            hoods.append(Hood(name=name, subtype=subtype, lat=round(lat, 5), lon=round(lon, 5), rings=rings))
        log.info("Overture overview: %d major roads, %d water rings, %d neighbourhoods in %s",
                 len(roads), len(water), len(hoods), bbox)
        return Overview(bbox=bbox, roads=roads, water=water, hoods=hoods, intersections=find_intersections(roads))


class NoOverview:
    name = "none"

    def fetch(self, bbox: BBox) -> Overview:
        return Overview(bbox=bbox)


def get_overview_source(name: str = config.ROAD_SOURCE) -> OverviewSource:
    return NoOverview() if name == "none" else OvertureOverview()


# --------------------------------------------------------------------------- cache
class OverviewCache:
    """One overview per city, as JSON under the data folder."""

    def __init__(self, folder: Path, source: OverviewSource) -> None:
        self.folder = Path(folder)
        self.source = source
        self._lock = threading.Lock()
        self._mem: dict[str, Overview] = {}
        self._loading: set[str] = set()

    def _path(self, key: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", key)[:80]
        return self.folder / f"v{CACHE_VERSION}_{self.source.name}_{safe}.json"

    @staticmethod
    def key(city_id: str, bbox: BBox) -> str:
        return f"{city_id}_{bbox.south:.3f}_{bbox.west:.3f}_{bbox.north:.3f}_{bbox.east:.3f}"

    def cached(self, key: str) -> Optional[Overview]:
        if key in self._mem:
            return self._mem[key]
        path = self._path(key)
        if path.exists():
            try:
                ov = Overview.model_validate_json(path.read_text(encoding="utf-8"))
                self._mem[key] = ov
                return ov
            except (OSError, ValueError):
                return None
        return None

    def get(self, city_id: str, bbox: BBox) -> Overview:
        """The overview, fetching it (a few seconds) the first time."""
        key = self.key(city_id, bbox)
        ov = self.cached(key)
        if ov is not None:
            return ov
        with self._lock:
            ov = self.cached(key)
            if ov is not None:
                return ov
            ov = self.source.fetch(bbox)
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self._path(key).with_suffix(".tmp")
            tmp.write_text(ov.model_dump_json(), encoding="utf-8")
            tmp.replace(self._path(key))
            self._mem[key] = ov
            return ov

    def get_or_start(self, city_id: str, bbox: BBox) -> Optional[Overview]:
        """The overview if it is ready; otherwise start fetching it in the background."""
        key = self.key(city_id, bbox)
        ov = self.cached(key)
        if ov is not None or key in self._loading:
            return ov

        def run():
            try:
                self.get(city_id, bbox)
            except Exception as exc:  # noqa: BLE001 - background warm-up; the map shows its own error
                log.warning("Overview for %s failed: %s", city_id, exc)
            finally:
                self._loading.discard(key)

        self._loading.add(key)
        threading.Thread(target=run, daemon=True).start()
        return None


# --------------------------------------------------------------------------- naming places
def describe(ov: Overview, points: list[tuple[float, float]]) -> Optional[str]:
    """Where a group of points is, e.g. "Trinity Bellwoods, near Queen St W & Ossington Ave"."""
    if not points:
        return None
    lat = sum(p[0] for p in points) / len(points)
    lon = sum(p[1] for p in points) / len(points)
    parts = []
    hood = None
    for h in ov.hoods:
        if any(in_polygon(lat, lon, ring) for ring in h.rings):
            # Prefer a neighbourhood over a wider "macrohood", then the smaller outline.
            rank = (h.subtype != "neighborhood", sum(len(r) for r in h.rings))
            if hood is None or rank < hood[0]:
                hood = (rank, h.name)
    if hood:
        parts.append(hood[1])
    best = None
    for ilat, ilon, label, rank in ov.intersections:
        if abs(ilat - lat) > 0.006 or abs(ilon - lon) > 0.008:
            continue
        d = haversine_m(lat, lon, ilat, ilon)
        if d > INTERSECTION_RADIUS_M:
            continue
        score = rank - d / 150  # a big crossing a little further beats a small one next door
        if best is None or score > best[0]:
            best = (score, label)
    if best:
        parts.append(f"near {best[1]}")
    return ", ".join(parts) or None
