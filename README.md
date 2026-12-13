# Crawlr

Plan a bar crawl in any city: search bars, add them as stops, reorder them, set
times, and see the walking route on a map. Or let Crawlr suggest crawls: N bars
where every walk between stops is at most X minutes, filtered by kind of bar.

## Run it

Double-click **`run-crawlr.bat`**. The first run creates a Python environment in
`%USERPROFILE%\.crawlr\venv` and installs packages (a minute or two); later runs
start in seconds. It opens http://localhost:8017. Close the window to stop.

Type a city (e.g. `Toronto`) and press **Load**. The first load of a city pulls
its bars from open map data (about 15 to 30 seconds); after that it is cached
and refreshed when older than 7 days.

Run the tests:

```powershell
& "$env:USERPROFILE\.crawlr\venv\Scripts\python.exe" -m pytest -q tests
```

Tests are split in two folders. `tests/unit` checks the planning logic on its own,
and `tests/integration` drives the HTTP API end to end on a throwaway database,
with the geocoder and bar source faked so nothing goes to the network. Add a
`-q tests/unit` or `-q tests/integration` instead of `-q tests` to run just one.
GitHub Actions runs both suites as parallel jobs on every push and pull request.

## How it is built

| Part | Where | Notes |
|---|---|---|
| API + static files | `backend/crawlr/app.py` | FastAPI. Endpoints under `/api/...`, docs at `/docs` |
| Data shapes | `backend/crawlr/models.py` | Bar, City, Stop, Crawl, Prefs, Suggestion, Route |
| Bar data sources | `backend/crawlr/providers/` | `BarProvider` interface. `overture` (default) and `overpass` (OSM) |
| City lookup | `backend/crawlr/geocode.py` | OpenStreetMap Nominatim, no key |
| Walking routes | `backend/crawlr/routing.py` | Free OSRM foot router, falls back to a straight-line estimate |
| Suggestions | `backend/crawlr/planner.py` | Pure functions: `suggest_crawls`, `clusters`, `dedupe_bars` |
| Storage | `backend/crawlr/store.py` | SQLite at `%USERPROFILE%\.crawlr\data\crawlr.db` |
| Frontend | `frontend/` | Plain HTML/JS + Leaflet from a CDN. No build step |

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
`CRAWLR_DATA_DIR`, `CRAWLR_CITY_REFRESH_DAYS`, `CRAWLR_MAX_CITY_AREA_KM2`.
See `backend/crawlr/config.py`.

## Known gaps (v1)

* Saved crawl links only work on this computer; real sharing is the next step.
* Overture data has some noise (a coffee chain tagged "bar", duplicate venues at
  one address). Several bars can share a point, so some walks show as 0 m.
* Suggestions use straight-line walking estimates; the builder replaces them
  with real routed times once you use a suggestion.
* A city name picks the first match (e.g. "Ontario" finds Ontario, California).
* No opening hours yet (Overture doesn't carry them).
