"""HTTP API + static frontend. Run with:  python -m uvicorn crawlr.app:app --app-dir backend"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, live, overview, payments, planner, ratelimit, roads, search, sharing, transit
from .geo import bbox_area_km2
from .geocode import GeocodeError, search_address, search_cities
from .models import Bar, BBox, City, Crawl, Place, Prefs, Road, Route, Stop, Suggestion, SwapOption
from .providers import BarProviderError, get_provider
from .routing import get_router
from .store import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("crawlr")

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"

app = FastAPI(title="Crawlr", version="0.1.0")
app.add_middleware(GZipMiddleware, minimum_size=2000)  # map data is large but compresses well
limiter = ratelimit.RateLimiter(enabled=config.RATE_LIMITS)
store = Store(config.DB_PATH)
router = get_router()
road_cache = roads.RoadCache(config.ROADS_DIR, roads.get_road_source())
overview_cache = overview.OverviewCache(config.OVERVIEW_DIR, overview.get_overview_source())
_load_locks: dict[str, threading.Lock] = {}
_bars_cache: dict[str, tuple[str, list[Bar]]] = {}  # city_id -> (fetched_at, bars)


def _bars(city: City) -> list[Bar]:
    cached = _bars_cache.get(city.id)
    if cached and cached[0] == city.fetched_at:
        return cached[1]
    bars = store.bars_for_city(city.id)
    _bars_cache[city.id] = (city.fetched_at or "", bars)
    return bars


def _is_stale(city: City) -> bool:
    if not city.fetched_at:
        return True
    fetched = datetime.fromisoformat(city.fetched_at)
    return datetime.now(timezone.utc) - fetched > timedelta(days=config.CITY_REFRESH_DAYS)


# --------------------------------------------------------------------------- health
@app.get("/api/health", include_in_schema=False)
def health():
    """For the host's health check: answers once the app is up and the database opens."""
    store.ping()
    return {"ok": True}


# --------------------------------------------------------------------------- config
@app.get("/api/config")
def public_config():
    """Settings the frontend needs: the public address for share links (empty when
    the app only runs on this computer)."""
    return {"public_base_url": config.PUBLIC_BASE_URL or None}


# --------------------------------------------------------------------------- cities
class LoadCityRequest(BaseModel):
    query: str
    refresh: bool = False


@app.get("/api/cities", response_model=list[City])
def list_cities():
    return store.list_cities()


@app.get("/api/cities/search")
def find_cities(q: str):
    try:
        return search_cities(q)
    except GeocodeError as exc:
        raise HTTPException(502, str(exc))


@app.post("/api/cities/load", response_model=City)
def load_city(req: LoadCityRequest):
    """Geocode a city and pull its bars (slow the first time, cached afterwards)."""
    try:
        matches = search_cities(req.query, limit=1)
    except GeocodeError as exc:
        raise HTTPException(502, str(exc))
    if not matches:
        raise HTTPException(404, f"No place found for {req.query!r}")
    m = matches[0]

    existing = store.get_city(m["id"])
    if existing and not req.refresh and not _is_stale(existing):
        return existing

    b = m["bbox"]
    area = bbox_area_km2(b.south, b.west, b.north, b.east)
    if area > config.MAX_CITY_AREA_KM2:
        raise HTTPException(
            400, f"{m['display_name']} covers about {area:,.0f} km², too big to load. Try a city name."
        )

    lock = _load_locks.setdefault(m["id"], threading.Lock())
    with lock:
        existing = store.get_city(m["id"])
        if existing and not req.refresh and not _is_stale(existing):
            return existing
        provider = get_provider(config.BAR_PROVIDER)
        log.info("Loading bars for %s from %s (%.0f km²)", m["display_name"], provider.name, area)
        try:
            bars = planner.dedupe_bars(provider.fetch_bars(b))
        except BarProviderError as exc:
            if existing:  # keep serving the old copy rather than failing
                log.warning("Refresh failed, keeping cached bars: %s", exc)
                return existing
            raise HTTPException(502, str(exc))
        city = City(**{k: m[k] for k in ("id", "name", "display_name", "bbox", "center_lat", "center_lon")},
                    provider=provider.name)
        return store.save_city_with_bars(city, bars)


