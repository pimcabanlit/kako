"""What moved the date (docs/data-model.md, D-1 to D-5), worked out by hand: the look on each day
something was recorded, what each change did on its own, and what more a month it would take."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from kako.engine.looks import Look, look_back, months_apart, more_needed, whole_months
from kako.engine.path import walk
from kako.facts.model import FactRow
from kako.facts.snapshot import take_snapshot
from kako.planning.goal_date import GoalDate, goal_date, lateness
from tests.support.facts import HOUSEHOLD, at, entity, fact, replaced
from tests.test_engine_path import Family, _waiting

MANILA = ZoneInfo("Asia/Manila")
DEC_1, JAN_1, FEB_1 = date(2026, 12, 1), date(2027, 1, 1), date(2027, 2, 1)


def told(family: Family, day: str = "2026-12-01") -> Family:
    """The whole household told to Kako on one day."""
    family.facts = [replace(f, recorded_at=at(day)) for f in family.facts]
    return family


def now_says(
    family: Family, name: str | None, attribute: str, value: Any, day: str, recorded: str = ""
) -> FactRow:
    """A new value from `day`, recorded that day."""
    who = family.ids[name] if name else None
    [old] = [
        f for f in family.facts
        if (f.entity_id, f.attribute, f.status) == (who, attribute, "active")
    ]  # fmt: skip
    closed, new = replaced(old, value, day, recorded or day)
    if isinstance(value, str):
        new = replace(new, value_money=None, value_text=value)
    family.facts = [closed if f.id == old.id else f for f in family.facts] + [new]
    return new


def looks(family: Family, on: date) -> tuple[Look, ...]:
    return look_back(HOUSEHOLD, family.facts, family.entities, on, MANILA)


def screen(family: Family, on: date) -> GoalDate:
    found = goal_date(HOUSEHOLD, family.facts, family.entities, on, MANILA)
    assert found is not None
    return found


# --- D-1 and D-2: the looks ----------------------------------------------------------------------


def test_a_household_that_keeps_to_its_plan_never_sees_the_date_move() -> None:
    # The loan falls ₱5,000 a month and the fund grows ₱10,000: home on Mar 1, 2027.
    f = told(_waiting())
    for month, day in enumerate(("2027-01-01", "2027-02-01"), start=1):
        now_says(f, "Loan", "debt.balance", (15_000 - 5_000 * month) * 100, day)
        now_says(f, "Fund", "account.balance", (40_000 + 10_000 * month) * 100, day)
    found = looks(f, FEB_1)
    assert [k.on for k in found] == [DEC_1, JAN_1, FEB_1]
    assert {k.path.ready_on for k in found} == {date(2027, 3, 1)}
    assert [k.causes for k in found] == [(), (), ()]
    assert [(k.owed, k.saved) for k in found] == [
        (15_000_00, 40_000_00), (10_000_00, 50_000_00), (5_000_00, 60_000_00),
    ]  # fmt: skip


def test_nothing_is_looked_at_before_a_goal_waits_and_nothing_after_the_household_s_date() -> None:
    f = told(_waiting(), "2026-03-01")  # its facts start on Dec 1, so in March there is no goal
    assert [k.on for k in looks(f, DEC_1)] == [DEC_1]
    # What was recorded after the household's date counts on it, once: the last value told.
    now_says(f, "Loan", "debt.balance", 14_000_00, "2026-12-01", "2026-12-05")
    now_says(f, "Loan", "debt.balance", 13_000_00, "2026-12-01", "2026-12-09")
    [only] = looks(f, DEC_1)
    assert only.owed == 13_000_00
    # A household with no goal that waits has no looks, and no screen.
    f = told(_waiting())
    f.facts = [x for x in f.facts if x.attribute != "goal.waits_for"]
    for attribute, value in (("goal.target_amount", 5_00), ("goal.saved_amount", 0)):
        f.facts.append(
            fact(
                f.ids["Home for good"], attribute, value, "2026-12-01", recorded_at=at("2026-12-01")
            )
        )  # fmt: skip
    assert looks(f, DEC_1) == ()
    assert goal_date(HOUSEHOLD, f.facts, f.entities, DEC_1, MANILA) is None


def test_a_day_is_the_household_s_own() -> None:
    """Four in the morning in Manila is still the evening before in UTC."""
    f = told(_waiting())
    new = now_says(f, "Loan", "debt.balance", 12_000_00, "2027-01-01")
    early = datetime(2026, 12, 31, 20, tzinfo=UTC)
    f.facts = [replace(x, recorded_at=early) if x.id == new.id else x for x in f.facts]
    assert [k.on for k in looks(f, JAN_1)] == [DEC_1, JAN_1]


def test_months_are_counted_by_the_calendar() -> None:
    assert months_apart(date(2027, 11, 1), date(2028, 1, 3)) == 2
    assert months_apart(date(2028, 1, 3), date(2027, 11, 1)) == -2
    assert [whole_months(DEC_1, d) for d in (DEC_1, date(2026, 12, 31), JAN_1, FEB_1)] == [
        0,
        0,
        1,
        2,
    ]
    assert whole_months(date(2027, 1, 31), date(2027, 2, 28)) == 1  # the month's last day
    assert whole_months(FEB_1, DEC_1) == 0


# --- D-3 and D-4: what moved it ------------------------------------------------------------------


def test_a_debt_that_fell_slower_than_planned_moves_the_date_and_says_by_how_much() -> None:
    f = told(_waiting())
    now_says(f, "Loan", "debt.balance", 12_000_00, "2027-01-01")  # the plan had ₱10,000
    now_says(f, "Fund", "account.balance", 50_000_00, "2027-01-01")
    _, now = looks(f, JAN_1)
    # ₱12,000 at ₱5,000 a month takes three months, ₱10,000 takes two.
    assert now.path.ready_on == date(2027, 4, 1)
    [cause] = now.causes
    assert (cause.kind, cause.without) == ("debts", date(2027, 3, 1))
    assert [(b.planned, b.held, b.since) for b in cause.balances] == [(10_000_00, 12_000_00, JAN_1)]
    move = screen(f, JAN_1).moves[-1]
    assert move.moved == 1
    [line] = move.causes
    assert line.title == "₱2,000.00 more owed than planned"
    assert line.detail == (
        "The plan had ₱10,000.00 by now; the household owes ₱12,000.00 (Jan 1, 2027)"
    )
    assert line.moved == 1


def test_savings_nobody_updated_are_set_beside_the_plan_with_their_day() -> None:
    """The fund is still at the ₱40,000 told in December: that is what Kako has, so it says so."""
    f = told(_waiting())
    now_says(f, "Loan", "debt.balance", 10_000_00, "2027-01-01")
    _, now = looks(f, JAN_1)
    [cause] = now.causes
    assert (cause.kind, cause.without) == ("savings", date(2027, 3, 1))
    # ₱60,000 on Mar 1 is past the ₱54,000 needed either way: it didn't move the date.
    assert now.path.ready_on == date(2027, 3, 1)
    [line] = screen(f, JAN_1).moves[-1].causes
    assert (line.title, line.moved) == ("₱10,000.00 less saved than planned", 0)
    assert "₱40,000.00 (Dec 1, 2026)" in line.detail


def test_each_change_is_tried_on_its_own_and_the_one_that_moved_it_most_comes_first() -> None:
    f = told(_waiting())
    now_says(f, "Loan", "debt.balance", 12_000_00, "2027-01-01")
    now_says(f, "Fund", "account.balance", 50_000_00, "2027-01-01")
    now_says(f, "Loan", "plan.allocation", 9_000_00, "2027-01-01")
    _, now = looks(f, JAN_1)
    # ₱12,000 paid in one month; the fund gets the ₱8,000 left and is past ₱54,000.
    assert now.path.ready_on == FEB_1
    # On the old ₱5,000 a month it would be Apr 1. With ₱10,000 owed, still one month.
    assert [(c.kind, c.without) for c in now.causes] == [
        ("changed", date(2027, 4, 1)), ("debts", FEB_1),
    ]  # fmt: skip
    move = screen(f, JAN_1).moves[-1]
    assert move.moved == -1  # it was Mar 1
    assert [(c.title, c.moved) for c in move.causes] == [
        ("Loan: ₱2,000.00 a month, now ₱9,000.00", -2),
        ("₱2,000.00 more owed than planned", 0),
    ]


def test_a_new_thing_is_left_out_whole_when_it_is_tried_without() -> None:
    f = told(_waiting())
    rent = entity("expense", "Rent")
    f.entities.append(rent)
    for attribute, value in (("expense.monthly_amount", 12_000_00), ("expense.essential", "no")):
        f.facts.append(fact(rent.id, attribute, value, "2027-01-01", recorded_at=at("2027-01-01")))
    now_says(f, "Loan", "debt.balance", 10_000_00, "2027-01-01")
    now_says(f, "Fund", "account.balance", 50_000_00, "2027-01-01")
    before, now = looks(f, JAN_1)
    # In December nobody had told Kako about the rent, and the missing amount stops nothing.
    assert before.path.ready_on == date(2027, 3, 1)
    # ₱20,000 at home can't pay ₱18,000 and ₱12,000 more: it never happens.
    assert (now.path.ready_on, now.path.flag) == (None, "short_after")
    [cause] = now.causes
    assert (cause.entity_id, cause.without) == (rent.id, date(2027, 3, 1))
    move = screen(f, JAN_1).moves[-1]
    assert (move.moved, move.when.on) == (None, None)
    assert move.when.why_not is not None
    [line] = move.causes
    assert line.title == "Rent"
    assert "amount a month: ₱12,000.00 from Jan 1, 2027" in line.detail


def test_a_mistake_taken_back_is_a_change_too() -> None:
    """The home pay was told as ₱20,000; on Jan 1 that is taken back and ₱15,000 put in its
    place."""
    f = told(_waiting())
    [wrong] = [x for x in f.facts if x.attribute == "income.after_goal"]
    f.facts = [
        replace(x, status="retracted", retracted_at=at("2027-01-01"), retraction_reason="typo")
        if x.id == wrong.id
        else x
        for x in f.facts
    ]
    right = fact(wrong.entity_id, wrong.attribute, 15_000_00, "2026-12-01")
    f.facts.append(replace(right, recorded_at=at("2027-01-01")))
    before, now = looks(f, JAN_1)
    assert before.path.ready_on == date(2027, 3, 1)
    assert now.path.ready_on is None
    changed = next(c for c in now.causes if c.kind == "changed")
    [change] = changed.changes
    assert change.was is not None
    assert change.was.value_money == 20_000_00
    assert change.now is not None
    assert change.now.value_money == 15_000_00
    assert changed.without is not None  # as if the mistake still stood
    # Taken back with nothing in its place, it reads so.
    f.facts = f.facts[:-1]
    line = next(c for c in screen(f, JAN_1).moves[-1].causes if c.title == "Pay abroad")
    assert line.detail.endswith("₱20,000.00, taken back")


def test_a_house_rule_that_ended_is_the_one_they_had_last() -> None:
    f = told(_waiting())
    first = fact(None, "rule.keep_free", 9_000_00, "2026-12-01", recorded_at=at("2026-12-01"))
    closed, last = replaced(first, 2_000_00, "2026-12-02", "2026-12-02")
    f.facts += [closed, last]
    over = {"status": "retracted", "retracted_at": at("2027-01-01"), "retraction_reason": "over"}
    f.facts = [
        replace(x, replaced_by=None, valid_to=None, **over) if x.id in (first.id, last.id) else x  # type: ignore[arg-type]
        for x in f.facts
    ]
    causes = looks(f, JAN_1)[-1].causes
    [change] = [c for cause in causes for c in cause.changes if c.was and "rule" in c.was.attribute]
    assert change.was is not None
    assert (change.was.value_money, change.now) == (2_000_00, None)


def test_a_real_month_changes_nothing_by_itself() -> None:
    f = told(_waiting())
    f.facts.append(
        fact(
            f.ids["Living"], "expense.actual", 45_000_00, "2026-12-01",
            valid_to=JAN_1, recorded_at=at("2027-01-01"),
        )
    )  # fmt: skip
    now_says(f, "Loan", "debt.balance", 10_000_00, "2027-01-01")
    now_says(f, "Fund", "account.balance", 50_000_00, "2027-01-01")
    _, now = looks(f, JAN_1)
    assert (now.path.ready_on, now.causes) == (date(2027, 3, 1), ())


# --- D-5: what it would take ---------------------------------------------------------------------


def _takes(f: Family, by: date) -> int | None:
    return more_needed(take_snapshot(HOUSEHOLD, f.facts, JAN_1), f.entities, by)


def test_what_more_a_month_it_would_take_is_the_smallest_that_does() -> None:
    f = _waiting()
    f.says("plan.leftover", "next")
    # The loan's ₱15,000 gets ₱3,000, ₱2,000 and the ₱5,000 left over: gone in month 2.
    assert _takes(f, date(2027, 3, 1)) == 0
    # In one month it needs ₱5,000 more for the loan, and ₱4,000 for the fund (₱50,000 of ₱54,000).
    assert _takes(f, date(2027, 2, 28)) == 9_000_00
    # No money makes it happen before the first month is over.
    assert _takes(f, date(2027, 1, 31)) is None


def test_more_a_month_changes_nothing_when_the_plan_leaves_it_unplanned() -> None:
    assert _takes(_waiting(), date(2027, 2, 28)) is None


def test_the_screen_says_how_late_and_what_it_would_take() -> None:
    f = told(_waiting())
    f.facts.append(fact(None, "plan.leftover", "next", "2026-12-01", recorded_at=at("2026-12-01")))
    f.facts.append(
        fact(f.ids["Home for good"], "goal.target_date", date(2027, 1, 20), "2026-12-01",
             recorded_at=at("2026-12-01"))
    )  # fmt: skip
    found = screen(f, DEC_1)
    assert (found.when.on, found.when.within) == (FEB_1, "in 2 months")
    assert (found.on_time, found.late) == (False, "12 days")
    [takes] = found.takes
    assert (takes.amount, takes.learned) == ("₱9,000.00", False)
    assert [(n.kind, n.on, n.held) for n in found.needs] == [
        ("debts", FEB_1, False), ("fund", FEB_1, False), ("after", FEB_1, False),
    ]  # fmt: skip
    assert found.learned is None
    assert found.range is None
    road = found.road
    assert [(p.owed, p.saved) for p in road.behind] == [(15_000_00, 40_000_00)]
    assert [(p.owed_text, p.saved_text) for p in road.ahead] == [
        ("₱5,000.00", "₱50,000.00"), ("₱0.00", "₱65,000.00"),
    ]  # fmt: skip
    assert road.first == (*road.behind, *road.ahead)


@pytest.mark.parametrize(
    ("ready", "target", "words"),
    [
        (date(2027, 12, 25), date(2027, 12, 25), None),
        (date(2027, 12, 26), date(2027, 12, 25), "1 day"),
        (date(2028, 1, 3), date(2027, 12, 25), "9 days"),
        (date(2028, 1, 25), date(2027, 12, 25), "1 month"),
        (date(2028, 5, 3), date(2027, 12, 25), "4 months"),
        (None, date(2027, 12, 25), None),
        (date(2028, 1, 3), None, None),
    ],
)
def test_how_late_is_said_in_days_within_the_first_month(
    ready: date | None, target: date | None, words: str | None
) -> None:
    assert lateness(ready, target) == words


def test_another_household_s_facts_are_never_read() -> None:
    f = told(_waiting())
    stray = replace(f.facts[0], id=uuid.uuid4(), household_id=uuid.uuid4(), value_money=1)
    f.facts.append(stray)
    [only] = looks(f, DEC_1)
    assert only.path.ready_on == date(2027, 3, 1)


@pytest.mark.parametrize(
    ("name", "attribute", "value", "day"),
    [
        ("Living", "expense.monthly_amount", 34_000_00, "2027-01-01"),
        ("Living", "expense.monthly_amount", 41_000_00, "2027-02-01"),  # agreed, not started yet
        ("Pay abroad", "income.monthly_net", 44_000_00, "2027-01-01"),
        ("Pay abroad", "income.after_goal", 26_000_00, "2027-01-01"),
        ("Loan", "debt.minimum_payment", 1_000_00, "2027-01-01"),
        ("Fund", "plan.allocation", 0, "2027-01-01"),
        (None, "household.emergency_months_target", 6, "2027-01-01"),
    ],
)
def test_one_thing_left_out_is_the_day_as_it_was_known_without_it(
    name: str | None, attribute: str, value: int, day: str
) -> None:
    """With one change recorded on Jan 1, leaving it out must give what a snapshot of that day
    gives when it is read as known the evening before."""
    f = told(_waiting(fund_months=4))
    now_says(f, name, attribute, value, day, "2027-01-01")
    _, now = looks(f, JAN_1)
    evening_before = take_snapshot(HOUSEHOLD, f.facts, JAN_1, at("2026-12-31"))
    [changed] = [c for c in now.causes if c.kind == "changed"]
    assert changed.without == walk(evening_before, f.entities).ready_on
    assert now.path == walk(take_snapshot(HOUSEHOLD, f.facts, JAN_1), f.entities)
