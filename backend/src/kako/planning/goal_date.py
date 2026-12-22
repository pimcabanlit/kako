"""The date screen (docs/data-model.md, "What moved the date"): the day a goal that waits is
reached, what it still waits for, what the household's real months say, what it would take to be on
time, and every time the day moved, with why.

Pure: the household's rows in, the screen out. Every date and amount is the engine's.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, tzinfo
from typing import Final

from kako.agents.present import day, fact_value, money, months
from kako.engine.dates import add_months
from kako.engine.engine import compute
from kako.engine.looks import (
    Cause,
    Change,
    Look,
    learned_apart,
    look_back,
    months_apart,
    more_needed,
    whole_months,
)
from kako.engine.money import milestones
from kako.engine.months import AMOUNT, lines
from kako.engine.path import Need, NeedKind, Path
from kako.facts.model import EntityRow, FactRow
from kako.planning.months import averages, dates
from kako.planning.path import why_not
from kako.upkeep.sentences import PHRASES

TARGET_DATE: Final = "goal.target_date"
LEFTOVER: Final = "plan.leftover"
# The changes said in one short line: what a thing costs or brings in a month.
A_MONTH: Final = frozenset({*AMOUNT.values(), "plan.allocation"})
NEED_TITLES: Final[dict[NeedKind, str]] = {
    "debts": "Every debt is paid",
    "fund": "The emergency fund is full",
    "saved": "Its own amount is saved",
    "after": "What comes in afterwards is enough",
}


@dataclass(frozen=True)
class When:
    """A day the goal is reached, or why there is none."""

    on: date | None
    within: str | None  # "in 13 months", "already"
    why_not: str | None


@dataclass(frozen=True)
class NeedLine:
    kind: NeedKind
    title: str
    on: date | None  # the day it holds from; None: not by the path's last month
    held: bool  # already
    note: str | None = None  # why the debts are gone sooner than the money screen says


@dataclass(frozen=True)
class LearnedLine:
    """One number the real months would change."""

    entity_id: uuid.UUID
    attribute: str
    name: str
    told: str
    average: str
    without: date | None  # the day if only this one stayed as told
    later: int  # months the day moves by it alone


@dataclass(frozen=True)
class LearnedDate:
    """The day at the averages worth proposing (R-3)."""

    when: When
    later: int  # months later than at the numbers Kako has; below 0: sooner
    lines: tuple[LearnedLine, ...]
    waiting: int = 0  # how many of them wait for the household's yes
    kept: int = 0  # how many it turned down: it kept its own number


@dataclass(frozen=True)
class RangeLine:
    """The day if every month were like the better, or the worse, half of the real months (R-5)."""

    better: When
    worse: When
    months: int


@dataclass(frozen=True)
class Takes:
    """What more a month, earned or not spent, would reach the goal by its target date (D-5)."""

    amount: str | None  # None: no amount does
    learned: bool  # worked out at the averages of the real months


@dataclass(frozen=True)
class CauseLine:
    title: str
    detail: str
    moved: int  # months it moved the day on its own: later above 0, sooner below 0


@dataclass(frozen=True)
class MoveLine:
    """One look: what the day was then, and what it was before."""

    on: date
    when: When
    moved: int | None  # months since the look before; None: the first, or one of them has no day
    causes: tuple[CauseLine, ...]


@dataclass(frozen=True)
class RoadPoint:
    on: date
    owed: int
    saved: int
    owed_text: str
    saved_text: str


@dataclass(frozen=True)
class Road:
    """What is owed and saved: as it was, as the plan has it from here, and as the first plan had
    it."""

    behind: tuple[RoadPoint, ...]
    ahead: tuple[RoadPoint, ...]
    first: tuple[RoadPoint, ...]


@dataclass(frozen=True)
class GoalDate:
    as_of: date
    goal_id: uuid.UUID
    name: str
    when: When
    target: date | None  # the day the household set
    on_time: bool | None  # None: no such day, or no date
    late: str | None  # how long after it: "9 days", "4 months"
    needs: tuple[NeedLine, ...]
    learned: LearnedDate | None
    range: RangeLine | None
    takes: tuple[Takes, ...]
    moves: tuple[MoveLine, ...]  # oldest first
    road: Road


def when_of(path: Path, entities: Mapping[uuid.UUID, EntityRow]) -> When:
    """The day a path reaches its goal, or why it doesn't."""
    if path.ready is None:
        return When(None, None, why_not(path, entities))
    return When(path.ready_on, f"in {months(path.ready)}" if path.ready else "already", None)


