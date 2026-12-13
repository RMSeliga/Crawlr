"""Shared data shapes. These are the wire format of the API too (snake_case JSON)."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class Bar(BaseModel):
    id: str  # namespaced by source, e.g. "ovt:<id>" or "osm:node/123"
    name: str
    lat: float
    lon: float
    kind: str = "bar"  # bar, pub, cocktail_bar, wine_bar, sports_bar, nightclub, brewery, ...
    address: Optional[str] = None
    website: Optional[str] = None
    opening_hours: Optional[str] = None
    source: str = ""
    confidence: Optional[float] = None


class BBox(BaseModel):
    south: float
    west: float
    north: float
    east: float


class City(BaseModel):
    id: str
    name: str
    display_name: str
    bbox: BBox
    center_lat: float
    center_lon: float
    provider: str = ""
    bar_count: int = 0
    fetched_at: Optional[str] = None


class Stop(BaseModel):
    bar_id: str
    bar: Optional[Bar] = None  # snapshot, so a saved crawl still renders if data changes
    arrive_at: Optional[str] = None  # "HH:MM"
    leave_at: Optional[str] = None  # "HH:MM"
    walk_min_from_prev: Optional[float] = None


class Crawl(BaseModel):
    id: Optional[str] = None
    title: str = "My bar crawl"
    city: Optional[str] = None  # city id
    start_time: str = "20:00"
    stops: list[Stop] = Field(default_factory=list)
    total_walk_min: Optional[float] = None
    created_at: Optional[str] = None


class Prefs(BaseModel):
    stops: int = Field(4, ge=2, le=10)
    max_walk_min: float = Field(10, gt=0, le=60)  # max walk between consecutive stops
    max_total_walk_min: Optional[float] = None
    kinds: Optional[list[str]] = None  # None = any kind
    start_time: str = "20:00"
    minutes_per_stop: int = Field(45, ge=10, le=240)
    start_lat: Optional[float] = None  # optional: start near this point
    start_lon: Optional[float] = None


class Suggestion(BaseModel):
    stops: list[Stop]
    total_walk_min: float
    score: float
    reasons: list[str] = Field(default_factory=list)


class Leg(BaseModel):
    walk_min: float
    distance_m: float


class Route(BaseModel):
    legs: list[Leg]
    geometry: list[list[float]]  # [[lat, lon], ...]
    total_walk_min: float
    source: str  # "osrm" or "estimate"
