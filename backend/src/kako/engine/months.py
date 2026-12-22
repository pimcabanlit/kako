"""Real months against the plan (docs/data-model.md, "Real months against the plan", R-1 to R-5).

What a household says it spends and what it spends are two numbers. When a month is over and its
statements are in, the household knows what each line really came to (`expense.actual`,
`income.actual`). This module sets each real month beside what Kako held for it at the time, and
decides when the months are the better guide: a number somebody told Kako is replaced only by one
that would have predicted months it hadn't seen better than theirs did.

Pure like the rest of the engine: a snapshot in, values out. It proposes nothing and writes nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from decimal import Decimal
from typing import Final, Literal

from kako.engine.arith import round_half_up
from kako.engine.dates import add_months
from kako.engine.inputs import Override
from kako.facts.model import EntityRow, FactRow
from kako.facts.snapshot import Snapshot, take_snapshot

Kind = Literal["income", "expense"]
# For each kind of line, the amount a month the plan rests on and what a real month came to.
AMOUNT: Final[dict[Kind, str]] = {
    "income": "income.monthly_net",
    "expense": "expense.monthly_amount",
}
ACTUAL: Final[dict[Kind, str]] = {"income": "income.actual", "expense": "expense.actual"}

YEAR: Final = 12  # only the latest twelve real months say what a line comes to now
TESTED: Final = 2  # months the average must have been tried on, unseen, before it can be learned
RANGE: Final = 4  # real months a range needs: two for each half
FROM_MONTHS: Final = "months"  # the source of a number worked out from real months

WhyNot = Literal["few_months", "no_better", "agreed_ahead", "same"]


@dataclass(frozen=True)
class RealMonth:
    """One line's real month beside what Kako held for it on the month's first day."""

    month: date  # its first day
    actual: int
    actual_id: uuid.UUID
    expected: int | None  # None: Kako held no amount for the line that day
    expected_id: uuid.UUID | None

    @property
    def over(self) -> int | None:
        """How much more than expected (negative: less)."""
        return None if self.expected is None else self.actual - self.expected


@dataclass(frozen=True)
class Tried:
    """The number held now and the average of the months, tried on the same unseen months."""

    months: tuple[date, ...]  # each has at least one real month before it
    held_missed: int  # Σ |actual - the number held now|
    average_missed: int  # Σ |actual - the average of the months before it|

    @property
    def average_is_better(self) -> bool:
        """At least 10% less off in total, over at least two months."""
        return len(self.months) >= TESTED and self.average_missed * 10 < self.held_missed * 9


@dataclass(frozen=True)
class Line:
    """One income or expense, its real months and what they say about its number."""

    entity_id: uuid.UUID
    name: str
    kind: Kind
    held: FactRow  # the amount a month in force now
    held_until: date | None  # a new amount is already agreed from this day
    months: tuple[RealMonth, ...]  # every real month, oldest first
    stands_for: tuple[RealMonth, ...]  # the latest twelve that `held` is meant to describe
    tried: Tried
    average: int | None  # of `stands_for`, to the centavo; None: no months
    why_not: WhyNot | None  # None: the average is the better guide, and is worth proposing

    @property
    def held_amount(self) -> int:
        return self.held.value_money or 0


@dataclass(frozen=True)
class Halves:
    """The household's better and worse months: what each line came to on average in each."""

    months: tuple[date, ...]  # the months ranked, oldest first
    better: tuple[Override, ...]
    worse: tuple[Override, ...]
    better_left: int  # what those lines left a month on average, in the better half
    worse_left: int


def month_after(day: date) -> date:
    """The first day of the month that starts on or after `day`."""
    return day if day.day == 1 else add_months(day.replace(day=1), 1)


def average(amounts: Sequence[int]) -> int:
    """To the centavo, half up."""
    return round_half_up(Decimal(sum(amounts)) / Decimal(len(amounts)))


def try_on(months: Sequence[RealMonth], held: int, since: date) -> Tried:
    """R-3: each month from `since` that has one before it, predicted by the number held now and by
    the average of the months before it."""
    unseen = [(i, m) for i, m in enumerate(months) if i > 0 and m.month >= since]
    return Tried(
        months=tuple(m.month for _, m in unseen),
        held_missed=sum(abs(m.actual - held) for _, m in unseen),
        average_missed=sum(
            abs(m.actual - average([b.actual for b in months[:i]])) for i, m in unseen
        ),
    )


def worked_from(first: date, last: date) -> str:
    """The `source_ref` of a number worked out from the real months `first` to `last`."""
    return f"{FROM_MONTHS}:{first:%Y-%m}:{last:%Y-%m}"


def months_named(source_ref: str) -> tuple[date, date] | None:
    """The first and last month a `worked_from` reference names."""
    parts = source_ref.split(":")
    if len(parts) != 3 or parts[0] != FROM_MONTHS:
        return None
    first, last = (date.fromisoformat(f"{p}-01") for p in parts[1:])
    return first, last


