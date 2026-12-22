"""Accepting an option: the question a decision is saved with."""

from datetime import date

import pytest

from kako.db.accept_store import _worked_out_from, asked
from kako.facts.snapshot import take_snapshot
from tests.support.facts import HOUSEHOLD, at
from tests.test_engine_path import ON, _waiting


@pytest.mark.parametrize(
    ("message", "question"),
    [
        ("How hard should we pay down the card?", "How hard should we pay down the card?"),
        (
            "Mara here. How hard should we pay down the card? Jun thinks ₱4,000 is enough.",
            "How hard should we pay down the card?",
        ),
        # Two questions: the longer one says more of what was asked.
        (
            "Jun here. What does it change? Could we put ₱10,000.50 on the card, or all of it?",
            "Could we put ₱10,000.50 on the card, or all of it?",
        ),
        ("  Plan the 13th-month pay. ", "Plan the 13th-month pay."),  # no question: all of it
    ],
)
def test_the_question_a_message_asks(message: str, question: str) -> None:
    assert asked(message) == question


def test_a_plan_with_a_goal_that_waits_rests_on_what_is_ahead_too() -> None:
    f = _waiting()
    then = take_snapshot(HOUSEHOLD, f.facts, ON, at("2026-12-10"))
    f.change("Pay abroad", "income.monthly_net", 38_000_00, "2027-03-01")  # said on Dec 15
    now = take_snapshot(HOUSEHOLD, f.facts, ON, at("2027-01-01"))
    assert now.hash == then.hash  # nothing true on the plan's date has changed
    assert _worked_out_from(now) != _worked_out_from(then)
    # With no goal that waits, no figure reads March's pay: the plan still stands.
    f.facts = [x for x in f.facts if x.attribute != "goal.waits_for"]
    then = take_snapshot(HOUSEHOLD, f.facts, date(2027, 1, 1), at("2026-12-10"))
    now = take_snapshot(HOUSEHOLD, f.facts, date(2027, 1, 1), at("2027-01-01"))
    assert _worked_out_from(now) == _worked_out_from(then)
