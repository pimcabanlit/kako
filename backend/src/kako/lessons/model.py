"""A lesson: what one person found out that another could use (docs/data-model.md, "Lessons").

A lesson is a rule the engine can run, not advice in words: at this place, for this kind of bill,
ask for this and you can pay on these terms. So the next person's Kako doesn't have to believe it or
interpret it. It works out what the terms would do to that person's own plan, beside every other
way to pay (`engine/ways.py`).

Pure: no database, Meko or clock.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

from kako.engine.ways import Terms, TermsError, Way
from kako.facts.proposals import LessonWrite, PayloadError, parse_lesson

BILL_WORDS: Final[Mapping[str, str]] = {
    "hospital": "a hospital bill",
    "school": "a school bill",
    "utility": "a utility bill",
    "rent": "the rent",
    "other": "a bill",
}


@dataclass(frozen=True)
class Lesson:
    ref: uuid.UUID  # the same for everyone who holds it
    place: str
    bill: str  # a key of BILL_WORDS
    ask_for: str  # what to ask the desk for
    terms: Terms
    learned_on: date

    @property
    def about(self) -> str:
        """ "a hospital bill at San Roque Hospital"."""
        return f"{BILL_WORDS[self.bill]} at {self.place}"

    @property
    def content(self) -> tuple[object, ...]:
        """What it says, whoever wrote it down."""
        return self.place, self.bill, self.ask_for, self.terms, self.learned_on


def lesson_of(write: LessonWrite) -> Lesson:
    """The lesson a payload or a stored row says, with terms somebody could be offered."""
    try:
        terms = Terms(write.down, write.months, write.monthly, write.kept)
    except TermsError as exc:
        raise PayloadError(f"its terms can't be offered: {exc}") from exc
    return Lesson(write.ref, write.place, write.bill, write.ask_for, terms, write.learned_on)


def check_lesson(payload: Any) -> LessonWrite:
    """A lesson proposal's payload, checked for its shape and its terms."""
    write = parse_lesson(payload)
    lesson_of(write)
    return write


def lesson_payload(lesson: Lesson, *, shared_by: str | None = None) -> dict[str, Any]:
    """The payload of a proposal that keeps a lesson: the household's own, or (`shared_by`) one
    somebody else shared."""
    t = lesson.terms
    payload = {
        "ref": str(lesson.ref),
        "origin": "own" if shared_by is None else "received",
        "place": lesson.place,
        "bill": lesson.bill,
        "ask_for": lesson.ask_for,
        "down": format(t.down.normalize(), "f"),
        "months": t.months,
        "monthly": format(t.monthly.normalize(), "f"),
        "kept": format(t.kept.normalize(), "f"),
        "learned_on": lesson.learned_on.isoformat(),
        "shared_by": shared_by,
    }
    check_lesson(payload)
    return payload


# --- What may leave the household ----------------------------------------------------------------


def _holds(text: str, name: str) -> bool:
    """The name stands in the text as words of its own, whatever its capitals."""
    return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE) is not None


def leaks(lesson: Lesson, people: Iterable[str], things: Iterable[str]) -> list[str]:
    """V-21: the household's own names in the lesson's words: a person's anywhere, and in what to
    ask for a thing's too (a pay, a debt, an account, a goal). The place is what the lesson is
    about, so a debt called after it gives nothing more away. The numbers are its terms and its day,
    which the person approves as written; no other number can stand in it (V-20)."""
    people = [n.strip() for n in people if n.strip()]
    things = [n.strip() for n in things if n.strip()]
    found = [n for n in people if _holds(f"{lesson.place}\n{lesson.ask_for}", n)]
    found += [n for n in things if _holds(lesson.ask_for, n)]
    return list(dict.fromkeys(found))


# --- Whether it holds up -------------------------------------------------------------------------


@dataclass(frozen=True)
class Tried:
    """A lesson's terms beside the way a bill was paid, or would have been (L-2)."""

    cost_less: int  # centavos; below 0 when the lesson's way costs more
    months_sooner: int | None  # to the goal that waits; None when either way has no month
    passed: bool


def tried(lesson: Way, paid: Way) -> Tried:
    """L-2: both ways walked by the engine on the same day's facts. The lesson passes when it is
    better in one of the two and worse in neither: cheaper, or the goal sooner (or in reach where
    the other way runs out of savings)."""
    less = paid.cost - lesson.cost
    if lesson.path.flag == "runs_out":
        return Tried(less, None, passed=False)
    sooner = None
    if lesson.path.ready is not None and paid.path.ready is not None:
        sooner = paid.path.ready - lesson.path.ready
    reached = lesson.path.ready is not None and paid.path.ready is None
    lost = lesson.path.ready is None and paid.path.ready is not None
    better = less > 0 or (sooner or 0) > 0 or reached or paid.path.flag == "runs_out"
    worse = less < 0 or (sooner or 0) < 0 or lost
    return Tried(less, sooner, passed=better and not worse)


__all__ = [
    "BILL_WORDS",
    "Lesson",
    "Tried",
    "check_lesson",
    "leaks",
    "lesson_of",
    "lesson_payload",
    "tried",
]
