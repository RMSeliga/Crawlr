"""Walking routes between stops.

Two routers behind one interface:
  * OsrmFootRouter: real street routes from the free FOSSGIS OSRM foot server.
  * EstimateRouter: offline straight-line estimate; also the fallback.
OpenRouteService (free key, matrix API) can be added here later.
"""
from __future__ import annotations

import logging
from functools import lru_cache
from typing import Protocol

import httpx

from . import config
from . import directions
from .geo import estimate_walk_m
from .models import Leg, Route

log = logging.getLogger(__name__)

Point = tuple[float, float]  # (lat, lon)


class WalkingRouter(Protocol):
    name: str

    def route(self, points: list[Point]) -> Route: ...


class EstimateRouter:
    name = "estimate"

    def route(self, points: list[Point]) -> Route:
        legs = []
        for (a_lat, a_lon), (b_lat, b_lon) in zip(points, points[1:]):
            meters = estimate_walk_m(a_lat, a_lon, b_lat, b_lon)
            legs.append(Leg(
                walk_min=round(meters / config.WALK_SPEED_M_PER_MIN, 1), distance_m=round(meters),
                steps=directions.estimate_leg((a_lat, a_lon), (b_lat, b_lon), meters),
            ))
        return Route(
            legs=legs,
            geometry=[[lat, lon] for lat, lon in points],
            total_walk_min=round(sum(leg.walk_min for leg in legs), 1),
            source=self.name,
        )


class OsrmFootRouter:
    name = "osrm"

    def __init__(self, base_url: str = config.OSRM_FOOT_URL) -> None:
        self.base_url = base_url.rstrip("/")

    def route(self, points: list[Point]) -> Route:
        return _osrm_route(self.base_url, tuple(points))


@lru_cache(maxsize=512)
def _osrm_route(base_url: str, points: tuple[Point, ...]) -> Route:
    coords = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in points)
    resp = httpx.get(
        f"{base_url}/{coords}",
        params={"overview": "full", "geometries": "geojson", "steps": "true"},
        headers={"User-Agent": config.USER_AGENT},
        timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != "Ok":
        raise RuntimeError(f"OSRM: {data.get('code')} {data.get('message', '')}")
    return parse_osrm(data)


def parse_osrm(data: dict) -> Route:
    """An OSRM /route response (geojson geometries, steps=true) -> Route with directions."""
    route = data["routes"][0]
    legs = [
        Leg(walk_min=round(l["duration"] / 60, 1), distance_m=round(l["distance"]), steps=directions.from_osrm_leg(l))
        for l in route["legs"]
    ]
    return Route(
        legs=legs,
        geometry=[[lat, lon] for lon, lat in route["geometry"]["coordinates"]],
        total_walk_min=round(sum(leg.walk_min for leg in legs), 1),
        source="osrm",
    )


class FallbackRouter:
    """Try the primary router; on any failure use the straight-line estimate."""

    def __init__(self, primary: WalkingRouter) -> None:
        self.primary = primary
        self.fallback = EstimateRouter()
        self.name = primary.name

    def route(self, points: list[Point]) -> Route:
        if len(points) < 2:
            return Route(legs=[], geometry=[[lat, lon] for lat, lon in points], total_walk_min=0, source="none")
        try:
            return self.primary.route(points)
        except Exception as exc:
            log.warning("Router %s failed (%s); using estimate", self.primary.name, exc)
            return self.fallback.route(points)


def get_router(name: str = config.WALK_ROUTER) -> WalkingRouter:
    if name == "estimate":
        return FallbackRouter(EstimateRouter())
    return FallbackRouter(OsrmFootRouter())
