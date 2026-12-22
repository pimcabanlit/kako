"""The path (docs/data-model.md, "The path", P-1 to P-4, F-PATH-1 and F-PATH-2): the household month
by month, to the month a goal that waits is reached. Every amount here is worked out by hand."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from kako.engine import EngineInputError, Override, Run, compute
from kako.engine.dates import add_months
from kako.engine.diff import diff
from kako.engine.path import Missing, Month, Path, walk
from kako.facts.model import EntityRow, FactRow
from kako.facts.snapshot import take_snapshot
from tests.support.facts import HOUSEHOLD, at, entity, fact, replaced
from tests.support.villanueva import DEC_1, build

ON = date(2027, 1, 1)


class Family:
    """A household built fact by fact: ₱1,000.00 is written 1_000_00."""

    def __init__(self) -> None:
        self.entities: list[EntityRow] = []
        self.facts: list[FactRow] = []
        self.ids: dict[str, uuid.UUID] = {}

    def add(self, kind: str, name: str, values: dict[str, Any], **extra: Any) -> uuid.UUID:
        row = entity(kind, name, **extra)
        self.entities.append(row)
        self.ids[name] = row.id
        start = (extra.get("opened_on") or date(2026, 12, 1)).isoformat()
        self.facts += [fact(row.id, attribute, v, start) for attribute, v in values.items()]
        return row.id

    def says(self, attribute: str, value: Any) -> None:
        self.facts.append(fact(None, attribute, value, "2026-12-01"))

    def change(self, name: str, attribute: str, value: int, start: str) -> FactRow:
        """A new value from `start`, already agreed: recorded before the path's first day."""
        [old] = [
            f for f in self.facts
            if (f.entity_id, f.attribute, f.replaced_by) == (self.ids[name], attribute, None)
        ]  # fmt: skip
        closed, new = replaced(old, value, start, "2026-12-15")
        self.facts = [closed if f.id == old.id else f for f in self.facts] + [new]
        return new

    def walk(self, on: date = ON, **options: Any) -> Path:
        return walk(take_snapshot(HOUSEHOLD, self.facts, on), self.entities, **options)

    def run(self, on: date = ON, overrides: list[Override] | None = None) -> Run:
        return compute(take_snapshot(HOUSEHOLD, self.facts, on), self.entities, overrides or [])

    def got(self, month: Month, name: str) -> int:
        """What one debt, account or goal got that month."""
        return next(m.amount for m in month.moves if m.name == name)

    def left(self, month: Month, name: str) -> int:
        return next(m.left for m in month.moves if m.name == name)


def _waiting(
    waits_for: str = "debts_and_fund", *, home_pay: int = 20_000_00, fund_months: int = 3
) -> Family:
    """₱50,000 comes in and ₱30,000 goes out; a ₱15,000 loan with no interest pays ₱3,000 and
    ₱2,000 extra; ₱10,000 goes to the fund, and ₱5,000 is planned nowhere."""
    f = Family()
    f.add("income", "Pay abroad", {"income.monthly_net": 50_000_00, "income.after_goal": home_pay})
    f.add(
        "expense",
        "Living",
        {
            "expense.monthly_amount": 30_000_00,
            "expense.essential": "yes",
            "expense.after_goal": 18_000_00,
        },
    )
    f.add("debt", "Loan", _loan(15_000_00, 3_000_00, 2_000_00))
    f.add("account", "Fund", _fund(40_000_00, 10_000_00))
    f.add("goal", "Home for good", {"goal.waits_for": waits_for})
    f.says("household.emergency_months_target", fund_months)
    return f


def _loan(balance: int, minimum: int, extra: int = 0, rate: str = "0") -> dict[str, Any]:
    return {
        "debt.balance": balance,
        "debt.monthly_rate": Decimal(rate),
        "debt.minimum_payment": minimum,
        "plan.allocation": extra,
    }


def _fund(balance: int, monthly: int) -> dict[str, Any]:
    return {
        "account.balance": balance,
        "account.liquid": "yes",
        "account.purpose": "emergency",
        "plan.allocation": monthly,
    }


# --- A month -------------------------------------------------------------------------------------


