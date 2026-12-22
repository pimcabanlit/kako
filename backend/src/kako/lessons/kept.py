"""A lesson as a household keeps it: what it says, and everything that happened to it since
(docs/data-model.md, "Lessons").

Pure: `db/lesson_store.py` reads these from the rows.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from kako.lessons.document import LessonDoc, same_place
from kako.lessons.model import Lesson

EventKind = Literal["tested", "used", "held", "failed", "withdrawn"]


@dataclass(frozen=True)
class Event:
    id: uuid.UUID
    kind: EventKind
    on: date
    person: str | None  # who said so; None when code recorded it
    words: str | None  # the person's own words, or what code compared: never shared
    tell_others: bool
    plan_id: uuid.UUID | None
    decision_id: uuid.UUID | None
    cost_less: int | None
    months_sooner: int | None
    passed: bool | None
    recorded_at: datetime


@dataclass(frozen=True)
class Kept:
    """A lesson the household keeps, with everything that happened to it, oldest first."""

    id: uuid.UUID
    lesson: Lesson
    own: bool
    shared_by: str  # who learned it: for one's own, the person who approved it
    shared: bool  # its document is in the shared datapack, put there by this household
    events: tuple[Event, ...]

    @property
    def withdrawn_on(self) -> date | None:
        return next((e.on for e in self.events if e.kind == "withdrawn"), None)

    @property
    def in_force(self) -> bool:
        return self.withdrawn_on is None

    @property
    def test(self) -> Event | None:
        """The last time the engine set it beside what happened."""
        return next((e for e in reversed(self.events) if e.kind == "tested"), None)

    def as_document(self) -> LessonDoc:
        return LessonDoc(self.lesson, self.shared_by)


@dataclass(frozen=True)
class Relied:
    """A plan or a decision of the household's that used a lesson."""

    kind: Literal["plan", "decision"]
    id: uuid.UUID
    words: str
    on: date
    status: str


def for_place(kept: Sequence[Kept], place: str, bill: str) -> tuple[Kept, ...]:
    """The household's lessons in force that count for a bill at a place (L-4)."""
    return tuple(
        k
        for k in kept
        if k.in_force and k.lesson.bill == bill and same_place(k.lesson.place, place)
    )


__all__ = ["Event", "EventKind", "Kept", "Relied", "for_place"]
