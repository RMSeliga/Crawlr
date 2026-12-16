"""The suggestion engine. Pure functions: bars + preferences in, suggestions out.

No I/O here, so it is easy to test. Three entry points:

* suggest_crawls: up to 3 crawls of N bars where every walk between stops is at
  most X minutes, ranked by how well the bars fit the preferences.
* suggest_swaps: bars that could replace one stop and keep the crawl valid.
* clusters: groups of bars within X minutes of each other (for the map).

Walking times in here are straight-line estimates (see geo.estimate_walk_min);
the builder replaces them with real routed times once a crawl is opened.

Scoring (all 0-1; weights are first guesses to tune on real data):
  bar score   = 0.7 x vibe match + 0.3 x data confidence     (unknown = neutral)
  route score = mean bar score - 0.60 x stops missing from the vibe split / stops
                - 0.15 x mean walk / max walk - 0.10 x backtracking
                - 0.05 x share of bars with unknown hours - start/end distance terms
The walk term is deliberately small: inside the max walk, a better-matching bar
should beat a closer one.
"""
from __future__ import annotations

import itertools
import math
from collections import defaultdict
from datetime import date as _date
from typing import Iterable, Optional

from .geo import estimate_walk_min, format_hhmm, haversine_m, in_polygon, parse_hhmm
from .hours import open_status
from .models import Bar, EndLeg, Place, Prefs, Stop, Suggestion, SwapOption
from . import config

BEAM_WIDTH = 4  # partial crawls kept per starting bar
BRANCHING = 6  # next bars tried from each partial crawl
MAX_STARTS = 150
MAX_REORDER_STOPS = 7  # try every order of the chosen bars up to this many stops
REORDER_TOP = 12  # ...for this many of the best candidates

W_VIBE, W_CONF = 0.7, 0.3
W_WALK, W_BACKTRACK, W_UNKNOWN_HOURS = 0.15, 0.10, 0.05
W_MIX = 0.60  # x stops missing from the chosen vibe split / stops
W_FROM_START = 0.15  # per (walk to first bar / max walk)
UNKNOWN_CONFIDENCE = 0.7

# Kinds that feel alike, for "swap for something similar".
KIND_FAMILIES = [
    {"pub", "craft_beer", "bar_grill", "sports_bar", "dive_bar", "bar"},
    {"cocktail_bar", "lounge", "wine_bar"},
    {"nightclub", "lgbtq_bar"},
]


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
    must = set(prefs.must_include)
    if prefs.kinds:
        wanted = set(prefs.kinds)
        bars = [b for b in bars if b.kind in wanted or b.id in must]
    if prefs.exclude:
        out = set(prefs.exclude) - must
        bars = [b for b in bars if b.id not in out]
    if prefs.area_polygon:
        bars = [b for b in bars if b.id in must or in_polygon(b.lat, b.lon, prefs.area_polygon)]
    elif prefs.area_lat is not None and prefs.area_lon is not None:
        r = prefs.area_radius_m
        bars = [b for b in bars if b.id in must or haversine_m(prefs.area_lat, prefs.area_lon, b.lat, b.lon) <= r]
    return bars


def _weekday(prefs: Prefs) -> int:
    if prefs.date:
        try:
            return _date.fromisoformat(prefs.date).weekday()
        except ValueError:
            pass
    return _date.today().weekday()


def bar_score(bar: Bar, prefs: Prefs) -> float:
    """0-1: how well one bar fits the preferences. Unknown parts score neutral."""
    vibe = 0.5 if not prefs.vibes else (1.0 if bar.kind in prefs.vibes else 0.0)
    conf = bar.confidence if bar.confidence is not None else UNKNOWN_CONFIDENCE
    return W_VIBE * vibe + W_CONF * conf


def similarity(a: Bar, b: Bar) -> float:
    if a.kind == b.kind:
        return 1.0
    if any(a.kind in fam and b.kind in fam for fam in KIND_FAMILIES):
        return 0.5
    return 0.0