def _stands_since(held: FactRow) -> date:
    """The first month a number is meant to describe: the first that starts on or after the day it
    took effect, or, for one worked out from real months, the first of those."""
    if held.source_kind == FROM_MONTHS and (named := months_named(held.source_ref)):
        return named[0]
    return month_after(held.valid_from)


def _knew(snapshot: Snapshot, first: date, zone: tzinfo) -> datetime:
    """The end of a month's first day in the household's time: what Kako held for that month."""
    then = datetime.combine(first + timedelta(days=1), time.min, zone)
    return then if snapshot.known_at is None else min(then, snapshot.known_at)


def _real_months(
    snapshot: Snapshot, entity: EntityRow, kind: Kind, zone: tzinfo
) -> tuple[RealMonth, ...]:
    """R-1 and R-2: the line's real months that are over, each beside what Kako held for it."""
    found = []
    for row in snapshot.known():
        if (row.entity_id, row.attribute) != (entity.id, ACTUAL[kind]):
            continue
        if row.valid_to is None or row.valid_to > snapshot.on:
            continue  # the month isn't over yet
        then = take_snapshot(
            snapshot.household_id,
            snapshot.rows,
            row.valid_from,
            _knew(snapshot, row.valid_from, zone),
        )
        expected = then.get(entity.id, AMOUNT[kind])
        found.append(
            RealMonth(
                row.valid_from,
                row.value_money or 0,
                row.id,
                expected.value_money if expected else None,
                expected.id if expected else None,
            )
        )
    return tuple(sorted(found, key=lambda m: m.month))


def lines(snapshot: Snapshot, entities: Iterable[EntityRow], zone: tzinfo) -> tuple[Line, ...]:
    """Each open income and expense that has real months and an amount now, incomes first, then by
    name. `zone` is the household's, for what Kako knew on a month's first day."""
    found = []
    for entity in sorted(entities, key=lambda e: (e.kind != "income", e.name, str(e.id))):
        if entity.kind not in ("income", "expense") or not entity.open_on(snapshot.on):
            continue
        kind: Kind = "income" if entity.kind == "income" else "expense"
        months = _real_months(snapshot, entity, kind, zone)
        held = snapshot.get(entity.id, AMOUNT[kind])
        if not months or held is None:
            continue
        since = _stands_since(held)
        stands_for = tuple(m for m in months if m.month >= since)[-YEAR:]
        until = snapshot.ends(held)
        tried = try_on(stands_for, held.value_money or 0, month_after(held.valid_from))
        mean = average([m.actual for m in stands_for]) if stands_for else None
        why_not: WhyNot | None = None
        if len(tried.months) < TESTED:
            why_not = "few_months"
        elif until is not None:
            why_not = "agreed_ahead"
        elif mean == held.value_money:
            why_not = "same"
        elif not tried.average_is_better:
            why_not = "no_better"
        found.append(
            Line(
                entity_id=entity.id,
                name=entity.name,
                kind=kind,
                held=held,
                held_until=until,
                months=months,
                stands_for=stands_for,
                tried=tried,
                average=mean,
                why_not=why_not,
            )
        )
    return tuple(found)


def halves(on: date, found: Iterable[Line]) -> Halves | None:
    """R-5: the household's months ranked by what they left, split in a better and a worse half,
    and each line's average in each. Whole months are ranked, not each line on its own, so a dear
    month for food with a cheap one for travel counts as the month it was. A line with fewer than
    four months keeps its number. None with fewer than four months that the others share; the
    middle month of an odd number is in neither half."""
    every = [line for line in found if len(line.stands_for) >= RANGE]
    if not every:
        return None
    by_line = {line.entity_id: {m.month: m.actual for m in line.stands_for} for line in every}
    shared = sorted(set.intersection(*(set(m) for m in by_line.values())))
    if len(shared) < RANGE:
        return None

    def left(month: date) -> int:
        return sum(
            by_line[line.entity_id][month] * (1 if line.kind == "income" else -1) for line in every
        )

    ranked = sorted(shared, key=lambda m: (left(m), m))
    half = len(ranked) // 2
    worse, better = ranked[:half], ranked[-half:]

    def as_if(which: Sequence[date]) -> tuple[Override, ...]:
        return tuple(
            Override(
                id=uuid.uuid5(line.entity_id, f"{AMOUNT[line.kind]}:{which[0]}:{which[-1]}"),
                entity_id=line.entity_id,
                attribute=AMOUNT[line.kind],
                value=average([by_line[line.entity_id][m] for m in which]),
                valid_from=on,
                until=line.held_until,
            )
            for line in every
        )

    return Halves(
        months=tuple(shared),
        better=as_if(better),
        worse=as_if(worse),
        better_left=average([left(m) for m in better]),
        worse_left=average([left(m) for m in worse]),
    )


__all__ = [
    "ACTUAL",
    "AMOUNT",
    "FROM_MONTHS",
    "RANGE",
    "TESTED",
    "YEAR",
    "Halves",
    "Line",
    "RealMonth",
    "Tried",
    "average",
    "halves",
    "lines",
    "month_after",
    "months_named",
    "try_on",
    "worked_from",
]
