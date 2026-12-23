"""The bill screen (docs/data-model.md, "Ways to pay a bill"): one bill, each way it can be paid
beside the others, and the day each brings the goal that waits.

Pure: the household on a day and the ways on offer in, the screen out. Every date and amount is the
engine's, and Kako doesn't choose: it says which way costs least and which is soonest.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from kako.agents.present import day, money, months
from kako.engine.looks import months_apart
from kako.engine.path import Path, walk
from kako.engine.ways import Terms, TermsError, Way, ways
from kako.facts.model import EntityRow
from kako.facts.snapshot import Snapshot
from kako.lessons.kept import Kept
from kako.planning.goal_date import When, when_of
from kako.planning.lessons import state, went
from kako.planning.ways import comes_first, set_apart, terms_words

ALL_NOW: Final = "All of it now"
MAX_OFFERS: Final = 4
MAX_LESSONS: Final = 3  # with ALL_NOW and the offers, still few enough to set beside each other
MAX_NAME: Final = 60


@dataclass(frozen=True)
class Offer:
    """A way the household could pay: one it was offered, or one a lesson says to ask for."""

    name: str
    terms: Terms
    lesson: Kept | None = None


@dataclass(frozen=True)
class LessonMark:
    """The lesson behind a way."""

    id: uuid.UUID
    ask_for: str
    state: str  # "from Jun", "yours, shared"
    went: str  # "held 1 of 1 time", "not asked for yet"


@dataclass(frozen=True)
class WayLine:
    name: str
    terms: str  # in words
    now: str
    payment: str | None  # a month; None: nothing after today
    months: str | None
    cost: str  # over the bill itself
    free: bool  # it costs nothing over the bill
    when: When
    later: int | None  # months after the day with no bill; None: no such day, on either side
    doable: bool  # the savings don't run out on the way
    cheapest: bool  # of the ways that can be done, when they differ
    soonest: bool
    lesson: LessonMark | None


@dataclass(frozen=True)
class BillScreen:
    on: date
    amount: str
    goal: str | None  # the goal that waits, if the household has one
    target: date | None
    without: When | None  # the day with no bill
    ways: tuple[WayLine, ...]
    apart: str | None  # the best of them beside the worst
    first: str | None  # said when the goal is reached before the bill


def offers_for(asked: Sequence[tuple[str, Terms]], lessons: Sequence[Kept]) -> tuple[Offer, ...]:
    """Everything set beside each other: all of it now, what the household was offered, and what
    its lessons in force for this place and bill say to ask for."""
    if len(asked) > MAX_OFFERS:
        raise TermsError(f"at most {MAX_OFFERS} offers at a time")
    found = [Offer(ALL_NOW, Terms())]
    for name, terms in asked:
        name = " ".join(name.split())
        if not 1 <= len(name) <= MAX_NAME:
            raise TermsError(f"name each way to pay, in 1 to {MAX_NAME} characters")
        found.append(Offer(name, terms))
    found += _lesson_offers(lessons)
    names = [o.name.lower() for o in found]
    if len(set(names)) != len(names):
        raise TermsError("two ways to pay share a name")
    return tuple(found)


def _lesson_offers(lessons: Sequence[Kept]) -> list[Offer]:
    """Each lesson's way to pay, named by what it says to ask for. Two that say the same words and
    the same terms are one way; two with the same words and other terms each say when they were
    learned, so neither stops the bill from being compared."""
    ways: dict[tuple[str, Terms], Kept] = {}
    for k in lessons:
        ways.setdefault((k.lesson.ask_for.casefold(), k.lesson.terms), k)
    first = list(ways.values())[:MAX_LESSONS]
    words = [k.lesson.ask_for.casefold() for k in first]
    days = [(w, k.lesson.learned_on) for w, k in zip(words, first, strict=True)]
    named = []
    for k, w, learned in zip(first, words, days, strict=True):
        name = f"Ask for {k.lesson.ask_for}"
        if words.count(w) > 1:
            which = f", {str(k.lesson.ref)[:4]}" if days.count(learned) > 1 else ""
            name += f" (learned {day(k.lesson.learned_on)}{which})"
        named.append(Offer(name, k.lesson.terms, k))
    return named


def _doable(way: Way) -> bool:
    return way.path.flag != "runs_out"


def _soon(way: Way) -> int:
    """Months to the goal, for ordering; a way with no day comes last."""
    return way.path.ready if way.path.ready is not None else 10_000


def _apart(found: Sequence[Way]) -> str | None:
    able = sorted((w for w in found if _doable(w)), key=lambda w: (_soon(w), w.cost))
    return set_apart(able[0], able[-1]) if len(able) > 1 else None


def bill_screen(
    snapshot: Snapshot,
    entities: Sequence[EntityRow],
    bill: int,
    offers: Sequence[Offer],
    on: date | None = None,
) -> tuple[BillScreen, tuple[Way, ...]]:
    """The screen, and the ways it was drawn from. Every path starts on the snapshot's day, so the
    day with no bill is the one the date screen shows; the bill falls on its own (None: that day).
    """
    names = {e.id: e for e in entities}
    without = walk(snapshot, entities)
    found = ways(snapshot, entities, bill, [(o.name, o.terms) for o in offers], on)
    able = [w for w in found if _doable(w)]
    costs, days = {w.cost for w in able}, {_soon(w) for w in able}
    goal = names.get(without.goal_id) if without.goal_id else None
    set_for = snapshot.get(goal.id, "goal.target_date") if goal else None

    def line(way: Way, offer: Offer) -> WayLine:
        n = way.terms.months
        kept = offer.lesson
        return WayLine(
            name=way.name,
            terms=terms_words(way.terms),
            now=money(way.now),
            payment=money(way.payment) if n else None,
            months=months(n) if n else None,
            cost=money(way.cost),
            free=way.cost == 0,
            when=when_of(way.path, names) if goal or way.path.flag else When(None, None, None),
            later=_later(without, way.path),
            doable=_doable(way),
            cheapest=_doable(way) and len(costs) > 1 and way.cost == min(costs),
            soonest=_doable(way) and goal is not None and len(days) > 1 and _soon(way) == min(days),
            lesson=None
            if kept is None
            else LessonMark(kept.id, kept.lesson.ask_for, state(kept), went(kept)),
        )

    screen = BillScreen(
        on=on or snapshot.on,
        amount=money(bill),
        goal=goal.name if goal else None,
        target=set_for.value_date if set_for else None,
        without=when_of(without, names) if goal else None,
        ways=tuple(line(w, o) for w, o in zip(found, offers, strict=True)),
        apart=_apart(found),
        first=comes_first(found, names),
    )
    return screen, found


def _later(without: Path, path: Path) -> int | None:
    if without.ready_on is None or path.ready_on is None:
        return None
    return months_apart(without.ready_on, path.ready_on)


def why_not_chosen(way: Way, chosen: Way) -> str | None:
    """What the engine says against a way the household turned down, beside the one it chose; None
    when it says nothing against it."""
    if not _doable(way):
        return "The savings run out on the way" if _doable(chosen) else None
    parts = []
    if way.cost > chosen.cost:
        parts.append(f"It costs {money(way.cost - chosen.cost)} more")
    later = _later(chosen.path, way.path)
    if later is not None and later > 0:
        parts.append(f"{'the' if parts else 'The'} goal comes {months(later)} later")
    return ", and ".join(parts) or None


__all__ = [
    "ALL_NOW",
    "MAX_LESSONS",
    "MAX_NAME",
    "MAX_OFFERS",
    "BillScreen",
    "LessonMark",
    "Offer",
    "WayLine",
    "bill_screen",
    "offers_for",
    "why_not_chosen",
]