def test_each_month_adds_up_and_a_paid_debt_passes_its_payment_on() -> None:
    f = _waiting(fund_months=4)
    path = f.walk()
    # The loan is gone after three months of ₱5,000. From the fourth, its ₱5,000 joins the fund's
    # ₱10,000.
    assert [f.left(m, "Loan") for m in path.months[:3]] == [10_000_00, 5_000_00, 0]
    assert all(m.name != "Loan" for m in path.months[3].moves)
    assert [f.got(m, "Fund") for m in path.months] == [10_000_00] * 3 + [15_000_00]
    assert [f.left(m, "Fund") for m in path.months] == [50_000_00, 60_000_00, 70_000_00, 85_000_00]
    assert [m.unplanned for m in path.months] == [5_000_00] * 4  # the plan puts it nowhere
    assert [m.on for m in path.months] == [add_months(ON, n) for n in range(1, 5)]


def test_the_goal_is_reached_the_first_month_everything_it_waits_for_is_true() -> None:
    # Three months of ₱18,000 (₱54,000) are saved by month 2, and the loan is paid in month 3.
    # Until then ₱20,000 at home doesn't cover ₱18,000 and the loan's ₱3,000.
    path = _waiting().walk()
    assert (path.ready, path.ready_on, path.flag) == (3, date(2027, 4, 1), None)
    assert path.missing is None
    assert {n.kind: n.month for n in path.needs} == {"debts": 3, "fund": 2, "after": 3}
    # Four months of it (₱72,000) take one month more.
    later = _waiting(fund_months=4).walk()
    assert (later.ready, later.ready_on) == (4, date(2027, 5, 1))
    # A goal that waits only for the fund still has to live with the loan's payment afterwards.
    alone = _waiting("fund", home_pay=21_000_00).walk()
    assert {n.kind: n.month for n in alone.needs} == {"fund": 2, "after": 0}
    assert alone.ready == 2


def test_a_fund_that_must_cover_more_afterwards_is_filled_further() -> None:
    f = _waiting(home_pay=60_000_00)
    f.facts = [x for x in f.facts if x.attribute != "expense.after_goal"]
    f.facts.append(fact(f.ids["Living"], "expense.after_goal", 35_000_00, "2026-12-01"))
    path = f.walk()
    # Three months of today's ₱30,000 is ₱90,000; of the ₱35,000 afterwards, ₱105,000.
    assert [f.left(m, "Fund") for m in path.months[3:]] == [85_000_00, 100_000_00, 105_000_00]
    assert (path.ready, f.got(path.months[-1], "Fund")) == (6, 5_000_00)


def test_with_no_goal_that_waits_it_walks_until_everything_is_full() -> None:
    f = _waiting()
    f.facts = [x for x in f.facts if x.attribute != "goal.waits_for"]
    f.facts.append(fact(f.ids["Home for good"], "goal.target_amount", 12_000_00, "2026-12-01"))
    f.facts.append(fact(f.ids["Home for good"], "goal.saved_amount", 0, "2026-12-01"))
    f.facts.append(fact(f.ids["Home for good"], "plan.allocation", 1_000_00, "2026-12-01"))
    path = f.walk()
    # The fund is filled to three months of today's ₱30,000. In month 5 it needs only ₱5,000 of the
    # ₱15,000 it gets; from month 6 the ₱15,000 goes to the goal, which needs ₱7,000 more.
    assert [f.left(m, "Fund") for m in path.months] == [
        50_000_00, 60_000_00, 70_000_00, 85_000_00, 90_000_00, 90_000_00
    ]  # fmt: skip
    assert [f.left(m, "Home for good") for m in path.months] == [
        1_000_00, 2_000_00, 3_000_00, 4_000_00, 5_000_00, 12_000_00
    ]  # fmt: skip
    assert (path.ready, path.flag, path.needs, path.goal_id) == (None, None, (), None)


def test_thirteenth_month_pay_comes_in_december_and_the_plan_places_it_nowhere() -> None:
    f = _waiting(home_pay=0)  # never home, so the path goes on
    f.facts.append(fact(f.ids["Pay abroad"], "income.thirteenth_month", 40_000_00, "2026-12-01"))
    path = f.walk(date(2027, 11, 1), months=3)
    assert [m.thirteenth for m in path.months] == [0, 40_000_00, 0]  # the month from December 1
    assert [m.unplanned for m in path.months] == [5_000_00, 45_000_00, 5_000_00]


