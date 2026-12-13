"""Sharing a crawl with friends: links, previews, RSVPs, suggestions and both voting styles."""
import pytest

from .conftest import BARS

B = {b.id: b for b in BARS}


def stop(bar, arrive, leave):
    return {"bar_id": bar.id, "bar": bar.model_dump(), "arrive_at": arrive, "leave_at": leave}


@pytest.fixture
def shared(client, city):
    crawl = client.post("/api/crawls", json={
        "title": "Friday crawl", "city": city.id, "start_time": "20:00",
        "stops": [stop(BARS[0], "20:00", "20:45"), stop(BARS[1], "20:48", "21:33"), stop(BARS[2], "21:36", "22:21")],
    }).json()
    share = client.post(f"/api/crawls/{crawl['id']}/share", json={"voting_mode": "suggestion"}).json()
    return crawl, share


def join(client, slug, name, rsvp="in"):
    r = client.post(f"/api/shared/{slug}/rsvp", json={"name": name, "rsvp": rsvp})
    assert r.status_code == 200, r.text
    return {"X-Guest-Token": r.json()["guest_token"]}


def test_share_link_opens_without_account(client, shared):
    crawl, share = shared
    assert share["edit_token"] and len(share["slug"]) >= 8
    view = client.get(f"/api/shared/{share['slug']}").json()
    assert view["crawl"]["title"] == "Friday crawl"
    assert [s["bar_id"] for s in view["crawl"]["stops"]] == ["g0-0", "g0-1", "g0-2"]
    assert view["organiser"] is False


def test_page_has_link_preview_tags(client, shared):
    _, share = shared
    page = client.get(f"/c/{share['slug']}")
    assert page.status_code == 200
    assert '<meta property="og:title" content="Friday crawl">' in page.text
    assert "og:image" in page.text and "3 bars" in page.text
    png = client.get(f"/c/{share['slug']}/preview.png")
    assert png.headers["content-type"] == "image/png" and png.content[:4] == b"\x89PNG"
    assert client.get("/c/nope").status_code == 404


def test_public_address_is_used_for_links(client, shared, monkeypatch):
    """Behind a tunnel, links and the frontend's config use the public address, even
    when the organiser works on localhost."""
    from crawlr import config
    slug = shared[1]["slug"]
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "")
    assert client.get("/api/config").json() == {"public_base_url": None}
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "https://abc.trycloudflare.com")
    assert client.get("/api/config").json() == {"public_base_url": "https://abc.trycloudflare.com"}
    page = client.get(f"/c/{slug}")
    assert f'content="https://abc.trycloudflare.com/c/{slug}"' in page.text


def test_second_share_call_needs_edit_token(client, shared):
    crawl, share = shared
    assert client.post(f"/api/crawls/{crawl['id']}/share", json={}).status_code == 403
    again = client.post(f"/api/crawls/{crawl['id']}/share", json={},
                        headers={"X-Edit-Token": share["edit_token"]}).json()
    assert again["slug"] == share["slug"] and again["edit_token"] is None


def test_rsvp_and_attendees(client, shared):
    _, share = shared
    me = join(client, share["slug"], "  Sam  ")
    join(client, share["slug"], "Alex", "maybe")
    view = client.get(f"/api/shared/{share['slug']}", headers=me).json()
    assert view["me"] == {"name": "Sam", "rsvp": "in"}
    assert view["counts"] == {"in": 1, "maybe": 1, "out": 0}
    # Updating with the same token changes the answer, not the head count.
    client.post(f"/api/shared/{share['slug']}/rsvp", json={"name": "Sam", "rsvp": "out"}, headers=me)
    assert client.get(f"/api/shared/{share['slug']}").json()["counts"] == {"in": 0, "maybe": 1, "out": 1}


def test_suggestion_mode_organiser_decides(client, shared):
    crawl, share = shared
    slug, owner = share["slug"], {"X-Edit-Token": share["edit_token"]}
    a, b = join(client, slug, "A"), join(client, slug, "B")
    assert [x["id"] for x in client.get(f"/api/shared/{slug}/bars").json()][:1] == ["g0-3"]
    sid = client.post(f"/api/shared/{slug}/suggestions", json={"bar_id": "g0-4", "after_bar_id": "g0-0"}, headers=a).json()["id"]
    client.put(f"/api/shared/{slug}/votes", json={"target_type": "suggestion", "target_id": str(sid), "value": 1}, headers=b)
    view = client.get(f"/api/shared/{slug}").json()
    assert view["suggestions"][0]["up"] == 2
    assert len(view["crawl"]["stops"]) == 3  # votes alone change nothing in suggestion mode

    assert client.post(f"/api/crawls/{crawl['id']}/suggestions/{sid}/accept").status_code == 403
    assert client.post(f"/api/crawls/{crawl['id']}/suggestions/{sid}/accept", headers=owner).status_code == 200
    stops = client.get(f"/api/shared/{slug}").json()["crawl"]["stops"]
    assert [s["bar_id"] for s in stops] == ["g0-0", "g0-4", "g0-1", "g0-2"]
    assert stops[1]["arrive_at"] and stops[1]["walk_min_from_prev"] is not None


