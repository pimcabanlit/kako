"""Real months in words (`engine/months.py`; docs/data-model.md, "Real months against the plan"):
each line's months beside what Kako held for them, what they say about its number, and when the goal
that waits is reached at each. `kako months` prints them.

Pure: the household's rows in, plain text out.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from kako.agents.present import day, money
from kako.engine.inputs import Override
from kako.engine.months import AMOUNT, RANGE, Halves, Line, WhyNot, halves, month_after
from kako.engine.path import Path, walk
from kako.facts.model import EntityRow
from kako.facts.snapshot import Snapshot
from kako.planning.path import why_not

WHY_NOT: Final[dict[WhyNot, str]] = {
    "few_months": "too few months yet to try the average on",
    "no_better": "the average doesn't predict unseen months clearly better, so the number stays",
    "agreed_ahead": "a new amount is already agreed",
    "same": "the average is the number Kako has",
}
BETTER: Final = "the average predicts unseen months better: worth proposing"


def difference(over: int | None) -> str:
    """How far a month was from what Kako held for it."""
    if over is None:
        return "Kako held no amount then"
    if over == 0:
        return "as expected"
    return f"{money(abs(over))} {'over' if over > 0 else 'under'}"


def line_rows(line: Line) -> list[str]:
    """One line: its number, each real month, and what the months say."""
    out = [f"{line.name}: Kako has {money(line.held_amount)} a month"]
    for m in line.months:
        expected = "" if m.expected is None else f"  expected {money(m.expected):>13}"
        out.append(f"  {m.month:%b %Y}  {money(m.actual):>13}{expected}  {difference(m.over)}")
    if line.average is not None:
        out.append(
            f"  average of the last {len(line.stands_for)}: {money(line.average)}"
            if len(line.stands_for) > 1
            else "  one month since that number took effect"
        )
    if line.tried.months:
        out.append(
            f"  tried on {len(line.tried.months)} unseen: the average was off by "
            f"{money(line.tried.average_missed)} in all, {money(line.held_amount)} by "
            f"{money(line.tried.held_missed)}"
        )
    out.append(f"  {WHY_NOT[line.why_not] if line.why_not else BETTER}")
    return out


@dataclass(frozen=True)
class Dates:
    """The path at the numbers Kako holds, at what the months say, and in the better and worse
    halves of the months (`engine.months.halves`)."""

    held: Path
    learned: Path | None  # None: nothing to learn
    halves: Halves | None
    better: Path | None
    worse: Path | None


def averages(found: Iterable[Line], on: date) -> tuple[Override, ...]:
    """What the lines worth proposing would become, from the first month that starts on or after
    `on`."""
    starts = month_after(on)
    return tuple(
        Override(
            id=uuid.uuid5(line.entity_id, f"{AMOUNT[line.kind]}:{starts}"),
            entity_id=line.entity_id,
            attribute=AMOUNT[line.kind],
            value=line.average,
            valid_from=starts,
        )
        for line in found
        if line.why_not is None and line.average is not None
    )


def dates(snapshot: Snapshot, entities: Sequence[EntityRow], found: Sequence[Line]) -> Dates:
    """The same household walked four ways."""
    split = halves(snapshot.on, found)
    learned = averages(found, snapshot.on)
    return Dates(
        held=walk(snapshot, entities),
        learned=walk(snapshot, entities, learned) if learned else None,
        halves=split,
        better=walk(snapshot, entities, split.better) if split else None,
        worse=walk(snapshot, entities, split.worse) if split else None,
    )


def _when(path: Path, entities: Mapping[uuid.UUID, EntityRow]) -> str:
    if path.ready_on is not None:
        return day(path.ready_on)
    return f"no month ({why_not(path, entities)})"


def date_rows(found: Dates, entities: Mapping[uuid.UUID, EntityRow]) -> list[str]:
    """When the goal that waits is reached, each way. Nothing with no such goal."""
    if found.held.goal_id is None:
        return []
    out = [
        f"{entities[found.held.goal_id].name}",
        f"  at the numbers Kako has: {_when(found.held, entities)}",
    ]
    if found.learned is not None:
        out.append(f"  at the averages worth proposing: {_when(found.learned, entities)}")
    if found.halves is None or found.better is None or found.worse is None:
        out.append(f"  no range yet: it needs {RANGE} real months the lines share")
        return out
    n = len(found.halves.months)
    out.append(
        f"  if every month were like the better half of the last {n}: "
        f"{_when(found.better, entities)}"
    )
    out.append(f"  if every month were like the worse half: {_when(found.worse, entities)}")
    return out


__all__ = [
    "BETTER",
    "WHY_NOT",
    "Dates",
    "averages",
    "date_rows",
    "dates",
    "difference",
    "line_rows",
]
