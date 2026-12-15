"""The crawl while it happens: start and end, the drink log, rounds, live location and
the organiser's bonuses (custom trackers that stay hidden until revealed).

The organiser starts a shared crawl. That locks the attendee list (everyone who said
"I'm in"; the organiser can still add or drop people) and builds the round order.
Guests then log drinks and mark rounds as bought until the organiser ends the crawl,
after which everything is a read-only recap.

Access, on every endpoint:
  * the share slug must exist (it is random, 128 bits for new links);
  * guest actions need a guest token of an attendee of *this* crawl;
  * organiser actions need this crawl's edit token;
  * any drink or round id in the URL must belong to this crawl (and, for changes, to the
    caller), otherwise the answer is 404, so ids from other crawls reveal nothing.
"""
from __future__ import annotations

import json
import random
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .models import Crawl
from .sharing import ShareStore, _hash, _now

DrinkKind = Literal["beer", "cider", "wine", "cocktail", "shot", "soft", "water"]
DRINK_KINDS = ["beer", "cider", "wine", "cocktail", "shot", "soft", "water"]
MAX_DRINKS_PER_PERSON = 200
ROUND_MIN = 30  # about one round per 30 minutes of a stop's stay
LOCATION_MIN_INTERVAL_S = 10  # updates closer together than this are ignored
LOCATION_KEEP_H = 12  # backstop: any point older than this is deleted
MAX_BONUSES = 30
MAX_COUNTER_PER_PERSON = 100

SCHEMA = """
CREATE TABLE IF NOT EXISTS live_state (
    crawl_id TEXT PRIMARY KEY REFERENCES shares(crawl_id) ON DELETE CASCADE,
    status TEXT NOT NULL,             -- 'live' or 'ended'
    current_stop INTEGER NOT NULL DEFAULT 0,
    rounds_on INTEGER NOT NULL DEFAULT 1,
    started_at TEXT NOT NULL,
    ended_at TEXT
);
CREATE TABLE IF NOT EXISTS live_attendees (
    crawl_id TEXT NOT NULL REFERENCES shares(crawl_id) ON DELETE CASCADE,
    participant_id INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    hide_drinks INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (crawl_id, participant_id)
);
CREATE TABLE IF NOT EXISTS drinks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    crawl_id TEXT NOT NULL REFERENCES shares(crawl_id) ON DELETE CASCADE,
    participant_id INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    name TEXT,
    stop_bar_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS drinks_crawl ON drinks(crawl_id);
CREATE TABLE IF NOT EXISTS rounds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    crawl_id TEXT NOT NULL REFERENCES shares(crawl_id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    stop_bar_id TEXT,
    participant_id INTEGER REFERENCES participants(id) ON DELETE SET NULL,  -- NULL = up for grabs
    bought INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS rounds_crawl ON rounds(crawl_id);
-- Bonuses: the organiser's custom trackers. Guests only see one once it is revealed:
-- reveal = 'start' (when the crawl starts), 'stop' (when the crawl reaches stop_bar_id)
-- or 'manual' (when the organiser says so). revealed = 1 reveals it early in any mode.
CREATE TABLE IF NOT EXISTS bonuses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    crawl_id TEXT NOT NULL REFERENCES shares(crawl_id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,               -- 'counter' (tap +1 as often as it happens) or 'challenge' (once each)
    points INTEGER NOT NULL DEFAULT 1,
    stop_bar_id TEXT,                 -- only counts at this stop, and reveals there with reveal='stop'
    reveal TEXT NOT NULL DEFAULT 'start',
    revealed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bonuses_crawl ON bonuses(crawl_id);
CREATE TABLE IF NOT EXISTS bonus_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bonus_id INTEGER NOT NULL REFERENCES bonuses(id) ON DELETE CASCADE,
    crawl_id TEXT NOT NULL REFERENCES shares(crawl_id) ON DELETE CASCADE,
    participant_id INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bonus_entries_crawl ON bonus_entries(crawl_id);
-- Live location: opt-in, only the latest point per person (no trail), deleted when the
-- person stops sharing, leaves the crawl or the crawl ends, and after LOCATION_KEEP_H at most.
CREATE TABLE IF NOT EXISTS live_locations (
    crawl_id TEXT NOT NULL REFERENCES shares(crawl_id) ON DELETE CASCADE,
    participant_id INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    accuracy_m REAL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (crawl_id, participant_id)
);
"""


# --------------------------------------------------------------------------- wire shapes
class StartRequest(BaseModel):
    rounds: Optional[bool] = None  # None = use the crawl's payments setting


class RoundsOnRequest(BaseModel):
    rounds: bool = True


class StopRequest(BaseModel):
    index: int = Field(ge=0)


class DrinkRequest(BaseModel):
    kind: DrinkKind
    name: Optional[str] = Field(default=None, max_length=60)
    stop_bar_id: Optional[str] = None  # None = the current stop


