"""Which side of a preference each option takes, read from its amounts (`decisions/sides.py`)."""

from __future__ import annotations

from kako.decisions.sides import Monthly, side_tags
from kako.decisions.tags import DECISION_TAGS

FAST, CASH = ("favours_speed",), ("favours_flexibility",)


def test_the_most_on_debts_is_speed_and_keeping_the_rest_is_flexibility() -> None:
    tags = side_tags({"A": Monthly(905_000, 0), "B": Monthly(400_000, 505_000)})
    assert tags == {"A": FAST, "B": CASH}
    assert {t for found in tags.values() for t in found} <= set(DECISION_TAGS)


def test_an_option_between_the_two_takes_no_side() -> None:
    assert side_tags({"A": Monthly(900, 0), "B": Monthly(500, 400), "C": Monthly(0, 900)}) == {
        "A": FAST,
        "B": (),
        "C": CASH,
    }


def test_options_that_put_the_same_on_debts_take_no_side() -> None:
    # A trip against the emergency fund says nothing about debt.
    assert side_tags({"A": Monthly(100, 900), "B": Monthly(100, 500)}) == {"A": (), "B": ()}
    assert side_tags({"A": Monthly(900, 0)}) == {"A": ()}
    assert side_tags({}) == {}


def test_paying_less_without_keeping_more_is_not_keeping_cash() -> None:
    assert side_tags({"A": Monthly(900, 0), "B": Monthly(300, 0)}) == {"A": FAST, "B": ()}
