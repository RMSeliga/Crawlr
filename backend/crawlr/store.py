"""SQLite storage: cached cities and their bars, plus saved crawls."""
from __future__ import annotations

import json
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .models import Bar, BBox, City, Crawl

SCHEMA = """
CREATE TABLE IF NOT EXISTS cities (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    display_name TEXT NOT NULL,
    south REAL, west REAL, north REAL, east REAL,
    center_lat REAL, center_lon REAL,
    provider TEXT,
    bar_count INTEGER DEFAULT 0,
    fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS bars (
    id TEXT NOT NULL,
    city_id TEXT NOT NULL REFERENCES cities(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    kind TEXT,
    address TEXT,
    website TEXT,
    opening_hours TEXT,
    phone TEXT,
    source TEXT,
    confidence REAL,
    PRIMARY KEY (city_id, id)
);
CREATE INDEX IF NOT EXISTS bars_city ON bars(city_id);
CREATE TABLE IF NOT EXISTS crawls (
    id TEXT PRIMARY KEY,
    city_id TEXT,
    title TEXT,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

BAR_COLUMNS = ("id", "name", "lat", "lon", "kind", "address", "website", "opening_hours", "phone", "source", "confidence")


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Store:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as con:
            con.executescript(SCHEMA)
            # Databases made before a column existed get it added (empty until the city reloads).
            have = {r["name"] for r in con.execute("PRAGMA table_info(bars)")}
            if "phone" not in have:
                con.execute("ALTER TABLE bars ADD COLUMN phone TEXT")

    @contextmanager
    def _conn(self):
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        try:
            yield con
            con.commit()
        finally:
            con.close()

    def ping(self) -> None:
        """Raise if the database cannot be opened and read."""
        with self._conn() as con:
            con.execute("SELECT 1").fetchone()

    # ---- cities ---------------------------------------------------------
    def get_city(self, city_id: str) -> City | None:
        with self._conn() as con:
            row = con.execute("SELECT * FROM cities WHERE id = ?", (city_id,)).fetchone()
        return _row_to_city(row) if row else None

    def list_cities(self) -> list[City]:
        with self._conn() as con:
            rows = con.execute("SELECT * FROM cities ORDER BY name").fetchall()
        return [_row_to_city(r) for r in rows]

    def save_city_with_bars(self, city: City, bars: list[Bar]) -> City:
        city = city.model_copy(update={"bar_count": len(bars), "fetched_at": now_iso()})
        b = city.bbox
        with self._conn() as con:
            con.execute(
                """INSERT OR REPLACE INTO cities
                   (id, name, display_name, south, west, north, east, center_lat, center_lon,
                    provider, bar_count, fetched_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (city.id, city.name, city.display_name, b.south, b.west, b.north, b.east,
                 city.center_lat, city.center_lon, city.provider, city.bar_count, city.fetched_at),
            )
            con.execute("DELETE FROM bars WHERE city_id = ?", (city.id,))
            con.executemany(
                f"INSERT OR REPLACE INTO bars (city_id, {', '.join(BAR_COLUMNS)}) "
                f"VALUES (?, {', '.join('?' * len(BAR_COLUMNS))})",
                [(city.id, *(getattr(bar, c) for c in BAR_COLUMNS)) for bar in bars],
            )
        return city

    def bars_for_city(self, city_id: str) -> list[Bar]:
        with self._conn() as con:
            rows = con.execute(
                f"SELECT {', '.join(BAR_COLUMNS)} FROM bars WHERE city_id = ? ORDER BY name", (city_id,)
            ).fetchall()
        return [Bar(**dict(r)) for r in rows]

    # ---- crawls ---------------------------------------------------------
    def save_crawl(self, crawl: Crawl) -> Crawl:
        crawl = crawl.model_copy(
            update={"id": crawl.id or secrets.token_urlsafe(6), "created_at": crawl.created_at or now_iso()}
        )
        with self._conn() as con:
            con.execute(
                "INSERT OR REPLACE INTO crawls (id, city_id, title, data, created_at) VALUES (?, ?, ?, ?, ?)",
                (crawl.id, crawl.city, crawl.title, crawl.model_dump_json(), crawl.created_at),
            )
        return crawl

    def get_crawl(self, crawl_id: str) -> Crawl | None:
        with self._conn() as con:
            row = con.execute("SELECT data FROM crawls WHERE id = ?", (crawl_id,)).fetchone()
        return Crawl(**json.loads(row["data"])) if row else None


def _row_to_city(row: sqlite3.Row) -> City:
    return City(
        id=row["id"],
        name=row["name"],
        display_name=row["display_name"],
        bbox=BBox(south=row["south"], west=row["west"], north=row["north"], east=row["east"]),
        center_lat=row["center_lat"],
        center_lon=row["center_lon"],
        provider=row["provider"] or "",
        bar_count=row["bar_count"] or 0,
        fetched_at=row["fetched_at"],
    )
