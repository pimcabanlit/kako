"""Why the date moved (docs/data-model.md, "What moved the date", D-1 to D-5).

A goal that waits has one answer, a date, and the household hears a new one every time it tells Kako
something. This module looks at the household on each day something was recorded, as it was known
that day, and says what made the date what it is: where the plan said the debts and the savings
would be by then and where they are, and every number that changed. Each is tried on its own: the
same day walked again as if that one thing hadn't happened.

Pure like the rest of the engine: the household's facts in, values out.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Final, Literal

from kako.engine.dates import add_months
from kako.engine.inputs import Override
from kako.engine.path import Path, walk
from kako.facts.model import EntityRow, FactRow
from kako.facts.snapshot import Snapshot, known, take_snapshot

BALANCE: Final = {"debt": "debt.balance", "account": "account.balance", "goal": "goal.saved_amount"}
# What says how things turned out, not what is planned: a balance is set beside the plan (D-3), and
# a real month is what "Real months against the plan" reads.
SEEN: Final = frozenset({*BALANCE.values(), "expense.actual", "income.actual"})
STEP: Final = 10_000  # D-5 is worked out in whole ₱100
MOST: Final = 50_000_000  # and no further than ₱500,000 a month


@dataclass(frozen=True)
class Balance:
    """One debt or savings: what the plan before had for it by this day, and what Kako holds."""

    entity_id: uuid.UUID
    kind: Literal["debt", "account", "goal"]
    planned: int
    held: int
    since: date  # the day the balance held is from


@dataclass(frozen=True)
class Change:
    """One number that is different from the look before: a pay, a spend, a debt's terms, a plan."""

    was: FactRow | None  # None: it is new
    now: FactRow | None  # None: it was taken back


@dataclass(frozen=True)
class Cause:
    """One thing that changed between two looks, and the month without it."""

    kind: Literal["debts", "savings", "changed"]
    entity_id: uuid.UUID | None  # for `changed`: the thing it is about; None: the household
    balances: tuple[Balance, ...]
    changes: tuple[Change, ...]
    without: date | None  # the date had only this one thing not happened; None: no month at all


@dataclass(frozen=True)
class Look:
    """D-1: the household on one day, as it was known by the end of that day."""

    on: date
    goal_id: uuid.UUID
    snapshot: Snapshot
    path: Path
    owed: int
    saved: int
    causes: tuple[Cause, ...]  # since the look before, the one that moved the date most first


def months_apart(a: date, b: date) -> int:
    """Calendar months from a's month to b's."""
    return (b.year - a.year) * 12 + b.month - a.month


def whole_months(a: date, b: date) -> int:
    """How many whole months have gone by from a to b."""
    n = max(months_apart(a, b), 0)
    return n if n == 0 or add_months(a, n) <= b else n - 1


def _balances(snapshot: Snapshot, entities: Iterable[EntityRow]) -> dict[uuid.UUID, FactRow]:
    """The balance held for each open debt, account and goal."""
    found = {}
    for e in entities:
        fact = snapshot.get(e.id, BALANCE[e.kind]) if e.kind in BALANCE else None
        if fact is not None and e.open_on(snapshot.on):
            found[e.id] = fact
    return found


def _planned(
    before: Look, after: Snapshot, entities: Sequence[EntityRow]
) -> dict[uuid.UUID, Balance]:
    """D-3: every balance both looks know, beside what the path before had for it once the whole
    months between them were over. A debt the path had paid by then is planned at 0."""
    gone_by = whole_months(before.on, after.on)
    if gone_by > len(before.path.months):
        return {}
    was, now = _balances(before.snapshot, entities), _balances(after, entities)
    left = {i: f.value_money or 0 for i, f in was.items()}
    if gone_by:
        moves = {m.entity_id: m.left for m in before.path.months[gone_by - 1].moves}
        left = {i: moves.get(i, 0) for i in left}
    kinds = {e.id: e.kind for e in entities}
    return {
        i: Balance(i, kinds[i], left[i], fact.value_money or 0, fact.valid_from)  # type: ignore[arg-type]
        for i, fact in now.items()
        if i in left
    }