def _apart(without: date | None, on: date | None) -> int:
    return 0 if without is None or on is None else months_apart(without, on)


def lateness(ready_on: date | None, target: date | None) -> str | None:
    """How long after the day the household set: in whole months, or in days within the first."""
    if ready_on is None or target is None or ready_on <= target:
        return None
    late = whole_months(target, ready_on)
    days = (ready_on - target).days
    return months(late) if late else f"{days} day" if days == 1 else f"{days} days"


def _point(on: date, owed: int, saved: int) -> RoadPoint:
    return RoadPoint(on, owed, saved, money(owed), money(saved))


def _ahead(path: Path) -> tuple[RoadPoint, ...]:
    return tuple(
        _point(
            m.on,
            sum(x.left for x in m.moves if x.kind == "debt"),
            sum(x.left for x in m.moves if x.kind != "debt"),
        )
        for m in path.months
    )


def change_words(change: Change) -> str:
    """ "amount a month: ₱14,000.00, now ₱17,300.00 from Jan 1, 2027"."""
    was, now = change.was, change.now
    said = [fact_value(was)] if was is not None else []
    if now is not None:
        said.append(f"{'now ' if said else ''}{fact_value(now)} from {day(now.valid_from)}")
    else:
        said.append("taken back")
    either = now or was
    phrase = PHRASES.get(either.attribute, either.attribute) if either is not None else ""
    return f"{phrase}: {', '.join(said)}"


def _cause(cause: Cause, when: When, entities: Mapping[uuid.UUID, EntityRow]) -> CauseLine:
    moved = _apart(cause.without, when.on)
    if cause.kind == "changed":
        about = entities[cause.entity_id].name if cause.entity_id else "The household"
        only = cause.changes[0]
        if len(cause.changes) == 1 and only.was and only.now and only.now.attribute in A_MONTH:
            title = f"{about}: {fact_value(only.was)} a month, now {fact_value(only.now)}"
            return CauseLine(title, f"From {day(only.now.valid_from)}", moved)
        return CauseLine(about, "; ".join(change_words(c) for c in cause.changes), moved)
    planned = sum(b.planned for b in cause.balances)
    held = sum(b.held for b in cause.balances)
    since = max(b.since for b in cause.balances)
    over = held - planned
    if cause.kind == "debts":
        title = f"{money(abs(over))} {'more' if over > 0 else 'less'} owed than planned"
        verb = "owes"
    else:
        title = f"{money(abs(over))} {'more' if over > 0 else 'less'} saved than planned"
        verb = "has"
    if not over:
        title = "The balances moved between them"
    detail = (
        f"The plan had {money(planned)} by now; the household {verb} {money(held)} ({day(since)})"
    )
    return CauseLine(title, detail, moved)


def _sooner(look: Look, on: date | None, entities: Sequence[EntityRow]) -> str | None:
    """The money screen dates each debt by what the plan puts on it (F-DEBT-2). The path also sweeps
    what a month leaves over (P-3), so its debts can be gone sooner, and the reader sees both."""
    rest = look.snapshot.get(None, LEFTOVER)
    if on is None or rest is None or rest.value_text != "next":
        return None
    ends = [m.on for m in milestones(compute(look.snapshot, entities), entities)
            if m.kind == "debt_paid"]  # fmt: skip
    sooner = months_apart(on, max(ends)) if ends else 0
    if sooner <= 0:
        return None
    return (
        f"{months(sooner)} sooner than at the plan's amounts alone: what a month leaves over goes "
        "to the debts too, 13th-month pay included"
    )


