"""The crawl while it happens: start, drinks, rounds, end, and who may do what."""
import pytest

from .conftest import BARS


def stop(bar, arrive, leave):
    return {"bar_id": bar.id, "bar": bar.model_dump(), "arrive_at": arrive, "leave_at": leave}


def make_shared(client, city, title="Friday crawl"):
    crawl = client.post("/api/crawls", json={
        "title": title, "city": city.id, "start_time": "20:00",
        "stops": [stop(BARS[0], "20:00", "20:45"), stop(BARS[1], "20:48", "21:33"), stop(BARS[2], "21:36", "22:21")],
    }).json()
    share = client.post(f"/api/crawls/{crawl['id']}/share", json={}).json()
    return share["slug"], {"X-Edit-Token": share["edit_token"]}


def join(client, slug, name, rsvp="in"):
    r = client.post(f"/api/shared/{slug}/rsvp", json={"name": name, "rsvp": rsvp})
    assert r.status_code == 200, r.text
    return {"X-Guest-Token": r.json()["guest_token"]}


@pytest.fixture
def live(client, city):
    slug, host = make_shared(client, city)
    ana, ben, cat = join(client, slug, "Ana"), join(client, slug, "Ben"), join(client, slug, "Cat", "maybe")
    assert client.post(f"/api/shared/{slug}/live/start", json={"rounds": True}, headers=host).status_code == 200
    return slug, host, ana, ben, cat


def get(client, slug, headers=None):
    return client.get(f"/api/shared/{slug}/live", headers=headers or {}).json()


def test_planned_crawl_is_not_live(client, city):
    slug, host = make_shared(client, city)
    assert get(client, slug) == {"status": "planned", "organiser": False}
    assert client.post(f"/api/shared/{slug}/live/drinks", json={"kind": "beer"},
                       headers=join(client, slug, "Ana")).status_code == 403  # not started: nobody attends yet


def test_only_the_organiser_starts_and_ends(client, city):
    slug, host = make_shared(client, city)
    ana = join(client, slug, "Ana")
    assert client.post(f"/api/shared/{slug}/live/start", json={}, headers=ana).status_code == 403
    assert client.post(f"/api/shared/{slug}/live/start", json={}, headers=host).status_code == 200
    assert client.post(f"/api/shared/{slug}/live/start", json={}, headers=host).status_code == 409
    assert client.post(f"/api/shared/{slug}/live/end", headers=ana).status_code == 403
    assert client.post(f"/api/shared/{slug}/live/end", headers=host).status_code == 200
    assert get(client, slug, ana)["status"] == "ended"
    # After the end it's a read-only recap.
    assert client.post(f"/api/shared/{slug}/live/drinks", json={"kind": "beer"}, headers=ana).status_code == 409


def test_start_locks_attendees_and_deals_rounds(client, live):
    slug, host, ana, ben, cat = live
    view = get(client, slug, host)
    assert view["status"] == "live" and view["organiser"] is True
    assert [p["name"] for p in view["people"]] == ["Ana", "Ben"]
    assert [p["name"] for p in view["others"]] == ["Cat"]
    buyers = [r["buyer"] for r in view["rounds"]]
    assert {r["stop_bar_id"] for r in view["rounds"]} == {"g0-0", "g0-1", "g0-2"}
    assert set(buyers) == {"Ana", "Ben"}
    # Cat said maybe: she sees that it's on, but nothing else.
    assert get(client, slug, cat) == {"status": "live", "organiser": False, "attending": False}
    assert get(client, slug) == {"status": "live", "organiser": False, "attending": False}


