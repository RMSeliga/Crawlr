"""Integration tests drive the real FastAPI app through its HTTP API.

Each test gets a fresh SQLite database in a temp folder and offline walking
estimates, and the outside services (geocoder, bar provider) are faked, so the
suite never touches the network or the real database in ~/.crawlr.
"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

# Set before any crawlr module reads its config, so importing the app never
# opens the developer's real database.
os.environ.setdefault("CRAWLR_DATA_DIR", tempfile.mkdtemp(prefix="crawlr-it-"))
os.environ.setdefault("CRAWLR_WALK_ROUTER", "estimate")
os.environ.setdefault("CRAWLR_ROAD_SOURCE", "none")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from crawlr import app as app_module  # noqa: E402
from crawlr.models import Bar, BBox, City  # noqa: E402
from crawlr.roads import NoRoads, RoadCache  # noqa: E402
from crawlr.overview import NoOverview, OverviewCache  # noqa: E402
from crawlr.routing import EstimateRouter  # noqa: E402
from crawlr.store import Store  # noqa: E402

CITY = City(id="test-city", name="Testville", display_name="Testville, Testland",
            bbox=BBox(south=43.60, west=-79.50, north=43.70, east=-79.30),
            center_lat=43.65, center_lon=-79.40)

# Two tight groups of bars about 3 km apart (0.001 deg lat is about 111 m).
KINDS = ["pub", "cocktail_bar", "wine_bar", "sports_bar", "bar"]
BARS = [
    Bar(id=f"g{g}-{i}", name=f"Bar {g}-{i}", lat=lat0 + i * 0.002, lon=lon0, kind=KINDS[i],
        address=f"{i + 1} {street} St")
    for g, (lat0, lon0, street) in enumerate(((43.650, -79.400, "King"), (43.680, -79.360, "Queen")))
    for i in range(5)
]


@pytest.fixture
def store(tmp_path, monkeypatch):
    s = Store(tmp_path / "crawlr.db")
    monkeypatch.setattr(app_module, "store", s)
    monkeypatch.setattr(app_module, "router", EstimateRouter())
    monkeypatch.setattr(app_module, "_bars_cache", {})
    monkeypatch.setattr(app_module, "road_cache", RoadCache(tmp_path / "roads", NoRoads()))
    monkeypatch.setattr(app_module, "overview_cache", OverviewCache(tmp_path / "overview", NoOverview()))
    app_module.sharing.JOIN_LIMITER.reset()  # forget wrong join codes from earlier tests
    app_module.limiter.reset()  # and every rate limit bucket
    return s


@pytest.fixture
def client(store):
    with TestClient(app_module.app) as c:
        yield c


@pytest.fixture
def city(store):
    """A city with bars already loaded, as if a user had loaded it earlier."""
    return store.save_city_with_bars(CITY, BARS)
