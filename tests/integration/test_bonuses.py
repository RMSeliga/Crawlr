"""The organiser's bonuses menu: custom trackers that stay hidden until revealed."""
import pytest

from .test_live import get, join, make_shared


def bonuses(client, slug, headers):
    return {b["title"]: b for b in get(client, slug, headers).get("bonuses", [])}


def add(client, slug, host, **body):
    r = client.post(f"/api/shared/{slug}/live/bonuses", json=body, headers=host)
    assert r.status_code == 200, r.text
    return r.json()["id"]


@pytest.fixture
def setup(client, city):
    slug, host = make_shared(client, city)
    ana, ben = join(client, slug, "Ana"), join(client, slug, "Ben")
    ids = {
        "toast": add(client, slug, host, title="Make a toast", kind="counter", points=1),
        "selfie": add(client, slug, host, title="Selfie with the bartender", points=5, reveal="manual"),
        "darts": add(client, slug, host, title="Win a game of darts", points=3, stop_bar_id="g0-2", reveal="stop"),
    }
    return slug, host, ana, ben, ids


def test_organiser_sets_bonuses_up_before_the_start_and_guests_see_none(client, setup):
    slug, host, ana, *_ = setup
    assert set(bonuses(client, slug, host)) == {"Make a toast", "Selfie with the bartender", "Win a game of darts"}
    assert "bonuses" not in get(client, slug, ana) and "bonuses" not in get(client, slug)
    assert client.post(f"/api/shared/{slug}/live/bonuses", json={"title": "x"}, headers=ana).status_code == 403
    assert client.post(f"/api/shared/{slug}/live/bonuses", json={"title": "x", "reveal": "stop"}, headers=host).status_code == 400
    assert client.post(f"/api/shared/{slug}/live/bonuses", json={"title": "x", "stop_bar_id": "g1-0"}, headers=host).status_code == 400


def test_reveal_rules(client, setup):
    slug, host, ana, ben, ids = setup
    client.post(f"/api/shared/{slug}/live/start", json={}, headers=host)
    assert set(bonuses(client, slug, ana)) == {"Make a toast"}
    # Guests can't tick a bonus that is still hidden, and can't tell it exists.
    assert client.post(f"/api/shared/{slug}/live/bonuses/{ids['selfie']}/entries", headers=ana).status_code == 404
    client.post(f"/api/shared/{slug}/live/stop", json={"index": 2}, headers=host)
    assert set(bonuses(client, slug, ana)) == {"Make a toast", "Win a game of darts"}
    client.patch(f"/api/shared/{slug}/live/bonuses/{ids['selfie']}", json={"revealed": True}, headers=host)
    assert len(bonuses(client, slug, ana)) == 3
    assert client.patch(f"/api/shared/{slug}/live/bonuses/{ids['selfie']}", json={"revealed": False}, headers=ana).status_code == 403


def test_entries_points_and_undo(client, setup):
    slug, host, ana, ben, ids = setup
    client.post(f"/api/shared/{slug}/live/start", json={}, headers=host)
    client.patch(f"/api/shared/{slug}/live/bonuses/{ids['selfie']}", json={"revealed": True}, headers=host)
    for _ in range(3):
        client.post(f"/api/shared/{slug}/live/bonuses/{ids['toast']}/entries", headers=ana)
    assert client.post(f"/api/shared/{slug}/live/bonuses/{ids['selfie']}/entries", headers=ben).status_code == 200
    assert client.post(f"/api/shared/{slug}/live/bonuses/{ids['selfie']}/entries", headers=ben).status_code == 409
    view = get(client, slug, ana)
    assert view["bonus_board"] == [{"name": "Ben", "points": 5}, {"name": "Ana", "points": 3}]
    assert bonuses(client, slug, ana)["Make a toast"]["mine"] == 3
    # Undo: a guest only their own; the organiser anyone's.
    assert client.delete(f"/api/shared/{slug}/live/bonuses/{ids['toast']}/entries/last", headers=ana).status_code == 200
    assert client.delete(f"/api/shared/{slug}/live/bonuses/{ids['selfie']}/entries/last", headers=ana).status_code == 404
    ben_id = next(p["id"] for p in view["people"] if p["name"] == "Ben")
    assert client.delete(f"/api/shared/{slug}/live/bonuses/{ids['selfie']}/entries/last?participant_id={ben_id}",
                         headers=ana).status_code == 404  # a guest can't pick someone else
    assert client.delete(f"/api/shared/{slug}/live/bonuses/{ids['selfie']}/entries/last?participant_id={ben_id}",
                         headers=host).status_code == 200
    assert get(client, slug, ana)["bonus_board"] == [{"name": "Ana", "points": 2}]
    # Points can change afterwards and the board follows.
    client.patch(f"/api/shared/{slug}/live/bonuses/{ids['toast']}", json={"points": 10}, headers=host)
    assert get(client, slug, ana)["bonus_board"] == [{"name": "Ana", "points": 20}]


def test_bonuses_do_not_cross_crawls(client, city, setup):
    slug, host, ana, ben, ids = setup
    client.post(f"/api/shared/{slug}/live/start", json={}, headers=host)
    other_slug, other_host = make_shared(client, city, "Other")
    eve = join(client, other_slug, "Eve")
    client.post(f"/api/shared/{other_slug}/live/start", json={}, headers=other_host)
    assert get(client, other_slug, other_host)["bonuses"] == []
    for method, path in (("patch", f"bonuses/{ids['toast']}"), ("delete", f"bonuses/{ids['toast']}")):
        kw = {"json": {"revealed": True}} if method == "patch" else {}
        assert getattr(client, method)(f"/api/shared/{other_slug}/live/{path}", headers=other_host, **kw).status_code == 404
        assert getattr(client, method)(f"/api/shared/{slug}/live/{path}", headers=other_host, **kw).status_code == 403
    assert client.post(f"/api/shared/{other_slug}/live/bonuses/{ids['toast']}/entries", headers=eve).status_code == 404
    assert client.post(f"/api/shared/{slug}/live/bonuses/{ids['toast']}/entries", headers=eve).status_code == 403


def test_no_changes_after_the_end(client, setup):
    slug, host, ana, ben, ids = setup
    client.post(f"/api/shared/{slug}/live/start", json={}, headers=host)
    client.post(f"/api/shared/{slug}/live/bonuses/{ids['toast']}/entries", headers=ana)
    client.post(f"/api/shared/{slug}/live/end", headers=host)
    assert client.post(f"/api/shared/{slug}/live/bonuses/{ids['toast']}/entries", headers=ana).status_code == 409
    assert client.post(f"/api/shared/{slug}/live/bonuses", json={"title": "late"}, headers=host).status_code == 409
    assert get(client, slug, ana)["bonus_board"] == [{"name": "Ana", "points": 1}]  # still in the recap
