"""Shared data shapes. These are the wire format of the API too (snake_case JSON)."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from .kinds import normalize_kind, refine_kind


class Bar(BaseModel):
    id: str  # namespaced by source, e.g. "ovt:<id>" or "osm:node/123"
    name: str
    lat: float
    lon: float
    kind: str = "bar"  # bar, pub, cocktail_bar, wine_bar, sports_bar, nightclub, craft_beer, bar_grill, ... ("bar" = Local bar)
    address: Optional[str] = None
    website: Optional[str] = None
    opening_hours: Optional[str] = None
    phone: Optional[str] = None
    source: str = ""
    confidence: Optional[float] = None

    @model_validator(mode="after")
    def _refine_kind(self) -> "Bar":
        # Runs on every load, so bars cached before a kind change are sorted too.
        self.kind = refine_kind(self.kind, self.name)
        return self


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
    date: Optional[str] = None  # "YYYY-MM-DD" the crawl starts on; None = not set yet
    stops: list[Stop] = Field(default_factory=list)
    total_walk_min: Optional[float] = None
    created_at: Optional[str] = None

    @field_validator("date", mode="before")
    @classmethod
    def _check_date(cls, v):
        if v in (None, ""):
            return None
        from datetime import date

        try:
            return date.fromisoformat(str(v)).isoformat()
        except ValueError:
            raise ValueError("date must look like 2026-12-31") from None


class EndPref(BaseModel):
    """Where the crawl should finish. "subway": near any subway/metro station of the
    city (the API fills in the stations). "address"/"point": near lat/lon."""
    kind: Literal["subway", "address", "point"]
    label: Optional[str] = None
    lat: Optional[float] = None
    lon: Optional[float] = None


class Place(BaseModel):
    name: str
    lat: float
    lon: float


class Prefs(BaseModel):
    stops: int = Field(4, ge=2, le=10)
    max_walk_min: float = Field(10, gt=0, le=60)  # max walk between consecutive stops
    max_total_walk_min: Optional[float] = None
    kinds: Optional[list[str]] = None  # hard filter: only these kinds (None = any kind)
    vibes: Optional[list[str]] = None  # soft: kinds the user would like; they score higher
    # Optional split of the ticked vibes, e.g. {"pub": 0.5, "wine_bar": 0.25, "craft_beer": 0.25}:
    # the crawl aims for about that share of stops of each kind. Implies vibes.
    vibe_shares: Optional[dict[str, float]] = Field(None, max_length=20)
    start_time: str = "20:00"
    date: Optional[str] = None  # "YYYY-MM-DD" of the crawl, for opening hours; None = today
    minutes_per_stop: int = Field(30, ge=10, le=240)
    # Where: either an area (centre + radius; only bars inside it are used) and/or a
    # start point (the first bar is near it) and an end (the last bar is near it).
    area_lat: Optional[float] = None
    area_lon: Optional[float] = None
    area_radius_m: float = Field(1500, gt=0, le=20000)
    # Or an area drawn on the map: [[lat, lon], ...], closed automatically. Wins over the circle.
    area_polygon: Optional[list[list[float]]] = Field(None, min_length=3, max_length=500)

    @field_validator("kinds", "vibes")
    @classmethod
    def _fold_kinds(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        return None if v is None else list(dict.fromkeys(normalize_kind(k) for k in v))

    @field_validator("vibe_shares")
    @classmethod
    def _fold_shares(cls, v: Optional[dict[str, float]]) -> Optional[dict[str, float]]:
        if not v:
            return None
        out: dict[str, float] = {}
        for k, share in v.items():
            if share < 0 or share != share:
                raise ValueError("bar type shares must be zero or more")
            out[normalize_kind(k)] = out.get(normalize_kind(k), 0.0) + share
        total = sum(out.values())
        if total <= 0:
            return None
        return {k: share / total for k, share in out.items() if share > 0}

    @model_validator(mode="after")
    def _shares_imply_vibes(self) -> "Prefs":
        if self.vibe_shares:
            self.vibes = list(dict.fromkeys([*(self.vibes or []), *self.vibe_shares]))
        return self
    start_lat: Optional[float] = None  # optional: start near this point
    start_lon: Optional[float] = None
    end: Optional[EndPref] = None  # optional: finish near a subway station or an address
    must_include: list[str] = Field(default_factory=list)  # bar ids every suggestion must contain
    exclude: list[str] = Field(default_factory=list)  # bar ids never to suggest


class EndLeg(BaseModel):
    """The walk from the last bar to the chosen end destination."""
    name: str
    lat: float
    lon: float
    walk_min: float


class Suggestion(BaseModel):
    stops: list[Stop]
    total_walk_min: float
    score: float
    reasons: list[str] = Field(default_factory=list)
    end_leg: Optional[EndLeg] = None
    where: Optional[str] = None  # e.g. "Trinity Bellwoods, near Queen St W & Ossington Ave"


class SwapOption(BaseModel):
    """A bar that could replace one stop of a crawl."""
    bar: Bar
    match: float  # 0-100: similarity to the current bar + how well it fits the preferences
    fits: bool  # True when every walk stays within the max walk and it is not known to be closed
    walk_from_current_min: float
    walk_from_prev_min: Optional[float] = None
    walk_to_next_min: Optional[float] = None
    added_walk_min: float  # change in the crawl's total walking (negative = shorter)
    open_status: Optional[bool] = None  # True open, False closed, None unknown


class Step(BaseModel):
    """One walking instruction, e.g. "Turn left onto Queen Street West"."""
    text: str
    maneuver: str  # depart, turn, continue, arrive, ... (OSRM's maneuver types)
    modifier: str = ""  # left, right, slight left, straight, ...
    street: str = ""
    distance_m: float = 0  # walked after this instruction, until the next one
    lat: float  # where the instruction applies
    lon: float
    path: list[list[float]] = Field(default_factory=list)  # [[lat, lon], ...] walked in this step


class Leg(BaseModel):
    walk_min: float
    distance_m: float
    steps: list[Step] = Field(default_factory=list)


class Route(BaseModel):
    legs: list[Leg]
    geometry: list[list[float]]  # [[lat, lon], ...]
    total_walk_min: float
    source: str  # "osrm" or "estimate"


class Road(BaseModel):
    """A street drawn on the crawl map (from Overture's transportation data)."""
    id: str
    name: str = ""
    cls: str  # Overture road class: primary, secondary, residential, ...
    coords: list[list[float]]  # [[lat, lon], ...]
