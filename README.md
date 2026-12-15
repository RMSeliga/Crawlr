# Crawlr

Plan a bar crawl in any city, mostly from a phone. The home page has three choices:

* **Plan a crawl**: type the city, pick where (a neighbourhood or address, a start
  address, near you, or anywhere central), the number of bars, the max walk between
  them, a vibe, optionally where to end (near a subway station or an address), and
  who decides when friends want changes. Crawlr suggests up to three crawls where
  every walk is at most X minutes.
* **Build your own**: for when you already know the bars. Search for each one by
  name (accents, punctuation and small typos are forgiven, and "the" is optional),
  add them one at a time with no stop count up front, reorder them with the arrows
  or **Shortest walk** (keeps your first bar, reorders the rest for the least
  walking), then **Show the crawl**. It gets the same map, directions, sharing and
  payments as a planned crawl. With nothing typed, the bars closest to your last
  pick are offered. API: `GET /api/cities/{id}/bars/search?q=&lat=&lon=`.
* **Join a crawl**: type the 8-letter code a friend gave you (e.g. `TJFA-3434`),
  for people who didn't get the link.

Pick a suggestion and you get **your crawl**: Crawlr's own minimal map (just the
stops, the walking route and the streets around it, no map tiles), step-by-step
walking directions ("Turn left onto Queen Street West, 190 m"), and a **Show me**
button that puts your position on the map (it stays on your phone). Under **Edit
stops** you can swap a stop from a list of bars that still fit, reorder, remove,
add a bar or set times, then save and share it. Other bars near the crawl show as
white dots on the map: tap one to add it, or drag a walk between two stops onto it
(on a phone, press and hold the walk first; right-click or hold a walk for a list).

Under **Where?** you can also **draw the area on a map** (trace a shape or drag out
a circle) and Crawlr only uses bars inside it. Number boxes can be dragged: right or
up to increase, left or down to decrease (sideways only on phones, so the page still
scrolls).

## Run it

Double-click **`run-crawlr.bat`**. The first run creates a Python environment in
`%USERPROFILE%\.crawlr\venv` and installs packages (a minute or two); later runs
start in seconds. It opens http://localhost:8017. Close the window to stop.

**To let friends open your share links**, double-click **`run-crawlr-public.bat`**
instead (run `run-crawlr.bat` once first). It starts Crawlr plus a free
Cloudflare quick tunnel (no account; `cloudflared.exe` is downloaded once to
`%USERPROFILE%\.crawlr\bin`). The window shows the public address, something
like `https://some-random-words.trycloudflare.com`, and copies it to the
clipboard. Share links made in the app use it automatically while you keep
planning at http://localhost:8017. The address changes every time you start it,
so links from an earlier run stop working; a fixed address needs a (free)
Cloudflare account and a domain. Close the window to take Crawlr offline.

The first time a city is planned in, Crawlr pulls its bars from open map data
(about 15 to 30 seconds); after that they are cached and refreshed when older than
7 days. Streets for the crawl map are pulled the same way, about 1 km square at a
time (a few seconds the first time an area is drawn, instant after that). The
draw-your-area map also gets a city overview (major roads, the lake and rivers,
neighbourhood names), fetched once per city in about 15 seconds and then cached; the same
data names where each suggested crawl is ("Trinity-Bellwoods, near Dundas St W & Ossington Ave").

Run the tests:

```powershell
& "$env:USERPROFILE\.crawlr\venv\Scripts\python.exe" -m pytest -q tests
```

Tests are split in two folders. `tests/unit` checks the planning logic on its own,
and `tests/integration` drives the HTTP API end to end on a throwaway database,
with the geocoder and bar source faked so nothing goes to the network. To run
just one suite, put `tests/unit` or `tests/integration` in place of `tests`.
GitHub Actions runs both suites as parallel jobs on every push and pull request.

## How it is built

| Part | Where | Notes |
|---|---|---|
| API + static files | `backend/crawlr/app.py` | FastAPI. Endpoints under `/api/...`, docs at `/docs` |
| Data shapes | `backend/crawlr/models.py` | Bar, City, Stop, Crawl, Prefs, Suggestion, Route |
| Bar data sources | `backend/crawlr/providers/` | `BarProvider` interface. `overture` (default) and `overpass` (OSM) |
| City lookup | `backend/crawlr/geocode.py` | OpenStreetMap Nominatim, no key |
| Walking routes | `backend/crawlr/routing.py` | Free OSRM foot router, falls back to a straight-line estimate |
| Walking directions | `backend/crawlr/directions.py` | Turns OSRM's steps into sentences; compass headings when only the estimate is available |
| City overview | `backend/crawlr/overview.py` | Overture major roads, water and neighbourhoods, one JSON per city in `%USERPROFILE%\.crawlr\data\overview` |
| Streets for the map | `backend/crawlr/roads.py` | Overture Maps transportation data via DuckDB, cached per ~1 km tile in `%USERPROFILE%\.crawlr\data\roads` |
| Suggestions | `backend/crawlr/planner.py` | Pure functions: `suggest_crawls`, `suggest_swaps`, `clusters`, `dedupe_bars` |
| Opening hours | `backend/crawlr/hours.py` | Reads OSM-style `opening_hours`; unknown hours score neutral |
| Subway stations | `backend/crawlr/transit.py` | From Overture, cached per city, for "end near a subway station" |
| Storage | `backend/crawlr/store.py` | SQLite at `%USERPROFILE%\.crawlr\data\crawlr.db` |
| Sharing | `backend/crawlr/sharing.py` | Links for friends, RSVPs, suggestions, votes, link previews |
| Calendar | `backend/crawlr/ics.py` | A dated crawl as an `.ics` event |
| Rate limits | `backend/crawlr/ratelimit.py` | Per-address limits on the API and share pages |
| Frontend | `frontend/` | Plain HTML/JS, no build step. `crawlmap.js` draws the crawl map as SVG. `shared.*` is the friends' page (still Leaflet) |

