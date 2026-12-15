"""A crawl as a calendar file (iCalendar, RFC 5545), for "Add to calendar".

Times are written as floating local times (no time zone): 20:00 on the crawl's date
means 20:00 wherever the calendar is, which is what friends in the crawl's city want.
Crawlr doesn't know a city's time zone, and a wrong zone would be worse than none.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from .geo import parse_hhmm
from .models import Crawl

DEFAULT_LENGTH_MIN = 180  # a crawl with no stop times yet


def crawl_window(crawl: Crawl) -> tuple[datetime, datetime]:
    """When the crawl starts and ends, as naive local datetimes. Needs ``crawl.date``.

    Stop times are clock times, so the crawl ends at the last stop's leave time; when
    that is earlier on the clock than the start, the crawl ran past midnight.
    """
    if not crawl.date:
        raise ValueError("The crawl has no date")
    start_min = parse_hhmm(crawl.start_time or "20:00")
    start = datetime.combine(date.fromisoformat(crawl.date), datetime.min.time()) + timedelta(minutes=start_min)
    length = 0
    clock = start_min
    for s in crawl.stops:  # walk the stops so several midnight crossings can't confuse it
        for t in (s.arrive_at, s.leave_at):
            if t:
                length += (parse_hhmm(t) - clock) % 1440
                clock = parse_hhmm(t)
    return start, start + timedelta(minutes=length or DEFAULT_LENGTH_MIN)


def _escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\n").replace("\n", "\\n"))


def _fold(line: str) -> str:
    """Lines longer than 75 octets continue on the next line after a space (RFC 5545 3.1)."""
    out, cur = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > (75 if not out else 74):
            out.append(cur.decode("utf-8"))
            cur = b""
        cur += b
    out.append(cur.decode("utf-8"))
    return "\r\n ".join(out)


def _stamp(dt: datetime) -> str:
    return dt.strftime("%Y%m%dT%H%M%S")


def filename(crawl: Crawl) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (crawl.title or "bar crawl").lower()).strip("-")[:40]
    return f"{slug or 'bar-crawl'}.ics"


def crawl_ics(crawl: Crawl, url: str, uid: str, now: datetime | None = None) -> str:
    """One VEVENT for the whole crawl: where it starts, and every stop in the notes."""
    start, end = crawl_window(crawl)
    now = now or datetime.now(timezone.utc)
    first = crawl.stops[0].bar if crawl.stops and crawl.stops[0].bar else None
    lines_out = []
    for i, s in enumerate(crawl.stops):
        name = s.bar.name if s.bar else s.bar_id
        where = f", {s.bar.address}" if s.bar and s.bar.address else ""
        when = f"{s.arrive_at} " if s.arrive_at else ""
        lines_out.append(f"{i + 1}. {when}{name}{where}")
    notes = "\n".join(lines_out + ["", f"Crawl page (RSVP, votes, live map): {url}"])
    props = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Crawlr//Bar crawl//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{_stamp(now.astimezone(timezone.utc))}Z",
        f"DTSTART:{_stamp(start)}",
        f"DTEND:{_stamp(end)}",
        f"SUMMARY:{_escape(crawl.title or 'Bar crawl')}",
        f"DESCRIPTION:{_escape(notes)}",
        f"URL:{url}",
    ]
    if first:
        place = first.name + (f", {first.address}" if first.address else "")
        props += [f"LOCATION:{_escape(place)}", f"GEO:{first.lat:.6f};{first.lon:.6f}"]
    props += ["END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_fold(p) for p in props) + "\r\n"
