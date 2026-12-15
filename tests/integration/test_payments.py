"""Payments: the plan form's options, logging expenses, round prices and settling up."""
from .conftest import BARS
from .test_live import get, join, stop


def make_shared(client, city, **settings):
    crawl = client.post("/api/crawls", json={
        "title": "Payday crawl", "city": city.id, "start_time": "20:00",
        "stops": [stop(BARS[0], "20:00", "20:45"), stop(BARS[1], "20:48", "21:33")],
    }).json()
    share = client.post(f"/api/crawls/{crawl['id']}/share", json=settings).json()
    return share, {"X-Edit-Token": share["edit_token"]}


def started(client, city, names=("Bob", "Tim", "Doug"), **settings):
    share, host = make_shared(client, city, **settings)
    slug = share["slug"]
    guests = {n: join(client, slug, n) for n in names}
    assert client.post(f"/api/shared/{slug}/live/start", json={}, headers=host).status_code == 200
    ids = {p["name"]: p["id"] for p in get(client, slug, host)["people"]}
    return slug, host, guests, ids


def pay(client, slug, headers, amount, split, **extra):
    return client.post(f"/api/shared/{slug}/live/expenses", headers=headers,
                       json={"amount": amount, "split_ids": split, **extra})


def test_payment_options_are_saved_with_the_share_and_shown(client, city):
    share, host = make_shared(client, city, rounds_on=False, expenses_on=True, currency=" € ")
    assert (share["rounds_on"], share["expenses_on"], share["currency"]) == (False, True, "€")
    page = client.get(f"/api/shared/{share['slug']}").json()
    assert page["settings"]["expenses_on"] is True and page["settings"]["rounds_on"] is False
    # Defaults: rounds on, expenses off.
    share2, _ = make_shared(client, city)
    assert (share2["rounds_on"], share2["expenses_on"], share2["currency"]) == (True, False, "$")
    # The organiser can switch them later; guests can't.
    guest = join(client, share["slug"], "Ana")
    assert client.patch(f"/api/crawls/{share['crawl_id']}/share", json={"expenses_on": False}, headers=guest).status_code == 403
    r = client.patch(f"/api/crawls/{share['crawl_id']}/share", json={"expenses_on": False, "rounds_on": True}, headers=host)
    assert r.status_code == 200 and r.json()["expenses_on"] is False and r.json()["rounds_on"] is True


def test_start_follows_the_rounds_setting(client, city):
    slug, host, _, _ = started(client, city, rounds_on=False)
    view = get(client, slug, host)
    assert view["rounds_on"] is False and view["rounds"] == []
    assert view["payments"] == {"expenses_on": False, "currency": "$"}
    # Turning rounds on from the settings mid-crawl deals them.
    crawl_id = client.get(f"/api/shared/{slug}", headers=host).json()["crawl"]["id"]
    client.patch(f"/api/crawls/{crawl_id}/share", json={"rounds_on": True}, headers=host)
    view = get(client, slug, host)
    assert view["rounds_on"] is True and len(view["rounds"]) >= 3


def test_bob_pays_for_three_beers_and_the_settle_up_says_who_owes_whom(client, city):
    slug, host, g, ids = started(client, city, rounds_on=False, expenses_on=True)
    r = pay(client, slug, g["Bob"], 23, [ids["Bob"], ids["Tim"], ids["Doug"]], note="3 beers")
    assert r.status_code == 200, r.text
    view = get(client, slug, g["Tim"])["payments"]
    assert view["total_cents"] == 2300
    (e,) = view["expenses"]
    assert (e["payer"], e["note"], e["amount_cents"], e["stop_bar_id"]) == ("Bob", "3 beers", 2300, "g0-0")
    assert sum(s["cents"] for s in e["split"]) == 2300 and e["can_delete"] is False  # Tim didn't log or pay it
    owed = {(t["from"], t["to"]): t["cents"] for t in view["transfers"]}
    assert owed == {("Doug", "Bob"): 766, ("Tim", "Bob"): 767}
    assert [t["mine"] for t in view["transfers"]] == [t["from"] == "Tim" for t in view["transfers"]]

    # Tim pays Bob back; Tim records it.
    r = client.post(f"/api/shared/{slug}/live/payments", json={"to_id": ids["Bob"], "amount": 7.67}, headers=g["Tim"])
    assert r.status_code == 200, r.text
    view = get(client, slug, host)["payments"]
    assert [(t["from"], t["to"], t["cents"]) for t in view["transfers"]] == [("Doug", "Bob", 766)]
    assert view["total_cents"] == 2300  # paying back isn't spending
    nets = {b["name"]: b["net_cents"] for b in view["balances"]}
    assert nets == {"Bob": 766, "Doug": -766, "Tim": 0}


