"""Crawl dates and calendar files, the street map on link previews, and rate limits."""
import pytest

from crawlr import app as app_module
from crawlr import sharing
from crawlr.models import Road

from .conftest import BARS


def stop(bar, arrive, leave):
    return {"bar_id": bar.id, "bar": bar.model_dump(), "arrive_at": arrive, "leave_at": leave}


@pytest.fixture
def shared(client, city):
    crawl = client.post("/api/crawls", json={
        "title": "Friday crawl", "city": city.id, "start_time": "22:30", "date": "2026-12-19",
        "stops": [stop(BARS[0], "22:30", "23:30"), stop(BARS[1], "23:33", "00:30")],
    }).json()
    share = client.post(f"/api/crawls/{crawl['id']}/share", json={}).json()
    return crawl, share


# ---- date + calendar ----------------------------------------------------------
def test_date_is_saved_and_shown(client, shared):
    crawl, share = shared
    assert crawl["date"] == "2026-12-19"
    assert client.get(f"/api/shared/{share['slug']}").json()["crawl"]["date"] == "2026-12-19"
    page = client.get(f"/c/{share['slug']}").text
    assert "Sat 19 Dec, starts 22:30" in page  # in the link preview's description


def test_bad_date_is_refused(client, city):
    r = client.post("/api/crawls", json={"title": "x", "city": city.id, "date": "next friday", "stops": []})
    assert r.status_code == 422


def test_calendar_file(client, shared):
    crawl, share = shared
    r = client.get(f"/c/{share['slug']}/crawl.ics")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/calendar")
    assert 'filename="friday-crawl.ics"' in r.headers["content-disposition"]
    text = r.text.replace("\r\n ", "")
    assert "DTSTART:20261219T223000\r\n" in text
    assert "DTEND:20261220T003000\r\n" in text  # past midnight: the next day
    assert f"UID:{crawl['id']}@crawlr\r\n" in text
    assert f"/c/{share['slug']}" in text
    assert "SUMMARY:Friday crawl" in text


def test_calendar_needs_a_date(client, city):
    crawl = client.post("/api/crawls", json={"title": "Undated", "city": city.id,
                                             "stops": [stop(BARS[0], "20:00", "21:00")]}).json()
    share = client.post(f"/api/crawls/{crawl['id']}/share", json={}).json()
    r = client.get(f"/c/{share['slug']}/crawl.ics")
    assert r.status_code == 409 and "no date" in r.json()["detail"]
    assert client.get("/c/nope/crawl.ics").status_code == 404


def test_organiser_can_set_the_date_later(client, shared):
    crawl, share = shared
    headers = {"X-Edit-Token": share["edit_token"]}
    r = client.put(f"/api/crawls/{crawl['id']}", json={**crawl, "date": "2027-01-08"}, headers=headers)
    assert r.status_code == 200 and r.json()["date"] == "2027-01-08"
    assert "DTSTART:20270108T223000" in client.get(f"/c/{share['slug']}/crawl.ics").text


# ---- preview map ------------------------------------------------------------------
class FakeRoads:
    def __init__(self):
        self.boxes = []

    def roads(self, bbox):
        self.boxes.append(bbox)
        mid = (bbox.south + bbox.north) / 2
        return [Road(id="r1", name="King St", cls="primary", coords=[[mid, bbox.west], [mid, bbox.east]])]


def test_preview_draws_streets_around_the_route(client, shared, monkeypatch):
    _, share = shared
    fake = FakeRoads()
    monkeypatch.setattr(app_module, "road_cache", fake)
    drawn = {}
    real = sharing.render_preview

    def spy(crawl, roads=None, route=None):
        drawn.update(roads=roads, route=route)
        return real(crawl, roads=roads, route=route)

    monkeypatch.setattr(sharing, "render_preview", spy)
    r = client.get(f"/c/{share['slug']}/preview.png")
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
    box = fake.boxes[0]
    for b in BARS[:2]:  # the map shows both stops
        assert box.south < b.lat < box.north and box.west < b.lon < box.east
    assert [x.id for x in drawn["roads"]] == ["r1"] and len(drawn["route"]) >= 2

    from io import BytesIO

    from PIL import Image

    assert Image.open(BytesIO(r.content)).size == (1200, 630)


def test_preview_without_streets_still_works(client, shared, monkeypatch):
    _, share = shared

    class Broken:
        def roads(self, bbox):
            from crawlr.roads import RoadSourceError

            raise RoadSourceError("down")

    monkeypatch.setattr(app_module, "road_cache", Broken())
    r = client.get(f"/c/{share['slug']}/preview.png")
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"


# ---- rate limits ------------------------------------------------------------------
def test_too_many_requests_get_429_with_retry_after(client, shared):
    _, share = shared
    url = f"/c/{share['slug']}/crawl.ics"
    limit = app_module.limiter.rule_for("GET", url).limit
    codes = [client.get(url).status_code for _ in range(limit)]
    assert set(codes) == {200}
    r = client.get(url)
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) >= 1 and "Try again" in r.json()["detail"]
    # Other kinds of request have their own allowance, and static files are never limited.
    assert client.get(f"/api/shared/{share['slug']}").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_limits_are_per_visitor_behind_the_tunnel(client, shared):
    _, share = shared
    url = f"/c/{share['slug']}/crawl.ics"
    limit = app_module.limiter.rule_for("GET", url).limit
    a, b = {"cf-connecting-ip": "198.51.100.1"}, {"cf-connecting-ip": "198.51.100.2"}
    for _ in range(limit):
        client.get(url, headers=a)
    assert client.get(url, headers=a).status_code == 429
    assert client.get(url, headers=b).status_code == 200


def test_new_crawls_are_capped(client, city):
    limit = app_module.limiter.rule_for("POST", "/api/crawls").limit
    body = {"title": "x", "city": city.id, "stops": []}
    assert all(client.post("/api/crawls", json=body).status_code == 200 for _ in range(limit))
    assert client.post("/api/crawls", json=body).status_code == 429
