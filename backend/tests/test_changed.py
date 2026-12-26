"""An option the household changed (docs/data-model.md, "Changing an option"), on the worked
example: session 2's option A with some of the card's money kept for the emergency fund instead.
What it can put money into, amounts read as typed, a version that is really another option, one a
month can't hold, and what the household's version is called."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from kako.db.accept_store import own_version
from kako.engine.inputs import Inputs
from kako.facts.proposals import MAX_LABEL, PayloadError, parse_decision
from kako.facts.snapshot import Snapshot, take_snapshot
from kako.planning.changed import ChangeRefused, as_typed, read_amount, things
from tests.support.facts import HOUSEHOLD
from tests.support.villanueva import SEP_15, Villanueva, build

TURN_READ = datetime(2026, 9, 15, 1, tzinfo=UTC)
A, B = "A: all extra on the card", "B: split it"


@pytest.fixture(scope="module")
def h() -> Villanueva:
    return build(through=TURN_READ)


@pytest.fixture(scope="module")
def snapshot(h: Villanueva) -> Snapshot:
    return take_snapshot(HOUSEHOLD, h.facts, SEP_15, TURN_READ)


def _options(h: Villanueva) -> dict[str, dict[uuid.UUID, int]]:
    return {
        A: {h.ids["card"]: 905_000},
        B: {h.ids["card"]: 400_000, h.ids["fund"]: 505_000},
    }


def test_what_an_option_can_put_money_into(h: Villanueva, snapshot: Snapshot) -> None:
    found = things(Inputs(snapshot, h.entities), _options(h)[A])
    assert [(t.kind, t.name, as_typed(t.proposed), as_typed(t.today)) for t in found][:3] == [
        ("debt", "Car loan", "0", "0"),
        ("debt", "Credit card", "9,050", "0"),
        ("account", "Emergency fund", "0", "0"),
    ]
    # An everyday account is where money passes through, not something to plan for.
    assert {t.name for t in found if t.kind == "account"} == {"Emergency fund"}


def test_an_amount_is_read_as_typed() -> None:
    typed = {"4000": 400_000, "₱4,000.50": 400_050, " 4,000 ": 400_000, "": 0, "0": 0}
    assert {t: read_amount(t) for t in typed} == typed
    for wrong in ("four", "-5", "4,00", "4k", "1e3", "4000.123", "9" * 12, "9" * 39):
        with pytest.raises(ChangeRefused):
            read_amount(wrong)


def test_their_version_is_worked_out_and_named(h: Villanueva, snapshot: Snapshot) -> None:
    card, fund = h.ids["card"], h.ids["fund"]
    own = own_version(
        snapshot, h.entities, _options(h), A, {card: 600_000, fund: 305_000, h.ids["car"]: 0}
    )
    assert own.amounts == {card: 600_000, fund: 305_000}  # nothing is said of the car loan
    assert own.label == f"{A}, but ₱6,000.00 to Credit card and ₱3,050.00 to Emergency fund"
    assert own.run.value("plan.unallocated") == 0
    # Less than there is to plan is theirs to decide.
    less = own_version(snapshot, h.entities, _options(h), A, {card: 600_000})
    assert less.run.value("plan.unallocated") == 305_000


def test_a_long_option_keeps_a_label_that_fits(h: Villanueva, snapshot: Snapshot) -> None:
    label = "A: " + "x" * 77  # the longest an option's label may be
    options = {label: _options(h)[A]}
    own = own_version(
        snapshot,
        h.entities,
        options,
        label,
        {
            h.ids["card"]: 600_000,
            h.ids["fund"]: 100_000,
        },
    )
    assert own.label == f"{label}, changed by the household"
    assert len(own.label) <= MAX_LABEL


def test_what_is_refused(h: Villanueva, snapshot: Snapshot) -> None:
    card, fund = h.ids["card"], h.ids["fund"]

    def change(typed: dict[uuid.UUID, int]) -> None:
        own_version(snapshot, h.entities, _options(h), A, typed)

    with pytest.raises(ChangeRefused, match="nothing is changed yet"):
        change({})
    with pytest.raises(ChangeRefused, match="nothing is changed yet"):
        change({card: 905_000, fund: 0})
    with pytest.raises(ChangeRefused, match=r"amounts of 'B: split it'"):
        change({card: 400_000, fund: 505_000})
    with pytest.raises(ChangeRefused, match=r"that is ₱950\.00 a month more than"):
        change({fund: 95_000})
    with pytest.raises(ChangeRefused, match="can't put money into that"):
        change({uuid.uuid4(): 100})
    with pytest.raises(ChangeRefused, match="₱0 or more"):
        change({card: -1})


def test_only_the_chosen_option_is_a_changed_one() -> None:
    def option(label: str, reason: str | None, **more: object) -> dict[str, object]:
        return {
            "id": str(uuid.uuid4()),
            "label": label,
            "calc_run_id": str(uuid.uuid4()),
            "rejected_reason": reason,
            "tags": [],
            **more,
        }

    def parse(*options: dict[str, object]) -> str | None:
        payload = {
            "id": str(uuid.uuid4()),
            "session_id": str(uuid.uuid4()),
            "question": "How much?",
            "reasoning": "Because",
            "valid_from": "2026-12-01",
            "chosen": "Ours",
            "options": list(options),
            "assumptions": [],
            "plan_id": None,
            "revises": [],
        }
        return parse_decision(payload, ()).chosen_option.changed_from

    assert parse(option("Ours", None, changed_from=A), option(A, "no")) == A
    assert parse(option("Ours", None), option(A, "no")) is None  # as written before Dec 26
    for wrong in (
        (option("Ours", None, changed_from="Ours"), option(A, "no")),
        (option("Ours", None, changed_from="Z"), option(A, "no")),
        (option("Ours", None), option(A, "no", changed_from="Ours")),
        (option("Ours", None, changed_from=A, calc_run_id=None), option(A, "no")),
        (option("Ours", None, amounts=[]), option(A, "no")),
    ):
        with pytest.raises(PayloadError):
            parse(*wrong)