def test_democratic_majority_changes_route(client, shared):
    crawl, share = shared
    slug = share["slug"]
    client.patch(f"/api/crawls/{crawl['id']}/share", json={"voting_mode": "democratic"},
                 headers={"X-Edit-Token": share["edit_token"]})
    a, b, c = join(client, slug, "A"), join(client, slug, "B"), join(client, slug, "C")
    sid = client.post(f"/api/shared/{slug}/suggestions", json={"bar_id": "g0-4"}, headers=a).json()["id"]
    # 1 of 3 in favour: not yet.
    assert len(client.get(f"/api/shared/{slug}").json()["crawl"]["stops"]) == 3
    r = client.put(f"/api/shared/{slug}/votes", json={"target_type": "suggestion", "target_id": str(sid), "value": 1}, headers=b)
    assert r.json()["changes"] == ["added Bar 0-4"]
    assert [s["bar_id"] for s in client.get(f"/api/shared/{slug}").json()["crawl"]["stops"]][-1] == "g0-4"

    for who in (a, b):
        client.put(f"/api/shared/{slug}/votes", json={"target_type": "stop", "target_id": "g0-1", "value": -1}, headers=who)
    stops = [s["bar_id"] for s in client.get(f"/api/shared/{slug}").json()["crawl"]["stops"]]
    assert "g0-1" not in stops and stops[0] == "g0-0"


def test_organiser_edits_in_place_and_can_rotate_link(client, shared):
    crawl, share = shared
    owner = {"X-Edit-Token": share["edit_token"]}
    body = {**crawl, "title": "Saturday crawl"}
    assert client.put(f"/api/crawls/{crawl['id']}", json=body).status_code == 403
    assert client.put(f"/api/crawls/{crawl['id']}", json=body, headers=owner).json()["id"] == crawl["id"]
    assert client.get(f"/api/shared/{share['slug']}").json()["crawl"]["title"] == "Saturday crawl"
    new = client.patch(f"/api/crawls/{crawl['id']}/share", json={"rotate_link": True}, headers=owner).json()
    assert new["slug"] != share["slug"]
    assert client.get(f"/api/shared/{share['slug']}").status_code == 404


def test_voting_needs_rsvp_and_suggestions_can_be_turned_off(client, shared):
    crawl, share = shared
    slug = share["slug"]
    r = client.put(f"/api/shared/{slug}/votes", json={"target_type": "stop", "target_id": "g0-0", "value": 1})
    assert r.status_code == 401
    client.patch(f"/api/crawls/{crawl['id']}/share", json={"allow_suggestions": False},
                 headers={"X-Edit-Token": share["edit_token"]})
    r = client.post(f"/api/shared/{slug}/suggestions", json={"bar_id": "g0-3"}, headers=join(client, slug, "A"))
    assert r.status_code == 403


def test_rsvp_change_can_tip_several_votes_at_once(client, shared):
    crawl, share = shared
    slug = share["slug"]
    client.patch(f"/api/crawls/{crawl['id']}/share", json={"voting_mode": "democratic"},
                 headers={"X-Edit-Token": share["edit_token"]})
    a, b, _, d = join(client, slug, "A"), join(client, slug, "B"), join(client, slug, "C"), join(client, slug, "D")
    sid = client.post(f"/api/shared/{slug}/suggestions", json={"bar_id": "g0-4"}, headers=a).json()["id"]
    client.put(f"/api/shared/{slug}/votes", json={"target_type": "suggestion", "target_id": str(sid), "value": 1}, headers=b)
    for who in (a, b):
        client.put(f"/api/shared/{slug}/votes", json={"target_type": "stop", "target_id": "g0-1", "value": -1}, headers=who)
    assert len(client.get(f"/api/shared/{slug}").json()["crawl"]["stops"]) == 3  # 2 of 4 is not a majority
    # D drops out: 2 of 3 is. The new bar is added and the skipped one dropped together.
    r = client.post(f"/api/shared/{slug}/rsvp", json={"name": "D", "rsvp": "out"}, headers=d)
    assert sorted(r.json()["changes"]) == ["added Bar 0-4", "dropped Bar 0-1"]
    assert [s["bar_id"] for s in client.get(f"/api/shared/{slug}").json()["crawl"]["stops"]] == ["g0-0", "g0-2", "g0-4"]
