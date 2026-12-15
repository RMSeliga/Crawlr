"""Sharing a crawl with friends: public links, RSVPs, suggested stops and votes.

No accounts. Three kinds of secret, all random and stored only as SHA-256 hashes:
  * the share slug, the public link id (``/c/<slug>``), anyone with it can view;
  * the join code, a short code (``ABCD-EFGH``) friends can type on the home page
    instead of opening the link; it only ever reveals the slug, and wrong guesses
    are rate limited, so codes can't be enumerated;
  * the organiser's edit token, sent as ``X-Edit-Token``;
  * a friend's guest token, sent as ``X-Guest-Token`` and kept in their browser.

Voting styles, picked per crawl and switchable later by the organiser:
  * ``suggestion``: votes are advice; the organiser accepts or dismisses each idea.
  * ``democratic``: a suggested bar joins the route once more than half of the
    people who said "I'm in" upvote it, and a stop drops once more than half
    vote to skip it.
"""
from __future__ import annotations

import hashlib
import html
import io
import json
import logging
import secrets
import sqlite3
import threading
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from . import config, ics
from .geo import format_hhmm, haversine_m, parse_hhmm
from .models import Bar, Crawl, Stop
from .ratelimit import client_key

log = logging.getLogger(__name__)

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"

VotingMode = Literal["suggestion", "democratic"]
Rsvp = Literal["in", "maybe", "out"]

MAX_PARTICIPANTS = 100
MAX_SUGGESTIONS = 50
MAX_NAME_LEN = 30
SUGGEST_RADIUS_M = 3000  # friends can suggest bars this close to the route

SCHEMA = """
CREATE TABLE IF NOT EXISTS shares (
    crawl_id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    edit_token_hash TEXT NOT NULL,
    voting_mode TEXT NOT NULL DEFAULT 'suggestion',
    allow_suggestions INTEGER NOT NULL DEFAULT 1,
    show_attendees INTEGER NOT NULL DEFAULT 1,
    rounds_on INTEGER NOT NULL DEFAULT 1,      -- payments: take turns buying rounds
    expenses_on INTEGER NOT NULL DEFAULT 0,    -- payments: log who paid what, settle up at the end
    currency TEXT NOT NULL DEFAULT '$',
    join_code TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS participants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    crawl_id TEXT NOT NULL REFERENCES shares(crawl_id) ON DELETE CASCADE,
    display_name TEXT NOT NULL,
    guest_token_hash TEXT NOT NULL UNIQUE,
    rsvp TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS participants_crawl ON participants(crawl_id);
CREATE TABLE IF NOT EXISTS suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    crawl_id TEXT NOT NULL REFERENCES shares(crawl_id) ON DELETE CASCADE,
    participant_id INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    bar_id TEXT NOT NULL,
    bar TEXT NOT NULL,
    after_bar_id TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS suggestions_crawl ON suggestions(crawl_id);
CREATE TABLE IF NOT EXISTS votes (
    crawl_id TEXT NOT NULL REFERENCES shares(crawl_id) ON DELETE CASCADE,
    participant_id INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    value INTEGER NOT NULL,
    PRIMARY KEY (participant_id, target_type, target_id)
);
CREATE INDEX IF NOT EXISTS votes_crawl ON votes(crawl_id);
"""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> str:
    from .store import now_iso

    return now_iso()


# --------------------------------------------------------------------------- wire shapes
class ShareSettings(BaseModel):
    voting_mode: VotingMode = "suggestion"
    allow_suggestions: bool = True
    show_attendees: bool = True
    # Payments. Both can be on: then a round's price counts in the settle-up.
    rounds_on: bool = True  # deal rounds (people take turns buying) when the crawl starts
    expenses_on: bool = False  # log who paid for what during the crawl and settle up at the end
    currency: str = Field(default="$", min_length=1, max_length=4)


class ShareSettingsPatch(BaseModel):
    voting_mode: Optional[VotingMode] = None
    allow_suggestions: Optional[bool] = None
    show_attendees: Optional[bool] = None
    rounds_on: Optional[bool] = None
    expenses_on: Optional[bool] = None
    currency: Optional[str] = Field(default=None, min_length=1, max_length=4)
    rotate_link: bool = False  # new slug; the old link stops working


class ShareInfo(ShareSettings):
    crawl_id: str
    slug: str
    url: str
    join_code: Optional[str] = None
    edit_token: Optional[str] = None  # only returned when the share is created
    updated_at: str


class RsvpRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    rsvp: Rsvp


class SuggestRequest(BaseModel):
    bar_id: str
    after_bar_id: Optional[str] = None  # None = at the end


class VoteRequest(BaseModel):
    target_type: Literal["stop", "suggestion"]
    target_id: str  # a stop's bar_id, or a suggestion id
    value: Literal[-1, 0, 1]  # +1 up, -1 skip (stops only), 0 clears


