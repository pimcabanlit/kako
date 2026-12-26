"""House rules: limits a household puts on every plan (docs/data-model.md, "House rules").

Four kinds and no others, so code can always tell whether a plan keeps one:

- `fund_first`: nothing extra on the debts until the savings it can reach hold so much;
- `keep_free`: leave at least so much a month with no job;
- `at_least`: put at least so much a month into one debt, account or goal;
- `at_most`: never more than so much a month.

This module says whether a split of one month's money keeps a rule (`keeps`), moves the least money
that makes it keep them all (`hold`, which the path does every month), and lists the rules a
household's change could stand for (`candidates`). It never picks one: the family's words say which,
and a person says yes. Pure, like the rest of the engine.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Final, Literal, get_args

RuleKind = Literal["fund_first", "keep_free", "at_least", "at_most"]
KINDS: Final[tuple[RuleKind, ...]] = get_args(RuleKind)
ATTRIBUTES: Final[Mapping[RuleKind, str]] = {k: f"rule.{k}" for k in KINDS}
ABOUT_ONE: Final[frozenset[RuleKind]] = frozenset({"at_least", "at_most"})


@dataclass(frozen=True)
class HouseRule:
    kind: RuleKind
    amount: int  # centavos: in the savings for `fund_first`, a month for the others
    entity_id: uuid.UUID | None = None  # the one thing `at_least` and `at_most` are about

    def __post_init__(self) -> None:
        if (self.entity_id is not None) != (self.kind in ABOUT_ONE):
            raise ValueError(f"{self.kind}: about one thing, or about the household")
        # Nothing more than ₱0 is a rule ("pay nothing extra on the house"); at least ₱0 is not.
        if self.amount < 0 or (self.amount == 0 and self.kind != "at_most"):
            raise ValueError(f"{self.kind}: an amount above ₱0")


@dataclass(frozen=True)
class Split:
    """One month's money: what is left once the bills and the least payments are paid, and where a
    plan puts it."""

    left: int
    put: Mapping[uuid.UUID, int]  # on top of a debt's least payment
    # Every open thing, debts in payoff order, then accounts with the fund first, then goals by
    # priority, and what each can still take this month (None: any amount).
    room: Mapping[uuid.UUID, int | None]
    debts: frozenset[uuid.UUID]
    fund: uuid.UUID | None  # the emergency fund
    savings: int  # in the accounts it can reach, before this month
    reachable: frozenset[uuid.UUID] = field(default_factory=frozenset)  # those accounts

    def into(self, entity_id: uuid.UUID) -> int:
        return self.put.get(entity_id, 0)

    @property
    def free(self) -> int:
        return self.left - sum(self.put.values())

    @property
    def extra(self) -> int:
        """What goes on the debts above their least payments."""
        return sum(self.into(d) for d in self.debts)

    @property
    def saved(self) -> int:
        """The reachable savings once this month's money is in them."""
        return self.savings + sum(self.into(a) for a in self.reachable)

    def fund_goal(self, amount: int) -> int:
        """What `fund_first` asks for: no more than the fund is ever filled to."""
        room = self.room.get(self.fund) if self.fund is not None else 0
        return amount if room is None else min(amount, self.savings + room)

    def can_take(self, entity_id: uuid.UUID) -> int:
        """What this thing could get this month if it came before everything else."""
        room = self.room[entity_id]
        return self.left if room is None else min(room, self.left)


def keeps(rule: HouseRule, s: Split) -> bool:
    """H-2: whether this split keeps the rule. A rule about a thing that is paid, full or closed
    asks nothing, and no rule asks for more than the month has."""
    if rule.kind == "fund_first":
        return s.extra == 0 or s.saved >= s.fund_goal(rule.amount)
    if rule.kind == "keep_free":
        return s.free >= min(rule.amount, max(s.left, 0))
    if rule.entity_id is None or rule.entity_id not in s.room:
        return True
    if rule.kind == "at_most":
        return s.into(rule.entity_id) <= rule.amount
    return s.into(rule.entity_id) >= min(rule.amount, s.can_take(rule.entity_id))