def test_drinks_are_logged_to_the_current_stop_and_counted(client, live):
    slug, host, ana, ben, _ = live
    assert client.post(f"/api/shared/{slug}/live/drinks", json={"kind": "beer", "name": "  Guinness "}, headers=ana).status_code == 200
    client.post(f"/api/shared/{slug}/live/stop", json={"index": 1}, headers=host)
    client.post(f"/api/shared/{slug}/live/drinks", json={"kind": "water"}, headers=ana)
    client.post(f"/api/shared/{slug}/live/drinks", json={"kind": "cider", "stop_bar_id": "g0-0"}, headers=ben)
    view = get(client, slug, ana)
    assert view["current_stop"] == 1
    assert [(d["kind"], d["name"], d["stop_bar_id"]) for d in view["me"]["drinks"]] == [
        ("beer", "Guinness", "g0-0"), ("water", None, "g0-1")]
    assert {p["name"]: p["drinks"] for p in view["people"]} == {"Ana": 2, "Ben": 1}
    assert view["totals"] == {"drinks": 3, "by_kind": {"beer": 1, "water": 1, "cider": 1},
                              "by_stop": {"g0-0": 2, "g0-1": 1}}
    bad = client.post(f"/api/shared/{slug}/live/drinks", json={"kind": "beer", "stop_bar_id": "g1-0"}, headers=ana)
    assert bad.status_code == 400
    assert client.post(f"/api/shared/{slug}/live/drinks", json={"kind": "absinthe"}, headers=ana).status_code == 422


def test_hidden_counts_and_own_drinks_only(client, live):
    slug, host, ana, ben, _ = live
    did = client.post(f"/api/shared/{slug}/live/drinks", json={"kind": "shot"}, headers=ana).json()["id"]
    client.patch(f"/api/shared/{slug}/live/me", json={"hide_drinks": True}, headers=ana)
    assert {p["name"]: p["drinks"] for p in get(client, slug, ben)["people"]}["Ana"] is None
    assert {p["name"]: p["drinks"] for p in get(client, slug, host)["people"]}["Ana"] is None
    assert {p["name"]: p["drinks"] for p in get(client, slug, ana)["people"]}["Ana"] == 1
    # Ben can't move or delete Ana's drink, even with its id.
    assert client.patch(f"/api/shared/{slug}/live/drinks/{did}", json={"stop_bar_id": "g0-1"}, headers=ben).status_code == 404
    assert client.delete(f"/api/shared/{slug}/live/drinks/{did}", headers=ben).status_code == 404
    assert client.patch(f"/api/shared/{slug}/live/drinks/{did}", json={"stop_bar_id": "g0-1"}, headers=ana).status_code == 200
    assert client.delete(f"/api/shared/{slug}/live/drinks/{did}", headers=ana).status_code == 200
    assert get(client, slug, ana)["totals"]["drinks"] == 0


def test_rounds_bought_swapped_and_freed(client, live):
    slug, host, ana, ben, cat = live
    rounds = get(client, slug, ana)["rounds"]
    mine = next(r for r in rounds if r["mine"])
    theirs = next(r for r in rounds if not r["mine"])
    assert client.put(f"/api/shared/{slug}/live/rounds/{theirs['id']}/bought", json={"bought": True}, headers=ana).status_code == 403
    assert client.put(f"/api/shared/{slug}/live/rounds/{mine['id']}/bought", json={"bought": True}, headers=ana).status_code == 200
    assert client.post(f"/api/shared/{slug}/live/rounds/{mine['id']}/swap", json={"with_round_id": theirs["id"]}, headers=ana).status_code == 409
    other_mine = [r for r in rounds if r["mine"] and r["id"] != mine["id"]]
    if other_mine:
        r = client.post(f"/api/shared/{slug}/live/rounds/{other_mine[0]['id']}/swap", json={"with_round_id": theirs["id"]}, headers=ana)
        assert r.status_code == 200
    # Ben leaves: his rounds not bought yet are up for grabs; Cat arrives late and takes one.
    ben_id = next(p["id"] for p in get(client, slug, host)["people"] if p["name"] == "Ben")
    client.put(f"/api/shared/{slug}/live/attendees/{ben_id}", json={"attending": False}, headers=host)
    view = get(client, slug, host)
    assert [p["name"] for p in view["people"]] == ["Ana"]
    free = [r for r in view["rounds"] if r["buyer_id"] is None]
    assert free
    client.post(f"/api/shared/{slug}/rsvp", json={"name": "Cat", "rsvp": "in"}, headers=cat)
    view = get(client, slug, cat)
    assert view["attending"] and any(r["mine"] for r in view["rounds"])


