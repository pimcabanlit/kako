"""The path: the household month by month, with the plan it has agreed (docs/data-model.md, "The
path", P-1 to P-4).

The figures answer "how long at this rate" from one day's facts. The path walks there: each month
reads the facts true at its start (a salary already agreed to start in March counts from March),
pays what must be paid, puts the rest where the plan says, and hands what a finished thing was
getting to the next one still open. Every month keeps what came in, what went where, and the facts
it read, so a date far away can be followed back month by month.

A goal can **wait**: it is reached in the first month when the debts are paid, the emergency fund is
at its target, its own amount is saved, and the household could live on what comes in afterwards.
Coming home for good, leaving a job or retiring are goals like that.

Pure like the rest of the engine: a snapshot in, values out. The path never borrows, never guesses a
missing fact, and never counts money the plan hasn't placed (the household can say that what is
left each month goes to the next open thing).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final, Literal

from kako.engine.arith import interest
from kako.engine.dates import HORIZON_MONTHS, add_months
from kako.engine.debts import Debt, strategy_order
from kako.engine.figures import Flag
from kako.engine.inputs import EngineInputError, Inputs, Override
from kako.engine.trace import Trace
from kako.facts.model import EntityRow
from kako.facts.snapshot import Snapshot

NeedKind = Literal["debts", "fund", "saved", "after"]
FUND_MONTHS: Final = "household.emergency_months_target"
STILL_MONTHS: Final = (
    12  # a whole year in which nothing gets nearer, with nothing ahead to change it
)


@dataclass(frozen=True)
class Move:
    """What one debt, account or goal got in a month."""

    entity_id: uuid.UUID
    kind: Literal["debt", "account", "goal"]
    name: str
    amount: int  # paid on the debt, or put into the account or goal
    interest: int  # a debt's interest that month, added before the payment
    left: int  # at the month's end: what the debt still owes, or what the account or goal holds


@dataclass(frozen=True)
class Month:
    number: int  # 1 is the first month after the as-of date
    on: date  # the day it ends: the as-of date + `number` months
    income: int
    thirteenth: int  # 13th-month pay, in the month that starts in December
    expenses: int
    moves: tuple[Move, ...]  # debts in payoff order, then accounts, then goals by priority
    from_savings: int  # taken out of the savings it can reach: more went out than came in
    unplanned: int  # came in and the plan puts it nowhere
    fact_ids: tuple[uuid.UUID, ...]  # every fact the month read, sorted
    override_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True)
class Need:
    """One thing a waiting goal needs, and the first month from which it holds to the end of the
    path (0: already on the as-of date; None: not by the path's last month)."""

    kind: NeedKind
    month: int | None


@dataclass(frozen=True)
class Missing:
    """The fact the path needed and didn't find."""

    entity_id: uuid.UUID | None  # None: a household-wide fact
    attribute: str


@dataclass(frozen=True)
class Path:
    on: date
    months: tuple[Month, ...]
    goal_id: uuid.UUID | None  # the goal that waits, if the household has one
    needs: tuple[Need, ...]
    ready: int | None  # the month the goal is reached; 0: already; None: see `flag`
    flag: Flag | None
    missing: Missing | None  # with `missing_input`
    # What is left a month from the day the goal is reached (or from the last day walked, when it
    # never is). None with no goal that waits, or a missing fact.
    after: int | None
    # Every fact and what-if value the answer rests on: the months', and those that say what is
    # waited for and what comes in and goes out afterwards.
    fact_ids: tuple[uuid.UUID, ...]
    override_ids: tuple[uuid.UUID, ...]

    @property
    def ready_on(self) -> date | None:
        return None if self.ready is None else add_months(self.on, self.ready)


def _missing(entity: EntityRow | None, attribute: str) -> _Stop:
    return _Stop("missing_input", Missing(entity.id if entity else None, attribute))


class _Stop(Exception):
    """The path can't go further, and why."""

    def __init__(self, flag: Flag, missing: Missing | None = None) -> None:
        super().__init__(flag)
        self.flag: Flag = flag
        self.missing = missing


@dataclass(frozen=True)
class _Terms:
    rate: Decimal
    minimum: int
    extra: int


@dataclass
class _Flows:
    """What one stretch of days says comes in, goes out and is planned: read once, used by every
    month that starts in it."""

    inputs: Inputs
    trace: Trace
    income: int
    thirteenth: int
    expenses: int
    essential: int
    income_after: int
    expenses_after: int
    essential_after: int
    debts: dict[uuid.UUID, _Terms]
    order: list[uuid.UUID]  # the open debts in payoff order
    into: dict[uuid.UUID, int]  # each account's and goal's `plan.allocation`
    fund: EntityRow | None  # the emergency fund
    fund_months: int | None
    accounts: list[EntityRow]
    liquid: frozenset[uuid.UUID]
    goals: list[EntityRow]  # by priority, then name
    sweeps: bool  # what is left at a month's end goes to the next open thing (`plan.leftover`)
    targets: dict[uuid.UUID, int]


def waiting_goal(inputs: Inputs) -> EntityRow | None:
    """The open goal that waits for something (`goal.waits_for`): one at most (V-18)."""
    found = [g for g in inputs.open_entities("goal") if inputs.get(g.id, "goal.waits_for")]
    if len(found) > 1:
        raise EngineInputError("two goals wait on the same date (V-18)")
    return found[0] if found else None


class _Walk:
    def __init__(
        self,
        snapshot: Snapshot,
        entities: Iterable[EntityRow],
        overrides: Iterable[Override],
        scheduled: frozenset[uuid.UUID],
    ) -> None:
        self.snapshot = snapshot
        self.scheduled = scheduled
        self.entities = tuple(entities)
        self.overrides = tuple(overrides)
        edges = set(snapshot.changes_after())
        edges |= {o.valid_from for o in self.overrides}
        edges |= {o.until for o in self.overrides if o.until is not None}
        for e in self.entities:
            edges |= {d for d in (e.opened_on, e.closed_on) if d is not None}
        self.edges = sorted(d for d in edges if d > snapshot.on)
        self.flows_at: dict[int, _Flows] = {}
        self.goal = waiting_goal(Inputs(snapshot, self.entities, self.overrides))
        self.waits_for = ""
        self.after: int | None = (
            None  # left a month, were the goal reached on the last day looked at
        )
        # What a stretch had a value for: a pay or a spending line that was known and has ended
        # stops there, while one that was never known is missing.
        self.had: set[tuple[uuid.UUID, str]] = set()
        # The household as the months leave it.
        self.opening: dict[uuid.UUID, int] = {}  # each debt when the path met it: the payoff order
        self.owed: dict[uuid.UUID, int] = {}
        self.held: dict[uuid.UUID, int] = {}  # each account
        self.saved: dict[uuid.UUID, int] = {}  # each goal
        self.paid_off: set[uuid.UUID] = set()  # debts paid on the way: what they got moves on
        self.pool = 0  # the savings the household can reach (F-SAV-1's liquid balance)

    # --- Reading a stretch of days -------------------------------------------------------------

    def flows(self, on: date) -> _Flows:
        stretch = sum(1 for d in self.edges if d <= on)
        if stretch not in self.flows_at:
            first = self.snapshot.on if stretch == 0 else self.edges[stretch - 1]
            self.flows_at[stretch] = self._read(first)
        return self.flows_at[stretch]

    def _amount(self, t: Trace, entity: EntityRow, attribute: str) -> int:
        value = t.money(entity.id, attribute)
        if value is not None:
            self.had.add((entity.id, attribute))
            return value
        if (entity.id, attribute) in self.had:
            return 0
        raise _missing(entity, attribute)

    def _read(self, on: date) -> _Flows:
        snapshot = self.snapshot if on == self.snapshot.on else self.snapshot.at(on)
        inputs = Inputs(snapshot, self.entities, self.overrides)
        t = Trace(inputs)
        income = thirteenth = income_after = 0
        for e in inputs.open_entities("income"):
            amount = self._amount(t, e, "income.monthly_net")
            after = t.money(e.id, "income.after_goal") if self.goal is not None else None
            income += amount
            income_after += after or 0  # a pay nobody said goes on isn't counted afterwards
            thirteenth += t.money(e.id, "income.thirteenth_month") or 0
        expenses = essential = expenses_after = essential_after = 0
        for e in inputs.open_entities("expense"):
            amount = self._amount(t, e, "expense.monthly_amount")
            after = t.money(e.id, "expense.after_goal") if self.goal is not None else None
            marked = t.text(e.id, "expense.essential")
            if marked is None and amount:
                raise _missing(e, "expense.essential")
            expenses += amount
            expenses_after += amount if after is None else after  # and what is spent goes on
            if marked == "yes":
                essential += amount
                essential_after += amount if after is None else after

        debts: dict[uuid.UUID, _Terms] = {}
        rows: list[Debt] = []
        for e in inputs.open_entities("debt"):
            owed = self.owed.get(e.id)
            if owed is None:
                owed = _known(t.money(e.id, "debt.balance"), e, "debt.balance")
            if owed == 0 and e.id not in self.paid_off:
                continue  # nothing was owed when the path met it: it has no payment to pass on
            monthly, annual = t.rate(e.id, "debt.monthly_rate"), t.rate(e.id, "debt.annual_rate")
            if (monthly is None) == (annual is None):
                raise _missing(e, "debt.monthly_rate")
            rate = Debt.rate_from(monthly, annual)
            minimum = _known(t.money(e.id, "debt.minimum_payment"), e, "debt.minimum_payment")
            debts[e.id] = _Terms(rate, minimum, t.allocation(e.id))
            if owed > 0:
                opening = self.opening.setdefault(e.id, owed)
                rows.append(Debt(e.id, e.name, opening, rate, minimum, 0))
        order = [d.entity_id for d in rows]
        if len(rows) > 1:
            strategy = t.text(None, "preference.debt_strategy")
            if strategy not in ("avalanche", "snowball"):
                raise _Stop("strategy_missing")
            order = [d.entity_id for d in strategy_order(rows, strategy)]  # type: ignore[arg-type]

        into: dict[uuid.UUID, int] = {}
        liquid: set[uuid.UUID] = set()
        accounts = inputs.open_entities("account")
        fund: EntityRow | None = None
        for a in accounts:
            into[a.id] = t.allocation(a.id)
            reachable, purpose = t.text(a.id, "account.liquid"), t.text(a.id, "account.purpose")
            if reachable is None or purpose is None:
                raise _missing(a, "account.liquid" if reachable is None else "account.purpose")
            if reachable == "yes":
                liquid.add(a.id)
            if purpose == "emergency":
                if fund is not None:
                    raise EngineInputError("two accounts are the emergency fund (V-16)")
                fund = a
        accounts.sort(key=lambda a: fund is None or a.id != fund.id)  # the fund, then by name
        targets: dict[uuid.UUID, int] = {}
        ranked: list[tuple[int, str, str, EntityRow]] = []
        for g in inputs.open_entities("goal"):
            into[g.id] = t.allocation(g.id)
            target = t.money(g.id, "goal.target_amount")
            waits = t.text(g.id, "goal.waits_for") is not None
            if target is None and not waits:
                raise _missing(g, "goal.target_amount")
            targets[g.id] = target or 0  # a goal that waits may need nothing of its own
            place = t.count(g.id, "goal.priority")
            ranked.append((HORIZON_MONTHS if place is None else place, g.name, str(g.id), g))
        return _Flows(
            inputs=inputs,
            trace=t,
            income=income,
            thirteenth=thirteenth,
            expenses=expenses,
            essential=essential,
            income_after=income_after,
            expenses_after=expenses_after,
            essential_after=essential_after,
            debts=debts,
            order=order,
            into=into,
            fund=fund,
            fund_months=t.count(None, FUND_MONTHS),
            accounts=accounts,
            liquid=frozenset(liquid),
            goals=[g for *_, g in sorted(ranked, key=lambda r: r[:3])],
            sweeps=t.text(None, "plan.leftover") == "next",
            targets=targets,
        )

    def admit(self, f: _Flows) -> None:
        """What the path meets for the first time joins with its balance then."""
        for debt_id in f.order:
            if debt_id not in self.owed:
                self.owed[debt_id] = self.opening[debt_id]
        for a in f.accounts:
            if a.id not in self.held:
                self.held[a.id] = _known(
                    f.trace.money(a.id, "account.balance"), a, "account.balance"
                )
                if a.id in f.liquid:
                    self.pool += self.held[a.id]
        for g in f.goals:
            if g.id not in self.saved:
                saved = f.trace.money(g.id, "goal.saved_amount")
                if f.targets[g.id]:
                    _known(saved, g, "goal.saved_amount")
                self.saved[g.id] = saved or 0

    # --- One month -------------------------------------------------------------------------------

    def fund_target(self, f: _Flows) -> int | None:
        """What the emergency fund is filled to (F-SAV-2). While a goal waits for it, no less than
        what the months after the goal will need."""
        if f.fund_months is None:
            return None
        now = f.fund_months * f.essential
        return max(now, f.fund_months * f.essential_after) if "fund" in self.waits_for else now

    def month(self, number: int) -> Month:
        f = self.flows(add_months(self.snapshot.on, number - 1))
        self.admit(f)
        december = add_months(self.snapshot.on, number - 1).month == 12
        thirteenth = f.thirteenth if december else 0
        open_debts = [d for d in f.order if self.owed.get(d, 0) > 0]
        charged: dict[uuid.UUID, int] = {}
        paid: dict[uuid.UUID, int] = {}
        for d in open_debts:
            charged[d] = interest(self.owed[d], f.debts[d].rate)
            self.owed[d] += charged[d]
            paid[d] = min(f.debts[d].minimum, self.owed[d])
            self.owed[d] -= paid[d]
        left = f.income + thirteenth - f.expenses - sum(paid.values())
        from_savings = 0
        if left < 0:
            from_savings = min(-left, self.pool)
            self._draw(f, from_savings)
            left += from_savings
            if left < 0:
                raise _Stop("runs_out")

        # What a debt paid off on the way was getting, minimum and extra, moves to the next thing
        # still open: the first open debt, or once there is none, the fund and then the goals.
        done = [d for d in self.paid_off - self.scheduled if d in f.debts]
        moving = sum(f.debts[d].minimum + f.debts[d].extra for d in done)
        put: dict[uuid.UUID, int] = {}
        ahead = [d for d in open_debts if d not in self.scheduled]
        for d in ahead:
            want = f.debts[d].extra + (moving if d == ahead[0] else 0)
            put[d] = min(want, self.owed[d], left)
            self.owed[d] -= put[d]
            left -= put[d]
        if ahead:
            moving = 0
        target = self.fund_target(f)
        for a in f.accounts:
            want = f.into[a.id]
            if f.fund is not None and a.id == f.fund.id:
                want += moving
                moving = 0
                if target is None:
                    if want:
                        raise _missing(None, FUND_MONTHS)
                elif self.pool >= target:
                    moving, want = want, 0  # it is full: what it was getting moves on too
                else:
                    want = min(want, target - self.pool)
            put[a.id] = min(want, left)
            self.held[a.id] += put[a.id]
            if a.id in f.liquid:
                self.pool += put[a.id]
            left -= put[a.id]
        still = [g for g in f.goals if self.saved[g.id] < f.targets[g.id]]
        moving += sum(f.into[g.id] for g in f.goals if g not in still)
        for g in still:
            want = f.into[g.id] + (moving if g == still[0] else 0)
            put[g.id] = min(want, f.targets[g.id] - self.saved[g.id], left)
            self.saved[g.id] += put[g.id]
            left -= put[g.id]
        if f.sweeps:
            left = self._sweep(f, ahead, put, left)
        self.paid_off |= {d for d in open_debts if self.owed[d] == 0}

        names = f.inputs.entities
        moves = [
            Move(d, "debt", names[d].name, paid[d] + put.get(d, 0), charged[d], self.owed[d])
            for d in open_debts
        ]
        moves += [Move(a.id, "account", a.name, put[a.id], 0, self.held[a.id]) for a in f.accounts]
        moves += [
            Move(g.id, "goal", g.name, put.get(g.id, 0), 0, self.saved[g.id]) for g in f.goals
        ]
        return Month(
            number=number,
            on=add_months(self.snapshot.on, number),
            income=f.income,
            thirteenth=thirteenth,
            expenses=f.expenses,
            moves=tuple(moves),
            from_savings=from_savings,
            unplanned=left,
            fact_ids=tuple(sorted(f.trace.facts, key=str)),
            override_ids=tuple(sorted(f.trace.overrides, key=str)),
        )

    def _sweep(
        self, f: _Flows, open_debts: list[uuid.UUID], put: dict[uuid.UUID, int], left: int
    ) -> int:
        """Put what is left into what is still open, one thing at a time: the debts, the emergency
        fund up to its target, the goals. What nothing needs stays unplanned."""
        for d in open_debts:
            more = min(left, self.owed[d])
            self.owed[d] -= more
            put[d] += more
            left -= more
        target = self.fund_target(f)
        if f.fund is not None and f.fund.id in f.liquid and target is not None:
            more = min(left, max(target - self.pool, 0))
            self.held[f.fund.id] += more
            self.pool += more
            put[f.fund.id] += more
            left -= more
        for g in f.goals:
            more = min(left, max(f.targets[g.id] - self.saved[g.id], 0))
            self.saved[g.id] += more
            put[g.id] = put.get(g.id, 0) + more
            left -= more
        return left

    def _draw(self, f: _Flows, amount: int) -> None:
        """Take what a month is short of out of the savings the household can reach: the emergency
        fund first, then the others by name."""
        self.pool -= amount
        for a in (a for a in f.accounts if a.id in f.liquid):
            taken = min(amount, self.held[a.id])
            self.held[a.id] -= taken
            amount -= taken

    def nothing_left(self, on: date) -> bool:
        """Every debt is paid, and the fund and every goal are full."""
        f = self.flows(on)
        self.admit(f)
        target = self.fund_target(f)
        full = f.fund is None or target is None or self.pool >= target
        reached = all(self.saved[g.id] >= f.targets[g.id] for g in f.goals)
        return full and reached and not any(self.owed.get(d, 0) for d in f.order)

    # --- What the goal waits for -----------------------------------------------------------------

    def unmet(self, on: date) -> dict[NeedKind, bool]:
        """Each thing the goal needs, and whether it is still missing on this day."""
        if self.goal is None:
            return {}
        f = self.flows(on)
        self.admit(f)
        found: dict[NeedKind, bool] = {}
        owing = [d for d in f.order if self.owed.get(d, 0) > 0]
        if "debts" in self.waits_for:
            found["debts"] = bool(owing)
        if "fund" in self.waits_for:
            if f.fund_months is None:
                raise _missing(None, FUND_MONTHS)
            found["fund"] = self.pool < f.fund_months * f.essential_after
        if f.targets.get(self.goal.id, 0):
            found["saved"] = self.saved[self.goal.id] < f.targets[self.goal.id]
        minimums = sum(min(f.debts[d].minimum, self.owed[d]) for d in owing)
        self.after = f.income_after - f.expenses_after - minimums
        found["after"] = self.after < 0
        return found


def _known(value: int | None, entity: EntityRow, attribute: str) -> int:
    if value is None:
        raise _missing(entity, attribute)
    return value


def _why_never(unmet: dict[NeedKind, bool]) -> Flag:
    """The first thing the goal needs that nothing brings nearer."""
    if unmet.get("debts"):
        return "never_pays_off"
    return "no_allocation" if unmet.get("fund") or unmet.get("saved") else "short_after"


def walk(
    snapshot: Snapshot,
    entities: Iterable[EntityRow],
    overrides: Iterable[Override] = (),
    *,
    months: int | None = None,
    scheduled: frozenset[uuid.UUID] = frozenset(),
    past: date | None = None,
) -> Path:
    """The household month by month from the snapshot's date. With a goal that waits, to the month
    it is reached; without one, until every debt is paid and the fund and the goals are full.
    `months` stops it sooner. A debt in `scheduled` is paid by its lender's schedule and
    nothing else: it takes no extra, and once paid its payment moves on to nothing (W-3). The goal
    isn't reached on `past` or before it: something due that day is still to be paid."""
    w = _Walk(snapshot, entities, overrides, scheduled)
    limit = HORIZON_MONTHS if months is None else min(months, HORIZON_MONTHS)
    walked: list[Month] = []
    last_unmet: dict[NeedKind, int] = {}
    unmet: dict[NeedKind, bool] = {}
    ready: int | None = None
    flag: Flag | None = None
    missing: Missing | None = None
    try:
        first = w.flows(snapshot.on)
        if w.goal is not None:
            w.waits_for = first.trace.text(w.goal.id, "goal.waits_for") or ""
        w.admit(first)
        still = 0
        while True:
            number = len(walked)
            on = add_months(snapshot.on, number)
            unmet = w.unmet(on)
            for kind, lacking in unmet.items():
                last_unmet[kind] = number + 1 if lacking else last_unmet.get(kind, 0)
            if w.goal is not None and not any(unmet.values()) and (past is None or on > past):
                ready = number
                break
            if still >= STILL_MONTHS or number >= HORIZON_MONTHS:
                if w.goal is not None:
                    flag = _why_never(unmet)
                break
            settled = not w.edges or on >= w.edges[-1]
            if number >= limit or (w.goal is None and settled and w.nothing_left(on)):
                break
            before = (dict(w.owed), w.pool, dict(w.saved))
            walked.append(w.month(number + 1))
            still = still + 1 if settled and _no_nearer(before, w) else 0
    except _Stop as stop:
        flag, missing = stop.flag, stop.missing
    facts = {i for f in w.flows_at.values() for i in f.trace.facts}
    values = {i for f in w.flows_at.values() for i in f.trace.overrides}
    return Path(
        on=snapshot.on,
        months=tuple(walked),
        goal_id=w.goal.id if w.goal is not None else None,
        needs=tuple(
            Need(kind, None if unmet.get(kind, True) else since)
            for kind, since in last_unmet.items()
        ),
        ready=ready,
        flag=flag,
        missing=missing,
        after=w.after if missing is None else None,
        fact_ids=tuple(sorted(facts, key=str)),
        override_ids=tuple(sorted(values, key=str)),
    )


def _no_nearer(before: tuple[dict[uuid.UUID, int], int, dict[uuid.UUID, int]], w: _Walk) -> bool:
    """Whether a month brought nothing nearer: no debt fell, no savings or goal grew."""
    owed, pool, saved = before
    fell = any(left < owed.get(d, 0) for d, left in w.owed.items())
    grew = any(held > saved.get(g, 0) for g, held in w.saved.items())
    return not fell and not grew and w.pool <= pool


__all__ = ["Missing", "Month", "Move", "Need", "Path", "waiting_goal", "walk"]