def _unsaid(
    facts: Iterable[FactRow], since: datetime, by: datetime, only: frozenset[uuid.UUID]
) -> list[FactRow]:
    """The household's facts as if what was recorded or taken back between two looks, about the
    facts in `only`, hadn't been."""
    rows = list(facts)
    unsaid = {f.id for f in rows if f.id in only and since < f.recorded_at <= by}
    reopened = {f.replaces for f in rows if f.id in unsaid}
    kept = []
    for f in rows:
        if f.id in unsaid:
            continue
        if f.id in reopened:  # only an open value can be replaced, so it was open until then
            f = replace(f, valid_to=None)
        if f.id in only and f.retracted_at is not None and since < f.retracted_at <= by:
            f = replace(f, retracted_at=None)
        kept.append(f)
    return kept


def _changes(
    before: Snapshot, after: Snapshot
) -> dict[uuid.UUID | str, tuple[tuple[Change, ...], frozenset[uuid.UUID]]]:
    """Every number that isn't a balance or a real month and is different between two looks,
    whenever it starts: by the thing it is about (or the household's own attribute), with the facts
    to unsay."""
    was: dict[uuid.UUID | None, FactRow] = {
        f.id: f for f in before.known() if f.attribute not in SEEN
    }
    now = {f.id: f for f in after.known() if f.attribute not in SEEN}
    moved = [f for i, f in was.items() if i not in now] + [
        f for i, f in now.items() if i not in was
    ]
    groups: dict[uuid.UUID | str, list[FactRow]] = {}
    for f in moved:
        groups.setdefault(f.entity_id or f.slot, []).append(f)
    out = {}
    for key, rows in groups.items():
        new = sorted((f for f in rows if f.id in now), key=lambda f: (f.attribute, f.valid_from))
        # Taken back: a mistake. Of a house rule that ended, the amount it had last.
        gone = {f.slot: f for f in sorted(rows, key=lambda f: f.valid_from) if f.id in was}
        # A corrected number stands beside the mistake; any other beside the one it replaced.
        changes = [Change(gone.pop(f.slot, None) or was.get(f.replaces), f) for f in new]
        changes += [Change(f, None) for _, f in sorted(gone.items())]
        out[key] = (tuple(changes), frozenset(f.id for f in rows))
    return out


def _causes(
    before: Look,
    after: Snapshot,
    path: Path,
    facts: Sequence[FactRow],
    entities: Sequence[EntityRow],
    since: datetime,
    by: datetime,
) -> tuple[Cause, ...]:
    """D-3 and D-4."""
    found: list[Cause] = []
    planned = _planned(before, after, entities)
    for kind, held_in in (("debts", ("debt",)), ("savings", ("account", "goal"))):
        off = [b for b in planned.values() if b.kind in held_in and b.held != b.planned]
        if not off:
            continue
        as_planned = [
            Override(
                uuid.uuid5(b.entity_id, "as planned"), b.entity_id, BALANCE[b.kind], b.planned,
                after.on,
            )
            for b in off
        ]  # fmt: skip
        found.append(
            Cause(
                kind=kind,  # type: ignore[arg-type]
                entity_id=None,
                balances=tuple(b for b in planned.values() if b.kind in held_in),
                changes=(),
                without=walk(after, entities, as_planned).ready_on,
            )
        )
    for key, (changes, ids) in _changes(before.snapshot, after).items():
        rows = _unsaid(facts, since, by, ids)
        told = {f.entity_id for f in rows if known(f, by)}
        still = [e for e in entities if e.id in told]  # a thing nobody had told Kako about yet
        without = walk(take_snapshot(after.household_id, rows, after.on, by), still)
        entity_id = key if isinstance(key, uuid.UUID) else None
        found.append(Cause("changed", entity_id, (), changes, without.ready_on))
    return tuple(sorted(found, key=lambda c: (-_moved(path.ready_on, c.without), c.kind)))


