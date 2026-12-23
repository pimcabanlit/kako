"""A demo household as rows in memory, built from its files the way the loader writes them: the
seed, then every change up to `through`, each a replacement or a new fact, then each real month.
For work that needs the household's facts and no database: the lesson test (`evals/lesson_test.py`)
and the unit tests, so neither can drift from the demo's files.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Any, Final

from kako.demo.files import DemoHousehold, seed_time
from kako.facts.attributes import CATALOG, VALUE_COLUMN
from kako.facts.model import EntityRow, FactRow, FactValue, SourceKind

NAMESPACE: Final = uuid.UUID("5a5d3f0e-7a3f-4b57-9d0c-6b1f7f0f4c11")


@dataclass
class InMemory:
    demo: DemoHousehold
    household_id: uuid.UUID
    entities: list[EntityRow] = field(default_factory=list)
    facts: list[FactRow] = field(default_factory=list)
    ids: dict[str, uuid.UUID] = field(default_factory=dict)  # by the files' entity keys


def same_ids(name: str) -> Callable[[], uuid.UUID]:
    """Ids that come out the same every time, for a household that has to be rebuilt exactly."""
    count = 0

    def new_id() -> uuid.UUID:
        nonlocal count
        count += 1
        return uuid.uuid5(NAMESPACE, f"{name}/{count}")

    return new_id


def in_memory(
    demo: DemoHousehold,
    through: datetime | None,
    *,
    household_id: uuid.UUID,
    new_id: Callable[[], uuid.UUID] = uuid.uuid4,
) -> InMemory:
    """The household with every change recorded by `through` (None: its seed alone)."""
    h = InMemory(demo, household_id)
    for e in demo.entities:
        h.ids[e.key] = new_id()
        h.entities.append(
            EntityRow(h.ids[e.key], household_id, e.kind, e.name, e.opened_on, e.closed_on)
        )

    def fact(
        entity: str | None,
        attribute: str,
        value: FactValue,
        valid_from: date,
        recorded_at: datetime,
        source: tuple[SourceKind, str],
        **more: Any,
    ) -> FactRow:
        columns: dict[str, Any] = dict.fromkeys(VALUE_COLUMN.values())
        columns[VALUE_COLUMN[CATALOG[attribute].value_type]] = value
        row: dict[str, Any] = {
            "valid_to": None, "replaces": None, "replaced_by": None, "status": "active",
            "retracted_at": None, "retraction_reason": None, "proposal_id": None,
            "life_event_id": None, **more,
        }  # fmt: skip
        return FactRow(
            id=new_id(), household_id=household_id, entity_id=h.ids[entity] if entity else None,
            attribute=attribute, valid_from=valid_from, recorded_at=recorded_at.astimezone(UTC),
            source_kind=source[0], source_ref=source[1], **columns, **row,
        )  # fmt: skip

    for s in demo.facts:
        h.facts.append(
            fact(s.entity, s.attribute, s.value, s.valid_from, seed_time(demo),
                 ("seed", s.source_ref))
        )  # fmt: skip
    if through is None:
        return h
    events: dict[str, uuid.UUID] = {}
    for c in demo.changes:
        if c.recorded_at > through:
            break
        if c.kind == "life_event":
            events[c.life_event or ""] = new_id()
            continue
        entity_id = h.ids[c.entity] if c.entity else None
        current = [
            (i, f) for i, f in enumerate(h.facts)
            if (f.entity_id, f.attribute) == (entity_id, c.attribute)
            and f.status == "active" and f.valid_to is None
        ]  # fmt: skip
        new = fact(
            c.entity, c.attribute, c.value, c.valid_from, c.recorded_at,
            (c.source_kind, c.source_ref), proposal_id=new_id(),
            life_event_id=events[c.life_event] if c.life_event else None,
        )  # fmt: skip
        if current and c.kind != "new_fact":
            index, old = current[0]
            new = replace(new, replaces=old.id)
            h.facts[index] = replace(
                old, valid_to=new.valid_from, replaced_by=new.id, status="replaced"
            )
        h.facts.append(new)
    kinds = {e.key: e.kind for e in demo.entities}
    for m in demo.months:
        if m.recorded_at <= through:
            h.facts += [
                fact(key, f"{kinds[key]}.actual", amount, m.first, m.recorded_at,
                     ("statement", m.source_ref), valid_to=m.end, proposal_id=new_id())
                for key, amount in m.actuals
            ]  # fmt: skip
    return h


__all__ = ["InMemory", "in_memory", "same_ids"]