def _end_points(prefs: Prefs, end_points: Optional[list[Place]]) -> list[Place]:
    if end_points:
        return end_points
    e = prefs.end
    if e and e.lat is not None and e.lon is not None:
        return [Place(name=e.label or "your end point", lat=e.lat, lon=e.lon)]
    return []


def _nearest_end(bar: Bar, ends: list[Place]) -> tuple[Optional[Place], float]:
    best, best_w = None, math.inf
    for p in ends:
        w = estimate_walk_min(bar.lat, bar.lon, p.lat, p.lon)
        if w < best_w:
            best, best_w = p, w
    return best, best_w


def _times(walks: list[float], prefs: Prefs) -> list[tuple[int, int]]:
    """[(arrive, leave)] in minutes after midnight of the start day (may pass 1440)."""
    t = parse_hhmm(prefs.start_time)
    out = []
    for idx in range(len(walks) + 1):
        if idx:
            t += math.ceil(walks[idx - 1])
        out.append((t, t + prefs.minutes_per_stop))
        t += prefs.minutes_per_stop
    return out


def _timed_stops(path: list[Bar], walks: list[float], prefs: Prefs) -> list[Stop]:
    return [
        Stop(
            bar_id=bar.id,
            bar=bar,
            arrive_at=format_hhmm(arrive),
            leave_at=format_hhmm(leave),
            walk_min_from_prev=round(walks[idx - 1], 1) if idx else None,
        )
        for idx, (bar, (arrive, leave)) in enumerate(zip(path, _times(walks, prefs)))
    ]


class _Ctx:
    """Everything the search needs about one request, computed once."""

    def __init__(self, pool: list[Bar], prefs: Prefs, ends: list[Place]):
        self.pool = pool
        self.prefs = prefs
        self.ends = ends
        self.weekday = _weekday(prefs)
        self.score = [bar_score(b, prefs) for b in pool]
        # Stops wanted per kind from the vibe split; fractional when more kinds than stops.
        self.target = {k: share * prefs.stops for k, share in prefs.vibe_shares.items()} if prefs.vibe_shares else None
        self.has_hours = [bool(b.opening_hours) for b in pool]
        self.end_walk = [_nearest_end(b, ends)[1] if ends else 0.0 for b in pool]
        self.start_walk = (
            [estimate_walk_min(prefs.start_lat, prefs.start_lon, b.lat, b.lon) for b in pool]
            if prefs.start_lat is not None and prefs.start_lon is not None
            else None
        )

    def walk(self, i: int, j: int) -> float:
        a, b = self.pool[i], self.pool[j]
        return estimate_walk_min(a.lat, a.lon, b.lat, b.lon)

    def open_ok(self, i: int, arrive: int, leave: int) -> Optional[bool]:
        if not self.has_hours[i]:
            return None
        return open_status(self.pool[i].opening_hours, self.weekday, arrive, leave)

    def shortfall(self, order: list[int]) -> float:
        """Stops missing from the chosen vibe split, e.g. 1 when 2 pubs were wanted and 1 is in.

        Fractional targets (5 kinds at 20% on 4 stops = 0.8 each) work the same way, so the
        weights still decide which kinds get the stops when there are more kinds than stops."""
        if not self.target:
            return 0
        have: dict[str, int] = {}
        for i in order:
            have[self.pool[i].kind] = have.get(self.pool[i].kind, 0) + 1
        return sum(max(0, want - have.get(k, 0)) for k, want in self.target.items())

    def evaluate(self, order: list[int]) -> Optional[tuple[float, list[float]]]:
        """Score a full crawl in this order, or None when it breaks a hard limit."""
        p = self.prefs
        walks = [self.walk(a, b) for a, b in zip(order, order[1:])]
        if any(w > p.max_walk_min for w in walks):
            return None
        if p.max_total_walk_min is not None and sum(walks) > p.max_total_walk_min:
            return None
        if self.ends and self.end_walk[order[-1]] > p.max_walk_min:
            return None
        unknown = 0
        for i, (arrive, leave) in zip(order, _times(walks, p)):
            ok = self.open_ok(i, arrive, leave)
            if ok is False:
                return None
            unknown += ok is None
        n = len(order)
        mean_score = sum(self.score[i] for i in order) / n
        mean_walk = sum(walks) / len(walks) if walks else 0.0
        backtracks = 0
        for k in range(2, n):  # a hop that lands closer to an earlier stop than to the one just left
            if min(self.walk(order[k], order[m]) for m in range(k - 1)) < walks[k - 1]:
                backtracks += 1
        # Share of bars with unknown hours only matters when some bars do have hours.
        unknown_share = unknown / n if any(self.has_hours) else 0.0
        score = (
            mean_score
            - W_MIX * self.shortfall(order) / n
            - W_WALK * mean_walk / p.max_walk_min
            - W_BACKTRACK * (backtracks / max(1, n - 2))
            - W_UNKNOWN_HOURS * unknown_share
        )
        if self.start_walk is not None:
            score -= W_FROM_START * self.start_walk[order[0]] / max(p.max_walk_min, 1)
        if self.ends:
            score -= W_FROM_START * self.end_walk[order[-1]] / max(p.max_walk_min, 1)
        return score, walks


