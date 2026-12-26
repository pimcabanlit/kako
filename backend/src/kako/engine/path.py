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

import copy
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final, Literal

from kako.engine.arith import interest
from kako.engine.dates import HORIZON_MONTHS, add_months
from kako.engine.debts import Debt, Strategy, strategy_order
from kako.engine.figures import Flag
from kako.engine.house_rules import ABOUT_ONE, ATTRIBUTES, HouseRule, Split, hold
from kako.engine.inputs import EngineInputError, Inputs, Override
from kako.engine.trace import Trace
from kako.facts.model import EntityRow
from kako.facts.snapshot import Snapshot

NeedKind = Literal["debts", "fund", "saved", "after"]
FUND_MONTHS: Final = "household.emergency_months_target"
LEFTOVER: Final = "plan.leftover"  # what happens to money a month leaves over
GOES_ON: Final = "next"  # it goes into the next open thing (P-3)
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


@dataclass(frozen=True)
class Rule:
    """A plan said in one sentence, instead of an amount for each thing (docs/data-model.md, "Every
    plan tried", T-1): keep so much in the emergency fund first, then put a share of what is left
    each month on the debts, in one order, and the rest into the fund and the goals. What one side
    has no use for goes to the other."""

    keep: int  # what the reachable savings are filled to before anything else, and again when used
    on_debts: int  # percent of what is left after that; 0 to 100
    order: Strategy

    def __post_init__(self) -> None:
        if self.keep < 0 or not 0 <= self.on_debts <= 100:
            raise ValueError("a rule keeps ₱0 or more, and puts 0 to 100% on the debts")


@dataclass(frozen=True)
class BadMonth:
    """Something that goes wrong in one month (T-2): a bill nobody planned, or a pay that stops for
    some months from then."""

    month: int  # 1 is the first month after the as-of date
    bill: int = 0
    pay_id: uuid.UUID | None = None
    without: int = 0  # months the pay doesn't come

    def stops(self, number: int) -> bool:
        return self.month <= number < self.month + self.without

    @property
    def last(self) -> int:
        """The last month it touches."""
        return self.month + max(self.without, 1) - 1


def _missing(entity: EntityRow | None, attribute: str) -> Stopped:
    return Stopped("missing_input", Missing(entity.id if entity else None, attribute))


class Stopped(Exception):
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
class Flows:
    """What one stretch of days says comes in, goes out and is planned: read once, used by every
    month that starts in it."""

    inputs: Inputs
    trace: Trace
    income: int
    thirteenth: int
    pays: dict[uuid.UUID, tuple[int, int]]  # each pay's own part of the two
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
    house: tuple[HouseRule, ...]  # the rules the household put on every plan (H-4)


@dataclass(frozen=True)
class Step:
    """One month as it was walked."""

    number: int
    flows: Flows
    income: int
    thirteenth: int
    expenses: int
    charged: dict[uuid.UUID, int]  # each open debt's interest
    paid: dict[uuid.UUID, int]  # and its minimum payment, in payoff order
    put: dict[uuid.UUID, int]  # what each thing got of what was left
    from_savings: int
    left: int  # what stays unplanned


def waiting_goal(inputs: Inputs) -> EntityRow | None:
    """The open goal that waits for something (`goal.waits_for`): one at most (V-18)."""
    found = [g for g in inputs.open_entities("goal") if inputs.get(g.id, "goal.waits_for")]
    if len(found) > 1:
        raise EngineInputError("two goals wait on the same date (V-18)")
    return found[0] if found else None