def test_rounds_can_be_off(client, city):
    slug, host = make_shared(client, city)
    join(client, slug, "Ana")
    client.post(f"/api/shared/{slug}/live/start", json={"rounds": False}, headers=host)
    view = get(client, slug, host)
    assert view["rounds_on"] is False and view["rounds"] == []
    client.put(f"/api/shared/{slug}/live/rounds-on", json={"rounds": True}, headers=host)
    assert {r["stop_bar_id"] for r in get(client, slug, host)["rounds"]} == {"g0-0", "g0-1", "g0-2"}


def test_nothing_crosses_between_crawls(client, city, live):
    slug, host, ana, ben, _ = live
    other_slug, other_host = make_shared(client, city, "Other")
    eve = join(client, other_slug, "Eve")
    client.post(f"/api/shared/{other_slug}/live/start", json={}, headers=other_host)
    did = client.post(f"/api/shared/{slug}/live/drinks", json={"kind": "beer"}, headers=ana).json()["id"]
    rid = get(client, slug, ana)["rounds"][0]["id"]
    ana_id = get(client, slug, ana)["me"]["id"]

    # Another crawl's guest sees nothing here and can't log or touch anything.
    assert get(client, slug, eve) == {"status": "live", "organiser": False, "attending": False}
    assert client.post(f"/api/shared/{slug}/live/drinks", json={"kind": "beer"}, headers=eve).status_code == 403
    assert client.delete(f"/api/shared/{slug}/live/drinks/{did}", headers=eve).status_code == 403
    # Ids from this crawl used through the other crawl's link find nothing.
    assert client.delete(f"/api/shared/{other_slug}/live/drinks/{did}", headers=eve).status_code == 404
    assert client.put(f"/api/shared/{other_slug}/live/rounds/{rid}/bought", json={}, headers=other_host).status_code == 404
    assert client.post(f"/api/shared/{other_slug}/live/rounds/{rid}/take", headers=eve).status_code == 404
    assert client.put(f"/api/shared/{other_slug}/live/attendees/{ana_id}", json={"attending": False},
                      headers=other_host).status_code == 404
    # The other organiser's token is no good here.
    for path, body in (("start", {}), ("stop", {"index": 1}), ("rounds/reshuffle", None)):
        assert client.post(f"/api/shared/{slug}/live/{path}", json=body, headers=other_host).status_code == 403
    assert client.post(f"/api/shared/{slug}/live/end", headers=other_host).status_code == 403
    assert client.put(f"/api/shared/{slug}/live/attendees/{ana_id}", json={"attending": False},
                      headers=other_host).status_code == 403
    # A guest of this crawl can't use organiser actions either.
    assert client.post(f"/api/shared/{slug}/live/end", headers=ana).status_code == 403
    assert client.get(f"/api/shared/nope/live").status_code == 404


