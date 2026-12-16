"""Bars from OpenStreetMap via the Overpass API.

Note: the public overpass-api.de instance refuses queries from some networks
(our development machine got "permanently banned" on 2026-12-13), so this is not the
default. Point CRAWLR_OVERPASS_URL at a working or self-hosted instance to use it.
"""
from __future__ import annotations

import os

import httpx

from .. import config
from ..models import Bar, BBox
from .base import BarProviderError

OVERPASS_URL = os.environ.get("CRAWLR_OVERPASS_URL", "https://overpass-api.de/api/interpreter")
AMENITIES = ("bar", "pub", "nightclub", "biergarten")
KIND_MAP = {"bar": "bar", "pub": "pub", "nightclub": "nightclub", "biergarten": "craft_beer"}


class OverpassProvider:
    name = "overpass"

    def fetch_bars(self, bbox: BBox) -> list[Bar]:
        box = f"{bbox.south},{bbox.west},{bbox.north},{bbox.east}"
        query = (
            f"[out:json][timeout:90];"
            f'nwr["amenity"~"^({"|".join(AMENITIES)})$"]({box});'
            f"out center tags;"
        )
        try:
            resp = httpx.post(
                OVERPASS_URL,
                data={"data": query},
                headers={"User-Agent": config.USER_AGENT},
                timeout=120,
            )
            payload = resp.json()
        except Exception as exc:
            raise BarProviderError(f"Overpass request failed: {exc}") from exc
        if "error" in payload or "elements" not in payload:
            raise BarProviderError(f"Overpass refused the query: {payload.get('error', payload)}")

        bars = []
        for el in payload["elements"]:
            tags = el.get("tags", {})
            name = tags.get("name")
            lat = el.get("lat", el.get("center", {}).get("lat"))
            lon = el.get("lon", el.get("center", {}).get("lon"))
            if not name or lat is None or lon is None:
                continue
            street = " ".join(filter(None, [tags.get("addr:housenumber"), tags.get("addr:street")]))
            bars.append(
                Bar(
                    id=f"osm:{el['type']}/{el['id']}",
                    name=name,
                    lat=lat,
                    lon=lon,
                    kind=KIND_MAP.get(tags.get("amenity", ""), "bar"),
                    address=street or None,
                    website=tags.get("website") or tags.get("contact:website"),
                    phone=tags.get("phone") or tags.get("contact:phone"),
                    opening_hours=tags.get("opening_hours"),
                    source="osm",
                )
            )
        return bars
