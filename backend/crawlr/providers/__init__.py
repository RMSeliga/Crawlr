"""Bar data sources. Pick one with CRAWLR_BAR_PROVIDER."""
from __future__ import annotations

from .base import BarProvider, BarProviderError
from .overpass import OverpassProvider
from .overture import OvertureProvider

PROVIDERS = {"overture": OvertureProvider, "overpass": OverpassProvider}


def get_provider(name: str) -> BarProvider:
    try:
        return PROVIDERS[name]()
    except KeyError:
        raise ValueError(f"Unknown bar provider {name!r}; choose from {sorted(PROVIDERS)}")


__all__ = ["BarProvider", "BarProviderError", "get_provider", "PROVIDERS"]