class Walk:
    """A household partway along its path. `walk` runs one from the first day to its end;
    `engine/tried.py` runs many, each on its own `fork`."""

    def __init__(
        self,
        snapshot: Snapshot,
        entities: Iterable[EntityRow],
        overrides: Iterable[Override],
        scheduled: frozenset[uuid.UUID] = frozenset(),
        rule: Rule | None = None,
        read: dict[int, Inputs] | None = None,
        past: date | None = None,
    ) -> None:
        self.snapshot = snapshot
        self.scheduled = scheduled
        self.past = past  # the goal isn't reached on this day or before it
        self.rule = rule
        self.bad: BadMonth | None = None
        # Each stretch's facts, which every walk of the same snapshot reads the same way: walks that
        # are tried side by side share them.
        self.read = {} if read is None else read
        self.entities = tuple(entities)
        self.overrides = tuple(overrides)
        edges = set(snapshot.changes_after())
        edges |= {o.valid_from for o in self.overrides}
        edges |= {o.until for o in self.overrides if o.until is not None}
        for e in self.entities:
            edges |= {d for d in (e.opened_on, e.closed_on) if d is not None}
        self.edges = sorted(d for d in edges if d > snapshot.on)
        self.flows_at: dict[int, Flows] = {}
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
        # Where the walk is, and how it ended.
        self.number = 0  # months walked
        self.still = 0  # months in a row in which nothing got nearer
        self.last_unmet: dict[NeedKind, int] = {}
        self.unmet_now: dict[NeedKind, bool] = {}
        self.ready: int | None = None
        self.all_done = False  # nothing is left to pay or to fill
        self.flag: Flag | None = None
        self.missing: Missing | None = None

    @property
    def done(self) -> int | None:
        """The month the goal that waits is reached, or with none, everything is paid and filled."""
        return self.ready if self.goal is not None else self.number if self.all_done else None

    def runs_dry(self) -> bool:
        """Whether the savings run out: on the way, or later, because the walk ended with nothing
        getting nearer while a year of the same months uses some of them up."""
        if self.flag == "runs_out" or self.still < STILL_MONTHS:
            return self.flag == "runs_out"
        year = self.fork()
        try:
            for number in range(self.number + 1, self.number + 13):
                year.step(number)
        except Stopped:
            return True
        return year.pool < self.pool

    def fork(self) -> Walk:
        """The same household at the same month, to walk on from here on its own."""
        twin = copy.copy(self)
        twin.flows_at, twin.had = dict(self.flows_at), set(self.had)
        twin.opening, twin.owed = dict(self.opening), dict(self.owed)
        twin.held, twin.saved = dict(self.held), dict(self.saved)
        twin.paid_off, twin.last_unmet = set(self.paid_off), dict(self.last_unmet)
        return twin

    # --- Reading a stretch of days -------------------------------------------------------------

    def flows(self, on: date) -> Flows:
        stretch = sum(1 for d in self.edges if d <= on)
        if stretch not in self.flows_at:
            first = self.snapshot.on if stretch == 0 else self.edges[stretch - 1]
            if stretch not in self.read:
                snapshot = self.snapshot if stretch == 0 else self.snapshot.at(first)
                self.read[stretch] = Inputs(snapshot, self.entities, self.overrides)
            self.flows_at[stretch] = self._read(self.read[stretch])
        return self.flows_at[stretch]

    def _amount(self, t: Trace, entity: EntityRow, attribute: str) -> int:
        value = t.money(entity.id, attribute)
        if value is not None:
            self.had.add((entity.id, attribute))
            return value
        if (entity.id, attribute) in self.had:
            return 0
        raise _missing(entity, attribute)

    def _read(self, inputs: Inputs) -> Flows:
        t = Trace(inputs)
        income = thirteenth = income_after = 0
        pays: dict[uuid.UUID, tuple[int, int]] = {}
        for e in inputs.open_entities("income"):
            amount = self._amount(t, e, "income.monthly_net")
            after = t.money(e.id, "income.after_goal") if self.goal is not None else None
            income += amount
            income_after += after or 0  # a pay nobody said goes on isn't counted afterwards
            extra = t.money(e.id, "income.thirteenth_month") or 0
            thirteenth += extra
            pays[e.id] = (amount, extra)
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
            strategy = self.rule.order if self.rule else t.text(None, "preference.debt_strategy")
            if strategy not in ("avalanche", "snowball"):
                raise Stopped("strategy_missing")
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
        return Flows(
            inputs=inputs,
            trace=t,
            income=income,
            thirteenth=thirteenth,
            pays=pays,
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
            sweeps=t.text(None, LEFTOVER) == GOES_ON,
            targets=targets,
            house=_house_rules(t, [*debts, *into]),
        )

    def admit(self, f: Flows) -> None:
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

    def fund_target(self, f: Flows) -> int | None:
        """What the emergency fund is filled to (F-SAV-2). While a goal waits for it, no less than
        what the months after the goal will need."""
        if f.fund_months is None:
            return None
        now = f.fund_months * f.essential
        return max(now, f.fund_months * f.essential_after) if "fund" in self.waits_for else now

    def step(self, number: int) -> Step:
        """Walk one month: the household is left as it ends."""
        f = self.flows(add_months(self.snapshot.on, number - 1))
        self.admit(f)
        december = add_months(self.snapshot.on, number - 1).month == 12
        income, thirteenth, expenses = f.income, f.thirteenth if december else 0, f.expenses
        if (bad := self.bad) is not None:
            expenses += bad.bill if number == bad.month else 0
            if bad.pay_id in f.pays and bad.stops(number):
                income -= f.pays[bad.pay_id][0]
                thirteenth -= f.pays[bad.pay_id][1] if december else 0
        open_debts = [d for d in f.order if self.owed.get(d, 0) > 0]
        charged: dict[uuid.UUID, int] = {}
        paid: dict[uuid.UUID, int] = {}
        for d in open_debts:
            charged[d] = interest(self.owed[d], f.debts[d].rate)
            self.owed[d] += charged[d]
            paid[d] = min(f.debts[d].minimum, self.owed[d])
            self.owed[d] -= paid[d]
        left = income + thirteenth - expenses - sum(paid.values())
        from_savings = 0
        if left < 0:
            from_savings = min(-left, self.pool)
            self._draw(f, from_savings)
            left += from_savings
            if left < 0:
                raise Stopped("runs_out")

        ahead = [d for d in open_debts if d not in self.scheduled]
        put: dict[uuid.UUID, int] = {}
        if self.rule is None:
            left = self._by_plan(f, ahead, put, left)
        else:
            left = self._by_rule(f, self.rule, ahead, put, left)
        if f.house:
            left = self._held_to(f, ahead, put, left)
        self.paid_off |= {d for d in open_debts if self.owed[d] == 0}

        return Step(number, f, income, thirteenth, expenses, charged, paid, put, from_savings, left)

    def told(self, step: Step) -> Month:
        """The month just walked, with every balance as it left it and every fact it read."""
        f, put = step.flows, step.put
        names = f.inputs.entities
        moves = [
            Move(d, "debt", names[d].name, paid + put.get(d, 0), step.charged[d], self.owed[d])
            for d, paid in step.paid.items()
        ]
        moves += [
            Move(a.id, "account", a.name, put.get(a.id, 0), 0, self.held[a.id]) for a in f.accounts
        ]
        moves += [
            Move(g.id, "goal", g.name, put.get(g.id, 0), 0, self.saved[g.id]) for g in f.goals
        ]
        return Month(
            number=step.number,
            on=add_months(self.snapshot.on, step.number),
            income=step.income,
            thirteenth=step.thirteenth,
            expenses=step.expenses,
            moves=tuple(moves),
            from_savings=step.from_savings,
            unplanned=step.left,
            fact_ids=tuple(sorted(f.trace.facts, key=str)),
            override_ids=tuple(sorted(f.trace.overrides, key=str)),
        )

    def _by_plan(
        self, f: Flows, ahead: list[uuid.UUID], put: dict[uuid.UUID, int], left: int
    ) -> int:
        """What is left goes where the household's plan puts it (P-1 and P-3), and the rest of it
        is unplanned."""
        # What a debt paid off on the way was getting, minimum and extra, moves to the next thing
        # still open: the first open debt, or once there is none, the fund and then the goals.
        done = [d for d in self.paid_off - self.scheduled if d in f.debts]
        moving = sum(f.debts[d].minimum + f.debts[d].extra for d in done)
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
            left = self._more_on_debts(ahead, put, left)
            left = self._more_saved(f, put, left)
        return left

    def _by_rule(
        self, f: Flows, rule: Rule, ahead: list[uuid.UUID], put: dict[uuid.UUID, int], left: int
    ) -> int:
        """What is left goes where the rule says (T-1), and nothing stays unplanned while something
        is still open. A debt paid off passes nothing on by name: its payment is part of what is
        left."""
        left = self._more_in_fund(f, put, left, rule.keep)
        on_debts = left * rule.on_debts // 100
        over = self._more_on_debts(ahead, put, on_debts)
        over = self._more_saved(f, put, left - on_debts + over)
        return self._more_on_debts(ahead, put, over)

    def _held_to(
        self, f: Flows, ahead: list[uuid.UUID], put: dict[uuid.UUID, int], left: int
    ) -> int:
        """The month as the plan has it, moved as little as the household's own rules ask (H-4)."""
        month = self._split(
            f,
            put,
            left + sum(put.values()),
            {d: self.owed[d] + put.get(d, 0) for d in ahead},
            self.pool - sum(put.get(a, 0) for a in f.liquid),
            {g.id: self.saved[g.id] - put.get(g.id, 0) for g in f.goals},
        )
        held = hold(f.house, month)
        for e, amount in held.put.items():
            more = amount - put.get(e, 0)
            if e in self.owed:
                self.owed[e] -= more
            elif e in self.held:
                self.held[e] += more
                self.pool += more if e in f.liquid else 0
            else:
                self.saved[e] += more
            put[e] = amount
        return held.free

    def _split(
        self,
        f: Flows,
        put: dict[uuid.UUID, int],
        left: int,
        owed: dict[uuid.UUID, int],
        savings: int,
        saved: dict[uuid.UUID, int],
    ) -> Split:
        """One month's money as the house rules read it, every balance as it was before `put`."""
        target = self.fund_target(f)
        room: dict[uuid.UUID, int | None] = dict(owed)
        for a in f.accounts:
            is_fund = f.fund is not None and a.id == f.fund.id
            room[a.id] = max(target - savings, 0) if is_fund and target is not None else None
        for g in f.goals:
            room[g.id] = max(f.targets[g.id] - saved[g.id], 0)
        fund = f.fund.id if f.fund is not None and f.fund.id in f.liquid else None
        return Split(left, put, room, frozenset(owed), fund, savings, f.liquid)

    def month(self) -> Split:
        """An ordinary month of the plan on the as-of date, before any house rule moves its money:
        what is left once the bills and the least payments are paid, and the amounts the plan puts
        on top. 13th-month pay is left out: it comes once a year, and a rule is for every month.
        Raises Stopped when a fact is missing."""
        f, _ = self.first_day()
        owed: dict[uuid.UUID, int] = {}
        left = f.income - f.expenses
        for d in (d for d in f.order if self.owed.get(d, 0) > 0):
            due = self.owed[d] + interest(self.owed[d], f.debts[d].rate)
            least = min(f.debts[d].minimum, due)
            owed[d] = due - least
            left -= least
        put = {d: f.debts[d].extra for d in owed} | dict(f.into)
        return self._split(f, put, left, owed, self.pool, self.saved)

    def _more_on_debts(self, ahead: list[uuid.UUID], put: dict[uuid.UUID, int], left: int) -> int:
        """Put what is left on the open debts, one after the other; what they don't need is back."""
        for d in ahead:
            more = min(left, self.owed[d])
            self.owed[d] -= more
            put[d] = put.get(d, 0) + more
            left -= more
        return left

    def _more_in_fund(
        self, f: Flows, put: dict[uuid.UUID, int], left: int, up_to: int | None = None
    ) -> int:
        """Fill the emergency fund to its target, or to `up_to` when that is less."""
        target = self.fund_target(f)
        if f.fund is None or f.fund.id not in f.liquid or target is None:
            return left
        more = min(left, max((target if up_to is None else min(up_to, target)) - self.pool, 0))
        self.held[f.fund.id] += more
        self.pool += more
        put[f.fund.id] = put.get(f.fund.id, 0) + more
        return left - more

    def _more_saved(self, f: Flows, put: dict[uuid.UUID, int], left: int) -> int:
        """Put what is left into the emergency fund, then the goals. What nothing needs is back."""
        left = self._more_in_fund(f, put, left)
        for g in f.goals:
            more = min(left, max(f.targets[g.id] - self.saved[g.id], 0))
            self.saved[g.id] += more
            put[g.id] = put.get(g.id, 0) + more
            left -= more
        return left

    def _draw(self, f: Flows, amount: int) -> None:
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

    # --- The months in a row ---------------------------------------------------------------------

    def first_day(self) -> tuple[Flows, int | None]:
        """The household on the as-of date, and what its emergency fund is filled to."""
        f = self.flows(self.snapshot.on)
        if self.goal is not None:
            self.waits_for = f.trace.text(self.goal.id, "goal.waits_for") or ""
        self.admit(f)
        return f, self.fund_target(f) if f.fund is not None else None

    def go(self, limit: int, each: Callable[[Step], object]) -> None:
        """Walk on from where this is, handing each month to `each`, until the goal is reached (or
        with no goal that waits, everything is done), nothing gets nearer, or `limit` months."""
        on = self.snapshot.on
        try:
            if not self.flows_at:
                self.first_day()
            while not self._over(limit, add_months(on, self.number)):
                before = (dict(self.owed), self.pool, dict(self.saved))
                settled = self._settled(add_months(on, self.number))
                step = self.step(self.number + 1)
                self.number += 1
                each(step)
                if self.bad is not None and self.number <= self.bad.last:
                    settled = False  # a pay that stops for a year comes back after it
                self.still = self.still + 1 if settled and _no_nearer(before, self) else 0
        except Stopped as stop:
            self.flag, self.missing = stop.flag, stop.missing

    def _settled(self, on: date) -> bool:
        """No fact, thing or what-if value is still to start or end."""
        return not self.edges or on >= self.edges[-1]

    def _over(self, limit: int, on: date) -> bool:
        """Whether the walk ends on this day, and how."""
        self.unmet_now = self.unmet(on)
        for kind, lacking in self.unmet_now.items():
            self.last_unmet[kind] = self.number + 1 if lacking else self.last_unmet.get(kind, 0)
        met = self.goal is not None and not any(self.unmet_now.values())
        if met and (self.past is None or on > self.past):
            self.ready = self.number
            return True
        if self.still >= STILL_MONTHS or self.number >= HORIZON_MONTHS:
            if self.goal is not None:
                self.flag = _why_never(self.unmet_now)
            return True
        if self.number >= limit:
            return True
        self.all_done = self.goal is None and self._settled(on) and self.nothing_left(on)
        return self.all_done


