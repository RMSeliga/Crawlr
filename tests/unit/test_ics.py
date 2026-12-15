"""Calendar files: crawl times, midnight, escaping and line folding."""
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from crawlr import ics  # noqa: E402
from crawlr.models import Bar, Crawl, Stop  # noqa: E402


def crawl(times, date="2026-12-19", start="20:00", **kw):
    stops = [Stop(bar_id=f"b{i}", bar=Bar(id=f"b{i}", name=f"Bar {i}", lat=43.65 + i / 1000, lon=-79.4,
                                         address=f"{i} King St, Toronto"), arrive_at=a, leave_at=l)
             for i, (a, l) in enumerate(times)]
    return Crawl(title=kw.pop("title", "Friday crawl"), date=date, start_time=start, stops=stops, **kw)


def unfold(text):
    return text.replace("\r\n ", "")


def test_window_runs_to_the_last_stop():
    start, end = ics.crawl_window(crawl([("20:00", "20:45"), ("20:50", "21:40")]))
    assert start == datetime(2026, 12, 19, 20, 0) and end == datetime(2026, 12, 19, 21, 40)


def test_window_past_midnight_ends_the_next_day():
    start, end = ics.crawl_window(crawl([("22:30", "23:30"), ("23:40", "00:40"), ("00:45", "01:30")], start="22:30"))
    assert start == datetime(2026, 12, 19, 22, 30) and end == datetime(2026, 12, 20, 1, 30)


def test_window_without_stop_times_is_three_hours():
    _, end = ics.crawl_window(crawl([(None, None)]))
    assert end == datetime(2026, 12, 19, 23, 0)


def test_needs_a_date():
    with pytest.raises(ValueError):
        ics.crawl_window(crawl([("20:00", "21:00")], date=None))


def test_dates_are_checked():
    assert crawl([], date="").date is None
    with pytest.raises(ValueError):
        crawl([], date="19/12/2026")


def test_event_fields():
    c = crawl([("20:00", "20:45"), ("20:50", "21:40")], title="Pints; then, more\\pints")
    text = ics.crawl_ics(c, url="https://crawlr.test/c/abc", uid="crawl-1@crawlr",
                         now=datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc))
    assert text.startswith("BEGIN:VCALENDAR\r\n") and text.endswith("END:VCALENDAR\r\n")
    flat = unfold(text)
    for line in ("UID:crawl-1@crawlr", "DTSTAMP:20261215T120000Z", "DTSTART:20261219T200000",
                 "DTEND:20261219T214000", r"SUMMARY:Pints\; then\, more\\pints", "URL:https://crawlr.test/c/abc",
                 "LOCATION:Bar 0\\, 0 King St\\, Toronto", "GEO:43.650000;-79.400000"):
        assert line + "\r\n" in flat, line
    assert "1. 20:00 Bar 0\\, 0 King St\\, Toronto\\n2. 20:50 Bar 1" in flat
    assert "https://crawlr.test/c/abc" in flat.split("DESCRIPTION:")[1]


def test_long_lines_fold_at_75_octets_without_splitting_characters():
    c = crawl([("20:00", "21:00")], title=("Ünïcödé crawl " * 12).strip())
    text = ics.crawl_ics(c, url="https://x", uid="u")
    for line in text.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75
    assert "SUMMARY:" + ("Ünïcödé crawl " * 12).strip() + "\r\n" in unfold(text)


def test_filename():
    assert ics.filename(crawl([], title="Friday on King St!")) == "friday-on-king-st.ics"
    assert ics.filename(crawl([], title="🍺")) == "bar-crawl.ics"
