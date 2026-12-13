"""A small reader for OpenStreetMap-style opening_hours text.

It understands the forms bars use most:
    "24/7"
    "16:00-02:00"
    "Mo-Th 16:00-01:00; Fr,Sa 16:00-02:30; Su off"
    "Mo-Fr 11:30-14:30,17:00-23:00"
Anything else (public-holiday rules, months, comments) makes the whole text
"unknown", so the planner treats the bar as neutral instead of guessing.

Times are minutes after midnight of the crawl's start day; 25:30 means 01:30 the
next morning.
"""
from __future__ import annotations

import re
from typing import Optional

DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
_DAY_RE = re.compile(r"^(Mo|Tu|We|Th|Fr|Sa|Su)(?:-(Mo|Tu|We|Th|Fr|Sa|Su))?$")
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})\+?$")


def _days(spec: str) -> Optional[set[int]]:
    out: set[int] = set()
    for part in spec.split(","):
        m = _DAY_RE.match(part.strip())
        if not m:
            return None
        a = DAYS.index(m.group(1))
        b = DAYS.index(m.group(2)) if m.group(2) else a
        i = a
        while True:
            out.add(i)
            if i == b:
                break
            i = (i + 1) % 7
    return out


def _times(spec: str) -> Optional[list[tuple[int, int]]]:
    spans = []
    for part in spec.split(","):
        m = _TIME_RE.match(part.strip())
        if not m:
            return None
        start = int(m.group(1)) * 60 + int(m.group(2))
        end = int(m.group(3)) * 60 + int(m.group(4))
        if end <= start:  # runs past midnight
            end += 24 * 60
        spans.append((start, end))
    return spans


def weekly_spans(text: Optional[str]) -> Optional[dict[int, list[tuple[int, int]]]]:
    """{weekday 0=Mon: [(open, close), ...]} or None when the text is missing or not understood."""
    if not text or not text.strip():
        return None
    text = text.strip()
    if text == "24/7":
        return {d: [(0, 24 * 60)] for d in range(7)}
    week: dict[int, list[tuple[int, int]]] = {}
    for rule in text.split(";"):
        rule = rule.strip()
        if not rule:
            continue
        tokens = rule.split(None, 1)
        if _days(tokens[0]) is not None:
            days = _days(tokens[0])
            rest = tokens[1].strip() if len(tokens) > 1 else ""
        else:
            days = set(range(7))
            rest = rule
        if rest in ("off", "closed"):
            for d in days:
                week[d] = []
            continue
        spans = _times(rest)
        if spans is None:
            return None
        for d in days:  # later rules override earlier ones, as in OSM
            week[d] = list(spans)
    return week


def open_status(text: Optional[str], weekday: int, start_min: float, end_min: float) -> Optional[bool]:
    """Is the bar open for the whole visit [start_min, end_min) on the crawl starting on weekday?

    True / False when the hours are understood, None when unknown.
    The visit may run past midnight (start_min >= 1440 means the next day).
    """
    week = weekly_spans(text)
    if week is None:
        return None
    spans = []
    for offset in (-1, 0, 1):  # yesterday's late spans, today's, tomorrow's
        day = (weekday + offset) % 7
        spans += [(a + offset * 1440, b + offset * 1440) for a, b in week.get(day, [])]
    spans.sort()
    merged: list[list[int]] = []
    for a, b in spans:  # join back-to-back spans, e.g. 24/7 across midnight
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return any(a <= start_min and end_min <= b for a, b in merged)