def _house_rules(t: Trace, things: Iterable[uuid.UUID]) -> tuple[HouseRule, ...]:
    """The rules that hold on a day. Each is a fact like any other, read and cited as one."""
    found: list[HouseRule] = []
    things = tuple(things)
    for kind, attribute in ATTRIBUTES.items():
        about: tuple[uuid.UUID | None, ...] = things if kind in ABOUT_ONE else (None,)
        for entity_id in about:
            amount = t.money(entity_id, attribute)
            if amount is not None and (amount > 0 or kind == "at_most"):
                found.append(HouseRule(kind, amount, entity_id))
    return tuple(found)


def _known(value: int | None, entity: EntityRow, attribute: str) -> int:
    if value is None:
        raise _missing(entity, attribute)
    return value


def _why_never(unmet: dict[NeedKind, bool]) -> Flag:
    """The first thing the goal needs that nothing brings nearer."""
    if unmet.get("debts"):
        return "never_pays_off"
    return "no_allocation" if unmet.get("fund") or unmet.get("saved") else "short_after"


def told(snapshot: Snapshot, entities: Iterable[EntityRow]) -> tuple[EntityRow, ...]:
    """The household's things Kako had been told anything about by then. One it was told of only
    later is not part of the household yet: that nothing is known of it is no missing fact."""
    known = {f.entity_id for f in snapshot.known()}
    return tuple(e for e in entities if e.id in known)


