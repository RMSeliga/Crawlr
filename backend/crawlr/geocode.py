"""Turn a city name into a bounding box, using OpenStreetMap's Nominatim (no key)."""
from __future__ import annotations

import re
import unicodedata

import httpx

from . import config
from .models import BBox

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"


class GeocodeError(RuntimeError):
    pass


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def search_cities(query: str, limit: int = 5) -> list[dict]:
    """Candidate places for a free-text city query, biggest match first."""
    try:
        resp = httpx.get(
            NOMINATIM_URL,
            params={"q": query, "format": "jsonv2", "limit": limit, "featureType": "city"},
            headers={"User-Agent": config.USER_AGENT},
            timeout=20,
        )
        resp.raise_for_status()
        results = resp.json()
        if not results:  # featureType=city misses some towns; retry without it
            resp = httpx.get(
                NOMINATIM_URL,
                params={"q": query, "format": "jsonv2", "limit": limit},
                headers={"User-Agent": config.USER_AGENT},
                timeout=20,
            )
            results = resp.json()
    except Exception as exc:
        raise GeocodeError(f"City lookup failed: {exc}") from exc

    cities = []
    for r in results:
        south, north, west, east = (float(v) for v in r["boundingbox"])
        name = r.get("name") or r["display_name"].split(",")[0]
        parts = [p.strip() for p in r["display_name"].split(",")]
        cities.append(
            {
                "id": slugify(f"{name}-{parts[-1]}") if len(parts) > 1 else slugify(name),
                "name": name,
                "display_name": r["display_name"],
                "bbox": BBox(south=south, west=west, north=north, east=east),
                "center_lat": float(r["lat"]),
                "center_lon": float(r["lon"]),
            }
        )
    return cities


def search_address(query: str, bbox: BBox | None = None, limit: int = 5) -> list[dict]:
    """Addresses or places for a free-text query, preferring results inside bbox."""
    params = {"q": query, "format": "jsonv2", "limit": limit}
    if bbox is not None:
        params["viewbox"] = f"{bbox.west},{bbox.north},{bbox.east},{bbox.south}"
        params["bounded"] = 1
    try:
        resp = httpx.get(NOMINATIM_URL, params=params, headers={"User-Agent": config.USER_AGENT}, timeout=20)
        resp.raise_for_status()
        results = resp.json()
    except Exception as exc:
        raise GeocodeError(f"Address lookup failed: {exc}") from exc
    return [
        {"name": r["display_name"].split(",")[0], "display_name": r["display_name"],
         "lat": float(r["lat"]), "lon": float(r["lon"])}
        for r in results
    ]
