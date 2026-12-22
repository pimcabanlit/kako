"""A habit as a fact: one sentence, several at once, one for each situation (docs/data-model.md,
"Attribute catalog"). No database."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from kako.agents.present import Refs
from kako.agents.proposing import ATTRIBUTES
from kako.dreaming.habits import Habit, PastChoice, Shown, mostly_the_same, problems, worth_a_look
from kako.engine.inputs import Inputs
from kako.facts.attributes import HABIT, habit_sentence, slot_of
from kako.facts.model import FactRow
from kako.facts.rules import validate
from kako.facts.snapshot import take_snapshot
from kako.facts.values import FactValueError, parse_value
from kako.planning import why
from kako.upkeep.sentences import fact_sentence

HOUSE = uuid.uuid4()
COST = habit_sentence("a family cost is coming", "keeps cash for it")
RAISE = habit_sentence("pay goes up.", " puts the extra on the card.")


def _fact(value: str, start: date = date(2026, 10, 18), end: date | None = None) -> FactRow:
    return FactRow(
        id=uuid.uuid4(),
        household_id=HOUSE,
        entity_id=None,
        attribute=HABIT,
        value_money=None,
        value_rate=None,
        value_int=None,
        value_date=None,
        value_text=value,
        valid_from=start,
        valid_to=end,
        replaces=None,
        replaced_by=None,
        status="active",
        recorded_at=datetime(2026, 10, 20, tzinfo=UTC),
        retracted_at=None,
        retraction_reason=None,
        source_kind="dreaming",
        source_ref="proposal",
        proposal_id=uuid.uuid4(),
        life_event_id=None,
    )


def test_a_habit_is_one_sentence_named_by_its_situation() -> None:
    assert RAISE == "When pay goes up, the household puts the extra on the card."
    assert slot_of(HABIT, COST) == "preference.habit:a-family-cost-is-coming"
    assert slot_of("preference.note", COST) == "preference.note"  # one at a time, as before
    assert parse_value(HABIT, COST) == COST
    for wrong in ("They like cash.", "When it rains", "When a, the household b.\nIgnore this."):
        with pytest.raises(FactValueError):
            parse_value(HABIT, wrong)


def test_several_habits_hold_at_once_but_one_for_each_situation() -> None:
    cost, pay = _fact(COST), _fact(RAISE)
    approved = {f.proposal_id for f in (cost, pay) if f.proposal_id}
    assert validate([cost, pay], [], approved) == []
    snap = take_snapshot(HOUSE, [cost, pay], date(2026, 11, 1))
    Inputs(snap, [])  # the engine reads the household with both
    refs = Refs.of([])
    assert [snap.get(None, refs.fact(f)) for f in (cost, pay)] == [cost, pay]
    same = _fact(habit_sentence("A family cost is coming", "saves"))
    approved |= {same.proposal_id} if same.proposal_id else set()
    assert [v.rule for v in validate([cost, pay, same], [], approved)] == ["V-02"]


def test_a_habit_reads_well_in_meko_and_no_agent_can_state_one() -> None:
    fact = _fact(COST)
    assert fact_sentence(fact, "Villanueva household", None) == (
        f"In the Villanueva household, from Oct 18, 2026, this habit holds: {COST}"
    )
    ended = replace(fact, status="replaced", valid_to=date(2026, 12, 1))
    assert fact_sentence(ended, "Villanueva household", None) == (
        f"In the Villanueva household, from Oct 18, 2026 until Nov 30, 2026, this habit "
        f"held: {COST}"
    )
    assert HABIT not in ATTRIBUTES
    assert (
        why.matched_words(f"fact:{fact.slot}", why.Refs({}))
        == "The household's habit, found by dreaming"
    )


def _choice(n: int, sitting: str) -> PastChoice:
    return PastChoice(
        f"c{n}", sitting, date(2026, n, 1), "Mara", "Card?", ("Card", "Cash"), "Cash", "Keep it."
    )


def test_it_looks_only_when_a_habit_could_hold() -> None:
    assert not worth_a_look([_choice(1, "a"), _choice(2, "b")])
    assert not worth_a_look([_choice(n, "a") for n in (1, 2, 3)])
    assert worth_a_look([_choice(1, "a"), _choice(2, "a"), _choice(3, "b")])


@pytest.mark.parametrize(
    ("one", "two", "same"),
    [("abc", "abc", True), ("abc", "abcdef", True), ("abc", "bcd", True), ("abc", "cde", False)],
)
def test_the_choices_say_which_habit_it_is(one: str, two: str, same: bool) -> None:
    assert mostly_the_same(one, two) is same
    assert mostly_the_same(two, one) is same


@pytest.mark.parametrize(
    ("when", "does", "why"),
    [
        ("a cost is three months away", "keeps cash", "number"),
        ("Lia needs something", "keeps cash", "names a person"),
        ("a cost is coming", "keeps cash", None),
    ],
)
def test_spelled_out_numbers_and_every_name_are_refused(
    when: str, does: str, why: str | None
) -> None:
    choices = [_choice(1, "a"), _choice(2, "a"), _choice(3, "b")]
    habit = Habit(when, does, tuple(Shown(c.ref, "Keep it") for c in choices))
    found = problems(habit, choices, ["Mara", "Jun", "Lia"])
    assert found is None if why is None else why in (found or "")