def _moved(date_now: date | None, without: date | None) -> int:
    """How far one thing moved the date on its own, whichever way."""
    if date_now is None or without is None:
        return 0 if date_now == without else 10_000
    return abs(months_apart(without, date_now))


def look_back(
    household_id: uuid.UUID,
    facts: Sequence[FactRow],
    entities: Sequence[EntityRow],
    on: date,
    zone: tzinfo,
) -> tuple[Look, ...]:
    """D-1 to D-4: the household on each day something was recorded, and on its own date, oldest
    first, from the first day it had a goal that waits. No look is later than the household's date:
    what was recorded after it counts on it."""
    days: dict[date, date] = {}  # the last day recorded on, for each day looked at
    for f in facts:
        for at in (f.recorded_at, f.retracted_at):
            if at is not None:
                told = at.astimezone(zone).date()
                days[min(told, on)] = max(told, days.get(min(told, on), told))
    days.setdefault(on, on)
    out: list[Look] = []
    since: datetime | None = None
    for day in sorted(days):
        by = datetime.combine(days[day] + timedelta(days=1), time(), zone)
        # What is recorded at midnight belongs to the day it starts.
        by -= timedelta(microseconds=1)
        snapshot = take_snapshot(household_id, facts, day, by)
        told_of = {f.entity_id for f in facts if known(f, by)}
        there = [e for e in entities if e.id in told_of]
        path = walk(snapshot, there)
        if path.goal_id is None:
            out, since = [], None  # no goal waits yet, or it no longer does
            continue
        causes: tuple[Cause, ...] = ()
        if out and since is not None:
            causes = _causes(out[-1], snapshot, path, facts, there, since, by)
        held = _balances(snapshot, there)
        kinds = {e.id: e.kind for e in there}
        owed = sum(f.value_money or 0 for i, f in held.items() if kinds[i] == "debt")
        saved = sum(f.value_money or 0 for i, f in held.items() if kinds[i] != "debt")
        out.append(Look(day, path.goal_id, snapshot, path, owed, saved, causes))
        since = by
    return tuple(out)


@dataclass(frozen=True)
class Learned:
    """One average worth proposing, and the date if every other one were used and this weren't."""

    average: Override
    without: date | None


def learned_apart(
    snapshot: Snapshot, entities: Sequence[EntityRow], averages: Sequence[Override]
) -> tuple[Learned, ...]:
    """D-4 for the averages of real months: each left out in turn."""
    return tuple(
        Learned(o, walk(snapshot, entities, [x for x in averages if x.id != o.id]).ready_on)
        for o in averages
    )


def more_needed(
    snapshot: Snapshot,
    entities: Sequence[EntityRow],
    by: date,
    overrides: Sequence[Override] = (),
) -> int | None:
    """D-5: the smallest amount more a month, earned or not spent, in whole ₱100, that reaches the
    goal that waits by `by`. 0: it already is. None: no amount up to ₱500,000 does, or what a month
    leaves over goes nowhere by the household's own plan, so more of it would change nothing."""
    more = EntityRow(
        uuid.uuid5(snapshot.household_id, "more a month"), snapshot.household_id, "income",
        "More a month", snapshot.on, None,
    )  # fmt: skip

    def reached(amount: int) -> bool:
        extra = Override(
            uuid.uuid5(more.id, "amount"), more.id, "income.monthly_net", amount, snapshot.on
        )
        path = walk(snapshot, [*entities, more], [*overrides, extra])
        return path.ready_on is not None and path.ready_on <= by

    if reached(0):
        return 0
    if not reached(MOST):
        return None
    low, high = 0, MOST // STEP  # low doesn't, high does
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (low, middle) if reached(middle * STEP) else (middle, high)
    return high * STEP


__all__ = [
    "Balance",
    "Cause",
    "Change",
    "Learned",
    "Look",
    "learned_apart",
    "look_back",
    "months_apart",
    "more_needed",
    "whole_months",
]
