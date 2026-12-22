"""Accepting an option: the question a decision is saved with."""

import pytest

from kako.db.accept_store import asked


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
