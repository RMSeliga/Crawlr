from crawlr import app as app_module
from crawlr.providers import BarProviderError

from .conftest import BARS, CITY


# ------------------------------------------------------------------ frontend
def test_index_and_static_files_are_served(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "<html" in page.text.lower()
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/styles.css").status_code == 200


# ------------------------------------------------------------------ cities and bars
def test_loaded_city_is_listed(client, city):
    cities = client.get("/api/cities").json()
    assert [c["id"] for c in cities] == [CITY.id]
    assert cities[0]["bar_count"] == len(BARS)


def test_bars_can_be_filtered_by_kind_and_text(client, city):
    url = f"/api/cities/{CITY.id}/bars"
    assert len(client.get(url).json()) == len(BARS)
    pubs = client.get(url, params={"kind": "pub,wine_bar"}).json()
    assert {b["kind"] for b in pubs} == {"pub", "wine_bar"} and len(pubs) == 4
    queen = client.get(url, params={"q": "queen"}).json()
    assert {b["id"] for b in queen} == {f"g1-{i}" for i in range(5)}


def test_unknown_city_is_404(client):
    assert client.get("/api/cities/nowhere/bars").status_code == 404
    assert client.get("/api/cities/nowhere/clusters").status_code == 404
    r = client.post("/api/suggest", json={"city_id": "nowhere", "prefs": {}})
    assert r.status_code == 404


def test_clusters_find_both_groups(client, city):
    groups = client.get(f"/api/cities/{CITY.id}/clusters", params={"max_walk_min": 5, "min_size": 3}).json()
    assert sorted(g["size"] for g in groups) == [5, 5]


# ------------------------------------------------------------------ planning
def test_suggest_respects_walk_limit_and_stop_count(client, city):
    r = client.post("/api/suggest", json={"city_id": CITY.id, "prefs": {"stops": 4, "max_walk_min": 5}})
    assert r.status_code == 200
    suggestions = r.json()
    assert suggestions
    for s in suggestions:
        assert len(s["stops"]) == 4
        walks = [st["walk_min_from_prev"] for st in s["stops"][1:]]
        assert all(w is not None and w <= 5 for w in walks)


def test_suggest_rejects_bad_prefs(client, city):
    r = client.post("/api/suggest", json={"city_id": CITY.id, "prefs": {"stops": 1}})
    assert r.status_code == 422


def test_route_gives_one_leg_per_hop(client):
    pts = [[b.lat, b.lon] for b in BARS[:3]]
    route = client.post("/api/route", json={"points": pts}).json()
    assert len(route["legs"]) == 2
    assert all(leg["walk_min"] > 0 for leg in route["legs"])


def test_route_caps_stop_count(client):
    r = client.post("/api/route", json={"points": [[43.65, -79.4]] * 26})
    assert r.status_code == 400


# ------------------------------------------------------------------ saved crawls
def test_crawl_round_trip(client, city):
    stops = [{"bar_id": b.id, "bar": b.model_dump(), "arrive_at": t} for b, t in zip(BARS[:3], ["20:00", "20:50", "21:40"])]
    saved = client.post("/api/crawls", json={"title": "Friday", "city": CITY.id, "stops": stops}).json()
    assert saved["id"] and saved["created_at"]
    fetched = client.get(f"/api/crawls/{saved['id']}").json()
    assert fetched["title"] == "Friday"
    assert [s["bar_id"] for s in fetched["stops"]] == ["g0-0", "g0-1", "g0-2"]


def test_saving_always_creates_a_new_crawl(client, city):
    first = client.post("/api/crawls", json={"title": "Friday", "city": CITY.id}).json()
    again = client.post("/api/crawls", json={"id": first["id"], "title": "Other", "city": CITY.id}).json()
    assert again["id"] != first["id"]
    assert client.get(f"/api/crawls/{first['id']}").json()["title"] == "Friday"


def test_missing_crawl_is_404(client):
    assert client.get("/api/crawls/does-not-exist").status_code == 404


# ------------------------------------------------------------------ loading a city (outside services faked)
class FakeProvider:
    name = "fake"

    def __init__(self, bars=None, error=None):
        self.bars, self.error, self.calls = bars or [], error, 0

    def fetch_bars(self, bbox):
        self.calls += 1
        if self.error:
            raise BarProviderError(self.error)
        return self.bars


def fake_geocoder(monkeypatch, bbox=CITY.bbox):
    match = {"id": CITY.id, "name": CITY.name, "display_name": CITY.display_name, "bbox": bbox,
             "center_lat": CITY.center_lat, "center_lon": CITY.center_lon}
    monkeypatch.setattr(app_module, "search_cities", lambda q, limit=5: [match] if q != "nowhere" else [])


def test_load_city_fetches_once_then_uses_cache(client, monkeypatch):
    provider = FakeProvider(bars=BARS)
    fake_geocoder(monkeypatch)
    monkeypatch.setattr(app_module, "get_provider", lambda name: provider)

    first = client.post("/api/cities/load", json={"query": "Testville"})
    assert first.status_code == 200, first.text
    assert first.json()["bar_count"] == len(BARS) and first.json()["provider"] == "fake"
    assert client.post("/api/cities/load", json={"query": "Testville"}).status_code == 200
    assert provider.calls == 1
    client.post("/api/cities/load", json={"query": "Testville", "refresh": True})
    assert provider.calls == 2
    assert len(client.get(f"/api/cities/{CITY.id}/bars").json()) == len(BARS)


def test_load_city_unknown_place_is_404(client, monkeypatch):
    fake_geocoder(monkeypatch)
    assert client.post("/api/cities/load", json={"query": "nowhere"}).status_code == 404


def test_load_city_refuses_huge_areas(client, monkeypatch):
    from crawlr.models import BBox
    fake_geocoder(monkeypatch, bbox=BBox(south=40, west=-90, north=50, east=-70))
    r = client.post("/api/cities/load", json={"query": "Ontario"})
    assert r.status_code == 400 and "too big" in r.json()["detail"]


def test_provider_failure_is_502_but_keeps_old_copy(client, monkeypatch):
    fake_geocoder(monkeypatch)
    monkeypatch.setattr(app_module, "get_provider", lambda name: FakeProvider(error="source down"))
    assert client.post("/api/cities/load", json={"query": "Testville"}).status_code == 502

    monkeypatch.setattr(app_module, "get_provider", lambda name: FakeProvider(bars=BARS))
    client.post("/api/cities/load", json={"query": "Testville"})
    monkeypatch.setattr(app_module, "get_provider", lambda name: FakeProvider(error="source down"))
    r = client.post("/api/cities/load", json={"query": "Testville", "refresh": True})
    assert r.status_code == 200 and r.json()["bar_count"] == len(BARS)


# ------------------------------------------------------------------ bar search (build your own)
def test_bar_search_ranks_by_name_then_distance(client, city):
    url = f"/api/cities/{CITY.id}/bars/search"
    hits = client.get(url, params={"q": "bar 1-2"}).json()
    assert hits[0]["bar"]["id"] == "g1-2" and hits[0]["distance_m"] is None
    # Every bar is "Bar g-i": nearest first from a point in the second group.
    near = client.get(url, params={"q": "bar", "lat": 43.680, "lon": -79.360, "limit": 3}).json()
    assert [h["bar"]["id"] for h in near] == ["g1-0", "g1-1", "g1-2"]
    assert near[0]["distance_m"] == 0
    skipped = client.get(url, params={"q": "bar", "lat": 43.680, "lon": -79.360, "limit": 1, "exclude": "g1-0,g1-1"}).json()
    assert [h["bar"]["id"] for h in skipped] == ["g1-2"]
    assert client.get(url, params={"q": "nothing like it"}).json() == []


def test_bar_search_unknown_city_is_404(client):
    assert client.get("/api/cities/nowhere/bars/search", params={"q": "x"}).status_code == 404