@app.get("/api/cities/{city_id}/bars", response_model=list[Bar])
def city_bars(city_id: str, q: Optional[str] = None, kind: Optional[str] = None):
    city = store.get_city(city_id)
    if not city:
        raise HTTPException(404, "City not loaded")
    bars = _bars(city)
    if kind:
        kinds = set(kind.split(","))
        bars = [b for b in bars if b.kind in kinds]
    if q:
        ql = q.lower()
        bars = [b for b in bars if ql in b.name.lower() or ql in (b.address or "").lower()]
    return bars


class BarHit(BaseModel):
    bar: Bar
    distance_m: Optional[float] = None  # from lat/lon when they were given


@app.get("/api/cities/{city_id}/bars/search", response_model=list[BarHit])
def search_city_bars(city_id: str, q: str, lat: Optional[float] = None, lon: Optional[float] = None,
                     limit: int = 20, exclude: str = ""):
    """Bars whose name matches q, best match first (see search.py). With lat/lon, equally
    good matches come nearest first. exclude is a comma-separated list of bar ids to skip
    (the ones already in the crawl)."""
    city = _city_or_404(city_id)
    near = (lat, lon) if lat is not None and lon is not None else None
    hits = search.search_bars(_bars(city), q, near=near, limit=max(1, min(limit, 50)),
                              exclude=[i for i in exclude.split(",") if i])
    return [BarHit(bar=b, distance_m=None if d is None else round(d)) for b, _, d in hits]


@app.get("/api/cities/{city_id}/clusters")
def city_clusters(city_id: str, max_walk_min: float = 5, min_size: int = 4):
    city = store.get_city(city_id)
    if not city:
        raise HTTPException(404, "City not loaded")
    return planner.clusters(_bars(city), max_walk_min, min_size)


# --------------------------------------------------------------------------- planning
class SuggestRequest(BaseModel):
    city_id: str
    prefs: Prefs


def _city_or_404(city_id: str) -> City:
    city = store.get_city(city_id)
    if not city:
        raise HTTPException(404, "City not loaded")
    return city


def _end_points(city: City, prefs: Prefs) -> list[Place] | None:
    """Resolve "end near a subway station" to the city's stations."""
    if prefs.end and prefs.end.kind == "subway":
        stations = transit.stations_for_city(city.id, city.bbox)
        if not stations:
            raise HTTPException(404, "No subway stations found for this city, so the crawl can't end at one.")
        return stations
    return None


@app.post("/api/suggest", response_model=list[Suggestion])
def suggest(req: SuggestRequest):
    city = _city_or_404(req.city_id)
    sugs = planner.suggest_crawls(_bars(city), req.prefs, end_points=_end_points(city, req.prefs))
    # Say where each crawl is, when the city overview is ready (it loads in the background).
    ov = overview_cache.get_or_start(city.id, city.bbox)
    if ov:
        for s in sugs:
            s.where = overview.describe(ov, [(st.bar.lat, st.bar.lon) for st in s.stops if st.bar])
    return sugs


class SwapRequest(BaseModel):
    city_id: str
    stops: list[Stop]
    index: int
    prefs: Prefs


@app.post("/api/swaps", response_model=list[SwapOption])
def swaps(req: SwapRequest):
    """Bars that could replace stop `index`, best match first (see planner.suggest_swaps)."""
    city = _city_or_404(req.city_id)
    if not 0 <= req.index < len(req.stops):
        raise HTTPException(400, "index is not a stop of this crawl")
    return planner.suggest_swaps(req.stops, req.index, _bars(city), req.prefs, end_points=_end_points(city, req.prefs))


@app.get("/api/cities/{city_id}/overview")
def city_overview(city_id: str):
    """Major roads, water and neighbourhoods for the whole city, for the draw-your-area map.
    The first call for a city takes several seconds; then it is cached."""
    city = _city_or_404(city_id)
    if bbox_area_km2(city.bbox.south, city.bbox.west, city.bbox.north, city.bbox.east) > config.MAX_CITY_AREA_KM2:
        raise HTTPException(400, "That city is too big for an overview map")
    try:
        ov = overview_cache.get(city.id, city.bbox)
    except overview.OverviewSourceError as exc:
        log.warning("City overview failed: %s", exc)
        raise HTTPException(502, "Couldn't load the city map right now")
    return {"roads": [r.model_dump() for r in ov.roads], "water": ov.water,
            "places": [{"name": h.name, "lat": h.lat, "lon": h.lon} for h in ov.hoods if h.subtype == "neighborhood"]}


