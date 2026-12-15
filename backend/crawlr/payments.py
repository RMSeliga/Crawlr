"""Payments on a crawl: who paid for what, and who owes whom at the end.

The organiser picks the payment options in the plan form's Payments section (stored on
the share, changeable later on the shared page):
  * rounds:   people take turns buying a round for the group (dealt in live.py);
  * expenses: anyone on the crawl logs what they paid and who it was for, e.g.
              "Bob paid $23 for 3 beers shared by Bob, Tim and Doug", and the
              settle-up says who pays whom, in as few transfers as we can manage.
Both can be on. Then a bought round can carry its price: it counts as an expense paid by
the buyer and shared by everyone on the crawl, so the settle-up evens out pricier rounds
and anyone who didn't buy one. No money moves through Crawlr: "Mark paid" only records
that a friend paid another back.

Access is the live crawl's: a guest token of someone on *this* crawl, or this crawl's
edit token. Ids in a URL that belong to another crawl answer 404. Expenses can still be
logged and paid back after the crawl ends, since that's when people settle up.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .live import is_organiser, load_crawl, me, open_db, share_row, state, touch
from .settle import settle, split_cents
from .sharing import _now

MAX_EXPENSES = 500  # per crawl
MAX_AMOUNT = 100000  # in the crawl's currency

SCHEMA = """
-- kind: 'expense' (logged by someone), 'round' (the price of a bought round; round_id set)
-- or 'payment' (someone paid another back: payer_id paid, the one split row received it).
CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    crawl_id TEXT NOT NULL REFERENCES shares(crawl_id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'expense',
    payer_id INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    amount_cents INTEGER NOT NULL,
    note TEXT,
    stop_bar_id TEXT,
    round_id INTEGER REFERENCES rounds(id) ON DELETE CASCADE,
    created_by INTEGER,               -- participant id; NULL = the organiser
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS expenses_crawl ON expenses(crawl_id);
CREATE TABLE IF NOT EXISTS expense_splits (
    expense_id INTEGER NOT NULL REFERENCES expenses(id) ON DELETE CASCADE,
    participant_id INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    cents INTEGER NOT NULL,
    PRIMARY KEY (expense_id, participant_id)
);
"""


# --------------------------------------------------------------------------- wire shapes
class ExpenseRequest(BaseModel):
    amount: float = Field(gt=0, le=MAX_AMOUNT)
    note: Optional[str] = Field(default=None, max_length=60)
    payer_id: Optional[int] = None  # None = me
    split_ids: list[int] = Field(min_length=1, max_length=100)  # who shares it (equal parts)
    stop_bar_id: Optional[str] = None  # None = the current stop


class PaymentRequest(BaseModel):
    from_id: Optional[int] = None  # None = me
    to_id: int
    amount: float = Field(gt=0, le=MAX_AMOUNT)


class CostRequest(BaseModel):
    amount: Optional[float] = Field(default=None, gt=0, le=MAX_AMOUNT)  # None clears the price


def to_cents(amount: float) -> int:
    return max(1, round(amount * 100))


# --------------------------------------------------------------------------- shared helpers
def expenses_on(row) -> bool:
    return bool(row["expenses_on"])


def attendee_set(con, crawl_id: str) -> set[int]:
    return {r[0] for r in con.execute("SELECT participant_id FROM live_attendees WHERE crawl_id = ?", (crawl_id,))}


def add_expense(con, crawl_id: str, *, kind: str, payer_id: int, cents: int, split_ids: list[int],
                note: str | None = None, stop_bar_id: str | None = None, round_id: int | None = None,
                created_by: int | None = None) -> int:
    cur = con.execute(
        """INSERT INTO expenses (crawl_id, kind, payer_id, amount_cents, note, stop_bar_id, round_id, created_by, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (crawl_id, kind, payer_id, cents, note, stop_bar_id, round_id, created_by, _now()),
    )
    for pid, part in split_cents(cents, sorted(set(split_ids))).items():
        con.execute("INSERT INTO expense_splits (expense_id, participant_id, cents) VALUES (?, ?, ?)",
                    (cur.lastrowid, pid, part))
    return cur.lastrowid


def set_round_cost(con, crawl_id: str, rnd, cents: int | None, created_by: int | None) -> None:
    """Give a bought round its price (or clear it). The buyer paid; everyone on the crawl shares it."""
    con.execute("DELETE FROM expenses WHERE crawl_id = ? AND round_id = ?", (crawl_id, rnd["id"]))
    if cents is None:
        return
    if rnd["participant_id"] is None:
        raise HTTPException(400, "Nobody is down for that round, so there's nobody to pay back")
    people = sorted(attendee_set(con, crawl_id) | {rnd["participant_id"]})
    add_expense(con, crawl_id, kind="round", payer_id=rnd["participant_id"], cents=cents, split_ids=people,
                note="Round", stop_bar_id=rnd["stop_bar_id"], round_id=rnd["id"], created_by=created_by)


def clear_round_cost(con, crawl_id: str, round_id: int) -> None:
    con.execute("DELETE FROM expenses WHERE crawl_id = ? AND round_id = ?", (crawl_id, round_id))


def payments_view(con, row, st, my_id: int | None, organiser: bool) -> dict:
    """The payments part of the live view, for people on the crawl and the organiser."""
    crawl_id = row["crawl_id"]
    out = {"expenses_on": expenses_on(row), "currency": row["currency"]}
    if not out["expenses_on"]:
        return out
    names = {r["id"]: r["display_name"] for r in con.execute(
        "SELECT id, display_name FROM participants WHERE crawl_id = ?", (crawl_id,))}
    rows = con.execute("SELECT * FROM expenses WHERE crawl_id = ? ORDER BY id", (crawl_id,)).fetchall()
    splits: dict[int, list] = {}
    for s in con.execute(
        "SELECT s.* FROM expense_splits s JOIN expenses e ON e.id = s.expense_id WHERE e.crawl_id = ? "
        "ORDER BY s.participant_id", (crawl_id,)
    ):
        splits.setdefault(s["expense_id"], []).append(s)

    paid: dict[int, int] = {}
    share: dict[int, int] = {}
    net: dict[int, int] = {}
    spent = 0
    by_stop: dict[str, int] = {}
    expenses = []
    for e in rows:
        net[e["payer_id"]] = net.get(e["payer_id"], 0) + e["amount_cents"]
        for s in splits.get(e["id"], []):
            net[s["participant_id"]] = net.get(s["participant_id"], 0) - s["cents"]
        if e["kind"] != "payment":  # paying someone back isn't spending
            spent += e["amount_cents"]
            paid[e["payer_id"]] = paid.get(e["payer_id"], 0) + e["amount_cents"]
            for s in splits.get(e["id"], []):
                share[s["participant_id"]] = share.get(s["participant_id"], 0) + s["cents"]
            if e["stop_bar_id"]:
                by_stop[e["stop_bar_id"]] = by_stop.get(e["stop_bar_id"], 0) + e["amount_cents"]
        expenses.append({
            "id": e["id"], "kind": e["kind"], "payer_id": e["payer_id"], "payer": names.get(e["payer_id"]),
            "amount_cents": e["amount_cents"], "note": e["note"], "stop_bar_id": e["stop_bar_id"],
            "round_id": e["round_id"], "at": e["created_at"],
            "split": [{"id": s["participant_id"], "name": names.get(s["participant_id"]), "cents": s["cents"]}
                      for s in splits.get(e["id"], [])],
            # Rounds' prices are changed from the round itself.
            "can_delete": e["kind"] != "round" and (
                organiser or (my_id is not None and my_id in (e["created_by"], e["payer_id"]))),
        })
    people = sorted(set(net) | set(paid) | set(share), key=lambda pid: (names.get(pid) or "").lower())
    unpriced = 0
    if st and st["rounds_on"]:
        unpriced = con.execute(
            """SELECT COUNT(*) FROM rounds r WHERE r.crawl_id = ? AND r.bought = 1
               AND NOT EXISTS (SELECT 1 FROM expenses e WHERE e.round_id = r.id)""", (crawl_id,)
        ).fetchone()[0]
    return {
        **out,
        "expenses": expenses,
        "total_cents": spent,
        "by_stop": by_stop,
        "balances": [
            {"id": pid, "name": names.get(pid), "me": pid == my_id, "paid_cents": paid.get(pid, 0),
             "share_cents": share.get(pid, 0), "net_cents": net.get(pid, 0)}
            for pid in people
        ],
        "transfers": [
            {"from_id": a, "from": names.get(a), "to_id": b, "to": names.get(b), "cents": c,
             "mine": my_id in (a, b)}
            for a, b, c in settle({pid: v for pid, v in net.items() if v})
        ],
        "unpriced_rounds": unpriced,
    }


# --------------------------------------------------------------------------- router
def build_router(get_store) -> APIRouter:
    def conn():
        return open_db(get_store)

    api = APIRouter()

    def caller(con, row, guest_token, edit_token):
        """(my participant id or None, is organiser). Must be on the crawl or its organiser."""
        p = me(con, row, guest_token)
        organiser = is_organiser(row, edit_token)
        if p and p["attending"]:
            return p["id"], organiser
        if organiser:
            return None, True
        raise HTTPException(403, "Only people on this crawl can do that")

    def ready(con, row):
        st = state(con, row["crawl_id"])
        if not st:
            raise HTTPException(409, "The crawl hasn't started yet")
        if not expenses_on(row):
            raise HTTPException(409, "Expense tracking is off for this crawl")
        return st

    def crawl_people(con, crawl_id: str) -> set[int]:
        return {r[0] for r in con.execute("SELECT id FROM participants WHERE crawl_id = ?", (crawl_id,))}

    @api.post("/api/shared/{slug}/live/expenses")
    def create_expense(slug: str, req: ExpenseRequest,
                       x_guest_token: Optional[str] = Header(None), x_edit_token: Optional[str] = Header(None)):
        with conn() as con:
            row = share_row(con, slug)
            my_id, _ = caller(con, row, x_guest_token, x_edit_token)
            st = ready(con, row)
            crawl_id = row["crawl_id"]
            payer = req.payer_id if req.payer_id is not None else my_id
            if payer is None:
                raise HTTPException(400, "Say who paid")
            on_crawl = attendee_set(con, crawl_id)
            if payer not in on_crawl or not set(req.split_ids) <= on_crawl:
                raise HTTPException(400, "Everyone in an expense must be on this crawl")
            stop_ids = [s.bar_id for s in load_crawl(con, crawl_id).stops]
            if req.stop_bar_id is not None and req.stop_bar_id not in stop_ids:
                raise HTTPException(400, "That bar isn't on this crawl")
            bar_id = req.stop_bar_id or (stop_ids[min(st["current_stop"], len(stop_ids) - 1)] if stop_ids else None)
            n = con.execute("SELECT COUNT(*) FROM expenses WHERE crawl_id = ?", (crawl_id,)).fetchone()[0]
            if n >= MAX_EXPENSES:
                raise HTTPException(429, "That's the most expenses one crawl can hold")
            note = " ".join((req.note or "").split())[:60] or None
            eid = add_expense(con, crawl_id, kind="expense", payer_id=payer, cents=to_cents(req.amount),
                              split_ids=req.split_ids, note=note, stop_bar_id=bar_id, created_by=my_id)
            touch(con, crawl_id)
        return {"id": eid}

    @api.delete("/api/shared/{slug}/live/expenses/{expense_id}")
    def delete_expense(slug: str, expense_id: int,
                       x_guest_token: Optional[str] = Header(None), x_edit_token: Optional[str] = Header(None)):
        """The person who logged it, the person who paid, or the organiser can delete it."""
        with conn() as con:
            row = share_row(con, slug)
            my_id, organiser = caller(con, row, x_guest_token, x_edit_token)
            ready(con, row)
            e = con.execute("SELECT * FROM expenses WHERE id = ? AND crawl_id = ?",
                            (expense_id, row["crawl_id"])).fetchone()
            if not e:
                raise HTTPException(404, "Expense not found")
            if e["kind"] == "round":
                raise HTTPException(409, "Change a round's price from the round")
            if not (organiser or (my_id is not None and my_id in (e["created_by"], e["payer_id"]))):
                raise HTTPException(403, "Only whoever logged or paid it (or the organiser) can delete it")
            con.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))
            touch(con, row["crawl_id"])
        return {"ok": True}

    @api.post("/api/shared/{slug}/live/payments")
    def record_payment(slug: str, req: PaymentRequest,
                       x_guest_token: Optional[str] = Header(None), x_edit_token: Optional[str] = Header(None)):
        """Record that someone paid someone back (outside Crawlr). Either of the two, or the
        organiser, can record it."""
        with conn() as con:
            row = share_row(con, slug)
            my_id, organiser = caller(con, row, x_guest_token, x_edit_token)
            ready(con, row)
            src = req.from_id if req.from_id is not None else my_id
            if src is None:
                raise HTTPException(400, "Say who paid")
            if src == req.to_id:
                raise HTTPException(400, "Paying yourself back doesn't change anything")
            if not {src, req.to_id} <= crawl_people(con, row["crawl_id"]):
                raise HTTPException(400, "Both people must be on this crawl")
            if not organiser and my_id not in (src, req.to_id):
                raise HTTPException(403, "Only the two people involved (or the organiser) can record this")
            eid = add_expense(con, row["crawl_id"], kind="payment", payer_id=src, cents=to_cents(req.amount),
                              split_ids=[req.to_id], note="Paid back", created_by=my_id)
            touch(con, row["crawl_id"])
        return {"id": eid}

    @api.put("/api/shared/{slug}/live/rounds/{round_id}/cost")
    def round_cost(slug: str, round_id: int, req: CostRequest,
                   x_guest_token: Optional[str] = Header(None), x_edit_token: Optional[str] = Header(None)):
        """Set (or clear) what a bought round cost. The buyer or the organiser can."""
        with conn() as con:
            row = share_row(con, slug)
            my_id, organiser = caller(con, row, x_guest_token, x_edit_token)
            st = ready(con, row)
            if not st["rounds_on"]:
                raise HTTPException(409, "Rounds are off for this crawl")
            r = con.execute("SELECT * FROM rounds WHERE id = ? AND crawl_id = ?", (round_id, row["crawl_id"])).fetchone()
            if not r:
                raise HTTPException(404, "Round not found")
            if not organiser and r["participant_id"] != my_id:
                raise HTTPException(403, "Only the person who bought it (or the organiser) can set its price")
            if not r["bought"]:
                raise HTTPException(409, "Mark the round as bought first")
            set_round_cost(con, row["crawl_id"], r, to_cents(req.amount) if req.amount else None, my_id)
            touch(con, row["crawl_id"])
        return {"ok": True}

    return api
