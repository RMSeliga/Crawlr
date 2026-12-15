"""Streets around a crawl, for Crawlr's own minimal map.

The crawl map draws the walking route on top of the surrounding streets, without
map tiles. The streets come from Overture Maps' transportation theme (open data,
worldwide, no key), read with DuckDB the same way the bars are.

Streets are cached on disk in small square tiles (0.01 deg, about 1 km), so each
part of a city is pulled from Overture once and every later crawl map nearby
draws instantly.
"""
from __future__ import annotations

import json
import logging
import math
import struct
import threading
from pathlib import Path
from typing import Iterable, Protocol

from . import config
from .models import BBox, Road

log = logging.getLogger(__name__)

TILE_DEG = 0.01
MAX_TILES = 64  # about 8 x 8 km: far more than any walkable crawl
CACHE_VERSION = 1

# Overture road classes worth drawing. Footways, service lanes and the like would
# clutter a small map; the walking route itself is drawn from the router anyway.
ROAD_CLASSES = (
    "motorway", "trunk", "primary", "secondary", "tertiary",
    "residential", "living_street", "unclassified", "pedestrian",
)

S3_SEGMENTS = "s3://overturemaps-us-west-2/release/{release}/theme=transportation/type=segment/*"


class RoadSourceError(RuntimeError):
    pass


class RoadSource(Protocol):
    name: str

    def fetch_roads(self, bbox: BBox) -> list[Road]: ...


# --------------------------------------------------------------------------- geometry
def parse_wkb_lines(blob: bytes) -> list[list[list[float]]]:
    """WKB LineString / MultiLineString (2D, Z or M) -> lines of [lat, lon] points."""
    lines: list[list[list[float]]] = []

    def read(offset: int) -> int:
        little = blob[offset] == 1
        bo = "<" if little else ">"
        (gtype,) = struct.unpack_from(bo + "I", blob, offset + 1)
        offset += 5
        has_z = bool(gtype & 0x80000000) or 1000 <= gtype % 4000 < 2000 or gtype % 4000 >= 3000
        has_m = bool(gtype & 0x40000000) or 2000 <= gtype % 4000 < 4000
        base = (gtype & 0xFFFF) % 1000
        dims = 2 + has_z + has_m
        if base == 2:
            (n,) = struct.unpack_from(bo + "I", blob, offset)
            offset += 4
            pts = struct.unpack_from(bo + "d" * (n * dims), blob, offset)
            offset += 8 * n * dims
            lines.append([[round(pts[i + 1], 6), round(pts[i], 6)] for i in range(0, n * dims, dims)])
            return offset
        if base == 5:
            (n,) = struct.unpack_from(bo + "I", blob, offset)
            offset += 4
            for _ in range(n):
                offset = read(offset)
            return offset
        raise ValueError(f"Unsupported WKB geometry type {gtype}")

    read(0)
    return lines