@app.get("/api/cities/{city_id}/stations", response_model=list[Place])
def city_stations(city_id: str):
    city = _city_or_404(city_id)
    return transit.stations_for_city(city.id, city.bbox)


@app.get("/api/cities/{city_id}/geocode")
def city_geocode(city_id: str, q: str):
    """Find an address or place inside a loaded city (for "end near an address")."""
    city = _city_or_404(city_id)
    try:
        return search_address(q, city.bbox)
    except GeocodeError as exc:
        raise HTTPException(502, str(exc))


class RouteRequest(BaseModel):
    points: list[list[float]]  # [[lat, lon], ...]


@app.post("/api/route", response_model=Route)
def route(req: RouteRequest):
    if len(req.points) > 25:
        raise HTTPException(400, "At most 25 stops")
    return router.route([(p[0], p[1]) for p in req.points])


@app.get("/api/map/roads", response_model=list[Road])
def map_roads(south: float, west: float, north: float, east: float):
    """Streets inside a box, for drawing a crawl's own map. Cached per ~1 km tile, so
    the first map of an area takes a few seconds and later ones are instant."""
    if not (-90 <= south < north <= 90 and -180 <= west < east <= 180):
        raise HTTPException(400, "Bad map area")
    if bbox_area_km2(south, west, north, east) > 40:
        raise HTTPException(400, "That area is too big for a crawl map")
    try:
        return road_cache.roads(BBox(south=south, west=west, north=north, east=east))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except roads.RoadSourceError as exc:
        log.warning("Streets for the crawl map failed: %s", exc)
        raise HTTPException(502, "Couldn't load the streets for this map right now")


# --------------------------------------------------------------------------- crawls
@app.post("/api/crawls", response_model=Crawl)
def save_crawl(crawl: Crawl):
    """Always saves a new crawl with a fresh id. An id sent by the client is ignored, so
    nobody can overwrite someone else's crawl by posting its id. Shared crawls change
    through PUT /api/crawls/{id} with the organiser's edit token."""
    return store.save_crawl(crawl.model_copy(update={"id": None, "created_at": None}))


@app.get("/api/crawls/{crawl_id}", response_model=Crawl)
def get_crawl(crawl_id: str, x_edit_token: Optional[str] = Header(None)):
    """A shared crawl is only readable here with its edit token; friends read it through
    the share link instead. Without the token it looks like it doesn't exist."""
    crawl = store.get_crawl(crawl_id)
    if not crawl or not sharing.can_read_crawl(store.path, crawl_id, x_edit_token):
        raise HTTPException(404, "Crawl not found")
    return crawl


# --------------------------------------------------------------------------- sharing
app.include_router(sharing.build_router(lambda: store, lambda: router, lambda: road_cache))
app.include_router(live.build_router(lambda: store))
app.include_router(payments.build_router(lambda: store))


# --------------------------------------------------------------------------- rate limits
@app.middleware("http")
async def rate_limit(request, call_next):
    """Refuse callers who send too many requests (per address, see ratelimit.RULES)."""
    rule, wait = limiter.check(request.method, request.url.path, ratelimit.client_key(request))
    if wait:
        message, secs = ratelimit.retry_message(wait)
        log.debug("Rate limited %s on %s (%s)", ratelimit.client_key(request), request.url.path, rule.name)
        return JSONResponse({"detail": message}, status_code=429, headers={"Retry-After": str(secs)})
    return await call_next(request)


# --------------------------------------------------------------------------- frontend
@app.middleware("http")
async def revalidate_frontend(request, call_next):
    """Browsers must check for a newer page, script or stylesheet on every load (cheap:
    an unchanged file answers 304). Without this they guess a cache lifetime, and after
    an update can show new HTML with an old stylesheet."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(FRONTEND_DIR / "index.html")


app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
