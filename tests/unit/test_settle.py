"""Settling up: equal splits to the cent, and as few transfers as we can manage."""
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from crawlr.settle import settle, split_cents  # noqa: E402


def test_split_adds_up_to_the_cent():
    assert split_cents(2300, [1, 2, 3]) == {1: 767, 2: 767, 3: 766}
    assert split_cents(1000, [5, 6]) == {5: 500, 6: 500}
    assert split_cents(1, [1, 2]) == {1: 1, 2: 0}
    assert split_cents(500, []) == {}


def test_bob_buys_three_beers_for_himself_tim_and_doug():
    bob, tim, doug = 1, 2, 3
    parts = split_cents(2300, [bob, tim, doug])
    net = {bob: 2300 - parts[bob], tim: -parts[tim], doug: -parts[doug]}
    assert sorted(settle(net)) == [(tim, bob, 767), (doug, bob, 766)]


def test_exact_matches_pay_each_other_directly():
    # Greedy alone would send 3 transfers here; pairing equal amounts needs 2.
    net = {1: -500, 2: -300, 3: 300, 4: 500}
    assert sorted(settle(net)) == [(1, 4, 500), (2, 3, 300)]


def test_nothing_owed_means_no_transfers():
    assert settle({}) == [] and settle({1: 0, 2: 0}) == []


def test_balances_must_add_up():
    with pytest.raises(ValueError):
        settle({1: 100, 2: -50})


@pytest.mark.parametrize("seed", range(30))
def test_random_balances_settle_fully_in_at_most_n_minus_1_transfers(seed):
    rng = random.Random(seed)
    n = rng.randint(2, 9)
    net = {i: rng.randint(-5000, 5000) for i in range(n - 1)}
    net[n - 1] = -sum(net.values())
    transfers = settle(net)
    left = dict(net)
    for a, b, c in transfers:
        assert c > 0 and net[a] < 0 < net[b]
        left[a] += c
        left[b] -= c
    assert all(v == 0 for v in left.values())
    assert len(transfers) <= max(0, sum(1 for v in net.values() if v) - 1)
