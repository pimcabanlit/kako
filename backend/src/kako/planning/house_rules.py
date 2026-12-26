"""House rules in words (`engine/house_rules.py`; docs/data-model.md, "House rules").

Code writes every sentence, so a rule reads the same wherever it is shown: beside the change it came
from, in the question to the household, and next to a plan that breaks it. Pure.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from kako.agents.present import day, money
from kako.engine import Override
from kako.engine.dates import add_months
from kako.engine.house_rules import ATTRIBUTES, HouseRule, RuleKind, broken, hold
from kako.engine.path import Stopped, Walk, told
from kako.engine.tried import Price, Trial
from kako.facts.model import EntityRow, FactRow
from kako.facts.snapshot import Snapshot

KIND_OF: dict[str, RuleKind] = {attribute: kind for kind, attribute in ATTRIBUTES.items()}


def rule_words(
    rule: HouseRule,
    names: Mapping[uuid.UUID, str],
    *,
    debts: frozenset[uuid.UUID] = frozenset(),
    full: int | None = None,
) -> str:
    """The rule as one sentence. `full`: what the emergency fund is filled to today, said when the
    rule is to fill it."""
    amount = money(rule.amount)
    if rule.kind == "fund_first":
        upto = "until it is full, at" if rule.amount == full else "until it holds"
        return f"Fill the emergency fund first, {upto} {amount}, before anything extra on the debts"
    if rule.kind == "keep_free":
        return f"Leave at least {amount} free every month, with no job"
    name = names[rule.entity_id] if rule.entity_id is not None else ""
    thing = name if "'s " in name else f"the {name}"  # Mika's college fund, the Credit card
    extra = " extra" if rule.entity_id in debts else ""
    where = f"on {thing}" if extra else f"into {thing}"
    if rule.kind == "at_least":
        return f"Put at least {amount}{extra} {where} every month"
    if rule.amount == 0:
        return f"Put nothing{extra} {where}"
    return f"Never put more than {amount}{extra} {where} in a month"


@dataclass(frozen=True)
class PriceRow:
    """One thing keeping the rule may change: without it, with it, and whether that is better."""

    title: str
    without: str
    kept: str
    better: bool | None  # None: the same


@dataclass(frozen=True)
class Priced:
    """What keeping a rule changes in the plan Kako proposed (H-5)."""

    rows: tuple[PriceRow, ...]
    words: str


@dataclass(frozen=True)
class BrokenBy:
    """The household's rules one plan breaks and need not, and the nearest month that keeps them."""

    rules: tuple[tuple[FactRow, str], ...]  # each rule's fact, and the rule in words
    nearest: dict[uuid.UUID, int]  # what each open thing gets then


def rule_of(fact: FactRow) -> HouseRule | None:
    """The rule a fact says, or None for any other fact."""
    if fact.attribute not in KIND_OF or fact.value_money is None:
        return None
    return HouseRule(KIND_OF[fact.attribute], fact.value_money, fact.entity_id)


def rules_held(snapshot: Snapshot) -> dict[HouseRule, FactRow]:
    """The house rules in force on the snapshot's date."""
    return {rule: f for f in snapshot.facts if (rule := rule_of(f)) is not None}


def broken_by(
    snapshot: Snapshot, entities: Sequence[EntityRow], overrides: Sequence[Override]
) -> BrokenBy | None:
    """What an ordinary month of these allocations breaks (H-2), or None: it keeps every rule, there
    is none, or a fact is missing and nothing can be told."""
    held = rules_held(snapshot)
    if not held:
        return None
    try:
        month = Walk(snapshot, told(snapshot, entities), overrides).month()
    except Stopped:
        return None
    found = broken(held, month)
    if not found:
        return None
    names = {e.id: e.name for e in entities}
    in_words = sorted(
        ((held[r], rule_words(r, names, debts=month.debts)) for r in found), key=lambda f: f[1]
    )
    return BrokenBy(tuple(in_words), dict(hold(held, month).put))


def _done(on: date, trial: Trial) -> str:
    return "never" if trial.month is None else day(add_months(on, trial.month))


def _row(title: str, without: str, kept: str, less: int) -> PriceRow:
    """`less`: how much less of it there is with the rule kept; less is better."""
    return PriceRow(title, without, kept, None if less == 0 else less > 0)


def priced(price: Price, on: date, goal: str | None) -> Priced:
    """The price as rows and as a sentence. `goal`: the goal that waits, if there is one."""
    a, b = price.without, price.kept
    done = f"{goal} reached" if goal else "Everything paid and saved"
    rows = [_row(done, _done(on, a), _done(on, b), a.marks[0] - b.marks[0])]
    if a.month == b.month:
        parts = [f"{done[0].lower() if not goal else done[0]}{done[1:]} on the same day"]
        if a.month is None:
            parts = [f"{goal or 'everything paid and saved'} is still never reached"]
    else:
        parts = [
            f"{done[0].lower() if not goal else done[0]}{done[1:]} moves from "
            f"{_done(on, a)} to {_done(on, b)}"
        ]
    if a.month is not None and b.month is not None:
        more = b.interest - a.interest
        rows.append(_row("Interest until then", money(a.interest), money(b.interest), -more))
        parts.append(
            f"{money(abs(more))} {'more' if more > 0 else 'less'} interest"
            if more
            else "the same interest"
        )
    if price.bad:
        short, kept, bad = len(a.short), len(b.short), len(price.bad)
        rows.append(
            _row(
                "Bad months that empty the savings",
                f"{short} of {bad}",
                f"{kept} of {bad}",
                short - kept,
            )
        )
        instead = f" instead of {short}" if short != kept else ", as before"
        parts.append(f"savings that run out in {kept} of {bad} bad months{instead}")
    return Priced(tuple(rows), f"In the plan Kako proposed, keeping it means: {'; '.join(parts)}.")
