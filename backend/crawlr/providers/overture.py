"""Bars from Overture Maps Places (open data, worldwide, no API key).

Overture publishes its places as GeoParquet files on public S3. DuckDB reads only
the parts of those files that overlap the city's bounding box, so pulling a whole
city takes roughly 10-60 seconds. The result is cached in our own DB.
"""
from __future__ import annotations

import logging
import threading

import httpx

from ..models import Bar, BBox
from .base import BarProviderError

log = logging.getLogger(__name__)

STAC_CATALOG = "https://stac.overturemaps.org/catalog.json"
FALLBACK_RELEASE = "2026-11-18.0"
S3_PLACES = "s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*"

# Overture "basic_category" values we treat as a bar crawl stop.
BAR_BASIC_CATEGORIES = ("bar", "brewery", "nightlife_venue")
# Extra fine-grained categories (taxonomy.primary) that are bars in practice.
EXTRA_PRIMARY_CATEGORIES = ("gastropub", "winery", "beer_garden", "night_club")

# Map Overture's fine categories onto the short "kind" list the app shows.
KIND_MAP = {
    "pub": "pub",
    "irish_pub": "pub",
    "gastropub": "pub",
    "cocktail_bar": "cocktail_bar",
    "speakeasy": "cocktail_bar",
    "tiki_bar": "cocktail_bar",
    "whiskey_bar": "cocktail_bar",
    "cigar_bar": "lounge",
    "wine_bar": "wine_bar",
    "winery": "wine_bar",
    "sports_bar": "sports_bar",
    "beer_bar": "craft_beer",
    "beer_garden": "craft_beer",
    "brewery": "craft_beer",
    "night_club": "nightclub",
    "nightlife_venue": "nightclub",
    "dive_bar": "dive_bar",
    "gay_bar": "lgbtq_bar",
    "hotel_bar": "lounge",
    "lounge": "lounge",
    "hookah_bar": "lounge",
}

_release_lock = threading.Lock()
_release: str | None = None


def latest_release() -> str:
    """Newest release id from Overture's STAC catalog (cached per process)."""
    global _release
    with _release_lock:
        if _release:
            return _release
        try:
            catalog = httpx.get(STAC_CATALOG, timeout=20).json()
            ids = [
                link["href"].rstrip("/").split("/")[-2]
                for link in catalog.get("links", [])
                if link.get("rel") == "child"
            ]
            _release = max(ids) if ids else FALLBACK_RELEASE
        except Exception as exc:  # network hiccup: use the release we know works
            log.warning("Could not read Overture catalog (%s); using %s", exc, FALLBACK_RELEASE)
            _release = FALLBACK_RELEASE
        return _release


class OvertureProvider:
    name = "overture"

    def __init__(self, min_confidence: float = 0.4) -> None:
        self.min_confidence = min_confidence

    def fetch_bars(self, bbox: BBox) -> list[Bar]:
        try:
            import duckdb
        except ImportError as exc:  # pragma: no cover
            raise BarProviderError("duckdb is not installed") from exc

        release = latest_release()
        src = S3_PLACES.format(release=release)
        basic = ", ".join(f"'{c}'" for c in BAR_BASIC_CATEGORIES)
        extra = ", ".join(f"'{c}'" for c in EXTRA_PRIMARY_CATEGORIES)
        sql = f"""
            SELECT id,
                   names."primary" AS name,
                   basic_category,
                   taxonomy."primary" AS category,
                   confidence,
                   (bbox.ymin + bbox.ymax) / 2 AS lat,
                   (bbox.xmin + bbox.xmax) / 2 AS lon,
                   addresses[1].freeform AS address,
                   websites[1] AS website,
                   phones[1] AS phone
            FROM read_parquet('{src}', hive_partitioning = 1)
            WHERE bbox.xmin BETWEEN ? AND ?
              AND bbox.ymin BETWEEN ? AND ?
              AND (basic_category IN ({basic}) OR taxonomy."primary" IN ({extra}))
              AND coalesce(operating_status, 'open') = 'open'
              AND coalesce(confidence, 1) >= ?
              AND names."primary" IS NOT NULL
        """
        try:
            con = duckdb.connect()
            con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region = 'us-west-2';")
            rows = con.execute(
                sql, [bbox.west, bbox.east, bbox.south, bbox.north, self.min_confidence]
            ).fetchall()
            con.close()
        except Exception as exc:
            raise BarProviderError(f"Overture query failed: {exc}") from exc

        bars = []
        for oid, name, basic_category, category, confidence, lat, lon, address, website, phone in rows:
            kind = KIND_MAP.get(category or "", KIND_MAP.get(basic_category or "", "bar"))
            bars.append(
                Bar(
                    id=f"ovt:{oid}",
                    name=name,
                    lat=lat,
                    lon=lon,
                    kind=kind,
                    address=address,
                    website=website,
                    phone=phone,
                    source=f"overture:{release}",
                    confidence=confidence,
                )
            )
        log.info("Overture %s: %d bars in %s", release, len(bars), bbox)
        return bars
