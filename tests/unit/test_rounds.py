"""Dealing rounds: who buys at which stop."""
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from crawlr.live import plan_rounds  # noqa: E402


def test_everyone_buys_at_least_once_when_people_outnumber_slots():
    plan = plan_rounds(["a", "b"], [30, 30], [1, 2, 3, 4, 5])
    assert Counter(pid for _, pid in plan) == {1: 1, 2: 1, 3: 1, 4: 1, 5: 1}
    assert {bar for bar, _ in plan} == {"a", "b"}


def test_long_stays_get_more_rounds_and_people_take_turns():
    plan = plan_rounds(["a", "b"], [90, 30], [1, 2])
    assert [bar for bar, _ in plan] == ["a", "a", "a", "b"]
    assert [pid for _, pid in plan] == [1, 2, 1, 2]


def test_every_stop_gets_a_round_and_order_is_kept():
    plan = plan_rounds(["a", "b", "c"], [10, 45, 60], [7])
    assert [bar for bar, _ in plan][:1] == ["a"] and {bar for bar, _ in plan} == {"a", "b", "c"}
    assert {pid for _, pid in plan} == {7}


def test_nothing_to_deal():
    assert plan_rounds([], [], [1]) == [] and plan_rounds(["a"], [30], []) == []