# --------------------------------------------------------------------------- storage
class ShareStore:
    """Sharing tables, in the same SQLite file as the builder's crawls."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as con:
            con.executescript(SCHEMA)
            # Databases from before join codes: add the column and give every link a code.
            if "join_code" not in {r["name"] for r in con.execute("PRAGMA table_info(shares)")}:
                con.execute("ALTER TABLE shares ADD COLUMN join_code TEXT")
            # Databases from before the payments settings.
            have = {r["name"] for r in con.execute("PRAGMA table_info(shares)")}
            for col, ddl in (("rounds_on", "INTEGER NOT NULL DEFAULT 1"), ("expenses_on", "INTEGER NOT NULL DEFAULT 0"),
                             ("currency", "TEXT NOT NULL DEFAULT '$'")):
                if col not in have:
                    con.execute(f"ALTER TABLE shares ADD COLUMN {col} {ddl}")
            con.execute("CREATE UNIQUE INDEX IF NOT EXISTS shares_join_code ON shares(join_code)")
            for r in con.execute("SELECT crawl_id FROM shares WHERE join_code IS NULL").fetchall():
                set_join_code(con, r["crawl_id"])

    @contextmanager
    def conn(self):
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        try:
            yield con
            con.commit()
        finally:
            con.close()


def clean_currency(text: str) -> str:
    """The money symbol shown next to amounts, e.g. "$", "€" or "CHF"."""
    return " ".join(text.split())[:4] or "$"


def settings_of(row) -> ShareSettings:
    return ShareSettings(
        voting_mode=row["voting_mode"], allow_suggestions=bool(row["allow_suggestions"]),
        show_attendees=bool(row["show_attendees"]), rounds_on=bool(row["rounds_on"]),
        expenses_on=bool(row["expenses_on"]), currency=row["currency"],
    )


def new_slug() -> str:
    """The public link id: 128 random bits, so links can't be guessed or enumerated."""
    return secrets.token_urlsafe(16)


# No 0/O, 1/I/L: easy to read out and type. 31^8 is about 850 billion codes.
JOIN_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
JOIN_LEN = 8


def new_join_code() -> str:
    return "".join(secrets.choice(JOIN_ALPHABET) for _ in range(JOIN_LEN))


def normalize_join_code(text: str) -> str | None:
    """'abcd efgh', 'ABCD-EFGH' -> 'ABCDEFGH'; None when it can't be a code."""
    code = "".join(ch for ch in text.upper() if ch.isalnum())
    if len(code) != JOIN_LEN or any(ch not in JOIN_ALPHABET for ch in code):
        return None
    return code


def format_join_code(code: str | None) -> str | None:
    return f"{code[:4]}-{code[4:]}" if code else None


def set_join_code(con, crawl_id: str) -> None:
    for _ in range(5):
        try:
            con.execute("UPDATE shares SET join_code = ? WHERE crawl_id = ?", (new_join_code(), crawl_id))
            return
        except sqlite3.IntegrityError:  # a clash among 850 billion codes: just draw again
            continue
    raise RuntimeError("Could not make a join code")


