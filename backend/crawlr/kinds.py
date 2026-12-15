"""Bar kinds: folding old kinds together and sorting generic bars by their names.

Overture tags many bars as plain "bar" with no sub-type. Where the name gives a
clear clue ("... Tavern", "... Bar & Grill", "... Lounge"), the bar moves to that
kind. The rest stay "bar", shown in the app as "Local bar".
"""
from __future__ import annotations

import re

# Older kinds folded into one, so bars cached or saved before the merge still match.
KIND_ALIASES = {"beer_bar": "craft_beer", "brewery": "craft_beer"}

# First match wins, so the more specific clues come first.
NAME_CLUES: list[tuple[str, re.Pattern]] = [
    (kind, re.compile(rx, re.I))
    for kind, rx in [
        ("nightclub", r"night ?club|nightlife|\bdisco"),
        ("lounge", r"lounge|\bktv\b|karaoke|hookah|shisha"),
        ("sports_bar", r"\bsports?\b"),
        ("craft_beer", r"brew|\bbier|\bbeer"),
        ("cocktail_bar", r"cocktail|\btiki\b|speakeasy|mezcal"),
        ("wine_bar", r"\bwine|\bvino\b|enoteca"),
        ("pub", r"\bpub\b|tavern|tap ?house|\btap\b|\binn\b|\barms\b|ale ?house|\bales?\b"),
        ("bar_grill", r"grill|kitchen|eatery|restaurant|bistro|diner|\bwings?\b|burger|taco|pizz|cantina"
                      r"|izakaya|bbq|smokehouse|steak"),
    ]
]


def normalize_kind(kind: str) -> str:
    return KIND_ALIASES.get(kind, kind)


def refine_kind(kind: str, name: str) -> str:
    """The kind to use for a bar: generic "bar" moves to a clearer kind when its name says so."""
    kind = normalize_kind(kind)
    if kind != "bar":
        return kind
    for clue_kind, rx in NAME_CLUES:
        if rx.search(name or ""):
            return clue_kind
    return kind