def _best_order(ctx: _Ctx, path: list[int]) -> Optional[tuple[float, list[int], list[float]]]:
    """Keep the path's order, or try every order of its bars when the crawl is small."""
    best = None
    orders = itertools.permutations(path) if len(path) <= MAX_REORDER_STOPS else [path]
    for order in orders:
        res = ctx.evaluate(list(order))
        if res and (best is None or res[0] > best[0]):
            best = (res[0], list(order), res[1])
    return best


# --------------------------------------------------------------------------- public API
def suggest_crawls(
    bars: list[Bar], prefs: Prefs, limit: int = 3, end_points: Optional[list[Place]] = None
) -> list[Suggestion]:
    """Up to `limit` crawls with no shared bars, each of prefs.stops bars where every
    walk between consecutive stops is at most prefs.max_walk_min (estimated).

    end_points: where the crawl may finish (e.g. all subway stations). When given,
    or when prefs.end has a lat/lon, the last bar is within the max walk of one.
    """
    pool = _filter(list(bars), prefs)
    n = prefs.stops
    if len(pool) < n:
        return []
    ends = _end_points(prefs, end_points)
    if prefs.end and not ends:
        return []  # asked to end somewhere we could not place
    ctx = _Ctx(pool, prefs, ends)
    neighbors = walk_neighbors(pool, prefs.max_walk_min)
    index = {b.id: i for i, b in enumerate(pool)}
    must = [index[m] for m in prefs.must_include if m in index]
    if len(must) < len(set(prefs.must_include)):
        return []  # a must-include bar is not in this city (or was filtered out)

    # Where does the search grow from? With an end point, grow backwards from bars
    # near it; else from the chosen start point; else from the best, densest bars.
    def seed_rank(i: int) -> float:
        return ctx.score[i] + 0.002 * min(len(neighbors[i]), 50)

    if must:
        starts = must
    elif ends:
        starts = [i for i in range(len(pool)) if ctx.end_walk[i] <= prefs.max_walk_min]
        starts.sort(key=lambda i: -seed_rank(i))
    elif ctx.start_walk is not None:
        reach = max(15.0, 2 * prefs.max_walk_min)
        near = sorted(range(len(pool)), key=lambda i: ctx.start_walk[i])
        starts = [i for i in near if ctx.start_walk[i] <= reach][:60] or near[:10]
    else:
        starts = sorted(range(len(pool)), key=lambda i: -seed_rank(i))
    starts = starts[:MAX_STARTS]

    def grow_rank(path: list[int], walk: float) -> float:
        # Partial score: bar fit, a little walk, and a nudge towards the chosen vibe split.
        j = path[-1]
        rank = ctx.score[j] - W_WALK * walk / prefs.max_walk_min
        if ctx.target:
            kind = pool[j].kind
            need = ctx.target.get(kind, 0) - sum(pool[i].kind == kind for i in path[:-1])
            rank += W_MIX * max(0.0, min(1.0, need))  # how much of a stop this kind still lacks
        return rank

    candidates: dict[frozenset, tuple[float, list[int], list[float]]] = {}
    for s in starts:
        beams: list[tuple[float, list[int]]] = [(ctx.score[s], [s])]
        for _ in range(n - 1):
            grown = []
            for acc, path in beams:
                last = path[-1]
                options = []
                for j, w in neighbors[last]:
                    if j in path:
                        continue
                    new_path = path + [j]
                    options.append((acc + grow_rank(new_path, w), new_path))
                options.sort(key=lambda t: -t[0])
                grown.extend(options[:BRANCHING])
            beams = sorted(grown, key=lambda t: -t[0])[:BEAM_WIDTH]
            if not beams:
                break
        for _, path in beams:
            if len(path) != n or not all(m in path for m in must):
                continue
            key = frozenset(path)
            if key in candidates:
                continue
            if ends and not must:
                path = path[::-1]  # grown backwards from the end
            res = ctx.evaluate(path)
            if res:
                candidates[key] = (res[0], path, res[1])

    # Polish only the front-runners: try every order of their bars.
    ranked = sorted(candidates.values(), key=lambda t: -t[0])
    polished = [_best_order(ctx, path) or (score, path, walks) for score, path, walks in ranked[:REORDER_TOP]]
    ranked = sorted(polished, key=lambda t: -t[0]) + ranked[REORDER_TOP:]
    picked: list[Suggestion] = []
    used: set[int] = set()
    for score, order, walks in ranked:
        if used.intersection(i for i in order if i not in must):
            continue
        used.update(order)
        picked.append(_to_suggestion(ctx, order, walks, score))
        if len(picked) >= limit:
            break
    return picked