class JoinLimiter:
    """Caps wrong join codes per client (and overall), so codes can't be guessed."""

    def __init__(self, per_client: int = 10, overall: int = 200, window_s: float = 600) -> None:
        self.per_client, self.overall, self.window = per_client, overall, window_s
        self._misses: dict[str, deque] = {}
        self._all: deque = deque()
        self._lock = threading.Lock()

    def _trim(self, q: deque, now: float) -> None:
        while q and now - q[0] > self.window:
            q.popleft()

    def blocked(self, client: str) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._misses.get(client, deque())
            self._trim(q, now)
            self._trim(self._all, now)
            return len(q) >= self.per_client or len(self._all) >= self.overall

    def miss(self, client: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._misses.setdefault(client, deque()).append(now)
            self._all.append(now)
            if len(self._misses) > 10_000:  # forget idle clients
                for key in [k for k, q in self._misses.items() if not q or now - q[-1] > self.window]:
                    del self._misses[key]

    def reset(self) -> None:
        with self._lock:
            self._misses.clear()
            self._all.clear()


JOIN_LIMITER = JoinLimiter()


def can_read_crawl(db_path: Path, crawl_id: str, edit_token: str | None) -> bool:
    """Whether the builder may read a crawl by id. A crawl that has a share link is the
    organiser's: it needs the edit token. Friends go through the share link instead."""
    with ShareStore(db_path).conn() as con:
        row = con.execute("SELECT edit_token_hash FROM shares WHERE crawl_id = ?", (crawl_id,)).fetchone()
    if not row:
        return True
    return bool(edit_token) and secrets.compare_digest(_hash(edit_token), row["edit_token_hash"])


# --------------------------------------------------------------------------- schedule
def reschedule(crawl: Crawl, walking_router) -> Crawl:
    """Recompute walking legs and arrive/leave times after stops change.

    Each stop keeps how long people stay there; times flow from the start time.
    """
    stays = []
    for s in crawl.stops:
        if s.arrive_at and s.leave_at:
            stays.append((parse_hhmm(s.leave_at) - parse_hhmm(s.arrive_at)) % 1440 or 45)
        else:
            stays.append(45)
    points = [(s.bar.lat, s.bar.lon) for s in crawl.stops if s.bar]
    legs = walking_router.route(points).legs if len(points) > 1 else []
    t = parse_hhmm(crawl.start_time or "20:00")
    stops = []
    for i, s in enumerate(crawl.stops):
        walk = legs[i - 1].walk_min if i > 0 and i - 1 < len(legs) else None
        if walk is not None:
            t += -(-walk // 1)  # whole minutes, rounded up, as the builder does
        arrive = t
        t += stays[i]
        stops.append(s.model_copy(update={
            "arrive_at": format_hhmm(arrive), "leave_at": format_hhmm(t), "walk_min_from_prev": walk,
        }))
    total = round(sum(leg.walk_min for leg in legs), 1) if legs else 0
    return crawl.model_copy(update={"stops": stops, "total_walk_min": total})


# --------------------------------------------------------------------------- router
def build_router(get_store, get_router, get_roads=None) -> APIRouter:
    """``get_store()`` returns the builder's Store (crawls, bars), ``get_router()`` the
    walking router and ``get_roads()`` the street cache drawn on the preview image (None:
    no streets). They are looked up on each request, so tests can swap them.
    Sharing keeps its own tables in the same SQLite file as the store."""
    _share_stores: dict[Path, ShareStore] = {}

    def shares() -> ShareStore:
        path = Path(get_store().path)
        if path not in _share_stores:
            _share_stores[path] = ShareStore(path)
        return _share_stores[path]

    api = APIRouter()

    # ---- helpers ----------------------------------------------------------
    def share_row(con, *, slug: str | None = None, crawl_id: str | None = None):
        if slug is not None:
            row = con.execute("SELECT * FROM shares WHERE slug = ?", (slug,)).fetchone()
        else:
            row = con.execute("SELECT * FROM shares WHERE crawl_id = ?", (crawl_id,)).fetchone()
        if not row:
            raise HTTPException(404, "This crawl link doesn't exist or was turned off")
        return row

    def check_edit(row, token: str | None) -> None:
        if not token or not secrets.compare_digest(_hash(token), row["edit_token_hash"]):
            raise HTTPException(403, "Only the organiser can do that")

    def is_organiser(row, token: str | None) -> bool:
        return bool(token) and secrets.compare_digest(_hash(token), row["edit_token_hash"])

    def participant(con, row, token: str | None):
        if not token:
            return None
        return con.execute(
            "SELECT * FROM participants WHERE crawl_id = ? AND guest_token_hash = ?",
            (row["crawl_id"], _hash(token)),
        ).fetchone()

    def require_participant(con, row, token):
        p = participant(con, row, token)
        if not p:
            raise HTTPException(401, "Say whether you're in first, so friends know who you are")
        return p

    def touch(con, crawl_id: str) -> None:
        con.execute("UPDATE shares SET updated_at = ? WHERE crawl_id = ?", (_now(), crawl_id))

    def base_url(request: Request) -> str:
        return (config.PUBLIC_BASE_URL or str(request.base_url)).rstrip("/")

    def info(row, request: Request, edit_token: str | None = None) -> ShareInfo:
        return ShareInfo(
            crawl_id=row["crawl_id"], slug=row["slug"], url=f"{base_url(request)}/c/{row['slug']}",
            join_code=format_join_code(row["join_code"]), **settings_of(row).model_dump(),
            edit_token=edit_token, updated_at=row["updated_at"],
        )

    def save_crawl(con, crawl: Crawl) -> Crawl:
        """Write a crawl on the sharing connection, so it commits with the votes that caused it
        (a second connection would wait on this one's lock)."""
        con.execute(
            "UPDATE crawls SET title = ?, city_id = ?, data = ? WHERE id = ?",
            (crawl.title, crawl.city, crawl.model_dump_json(), crawl.id),
        )
        return crawl

    def load_crawl(crawl_id: str, con=None) -> Crawl:
        """Read through ``con`` when given, so changes made earlier on it are seen."""
        if con is not None:
            r = con.execute("SELECT data FROM crawls WHERE id = ?", (crawl_id,)).fetchone()
            crawl = Crawl(**json.loads(r["data"])) if r else None
        else:
            crawl = get_store().get_crawl(crawl_id)
        if not crawl:
            raise HTTPException(404, "Crawl not found")
        return crawl

    def tallies(con, crawl_id: str) -> dict[tuple[str, str], dict]:
        """Votes from people who said they're in: {(type, id): {up, skip, mine...}}."""
        out: dict[tuple[str, str], dict] = {}
        for v in con.execute(
            """SELECT v.target_type, v.target_id, v.value FROM votes v
               JOIN participants p ON p.id = v.participant_id
               WHERE v.crawl_id = ? AND p.rsvp = 'in'""",
            (crawl_id,),
        ):
            t = out.setdefault((v["target_type"], v["target_id"]), {"up": 0, "skip": 0})
            t["up" if v["value"] > 0 else "skip"] += 1
        return out

    def in_count(con, crawl_id: str) -> int:
        return con.execute(
            "SELECT COUNT(*) FROM participants WHERE crawl_id = ? AND rsvp = 'in'", (crawl_id,)
        ).fetchone()[0]

    def insert_stop(crawl: Crawl, bar: Bar, after_bar_id: str | None) -> Crawl:
        if any(s.bar_id == bar.id for s in crawl.stops):
            return crawl
        stops = list(crawl.stops)
        idx = len(stops)
        if after_bar_id:
            for i, s in enumerate(stops):
                if s.bar_id == after_bar_id:
                    idx = i + 1
                    break
        stops.insert(idx, Stop(bar_id=bar.id, bar=bar))
        return crawl.model_copy(update={"stops": stops})

    def accept(con, crawl_id: str, sug) -> None:
        crawl = load_crawl(crawl_id, con)
        crawl = insert_stop(crawl, Bar(**json.loads(sug["bar"])), sug["after_bar_id"])
        save_crawl(con, reschedule(crawl, get_router()))
        con.execute("UPDATE suggestions SET status = 'accepted' WHERE id = ?", (sug["id"],))
        con.execute("DELETE FROM votes WHERE target_type = 'suggestion' AND target_id = ?", (str(sug["id"]),))

    def apply_democracy(con, row) -> list[str]:
        """In democratic mode, act on any vote that has a majority. Returns what changed."""
        if row["voting_mode"] != "democratic":
            return []
        crawl_id = row["crawl_id"]
        need = in_count(con, crawl_id) / 2
        if need <= 0:
            return []
        t = tallies(con, crawl_id)
        changes = []
        for sug in con.execute(
            "SELECT * FROM suggestions WHERE crawl_id = ? AND status = 'open' ORDER BY id", (crawl_id,)
        ).fetchall():
            if t.get(("suggestion", str(sug["id"])), {}).get("up", 0) > need:
                accept(con, crawl_id, sug)
                changes.append(f"added {json.loads(sug['bar'])['name']}")
        crawl = load_crawl(crawl_id, con)
        drop = {s.bar_id for s in crawl.stops if t.get(("stop", s.bar_id), {}).get("skip", 0) > need}
        if drop and len(crawl.stops) - len(drop) >= 1:
            kept = [s for s in crawl.stops if s.bar_id not in drop]
            save_crawl(con, reschedule(crawl.model_copy(update={"stops": kept}), get_router()))
            for bar_id in drop:
                con.execute(
                    "DELETE FROM votes WHERE crawl_id = ? AND target_type = 'stop' AND target_id = ?",
                    (crawl_id, bar_id),
                )
            changes += [f"dropped {s.bar.name if s.bar else s.bar_id}" for s in crawl.stops if s.bar_id in drop]
        if changes:
            touch(con, crawl_id)
        return changes

    def view(con, row, guest_token: str | None, edit_token: str | None) -> dict:
        crawl_id = row["crawl_id"]
        crawl = load_crawl(crawl_id, con)
        me = participant(con, row, guest_token)
        organiser = is_organiser(row, edit_token)
        people = con.execute(
            "SELECT id, display_name, rsvp FROM participants WHERE crawl_id = ? ORDER BY created_at, id",
            (crawl_id,),
        ).fetchall()
        counts = {"in": 0, "maybe": 0, "out": 0}
        for p in people:
            counts[p["rsvp"]] += 1
        t = tallies(con, crawl_id)
        mine = {}
        if me:
            for v in con.execute(
                "SELECT target_type, target_id, value FROM votes WHERE participant_id = ?", (me["id"],)
            ):
                mine[(v["target_type"], v["target_id"])] = v["value"]
        names = {p["id"]: p["display_name"] for p in people}
        sugs = con.execute(
            "SELECT * FROM suggestions WHERE crawl_id = ? AND status = 'open' ORDER BY id", (crawl_id,)
        ).fetchall()
        show_people = bool(row["show_attendees"]) or organiser
        crawl_out = crawl.model_dump()
        if not organiser:
            crawl_out["id"] = None  # friends only need the link; the id is the organiser's handle
        return {
            "crawl": crawl_out,
            "settings": settings_of(row).model_dump(),
            "slug": row["slug"],
            "join_code": format_join_code(row["join_code"]),
            "updated_at": row["updated_at"],
            "organiser": organiser,
            "counts": counts,
            "majority_needed": counts["in"] // 2 + 1 if counts["in"] else None,
            "attendees": [{"name": p["display_name"], "rsvp": p["rsvp"]} for p in people] if show_people else None,
            "me": {"name": me["display_name"], "rsvp": me["rsvp"]} if me else None,
            "stop_votes": {
                s.bar_id: {**t.get(("stop", s.bar_id), {"up": 0, "skip": 0}), "mine": mine.get(("stop", s.bar_id), 0)}
                for s in crawl.stops
            },
            "suggestions": [
                {
                    "id": s["id"],
                    "bar": json.loads(s["bar"]),
                    "after_bar_id": s["after_bar_id"],
                    "by": names.get(s["participant_id"], "someone") if show_people else None,
                    "up": t.get(("suggestion", str(s["id"])), {}).get("up", 0),
                    "mine": mine.get(("suggestion", str(s["id"])), 0),
                }
                for s in sugs
            ],
        }

    # ---- organiser ----------------------------------------------------------
    @api.post("/api/crawls/{crawl_id}/share", response_model=ShareInfo)
    def create_share(crawl_id: str, settings: ShareSettings, request: Request,
                     x_edit_token: Optional[str] = Header(None)):
        """Turn on sharing for a saved crawl. Returns the edit token once; keep it."""
        load_crawl(crawl_id)
        with shares().conn() as con:
            row = con.execute("SELECT * FROM shares WHERE crawl_id = ?", (crawl_id,)).fetchone()
            if row:
                check_edit(row, x_edit_token)
                return info(row, request)
            token = secrets.token_urlsafe(24)
            now = _now()
            con.execute(
                """INSERT INTO shares (crawl_id, slug, edit_token_hash, voting_mode, allow_suggestions,
                   show_attendees, rounds_on, expenses_on, currency, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (crawl_id, new_slug(), _hash(token), settings.voting_mode,
                 int(settings.allow_suggestions), int(settings.show_attendees),
                 int(settings.rounds_on), int(settings.expenses_on), clean_currency(settings.currency), now, now),
            )
            set_join_code(con, crawl_id)
            row = share_row(con, crawl_id=crawl_id)
            return info(row, request, edit_token=token)

    @api.patch("/api/crawls/{crawl_id}/share", response_model=ShareInfo)
    def update_share(crawl_id: str, patch: ShareSettingsPatch, request: Request,
                     x_edit_token: Optional[str] = Header(None)):
        with shares().conn() as con:
            row = share_row(con, crawl_id=crawl_id)
            check_edit(row, x_edit_token)
            if patch.currency is not None:
                patch.currency = clean_currency(patch.currency)
            for field in ("voting_mode", "allow_suggestions", "show_attendees", "rounds_on", "expenses_on", "currency"):
                value = getattr(patch, field)
                if value is not None:
                    con.execute(f"UPDATE shares SET {field} = ? WHERE crawl_id = ?",
                                (int(value) if isinstance(value, bool) else value, crawl_id))
            if patch.rounds_on is not None:
                from .live import set_rounds  # late import: live builds on this module

                set_rounds(con, crawl_id, patch.rounds_on)  # a live crawl deals (or stops) rounds now
            if patch.rotate_link:
                con.execute("UPDATE shares SET slug = ? WHERE crawl_id = ?", (new_slug(), crawl_id))
                set_join_code(con, crawl_id)  # the old code stops working with the old link
            touch(con, crawl_id)
            row = share_row(con, crawl_id=crawl_id)
            apply_democracy(con, row)  # switching to democratic acts on votes already cast
            return info(share_row(con, crawl_id=crawl_id), request)

    @api.put("/api/crawls/{crawl_id}", response_model=Crawl)
    def update_shared_crawl(crawl_id: str, crawl: Crawl, x_edit_token: Optional[str] = Header(None)):
        """The organiser edits a shared crawl in place, so the link keeps working."""
        with shares().conn() as con:
            row = share_row(con, crawl_id=crawl_id)
            check_edit(row, x_edit_token)
            old = load_crawl(crawl_id, con)
            saved = save_crawl(con, crawl.model_copy(update={"id": crawl_id, "created_at": old.created_at}))
            touch(con, crawl_id)
            return saved

    @api.post("/api/crawls/{crawl_id}/suggestions/{sid}/{action}")
    def decide(crawl_id: str, sid: int, action: Literal["accept", "dismiss"],
               x_edit_token: Optional[str] = Header(None)):
        with shares().conn() as con:
            row = share_row(con, crawl_id=crawl_id)
            check_edit(row, x_edit_token)
            sug = con.execute(
                "SELECT * FROM suggestions WHERE id = ? AND crawl_id = ? AND status = 'open'", (sid, crawl_id)
            ).fetchone()
            if not sug:
                raise HTTPException(404, "Suggestion not found")
            if action == "accept":
                accept(con, crawl_id, sug)
            else:
                con.execute("UPDATE suggestions SET status = 'dismissed' WHERE id = ?", (sid,))
            touch(con, crawl_id)
        return {"ok": True}

    # ---- friends ------------------------------------------------------------
    # ---- join with a code ---------------------------------------------------
    limiter = JOIN_LIMITER

    @api.get("/api/join/{code}")
    def join_with_code(code: str, request: Request):
        """A join code typed on the home page -> the crawl's link."""
        who = client_key(request)
        if limiter.blocked(who):
            raise HTTPException(429, "Too many wrong codes. Wait a few minutes, or ask for the link instead")
        norm = normalize_join_code(code)
        row = None
        if norm:
            with shares().conn() as con:
                row = con.execute("SELECT slug FROM shares WHERE join_code = ?", (norm,)).fetchone()
        if not row:
            limiter.miss(who)
            raise HTTPException(404, "No crawl has that code. Check it with whoever invited you")
        return {"slug": row["slug"], "path": f"/c/{row['slug']}"}

    @api.get("/api/shared/{slug}")
    def shared(slug: str, x_guest_token: Optional[str] = Header(None), x_edit_token: Optional[str] = Header(None)):
        with shares().conn() as con:
            return view(con, share_row(con, slug=slug), x_guest_token, x_edit_token)

    @api.post("/api/shared/{slug}/rsvp")
    def rsvp(slug: str, req: RsvpRequest, x_guest_token: Optional[str] = Header(None)):
        name = " ".join(req.name.split())[:MAX_NAME_LEN]
        if not name:
            raise HTTPException(400, "Please type a name")
        with shares().conn() as con:
            row = share_row(con, slug=slug)
            me = participant(con, row, x_guest_token)
            token = None
            if me:
                con.execute("UPDATE participants SET display_name = ?, rsvp = ? WHERE id = ?",
                            (name, req.rsvp, me["id"]))
            else:
                n = con.execute("SELECT COUNT(*) FROM participants WHERE crawl_id = ?",
                                (row["crawl_id"],)).fetchone()[0]
                if n >= MAX_PARTICIPANTS:
                    raise HTTPException(429, "This crawl is full")
                token = secrets.token_urlsafe(24)
                con.execute(
                    "INSERT INTO participants (crawl_id, display_name, guest_token_hash, rsvp, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (row["crawl_id"], name, _hash(token), req.rsvp, _now()),
                )
            pid = me["id"] if me else con.execute(
                "SELECT id FROM participants WHERE guest_token_hash = ?", (_hash(token),)).fetchone()[0]
            from .live import on_rsvp

            on_rsvp(con, row["crawl_id"], pid, req.rsvp)  # "I'm in" during a live crawl joins it
            touch(con, row["crawl_id"])
            changes = apply_democracy(con, row)  # an RSVP changes how many votes are a majority
        return {"guest_token": token, "changes": changes}

    @api.get("/api/shared/{slug}/bars", response_model=list[Bar])
    def shared_bars(slug: str, q: str = ""):
        """Bars near this crawl's route, for the suggest-a-stop search."""
        with shares().conn() as con:
            row = share_row(con, slug=slug)
        crawl = load_crawl(row["crawl_id"])
        pts = [(s.bar.lat, s.bar.lon) for s in crawl.stops if s.bar]
        if not crawl.city or not pts:
            return []
        lat = sum(p[0] for p in pts) / len(pts)
        lon = sum(p[1] for p in pts) / len(pts)
        in_crawl = {s.bar_id for s in crawl.stops}
        ql = q.strip().lower()
        found = []
        for b in get_store().bars_for_city(crawl.city):
            if b.id in in_crawl or (ql and ql not in b.name.lower() and ql not in (b.address or "").lower()):
                continue
            d = haversine_m(lat, lon, b.lat, b.lon)
            if d <= SUGGEST_RADIUS_M:
                found.append((d, b))
        found.sort(key=lambda x: x[0])
        return [b for _, b in found[:20]]

    @api.post("/api/shared/{slug}/suggestions")
    def suggest_stop(slug: str, req: SuggestRequest, x_guest_token: Optional[str] = Header(None)):
        with shares().conn() as con:
            row = share_row(con, slug=slug)
            if not row["allow_suggestions"]:
                raise HTTPException(403, "The organiser turned suggestions off")
            me = require_participant(con, row, x_guest_token)
            crawl = load_crawl(row["crawl_id"], con)
            if any(s.bar_id == req.bar_id for s in crawl.stops):
                raise HTTPException(409, "That bar is already on the crawl")
            if con.execute("SELECT 1 FROM suggestions WHERE crawl_id = ? AND bar_id = ? AND status = 'open'",
                           (row["crawl_id"], req.bar_id)).fetchone():
                raise HTTPException(409, "Someone already suggested that bar; vote for it instead")
            n = con.execute("SELECT COUNT(*) FROM suggestions WHERE crawl_id = ?", (row["crawl_id"],)).fetchone()[0]
            if n >= MAX_SUGGESTIONS:
                raise HTTPException(429, "This crawl has too many suggestions already")
            bar = next((b for b in get_store().bars_for_city(crawl.city or "") if b.id == req.bar_id), None)
            if not bar:
                raise HTTPException(404, "Bar not found in this city")
            after = req.after_bar_id if any(s.bar_id == req.after_bar_id for s in crawl.stops) else None
            cur = con.execute(
                "INSERT INTO suggestions (crawl_id, participant_id, bar_id, bar, after_bar_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (row["crawl_id"], me["id"], bar.id, bar.model_dump_json(), after, _now()),
            )
            # Suggesting counts as your upvote.
            con.execute(
                "INSERT INTO votes (crawl_id, participant_id, target_type, target_id, value) VALUES (?, ?, ?, ?, 1)",
                (row["crawl_id"], me["id"], "suggestion", str(cur.lastrowid)),
            )
            touch(con, row["crawl_id"])
            changes = apply_democracy(con, row)
        return {"id": cur.lastrowid, "changes": changes}

    @api.put("/api/shared/{slug}/votes")
    def vote(slug: str, req: VoteRequest, x_guest_token: Optional[str] = Header(None)):
        with shares().conn() as con:
            row = share_row(con, slug=slug)
            me = require_participant(con, row, x_guest_token)
            if req.target_type == "suggestion" and req.value < 0:
                raise HTTPException(400, "Suggestions take upvotes only")
            key = (row["crawl_id"], me["id"], req.target_type, req.target_id)
            con.execute(
                "DELETE FROM votes WHERE crawl_id = ? AND participant_id = ? AND target_type = ? AND target_id = ?",
                key,
            )
            if req.value:
                con.execute(
                    "INSERT INTO votes (crawl_id, participant_id, target_type, target_id, value) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (*key, req.value),
                )
            touch(con, row["crawl_id"])
            changes = apply_democracy(con, row)
        return {"ok": True, "changes": changes}

    # ---- public page + preview ------------------------------------------------
    @api.get("/c/{slug}", response_class=HTMLResponse, include_in_schema=False)
    def shared_page(slug: str, request: Request):
        with shares().conn() as con:
            row = con.execute("SELECT * FROM shares WHERE slug = ?", (slug,)).fetchone()
        template = (FRONTEND_DIR / "shared.html").read_text(encoding="utf-8")
        if not row or not get_store().get_crawl(row["crawl_id"]):
            title, desc, image = "Crawlr: link not found", "This crawl link doesn't exist or was turned off.", ""
            status = 404
        else:
            crawl = get_store().get_crawl(row["crawl_id"])
            with shares().conn() as con:
                going = con.execute("SELECT COUNT(*) FROM participants WHERE crawl_id = ? AND rsvp = 'in'",
                                    (row["crawl_id"],)).fetchone()[0]
            title = crawl.title or "Bar crawl"
            desc = _describe(crawl, going)
            image = f"{base_url(request)}/c/{slug}/preview.png?v={_hash(row['updated_at'])[:10]}"
            status = 200
        url = f"{base_url(request)}/c/{slug}"
        meta = "\n  ".join([
            f'<meta property="og:title" content="{html.escape(title)}">',
            f'<meta property="og:description" content="{html.escape(desc)}">',
            f'<meta property="og:url" content="{html.escape(url)}">',
            '<meta property="og:type" content="website">',
            '<meta property="og:site_name" content="Crawlr">',
            f'<meta name="description" content="{html.escape(desc)}">',
        ] + ([
            f'<meta property="og:image" content="{html.escape(image)}">',
            '<meta property="og:image:width" content="1200">',
            '<meta property="og:image:height" content="630">',
            '<meta name="twitter:card" content="summary_large_image">',
        ] if image else []))
        page = template.replace("<!--OG_META-->", meta).replace("<!--TITLE-->", html.escape(f"{title} · Crawlr"))
        return HTMLResponse(page, status_code=status, headers={"Cache-Control": "no-cache"})

    @api.get("/c/{slug}/crawl.ics", include_in_schema=False)
    def calendar_file(slug: str, request: Request):
        """The crawl as a calendar event, for "Add to calendar"."""
        with shares().conn() as con:
            row = share_row(con, slug=slug)
        crawl = load_crawl(row["crawl_id"])
        if not crawl.date:
            raise HTTPException(409, "This crawl has no date yet, so it can't go in a calendar")
        body = ics.crawl_ics(crawl, url=f"{base_url(request)}/c/{slug}", uid=f"{row['crawl_id']}@crawlr")
        return Response(body, media_type="text/calendar; charset=utf-8", headers={
            "Content-Disposition": f'inline; filename="{ics.filename(crawl)}"',
            "Cache-Control": "no-cache",
        })

    def preview_map(crawl: Crawl) -> tuple[list, list]:
        """Streets and the walking line for the preview's map. Either may be empty: the
        image still works without them (a new area, or an outside service is down)."""
        pts = [(s.bar.lat, s.bar.lon) for s in crawl.stops if s.bar]
        if not pts:
            return [], []
        line = pts
        if len(pts) > 1:
            try:
                geometry = get_router().route(pts).geometry
                if len(geometry) > 1:
                    line = [tuple(p) for p in geometry]
            except Exception as exc:  # router down: straight lines between stops
                log.info("Preview route failed, drawing straight lines: %s", exc)
        roads_out = []
        cache = get_roads() if get_roads else None
        if cache is not None:
            box = preview_bbox(line)
            from .geo import bbox_area_km2
            from .roads import RoadSourceError

            if bbox_area_km2(box.south, box.west, box.north, box.east) <= PREVIEW_MAX_AREA_KM2:
                try:
                    roads_out = cache.roads(box)
                except (RoadSourceError, ValueError) as exc:
                    log.info("Preview streets failed, drawing the route only: %s", exc)
        return roads_out, line

    @api.get("/c/{slug}/preview.png", include_in_schema=False)
    def preview(slug: str):
        with shares().conn() as con:
            row = share_row(con, slug=slug)
        crawl = load_crawl(row["crawl_id"])
        cache_dir = config.DATA_DIR / "previews"
        cache_dir.mkdir(parents=True, exist_ok=True)
        path = cache_dir / f"{row['crawl_id']}-{_hash(row['updated_at'])[:10]}-v{PREVIEW_VERSION}.png"
        if not path.exists():
            for old in cache_dir.glob(f"{row['crawl_id']}-*.png"):
                old.unlink(missing_ok=True)
            roads_list, line = preview_map(crawl)
            path.write_bytes(render_preview(crawl, roads=roads_list, route=line))
        return Response(path.read_bytes(), media_type="image/png",
                        headers={"Cache-Control": "public, max-age=300"})

    return api


def nice_date(value: str | None) -> str | None:
    """'2026-12-19' -> 'Sat 19 Dec'."""
    if not value:
        return None
    from datetime import date

    d = date.fromisoformat(value)
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


def _when(crawl: Crawl) -> str:
    day = nice_date(crawl.date)
    return f"{day}, starts {crawl.start_time}" if day else f"Starts {crawl.start_time}"


def _describe(crawl: Crawl, going: int) -> str:
    n = len(crawl.stops)
    parts = [_when(crawl), f"{n} bar{'s' if n != 1 else ''}"]
    if crawl.total_walk_min:
        parts.append(f"about {round(crawl.total_walk_min)} min walking")
    if going:
        parts.append(f"{going} going")
    names = [s.bar.name for s in crawl.stops[:3] if s.bar]
    line = " · ".join(parts)
    if names:
        line += ". " + ", ".join(names) + (" and more" if n > 3 else "")
    return line


# --------------------------------------------------------------------------- preview image
PREVIEW_VERSION = 2  # bump when the drawing changes, so cached images are redrawn
PREVIEW_MAX_AREA_KM2 = 30  # bigger crawls get the route without streets
PREVIEW_W, PREVIEW_H = 1200, 630
# The map panel, in image pixels: right-hand side of the card.
MAP_BOX = (676, 40, 1160, 590)
MAP_PAD = 70  # keep stop markers this far from the panel's edge

# Colours from the app's style (frontend/styles.css).
PAPER, INK, MUTED, YELLOW, PINK = (255, 244, 224), (17, 17, 17), (79, 74, 66), (255, 214, 10), (255, 95, 184)
MAP_BG, ROAD, ROAD_EDGE = (239, 227, 203), (255, 253, 247), (196, 182, 154)
ROAD_WIDTH = {"motorway": 9, "trunk": 9, "primary": 9, "secondary": 8, "tertiary": 6, "pedestrian": 3}


MIN_SPAN_DEG = 0.005  # a short crawl isn't zoomed in closer than about 500 m across


def _projection(line):
    """(k, pixels per degree, centre x, centre y) so the route fills the map panel,
    leaving MAP_PAD around it. x is longitude * k, with k = cos(latitude), which is
    accurate enough at the size of a walk."""
    import math

    x0, y0, x1, y1 = MAP_BOX
    w, h = x1 - x0 - 2 * MAP_PAD, y1 - y0 - 2 * MAP_PAD
    lats = [p[0] for p in line]
    lons = [p[1] for p in line]
    k = math.cos(math.radians((min(lats) + max(lats)) / 2))
    span_x = max((max(lons) - min(lons)) * k, 1e-6)
    span_y = max(max(lats) - min(lats), 1e-6)
    scale = min(w / span_x, h / span_y, w / MIN_SPAN_DEG)
    return k, scale, (min(lons) + max(lons)) / 2 * k, (min(lats) + max(lats)) / 2


def preview_bbox(line):
    """The area (lat/lon box) the preview's map panel shows."""
    from .models import BBox

    x0, y0, x1, y1 = MAP_BOX
    k, scale, cx, cy = _projection(line)
    half_w, half_h = (x1 - x0) / 2 / scale, (y1 - y0) / 2 / scale
    return BBox(south=cy - half_h, north=cy + half_h, west=(cx - half_w) / k, east=(cx + half_w) / k)


def render_preview(crawl: Crawl, roads: list | None = None, route: list | None = None) -> bytes:
    """1200x630 PNG for chat-app link previews: name, date, stops, and a small map of the
    route over the surrounding streets (drawn here from cached street data, no tiles)."""
    from PIL import Image, ImageDraw, ImageFont

    W, H = PREVIEW_W, PREVIEW_H
    S = 2  # draw at double size, then scale down: smooth lines without per-shape antialiasing
    img = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(img)

    def font(size: int, bold: bool = True):
        names = ("DejaVuSans-Bold.ttf", "arialbd.ttf", "Arial Bold.ttf") if bold else ("DejaVuSans.ttf", "arial.ttf", "Arial.ttf")
        for name in names:
            try:
                return ImageFont.truetype(name, size)
            except OSError:
                continue
        return ImageFont.load_default(size=size)

    def fit(text: str, f, width: int) -> str:
        if d.textlength(text, font=f) <= width:
            return text
        while text and d.textlength(text + "…", font=f) > width:
            text = text[:-1]
        return text + "…"

    def box(xy, fill, shadow=8, width=4, radius=14):
        x0, y0, x1, y1 = xy
        d.rounded_rectangle((x0 + shadow, y0 + shadow, x1 + shadow, y1 + shadow), radius=radius, fill=INK)
        d.rounded_rectangle(xy, radius=radius, fill=fill, outline=INK, width=width)

    # ---- map panel (drawn first, at 2x, then pasted in) ----------------------
    mx0, my0, mx1, my1 = MAP_BOX
    box(MAP_BOX, MAP_BG)
    stops = [(s.bar.lat, s.bar.lon) for s in crawl.stops if s.bar]
    line = [tuple(p) for p in (route or stops)]
    if stops:
        k, scale, cx, cy = _projection(line or stops)
        pw, ph = (mx1 - mx0) * S, (my1 - my0) * S
        panel = Image.new("RGB", (pw, ph), MAP_BG)
        pd = ImageDraw.Draw(panel)

        def at(lat, lon):
            return (pw / 2 + ((lon * k) - cx) * scale * S, ph / 2 - (lat - cy) * scale * S)

        drawn = roads or []
        for widen, colour in ((2 * S, ROAD_EDGE), (0, ROAD)):  # a soft edge under every street
            for r in sorted(drawn, key=lambda r: ROAD_WIDTH.get(r.cls, 5)):
                pts = [at(la, lo) for la, lo in r.coords]
                if len(pts) > 1:
                    pd.line(pts, fill=colour, width=ROAD_WIDTH.get(r.cls, 5) * S + widen, joint="curve")
        if len(line) > 1:
            pts = [at(la, lo) for la, lo in line]
            pd.line(pts, fill=INK, width=16 * S, joint="curve")
            pd.line(pts, fill=PINK, width=9 * S, joint="curve")
            for x, y in (pts[0], pts[-1]):  # round the line's ends
                pd.ellipse((x - 8 * S, y - 8 * S, x + 8 * S, y + 8 * S), fill=INK)
        f_num = font(26 * S)
        for i, (la, lo) in enumerate(stops):
            x, y = at(la, lo)
            r = 24 * S
            pd.ellipse((x - r, y - r, x + r, y + r), fill=YELLOW, outline=INK, width=4 * S)
            num = str(i + 1)
            pd.text((x, y), num, font=f_num, fill=INK, anchor="mm")
        panel = panel.resize((mx1 - mx0, my1 - my0), Image.LANCZOS)
        mask = Image.new("L", (mx1 - mx0, my1 - my0), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, mx1 - mx0 - 1, my1 - my0 - 1), radius=14, fill=255)
        img.paste(panel, (mx0, my0), mask)
        d.rounded_rectangle(MAP_BOX, radius=14, outline=INK, width=4)

    # ---- text column ---------------------------------------------------------
    TW = mx0 - 60 - 48  # text width
    f_brand, f_title, f_body, f_small, f_num = font(34), font(54), font(30, bold=False), font(27), font(24)
    d.text((60, 44), "crawlr", font=f_brand, fill=INK)
    lines, cur = [], ""
    for word in (crawl.title or "Bar crawl").split():
        if cur and d.textlength(f"{cur} {word}", font=f_title) > TW:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    lines.append(cur)
    if len(lines) > 2:
        lines = [lines[0], " ".join(lines[1:])]
    y = 104
    for text in lines:
        d.text((60, y), fit(text, f_title, TW), font=f_title, fill=INK)
        y += 64
    n = len(crawl.stops)
    when = _when(crawl)
    sub = f"{n} bar{'s' if n != 1 else ''}" + (f" · {round(crawl.total_walk_min)} min walk" if crawl.total_walk_min else "")
    # The date and time on a yellow tag, the way the app marks what matters.
    tag_w = int(d.textlength(when, font=f_small)) + 32
    box((60, y + 14, 60 + tag_w, y + 62), YELLOW, shadow=4, width=3, radius=8)
    d.text((76, y + 38), when, font=f_small, fill=INK, anchor="lm")
    if d.textlength(sub, font=f_small) <= TW - tag_w - 20:
        d.text((60 + tag_w + 20, y + 38), sub, font=f_small, fill=MUTED, anchor="lm")
        y += 92
    else:  # no room beside the tag: its own line
        d.text((60, y + 92), fit(sub, f_small, TW), font=f_small, fill=MUTED, anchor="lm")
        y += 136
    row_h = 54
    max_rows = max(1, (H - 36 - y) // row_h)
    shown = crawl.stops[:max_rows] if n <= max_rows else crawl.stops[:max_rows - 1]
    for i, s in enumerate(shown):
        d.ellipse((60, y, 100, y + 40), fill=YELLOW, outline=INK, width=3)
        d.text((80, y + 20), str(i + 1), font=f_num, fill=INK, anchor="mm")
        d.text((118, y + 20), fit(s.bar.name if s.bar else s.bar_id, f_body, TW - 58), font=f_body, fill=INK, anchor="lm")
        y += row_h
    if n > len(shown):
        d.text((118, y + 20), f"+ {n - len(shown)} more", font=f_small, fill=MUTED, anchor="lm")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