class DrinkPatch(BaseModel):
    stop_bar_id: str


class MePatch(BaseModel):
    hide_drinks: bool


class AttendeePatch(BaseModel):
    attending: bool


class BoughtRequest(BaseModel):
    bought: bool = True
    cost: Optional[float] = Field(default=None, gt=0, le=100000)  # with expense tracking on: what it cost


class SwapRequest(BaseModel):
    with_round_id: int


class BonusRequest(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    kind: Literal["counter", "challenge"] = "challenge"
    points: int = Field(default=1, ge=0, le=100)
    stop_bar_id: Optional[str] = None
    reveal: Literal["start", "stop", "manual"] = "start"


class BonusPatch(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=80)
    points: Optional[int] = Field(default=None, ge=0, le=100)
    revealed: Optional[bool] = None


class LocationRequest(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    accuracy_m: Optional[float] = Field(default=None, ge=0, le=100000)


# --------------------------------------------------------------------------- rounds
def plan_rounds(stop_ids: list[str], stays_min: list[int], people: list[int]) -> list[tuple[str, int]]:
    """Who buys which round at which stop: [(stop_bar_id, participant_id)], in order.

    Everyone buys at least one round. A stop gets about one round per ``ROUND_MIN`` minutes
    of its stay, and at least one. When there are more people than those slots, the extra
    rounds go to the longest stays first. People take turns in the order given.
    """
    if not stop_ids or not people:
        return []
    slots = [max(1, round(s / ROUND_MIN)) for s in stays_min]
    total = max(sum(slots), len(people))
    extra = total - sum(slots)
    by_stay = sorted(range(len(stop_ids)), key=lambda i: (-stays_min[i], i))
    k = 0
    while extra > 0:
        slots[by_stay[k % len(by_stay)]] += 1
        extra -= 1
        k += 1
    out = []
    turn = 0
    for i, n in enumerate(slots):
        for _ in range(n):
            out.append((stop_ids[i], people[turn % len(people)]))
            turn += 1
    return out


def _stays(crawl: Crawl) -> list[int]:
    from .geo import parse_hhmm

    out = []
    for s in crawl.stops:
        if s.arrive_at and s.leave_at:
            out.append((parse_hhmm(s.leave_at) - parse_hhmm(s.arrive_at)) % 1440 or 45)
        else:
            out.append(45)
    return out


# --------------------------------------------------------------------------- helpers
# Shared by the live and payments routers. Each takes an open connection.
_stores: dict[Path, ShareStore] = {}


def open_db(get_store):
    """A connection to the app's database, with the sharing, live and payments tables."""
    from . import payments  # late import: payments builds on this module

    path = Path(get_store().path)
    if path not in _stores:
        store = ShareStore(path)  # makes the sharing tables if needed
        with store.conn() as con:
            con.executescript(SCHEMA)
            con.executescript(payments.SCHEMA)
        _stores[path] = store
    return _stores[path].conn()


def share_row(con, slug: str):
    row = con.execute("SELECT * FROM shares WHERE slug = ?", (slug,)).fetchone()
    if not row:
        raise HTTPException(404, "This crawl link doesn't exist or was turned off")
    return row


def is_organiser(row, token: str | None) -> bool:
    return bool(token) and secrets.compare_digest(_hash(token), row["edit_token_hash"])


def require_organiser(row, token: str | None) -> None:
    if not is_organiser(row, token):
        raise HTTPException(403, "Only the organiser can do that")


def me(con, row, token: str | None):
    """The caller as a participant of this crawl, with ``attending`` set, or None."""
    if not token:
        return None
    return con.execute(
        """SELECT p.*, a.participant_id IS NOT NULL AS attending, COALESCE(a.hide_drinks, 0) AS hide_drinks
           FROM participants p LEFT JOIN live_attendees a
             ON a.crawl_id = p.crawl_id AND a.participant_id = p.id
           WHERE p.crawl_id = ? AND p.guest_token_hash = ?""",
        (row["crawl_id"], _hash(token)),
    ).fetchone()


def state(con, crawl_id: str):
    return con.execute("SELECT * FROM live_state WHERE crawl_id = ?", (crawl_id,)).fetchone()


def require_live(con, crawl_id: str):
    st = state(con, crawl_id)
    if not st:
        raise HTTPException(409, "The crawl hasn't started yet")
    if st["status"] != "live":
        raise HTTPException(409, "The crawl has ended")
    return st


def require_attendee(con, row, token):
    p = me(con, row, token)
    if not p or not p["attending"]:
        raise HTTPException(403, "Only people on this crawl can do that")
    return p


def load_crawl(con, crawl_id: str) -> Crawl:
    r = con.execute("SELECT data FROM crawls WHERE id = ?", (crawl_id,)).fetchone()
    if not r:
        raise HTTPException(404, "Crawl not found")
    return Crawl(**json.loads(r["data"]))


def touch(con, crawl_id: str) -> None:
    con.execute("UPDATE shares SET updated_at = ? WHERE crawl_id = ?", (_now(), crawl_id))


def attendee_ids(con, crawl_id: str) -> list[int]:
    return [r[0] for r in con.execute(
        "SELECT participant_id FROM live_attendees WHERE crawl_id = ? ORDER BY participant_id", (crawl_id,)
    )]


def build_rounds(con, crawl_id: str, crawl: Crawl) -> None:
    """(Re)deal the rounds not bought yet, in a fresh random order of the attendees."""
    con.execute("DELETE FROM rounds WHERE crawl_id = ? AND bought = 0", (crawl_id,))
    bought = con.execute("SELECT COUNT(*) FROM rounds WHERE crawl_id = ?", (crawl_id,)).fetchone()[0]
    people = attendee_ids(con, crawl_id)
    random.shuffle(people)
    plan = plan_rounds([s.bar_id for s in crawl.stops], _stays(crawl), people)
    for seq, (bar_id, pid) in enumerate(plan[bought:], start=bought):
        con.execute(
            "INSERT INTO rounds (crawl_id, seq, stop_bar_id, participant_id) VALUES (?, ?, ?, ?)",
            (crawl_id, seq, bar_id, pid),
        )


def add_attendee(con, crawl_id: str, pid: int) -> None:
    st = state(con, crawl_id)
    _add_attendee_late(con, crawl_id, pid, bool(st and st["rounds_on"]))


def remove_attendee(con, crawl_id: str, pid: int) -> None:
    con.execute("DELETE FROM live_attendees WHERE crawl_id = ? AND participant_id = ?", (crawl_id, pid))
    con.execute("DELETE FROM live_locations WHERE crawl_id = ? AND participant_id = ?", (crawl_id, pid))
    # Their rounds not bought yet become up for grabs.
    con.execute(
        "UPDATE rounds SET participant_id = NULL WHERE crawl_id = ? AND participant_id = ? AND bought = 0",
        (crawl_id, pid),
    )


def set_rounds(con, crawl_id: str, on: bool) -> None:
    """Turn rounds on or off for a crawl that has started (no-op before it starts: the
    share's setting is used at the start). Turning them on deals the rounds."""
    con.execute("UPDATE shares SET rounds_on = ? WHERE crawl_id = ?", (int(on), crawl_id))
    try:
        st = state(con, crawl_id)
    except sqlite3.OperationalError:  # live tables not created yet: no crawl has started
        return
    if not st:
        return
    con.execute("UPDATE live_state SET rounds_on = ? WHERE crawl_id = ?", (int(on), crawl_id))
    if on and not st["rounds_on"] and st["status"] == "live":
        build_rounds(con, crawl_id, load_crawl(con, crawl_id))


# --------------------------------------------------------------------------- router
def payments_view(con, row, st, my_id, organiser) -> dict:
    from .payments import payments_view as view

    return view(con, row, st, my_id, organiser)


def build_router(get_store) -> APIRouter:
    def conn():
        return open_db(get_store)

    api = APIRouter()

    def live_view(con, row, guest_token, edit_token) -> dict:
        crawl_id = row["crawl_id"]
        st = state(con, crawl_id)
        organiser = is_organiser(row, edit_token)
        p = me(con, row, guest_token)
        base = {"status": st["status"] if st else "planned", "organiser": organiser}
        if not st:
            if organiser:  # the organiser can set bonuses up before the crawl starts
                crawl = load_crawl(con, crawl_id)
                return {**base, **bonus_view(con, crawl_id, crawl, None, None, organiser=True, names={})}
            return base
        attending = bool(p and p["attending"])
        if not (organiser or attending):
            # Someone with only the link (or who said no) sees that it's on, nothing more.
            return {**base, "attending": False}
        crawl = load_crawl(con, crawl_id)
        my_id = p["id"] if p else None
        people = con.execute(
            """SELECT p.id, p.display_name, a.hide_drinks FROM live_attendees a
               JOIN participants p ON p.id = a.participant_id
               WHERE a.crawl_id = ? ORDER BY p.display_name COLLATE NOCASE""",
            (crawl_id,),
        ).fetchall()
        names = {x["id"]: x["display_name"] for x in people}
        drinks = con.execute("SELECT * FROM drinks WHERE crawl_id = ? ORDER BY id", (crawl_id,)).fetchall()
        per_person: dict[int, int] = {}
        per_stop: dict[str, int] = {}
        by_kind: dict[str, int] = {}
        for d in drinks:
            per_person[d["participant_id"]] = per_person.get(d["participant_id"], 0) + 1
            if d["stop_bar_id"]:
                per_stop[d["stop_bar_id"]] = per_stop.get(d["stop_bar_id"], 0) + 1
            by_kind[d["kind"]] = by_kind.get(d["kind"], 0) + 1
        rounds = con.execute("SELECT * FROM rounds WHERE crawl_id = ? ORDER BY seq", (crawl_id,)).fetchall()
        locations = con.execute("SELECT * FROM live_locations WHERE crawl_id = ?", (crawl_id,)).fetchall()
        not_yet = [
            {"id": x["id"], "name": x["display_name"]}
            for x in con.execute(
                """SELECT id, display_name FROM participants WHERE crawl_id = ? AND id NOT IN
                   (SELECT participant_id FROM live_attendees WHERE crawl_id = ?) ORDER BY display_name""",
                (crawl_id, crawl_id),
            )
        ] if organiser else []
        return {
            **base,
            "attending": attending,
            "started_at": st["started_at"],
            "ended_at": st["ended_at"],
            "current_stop": min(st["current_stop"], max(len(crawl.stops) - 1, 0)),
            "rounds_on": bool(st["rounds_on"]),
            "drink_kinds": DRINK_KINDS,
            "me": {
                "id": my_id, "name": p["display_name"], "hide_drinks": bool(p["hide_drinks"]),
                "drinks": [
                    {"id": d["id"], "kind": d["kind"], "name": d["name"], "stop_bar_id": d["stop_bar_id"],
                     "at": d["created_at"]}
                    for d in drinks if d["participant_id"] == my_id
                ],
            } if attending else None,
            "people": [
                {
                    "id": x["id"], "name": x["display_name"], "me": x["id"] == my_id,
                    # A hidden count is shown only to that person.
                    "drinks": None if (x["hide_drinks"] and x["id"] != my_id) else per_person.get(x["id"], 0),
                }
                for x in people
            ],
            "others": not_yet,  # organiser only: people who said maybe/no, to add late
            "totals": {"drinks": len(drinks), "by_kind": by_kind, "by_stop": per_stop},
            "sharing_location": bool(my_id) and any(l["participant_id"] == my_id for l in locations),
            "locations": [
                {"id": l["participant_id"], "name": names.get(l["participant_id"]), "me": l["participant_id"] == my_id,
                 "lat": l["lat"], "lon": l["lon"], "accuracy_m": l["accuracy_m"], "at": l["updated_at"]}
                for l in locations if l["participant_id"] in names
            ],
            **bonus_view(con, crawl_id, crawl, st, my_id, organiser, names),
            "payments": payments_view(con, row, st, my_id, organiser),
            "rounds": [
                {"id": r["id"], "seq": r["seq"], "stop_bar_id": r["stop_bar_id"],
                 "buyer_id": r["participant_id"], "buyer": names.get(r["participant_id"]),
                 "bought": bool(r["bought"]), "mine": r["participant_id"] is not None and r["participant_id"] == my_id}
                for r in rounds
            ] if st["rounds_on"] else [],
        }

    # ---- bonuses ------------------------------------------------------------
    def is_revealed(b, st, crawl: Crawl) -> bool:
        if b["revealed"]:
            return True
        if not st:
            return False
        if b["reveal"] == "start":
            return True
        if b["reveal"] == "stop":
            ids = [s.bar_id for s in crawl.stops]
            return b["stop_bar_id"] in ids and ids.index(b["stop_bar_id"]) <= st["current_stop"]
        return False

    def bonus_view(con, crawl_id, crawl, st, my_id, organiser, names) -> dict:
        rows = con.execute("SELECT * FROM bonuses WHERE crawl_id = ? ORDER BY id", (crawl_id,)).fetchall()
        counts: dict[int, dict[int, int]] = {}
        for e in con.execute(
            "SELECT bonus_id, participant_id, COUNT(*) AS n FROM bonus_entries WHERE crawl_id = ? "
            "GROUP BY bonus_id, participant_id", (crawl_id,)
        ):
            counts.setdefault(e["bonus_id"], {})[e["participant_id"]] = e["n"]
        out, points = [], {}
        for b in rows:
            shown = is_revealed(b, st, crawl)
            per = {pid: n for pid, n in counts.get(b["id"], {}).items() if pid in names}
            if shown:
                for pid, n in per.items():
                    points[pid] = points.get(pid, 0) + n * b["points"]
            if not (shown or organiser):
                continue  # guests don't learn that a hidden bonus exists
            out.append({
                "id": b["id"], "title": b["title"], "kind": b["kind"], "points": b["points"],
                "stop_bar_id": b["stop_bar_id"], "reveal": b["reveal"], "revealed": shown,
                "mine": per.get(my_id, 0) if my_id else 0,
                "by": sorted(({"id": pid, "name": names[pid], "count": n} for pid, n in per.items()), key=lambda x: -x["count"]),
            })
        board = sorted(({"name": names[pid], "points": pts} for pid, pts in points.items()),
                       key=lambda x: (-x["points"], x["name"].lower()))
        return {"bonuses": out, "bonus_board": board}

    def own_bonus(con, row, bonus_id: int):
        b = con.execute("SELECT * FROM bonuses WHERE id = ? AND crawl_id = ?", (bonus_id, row["crawl_id"])).fetchone()
        if not b:
            raise HTTPException(404, "Bonus not found")
        return b

    def not_ended(con, crawl_id: str) -> None:
        st = state(con, crawl_id)
        if st and st["status"] == "ended":
            raise HTTPException(409, "The crawl has ended")

    def purge_old_locations(con) -> None:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=LOCATION_KEEP_H)).replace(microsecond=0).isoformat()
        con.execute("DELETE FROM live_locations WHERE updated_at < ?", (cutoff,))

    # ---- reading ------------------------------------------------------------
    @api.get("/api/shared/{slug}/live")
    def get_live(slug: str, x_guest_token: Optional[str] = Header(None), x_edit_token: Optional[str] = Header(None)):
        with conn() as con:
            purge_old_locations(con)
            return live_view(con, share_row(con, slug), x_guest_token, x_edit_token)

    # ---- organiser ------------------------------------------------------------
    @api.post("/api/shared/{slug}/live/start")
    def start(slug: str, req: StartRequest, x_edit_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            require_organiser(row, x_edit_token)
            crawl_id = row["crawl_id"]
            if state(con, crawl_id):
                raise HTTPException(409, "This crawl has already started")
            crawl = load_crawl(con, crawl_id)
            if not crawl.stops:
                raise HTTPException(400, "Add at least one stop first")
            rounds = bool(row["rounds_on"]) if req.rounds is None else req.rounds
            if rounds != bool(row["rounds_on"]):
                con.execute("UPDATE shares SET rounds_on = ? WHERE crawl_id = ?", (int(rounds), crawl_id))
            con.execute(
                "INSERT INTO live_state (crawl_id, status, rounds_on, started_at) VALUES (?, 'live', ?, ?)",
                (crawl_id, int(rounds), _now()),
            )
            for (pid,) in con.execute(
                "SELECT id FROM participants WHERE crawl_id = ? AND rsvp = 'in'", (crawl_id,)
            ).fetchall():
                con.execute("INSERT OR IGNORE INTO live_attendees (crawl_id, participant_id) VALUES (?, ?)",
                            (crawl_id, pid))
            if rounds:
                build_rounds(con, crawl_id, crawl)
            touch(con, crawl_id)
        return {"ok": True}

    @api.post("/api/shared/{slug}/live/end")
    def end(slug: str, x_edit_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            require_organiser(row, x_edit_token)
            require_live(con, row["crawl_id"])
            con.execute("UPDATE live_state SET status = 'ended', ended_at = ? WHERE crawl_id = ?",
                        (_now(), row["crawl_id"]))
            con.execute("DELETE FROM live_locations WHERE crawl_id = ?", (row["crawl_id"],))
            touch(con, row["crawl_id"])
        return {"ok": True}

    @api.post("/api/shared/{slug}/live/stop")
    def set_stop(slug: str, req: StopRequest, x_edit_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            require_organiser(row, x_edit_token)
            require_live(con, row["crawl_id"])
            crawl = load_crawl(con, row["crawl_id"])
            if req.index >= len(crawl.stops):
                raise HTTPException(400, "No such stop")
            con.execute("UPDATE live_state SET current_stop = ? WHERE crawl_id = ?", (req.index, row["crawl_id"]))
        return {"ok": True}

    @api.put("/api/shared/{slug}/live/attendees/{pid}")
    def set_attendee(slug: str, pid: int, req: AttendeePatch, x_edit_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            require_organiser(row, x_edit_token)
            require_live(con, row["crawl_id"])
            if not con.execute("SELECT 1 FROM participants WHERE id = ? AND crawl_id = ?",
                               (pid, row["crawl_id"])).fetchone():
                raise HTTPException(404, "Not on this crawl")
            if req.attending:
                add_attendee(con, row["crawl_id"], pid)
            else:
                remove_attendee(con, row["crawl_id"], pid)
            touch(con, row["crawl_id"])
        return {"ok": True}

    @api.post("/api/shared/{slug}/live/rounds/reshuffle")
    def reshuffle(slug: str, x_edit_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            require_organiser(row, x_edit_token)
            st = require_live(con, row["crawl_id"])
            if not st["rounds_on"]:
                raise HTTPException(409, "Rounds are off for this crawl")
            build_rounds(con, row["crawl_id"], load_crawl(con, row["crawl_id"]))
        return {"ok": True}

    @api.put("/api/shared/{slug}/live/rounds-on")
    def rounds_on(slug: str, req: RoundsOnRequest, x_edit_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            require_organiser(row, x_edit_token)
            require_live(con, row["crawl_id"])
            set_rounds(con, row["crawl_id"], req.rounds)
        return {"ok": True}

    # ---- guests ---------------------------------------------------------------
    @api.post("/api/shared/{slug}/live/drinks")
    def add_drink(slug: str, req: DrinkRequest, x_guest_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            p = require_attendee(con, row, x_guest_token)
            st = require_live(con, row["crawl_id"])
            crawl = load_crawl(con, row["crawl_id"])
            stop_ids = [s.bar_id for s in crawl.stops]
            if req.stop_bar_id is not None and req.stop_bar_id not in stop_ids:
                raise HTTPException(400, "That bar isn't on this crawl")
            bar_id = req.stop_bar_id or (stop_ids[min(st["current_stop"], len(stop_ids) - 1)] if stop_ids else None)
            n = con.execute("SELECT COUNT(*) FROM drinks WHERE participant_id = ?", (p["id"],)).fetchone()[0]
            if n >= MAX_DRINKS_PER_PERSON:
                raise HTTPException(429, "That's a lot of drinks. Maybe have some water?")
            name = " ".join((req.name or "").split())[:60] or None
            cur = con.execute(
                "INSERT INTO drinks (crawl_id, participant_id, kind, name, stop_bar_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (row["crawl_id"], p["id"], req.kind, name, bar_id, _now()),
            )
        return {"id": cur.lastrowid}

    def own_drink(con, row, p, drink_id: int):
        d = con.execute("SELECT * FROM drinks WHERE id = ? AND crawl_id = ? AND participant_id = ?",
                        (drink_id, row["crawl_id"], p["id"])).fetchone()
        if not d:
            raise HTTPException(404, "Drink not found")
        return d

    @api.patch("/api/shared/{slug}/live/drinks/{drink_id}")
    def move_drink(slug: str, drink_id: int, req: DrinkPatch, x_guest_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            p = require_attendee(con, row, x_guest_token)
            require_live(con, row["crawl_id"])
            own_drink(con, row, p, drink_id)
            if req.stop_bar_id not in [s.bar_id for s in load_crawl(con, row["crawl_id"]).stops]:
                raise HTTPException(400, "That bar isn't on this crawl")
            con.execute("UPDATE drinks SET stop_bar_id = ? WHERE id = ?", (req.stop_bar_id, drink_id))
        return {"ok": True}

    @api.delete("/api/shared/{slug}/live/drinks/{drink_id}")
    def delete_drink(slug: str, drink_id: int, x_guest_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            p = require_attendee(con, row, x_guest_token)
            require_live(con, row["crawl_id"])
            own_drink(con, row, p, drink_id)
            con.execute("DELETE FROM drinks WHERE id = ?", (drink_id,))
        return {"ok": True}

    @api.patch("/api/shared/{slug}/live/me")
    def patch_me(slug: str, req: MePatch, x_guest_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            p = require_attendee(con, row, x_guest_token)
            con.execute("UPDATE live_attendees SET hide_drinks = ? WHERE crawl_id = ? AND participant_id = ?",
                        (int(req.hide_drinks), row["crawl_id"], p["id"]))
        return {"ok": True}

    def crawl_round(con, row, round_id: int):
        r = con.execute("SELECT * FROM rounds WHERE id = ? AND crawl_id = ?", (round_id, row["crawl_id"])).fetchone()
        if not r:
            raise HTTPException(404, "Round not found")
        return r

    @api.put("/api/shared/{slug}/live/rounds/{round_id}/bought")
    def mark_bought(slug: str, round_id: int, req: BoughtRequest,
                    x_guest_token: Optional[str] = Header(None), x_edit_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            require_live(con, row["crawl_id"])
            r = crawl_round(con, row, round_id)
            if not is_organiser(row, x_edit_token):
                p = require_attendee(con, row, x_guest_token)
                if r["participant_id"] != p["id"]:
                    raise HTTPException(403, "Only the person buying it (or the organiser) can mark this round")
            con.execute("UPDATE rounds SET bought = ? WHERE id = ?", (int(req.bought), round_id))
            from . import payments

            if not req.bought:
                payments.clear_round_cost(con, row["crawl_id"], round_id)  # not bought after all: no price
            elif req.cost is not None:
                if not payments.expenses_on(row):
                    raise HTTPException(409, "Expense tracking is off for this crawl")
                p = me(con, row, x_guest_token)
                payments.set_round_cost(con, row["crawl_id"], r, payments.to_cents(req.cost), p["id"] if p else None)
        return {"ok": True}

    @api.post("/api/shared/{slug}/live/rounds/{round_id}/take")
    def take_round(slug: str, round_id: int, x_guest_token: Optional[str] = Header(None)):
        """Claim a round that nobody is down for (someone left)."""
        with conn() as con:
            row = share_row(con, slug)
            p = require_attendee(con, row, x_guest_token)
            require_live(con, row["crawl_id"])
            r = crawl_round(con, row, round_id)
            if r["participant_id"] is not None or r["bought"]:
                raise HTTPException(409, "Someone already has that round")
            con.execute("UPDATE rounds SET participant_id = ? WHERE id = ?", (p["id"], round_id))
        return {"ok": True}

    @api.post("/api/shared/{slug}/live/rounds/{round_id}/swap")
    def swap_round(slug: str, round_id: int, req: SwapRequest,
                   x_guest_token: Optional[str] = Header(None), x_edit_token: Optional[str] = Header(None)):
        """Swap who buys two rounds. A guest must be the buyer of one of them."""
        with conn() as con:
            row = share_row(con, slug)
            require_live(con, row["crawl_id"])
            a, b = crawl_round(con, row, round_id), crawl_round(con, row, req.with_round_id)
            if a["bought"] or b["bought"]:
                raise HTTPException(409, "That round was already bought")
            if not is_organiser(row, x_edit_token):
                p = require_attendee(con, row, x_guest_token)
                if p["id"] not in (a["participant_id"], b["participant_id"]):
                    raise HTTPException(403, "You can only swap one of your own rounds")
            con.execute("UPDATE rounds SET participant_id = ? WHERE id = ?", (b["participant_id"], a["id"]))
            con.execute("UPDATE rounds SET participant_id = ? WHERE id = ?", (a["participant_id"], b["id"]))
        return {"ok": True}

    # ---- bonuses: organiser ------------------------------------------------------
    @api.post("/api/shared/{slug}/live/bonuses")
    def create_bonus(slug: str, req: BonusRequest, x_edit_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            require_organiser(row, x_edit_token)
            not_ended(con, row["crawl_id"])
            crawl = load_crawl(con, row["crawl_id"])
            if req.stop_bar_id is not None and req.stop_bar_id not in [s.bar_id for s in crawl.stops]:
                raise HTTPException(400, "That bar isn't on this crawl")
            if req.reveal == "stop" and not req.stop_bar_id:
                raise HTTPException(400, "Pick the stop where this bonus appears")
            n = con.execute("SELECT COUNT(*) FROM bonuses WHERE crawl_id = ?", (row["crawl_id"],)).fetchone()[0]
            if n >= MAX_BONUSES:
                raise HTTPException(429, "That's plenty of bonuses for one crawl")
            cur = con.execute(
                "INSERT INTO bonuses (crawl_id, title, kind, points, stop_bar_id, reveal, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (row["crawl_id"], " ".join(req.title.split()), req.kind, req.points, req.stop_bar_id, req.reveal, _now()),
            )
        return {"id": cur.lastrowid}

    @api.patch("/api/shared/{slug}/live/bonuses/{bonus_id}")
    def patch_bonus(slug: str, bonus_id: int, req: BonusPatch, x_edit_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            require_organiser(row, x_edit_token)
            not_ended(con, row["crawl_id"])
            own_bonus(con, row, bonus_id)
            if req.title is not None:
                con.execute("UPDATE bonuses SET title = ? WHERE id = ?", (" ".join(req.title.split()), bonus_id))
            if req.points is not None:
                con.execute("UPDATE bonuses SET points = ? WHERE id = ?", (req.points, bonus_id))
            if req.revealed is not None:
                con.execute("UPDATE bonuses SET revealed = ? WHERE id = ?", (int(req.revealed), bonus_id))
        return {"ok": True}

    @api.delete("/api/shared/{slug}/live/bonuses/{bonus_id}")
    def delete_bonus(slug: str, bonus_id: int, x_edit_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            require_organiser(row, x_edit_token)
            not_ended(con, row["crawl_id"])
            own_bonus(con, row, bonus_id)
            con.execute("DELETE FROM bonuses WHERE id = ?", (bonus_id,))
        return {"ok": True}

    # ---- bonuses: everyone on the crawl ----------------------------------------
    @api.post("/api/shared/{slug}/live/bonuses/{bonus_id}/entries")
    def add_entry(slug: str, bonus_id: int, x_guest_token: Optional[str] = Header(None)):
        """+1 on a counter, or tick a challenge (once each). Self-reported."""
        with conn() as con:
            row = share_row(con, slug)
            p = require_attendee(con, row, x_guest_token)
            st = require_live(con, row["crawl_id"])
            b = own_bonus(con, row, bonus_id)
            if not is_revealed(b, st, load_crawl(con, row["crawl_id"])):
                raise HTTPException(404, "Bonus not found")  # hidden ones don't exist yet, as far as guests know
            n = con.execute("SELECT COUNT(*) FROM bonus_entries WHERE bonus_id = ? AND participant_id = ?",
                            (bonus_id, p["id"])).fetchone()[0]
            if b["kind"] == "challenge" and n:
                raise HTTPException(409, "You've already done this one")
            if n >= MAX_COUNTER_PER_PERSON:
                raise HTTPException(429, "That's the most this counter goes")
            con.execute("INSERT INTO bonus_entries (bonus_id, crawl_id, participant_id, created_at) VALUES (?, ?, ?, ?)",
                        (bonus_id, row["crawl_id"], p["id"], _now()))
        return {"ok": True}

    @api.delete("/api/shared/{slug}/live/bonuses/{bonus_id}/entries/last")
    def undo_entry(slug: str, bonus_id: int, participant_id: Optional[int] = None,
                   x_guest_token: Optional[str] = Header(None), x_edit_token: Optional[str] = Header(None)):
        """Undo the latest entry: a guest undoes their own; the organiser can undo anyone's."""
        with conn() as con:
            row = share_row(con, slug)
            require_live(con, row["crawl_id"])
            own_bonus(con, row, bonus_id)
            if is_organiser(row, x_edit_token) and participant_id is not None:
                pid = participant_id
            else:
                pid = require_attendee(con, row, x_guest_token)["id"]
            e = con.execute(
                "SELECT id FROM bonus_entries WHERE bonus_id = ? AND crawl_id = ? AND participant_id = ? ORDER BY id DESC LIMIT 1",
                (bonus_id, row["crawl_id"], pid),
            ).fetchone()
            if not e:
                raise HTTPException(404, "Nothing to undo")
            con.execute("DELETE FROM bonus_entries WHERE id = ?", (e["id"],))
        return {"ok": True}

    # ---- live location ----------------------------------------------------------
    @api.put("/api/shared/{slug}/live/location")
    def put_location(slug: str, req: LocationRequest, x_guest_token: Optional[str] = Header(None)):
        """Share (or update) where I am. Only the latest point is kept."""
        with conn() as con:
            row = share_row(con, slug)
            p = require_attendee(con, row, x_guest_token)
            require_live(con, row["crawl_id"])
            prev = con.execute("SELECT updated_at FROM live_locations WHERE crawl_id = ? AND participant_id = ?",
                               (row["crawl_id"], p["id"])).fetchone()
            now = datetime.now(timezone.utc).replace(microsecond=0)
            if prev and (now - datetime.fromisoformat(prev["updated_at"])).total_seconds() < LOCATION_MIN_INTERVAL_S:
                return {"ok": True, "stored": False}
            con.execute(
                """INSERT INTO live_locations (crawl_id, participant_id, lat, lon, accuracy_m, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT (crawl_id, participant_id) DO UPDATE SET
                     lat = excluded.lat, lon = excluded.lon, accuracy_m = excluded.accuracy_m,
                     updated_at = excluded.updated_at""",
                (row["crawl_id"], p["id"], round(req.lat, 6), round(req.lon, 6),
                 round(req.accuracy_m) if req.accuracy_m is not None else None, now.isoformat()),
            )
        return {"ok": True, "stored": True}

    @api.delete("/api/shared/{slug}/live/location")
    def delete_location(slug: str, x_guest_token: Optional[str] = Header(None)):
        """Stop sharing: my point is deleted right away. Works after the crawl too."""
        with conn() as con:
            row = share_row(con, slug)
            p = me(con, row, x_guest_token)
            if not p:
                raise HTTPException(403, "Only people on this crawl can do that")
            con.execute("DELETE FROM live_locations WHERE crawl_id = ? AND participant_id = ?",
                        (row["crawl_id"], p["id"]))
        return {"ok": True}

    return api


def on_rsvp(con, crawl_id: str, participant_id: int, rsvp: str) -> None:
    """Called by sharing when someone RSVPs. While a crawl is live, "I'm in" joins it
    (and takes a round); the organiser can still remove people."""
    try:
        st = con.execute("SELECT status, rounds_on FROM live_state WHERE crawl_id = ?", (crawl_id,)).fetchone()
    except Exception:  # live tables not created yet: no crawl has started
        return
    if not st or st["status"] != "live" or rsvp != "in":
        return
    _add_attendee_late(con, crawl_id, participant_id, bool(st["rounds_on"]))


def _add_attendee_late(con, crawl_id: str, pid: int, rounds_on: bool) -> None:
    cur = con.execute("INSERT OR IGNORE INTO live_attendees (crawl_id, participant_id) VALUES (?, ?)",
                      (crawl_id, pid))
    if not (cur.rowcount and rounds_on):
        return
    open_round = con.execute(
        "SELECT id FROM rounds WHERE crawl_id = ? AND participant_id IS NULL AND bought = 0 ORDER BY seq LIMIT 1",
        (crawl_id,),
    ).fetchone()
    if open_round:
        con.execute("UPDATE rounds SET participant_id = ? WHERE id = ?", (pid, open_round[0]))
        return
    r = con.execute("SELECT data FROM crawls WHERE id = ?", (crawl_id,)).fetchone()
    stops = Crawl(**json.loads(r["data"])).stops if r else []
    seq = con.execute("SELECT COALESCE(MAX(seq), -1) + 1 FROM rounds WHERE crawl_id = ?", (crawl_id,)).fetchone()[0]
    con.execute("INSERT INTO rounds (crawl_id, seq, stop_bar_id, participant_id) VALUES (?, ?, ?, ?)",
                (crawl_id, seq, stops[-1].bar_id if stops else None, pid))