def walk(
    snapshot: Snapshot,
    entities: Iterable[EntityRow],
    overrides: Iterable[Override] = (),
    *,
    months: int | None = None,
    scheduled: frozenset[uuid.UUID] = frozenset(),
    past: date | None = None,
    rule: Rule | None = None,
) -> Path:
    """The household month by month from the snapshot's date. With a goal that waits, to the month
    it is reached; without one, until every debt is paid and the fund and the goals are full.
    `months` stops it sooner. A debt in `scheduled` is paid by its lender's schedule and
    nothing else: it takes no extra, and once paid its payment moves on to nothing (W-3). The goal
    isn't reached on `past` or before it: something due that day is still to be paid.
    A `rule` takes the place of the amounts the household has agreed (T-1)."""
    w = Walk(snapshot, entities, overrides, scheduled, rule, past=past)
    limit = HORIZON_MONTHS if months is None else min(months, HORIZON_MONTHS)
    walked: list[Month] = []
    w.go(limit, lambda step: walked.append(w.told(step)))
    facts = {i for f in w.flows_at.values() for i in f.trace.facts}
    values = {i for f in w.flows_at.values() for i in f.trace.overrides}
    return Path(
        on=snapshot.on,
        months=tuple(walked),
        goal_id=w.goal.id if w.goal is not None else None,
        needs=tuple(
            Need(kind, None if w.unmet_now.get(kind, True) else since)
            for kind, since in w.last_unmet.items()
        ),
        ready=w.ready,
        flag=w.flag,
        missing=w.missing,
        after=w.after if w.missing is None else None,
        fact_ids=tuple(sorted(facts, key=str)),
        override_ids=tuple(sorted(values, key=str)),
    )


def _no_nearer(before: tuple[dict[uuid.UUID, int], int, dict[uuid.UUID, int]], w: Walk) -> bool:
    """Whether a month brought nothing nearer: no debt fell, no savings or goal grew."""
    owed, pool, saved = before
    fell = any(left < owed.get(d, 0) for d, left in w.owed.items())
    grew = any(held > saved.get(g, 0) for g, held in w.saved.items())
    return not fell and not grew and w.pool <= pool


__all__ = [
    "GOES_ON",
    "LEFTOVER",
    "BadMonth",
    "Missing",
    "Month",
    "Move",
    "Need",
    "Path",
    "Rule",
    "Step",
    "Stopped",
    "Walk",
    "told",
    "waiting_goal",
    "walk",
]
