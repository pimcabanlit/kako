"""The bill screen (docs/data-model.md, "Ways to pay a bill"): the family's ₱70,000 hospital bill
each way it can be paid, with a lesson among them, and what the engine says against a way that isn't
taken."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from itertools import pairwise

import pytest

from kako.demo.files import FAMILY_DIR, read_demo
from kako.engine.path import walk
from kako.engine.ways import Terms, TermsError, Way
from kako.facts.snapshot import take_snapshot
from kako.lessons.kept import Event, Kept
from kako.lessons.model import Lesson
from kako.planning.bill import (
    ALL_NOW,
    MAX_LESSONS,
    MAX_NAME,
    MAX_OFFERS,
    BillScreen,
    bill_screen,
    offers_for,
    why_not_chosen,
)
from tests.support.facts import HOUSEHOLD, at
from tests.support.villanueva import Villanueva, build

BILL, TODAY, ON = 70_000_00, date(2026, 12, 3), date(2027, 1, 12)
APP = Terms(Decimal(0), 6, Decimal("0.06"), Decimal("0.15"))
NOTE = Terms(Decimal("0.3"), 6)
LESSON = Lesson(
    uuid.UUID(int=0), "San Roque Hospital", "hospital", "a promissory note", NOTE, date(2026, 12, 5)
)
HELD = Event(
    id=uuid.UUID(int=2), kind="held", on=date(2027, 1, 10), recorded_at=at("2027-01-10"),
    person="Jun", words="It worked.", tell_others=False, plan_id=None, decision_id=None,
    cost_less=None, months_sooner=None, passed=None,
)  # fmt: skip
KEPT = Kept(uuid.UUID(int=1), LESSON, own=False, shared_by="Jun", shared=False, events=(HELD,))


@pytest.fixture(scope="module")
def family() -> Villanueva:
    return build(demo=read_demo(FAMILY_DIR))


def _screen(
    household: Villanueva, *asked: tuple[str, Terms], lesson: Kept | None = None
) -> BillScreen:
    snapshot = take_snapshot(HOUSEHOLD, household.facts, TODAY)
    offers = offers_for(asked, [lesson] if lesson else [])
    return bill_screen(snapshot, household.entities, BILL, offers, ON)[0]


def test_the_bill_each_way_beside_the_others(family: Villanueva) -> None:
    screen = _screen(family, ("The lending app", APP), lesson=KEPT)
    assert (screen.on, screen.amount) == (ON, "₱70,000.00")
    # With no bill: the day the date screen shows, counted from the same day.
    snapshot = take_snapshot(HOUSEHOLD, family.facts, TODAY)
    assert walk(snapshot, family.entities).ready_on == date(2028, 1, 3)
    assert screen.goal == "Mara comes home for good"
    assert (screen.target, screen.without and screen.without.on) == (
        date(2027, 12, 25), date(2028, 1, 3),
    )  # fmt: skip
    now, app, note = screen.ways
    # The savings can't stretch to all of it, so nothing is said for it but why.
    assert (now.name, now.doable, now.when.on) == (ALL_NOW, False, None)
    assert now.when.why_not == "the savings run out on the way"
    assert (now.payment, now.months, now.cheapest, now.soonest) == (None, None, False, False)

    assert (app.name, app.now, app.payment, app.months, app.cost) == (
        "The lending app", "₱0.00", "₱18,666.67", "6 months", "₱42,000.00",
    )  # fmt: skip
    assert (app.when.on, app.later) == (date(2028, 5, 3), 4)
    assert (app.doable, app.free, app.cheapest, app.soonest, app.lesson) == (
        True, False, False, False, None,
    )  # fmt: skip

    assert (note.name, note.now, note.payment, note.cost, note.free) == (
        "Ask for a promissory note", "₱21,000.00", "₱8,166.67", "₱0.00", True,
    )  # fmt: skip
    assert (note.when.on, note.later, note.cheapest, note.soonest) == (
        date(2028, 3, 3), 2, True, True,
    )  # fmt: skip
    assert note.lesson is not None
    assert (note.lesson.id, note.lesson.state) == (KEPT.id, "from Jun")
    assert note.lesson.went == "held 1 of 1 time, last tried on Jan 10, 2027"
    assert screen.apart == (
        "Ask for a promissory note: 2 months sooner and ₱42,000.00 cheaper than The lending app"
    )


def test_a_bill_after_the_goal_is_compared_on_cost(family: Villanueva) -> None:
    """Mara is home on January 3, 2028: a bill that November moves nothing, and the screen says what
    it leaves out. Before the goal it says nothing of the kind."""
    snapshot = take_snapshot(HOUSEHOLD, family.facts, TODAY)
    offers = offers_for([("The lending app", APP), ("The note", NOTE)], [])
    screen, found = bill_screen(snapshot, family.entities, BILL, offers, date(2028, 11, 20))
    assert {w.when.on for w in screen.ways} == {date(2028, 1, 3)}
    assert [(w.later, w.doable, w.cheapest, w.soonest) for w in screen.ways] == [
        (0, True, True, False), (0, True, False, False), (0, True, True, False),
    ]  # fmt: skip
    assert screen.apart == "All of it now: ₱42,000.00 cheaper than The lending app"
    assert screen.first == (
        "Mara comes home for good: Jan 3, 2028, in 13 months. That is before this bill, so no way "
        "of paying it moves that day. Kako compares what each way costs, but not whether the "
        "savings can carry it by then."
    )
    assert why_not_chosen(found[1], found[2]) == "It costs ₱42,000.00 more"
    assert _screen(family, ("The note", NOTE)).first is None


def test_ways_that_come_out_the_same_carry_no_mark(family: Villanueva) -> None:
    screen = _screen(family, ("This desk", NOTE), ("That desk", NOTE))
    assert [(w.cheapest, w.soonest) for w in screen.ways] == [(False, False)] * 3


def test_a_household_whose_goals_wait_for_nothing_still_sees_the_cost() -> None:
    household = build()
    snapshot = take_snapshot(HOUSEHOLD, household.facts, date(2026, 12, 1))
    offers = offers_for([("The lending app", APP), ("The note", NOTE)], [])
    screen, found = bill_screen(snapshot, household.entities, 10_000_00, offers)
    assert (screen.goal, screen.target, screen.without) == (None, None, None)
    assert {w.when.on for w in screen.ways} == {None}
    assert not any(w.soonest for w in screen.ways)
    assert [w.cost for w in screen.ways] == ["₱0.00", "₱6,000.01", "₱0.00"]
    assert all(w.later is None for w in screen.ways)
    assert [w.name for w in found] == [w.name for w in screen.ways]


def test_what_the_engine_says_against_a_way(family: Villanueva) -> None:
    snapshot = take_snapshot(HOUSEHOLD, family.facts, TODAY)
    offers = offers_for([("The lending app", APP), ("The note", NOTE)], [])
    now, app, note = bill_screen(snapshot, family.entities, BILL, offers, ON)[1]
    said: list[tuple[Way, Way, str | None]] = [
        (app, note, "It costs ₱42,000.00 more, and the goal comes 2 months later"),
        (note, app, None),  # nothing against it: the household's own words say why
        (now, note, "The savings run out on the way"),
        (now, now, None),
        (note, note, None),
    ]
    assert [why_not_chosen(way, chosen) for way, chosen, _ in said] == [why for *_, why in said]


@pytest.mark.parametrize(
    ("asked", "why"),
    [
        ([(f"Way {n}", NOTE) for n in range(MAX_OFFERS + 1)], "at most 4 offers"),
        ([(" ", NOTE)], "name each way"),
        ([("x" * (MAX_NAME + 1), NOTE)], "name each way"),
        ([("all of  it now", NOTE)], "share a name"),
        ([("The desk", NOTE), ("the desk", APP)], "share a name"),
        ([("ask for a promissory note", APP)], "share a name"),  # the lesson's own way
    ],
)
def test_what_can_t_be_set_side_by_side(asked: list[tuple[str, Terms]], why: str) -> None:
    with pytest.raises(TermsError, match=why):
        offers_for(asked, [KEPT])


def test_lessons_that_say_the_same_words_are_told_apart(family: Villanueva) -> None:
    """The more a family shares about one desk, the likelier two say "a promissory note"."""
    newer = replace(LESSON, ref=uuid.UUID(int=9), terms=APP, learned_on=date(2027, 1, 5))
    later = replace(KEPT, lesson=newer)
    ways = offers_for([("The desk", NOTE)], [later, KEPT])
    assert [(o.name, o.terms) for o in ways[2:]] == [
        ("Ask for a promissory note (learned Jan 5, 2027)", APP),
        ("Ask for a promissory note (learned Dec 5, 2026)", NOTE),
    ]
    snapshot = take_snapshot(HOUSEHOLD, family.facts, ON)
    assert len(bill_screen(snapshot, family.entities, BILL, ways)[0].ways) == 4
    # Learned on one day, on other terms: the start of each lesson's id tells them apart.
    ref = uuid.UUID("abcd0000-0000-4000-8000-000000000000")
    same_day = replace(KEPT, lesson=replace(LESSON, ref=ref, terms=APP))
    assert [o.name for o in offers_for([], [KEPT, same_day])[1:]] == [
        "Ask for a promissory note (learned Dec 5, 2026, 0000)",
        "Ask for a promissory note (learned Dec 5, 2026, abcd)",
    ]
    # The same words and the same terms, whoever said them, are one way to pay.
    twice = replace(KEPT, lesson=replace(LESSON, ref=ref, ask_for="A promissory note"), own=True)
    (_, only) = offers_for([], [KEPT, twice])
    assert (only.name, only.lesson) == ("Ask for a promissory note", KEPT)


def test_only_the_first_lessons_are_set_beside_the_offers() -> None:
    lessons = [
        Kept(
            uuid.UUID(int=n),
            replace(LESSON, ask_for=f"note {n}"),
            own=True, shared_by="Jun", shared=False, events=(),
        )
        for n in range(MAX_LESSONS + 2)
    ]  # fmt: skip
    names = [o.name for o in offers_for([], lessons)]
    assert names == [ALL_NOW, *(f"Ask for note {n}" for n in range(MAX_LESSONS))]
    assert all(a != b for a, b in pairwise(names))
