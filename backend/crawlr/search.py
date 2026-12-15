"""Find bars by name, for the "build your own crawl" flow where people already know
which bars they want.

Matching ignores case, accents and punctuation ("Bar Raval" finds "Bar Raval",
"bar-raval" and "BAR RAVAL"; "cafe" finds "Café"), and "&" reads as "and". A
leading "the" is optional on both sides. Results are ranked by how well the name
matches, then by distance from a point when one is given (the last bar added, so
the nearest of several same-named bars comes first), then by name.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from typing import Iterable, Optional

from .geo import haversine_m
from .models import Bar

_STOPWORDS = {"the", "a", "le", "la", "el"}

# Lower is better.
EXACT, PREFIX, WORD_PREFIXES, SUBSTRING, CLOSE_SPELLING, ADDRESS = range(6)


def fold(text: str) -> str:
    """Lowercase, no accents, "&" as "and", punctuation as spaces, one space between words."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace("&", " and ").replace("'", "").replace("’", "")
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text).split())


def _words(folded: str) -> list[str]:
    words = folded.split()
    rest = [w for w in words if w not in _STOPWORDS]
    return rest or words


def match_rank(query: str, bar: Bar) -> Optional[int]:
    """How well `query` matches `bar` (see the constants above), or None for no match."""
    q = fold(query)
    if not q:
        return None
    name = fold(bar.name)
    q_core, name_core = " ".join(_words(q)), " ".join(_words(name))
    if q in (name, name_core) or q_core == name_core:
        return EXACT
    if name.startswith(q) or name_core.startswith(q_core):
        return PREFIX
    q_words, name_words = _words(q), name.split()
    if all(any(nw.startswith(qw) for nw in name_words) for qw in q_words):
        return WORD_PREFIXES
    if q_core in name:
        return SUBSTRING
    # One slip per word is forgiven for words of four letters or more ("dakotta" finds "Dakota").
    if all(
        any(nw.startswith(qw) for nw in name_words)
        or (len(qw) >= 4 and difflib.get_close_matches(qw, name_words, n=1, cutoff=0.8))
        for qw in q_words
    ):
        return CLOSE_SPELLING
    address = fold(bar.address or "")
    if address and all(qw in f"{name} {address}" for qw in q_words):
        return ADDRESS
    return None


def search_bars(
    bars: Iterable[Bar],
    query: str,
    *,
    near: Optional[tuple[float, float]] = None,
    limit: int = 20,
    exclude: Iterable[str] = (),
) -> list[tuple[Bar, int, Optional[float]]]:
    """Bars matching `query`, best first, as (bar, rank, metres from `near` or None)."""
    skip = set(exclude)
    hits = []
    for bar in bars:
        if bar.id in skip:
            continue
        rank = match_rank(query, bar)
        if rank is None:
            continue
        dist = haversine_m(near[0], near[1], bar.lat, bar.lon) if near else None
        hits.append((bar, rank, dist))
    hits.sort(key=lambda h: (h[1], h[2] if h[2] is not None else 0.0, fold(h[0].name)))
    return hits[: max(0, limit)]