def _to_suggestion(ctx: _Ctx, order: list[int], walks: list[float], score: float) -> Suggestion:
    p, pool = ctx.prefs, ctx.pool
    n = len(order)
    total = sum(walks)
    kinds = sorted({pool[i].kind for i in order})
    reasons = [f"{n} bars, longest walk about {math.ceil(max(walks))} min (your limit: {p.max_walk_min:g})"]
    if ctx.target:
        if len(ctx.target) <= n and all(abs(v - round(v)) < 1e-9 for v in ctx.target.values()):
            reasons.append(f"{n - round(ctx.shortfall(order))} of {n} stops follow your bar type split")
        else:
            reasons.append("Bar types picked to match your split as closely as the stops allow")
    elif p.vibes:
        hits = sum(pool[i].kind in p.vibes for i in order)
        reasons.append(f"{hits} of {n} match your bar types")
    reasons.append(f"About {math.ceil(total)} min of walking in total")
    reasons.append("Mix of " + ", ".join(k.replace("_", " ") for k in kinds))
    if p.area_polygon:
        reasons.append("All bars inside the area you drew")
    elif p.area_lat is not None and p.area_lon is not None:
        reasons.append(f"All bars within {p.area_radius_m / 1000:g} km of your chosen area")
    if ctx.start_walk is not None:
        reasons.append(f"First bar is about {math.ceil(ctx.start_walk[order[0]])} min from your starting point")
    with_hours = [i for i in order if ctx.has_hours[i]]
    if with_hours:
        reasons.append(f"Opening hours checked for {len(with_hours)} of {n} bars")
    end_leg = None
    if ctx.ends:
        place, w = _nearest_end(pool[order[-1]], ctx.ends)
        end_leg = EndLeg(name=place.name, lat=place.lat, lon=place.lon, walk_min=round(w, 1))
        reasons.append(f"Ends about {math.ceil(w)} min from {place.name}")
    return Suggestion(
        stops=_timed_stops([pool[i] for i in order], walks, p),
        total_walk_min=round(total, 1),
        score=round(100 * score, 1),
        reasons=reasons,
        end_leg=end_leg,
    )


