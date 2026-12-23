"""Every plan tried, in words (`engine/tried.py`; docs/data-model.md, "Every plan tried"): each plan
as one sentence, what was tried, and what a plan would change against today's. `kako every-plan`
prints them.

Pure: what was tried and the household's rows in, plain text out.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from kako.agents.present import FLAGS, day, money, months
from kako.engine.dates import add_months
from kako.engine.path import Rule
from kako.engine.tried import FARTHEST, NothingToTry, Trial, Tried
from kako.facts.model import EntityRow
from kako.upkeep.sentences import PHRASES

HEADS: Final = ("", "done", "interest", "comes up short", "at the latest")
FIRST: Final = {"avalanche": "the highest interest first", "snowball": "the smallest first"}
TITLES: Final = {
    "today": "Your plan today",
    "soonest": "The soonest",
    "between": "Steadier, and nearly as soon",
    "steadiest": "The steadiest",
}


@dataclass(frozen=True)
class Asked:
    """What the words need of the household: its open debts by name, and the fund's target."""

    entities: Mapping[uuid.UUID, EntityRow]
    debts: tuple[str, ...]
    target: int


def rule_title(rule: Rule, asked: Asked) -> str:
    """ "Keep ₱100,000.00 first, then everything on the debts"."""
    debts = "the debts" if len(asked.debts) != 1 else f"the {asked.debts[0]}"
    if not asked.debts:
        return "Fill the emergency fund, then the goals"
    if rule.on_debts == 0:
        return f"Fill the emergency fund, then {debts}"
    on = "everything" if rule.on_debts == 100 else f"{rule.on_debts}% of what is left"
    if rule.keep == 0:
        return f"{on[0].upper()}{on[1:]} on {debts} first"
    if rule.keep >= asked.target:
        return f"Fill the emergency fund, then {on} on {debts}"
    return f"Keep {money(rule.keep)} first, then {on} on {debts}"


def rule_words(rule: Rule, asked: Asked) -> str:
    """The whole plan, so that a person could follow it."""
    parts = []
    if 0 < rule.keep < asked.target:
        parts.append(
            f"Each month, first fill the emergency fund to {money(rule.keep)}, and again whenever "
            "some of it was used."
        )
    elif rule.keep >= asked.target > 0:
        parts.append(f"Each month, first fill the emergency fund to its {money(asked.target)}.")
    if asked.debts and rule.on_debts:
        what = "everything left" if rule.on_debts == 100 else f"{rule.on_debts}% of what is left"
        order = f", {FIRST[rule.order]}" if len(asked.debts) > 1 else ""
        which = "the debts" if len(asked.debts) > 1 else f"the {asked.debts[0]}"
        parts.append(f"{'Then put' if parts else 'Each month, put'} {what} on {which}{order},")
        parts.append(
            "and once nothing is owed, into the emergency fund and the goals."
            if rule.on_debts == 100
            else "and the rest into the emergency fund, then the goals."
        )
    else:
        parts.append("Each month, put what is left into the emergency fund, then the goals.")
        if asked.debts:
            parts.append("The debts get their minimum payments until those are full.")
    return " ".join(parts)


def was_tried(tried: Tried, asked: Asked) -> str:
    """What the counts are out of."""
    last = max((b.month for b in tried.bad), default=0)
    until = day(add_months(tried.snapshot.on, last)) if last else ""
    wrongs = []
    if tried.bill:
        wrongs.append(f"a bill of {money(tried.bill)} nobody planned")
    if tried.pay_id is not None and tried.without:
        name = asked.entities[tried.pay_id].name
        wrongs.append(f"{name} stopping for {months(tried.without)}")
    first = f"{len(tried.plain)} plans that fit in a sentence"
    if not wrongs:
        return f"{first}, each worked out month by month."
    if not tried.bad:
        return f"{first}. Everything is already done, so no bad month was tried."
    return (
        f"{first}, each worked out month by month: once as things stand, and once for each of "
        f"{len(tried.bad)} bad months, {' or '.join(wrongs)}, in any month up to {until}."
    )


def nothing(why: NothingToTry, entities: Sequence[EntityRow]) -> str:
    """Why no plan can be tried."""
    if why.missing is None:
        return "there is no debt to pay, no emergency fund to fill and no goal"
    names = {e.id: e.name for e in entities}
    about = names.get(why.missing.entity_id, "the household") if why.missing.entity_id else None
    phrase = PHRASES.get(why.missing.attribute, why.missing.attribute)
    return f"a fact is missing: {about or 'the household'} ({phrase})"


