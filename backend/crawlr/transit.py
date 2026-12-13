"""Subway / metro stations of a city, for "end the crawl near a subway station".

Comes from Overture Maps Places like the bars do (open data, worldwide, no key),
and is cached as a small JSON file per city next to the database.

Note: the Overture category names below were not checked against a live query
when this was written; if a city returns no stations, look at what Overture calls
its stations there and add the name to STATION_CATEGORIES.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config
from .geo import haversine_m
from .models import BBox, Place

log = logging.getLogger(__name__)

STATION_CATEGORIES = (
    "metro_station",
    "subway_station",
    "light_rail_and_subway_stations",
    "underground_station",
)
SAME_STATION_WITHIN_M = 350.0  # entrances and platforms of one station collapse to one point


def _cache_path(city_id: str) -> Path:
    return config.DATA_DIR / "stations" / f"{city_id}.json"


def merge_entrances(places: list[Place]) -> list[Place]:
    """One point per station: same name within SAME_STATION_WITHIN_M metres."""
    kept: list[Place] = []
    for p in places:
        key = p.name.lower().replace(" station", "").strip()
        if any(
            k.name.lower().replace(" station", "").strip() == key
            and haversine_m(p.lat, p.lon, k.lat, k.lon) <= SAME_STATION_WITHIN_M
            for k in kept
        ):
            continue
        kept.append(p)
    return kept


def _fetch_overture(bbox: BBox) -> list[Place]:
    import duckdb

    from .providers.overture import S3_PLACES, latest_release

    cats = ", ".join(f"'{c}'" for c in STATION_CATEGORIES)
    sql = f"""
        SELECT names."primary" AS name,
               (bbox.ymin + bbox.ymax) / 2 AS lat,
               (bbox.xmin + bbox.xmax) / 2 AS lon
        FROM read_parquet('{S3_PLACES.format(release=latest_release())}', hive_partitioning = 1)
        WHERE bbox.xmin BETWEEN ? AND ?
          AND bbox.ymin BETWEEN ? AND ?
          AND (taxonomy."primary" IN ({cats}) OR basic_category IN ({cats}))
          AND names."primary" IS NOT NULL
    """
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region = 'us-west-2';")
    rows = con.execute(sql, [bbox.west, bbox.east, bbox.south, bbox.north]).fetchall()
    con.close()
    return merge_entrances([Place(name=n, lat=la, lon=lo) for n, la, lo in rows])


def stations_for_city(city_id: str, bbox: BBox) -> list[Place]:
    """Cached stations of a city; fetched on first use and after CITY_REFRESH_DAYS."""
    path = _cache_path(city_id)
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        fetched = datetime.fromisoformat(data["fetched_at"])
        if datetime.now(timezone.utc) - fetched < timedelta(days=config.CITY_REFRESH_DAYS):
            return [Place(**p) for p in data["stations"]]
    try:
        stations = _fetch_overture(bbox)
    except Exception as exc:
        log.warning("Could not load stations for %s: %s", city_id, exc)
        if path.exists():
            return [Place(**p) for p in json.loads(path.read_text(encoding="utf-8"))["stations"]]
        return []
    if not stations:  # don't remember "none": the category list may just need a fix
        return []
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"fetched_at": datetime.now(timezone.utc).isoformat(), "stations": [p.model_dump() for p in stations]}
        ),
        encoding="utf-8",
    )
    log.info("%s: %d stations", city_id, len(stations))
    return stations
