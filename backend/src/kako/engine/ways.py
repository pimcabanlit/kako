"""One bill, paid in different ways (docs/data-model.md, "Ways to pay a bill", W-1 to W-3).

A bill that can't wait is where a family loses the most: the desk names one way to pay, and the
other ways stay unsaid. Each way is worked out the same way here: what is paid now, what is owed
after that and in how many payments, what it costs in all, and the path walked again with it, so
the ways can be set beside each other by what they do to the day a goal is reached.

Pure like the rest of the engine: a snapshot and the terms in, values out.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from typing import Final

from kako.engine.arith import round_half_up
from kako.engine.dates import add_months
from kako.engine.inputs import Override
from kako.engine.path import Path, walk
from kako.facts.model import EntityRow
from kako.facts.snapshot import Snapshot

MAX_MONTHS: Final = 60


class TermsError(ValueError):
    """Terms nobody could be offered, such as more than the whole bill paid now."""


@dataclass(frozen=True)
class Terms:
    """How a bill can be paid: a share now, the rest in equal payments a month. A lender may keep a
    share of what it lends, and may charge a flat rate a month on the amount lent."""

    down: Decimal = Decimal(1)  # the share of the bill paid now
    months: int = 0  # equal payments, one a month, the first a month from now
    monthly: Decimal = Decimal(0)  # flat: of the amount lent, every month, however much is left
    kept: Decimal = Decimal(0)  # the share of the loan the lender keeps before paying it out

    def __post_init__(self) -> None:
        if not 0 <= self.down <= 1:
            raise TermsError("the share paid now is between 0 and 1")
        if not 0 <= self.kept < 1:
            raise TermsError("the share a lender keeps is at least 0 and less than 1")
        if not 0 <= self.monthly <= 1:
            raise TermsError("the rate a month is between 0 and 1")
        if not 0 <= self.months <= MAX_MONTHS:
            raise TermsError(f"the payments are 0 to {MAX_MONTHS}")
        if (self.down < 1) != (self.months > 0):
            raise TermsError("what isn't paid now needs payments, and payments need an amount")


@dataclass(frozen=True)
class Way:
    """One way to pay the bill, and the household's path with it."""

    name: str
    terms: Terms
    now: int  # paid now
    borrowed: int  # what is lent for the rest, before the lender keeps its share
    owed: int  # what is paid back after today, in all
    payment: int  # a month; the last one is what is left
    cost: int  # over the bill itself: what this way of paying costs
    path: Path


def owes(bill: int, terms: Terms) -> tuple[int, int, int, int]:
    """W-1 and W-2: what is paid now, lent and paid back, and the payment a month."""
    now = round_half_up(bill * terms.down)
    borrowed = round_half_up((bill - now) / (1 - terms.kept))
    owed = round_half_up(borrowed * (1 + terms.monthly * terms.months))
    payment = 0
    if terms.months:
        payment = int((Decimal(owed) / terms.months).to_integral_value(ROUND_CEILING))
    return now, borrowed, owed, payment


def pay(
    snapshot: Snapshot, entities: Iterable[EntityRow], bill: int, name: str, terms: Terms
) -> Way:
    """W-3: the path with the bill paid this way from today. What is paid now is spending in the
    first month, and what is owed is a debt with no further interest: its cost is already in it.

    It is paid by the lender's schedule, and nothing is put ahead of it: at a flat rate, or none,
    that saves nothing. Once it is paid the household is back on its own plan. Were its payment to
    move on to the next open thing, as a paid debt's does (P-3), the dearer loan with the larger
    payment could look like the faster way home."""
    if bill <= 0:
        raise TermsError("a bill is more than ₱0")
    now, borrowed, owed, payment = owes(bill, terms)
    on, household = snapshot.on, snapshot.household_id
    extra: list[EntityRow] = []
    values: list[tuple[uuid.UUID, str, int | Decimal | str]] = []
    if now:
        line = EntityRow(uuid.uuid5(household, "bill:now"), household, "expense",
                         f"{name}: paid now", on, add_months(on, 1))  # fmt: skip
        extra.append(line)
        values += [
            (line.id, "expense.monthly_amount", now),
            (line.id, "expense.essential", "no"),
        ]
    if owed:
        debt = EntityRow(uuid.uuid5(household, "bill:owed"), household, "debt", name, on, None)
        extra.append(debt)
        values += [
            (debt.id, "debt.balance", owed),
            (debt.id, "debt.monthly_rate", Decimal(0)),
            (debt.id, "debt.minimum_payment", payment),
        ]
    overrides = [
        Override(uuid.uuid5(entity_id, attribute), entity_id, attribute, value, on)
        for entity_id, attribute, value in values
    ]
    scheduled = frozenset(e.id for e in extra if e.kind == "debt")
    path = walk(snapshot, [*entities, *extra], overrides, scheduled=scheduled)
    return Way(name, terms, now, borrowed, owed, payment, now + owed - bill, path)


def ways(
    snapshot: Snapshot,
    entities: Sequence[EntityRow],
    bill: int,
    offers: Sequence[tuple[str, Terms]],
) -> tuple[Way, ...]:
    """Every way on offer, in the order given."""
    return tuple(pay(snapshot, entities, bill, name, terms) for name, terms in offers)


__all__ = ["MAX_MONTHS", "Terms", "TermsError", "Way", "owes", "pay", "ways"]