def done_on(tried: Tried, month: int | None) -> date | None:
    return None if month is None else add_months(tried.snapshot.on, month)


def covered_from(tried: Tried, trial: Trial, *, bill: bool) -> date | None:
    """The day from which every later month tried is covered: the bill (or the pay stopping) can
    come then and the savings hold. None: not by the last month tried."""
    kind = [b.month for b in tried.bad if (b.bill > 0) == bill]
    short = [b.month for b in trial.short if (b.bill > 0) == bill]
    if short and max(short) == max(kind, default=0):
        return None
    return add_months(tried.snapshot.on, max(short, default=0))


def trial_row(tried: Tried, trial: Trial, title: str) -> tuple[str, ...]:
    """One plan's figures, in the order of `HEADS`."""
    on, latest = done_on(tried, trial.month), done_on(tried, trial.latest)
    if on is None:
        why = FLAGS.get(trial.flag or "", f"not within {FARTHEST // 12} years")
        return (title, f"never ({why})", "-", "-", "-")
    bad = len(tried.bad)
    return (
        title,
        day(on),
        money(trial.interest),
        f"{len(trial.short)} of {bad}" if bad else "-",
        day(latest) if latest is not None and bad else "-",
    )


def against(trial: Trial, today: Trial) -> str:
    """What the plan would change against today's: when, for how much, and how often it is short."""
    if trial.month is None:
        return "It is never done."
    if today.month is None:
        return "Today's plan is never done, and this one is."
    if trial.marks == today.marks:
        return "It comes out the same."
    apart, more = trial.month - today.month, trial.interest - today.interest
    when = (
        "The same month"
        if apart == 0
        else f"{months(abs(apart))} {'later' if apart > 0 else 'sooner'}"
    )
    cost = (
        "the same interest"
        if more == 0
        else f"{money(abs(more))} {'more' if more > 0 else 'less'} interest"
    )
    fewer = len(today.short) - len(trial.short)
    short = (
        "short in as many bad months"
        if fewer == 0
        else f"short in {abs(fewer)} {'fewer' if fewer > 0 else 'more'} bad "
        f"month{'' if abs(fewer) == 1 else 's'}"
    )
    return f"{when}, {cost}, {short}."


def beaten_words(tried: Tried, trial: Trial, asked: Asked) -> str:
    """Whether any plain plan is better on every count."""
    better = tried.beaten_by(trial)
    counts = "no later, no more interest, short in no more bad months"
    if not better:
        return f"None of them beats it on every count ({counts})."
    many = "1 of them beats" if len(better) == 1 else f"{len(better)} of them beat"
    first = f" The soonest: {rule_title(better[0].rule, asked)}." if better[0].rule else ""
    return f"{many} it on every count ({counts}).{first}"


def picks(tried: Tried) -> list[tuple[str, Trial]]:
    """Today's plan and any other asked about, then the plain plans worth showing (T-5), each once:
    one that is both the soonest and the steadiest says both."""
    rows = [(TITLES.get(t.name or "", t.name or ""), t) for t in tried.own]
    if tried.soonest is not None and tried.soonest is tried.steadiest:
        return [*rows, ("The soonest, and the steadiest", tried.soonest)]
    plain = (("soonest", tried.soonest), ("between", tried.between), ("steadiest", tried.steadiest))
    return [*rows, *((TITLES[key], t) for key, t in plain if t is not None)]


def table(rows: Sequence[tuple[str, ...]]) -> list[str]:
    """`HEADS` and the rows, lined up: the plan to the left, its figures to the right."""
    every = [HEADS, *rows]
    widths = [max(len(r[i]) for r in every) for i in range(len(HEADS))]
    return [
        "  ".join(
            c.rjust(w) if i else c.ljust(w)
            for i, (c, w) in enumerate(zip(row, widths, strict=True))
        ).rstrip()
        for row in every
    ]


def asked_of(tried: Tried, entities: Sequence[EntityRow]) -> Asked:
    """The names and the target the words use."""
    names = tuple(e.name for e in entities if e.id in tried.owing)
    return Asked({e.id: e for e in entities}, names, tried.target)


__all__ = [
    "HEADS",
    "TITLES",
    "Asked",
    "against",
    "asked_of",
    "beaten_words",
    "covered_from",
    "done_on",
    "nothing",
    "picks",
    "rule_title",
    "rule_words",
    "table",
    "trial_row",
    "was_tried",
]