def test_someone_can_log_what_another_person_paid_and_the_split_is_checked(client, city):
    slug, host, g, ids = started(client, city, rounds_on=False, expenses_on=True)
    assert pay(client, slug, g["Tim"], 10, [ids["Doug"]], payer_id=ids["Bob"]).status_code == 200
    # Organiser (not a guest here) must say who paid.
    assert pay(client, slug, host, 10, [ids["Doug"]]).status_code == 400
    assert pay(client, slug, host, 10, [ids["Doug"]], payer_id=ids["Tim"]).status_code == 200
    # Only people on the crawl.
    other = join(client, slug, "Eli", "maybe")
    assert pay(client, slug, other, 5, [ids["Bob"]]).status_code == 403
    assert pay(client, slug, g["Bob"], 5, [99999]).status_code == 400
    assert pay(client, slug, g["Bob"], 5, []).status_code == 422
    assert pay(client, slug, g["Bob"], -5, [ids["Bob"]]).status_code == 422
    assert pay(client, slug, g["Bob"], 5, [ids["Bob"]], stop_bar_id="g1-0").status_code == 400


def test_who_may_delete_an_expense(client, city):
    slug, host, g, ids = started(client, city, rounds_on=False, expenses_on=True)
    eid = pay(client, slug, g["Tim"], 12, [ids["Tim"], ids["Doug"]], payer_id=ids["Bob"]).json()["id"]
    url = f"/api/shared/{slug}/live/expenses/{eid}"
    assert client.delete(url, headers=g["Doug"]).status_code == 403
    assert client.delete(url, headers=g["Bob"]).status_code == 200  # the payer
    eid = pay(client, slug, g["Tim"], 12, [ids["Doug"]]).json()["id"]
    assert client.delete(f"/api/shared/{slug}/live/expenses/{eid}", headers=host).status_code == 200
    assert client.delete(f"/api/shared/{slug}/live/expenses/{eid}", headers=host).status_code == 404


def test_expenses_off_means_no_logging(client, city):
    slug, host, g, ids = started(client, city)
    assert pay(client, slug, g["Bob"], 5, [ids["Tim"]]).status_code == 409
    assert "expenses" not in get(client, slug, g["Bob"])["payments"]


def test_rounds_with_prices_count_in_the_settle_up(client, city):
    slug, host, g, ids = started(client, city, names=("Bob", "Tim"), expenses_on=True)
    rounds = get(client, slug, host)["rounds"]
    by_buyer = {}
    for r in rounds:
        by_buyer.setdefault(r["buyer"], []).append(r)
    bob_round, tim_round = by_buyer["Bob"][0], by_buyer["Tim"][0]
    url = lambda r, what: f"/api/shared/{slug}/live/rounds/{r['id']}/{what}"  # noqa: E731
    # Bob's round cost 30, Tim's 20: Tim owes Bob 5.
    assert client.put(url(bob_round, "bought"), json={"bought": True, "cost": 30}, headers=g["Bob"]).status_code == 200
    assert client.put(url(tim_round, "bought"), json={"bought": True}, headers=g["Tim"]).status_code == 200
    view = get(client, slug, g["Bob"])["payments"]
    assert view["unpriced_rounds"] == 1
    assert [(t["from"], t["to"], t["cents"]) for t in view["transfers"]] == [("Tim", "Bob", 1500)]
    # Only the buyer (or organiser) prices a round; Tim adds his price later.
    assert client.put(url(tim_round, "cost"), json={"amount": 20}, headers=g["Bob"]).status_code == 403
    assert client.put(url(tim_round, "cost"), json={"amount": 20}, headers=g["Tim"]).status_code == 200
    view = get(client, slug, g["Bob"])["payments"]
    assert view["unpriced_rounds"] == 0
    assert [(t["from"], t["to"], t["cents"]) for t in view["transfers"]] == [("Tim", "Bob", 500)]
    # A round's price can't be deleted as an expense; undoing "bought" drops it.
    rid = next(e["id"] for e in view["expenses"] if e["round_id"] == bob_round["id"])
    assert client.delete(f"/api/shared/{slug}/live/expenses/{rid}", headers=host).status_code == 409
    client.put(url(bob_round, "bought"), json={"bought": False}, headers=g["Bob"])
    view = get(client, slug, g["Bob"])["payments"]
    assert [(t["from"], t["to"], t["cents"]) for t in view["transfers"]] == [("Bob", "Tim", 1000)]
    # Unbought rounds can't be priced.
    assert client.put(url(bob_round, "cost"), json={"amount": 9}, headers=g["Bob"]).status_code == 409