def test_what_is_left_can_go_to_the_next_open_thing() -> None:
    f = _waiting(fund_months=4)
    f.says("plan.leftover", "next")
    f.facts.append(fact(f.ids["Pay abroad"], "income.thirteenth_month", 30_000_00, "2026-12-01"))
    path = f.walk()
    # ₱20,000 is left after spending: the loan takes ₱5,000 and the ₱5,000 the plan put nowhere,
    # then what it still owes. The fund gets the rest from there, up to ₱120,000 (four months of
    # today's ₱30,000), and the goal needs ₱72,000.
    assert [f.got(m, "Loan") for m in path.months[:2]] == [10_000_00, 5_000_00]
    assert [f.left(m, "Fund") for m in path.months] == [50_000_00, 65_000_00, 85_000_00]
    assert all(m.unplanned == 0 for m in path.months)
    assert path.ready == 3
    # December's 13th-month pay goes on too: ₱50,000 less the loan's last ₱5,000 into the fund.
    bonus = f.walk(date(2027, 11, 1))
    december = bonus.months[1]
    assert (december.thirteenth, december.unplanned, bonus.ready) == (30_000_00, 0, 2)
    assert (f.got(december, "Loan"), f.got(december, "Fund")) == (5_000_00, 45_000_00)
    # A fund the household can't reach never counts as filled, so only what the plan gives it goes
    # there: ₱10,000, then the loan's ₱5,000 with it.
    f.facts = [
        x if x.attribute != "account.liquid" else replace(x, value_text="no") for x in f.facts
    ]
    locked = f.walk(months=3).months
    assert [f.got(m, "Fund") for m in locked] == [10_000_00, 10_000_00, 15_000_00]


def test_what_is_left_fills_the_goals_after_the_fund_and_no_further() -> None:
    f = _waiting(fund_months=1)  # ₱30,000: the fund is full from the start
    f.facts = [x for x in f.facts if x.attribute != "goal.waits_for"]
    home = f.ids["Home for good"]
    f.facts.append(fact(home, "goal.target_amount", 22_000_00, "2026-12-01"))
    f.facts.append(fact(home, "goal.saved_amount", 0, "2026-12-01"))
    f.says("plan.leftover", "next")
    # ₱20,000 a month: the full fund's ₱10,000 goes to the goal, the loan takes its ₱5,000 and the
    # ₱5,000 nobody planned. Next month the loan needs ₱5,000 and the goal ₱12,000: ₱3,000 is left
    # with nothing to go to.
    path = f.walk()
    assert [f.got(m, "Loan") for m in path.months] == [10_000_00, 5_000_00]
    assert [f.left(m, "Home for good") for m in path.months] == [10_000_00, 22_000_00]
    assert [m.unplanned for m in path.months] == [0, 3_000_00]


# --- What the household already knows is coming --------------------------------------------------


def test_a_pay_already_agreed_counts_from_the_month_it_starts() -> None:
    f = _waiting(fund_months=6)
    before = f.walk()
    cut = f.change("Pay abroad", "income.monthly_net", 38_000_00, "2027-03-01")
    path = f.walk()
    assert [m.income for m in path.months[:3]] == [50_000_00, 50_000_00, 38_000_00]
    # ₱38,000 less ₱30,000 and the loan's ₱3,000 leaves ₱5,000: the ₱2,000 extra, then ₱3,000.
    assert [f.got(m, "Fund") for m in path.months[:3]] == [10_000_00, 10_000_00, 3_000_00]
    assert before.ready is not None
    assert path.ready is not None
    assert path.ready > before.ready
    # Each month says which facts it read: the new pay from month 3 on, never before.
    assert [cut.id in m.fact_ids for m in path.months[:4]] == [False, False, True, True]
    assert cut.id in path.fact_ids


def test_what_was_not_known_yet_is_not_counted() -> None:
    f = _waiting(fund_months=6)
    before = f.walk()
    f.change("Pay abroad", "income.monthly_net", 38_000_00, "2027-03-01")  # recorded Dec 15
    then = walk(take_snapshot(HOUSEHOLD, f.facts, ON, at("2026-12-10")), f.entities)
    assert then == before


def test_a_bill_on_the_way_is_paid_from_savings() -> None:
    f = _waiting()
    f.add(
        "expense",
        "Hospital",
        {"expense.monthly_amount": 45_000_00, "expense.essential": "no", "expense.after_goal": 0},
        opened_on=date(2027, 2, 1),
        closed_on=date(2027, 3, 1),
    )
    path = f.walk()
    # Month 2: ₱50,000 less ₱75,000 and the loan's ₱3,000 is ₱28,000 short. Nothing extra is paid.
    second = path.months[1]
    assert (second.expenses, second.from_savings) == (75_000_00, 28_000_00)
    assert (f.got(second, "Loan"), f.got(second, "Fund")) == (3_000_00, 0)
    assert f.left(second, "Fund") == 22_000_00  # ₱50,000 less ₱28,000
    assert path.months[2].expenses == 30_000_00  # and it is over
    # The fund is at ₱32,000, then ₱42,000 as the loan ends a month late, then ₱57,000.
    assert (_waiting().walk().ready, path.ready) == (3, 5)