# --------------------------------------------------------------------------- tiles
def tiles_for(bbox: BBox) -> list[tuple[int, int]]:
    """Tile keys (x, y) of the 0.01 degree grid covering the box."""
    x0, x1 = math.floor(bbox.west / TILE_DEG), math.floor(bbox.east / TILE_DEG)
    y0, y1 = math.floor(bbox.south / TILE_DEG), math.floor(bbox.north / TILE_DEG)
    return [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


def tile_bbox(tile: tuple[int, int]) -> BBox:
    x, y = tile
    return BBox(south=round(y * TILE_DEG, 6), west=round(x * TILE_DEG, 6),
                north=round((y + 1) * TILE_DEG, 6), east=round((x + 1) * TILE_DEG, 6))


def union_bbox(boxes: Iterable[BBox]) -> BBox:
    boxes = list(boxes)
    return BBox(south=min(b.south for b in boxes), west=min(b.west for b in boxes),
                north=max(b.north for b in boxes), east=max(b.east for b in boxes))


def _touches(road: Road, box: BBox) -> bool:
    lats = [p[0] for p in road.coords]
    lons = [p[1] for p in road.coords]
    return min(lats) <= box.north and max(lats) >= box.south and min(lons) <= box.east and max(lons) >= box.west


# --------------------------------------------------------------------------- sources
class OvertureRoads:
    name = "overture"

    def fetch_roads(self, bbox: BBox) -> list[Road]:
        try:
            import duckdb
        except ImportError as exc:  # pragma: no cover
            raise RoadSourceError("duckdb is not installed") from exc
        from .providers.overture import latest_release

        src = S3_SEGMENTS.format(release=latest_release())
        classes = ", ".join(f"'{c}'" for c in ROAD_CLASSES)
        # How to get WKB out of the geometry column differs by DuckDB version: 1.x needs
        # ST_AsWKB (a plain cast fails), 2.x can cast. Try one, then the other.
        sql = f"""
            SELECT id, names."primary" AS name, class, {{wkb}} AS wkb
            FROM read_parquet('{src}', hive_partitioning = 1)
            WHERE bbox.xmin <= ? AND bbox.xmax >= ?
              AND bbox.ymin <= ? AND bbox.ymax >= ?
              AND subtype = 'road'
              AND class IN ({classes})
        """
        params = [bbox.east, bbox.west, bbox.north, bbox.south]
        try:
            con = duckdb.connect()
            con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region = 'us-west-2';")
            try:
                con.execute("INSTALL spatial; LOAD spatial;")
            except Exception as exc:  # not essential: DuckDB 2.x can cast without it
                log.info("DuckDB spatial extension unavailable (%s)", exc)
            rows = None
            errors = []
            for wkb in ("ST_AsWKB(geometry)", "CAST(geometry AS BLOB)"):
                try:
                    rows = con.execute(sql.format(wkb=wkb), params).fetchall()
                    break
                except duckdb.Error as exc:
                    errors.append(f"{wkb}: {exc}")
            con.close()
            if rows is None:
                raise RoadSourceError("; ".join(errors))
        except RoadSourceError:
            raise
        except Exception as exc:
            raise RoadSourceError(f"Overture streets query failed: {exc}") from exc

        roads = []
        bad = 0
        for rid, name, cls, wkb in rows:
            try:
                lines = parse_wkb_lines(bytes(wkb))
            except (ValueError, struct.error, TypeError):
                bad += 1
                continue
            for n, line in enumerate(lines):
                if len(line) >= 2:
                    roads.append(Road(id=f"{rid}" + (f"#{n}" if n else ""), name=name or "", cls=cls, coords=line))
        if rows and bad == len(rows):
            raise RoadSourceError("Overture streets came back in a shape Crawlr can't read")
        log.info("Overture: %d streets in %s (%d unreadable)", len(roads), bbox, bad)
        return roads


class NoRoads:
    """Draw the route only (no surrounding streets)."""
    name = "none"

    def fetch_roads(self, bbox: BBox) -> list[Road]:
        return []


def get_road_source(name: str = config.ROAD_SOURCE) -> RoadSource:
    return NoRoads() if name == "none" else OvertureRoads()


# --------------------------------------------------------------------------- cache
class RoadCache:
    """Streets per tile, kept as small JSON files under the data folder."""

    def __init__(self, folder: Path, source: RoadSource) -> None:
        self.folder = Path(folder)
        self.source = source
        self._lock = threading.Lock()  # one Overture query at a time

    def _path(self, tile: tuple[int, int]) -> Path:
        return self.folder / f"v{CACHE_VERSION}_{self.source.name}_{tile[0]}_{tile[1]}.json"

    def _read(self, tile) -> list[Road] | None:
        path = self._path(tile)
        if not path.exists():
            return None
        try:
            return [Road(**r) for r in json.loads(path.read_text(encoding="utf-8"))]
        except (OSError, ValueError, TypeError):
            return None

    def _write(self, tile, roads: list[Road]) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self._path(tile).with_suffix(".tmp")
        tmp.write_text(json.dumps([r.model_dump() for r in roads], separators=(",", ":")), encoding="utf-8")
        tmp.replace(self._path(tile))

    def roads(self, bbox: BBox) -> list[Road]:
        tiles = tiles_for(bbox)
        if len(tiles) > MAX_TILES:
            raise ValueError("That area is too big for a crawl map")
        found: dict[tuple[int, int], list[Road]] = {}
        missing = []
        for t in tiles:
            cached = self._read(t)
            if cached is None:
                missing.append(t)
            else:
                found[t] = cached
        if missing:
            with self._lock:
                # Another request may have filled some tiles while we waited.
                still = []
                for t in missing:
                    cached = self._read(t)
                    if cached is None:
                        still.append(t)
                    else:
                        found[t] = cached
                if still:
                    fetched = self.source.fetch_roads(union_bbox(tile_bbox(t) for t in still))
                    for t in still:
                        box = tile_bbox(t)
                        found[t] = [r for r in fetched if _touches(r, box)]
                        self._write(t, found[t])
        seen: set[str] = set()
        out = []
        for t in tiles:
            for r in found[t]:
                if r.id not in seen:
                    seen.add(r.id)
                    out.append(r)
        return out
