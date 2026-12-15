"""Make a demo crawl that is already live, to see the live crawl view.

It goes through the app's own API (in-process, no server needed) and writes to the same
database the app uses, so the links work as soon as Crawlr is running:

    %USERPROFILE%\\.crawlr\\venv\\Scripts\\python.exe scripts\\seed_demo_crawl.py
    (or double-click seed-demo-crawl.bat)

The crawl is in Toronto. If Toronto's bars are loaded, it uses four real bars close
together on King West; otherwise it adds a small "Crawlr demo (Toronto)" city with four
made-up bars. Four fake friends join, a few drinks are logged, rounds are dealt and the
first stop's are bought, three friends share their location, a few bonuses are set up (two showing,
two still hidden), and the crawl is at its second stop.

Both payment options are on (the plan form's Payments section): rounds are dealt, the
first stop's rounds are bought with their prices, a few expenses are logged ("Ben paid
$23 for 3 beers for Ben, Cat and Dev"), and Cat has paid Ana back, so the settle-up
box shows who still owes whom.

It prints a host link (organiser tools + your own guest spot), a link to the same
crawl in the planner (Crawlr's own map and walking directions), the crawl's join
code (type it under "Join a crawl" on the home page) and one link per fake guest.
Open a guest link in a private window to see what friends see.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from crawlr import app as app_module  # noqa: E402
from crawlr import config  # noqa: E402
from crawlr.geo import haversine_m  # noqa: E402
from crawlr.models import Bar, BBox, City  # noqa: E402
from crawlr.routing import EstimateRouter  # noqa: E402

KING_WEST = (43.6446, -79.4000)
DEMO_CITY = City(
    id="crawlr-demo-toronto", name="Crawlr demo (Toronto)", display_name="Crawlr demo (Toronto), Ontario, Canada",
    bbox=BBox(south=43.63, west=-79.42, north=43.66, east=-79.38), center_lat=KING_WEST[0], center_lon=KING_WEST[1],
)
DEMO_BARS = [
    Bar(id="demo-1", name="Demo Taproom", lat=43.6449, lon=-79.4018, kind="pub", address="1 Demo St"),
    Bar(id="demo-2", name="Demo Cocktail Lounge", lat=43.6443, lon=-79.3995, kind="cocktail_bar", address="2 Demo St"),
    Bar(id="demo-3", name="Demo Wine Bar", lat=43.6458, lon=-79.3972, kind="wine_bar", address="3 Demo St"),
    Bar(id="demo-4", name="Demo Sports Bar", lat=43.6467, lon=-79.3950, kind="sports_bar", address="4 Demo St"),
]
GUESTS = ["Ana", "Ben", "Cat", "Dev"]


def pick_bars(store) -> tuple[str, list[Bar]]:
    toronto = next((c for c in store.list_cities() if "toronto" in c.name.lower() and c.id != DEMO_CITY.id), None)
    if toronto:
        bars = store.bars_for_city(toronto.id)
        near = sorted(bars, key=lambda b: haversine_m(*KING_WEST, b.lat, b.lon))
        picked, names = [], set()
        for b in near:
            if b.name.lower() not in names:
                picked.append(b)
                names.add(b.name.lower())
            if len(picked) == 4:
                break
        if len(picked) == 4:
            # Walk them west to east so the route doesn't zig-zag.
            return toronto.id, sorted(picked, key=lambda b: b.lon)
    store.save_city_with_bars(DEMO_CITY, DEMO_BARS)
    return DEMO_CITY.id, DEMO_BARS


def schedule(bars: list[Bar]) -> list[dict]:
    legs = EstimateRouter().route([(b.lat, b.lon) for b in bars]).legs
    t, stops = 20 * 60, []
    for i, b in enumerate(bars):
        if i:
            t += max(1, round(legs[i - 1].walk_min))
        arrive, t = t, t + 45
        stops.append({
            "bar_id": b.id, "bar": b.model_dump(), "arrive_at": f"{arrive // 60:02d}:{arrive % 60:02d}",
            "leave_at": f"{t // 60:02d}:{t % 60:02d}",
            "walk_min_from_prev": round(legs[i - 1].walk_min, 1) if i else None,
        })
    return stops


def ok(r):
    if r.status_code >= 400:
        sys.exit(f"Failed: {r.request.method} {r.request.url.path} -> {r.status_code} {r.text}")
    return r.json()


def main() -> None:
    import logging

    for noisy in ("httpx", "httpx2"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base-url", default=config.PUBLIC_BASE_URL or "http://localhost:8017",
                    help="address to print links for, e.g. your current trycloudflare.com URL")
    args = ap.parse_args()
    base = args.base_url.rstrip("/")

    store = app_module.store
    app_module.router = EstimateRouter()  # no network needed for the demo
    city_id, bars = pick_bars(store)

    with TestClient(app_module.app) as c:
        crawl = ok(c.post("/api/crawls", json={
            "title": "Demo live crawl", "city": city_id, "start_time": "20:00", "stops": schedule(bars),
        }))
        share = ok(c.post(f"/api/crawls/{crawl['id']}/share", json={
            "voting_mode": "suggestion", "rounds_on": True, "expenses_on": True, "currency": "$",
        }))
        slug, host = share["slug"], {"X-Edit-Token": share["edit_token"]}

        def rsvp(name, answer="in"):
            return ok(c.post(f"/api/shared/{slug}/rsvp", json={"name": name, "rsvp": answer}))["guest_token"]

        you = rsvp("Host")
        tokens = {name: rsvp(name) for name in GUESTS}
        tokens["Eli"] = rsvp("Eli", "maybe")  # not on the crawl: shows how outsiders see it

        # The host's bonuses menu: two show at the start, one at stop 3, one stays secret.
        bonus = {}
        for title, body in {
            "Make a toast": {"kind": "counter", "points": 1, "reveal": "start"},
            "Selfie with the bartender": {"kind": "challenge", "points": 5, "reveal": "start"},
            "Win a round of darts": {"kind": "challenge", "points": 3, "reveal": "stop", "stop_bar_id": bars[2].id},
            "Get the whole bar singing": {"kind": "challenge", "points": 10, "reveal": "manual"},
        }.items():
            bonus[title] = ok(c.post(f"/api/shared/{slug}/live/bonuses", json={"title": title, **body}, headers=host))["id"]

        ok(c.post(f"/api/shared/{slug}/live/start", json={}, headers=host))  # rounds: from the Payments setting

        def drink(token, kind, name=None, stop=None):
            ok(c.post(f"/api/shared/{slug}/live/drinks", headers={"X-Guest-Token": token},
                      json={"kind": kind, "name": name, "stop_bar_id": stop}))

        first = bars[0].id
        drink(you, "beer", "Steam Whistle Pilsner", first)
        drink(tokens["Ana"], "cocktail", "Negroni", first)
        drink(tokens["Ben"], "beer", "Guinness", first)
        drink(tokens["Cat"], "wine", None, first)
        drink(tokens["Dev"], "soft", None, first)
        ok(c.post(f"/api/shared/{slug}/live/stop", json={"index": 1}, headers=host))
        drink(you, "water")
        drink(tokens["Ana"], "shot", "Tequila")
        drink(tokens["Ben"], "beer", "Collective Arts IPA")
        ok(c.patch(f"/api/shared/{slug}/live/me", json={"hide_drinks": True}, headers={"X-Guest-Token": tokens["Dev"]}))

        for who, title in (("Ana", "Make a toast"), ("Ana", "Make a toast"), ("Ben", "Selfie with the bartender"),
                           ("Dev", "Make a toast")):
            ok(c.post(f"/api/shared/{slug}/live/bonuses/{bonus[title]}/entries", headers={"X-Guest-Token": tokens[who]}))

        # Three friends share where they are: two at the bar, one still walking over.
        here, nxt = bars[1], bars[2]
        for name, (lat, lon) in {"Ana": (here.lat + 0.00008, here.lon), "Ben": (here.lat, here.lon - 0.0001),
                                 "Cat": ((here.lat + nxt.lat) / 2, (here.lon + nxt.lon) / 2)}.items():
            ok(c.put(f"/api/shared/{slug}/live/location", json={"lat": lat, "lon": lon, "accuracy_m": 15},
                     headers={"X-Guest-Token": tokens[name]}))

        view = ok(c.get(f"/api/shared/{slug}/live", headers=host))
        prices = iter([31.50, 24.00, 27.75, 29.00])
        for r in view["rounds"]:
            if r["stop_bar_id"] == first:
                ok(c.put(f"/api/shared/{slug}/live/rounds/{r['id']}/bought", json={"bought": True, "cost": next(prices, 25.0)},
                         headers=host))

        # Expenses: who paid what, and for whom.
        ids = {p["name"]: p["id"] for p in view["people"]}
        everyone = list(ids.values())
        for payer, amount, note, split in (
            ("Ben", 23.00, "3 beers", ["Ben", "Cat", "Dev"]),
            ("Ana", 18.00, "Nachos", list(ids)),
            ("Host", 12.50, "Shots", ["Host", "Ana"]),
        ):
            ok(c.post(f"/api/shared/{slug}/live/expenses", headers={"X-Guest-Token": tokens.get(payer, you)},
                      json={"amount": amount, "note": note, "split_ids": [ids[n] for n in split] if split else everyone,
                            "stop_bar_id": first}))
        # Cat already paid Ana back for the nachos.
        ok(c.post(f"/api/shared/{slug}/live/payments", headers={"X-Guest-Token": tokens["Cat"]},
                  json={"to_id": ids["Ana"], "amount": 3.60}))

    print("\nDemo live crawl ready. Start Crawlr (run-crawlr.bat) and open:\n")
    print(f"  You, the host:  {base}/c/{slug}?edit={share['edit_token']}&guest={you}")
    for name in GUESTS:
        print(f"  {name + ':':15} {base}/c/{slug}?guest={tokens[name]}")
    print(f"  {'Eli (maybe):':15} {base}/c/{slug}?guest={tokens['Eli']}")
    print(f"  {'Link only:':15} {base}/c/{slug}")
    print(f"\n  Map + directions (organiser): {base}/?crawl={crawl['id']}&share={slug}&edit={share['edit_token']}")
    print(f"  Join code: {share['join_code']}  (home page {base}/ -> Join a crawl)")
    print(f"  Plan a new crawl: {base}/#plan  (try Where? -> Draw it on a map)")
    print("\nOn the map + directions page: tap a white dot to add that bar, or drag a walk between")
    print("two stops onto a dot (on a phone, press and hold the walk first).")
    print("\nPayments: rounds and expense tracking are both on. Open a guest link to see Expenses")
    print("and Settle up; the host can switch either off under Payments on the organiser box.")
    print("\nOpen guest links in a private window: each browser remembers one person per crawl.")
    print(f"Database: {config.DB_PATH}")


if __name__ == "__main__":
    main()
