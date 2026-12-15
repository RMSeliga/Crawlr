"""Per-address rate limits on the public endpoints.

Every request to the API or a share page is matched against RULES (first match wins)
and charged to a token bucket for the caller's address: a bucket holds ``limit``
requests and refills at ``limit`` per ``window_s`` seconds, so short bursts are fine
and a steady flood gets 429 Too Many Requests. Some rules also have an ``overall``
bucket shared by everyone, for outside services with a usage policy for the whole app
(the free geocoder asks for at most one request a second) and for slow jobs.

Limits are generous for people: friends on the same bar Wi-Fi share one address, and
the shared page polls every 20 seconds. Static files are never limited.
"""
from __future__ import annotations

import ipaddress
import math
import re
import threading
import time
from dataclasses import dataclass
from typing import Optional

from starlette.requests import Request


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: re.Pattern
    methods: Optional[frozenset[str]]  # None = any method
    limit: int  # requests per window, per address
    window_s: float = 60
    overall: Optional[int] = None  # requests per window from everyone together

    def matches(self, method: str, path: str) -> bool:
        return (self.methods is None or method in self.methods) and bool(self.pattern.fullmatch(path))


def _rule(name, pattern, methods, limit, window_s=60, overall=None) -> Rule:
    return Rule(name, re.compile(pattern), frozenset(methods) if methods else None, limit, window_s, overall)


WRITE = ("POST", "PUT", "PATCH", "DELETE")

RULES: list[Rule] = [
    # Calls the free geocoder (Nominatim), which allows one request a second in all.
    _rule("geocode", r"/api/cities/search|/api/cities/[^/]+/geocode", ["GET"], 30, overall=60),
    # Pulls a whole city's bars from Overture: slow and heavy.
    _rule("city_load", r"/api/cities/load", ["POST"], 10, window_s=600, overall=60),
    # New crawls and share links: each one is a row in the database.
    _rule("create", r"/api/crawls|/api/crawls/[^/]+/share", ["POST"], 20),
    # Work that costs CPU or outside calls: planning, walking routes, map data, images.
    _rule("compute",
          r"/api/(suggest|swaps|route|map/roads)|/api/cities/[^/]+/(overview|stations|clusters)"
          r"|/api/shared/[^/]+/bars|/c/[^/]+/(preview\.png|crawl\.ics)", None, 60),
    _rule("write", r"/api/.*", WRITE, 120),
    _rule("read", r"/api/.*|/c/.*", None, 600),
]


# Never limited: the host's health check calls this every few seconds.
EXEMPT = frozenset({"/api/health"})


def client_key(request: Request) -> str:
    """The caller's address. On a host whose proxy sets X-Real-IP (CRAWLR_TRUST_X_REAL_IP,
    e.g. Railway) it comes from that header. Behind the Cloudflare tunnel every request
    arrives from this computer, so there it comes from Cloudflare's header. X-Forwarded-For
    is never used: callers can add their own entries to it. IPv6 addresses count by their
    /64 network, since one device can use many of them."""
    from . import config

    host = request.client.host if request.client else ""
    real = request.headers.get("x-real-ip", "").strip() if config.TRUST_X_REAL_IP else ""
    if real:
        host = real
    elif host in ("127.0.0.1", "::1", "localhost", "testclient"):
        host = request.headers.get("cf-connecting-ip") or host
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    if ip.version == 6:
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


class RateLimiter:
    MAX_KEYS = 50_000  # forget refilled buckets beyond this many addresses

    def __init__(self, rules: list[Rule] = RULES, enabled: bool = True) -> None:
        self.rules = rules
        self.enabled = enabled
        self._buckets: dict[tuple[str, str], tuple[float, float]] = {}  # key -> (tokens, at)
        self._lock = threading.Lock()

    def rule_for(self, method: str, path: str) -> Optional[Rule]:
        if path in EXEMPT:
            return None
        return next((r for r in self.rules if r.matches(method, path)), None)

    def _take(self, key: tuple[str, str], limit: int, window_s: float, now: float) -> float:
        """Spend one token; returns 0 if allowed, else seconds until a token is back."""
        rate = limit / window_s
        tokens, at = self._buckets.get(key, (float(limit), now))
        tokens = min(float(limit), tokens + (now - at) * rate)
        if tokens < 1:
            self._buckets[key] = (tokens, now)
            return (1 - tokens) / rate
        self._buckets[key] = (tokens - 1, now)
        return 0.0

    def check(self, method: str, path: str, client: str) -> tuple[Optional[Rule], float]:
        """(rule, retry_after): retry_after is 0 when the request may go ahead."""
        rule = self.rule_for(method, path)
        if not self.enabled or rule is None:
            return rule, 0.0
        now = time.monotonic()
        with self._lock:
            if len(self._buckets) > self.MAX_KEYS:
                self._forget_idle(now)
            if rule.overall is not None:
                # Peek at the shared bucket first, so one client's refusals don't drain it.
                tokens, at = self._buckets.get((rule.name, "*"), (float(rule.overall), now))
                if min(float(rule.overall), tokens + (now - at) * rule.overall / rule.window_s) < 1:
                    return rule, self._take((rule.name, "*"), rule.overall, rule.window_s, now)
            wait = self._take((rule.name, client), rule.limit, rule.window_s, now)
            if wait == 0 and rule.overall is not None:
                wait = self._take((rule.name, "*"), rule.overall, rule.window_s, now)
            return rule, wait

    def _forget_idle(self, now: float) -> None:
        windows = {r.name: (r.limit, r.window_s) for r in self.rules}
        for key, (tokens, at) in list(self._buckets.items()):
            limit, window = windows.get(key[0], (1, 0))
            if key[1] != "*" and tokens + (now - at) * limit / max(window, 1e-9) >= limit:
                del self._buckets[key]  # full again: same as never seen

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


def retry_message(wait_s: float) -> tuple[str, int]:
    secs = max(1, math.ceil(wait_s))
    if secs >= 90:
        when = f"{math.ceil(secs / 60)} minutes"
    else:
        when = f"{secs} second{'s' if secs != 1 else ''}"
    return f"Too many requests from your network. Try again in {when}.", secs
