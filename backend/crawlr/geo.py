"""Small geometry helpers: distances, walking estimates and clock math."""
from __future__ import annotations

import math

from . import config

EARTH_RADIUS_M = 6_371_000.0


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def estimate_walk_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Straight-line distance stretched by a typical street-grid detour."""
    return haversine_m(lat1, lon1, lat2, lon2) * config.WALK_DETOUR_FACTOR


def estimate_walk_min(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    return estimate_walk_m(lat1, lon1, lat2, lon2) / config.WALK_SPEED_M_PER_MIN


def bbox_area_km2(south: float, west: float, north: float, east: float) -> float:
    height = haversine_m(south, west, north, west)
    mid = (south + north) / 2
    width = haversine_m(mid, west, mid, east)
    return height * width / 1e6


def in_polygon(lat: float, lon: float, polygon: list[list[float]]) -> bool:
    """Whether a point is inside a polygon of [lat, lon] points (ray casting; small areas,
    so treating degrees as flat is fine)."""
    inside = False
    n = len(polygon)
    for i in range(n):
        (lat1, lon1), (lat2, lon2) = polygon[i][:2], polygon[(i + 1) % n][:2]
        if (lat1 > lat) != (lat2 > lat):
            cross = lon1 + (lat - lat1) * (lon2 - lon1) / (lat2 - lat1)
            if lon < cross:
                inside = not inside
    return inside


def parse_hhmm(value: str) -> int:
    """'20:30' -> minutes after midnight."""
    h, m = value.strip().split(":")
    return int(h) * 60 + int(m)


def format_hhmm(minutes: float) -> str:
    """Minutes after midnight -> 'HH:MM' (wraps past midnight)."""
    total = int(round(minutes)) % (24 * 60)
    return f"{total // 60:02d}:{total % 60:02d}"
