"""The path in words (`engine/path.py`; docs/data-model.md, "The path"): one row a month, the facts
a month read, and what a goal that waits needs. `kako path` prints them.

Pure: the walk and the household's rows in, plain text out.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from typing import Final

from kako.agents.present import FLAGS, day, fact_value, money, months
from kako.engine.path import Month, NeedKind, Path
from kako.facts.model import EntityRow, FactRow
from kako.upkeep.sentences import PHRASES, subject

NEEDS: Final[dict[NeedKind, str]] = {
    "debts": "every debt is paid",
    "fund": "the emergency fund covers the months after it",
    "saved": "its own amount is saved",
    "after": "what comes in afterwards covers what goes out",
}
HEADS: Final = ("", "month ends", "came in", "spent", "on debts", "set aside", "drawn",
                "unplanned", "still owed", "saved")  # fmt: skip


def month_row(month: Month) -> tuple[str, ...]:
    """One month's figures, in the order of `HEADS`."""
    debts = [m for m in month.moves if m.kind == "debt"]
    kept = [m for m in month.moves if m.kind != "debt"]
    return (
        str(month.number),
        day(month.on),
        money(month.income + month.thirteenth),
        money(month.expenses),
        money(sum(m.amount for m in debts)),
        money(sum(m.amount for m in kept)),
        money(month.from_savings),
        money(month.unplanned),
        money(sum(m.left for m in debts)),
        money(sum(m.left for m in kept)),
    )


def table(rows: Iterable[tuple[str, ...]]) -> list[str]:
    """`HEADS` and the rows, lined up."""
    every = [HEADS, *rows]
    widths = [max(len(r[i]) for r in every) for i in range(len(HEADS))]
    return ["  ".join(c.rjust(w) for c, w in zip(row, widths, strict=True)) for row in every]


def read_by(
    month: Month, facts: Mapping[uuid.UUID, FactRow], entities: Mapping[uuid.UUID, EntityRow]
) -> list[str]:
    """Every fact the month read: what it is about, its value and the day it starts."""
    found = [facts[i] for i in month.fact_ids]
    lines = []
    for f in found:
        about = subject(f, entities.get(f.entity_id) if f.entity_id else None)
        lines.append(f"{about}: {fact_value(f)}, from {day(f.valid_from)}")
    return sorted(lines)


def newly_read(
    month: Month,
    before: Month,
    facts: Mapping[uuid.UUID, FactRow],
    entities: Mapping[uuid.UUID, EntityRow],
) -> list[str]:
    """What the month read that the one before it didn't: a change already agreed has started."""
    lines = set(read_by(month, facts, entities))
    return sorted(lines - set(read_by(before, facts, entities)))


def why_not(path: Path, entities: Mapping[uuid.UUID, EntityRow]) -> str:
    """Why the path has no month for the goal, or stopped: the missing fact by name."""
    if path.missing is not None:
        m = path.missing
        phrase = PHRASES.get(m.attribute, m.attribute)
        about = entities[m.entity_id].name if m.entity_id else "the household"
        return f"a fact it needs is missing: {about} ({phrase})"
    return FLAGS.get(path.flag or "", path.flag or "not walked that far")


def reached(path: Path, entities: Mapping[uuid.UUID, EntityRow]) -> list[str]:
    """When the goal is reached, or why it never is, and the month each thing it needs is true."""
    if path.goal_id is None:
        return [f"The path stops there: {why_not(path, entities)}."] if path.flag else []
    goal = entities[path.goal_id]
    if path.ready is not None and path.ready_on is not None:
        when = day(path.ready_on)
        first = f"{goal.name}: {when}" + (
            f", in {months(path.ready)}." if path.ready else ", already."
        )
    else:
        first = f"{goal.name}: no month ({why_not(path, entities)})."
    lines = [first]
    for need in path.needs:
        if need.month is None:
            since = "not yet by the last month above"
        elif need.month == 0:
            since = "already"
        else:
            since = f"from month {need.month}"
        lines.append(f"  {NEEDS[need.kind]}: {since}")
    return lines


__all__ = ["HEADS", "NEEDS", "month_row", "newly_read", "reached", "read_by", "table", "why_not"]
