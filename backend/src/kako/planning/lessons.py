"""Lessons in words (docs/data-model.md, "Lessons"): what a household keeps, how each went, and what
relied on one that was withdrawn. `kako lessons` prints them.

Pure: the household's lessons in, plain text out.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from kako.agents.present import day, money
from kako.lessons.document import Found, standing
from kako.lessons.kept import Event, Kept, Relied
from kako.lessons.model import Lesson, Tried
from kako.planning.ways import terms_words

SHORT: Final = 8  # the characters of an id shown, and enough to name a lesson by


def headline(lesson: Lesson) -> str:
    """ "A hospital bill at San Roque Hospital: ask for a promissory note"."""
    return f"{lesson.about[0].upper()}{lesson.about[1:]}: ask for {lesson.ask_for}"


def _sooner(months: int | None) -> str:
    if not months:
        return "the goal on the same day" if months == 0 else "no month to compare"
    n = abs(months)
    return f"the goal {n} month{'s' if n > 1 else ''} {'sooner' if months > 0 else 'later'}"


def _cost(less: int) -> str:
    if less == 0:
        return "the same cost"
    return f"{money(abs(less))} {'less' if less > 0 else 'more'}"


def tried_words(result: Tried) -> str:
    """ "₱36,000.01 less, and the goal 1 month sooner"."""
    return f"{_cost(result.cost_less)}, and {_sooner(result.months_sooner)}"


def event_words(event: Event) -> str:
    """One thing that happened to a lesson, in a line."""
    who = f"{event.person}: " if event.person else ""
    said = f' "{event.words}"' if event.words and event.kind != "tested" else ""
    told = " (told the family)" if event.tell_others else ""
    if event.kind == "tested":
        result = Tried(event.cost_less or 0, event.months_sooner, passed=bool(event.passed))
        verdict = "it passed" if event.passed else "it didn't pass"
        return (
            f"{day(event.on)}: tested. {event.words}; the lesson's way: {tried_words(result)}, "
            f"so {verdict}"
        )
    if event.kind == "used":
        return f"{day(event.on)}: used by a {'plan' if event.plan_id else 'decision'}"
    if event.kind == "withdrawn":
        by = f"{who}withdrawn" if event.person else "withdrawn by the person who shared it"
        return f"{day(event.on)}: {by}{told}{said}"
    return f"{day(event.on)}: {who}it {event.kind}{told}{said}"


def state(kept: Kept) -> str:
    """Where a household's own copy stands."""
    if kept.withdrawn_on is not None:
        return f"withdrawn on {day(kept.withdrawn_on)}"
    if not kept.own:
        return f"from {kept.shared_by}"
    if kept.shared:
        return "yours, shared"
    return "yours, not shared"


def went(kept: Kept) -> str:
    """How it went here, as a count: "held 1 of 2 times, last tried on Jan 12, 2027"."""
    tries = [e for e in kept.events if e.kind in ("held", "failed")]
    if not tries:
        return "not asked for yet"
    held, last = sum(e.kind == "held" for e in tries), tries[-1]
    times = "1 time" if len(tries) == 1 else f"{len(tries)} times"
    note = "" if last.kind == "held" else ", and it failed the last time"
    return f"held {held} of {times}, last tried on {day(last.on)}{note}"


def kept_lines(kept: Kept) -> list[str]:
    return [
        f"{str(kept.id)[:SHORT]}  {headline(kept.lesson)} ({state(kept)})",
        f"  {terms_words(kept.lesson.terms)}; learned on {day(kept.lesson.learned_on)}",
        *(f"  - {event_words(e)}" for e in kept.events),
    ]


def found_lines(found: Found) -> list[str]:
    return [
        f"{str(found.lesson.ref)[:SHORT]}  {headline(found.lesson)}",
        f"  {terms_words(found.lesson.terms)}",
        f"  Shared by {found.shared_by}: {standing(found)}",
    ]


def relied_lines(relied: Sequence[Relied]) -> list[str]:
    """What to look at again now that a lesson no longer counts."""
    if not relied:
        return ["No plan or decision used it."]
    return [
        "Look again at what used it:",
        *(f"- {r.kind} of {day(r.on)} ({r.status}): {r.words}" for r in relied),
    ]


def pick[T](items: Iterable[tuple[str, T]], prefix: str) -> T | None:
    """The one item whose id starts with what a person typed; None when none does, or several."""
    typed = prefix.strip().lower()
    hits = [item for key, item in items if typed and key.startswith(typed)]
    return hits[0] if len(hits) == 1 else None


__all__ = [
    "event_words",
    "found_lines",
    "headline",
    "kept_lines",
    "pick",
    "relied_lines",
    "state",
    "tried_words",
    "went",
]