def suggest_swaps(
    stops: list[Stop],
    index: int,
    bars: list[Bar],
    prefs: Prefs,
    end_points: Optional[list[Place]] = None,
    limit: int = 60,
) -> list[SwapOption]:
    """Bars that could replace stops[index], best match first.

    A bar "fits" when it is within the max walk of the stops before and after it
    (and of the end point, for the last stop) and is not known to be closed at that
    stop's time. Near misses (up to 1.5 x the max walk) are returned too, with
    fits=False, so the list is never empty without a reason.
    """
    if not 0 <= index < len(stops):
        raise IndexError("stop index out of range")
    by_id = {b.id: b for b in bars}
    crawl = [s.bar or by_id.get(s.bar_id) for s in stops]
    current = crawl[index]
    if current is None:
        return []
    prev = crawl[index - 1] if index > 0 else None
    nxt = crawl[index + 1] if index + 1 < len(crawl) else None
    ends = _end_points(prefs, end_points) if index == len(crawl) - 1 else []
    in_crawl = {s.bar_id for s in stops}
    excluded = set(prefs.exclude)
    limit_w = prefs.max_walk_min
    reach = 1.5 * limit_w
    weekday = _weekday(prefs)
    st = stops[index]
    if st.arrive_at and st.leave_at:
        arrive = parse_hhmm(st.arrive_at)
        leave = parse_hhmm(st.leave_at)
        first = parse_hhmm(stops[0].arrive_at or prefs.start_time)
        if arrive < first:  # after midnight
            arrive += 1440
        if leave < arrive:
            leave += 1440
    else:
        arrive = leave = None

    def w(a: Optional[Bar], b: Bar) -> Optional[float]:
        return estimate_walk_min(a.lat, a.lon, b.lat, b.lon) if a else None

    old_walk = (w(prev, current) or 0) + (w(nxt, current) or 0)
    out = []
    for bar in bars:
        if bar.id in in_crawl or bar.id in excluded:
            continue
        if prefs.kinds and bar.kind not in prefs.kinds:
            continue
        w_cur = estimate_walk_min(current.lat, current.lon, bar.lat, bar.lon)
        if w_cur > 2 * reach:  # cheap cut before the exact checks
            continue
        w_prev, w_next = w(prev, bar), w(nxt, bar)
        hops = [x for x in (w_prev, w_next) if x is not None]
        if ends:
            hops.append(_nearest_end(bar, ends)[1])
        if not hops:
            hops = [w_cur]
        if max(hops) > reach:
            continue
        status = open_status(bar.opening_hours, weekday, arrive, leave) if arrive is not None else None
        fits = max(hops) <= limit_w and status is not False
        match = 0.5 * similarity(current, bar) + 0.5 * bar_score(bar, prefs)
        out.append(
            SwapOption(
                bar=bar,
                match=round(100 * match, 1),
                fits=fits,
                walk_from_current_min=round(w_cur, 1),
                walk_from_prev_min=round(w_prev, 1) if w_prev is not None else None,
                walk_to_next_min=round(w_next, 1) if w_next is not None else None,
                added_walk_min=round((w_prev or 0) + (w_next or 0) - old_walk, 1),
                open_status=status,
            )
        )
    # Bars that fit first, then by match, then by closeness to the current bar.
    out.sort(key=lambda o: (not o.fits, -o.match, o.walk_from_current_min))
    return out[:limit]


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
