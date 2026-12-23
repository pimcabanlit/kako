"""Every plan tried, in words (`engine/tried.py`; docs/data-model.md, "Every plan tried"): each plan
as one sentence, what was tried, and what a plan would change against today's. `kako every-plan`
prints them, and `screen` lays them out for the date screen.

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


@dataclass(frozen=True)
class Strip:
    """One way a month can go wrong, tried in every month: whether the savings run out in each."""

    title: str  # "A bill of ₱115,500.00"
    short: tuple[bool, ...]


@dataclass(frozen=True)
class PlanView:
    """Today's plan, or a plain one worth showing (T-5)."""

    title: str  # "Your plan today", "The steadiest"
    plan: str | None  # in a line; None: the household's own
    how: str | None  # in full
    on: date | None
    why_not: str | None
    interest: str
    short: int
    latest: date | None
    beside: str | None  # what it would change against today's plan
    strips: tuple[Strip, ...]


@dataclass(frozen=True)
class Spot:
    """The plain plans that come out the same: one place on the chart."""

    plans: int
    plan: str  # the one with the least to remember
    on: date
    interest: int  # centavos, for the chart
    interest_text: str
    short: int
    today: bool = False  # today's plan, which is not one of them
    picked: str | None = None  # "The soonest", when it is one of the plans shown


@dataclass(frozen=True)
class TriedView:
    as_of: date
    plans: int
    bad: int
    bill: str
    pay: str | None  # the pay that stops; None: there is none
    without: int
    words: str  # what was tried
    days: str  # when they are done, all of them together
    beaten: str  # whether any beats today's plan
    beaten_by: int
    months: tuple[date, ...]  # the day each month tried starts
    shown: tuple[PlanView, ...]
    spots: tuple[Spot, ...]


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
    bads = []
    if tried.bill:
        bads.append(f"a bill of {money(tried.bill)} nobody planned")
    if tried.pay_id is not None and tried.without:
        name = asked.entities[tried.pay_id].name
        bads.append(f"{name} stopping for {months(tried.without)}")
    first = f"{len(tried.plain)} plans that fit in a sentence"
    if not bads:
        return f"{first}, each worked out month by month."
    if not tried.bad:
        return f"{first}. Everything is already done, so no bad month was tried."
    return (
        f"{first}, each worked out month by month: once as things stand, and once for each of "
        f"{len(tried.bad)} bad months, {' or '.join(bads)}, in any month up to {until}."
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


def _never(trial: Trial) -> str:
    return FLAGS.get(trial.flag or "", f"not within {FARTHEST // 12} years")


def trial_row(tried: Tried, trial: Trial, title: str) -> tuple[str, ...]:
    """One plan's figures, in the order of `HEADS`."""
    on, latest = done_on(tried, trial.month), done_on(tried, trial.latest)
    if on is None:
        return (title, f"never ({_never(trial)})", "-", "-", "-")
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


def wrongs(tried: Tried, asked: Asked) -> list[tuple[str, bool]]:
    """The ways a month went wrong in what was tried: each in words, and whether it is the bill."""
    ways = [(f"A bill of {money(tried.bill)}", True)] if tried.bill else []
    if tried.pay_id is not None and tried.without:
        name = asked.entities[tried.pay_id].name
        ways.append((f"{name} stops for {months(tried.without)}", False))
    return ways


def strips(tried: Tried, trial: Trial, asked: Asked) -> tuple[Strip, ...]:
    short = set(trial.short)
    return tuple(
        Strip(title, tuple(b in short for b in tried.bad if (b.bill > 0) == bill))
        for title, bill in wrongs(tried, asked)
    )


def days_words(tried: Tried) -> str:
    """When the plain plans are done, all of them together."""
    done = sorted(t.month for t in tried.plain if t.month is not None)
    never = len(tried.plain) - len(done)
    if not done:
        return "None of them is ever done."
    first, last = (day(add_months(tried.snapshot.on, m)) for m in (done[0], done[-1]))
    every = (
        f"{len(done)} of them {'is' if len(done) == 1 else 'are'}" if never else "All of them are"
    )
    when = f"on {first}" if first == last else f"between {first} and {last}"
    rest = f" The other {never} never {'is' if never == 1 else 'are'}." if never else ""
    return f"{every} done {when}.{rest}"


def _view(tried: Tried, title: str, trial: Trial, asked: Asked) -> PlanView:
    on = done_on(tried, trial.month)
    own = trial.rule is None
    return PlanView(
        title=title,
        plan=None if trial.rule is None else rule_title(trial.rule, asked),
        how=None if trial.rule is None else rule_words(trial.rule, asked),
        on=on,
        why_not=None if on is not None else _never(trial),
        interest=money(trial.interest),
        short=len(trial.short),
        latest=done_on(tried, trial.latest),
        beside=None if own else against(trial, tried.own[0]),
        strips=strips(tried, trial, asked),
    )


def _spots(tried: Tried, asked: Asked) -> tuple[Spot, ...]:
    """Every plan that is ever done, as a place on the chart; today's is drawn last, on top."""
    called = {t.marks: title for title, t in picks(tried) if t.rule is not None}
    found = []
    for group in tried.outcomes():
        t, on = group[0], done_on(tried, group[0].month)
        if on is None or t.rule is None:
            continue
        found.append(
            Spot(
                plans=len(group),
                plan=rule_title(t.rule, asked),
                on=on,
                interest=t.interest,
                interest_text=money(t.interest),
                short=len(t.short),
                picked=called.get(t.marks),
            )
        )
    today = tried.own[0]
    on = done_on(tried, today.month)
    if on is not None:
        found.append(
            Spot(
                plans=1,
                plan=TITLES["today"],
                on=on,
                interest=today.interest,
                interest_text=money(today.interest),
                short=len(today.short),
                today=True,
            )
        )
    return tuple(found)


def screen(tried: Tried, entities: Sequence[EntityRow]) -> TriedView:
    """What the date screen shows of every plan tried."""
    asked, today = asked_of(tried, entities), tried.own[0]
    last = max((b.month for b in tried.bad), default=0)
    return TriedView(
        as_of=tried.snapshot.on,
        plans=len(tried.plain),
        bad=len(tried.bad),
        bill=money(tried.bill),
        pay=None if tried.pay_id is None else asked.entities[tried.pay_id].name,
        without=tried.without,
        words=was_tried(tried, asked),
        days=days_words(tried),
        beaten=beaten_words(tried, today, asked),
        beaten_by=len(tried.beaten_by(today)),
        months=tuple(add_months(tried.snapshot.on, m) for m in range(last)),
        shown=tuple(_view(tried, title, t, asked) for title, t in picks(tried)),
        spots=_spots(tried, asked),
    )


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
    "PlanView",
    "Spot",
    "Strip",
    "TriedView",
    "against",
    "asked_of",
    "beaten_words",
    "covered_from",
    "days_words",
    "done_on",
    "nothing",
    "picks",
    "rule_title",
    "rule_words",
    "screen",
    "table",
    "trial_row",
    "was_tried",
]
