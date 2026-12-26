"""Every plan tried (docs/data-model.md, "Every plan tried", T-1 to T-6), and what
keeping a house rule costs ("House rules", H-5).

A model asked for a plan guesses a few. Code can try them all: every plan that can be said in one
sentence ("keep ₱100,000 in the emergency fund first, then everything on the debts") is walked month
by month, once as things stand and once for each bad month that could come, a bill nobody planned or
a pay that stops. Then they are set beside each other, and beside the household's own plan, by what
they cost and how often they come up short.

It counts the bad months it tried. It says nothing about how likely one is.

Pure like the rest of the engine: a snapshot in, values out.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Final, NamedTuple

from kako.engine.debts import Strategy
from kako.engine.figures import Flag
from kako.engine.house_rules import ATTRIBUTES, HouseRule
from kako.engine.inputs import Inputs, Override
from kako.engine.path import (
    GOES_ON,
    LEFTOVER,
    BadMonth,
    Flows,
    Missing,
    Rule,
    Step,
    Stopped,
    Walk,
    told,
)
from kako.facts.model import EntityRow
from kako.facts.snapshot import Snapshot

STEPS: Final = 10  # the fund's target, in tenths, is what a plan may keep first
ROUND: Final = 5_000_00  # each tenth rounded up to ₱5,000: an amount a person would say
SHARES: Final = (100, 75, 50, 25, 0)  # percent of what is left that goes on the debts
ORDERS: Final[tuple[Strategy, ...]] = ("avalanche", "snowball")
BAD_MONTHS: Final = 24  # how far ahead a bad month is tried, at most
BILL_MONTHS: Final = 3  # a bill of three months' essentials, unless the household names one
WITHOUT: Final = 3  # months the largest pay stops
FARTHEST: Final = 360  # months a plan is walked, at most
NEAR: Final = 3  # months later than the soonest that still count as near it
NEVER: Final = 10**18  # more interest than anyone pays


class NothingToTry(ValueError):
    """No plan can be tried: a fact is missing (`missing`), or there is no debt to pay, no savings
    to fill and no goal, so that every plan is the same one."""

    def __init__(self, missing: Missing | None = None) -> None:
        super().__init__("a fact is missing" if missing else "no debt, no fund to fill, no goal")
        self.missing = missing


@dataclass(frozen=True)
class Trial:
    """One plan, walked once as things stand and once for each bad month tried."""

    name: str | None  # a plan the household has, or was offered; None: one of the plain ones
    rule: Rule | None  # what a plain plan says
    month: int | None  # when it is done: the goal that waits is reached, or nothing is left to do
    flag: Flag | None  # why it never is
    interest: int  # paid on the way, over every debt
    idle: int  # what came in on the way and the plan puts nowhere
    short: tuple[BadMonth, ...]  # the bad months in which the savings run out
    latest: int | None  # when it is done in the worst of the bad months it gets through

    @property
    def marks(self) -> tuple[int, int, int]:
        """What a plan is judged on: when it is done, the interest, how often it comes up short.
        One that is never done is worse than any that is, however little interest it paid before it
        stopped."""
        if self.month is None:
            return (FARTHEST + 1, NEVER, len(self.short))
        return (self.month, self.interest, len(self.short))

    def beats(self, other: Trial) -> bool:
        """No later, no more interest, short in no more bad months, and better on one of them."""
        mine, theirs = self.marks, other.marks
        return mine != theirs and all(a <= b for a, b in zip(mine, theirs, strict=True))


@dataclass(frozen=True)
class Tried:
    snapshot: Snapshot
    goal_id: uuid.UUID | None  # the goal that waits; None: a plan is done when nothing is left
    owing: tuple[uuid.UUID, ...]  # the debts open today
    target: int  # what the emergency fund is filled to
    bill: int  # the bill tried
    pay_id: uuid.UUID | None  # the pay that stops, the largest one
    without: int  # for so many months
    bad: tuple[BadMonth, ...]  # every bad month tried, the same ones for every plan
    plain: tuple[Trial, ...]  # the plain plans, in the order tried
    own: tuple[Trial, ...]  # the household's plan today, then any others asked about
    soonest: Trial | None  # None: no plain plan is ever done
    steadiest: Trial | None
    between: Trial | None  # steadier than the soonest and near it, when that isn't the steadiest

    def outcomes(self) -> tuple[tuple[Trial, ...], ...]:
        """The plain plans by how they come out, the soonest first: several may come out the same.
        In each group the first is the one with the least to remember."""
        groups: dict[tuple[object, ...], list[Trial]] = {}
        for t in sorted(self.plain, key=_soonest):
            groups.setdefault((t.marks, t.flag), []).append(t)
        return tuple(tuple(g) for g in groups.values())

    def beaten_by(self, trial: Trial) -> tuple[Trial, ...]:
        """The plain plans that beat it, the soonest first."""
        return tuple(sorted((t for t in self.plain if t.beats(trial)), key=_soonest))


@dataclass(frozen=True)
class Offer:
    """An option Kako proposed, tried like any other plan: as it was said, then with one sentence
    added, that what a month leaves over goes on to the next open thing (T-6)."""

    label: str
    said: Trial
    goes_on: Trial | None  # None: the household already said so

    @property
    def helps(self) -> bool:
        """Whether the sentence makes it better on every count (T-4)."""
        return self.goes_on is not None and self.goes_on.beats(self.said)


@dataclass(frozen=True)
class Price:
    """One plan walked as it is, then held to a rule every month, through the same bad months."""

    rule: HouseRule
    without: Trial
    kept: Trial
    bad: tuple[BadMonth, ...]


def _simple(t: Trial) -> tuple[int, int, bool]:
    """Between plans that come out the same: the one with less to remember."""
    if t.rule is None:
        return (0, 0, False)
    return (100 - t.rule.on_debts, t.rule.keep, t.rule.order != "avalanche")


def _soonest(t: Trial) -> tuple[object, ...]:
    month, interest, short = t.marks
    return (month, short, interest, *_simple(t))


def _steadiest(t: Trial) -> tuple[object, ...]:
    month, interest, short = t.marks
    return (short, month, interest, *_simple(t))


def rules(owing: int, target: int | None) -> tuple[Rule, ...]:
    """T-1: every plain plan of a household with so many debts and this much to save. One debt has
    one order; with none, or with no fund to fill, there is less to choose."""
    step = -(-(target or 0) // (STEPS * ROUND)) * ROUND
    keeps = sorted({min(step * k, target or 0) for k in range(STEPS + 1)})
    return tuple(
        Rule(keep, share, order)
        for keep in keeps
        for share in (SHARES if owing else (0,))
        for order in (ORDERS if owing > 1 else ORDERS[:1])
    )


class _Walked(NamedTuple):
    done: int | None
    interest: int
    idle: int
    stood: list[Walk]


class _Trier:
    """Walks the plans of one snapshot, which read the same facts once."""

    def __init__(self, snapshot: Snapshot, entities: Sequence[EntityRow]) -> None:
        self.snapshot = snapshot
        self.entities = entities
        self.read: dict[tuple[uuid.UUID, ...], dict[int, Inputs]] = {}

    def start(self, rule: Rule | None, overrides: Sequence[Override] = ()) -> Walk:
        read = self.read.setdefault(tuple(o.id for o in overrides), {})
        return Walk(self.snapshot, self.entities, overrides, rule=rule, read=read)

    def walk(self, w: Walk) -> _Walked:
        """To its end: the month it is done, the interest paid, what was left unplanned, and the
        walk as it stood before each of the first months, for the bad ones to start from."""
        paid = idle = 0
        stood: list[Walk] = []

        def each(step: Step) -> None:
            nonlocal paid, idle
            paid += sum(step.charged.values())
            idle += step.left
            if step.number < BAD_MONTHS:
                stood.append(w.fork())

        w.go(0, each)  # reads the first day and walks nothing
        stood.append(w.fork())
        w.go(FARTHEST, each)
        return _Walked(w.done, paid, idle, stood)

    def through(self, stood: Walk, bad: BadMonth) -> tuple[bool, int | None]:
        """Whether the savings run out when this month goes wrong, and when the plan is done."""
        w = stood.fork()
        w.bad, w.still = bad, 0
        w.go(FARTHEST, lambda _: None)
        return w.runs_dry(), w.done

    def trial(
        self,
        walked: _Walked,
        flag: Flag | None,
        bad: Sequence[BadMonth],
        *,
        name: str | None = None,
        rule: Rule | None = None,
    ) -> Trial:
        done, stood = walked.done, walked.stood
        short, latest = [], done
        for b in bad:
            if b.month <= len(stood):
                out, late = self.through(stood[b.month - 1], b)
            elif flag == "runs_out":  # already, before this month comes
                out, late = True, None
            else:  # nothing changes any more: this month is like the last one walked
                out, late = self.through(stood[-1], replace(b, month=len(stood)))
            if out:
                short.append(b)
            elif latest is not None:
                latest = None if late is None else max(latest, late)
        return Trial(name, rule, done, flag, walked.interest, walked.idle, tuple(short), latest)


def _bad_months(facts: Flows, bill: int, without: int, last: int) -> tuple[BadMonth, ...]:
    """T-2: a bill, or the largest pay stopping (the first by name), in each month to the last."""
    bad = tuple(BadMonth(m, bill=bill) for m in range(1, last + 1) if bill)
    pay = _largest_pay(facts)
    if pay is not None and without:
        bad += tuple(BadMonth(m, pay_id=pay, without=without) for m in range(1, last + 1))
    return bad


def _largest_pay(facts: Flows) -> uuid.UUID | None:
    return max(facts.pays, key=lambda i: facts.pays[i][0], default=None)


def try_plans(
    snapshot: Snapshot,
    entities: Sequence[EntityRow],
    *,
    bill: int | None = None,
    without: int = WITHOUT,
    others: Iterable[tuple[str, Sequence[Override]]] = (),
) -> Tried:
    """Every plain plan, today's plan and the `others` (what-ifs, by name), each walked as things
    stand and through every bad month: a `bill`, or the largest pay stopping for `without` months.
    A missing fact stops it with the reason a path gives (`Trial.flag`)."""
    t = _Trier(snapshot, told(snapshot, entities))
    first = t.start(Rule(0, 100, "avalanche"))  # reads the first day whatever the order of debts
    try:
        facts, target = first.first_day()
    except Stopped as stop:
        raise NothingToTry(stop.missing) from None
    if not (any(first.owed.values()) or target or any(facts.targets.values())):
        raise NothingToTry
    bill = BILL_MONTHS * facts.essential if bill is None else bill

    plans: list[tuple[str | None, Rule | None, Walk]] = [("today", None, t.start(None))]
    plans += [(name, None, t.start(None, values)) for name, values in others]
    plans += [(None, r, t.start(r)) for r in rules(sum(map(bool, first.owed.values())), target)]
    walked = [(name, rule, w, t.walk(w)) for name, rule, w in plans]
    ends = [x.done for *_, x in walked if x.done is not None]
    last = min([BAD_MONTHS, *ends])
    bad = _bad_months(facts, bill, without, last)
    trials = [t.trial(done, w.flag, bad, name=name, rule=rule) for name, rule, w, done in walked]

    plain = tuple(x for x in trials if x.rule is not None)
    ready = [x for x in plain if x.month is not None]
    soonest = min(ready, key=_soonest, default=None)
    steadiest = min(ready, key=_steadiest, default=None)
    between = None
    if soonest is not None and soonest.month is not None:
        near = soonest.month + NEAR
        found = min((x for x in ready if (x.month or 0) <= near), key=_steadiest)
        if len(found.short) < len(soonest.short) and found is not steadiest:
            between = found
    return Tried(
        snapshot=snapshot,
        goal_id=first.goal.id if first.goal is not None else None,
        owing=tuple(d for d in facts.order if first.owed[d] > 0),
        target=target or 0,
        bill=bill,
        pay_id=_largest_pay(facts),
        without=without,
        bad=bad,
        plain=plain,
        own=tuple(x for x in trials if x.rule is None),
        soonest=soonest,
        steadiest=steadiest,
        between=between,
    )


def try_options(
    snapshot: Snapshot,
    entities: Sequence[EntityRow],
    options: Sequence[tuple[str, Sequence[Override]]],
    *,
    bill: int | None = None,
    without: int = WITHOUT,
) -> tuple[Tried, tuple[Offer, ...]]:
    """T-6: the options Kako proposed (each by its label, with its amounts), set beside every plain
    plan. The options are among the plans tried, so all of them go through the same bad months."""
    says = snapshot.get(None, LEFTOVER)
    silent = says is None or says.value_text != GOES_ON
    others: list[tuple[str, Sequence[Override]]] = []
    for label, values in options:
        others.append((label, values))
        if silent:
            on = uuid.uuid5(snapshot.household_id, f"{label}: {LEFTOVER}")
            others.append((label, [*values, Override(on, None, LEFTOVER, GOES_ON, snapshot.on)]))
    tried = try_plans(snapshot, entities, bill=bill, without=without, others=others)
    own = iter(tried.own[1:])
    return tried, tuple(
        Offer(label, next(own), next(own) if silent else None) for label, _ in options
    )


def price_rule(
    snapshot: Snapshot,
    entities: Sequence[EntityRow],
    rule: HouseRule,
    plan: Sequence[Override] = (),
    *,
    bill: int | None = None,
    without: int = WITHOUT,
) -> Price:
    """H-5: what keeping a rule changes. The `plan` (Kako's amounts, before the household changed
    them; none: the plan in force) is walked as it is, then again held to the rule."""
    t = _Trier(snapshot, told(snapshot, entities))
    attribute = ATTRIBUTES[rule.kind]
    rule_id = uuid.uuid5(snapshot.household_id, f"{attribute} {rule.entity_id} {rule.amount}")
    says = Override(rule_id, rule.entity_id, attribute, rule.amount, snapshot.on)
    walks = [t.start(None, plan), t.start(None, [*plan, says])]
    try:
        facts, _ = walks[0].first_day()
    except Stopped as stop:
        raise NothingToTry(stop.missing) from None
    walked = [(w, t.walk(w)) for w in walks]
    last = min([BAD_MONTHS, *(x.done for _, x in walked if x.done is not None)])
    bad = _bad_months(facts, BILL_MONTHS * facts.essential if bill is None else bill, without, last)
    as_is, kept = (t.trial(x, w.flag, bad, name="plan") for w, x in walked)
    return Price(rule, as_is, kept, bad)


__all__ = [
    "BAD_MONTHS",
    "WITHOUT",
    "NothingToTry",
    "Offer",
    "Price",
    "Trial",
    "Tried",
    "price_rule",
    "rules",
    "try_options",
    "try_plans",
]