def test_a_loan_that_starts_later_joins_with_its_first_balance() -> None:
    f = _waiting()
    f.says("preference.debt_strategy", "avalanche")
    f.add("debt", "New loan", _loan(6_000_00, 2_000_00), opened_on=date(2027, 3, 1))
    path = f.walk()
    owed = [{m.name: m.left for m in month.moves if m.kind == "debt"} for month in path.months]
    assert owed[1] == {"Loan": 5_000_00}
    assert owed[2] == {"Loan": 0, "New loan": 4_000_00}  # month 3 starts on March 1
    assert owed[3] == {"New loan": 0}  # its ₱2,000 and what the first loan was getting
    assert path.ready == 4


# --- Never ---------------------------------------------------------------------------------------


def test_the_savings_can_run_out_on_the_way() -> None:
    f = _waiting()
    f.change("Pay abroad", "income.monthly_net", 10_000_00, "2027-02-01")
    path = f.walk()
    # ₱23,000 short from month 2: ₱50,000 covers months 2 and 3, and not month 4 (₱20,000 now, as
    # the loan still asks for ₱3,000).
    assert (path.ready, path.flag, len(path.months)) == (None, "runs_out", 3)
    assert f.left(path.months[-1], "Fund") == 4_000_00


@pytest.mark.parametrize(
    ("change", "flag"),
    [
        ({"income.after_goal": 17_000_00}, "short_after"),
        ({"debt.monthly_rate": Decimal("0.5")}, "never_pays_off"),
        ({"plan.allocation": 0, "debt.minimum_payment": 0}, "never_pays_off"),
        ({"household.emergency_months_target": 24, "fund": 0}, "no_allocation"),
    ],
)
def test_a_goal_that_is_never_reached_says_why(change: dict[str, Any], flag: str) -> None:
    f = _waiting()
    for i, row in enumerate(f.facts):
        if row.attribute in change:
            f.facts[i] = fact(row.entity_id, row.attribute, change[row.attribute], "2026-12-01")
    if "fund" in change:  # nothing goes to the fund, not even what the loan was getting
        f.facts = [
            x for x in f.facts
            if x.entity_id not in (f.ids["Loan"],) and x.attribute != "plan.allocation"
        ]  # fmt: skip
        f.entities = [e for e in f.entities if e.id != f.ids["Loan"]]
    path = f.walk()
    assert (path.ready, path.flag) == (None, flag)
    assert len(path.months) < 40  # it stops once a year brings nothing nearer


def test_a_missing_fact_is_never_guessed() -> None:
    no_target = _waiting()
    no_target.facts = [
        x for x in no_target.facts if x.attribute != "household.emergency_months_target"
    ]
    stopped = no_target.walk()
    assert stopped.flag == "missing_input"
    assert stopped.missing == Missing(None, "household.emergency_months_target")
    # A job that starts later with no pay given stops the path there, not before.
    job = _waiting(fund_months=6)
    job.add("income", "Second job", {}, opened_on=date(2027, 3, 1))
    path = job.walk()
    assert (path.ready, path.flag, len(path.months)) == (None, "missing_input", 2)
    assert path.missing == Missing(job.ids["Second job"], "income.monthly_net")


def test_what_nobody_said_about_afterwards_is_read_the_careful_way() -> None:
    f = _waiting("fund", home_pay=21_000_00)
    f.add("income", "Side job", {"income.monthly_net": 5_000_00})  # will it go on? Nobody said
    f.add("expense", "School", {"expense.monthly_amount": 1_000_00, "expense.essential": "yes"})
    home = f.ids["Home for good"]
    # ₱21,000 with no side job doesn't cover ₱18,000, the school's ₱1,000 and the loan's ₱3,000, so
    # it waits for the loan to end, though the fund is ready before.
    path = f.walk()
    assert {n.kind: n.month for n in path.needs} == {"fund": 2, "after": 3}
    assert (path.ready, f.run().value("goal.monthly_after", home)) == (3, 2_000_00)


def test_two_goals_cant_wait_at_once() -> None:
    f = _waiting()
    f.add("goal", "Retire", {"goal.waits_for": "fund"})
    with pytest.raises(EngineInputError, match="V-18"):
        f.walk()
    with pytest.raises(EngineInputError, match="V-18"):
        f.run()


