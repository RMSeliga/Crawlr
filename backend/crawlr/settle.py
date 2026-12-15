"""Money maths for settling up: splitting a bill and working out who pays whom.

Everything is in whole cents, so totals always add up exactly.
"""
from __future__ import annotations


def split_cents(total: int, people: list[int]) -> dict[int, int]:
    """Split ``total`` cents equally between ``people``. When it doesn't divide evenly the
    leftover cents go one each to the first people in the list, so the parts add up to
    ``total`` exactly."""
    if not people:
        return {}
    base, extra = divmod(total, len(people))
    return {pid: base + (1 if i < extra else 0) for i, pid in enumerate(people)}


def settle(net: dict[int, int]) -> list[tuple[int, int, int]]:
    """Who pays whom, as few transfers as we can manage: [(from_id, to_id, cents)].

    ``net`` is each person's balance: positive = they paid more than their share and are
    owed money, negative = they owe. The balances must add up to zero.

    First, anyone who owes exactly what someone else is owed pays them directly (one
    transfer settles two people). The rest is settled greedily: the person who owes the
    most pays the person who is owed the most, as much as one of them needs. That never
    takes more than (people - 1) transfers.
    """
    if sum(net.values()) != 0:
        raise ValueError("balances must add up to zero")
    owe = {p: -v for p, v in net.items() if v < 0}
    owed = {p: v for p, v in net.items() if v > 0}
    out: list[tuple[int, int, int]] = []

    # Exact matches first.
    for d in sorted(owe, key=lambda p: (-owe[p], p)):
        match = next((c for c in sorted(owed, key=lambda p: (-owed[p], p)) if owed[c] == owe[d]), None)
        if match is not None:
            out.append((d, match, owe[d]))
            del owed[match]
            owe[d] = 0
    owe = {p: v for p, v in owe.items() if v}

    # Then biggest debtor pays biggest creditor.
    while owe and owed:
        d = max(owe, key=lambda p: (owe[p], -p))
        c = max(owed, key=lambda p: (owed[p], -p))
        amount = min(owe[d], owed[c])
        out.append((d, c, amount))
        owe[d] -= amount
        owed[c] -= amount
        if not owe[d]:
            del owe[d]
        if not owed[c]:
            del owed[c]
    return out