def test_demo_script_makes_a_live_crawl(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "CRAWLR_DATA_DIR": str(tmp_path), "CRAWLR_WALK_ROUTER": "estimate"}
    out = subprocess.run([sys.executable, str(root / "scripts" / "seed_demo_crawl.py"), "--base-url", "https://x.test"],
                         env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "https://x.test/c/" in out.stdout and "?edit=" in out.stdout and out.stdout.count("?guest=") == 5


# ------------------------------------------------------------------ live location
def where(client, slug, headers):
    return {l["name"]: l for l in get(client, slug, headers).get("locations", [])}


def test_location_is_opt_in_and_only_for_people_on_the_crawl(client, live):
    slug, host, ana, ben, cat = live
    assert where(client, slug, ben) == {}
    r = client.put(f"/api/shared/{slug}/live/location", json={"lat": 43.6501234567, "lon": -79.4, "accuracy_m": 12.4}, headers=ana)
    assert r.json() == {"ok": True, "stored": True}
    seen = where(client, slug, ben)["Ana"]
    assert (seen["lat"], seen["lon"], seen["accuracy_m"]) == (43.650123, -79.4, 12)
    assert get(client, slug, ana)["sharing_location"] is True and get(client, slug, ben)["sharing_location"] is False
    assert "Ana" in where(client, slug, host)
    # Not on the crawl: no locations, and can't share one.
    assert "locations" not in get(client, slug, cat) and "locations" not in get(client, slug)
    assert client.put(f"/api/shared/{slug}/live/location", json={"lat": 1, "lon": 1}, headers=cat).status_code == 403
    assert client.put(f"/api/shared/{slug}/live/location", json={"lat": 91, "lon": 1}, headers=ana).status_code == 422


def test_only_the_latest_point_is_kept_and_updates_are_throttled(client, live, store):
    import sqlite3
    slug, host, ana, *_ = live
    client.put(f"/api/shared/{slug}/live/location", json={"lat": 43.65, "lon": -79.4}, headers=ana)
    r = client.put(f"/api/shared/{slug}/live/location", json={"lat": 43.66, "lon": -79.4}, headers=ana)
    assert r.json()["stored"] is False  # too soon after the last one
    con = sqlite3.connect(store.path)
    con.execute("UPDATE live_locations SET updated_at = '2000-01-01T00:00:00+00:00'")
    con.commit()
    # A point older than the backstop is gone on the next read.
    assert where(client, slug, ana) == {}
    client.put(f"/api/shared/{slug}/live/location", json={"lat": 43.67, "lon": -79.4}, headers=ana)
    assert con.execute("SELECT COUNT(*), MAX(lat) FROM live_locations").fetchone() == (1, 43.67)
    con.close()


def test_location_deleted_on_stop_on_leave_and_at_the_end(client, live):
    slug, host, ana, ben, _ = live
    for who in (ana, ben):
        client.put(f"/api/shared/{slug}/live/location", json={"lat": 43.65, "lon": -79.4}, headers=who)
    assert client.delete(f"/api/shared/{slug}/live/location", headers=ana).status_code == 200
    assert set(where(client, slug, host)) == {"Ben"}
    ben_id = next(p["id"] for p in get(client, slug, host)["people"] if p["name"] == "Ben")
    client.put(f"/api/shared/{slug}/live/attendees/{ben_id}", json={"attending": False}, headers=host)
    assert where(client, slug, host) == {}
    client.put(f"/api/shared/{slug}/live/attendees/{ben_id}", json={"attending": True}, headers=host)
    client.put(f"/api/shared/{slug}/live/location", json={"lat": 43.65, "lon": -79.4}, headers=ana)
    client.post(f"/api/shared/{slug}/live/end", headers=host)
    assert where(client, slug, host) == {}
    assert client.put(f"/api/shared/{slug}/live/location", json={"lat": 43.65, "lon": -79.4}, headers=ana).status_code == 409


def test_locations_do_not_leak_between_crawls(client, city, live):
    slug, host, ana, *_ = live
    other_slug, other_host = make_shared(client, city, "Other")
    eve = join(client, other_slug, "Eve")
    client.post(f"/api/shared/{other_slug}/live/start", json={}, headers=other_host)
    client.put(f"/api/shared/{slug}/live/location", json={"lat": 43.65, "lon": -79.4}, headers=ana)
    assert "locations" not in get(client, slug, eve)
    assert where(client, other_slug, other_host) == {}
    assert client.put(f"/api/shared/{slug}/live/location", json={"lat": 1, "lon": 1}, headers=eve).status_code == 403
    assert client.delete(f"/api/shared/{slug}/live/location", headers=eve).status_code == 403
    assert "Ana" in where(client, slug, host)