def _need(look: Look, need: Need, entities: Sequence[EntityRow]) -> NeedLine:
    on = None if need.month is None else add_months(look.on, need.month)
    note = _sooner(look, on, entities) if need.kind == "debts" and need.month else None
    return NeedLine(need.kind, NEED_TITLES[need.kind], on, need.month == 0, note)


def _move(look: Look, before: Look | None, entities: Mapping[uuid.UUID, EntityRow]) -> MoveLine:
    when = when_of(look.path, entities)
    moved = None
    if before is not None and before.path.ready_on is not None and when.on is not None:
        moved = months_apart(before.path.ready_on, when.on)
    return MoveLine(look.on, when, moved, tuple(_cause(c, when, entities) for c in look.causes))


def goal_date(
    household_id: uuid.UUID,
    facts: Sequence[FactRow],
    entities: Sequence[EntityRow],
    on: date,
    zone: tzinfo,
) -> GoalDate | None:
    """The screen on the household's date. None: no goal of its waits for anything."""
    looks = look_back(household_id, facts, entities, on, zone)
    if not looks:
        return None
    last, names = looks[-1], {e.id: e for e in entities}
    goal_id = last.goal_id
    when = when_of(last.path, names)
    set_for = last.snapshot.get(goal_id, TARGET_DATE)
    target = set_for.value_date if set_for else None

    found = lines(last.snapshot, entities, zone)
    better = averages(found, on)
    ways = dates(last.snapshot, entities, found)
    learned = None
    if ways.learned is not None:
        rows = []
        for one in learned_apart(last.snapshot, entities, better):
            line = next(x for x in found if x.entity_id == one.average.entity_id)
            rows.append(
                LearnedLine(
                    entity_id=line.entity_id,
                    attribute=one.average.attribute,
                    name=line.name,
                    told=money(line.held_amount),
                    average=money(line.average or 0),
                    without=one.without,
                    later=_apart(one.without, ways.learned.ready_on),
                )
            )
        rows.sort(key=lambda r: (-abs(r.later), r.name))
        learned = LearnedDate(
            when_of(ways.learned, names), _apart(when.on, ways.learned.ready_on), tuple(rows)
        )
    ranged = None
    if ways.halves is not None and ways.better is not None and ways.worse is not None:
        ranged = RangeLine(
            when_of(ways.better, names), when_of(ways.worse, names), len(ways.halves.months)
        )

    takes: list[Takes] = []
    for values in ((), better) if better else ((),):
        if target is None or target <= on:
            break
        more = more_needed(last.snapshot, entities, target, values)
        if more != 0:
            takes.append(Takes(None if more is None else money(more), learned=bool(values)))

    return GoalDate(
        as_of=on,
        goal_id=goal_id,
        name=names[goal_id].name,
        when=when,
        target=target,
        on_time=None if when.on is None or target is None else when.on <= target,
        late=lateness(when.on, target),
        needs=tuple(_need(last, n, entities) for n in last.path.needs),
        learned=learned,
        range=ranged,
        takes=tuple(takes),
        moves=tuple(
            _move(look, looks[i - 1] if i else None, names) for i, look in enumerate(looks)
        ),
        road=Road(
            behind=tuple(_point(k.on, k.owed, k.saved) for k in looks),
            ahead=_ahead(last.path),
            first=(
                _point(looks[0].on, looks[0].owed, looks[0].saved),
                *_ahead(looks[0].path),
            ),
        ),
    )  # fmt: skip


__all__ = [
    "CauseLine",
    "GoalDate",
    "LearnedDate",
    "LearnedLine",
    "MoveLine",
    "NeedLine",
    "RangeLine",
    "Road",
    "RoadPoint",
    "Takes",
    "When",
    "change_words",
    "goal_date",
    "lateness",
    "when_of",
]
