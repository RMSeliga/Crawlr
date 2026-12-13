"""The suggestion engine. Pure functions: bars + preferences in, suggestions out.

No I/O here, so it is easy to test and to extend (the planning work adds
suggest_swaps and richer preferences on top of the same shapes).

Walking times in here are straight-line estimates (see geo.estimate_walk_min);
the builder replaces them with real routed times once a crawl is opened.
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Iterable

from .geo import estimate_walk_min, format_hhmm, haversine_m, parse_hhmm
from .models import Bar, Prefs, Stop, Suggestion
from . import config

BEAM_WIDTH = 4
BRANCHING = 5
MAX_STARTS = 400
SAME_KIND_PENALTY_MIN = 1.5  # treat a repeat of the previous bar's kind as 1.5 extra minutes walking


# --------------------------------------------------------------------------- helpers
def _grid_index(bars: list[Bar], cell_m: float) -> tuple[dict, float, float]:
    """Bucket bars into a lat/lon grid whose cells are about cell_m wide."""
    if not bars:
        return {}, 1.0, 1.0
    mean_lat = sum(b.lat for b in bars) / len(bars)
    dlat = cell_m / 111_320.0
    dlon = cell_m / (111_320.0 * max(math.cos(math.radians(mean_lat)), 0.01))
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, b in enumerate(bars):
        grid[(int(b.lat // dlat), int(b.lon // dlon))].append(i)
    return grid, dlat, dlon


def walk_neighbors(bars: list[Bar], max_walk_min: float) -> list[list[tuple[int, float]]]:
    """For each bar: [(other index, est. walk minutes)] within max_walk_min, nearest first."""
    max_m = max_walk_min * config.WALK_SPEED_M_PER_MIN / config.WALK_DETOUR_FACTOR  # straight-line radius
    grid, dlat, dlon = _grid_index(bars, max(max_m, 1.0))
    out: list[list[tuple[int, float]]] = []
    for i, b in enumerate(bars):
        ci, cj = int(b.lat // dlat), int(b.lon // dlon)
        found = []
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for j in grid.get((ci + di, cj + dj), ()):
                    if j == i:
                        continue
                    o = bars[j]
                    w = estimate_walk_min(b.lat, b.lon, o.lat, o.lon)
                    if w <= max_walk_min:
                        found.append((j, w))
        found.sort(key=lambda t: t[1])
        out.append(found)
    return out


def dedupe_bars(bars: Iterable[Bar], within_m: float = 60.0) -> list[Bar]:
    """Drop near-duplicates: same normalized name within within_m metres (keeps the first)."""
    kept: list[Bar] = []
    by_name: dict[str, list[Bar]] = defaultdict(list)
    for bar in bars:
        key = "".join(ch for ch in bar.name.lower() if ch.isalnum())
        if any(haversine_m(bar.lat, bar.lon, o.lat, o.lon) <= within_m for o in by_name[key]):
            continue
        by_name[key].append(bar)
        kept.append(bar)
    return kept


def _filter(bars: list[Bar], prefs: Prefs) -> list[Bar]:
    if prefs.kinds:
        wanted = set(prefs.kinds)
        bars = [b for b in bars if b.kind in wanted]
    return bars


def _timed_stops(path: list[Bar], walks: list[float], prefs: Prefs) -> list[Stop]:
    t = parse_hhmm(prefs.start_time)
    stops = []
    for idx, bar in enumerate(path):
        walk = walks[idx - 1] if idx else None
        if walk is not None:
            t += math.ceil(walk)
        stops.append(
            Stop(
                bar_id=bar.id,
                bar=bar,
                arrive_at=format_hhmm(t),
                leave_at=format_hhmm(t + prefs.minutes_per_stop),
                walk_min_from_prev=round(walk, 1) if walk is not None else None,
            )
        )
        t += prefs.minutes_per_stop
    return stops


# --------------------------------------------------------------------------- public API
def suggest_crawls(bars: list[Bar], prefs: Prefs, limit: int = 3) -> list[Suggestion]:
    """Up to `limit` non-overlapping crawls of prefs.stops bars where every walk
    between consecutive stops is at most prefs.max_walk_min (estimated)."""
    pool = _filter(list(bars), prefs)
    n = prefs.stops
    if len(pool) < n:
        return []

    neighbors = walk_neighbors(pool, prefs.max_walk_min)

    # Where may a crawl start? Near the chosen point if there is one, else anywhere
    # (densest spots first, capped so big cities stay fast).
    start_walk: dict[int, float] = {}
    if prefs.start_lat is not None and prefs.start_lon is not None:
        dists = sorted(
            (estimate_walk_min(prefs.start_lat, prefs.start_lon, b.lat, b.lon), i) for i, b in enumerate(pool)
        )
        # Start within a reasonable walk of the chosen point; if nothing is that
        # close, fall back to the nearest few bars.
        reach = max(15.0, 2 * prefs.max_walk_min)
        near = [(w, i) for w, i in dists if w <= reach][:60] or dists[:10]
        starts = [i for _, i in near]
        start_walk = {i: w for w, i in near}
    else:
        starts = sorted(range(len(pool)), key=lambda i: -len(neighbors[i]))[:MAX_STARTS]

    candidates: list[tuple[float, list[int], list[float]]] = []
    for s in starts:
        beams: list[tuple[float, list[int], list[float]]] = [(0.0, [s], [])]
        for _ in range(n - 1):
            grown = []
            for cost, path, walks in beams:
                last = path[-1]
                added = 0
                for j, w in neighbors[last]:
                    if j in path:
                        continue
                    penalty = SAME_KIND_PENALTY_MIN if pool[j].kind == pool[last].kind else 0.0
                    grown.append((cost + w + penalty, path + [j], walks + [w]))
                    added += 1
                    if added >= BRANCHING:
                        break
            beams = sorted(grown, key=lambda t: t[0])[:BEAM_WIDTH]
            if not beams:
                break
        for cost, path, walks in beams:
            if len(path) == n:
                candidates.append((cost, path, walks))

    scored = []
    for _, path, walks in candidates:
        total = sum(walks)
        if prefs.max_total_walk_min is not None and total > prefs.max_total_walk_min:
            continue
        kinds = {pool[i].kind for i in path}
        confs = [pool[i].confidence for i in path if pool[i].confidence is not None]
        mean_conf = sum(confs) / len(confs) if confs else 0.7
        from_start = start_walk.get(path[0], 0.0)
        score = 100 - total - 0.5 * max(walks) + 4 * len(kinds) + 10 * mean_conf - 1.5 * from_start
        scored.append((score, path, walks, total, kinds, from_start))
    scored.sort(key=lambda t: -t[0])

    picked: list[Suggestion] = []
    used: set[int] = set()
    for score, path, walks, total, kinds, from_start in scored:
        if used.intersection(path):
            continue
        used.update(path)
        reasons = [
            f"{n} bars, longest walk about {math.ceil(max(walks))} min (your limit: {prefs.max_walk_min:g})",
            f"About {math.ceil(total)} min of walking in total",
            "Mix of " + ", ".join(sorted(k.replace("_", " ") for k in kinds)),
        ]
        if start_walk:
            reasons.append(f"First bar is about {math.ceil(from_start)} min from your starting point")
        picked.append(
            Suggestion(
                stops=_timed_stops([pool[i] for i in path], walks, prefs),
                total_walk_min=round(total, 1),
                score=round(score, 1),
                reasons=reasons,
            )
        )
        if len(picked) >= limit:
            break
    return picked


def clusters(bars: list[Bar], max_walk_min: float, min_size: int = 3) -> list[dict]:
    """Groups of bars connected by walks of at most max_walk_min (DBSCAN-style).

    Returns [{"bar_ids": [...], "size": int, "center_lat": float, "center_lon": float}],
    biggest first. Dense downtowns can merge into one large cluster; that is expected.
    """
    neighbors = walk_neighbors(bars, max_walk_min)
    label = [-1] * len(bars)
    groups: list[list[int]] = []
    for i in range(len(bars)):
        if label[i] != -1 or len(neighbors[i]) + 1 < min_size:
            continue
        gid = len(groups)
        members = []
        queue = [i]
        label[i] = gid
        while queue:
            k = queue.pop()
            members.append(k)
            if len(neighbors[k]) + 1 < min_size:
                continue  # border point: belongs, but does not expand
            for j, _ in neighbors[k]:
                if label[j] == -1:
                    label[j] = gid
                    queue.append(j)
        groups.append(members)
    result = [
        {
            "bar_ids": [bars[k].id for k in g],
            "size": len(g),
            "center_lat": sum(bars[k].lat for k in g) / len(g),
            "center_lon": sum(bars[k].lon for k in g) / len(g),
        }
        for g in groups
        if len(g) >= min_size
    ]
    result.sort(key=lambda c: -c["size"])
    return result
