"""Bar search by name, for the build-your-own crawl flow."""
from .conftest import CITY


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