def hold(rules: Iterable[HouseRule], s: Split) -> Split:
    """The split nearest to this one that keeps the rules: money moves only where a rule makes it.

    When the month can't keep them all, `at_most` comes first, then `keep_free`, `fund_first` and
    `at_least`. What an `at_most` turns away goes to the next open thing, as a paid debt's does."""
    rules = tuple(rules)
    if all(keeps(r, s) for r in rules):
        return s
    order = list(s.room)
    put = {e: s.into(e) for e in order}
    most = {r.entity_id: r.amount for r in rules if r.kind == "at_most"}
    cap = {e: min(s.can_take(e), most.get(e, s.left)) for e in order}
    least = {r.entity_id: r.amount for r in rules if r.kind == "at_least"}
    first = max((r.amount for r in rules if r.kind == "fund_first"), default=0)
    lacking = max(s.fund_goal(first) - s.savings, 0) if first else 0

    # The least each thing is left with when another one needs money.
    floor = {e: min(least.get(e, 0), cap[e]) for e in order}
    if lacking:
        # Until the savings are there, no debt has a claim; the fund's comes before every other.
        floor |= dict.fromkeys(s.debts & floor.keys(), 0)
        if s.fund is not None:
            floor[s.fund] = max(floor[s.fund], min(lacking, cap[s.fund]))

    # `keep_free`: what is over the month's budget comes off the last things first.
    free = max((r.amount for r in rules if r.kind == "keep_free"), default=0)
    budget = max(s.left - free, 0)
    over = sum(put.values()) - budget
    for floors in (floor, dict.fromkeys(order, 0)):
        for e in reversed(order):
            cut = min(max(over, 0), max(put[e] - floors[e], 0))
            put[e] -= cut
            over -= cut

    # `at_most`: what it turns away waits for the next open thing.
    turned = 0
    for e in order:
        if e in most and put[e] > cap[e]:
            turned += put[e] - cap[e]
            put[e] = cap[e]

    # `fund_first`: the debts' extra fills the savings, and none is paid until they are there.
    if lacking and s.fund is not None:
        short = lacking - sum(put[a] for a in s.reachable if a in put)
        for source in (None, *(d for d in reversed(order) if d in s.debts)):
            more = min(
                max(short, 0),
                cap[s.fund] - put[s.fund],
                turned if source is None else put[source],
            )
            put[s.fund] += more
            short -= more
            if source is None:
                turned -= more
            else:
                put[source] -= more
        if short > 0:
            for d in s.debts & put.keys():
                turned += put[d]
                put[d] = cap[d] = 0

    # `at_least`: from what was turned away, what had no job, then the last things first.
    for e in order:
        short = min(least.get(e, 0), cap[e]) - put[e]
        if short <= 0:
            continue
        more = min(short, turned + max(budget - sum(put.values()) - turned, 0))
        turned -= min(more, turned)
        put[e] += more
        short -= more
        for other in reversed(order):
            if other != e:
                more = min(short, max(put[other] - floor[other], 0))
                put[other] -= more
                put[e] += more
                short -= more

    for e in order:
        if s.room[e] is not None:  # it is open until it is full: a plain account never is
            more = min(turned, cap[e] - put[e])
            put[e] += more
            turned -= more
    return replace(s, put=put)


def broken(rules: Iterable[HouseRule], s: Split) -> tuple[HouseRule, ...]:
    """The rules this split breaks and need not: the nearest split that holds them keeps them."""
    rules = tuple(rules)
    held = hold(rules, s)
    return tuple(r for r in rules if not keeps(r, s) and keeps(r, held))


def _asks_too_much(rule: HouseRule, s: Split) -> bool:
    """Whether the month kept the rule only because it had too little to give."""
    if rule.kind == "keep_free":
        return rule.amount > s.left
    if rule.kind == "at_least" and rule.entity_id is not None and rule.entity_id in s.room:
        return rule.amount > s.can_take(rule.entity_id)
    return False


def candidates(
    proposed: Split,
    changed: Split,
    said: Collection[int] = (),
    held: Collection[HouseRule] = (),
) -> tuple[HouseRule, ...]:
    """H-3: the rules a change could stand for. Kako's split breaks each one and the family's keeps
    it. Its amount is one they said (`said`), one in their own split, or what the emergency fund is
    filled to; never one anybody worked out. A plan they agreed to before rules nothing out: what
    they want from now on is what they say now.

    `held` are the rules they kept until then. When their split breaks one, a looser amount for it
    is listed too, though Kako's split keeps that one as well."""
    amounts = {a for a in said if a > 0}
    found: list[HouseRule] = []
    full: set[int] = set()
    if changed.fund is not None and (room := changed.room.get(changed.fund)) is not None:
        full = {changed.savings + room}
    for amount in sorted(amounts | full):
        if amount > 0 and changed.fund is not None:
            found.append(HouseRule("fund_first", amount))
    found += [HouseRule("keep_free", a) for a in sorted(amounts | {changed.free}) if a > 0]
    for e in changed.room:
        got = changed.into(e)
        found += [HouseRule("at_least", a, e) for a in sorted(amounts | {got}) if a > 0]
        found += [HouseRule("at_most", a, e) for a in sorted(amounts | {got})]
    loosened = {(h.kind, h.entity_id) for h in broken(held, changed)}
    return tuple(
        r
        for r in found
        if (not keeps(r, proposed) or (r.kind, r.entity_id) in loosened)
        and keeps(r, changed)
        and not _asks_too_much(r, changed)
    )


__all__ = [
    "ABOUT_ONE",
    "ATTRIBUTES",
    "KINDS",
    "HouseRule",
    "RuleKind",
    "Split",
    "broken",
    "candidates",
    "hold",
    "keeps",
]