# --- The figures ---------------------------------------------------------------------------------


def test_the_goals_figures_are_the_paths() -> None:
    f = _waiting(fund_months=4)
    home = f.ids["Home for good"]
    f.facts.append(fact(home, "goal.target_date", date(2027, 5, 1), "2026-12-01"))
    run = f.run()
    assert run.value("goal.months_to_target", home) == 4
    assert run.value("goal.projected_date", home) == date(2027, 5, 1)
    assert run.get("goal.projected_date", home).formula == "F-PATH-1"
    assert run.value("goal.on_track", home) == 1
    # ₱20,000 less ₱18,000, with no loan by then.
    after = run.get("goal.monthly_after", home)
    assert (after.value, after.flag, after.formula) == (2_000_00, None, "F-PATH-2")
    with pytest.raises(KeyError):  # no one amount a month would reach it by its date
        run.get("goal.required_monthly", home)
    # It rests on every fact its months read.
    assert set(f.walk().fact_ids) <= set(run.get("goal.months_to_target", home).input_fact_ids)


def test_a_goal_that_never_comes_is_not_on_track() -> None:
    f = _waiting(home_pay=17_000_00)
    home = f.ids["Home for good"]
    f.facts.append(fact(home, "goal.target_date", date(2030, 1, 1), "2026-12-01"))
    run = f.run()
    months, on_track = run.get("goal.months_to_target", home), run.get("goal.on_track", home)
    assert (months.value, months.flag) == (None, "short_after")
    assert (on_track.value, on_track.flag) == (0, "short_after")
    after = run.get("goal.monthly_after", home)
    assert (after.value, after.flag) == (-1_000_00, "negative")


def test_a_what_if_moves_the_date() -> None:
    f = _waiting(fund_months=4)
    home = f.ids["Home for good"]
    more = Override(uuid.uuid4(), f.ids["Fund"], "plan.allocation", 15_000_00, ON)
    figure = f.run(overrides=[more]).get("goal.months_to_target", home)
    assert figure.value == 3  # 40, 55, 70, 85, and the loan is gone
    assert more.id in figure.input_override_ids


def test_only_a_goal_that_waits_reads_the_months_ahead() -> None:
    f = _waiting()
    f.change("Pay abroad", "income.monthly_net", 38_000_00, "2027-03-01")
    with_it = f.run()
    home = f.ids["Home for good"]
    f.facts = [x for x in f.facts if x.attribute != "goal.waits_for"]
    without = f.run()
    assert [x for x in with_it.figures if x.entity_id != home] == [
        x for x in without.figures if x.entity_id != home
    ]


# --- What changed --------------------------------------------------------------------------------


def test_the_diff_names_a_change_ahead_and_the_pay_it_replaces() -> None:
    f = _waiting(fund_months=6)
    home = f.ids["Home for good"]
    first = f.run()
    cut = f.change("Pay abroad", "income.monthly_net", 38_000_00, "2027-03-01")
    told = f.run()
    moved = diff(first, told, f.facts).get("goal.months_to_target", home)
    assert moved is not None
    assert [(c.label, c.new and c.new.id) for c in moved.facts] == [("new", cut.id)]
    # In March the old pay is over: the new one, which both runs had read, took its place.
    march = f.run(date(2027, 3, 1))
    later = diff(told, march, f.facts).get("goal.months_to_target", home)
    assert later is not None
    [pay] = [c for c in later.facts if c.attribute == "income.monthly_net"]
    assert (pay.label, pay.old and pay.old.id, pay.new and pay.new.id) == (
        "replaced", cut.replaces, cut.id,
    )  # fmt: skip


# --- The demo household --------------------------------------------------------------------------


def test_the_demo_households_debts_end_when_its_figures_say() -> None:
    house = build()
    snapshot = take_snapshot(HOUSEHOLD, house.facts, DEC_1)
    run, path = compute(snapshot, house.entities), walk(snapshot, house.entities)
    debts = {m.entity_id for m in path.months[0].moves if m.kind == "debt"}
    assert debts
    for debt in debts:
        last = max(m.number for m in path.months for x in m.moves if x.entity_id == debt)
        assert last == run.value("debt.payoff_months", debt)
        assert sum(
            x.interest for m in path.months for x in m.moves if x.entity_id == debt
        ) == run.value("debt.total_interest", debt)
    assert all(f.formula not in ("F-PATH-1", "F-PATH-2") for f in run.figures)
