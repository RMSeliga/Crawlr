"""Nobody reaches a crawl they weren't invited to by guessing or editing ids in a URL.

Each crawl is reached through its own random share link; the organiser's edit token and
each friend's guest token only work for the crawl they were issued for.
"""
import pytest

from .conftest import BARS


def stop(bar):
    return {"bar_id": bar.id, "bar": bar.model_dump(), "arrive_at": "20:00", "leave_at": "20:45"}


def make_shared(client, city, title):
    crawl = client.post("/api/crawls", json={"title": title, "city": city.id, "stops": [stop(BARS[0]), stop(BARS[1])]}).json()
    share = client.post(f"/api/crawls/{crawl['id']}/share", json={}).json()
    return crawl, share


def join(client, slug, name):
    r = client.post(f"/api/shared/{slug}/rsvp", json={"name": name, "rsvp": "in"})
    return {"X-Guest-Token": r.json()["guest_token"]}


@pytest.fixture
def two(client, city):
    return make_shared(client, city, "Mine"), make_shared(client, city, "Theirs")


def test_share_links_are_long_and_random(two):
    (_, a), (_, b) = two
    assert len(a["slug"]) >= 21 and a["slug"] != b["slug"]  # 128 random bits


def test_guessed_or_edited_links_find_nothing(client, two):
    (_, a), _ = two
    for slug in (a["slug"][:-1], a["slug"] + "x", a["slug"].upper(), "1", "%2e%2e"):
        assert client.get(f"/api/shared/{slug}").status_code == 404


def test_friends_do_not_learn_the_crawl_id(client, two):
    (crawl, share), _ = two
    view = client.get(f"/api/shared/{share['slug']}").json()
    assert view["crawl"]["id"] is None
    owner = client.get(f"/api/shared/{share['slug']}", headers={"X-Edit-Token": share["edit_token"]}).json()
    assert owner["crawl"]["id"] == crawl["id"]


def test_shared_crawl_by_id_needs_its_own_edit_token(client, two):
    (crawl, share), (other, other_share) = two
    assert client.get(f"/api/crawls/{crawl['id']}").status_code == 404
    assert client.get(f"/api/crawls/{crawl['id']}", headers={"X-Edit-Token": other_share["edit_token"]}).status_code == 404
    assert client.get(f"/api/crawls/{crawl['id']}", headers={"X-Edit-Token": share["edit_token"]}).json()["title"] == "Mine"


def test_posting_someone_elses_id_makes_a_copy_not_an_overwrite(client, two):
    (crawl, share), _ = two
    copy = client.post("/api/crawls", json={**crawl, "title": "Hijacked"}).json()
    assert copy["id"] != crawl["id"]
    assert client.get(f"/api/shared/{share['slug']}").json()["crawl"]["title"] == "Mine"


def test_one_crawls_tokens_do_nothing_on_another(client, two):
    (crawl, share), (other, other_share) = two
    theirs = {"X-Edit-Token": other_share["edit_token"]}
    assert client.put(f"/api/crawls/{crawl['id']}", json={**crawl, "title": "x"}, headers=theirs).status_code == 403
    assert client.patch(f"/api/crawls/{crawl['id']}/share", json={"rotate_link": True}, headers=theirs).status_code == 403
    assert client.post(f"/api/crawls/{crawl['id']}/share", json={}, headers=theirs).status_code == 403

    # A guest of the other crawl isn't a guest here, and can't vote or suggest.
    guest_elsewhere = join(client, other_share["slug"], "Eve")
    view = client.get(f"/api/shared/{share['slug']}", headers=guest_elsewhere).json()
    assert view["me"] is None
    vote = {"target_type": "stop", "target_id": BARS[0].id, "value": 1}
    assert client.put(f"/api/shared/{share['slug']}/votes", json=vote, headers=guest_elsewhere).status_code == 401
    assert client.post(f"/api/shared/{share['slug']}/suggestions", json={"bar_id": BARS[3].id},
                       headers=guest_elsewhere).status_code == 401


def test_organiser_cannot_act_on_another_crawls_suggestion(client, two):
    (crawl, share), (other, other_share) = two
    guest = join(client, other_share["slug"], "Sam")
    sid = client.post(f"/api/shared/{other_share['slug']}/suggestions", json={"bar_id": BARS[3].id}, headers=guest).json()["id"]
    mine = {"X-Edit-Token": share["edit_token"]}
    assert client.post(f"/api/crawls/{crawl['id']}/suggestions/{sid}/accept", headers=mine).status_code == 404
