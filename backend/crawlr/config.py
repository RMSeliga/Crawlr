"""Runtime settings. Everything can be overridden with environment variables."""
from __future__ import annotations

import os
from pathlib import Path

# Runtime data (SQLite DB, caches) lives outside OneDrive so syncing never fights
# with a database file that is being written.
DATA_DIR = Path(os.environ.get("CRAWLR_DATA_DIR", Path.home() / ".crawlr" / "data"))
DB_PATH = DATA_DIR / "crawlr.db"

# Which bar provider to use when loading a city: "overture" or "overpass".
BAR_PROVIDER = os.environ.get("CRAWLR_BAR_PROVIDER", "overture")

# Which walking router to use: "osrm" (free, no key) or "estimate" (offline).
WALK_ROUTER = os.environ.get("CRAWLR_WALK_ROUTER", "osrm")
OSRM_FOOT_URL = os.environ.get(
    "CRAWLR_OSRM_FOOT_URL", "https://routing.openstreetmap.de/routed-foot/route/v1/foot"
)

# Streets drawn on the crawl map: "overture" (open data, cached per ~1 km tile) or
# "none" (route only).
ROAD_SOURCE = os.environ.get("CRAWLR_ROAD_SOURCE", "overture")
ROADS_DIR = DATA_DIR / "roads"
OVERVIEW_DIR = DATA_DIR / "overview"

# Bars of a city are re-pulled when the cached copy is older than this.
CITY_REFRESH_DAYS = int(os.environ.get("CRAWLR_CITY_REFRESH_DAYS", "7"))

# Refuse to load areas bigger than this (a country or province by mistake).
MAX_CITY_AREA_KM2 = float(os.environ.get("CRAWLR_MAX_CITY_AREA_KM2", "3000"))

# Public address of this app, used in shared links and link previews, e.g.
# "https://crawlr.example.com". Empty = use the address the request came in on.
PUBLIC_BASE_URL = os.environ.get("CRAWLR_PUBLIC_BASE_URL", "").rstrip("/")

# Identifies us to the free OSM-based services, as their usage policies ask.
USER_AGENT = os.environ.get("CRAWLR_USER_AGENT", "Crawlr/0.1 (personal bar crawl planner, development)")

# Walking estimate used for planning (straight line x detour factor, at walking speed).
WALK_SPEED_M_PER_MIN = 80.0  # about 4.8 km/h
WALK_DETOUR_FACTOR = 1.3

# Per-address rate limits on the API and share pages (see ratelimit.py). "off" turns
# them off, e.g. for load testing on this computer.
RATE_LIMITS = os.environ.get("CRAWLR_RATE_LIMITS", "on").lower() not in ("off", "0", "false", "no")

# Behind a host whose edge proxy sets X-Real-IP to the visitor's address (Railway
# overwrites it on every request), set this to 1 so rate limits count visitors, not the
# proxy. Leave it off anywhere else: a visitor could send the header themselves.
TRUST_X_REAL_IP = os.environ.get("CRAWLR_TRUST_X_REAL_IP", "").lower() in ("1", "on", "true", "yes")
