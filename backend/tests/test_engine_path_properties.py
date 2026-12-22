"""Properties the path holds for any household, on seeded random ones (docs/data-model.md, "The
path"). A failure always repeats: every case is drawn from `random.Random(seed)`."""

from __future__ import annotations

import random
import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from kako.engine import compute
from kako.engine.dates import HORIZON_MONTHS, add_months
from kako.engine.path import Path, walk
from kako.facts.model import EntityRow, FactRow
from kako.facts.snapshot import take_snapshot
from tests.support.facts import HOUSEHOLD, entity, fact, replaced

SEEDS = range(60)
ON = date(2027, 1, 15)
START = "2026-06-01"


class Drawn:
    """A random household whose plan fits what it has left each month."""

    def __init__(self, seed: int, *, waits: bool) -> None:
        self.rng = rng = random.Random(seed)  # noqa: S311 - seeded so a failure repeats
        self.entities: list[EntityRow] = []
        self.facts: list[FactRow] = []
        self.pay = [self._new("income", f"Pay {i}") for i in range(rng.randint(1, 2))]
        income = 0
        for e in self.pay:
            income += self._says(e, "income.monthly_net", rng.randint(20_000_00, 90_000_00))
        spent = 0
        for i in range(rng.randint(1, 3)):
            e = self._new("expense", f"Cost {i}")
            spent += self._says(e, "expense.monthly_amount", rng.randint(0, income // 5))
            self._says(e, "expense.essential", rng.choice(["yes", "no"]))
        self.debts = [self._new("debt", f"Debt {i}") for i in range(rng.randint(0, 3))]
        minimums = 0
        for e in self.debts:
            self._says(e, "debt.balance", rng.randint(1, 400_000_00))
            self._says(e, "debt.monthly_rate", Decimal(rng.randint(0, 40_000)) / 1_000_000)
            minimums += self._says(e, "debt.minimum_payment", rng.randint(0, income // 12))
        self.fund = self._new("account", "Fund")
        cash = self._new("account", "Cash")
        for e, purpose in ((self.fund, "emergency"), (cash, "general")):
            self._says(e, "account.balance", rng.randint(0, 200_000_00))
            self._says(e, "account.liquid", rng.choice(["yes", "yes", "no"]))
            self._says(e, "account.purpose", purpose)
        self.goals = [self._new("goal", f"Goal {i}") for i in range(rng.randint(0, 2))]
        for i, e in enumerate(self.goals):
            self._says(e, "goal.target_amount", rng.randint(0, 300_000_00))
            self._says(e, "goal.saved_amount", rng.randint(0, 100_000_00))
            self._says(e, "goal.priority", i + 1)
        left = income - spent - minimums
        for e in (*self.debts, self.fund, *self.goals):
            put = rng.choice([0, rng.randint(0, max(left, 0))])
            left -= self._says(e, "plan.allocation", put)
        self.facts.append(fact(None, "household.emergency_months_target", rng.randint(1, 9), START))
        strategy = rng.choice(["avalanche", "snowball"])
        self.facts.append(fact(None, "preference.debt_strategy", strategy, START))
        if waits:
            home = self._new("goal", "The one that waits")
            kinds = ["debts", "fund", "debts_and_fund"]
            self._says(home, "goal.waits_for", rng.choice(kinds))
            for e in self.pay:
                self._says(e, "income.after_goal", rng.randint(0, income))
            if rng.random() < 0.5:
                self.facts.append(fact(None, "plan.leftover", "next", START))

    def _new(self, kind: str, name: str) -> uuid.UUID:
        row = entity(kind, name)
        self.entities.append(row)
        return row.id

    def _says[V: (int, Decimal, str)](self, entity_id: uuid.UUID, attribute: str, value: V) -> V:
        self.facts.append(fact(entity_id, attribute, value, START))
        return value

    def change_pay(self) -> None:
        """Up to three pays already agreed to change in the next two years, each after the last."""
        months = sorted(self.rng.sample(range(1, 24), self.rng.randint(1, 3)))
        for month in months:
            target = self.rng.choice(self.pay)
            [old] = [
                f for f in self.facts
                if (f.entity_id, f.attribute, f.replaced_by)
                == (target, "income.monthly_net", None)
            ]  # fmt: skip
            value = self.rng.randint(0, 2 * (old.value_money or 0))
            starts = add_months(ON, month).isoformat()
            closed, new = replaced(old, value, starts, "2027-01-01")
            self.facts = [closed if f.id == old.id else f for f in self.facts] + [new]

    def walk(self, facts: list[FactRow] | None = None) -> Path:
        snapshot = take_snapshot(HOUSEHOLD, self.facts if facts is None else facts, ON)
        return walk(snapshot, self.entities)


@pytest.mark.parametrize("seed", SEEDS)
def test_a_steady_household_meets_the_figures_that_count_at_this_rate(seed: int) -> None:
    drawn = Drawn(seed, waits=False)
    run = compute(take_snapshot(HOUSEHOLD, drawn.facts, ON), drawn.entities)
    path = drawn.walk()
    length = len(path.months)
    for debt in drawn.debts:
        rows = [m for month in path.months for m in month.moves if m.entity_id == debt]
        payoff = run.get("debt.payoff_months", debt)
        if payoff.value is None:
            assert rows[-1].left > 0
        elif payoff.value <= length:  # type: ignore[operator]
            assert (len(rows), rows[-1].left) == (payoff.value, 0)
            assert sum(m.interest for m in rows) == run.value("debt.total_interest", debt)
    # What a finished debt or a full fund was getting moves on, so nothing is later than at the
    # plan's own rate, and it is sooner when something finished first.
    for goal in drawn.goals:
        target = next(
            f.value_money for f in drawn.facts
            if (f.entity_id, f.attribute) == (goal, "goal.target_amount")
        )  # fmt: skip
        months = run.value("goal.months_to_target", goal)
        if isinstance(months, int) and 0 < months <= length:
            held = next(m.left for m in path.months[months - 1].moves if m.entity_id == goal)
            assert held == target


@pytest.mark.parametrize("seed", SEEDS)
def test_every_month_adds_up_and_follows_the_one_before(seed: int) -> None:
    drawn = Drawn(seed, waits=seed % 2 == 0)
    drawn.change_pay()
    path = drawn.walk()
    left = {
        f.entity_id: f.value_money or 0
        for f in drawn.facts
        if f.attribute in ("debt.balance", "account.balance", "goal.saved_amount")
    }
    for n, month in enumerate(path.months, start=1):
        assert (month.number, month.on) == (n, add_months(ON, n))
        put = sum(m.amount for m in month.moves)
        assert month.income + month.thirteenth + month.from_savings == (
            month.expenses + put + month.unplanned
        )
        assert min(month.from_savings, month.unplanned) == 0  # never both short and left over
        drawn_down = month.from_savings
        for m in month.moves:
            assert m.amount >= 0
            assert m.left >= 0
            before = left.get(m.entity_id, 0)
            if m.kind == "debt":
                assert m.left == before + m.interest - m.amount
            else:
                taken = before + m.amount - m.left
                assert 0 <= taken <= drawn_down
                drawn_down -= taken
            left[m.entity_id] = m.left
        assert drawn_down == 0  # all of it came out of an account
        if month.from_savings:  # a short month pays only what it must
            assert all(m.amount == 0 for m in month.moves if m.kind != "debt")


@pytest.mark.parametrize("seed", SEEDS)
def test_a_month_reads_only_what_is_true_when_it_starts(seed: int) -> None:
    drawn = Drawn(seed, waits=True)
    drawn.change_pay()
    path = drawn.walk()
    by_id = {f.id: f for f in drawn.facts}
    for month in path.months:
        starts = add_months(ON, month.number - 1)
        read = [by_id[i] for i in month.fact_ids]
        for f in read:
            assert f.valid_from <= starts
            assert f.valid_to is None or starts < f.valid_to
        pays = [
            f for f in (by_id[i] for i in month.fact_ids) if f.attribute == "income.monthly_net"
        ]
        assert month.income == sum(f.value_money or 0 for f in pays)
        assert set(month.fact_ids) <= set(path.fact_ids)
    assert len(path.months) <= HORIZON_MONTHS
    assert (path.ready is None) == (path.flag is not None)
    if path.ready is not None:
        assert path.ready == len(path.months)
        assert all(n.month is not None and n.month <= path.ready for n in path.needs)


@pytest.mark.parametrize("seed", SEEDS)
def test_the_order_the_rows_come_in_changes_nothing(seed: int) -> None:
    drawn = Drawn(seed, waits=True)
    drawn.change_pay()
    first = drawn.walk()
    drawn.rng.shuffle(drawn.facts)
    drawn.rng.shuffle(drawn.entities)
    assert drawn.walk() == first


@pytest.mark.parametrize("seed", SEEDS)
def test_more_pay_never_makes_the_goal_later(seed: int) -> None:
    drawn = Drawn(seed, waits=True)
    drawn.change_pay()
    first = drawn.walk()
    more = [
        replace(f, value_money=(f.value_money or 0) + 5_000_00)
        if f.attribute == "income.monthly_net"
        else f
        for f in drawn.facts
    ]
    richer = drawn.walk(more)
    if first.ready is not None:
        assert richer.ready is not None
        assert richer.ready <= first.ready
