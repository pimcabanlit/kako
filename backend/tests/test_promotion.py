"""Promotion payloads and decision records (Phase 4, task 4), in memory.

A promotion names what it shares by id only. A decision record
is written by code from the decision's rows, and the same decision always gives the same record.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from kako.facts.evidence import payload_numbers
from kako.facts.model import EntityRow, FactRow
from kako.facts.proposals import PayloadError, parse_promote, promote_payload
from kako.meko.fake import FakeMeko
from kako.upkeep.records import (
    DecisionRecord,
    OptionRecord,
    Revised,
    decision_record,
    record_filename,
)


def test_a_promotion_names_what_it_shares_by_id_only() -> None:
    fact_id, decision_id = uuid.uuid4(), uuid.uuid4()
    assert promote_payload("fact", fact_id) == {"fact_id": str(fact_id)}
    assert parse_promote(promote_payload("decision", decision_id)) == ("decision", decision_id)
    assert payload_numbers("promote", promote_payload("fact", fact_id)) == []
    with pytest.raises(PayloadError):
        promote_payload("plan", fact_id)
    for bad in (
        {},
        {"fact_id": str(fact_id), "decision_id": str(decision_id)},
        {"plan_id": str(fact_id)},
        {"fact_id": "not an id"},
        {"_id": str(fact_id)},
        ["fact_id"],
    ):
        with pytest.raises(PayloadError):
            parse_promote(bad)


def _fact(attribute: str, money: int | None, text: str | None, entity: uuid.UUID | None) -> FactRow:
    return FactRow(
        id=uuid.uuid4(),
        household_id=uuid.uuid4(),
        entity_id=entity,
        attribute=attribute,
        value_money=money,
        value_rate=None,
        value_int=None,
        value_date=None,
        value_text=text,
        valid_from=date(2026, 3, 1),
        valid_to=date(2026, 12, 1),  # replaced since: the record says what it rested on then
        replaces=None,
        replaced_by=None,
        status="replaced",
        recorded_at=datetime(2026, 3, 1, tzinfo=UTC),
        retracted_at=None,
        retraction_reason=None,
        source_kind="seed",
        source_ref="facts.csv",
        proposal_id=None,
        life_event_id=None,
    )


def test_a_decision_record_names_the_choice_what_was_turned_down_and_what_it_rests_on() -> None:
    salary = EntityRow(uuid.uuid4(), uuid.uuid4(), "income", "Mara's salary", None, None)
    rests_on = (
        _fact("income.monthly_net", 5_200_000, None, salary.id),
        _fact("preference.debt_strategy", None, "avalanche", None),
    )
    record = DecisionRecord(
        question="How hard should we pay down the credit card?",
        chosen="B: split",
        reasoning="Lia starts school and\n# we want cash on hand.",
        valid_from=date(2026, 9, 15),
        session_title="Session 2",
        approved_by="Mara",
        approved_on=date(2026, 9, 15),
        options=(
            OptionRecord("B: split", True, None),
            OptionRecord("A: all extra on the card", False, "We want cash on hand."),
            OptionRecord("C: minimum only", False, None),
        ),
        rests_on=rests_on,
        revises=(Revised("Should we keep a buffer?", "Yes", "Session 1"),),
    )
    text = decision_record("Villanueva household", record, {salary.id: salary})
    assert text == decision_record("Villanueva household", record, {salary.id: salary})
    assert text.splitlines()[0] == "# Decision record: How hard should we pay down the credit card?"
    assert "The Villanueva household decided this in Session 2, in force from Sep 15, 2026." in text
    assert "Mara approved it on Sep 15, 2026." in text
    # The household's words stay on one line: they can't start a heading of their own.
    assert "B: split. Why, in the household's words: \"Lia starts school and # we want" in text
    assert "\n# we want" not in text
    assert "- A: all extra on the card: We want cash on hand." in text
    assert "- C: minimum only: no reason was recorded" in text
    assert "- Mara's salary (take-home pay a month): ₱52,000.00, from Mar 1, 2026" in text
    assert "- The household's debt payoff strategy: avalanche, from Mar 1, 2026" in text
    assert (
        "It replaces the decision made in Session 1: Should we keep a buffer? (chosen then: Yes)."
        in text
    )
    assert "B: split:" not in text  # the chosen option isn't turned down
    # The same words whatever the facts' ids: ordered by what each line says.
    others = tuple(replace(f, id=uuid.uuid4()) for f in reversed(rests_on))
    rent = EntityRow(uuid.uuid4(), uuid.uuid4(), "expense", "Rent", None, None)
    food = EntityRow(uuid.uuid4(), uuid.uuid4(), "expense", "Food", None, None)
    known = {e.id: e for e in (salary, rent, food)}
    two = tuple(_fact("income.monthly_net", 100, None, e.id) for e in (rent, food))
    one_way = replace(record, rests_on=(*rests_on, *two))
    another = replace(record, rests_on=(*reversed(two), *others))
    assert decision_record("V", one_way, known) == decision_record("V", another, known)
    # Its name says what it is, with no database id: Meko's search results show it to the agents.
    name = "decision-2026-09-15-how-hard-should-we-pay-down-the-credit-card.md"
    assert record_filename(record) == name
    long = record_filename(replace(record, question="Should we " + "really " * 30 + "?"))
    assert long.startswith("decision-2026-09-15-should-we-really")
    assert len(long) <= 84
    path = record_filename(replace(record, question="../../etc/passwd\n?"))
    assert path == "decision-2026-09-15-etc-passwd.md"


async def test_the_fake_promotes_once_and_lists_what_it_promoted() -> None:
    meko = FakeMeko()
    conversation = await meko.create_conversation(agent_id="kako:upkeep", title="t")
    memory_id = await meko.add_memory(
        conversation, "We keep cash on hand.", {}, agent_id="kako:upkeep"
    )
    assert await meko.promote_memories(
        conversation, [memory_id, "nope"], agent_id="kako:upkeep"
    ) == (memory_id,)
    assert await meko.promote_memories(conversation, [memory_id], agent_id="kako:upkeep") == ()
    assert await meko.get_memory(conversation, memory_id, agent_id="kako:upkeep") is None
    listed = await meko.promoted_memories(conversation, agent_id="kako:upkeep")
    assert [(m.id, m.text, m.agent_id) for m in listed.memories] == [
        (memory_id, "We keep cash on hand.", "kako:upkeep")
    ]
    assert listed.complete
    hits = await meko.search_knowledge(conversation, "cash on hand", agent_id="kako:upkeep")
    assert [h.text for h in hits] == ["We keep cash on hand."]
