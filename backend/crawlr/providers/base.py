"""The interface every bar data source implements.

The app only ever talks to a BarProvider, so a richer source (Foursquare, Google,
our own curated layer) can be added later without touching the planner or the UI.
"""
from __future__ import annotations

from typing import Protocol

from ..models import Bar, BBox


class BarProviderError(RuntimeError):
    """The source could not be reached or returned something unusable."""


class BarProvider(Protocol):
    name: str

    def fetch_bars(self, bbox: BBox) -> list[Bar]:
        """Return every bar-like venue inside bbox. May be slow: callers cache."""
        ...
