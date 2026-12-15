"""Per-address rate limits: which rule a request falls under, buckets, and addresses."""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from crawlr import ratelimit  # noqa: E402
from crawlr.ratelimit import RateLimiter, Rule, _rule, client_key  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_rules_by_path_and_method():
    lim = RateLimiter()
    name = lambda m, p: (lim.rule_for(m, p) or SimpleNamespace(name=None)).name  # noqa: E731
    assert name("GET", "/api/cities/search") == "geocode"
    assert name("GET", "/api/cities/toronto/geocode") == "geocode"
    assert name("POST", "/api/cities/load") == "city_load"
    assert name("POST", "/api/crawls") == "create"
    assert name("POST", "/api/crawls/abc/share") == "create"
    assert name("PUT", "/api/crawls/abc") == "write"
    assert name("POST", "/api/suggest") == "compute"
    assert name("GET", "/api/map/roads") == "compute"
    assert name("GET", "/c/slug/preview.png") == "compute"
    assert name("GET", "/c/slug/crawl.ics") == "compute"
    assert name("PUT", "/api/shared/slug/votes") == "write"
    assert name("GET", "/api/shared/slug") == "read"
    assert name("GET", "/c/slug") == "read"
    assert name("GET", "/static/app.js") is None
    assert name("GET", "/") is None
    assert name("GET", "/api/health") is None


def test_bucket_allows_a_burst_then_refills(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ratelimit.time, "monotonic", clock)
    lim = RateLimiter([_rule("r", r"/x", None, 3, window_s=60)])
    assert [lim.check("GET", "/x", "a")[1] for _ in range(3)] == [0, 0, 0]
    rule, wait = lim.check("GET", "/x", "a")
    assert rule.name == "r" and 19 < wait <= 20  # one token back every 20 s
    assert lim.check("GET", "/x", "b")[1] == 0  # someone else is unaffected
    clock.t += 20
    assert lim.check("GET", "/x", "a")[1] == 0
    assert lim.check("GET", "/x", "a")[1] > 0


def test_overall_cap_is_shared_and_not_drained_by_refusals(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ratelimit.time, "monotonic", clock)
    lim = RateLimiter([_rule("r", r"/x", None, 2, window_s=60, overall=3)])
    assert lim.check("GET", "/x", "a")[1] == 0
    assert lim.check("GET", "/x", "a")[1] == 0
    for _ in range(5):  # a refused client doesn't use up everyone's allowance
        assert lim.check("GET", "/x", "a")[1] > 0
    assert lim.check("GET", "/x", "b")[1] == 0
    assert lim.check("GET", "/x", "c")[1] > 0  # the overall cap of 3 is reached


def test_disabled_limiter_allows_everything():
    lim = RateLimiter([_rule("r", r"/x", None, 1)], enabled=False)
    assert all(lim.check("GET", "/x", "a")[1] == 0 for _ in range(5))


def test_idle_buckets_are_forgotten(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ratelimit.time, "monotonic", clock)
    lim = RateLimiter([_rule("r", r"/x", None, 2)])
    lim.MAX_KEYS = 3
    for i in range(5):
        lim.check("GET", "/x", f"c{i}")
    clock.t += 120
    lim.check("GET", "/x", "new")
    assert len(lim._buckets) <= 2


def req(host, **headers):
    return SimpleNamespace(client=SimpleNamespace(host=host), headers=headers)


def test_client_key():
    assert client_key(req("203.0.113.5")) == "203.0.113.5"
    # Cloudflare's header counts only when the request came through the local tunnel.
    assert client_key(req("127.0.0.1", **{"cf-connecting-ip": "198.51.100.7"})) == "198.51.100.7"
    assert client_key(req("203.0.113.5", **{"cf-connecting-ip": "198.51.100.7"})) == "203.0.113.5"
    # IPv6 by /64 network: one phone can rotate through many addresses in it.
    assert client_key(req("2001:db8:1:2:aaaa::1")) == client_key(req("2001:db8:1:2:bbbb::9")) == "2001:db8:1:2::/64"
    assert client_key(req("::ffff:203.0.113.5")) == "203.0.113.5"


def test_message():
    assert ratelimit.retry_message(0.2) == ("Too many requests from your network. Try again in 1 second.", 1)
    msg, secs = ratelimit.retry_message(400)
    assert secs == 400 and "7 minutes" in msg


def test_rule_type():
    assert isinstance(RateLimiter().rules[0], Rule)


def test_x_real_ip_only_when_trusted(monkeypatch):
    from crawlr import config

    r = req("10.0.0.2", **{"x-real-ip": "198.51.100.9", "x-forwarded-for": "1.2.3.4"})
    monkeypatch.setattr(config, "TRUST_X_REAL_IP", False)
    assert client_key(r) == "10.0.0.2"  # off (laptop, tests): the header is ignored
    monkeypatch.setattr(config, "TRUST_X_REAL_IP", True)
    assert client_key(r) == "198.51.100.9"
    assert client_key(req("10.0.0.2", **{"x-forwarded-for": "1.2.3.4"})) == "10.0.0.2"  # never X-Forwarded-For
