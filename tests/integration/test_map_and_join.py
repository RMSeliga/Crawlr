"""The crawl map's endpoints (route directions, streets) and joining a crawl with a code."""
import sqlite3

from crawlr import app as app_module
from crawlr import sharing
from crawlr.models import Road
from crawlr.roads import RoadCache


def share(client, city):
    crawl = client.post("/api/crawls", json={"title": "T", "start_time": "20:00", "stops": []}).json()
    return client.post(f"/api/crawls/{crawl['id']}/share", json={}).json()


def test_route_has_walking_directions(client):
    r = client.post("/api/route", json={"points": [[43.650, -79.400], [43.652, -79.400], [43.652, -79.396]]})
    assert r.status_code == 200
    legs = r.json()["legs"]
    assert len(legs) == 2
    assert legs[0]["steps"][0]["text"].startswith("Head north")
    assert legs[1]["steps"][-1]["maneuver"] == "arrive"


class FakeRoads:
    name = "fake"

    def fetch_roads(self, bbox):
        return [Road(id="r1", name="King Street", cls="secondary", coords=[[43.6505, -79.402], [43.6505, -79.398]])]


def test_streets_for_the_map(client, tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "road_cache", RoadCache(tmp_path / "r", FakeRoads()))
    r = client.get("/api/map/roads", params={"south": 43.649, "west": -79.403, "north": 43.652, "east": -79.397})
    assert r.status_code == 200
    assert r.json()[0]["name"] == "King Street"


def test_streets_refuse_bad_or_huge_areas(client):
    assert client.get("/api/map/roads", params={"south": 44, "west": -79.4, "north": 43, "east": -79.3}).status_code == 400
    assert client.get("/api/map/roads", params={"south": 43, "west": -80, "north": 44, "east": -79}).status_code == 400


def test_share_gets_a_join_code_that_finds_the_link(client, city):
    info = share(client, city)
    code = info["join_code"]
    assert len(code) == 9 and code[4] == "-"
    found = client.get(f"/api/join/{code}").json()
    assert found["slug"] == info["slug"] and found["path"] == f"/c/{info['slug']}"
    # Typed loosely: lower case, a space instead of the dash.
    assert client.get(f"/api/join/{code.lower().replace('-', ' ')}").json()["slug"] == info["slug"]
    assert client.get(f"/api/shared/{info['slug']}").json()["join_code"] == code


def test_wrong_codes_are_rate_limited(client, city):
    info = share(client, city)
    for _ in range(sharing.JOIN_LIMITER.per_client):
        assert client.get("/api/join/ZZZZ-ZZZZ").status_code == 404
    assert client.get("/api/join/ZZZZ-ZZZZ").status_code == 429
    assert client.get(f"/api/join/{info['join_code']}").status_code == 429  # even a right one, for a while
    sharing.JOIN_LIMITER.reset()
    assert client.get(f"/api/join/{info['join_code']}").status_code == 200


def test_new_link_means_new_code(client, city):
    info = share(client, city)
    headers = {"X-Edit-Token": info["edit_token"]}
    new = client.patch(f"/api/crawls/{info['crawl_id']}/share", json={"rotate_link": True}, headers=headers).json()
    assert new["join_code"] != info["join_code"]
    assert client.get(f"/api/join/{info['join_code']}").status_code == 404
    assert client.get(f"/api/join/{new['join_code']}").json()["slug"] == new["slug"]


def test_links_made_before_join_codes_get_one(tmp_path):
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute("""CREATE TABLE shares (crawl_id TEXT PRIMARY KEY, slug TEXT NOT NULL UNIQUE,
        edit_token_hash TEXT NOT NULL, voting_mode TEXT NOT NULL DEFAULT 'suggestion',
        allow_suggestions INTEGER NOT NULL DEFAULT 1, show_attendees INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    con.execute("INSERT INTO shares (crawl_id, slug, edit_token_hash, created_at, updated_at) VALUES ('c1', 's1', 'h', 'x', 'x')")
    con.commit()
    con.close()
    with sharing.ShareStore(db).conn() as c:
        code = c.execute("SELECT join_code FROM shares").fetchone()["join_code"]
    assert sharing.normalize_join_code(code) == code


def test_frontend_files_are_revalidated(client):
    # Otherwise a browser can keep an old stylesheet after an update.
    for path in ("/", "/static/styles.css", "/static/app.js"):
        assert client.get(path).headers["cache-control"] == "no-cache"


def test_shared_page_uses_the_crawl_map_not_leaflet(client, city):
    """Friends' page (/c/<slug>) draws the same SVG crawl map as the organiser's page."""
    info = share(client, city)
    page = client.get(f"/c/{info['slug']}").text
    assert "/static/crawlmap.js" in page and "/static/directions.js" in page
    assert "leaflet" not in page.lower()
    assert 'id="locate-btn"' in page and 'id="live-directions"' in page