def test_round_price_needs_expenses_on(client, city):
    slug, host, g, ids = started(client, city, names=("Bob", "Tim"))
    r = next(r for r in get(client, slug, host)["rounds"] if r["buyer"] == "Bob")
    resp = client.put(f"/api/shared/{slug}/live/rounds/{r['id']}/bought", json={"bought": True, "cost": 10}, headers=g["Bob"])
    assert resp.status_code == 409
    # The failed call changed nothing.
    assert not next(x for x in get(client, slug, host)["rounds"] if x["id"] == r["id"])["bought"]


def test_settling_up_still_works_after_the_end(client, city):
    slug, host, g, ids = started(client, city, rounds_on=False, expenses_on=True)
    pay(client, slug, g["Bob"], 20, [ids["Bob"], ids["Tim"]])
    client.post(f"/api/shared/{slug}/live/end", headers=host)
    assert pay(client, slug, g["Doug"], 6, [ids["Doug"], ids["Tim"]]).status_code == 200
    assert client.post(f"/api/shared/{slug}/live/payments", json={"from_id": ids["Tim"], "to_id": ids["Bob"], "amount": 10},
                       headers=g["Bob"]).status_code == 200
    view = get(client, slug, g["Tim"])["payments"]
    assert [(t["from"], t["to"], t["cents"]) for t in view["transfers"]] == [("Tim", "Doug", 300)]


def test_payments_never_reach_another_crawl(client, city):
    slug_a, host_a, ga, ids_a = started(client, city, rounds_on=False, expenses_on=True)
    slug_b, host_b, gb, ids_b = started(client, city, rounds_on=False, expenses_on=True)
    eid = pay(client, slug_a, ga["Bob"], 9, [ids_a["Bob"], ids_a["Tim"]]).json()["id"]
    # B's people and organiser can't touch A's expense through B's link or A's.
    assert client.delete(f"/api/shared/{slug_b}/live/expenses/{eid}", headers=host_b).status_code == 404
    assert client.delete(f"/api/shared/{slug_a}/live/expenses/{eid}", headers=host_b).status_code == 403
    assert client.delete(f"/api/shared/{slug_a}/live/expenses/{eid}", headers=gb["Bob"]).status_code == 403
    # A's people can't be named in B's expenses or payments.
    assert pay(client, slug_b, gb["Bob"], 5, [ids_a["Tim"]]).status_code == 400
    assert client.post(f"/api/shared/{slug_b}/live/payments", json={"to_id": ids_a["Bob"], "amount": 1},
                       headers=gb["Tim"]).status_code == 400
    # Recording a payment between two other people needs the organiser.
    assert client.post(f"/api/shared/{slug_a}/live/payments",
                       json={"from_id": ids_a["Tim"], "to_id": ids_a["Bob"], "amount": 1}, headers=ga["Doug"]).status_code == 403
    # Someone with only the link sees nothing of the money.
    assert "payments" not in get(client, slug_a)