Runtime data and the Python environment live outside OneDrive on purpose, so
OneDrive never syncs thousands of package files or a database mid-write.

### Bar data

* **Default: Overture Maps Places** (open data, worldwide, no key). DuckDB reads
  only the part of Overture's public parquet files that covers the city.
* **OpenStreetMap via Overpass** is implemented too, but the public
  overpass-api.de server refuses queries from this laptop's network ("permanently
  banned", seen 2026-12-13). Set `CRAWLR_BAR_PROVIDER=overpass` and
  `CRAWLR_OVERPASS_URL=<a working instance>` to use it.
* A richer source (Foursquare, Google, curated data) is a new class in
  `providers/` implementing `fetch_bars(bbox) -> list[Bar]`.

### Settings (environment variables)

`CRAWLR_BAR_PROVIDER`, `CRAWLR_WALK_ROUTER` (`osrm` or `estimate`),
`CRAWLR_DATA_DIR`, `CRAWLR_CITY_REFRESH_DAYS`, `CRAWLR_MAX_CITY_AREA_KM2`,
`CRAWLR_PUBLIC_BASE_URL`, `CRAWLR_RATE_LIMITS` (`on` or `off`),
`CRAWLR_TRUST_X_REAL_IP` (`1` on Railway, whose proxy sets `X-Real-IP`).
See `backend/crawlr/config.py`.

## Sharing a crawl

**Save & share** in the builder gives a link like `/c/k7Qm2xPa`. Anyone with it can
open the crawl on a phone without an account, say whether they're in, vote on
stops and suggest other bars nearby. Pick a voting style before the first save
(you can switch it later on the shared page):

* **Suggestion**: votes are advice; you add or dismiss each suggested bar.
* **Democratic**: a suggested bar joins the route once more than half of the people
  who said "I'm in" upvote it, and a stop drops once more than half vote to skip it.

Later saves update the same link. The browser that created the crawl is the
organiser; the builder also shows a private organiser link for your other
devices. "Turn off this link" on the shared page replaces it with a new one.

Shared pages carry Open Graph tags and a 1200x630 preview image (title, date,
stops and a small map of the route over the real streets), so the link shows a
card in WhatsApp, iMessage and similar. A crawl with a date also has
**Add to calendar** (`/c/<slug>/crawl.ics`), in the crawl's local time.

The API and share pages are rate limited per visitor address (behind the
Cloudflare tunnel, the address Cloudflare reports; on Railway, `X-Real-IP` when
`CRAWLR_TRUST_X_REAL_IP=1`; never `X-Forwarded-For`). The limits are in
`backend/crawlr/ratelimit.py`: tight for slow or outside-service calls (city
loading, address search), generous for page views and votes, since friends on
the same bar Wi-Fi share one address. Static files are never limited. Chat apps and friends can only
reach the link once Crawlr runs on a public address; set
`CRAWLR_PUBLIC_BASE_URL` (e.g. `https://crawlr.example.com`) there so links and
previews use it.

## Hosting (Railway)

`railway.json` tells Railway how to build and start Crawlr. Railway installs
`requirements.txt` on Python 3.14 (`.python-version`), starts uvicorn on `$PORT`
and waits for `GET /api/health` before switching traffic.

Run one instance only (SQLite lives on one disk). In the Railway service:

1. Region: US East (Virginia).
2. Add a volume mounted at `/data`.
3. Variables: `CRAWLR_DATA_DIR=/data`,
   `CRAWLR_PUBLIC_BASE_URL=https://<your domain>` (the `*.up.railway.app` address
   until the custom domain is set up) and `CRAWLR_TRUST_X_REAL_IP=1`.

Every merge to `master` redeploys. With a volume attached, a deploy has a few
seconds of downtime.

Client IPs: uvicorn runs with `--no-proxy-headers`, so it never takes the client
address from `X-Forwarded-For` (Railway publishes no fixed proxy IP range to trust,
and a trust-everything setting lets anyone spoof their IP). Railway's public edge
overwrites `X-Real-IP` with the real client address on every request, so
`CRAWLR_TRUST_X_REAL_IP=1` makes the rate limits read that header. Leave it unset
anywhere else (the laptop, tests), where the header could be forged. This holds only while the app
is reached through Railway's public domains: don't add a TCP proxy or other services
that call it over the private network. Because uvicorn no longer sees the https
scheme, `CRAWLR_PUBLIC_BASE_URL` must be set so share links use https.

## Known gaps (v1)

* Friends can open shared links only while `run-crawlr-public.bat` is running,
  and only until it restarts (the quick-tunnel address changes each time).
* A crawl has a start time but no date yet, so there's no calendar file.
* Organiser edits and friends' votes on the same crawl are last-write-wins; the
  builder warns before saving over changes friends' votes made.
* Overture data has some noise (a coffee chain tagged "bar", duplicate venues at
  one address). Several bars can share a point, so some walks show as 0 m.
* Suggestions use straight-line walking estimates; the builder replaces them
  with real routed times once you use a suggestion.
* A city name picks the first match (e.g. "Ontario" finds Ontario, California).
* No opening hours yet (Overture doesn't carry them). The planner already checks
  them for any bar that has them (e.g. OSM bars).
* The Overture category names used for subway stations are a best guess, not yet
  checked against live data. If "Near a subway station" finds none, see
  `transit.STATION_CATEGORIES`.
