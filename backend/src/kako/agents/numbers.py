"""The number check (rule V-10, docs/architecture.md step 7): every number in a text the agents
write must be one the engine produced, a fact Kako holds, or one the household said.

Code reads each number out of the text: peso amounts (₱9,050.00, 9,050 pesos), months
("9 months", "3-month target"), years ("2 years": 24 months, or 2), percentages (5.1%), dates
(Feb 15, 2028; March 3rd, 2028; 15 Feb 2028; 2028-02-15; 15/02/2028; Feb 15; Feb 2028), years and
any other number written in digits, and a spelled-out number with a unit ("nine months",
"twenty-four percent"). Each must match, at the precision it is written, one of:

- a figure of the turn's run, or of one of the turn's what-ifs (the asks together included);
- a fact in the turn's snapshot (money, a rate as a percentage, a whole number, a date);
- an allocation in one of the turn's what-ifs (a hypothetical fact, `scenario_override`);
- a number in the household's own message, or in its earlier messages of the session (an amount
  only from ₱100, as the tools take them, 20k counted), or the household's date;
- a value a what-if changed or gave a new item (`agents.scenarios`), the household's or assumed;
- a figure of a run on another date (`get_figures_on`), a value Kako held over time that
  `get_history` read, and a calculation's result, inputs and the numbers in its formula
  (`calculate`);
- a bill compared this turn (`agents.bills`): its amount, what each way to pay it asks for and
  costs, the day each brings the goal that waits, and how far apart code found them;
- every plan tried this turn (`agents.every_plan`): what was tried, the figures of each plan the
  agent was given, and how far each stands from today's;
- a number in a lesson the answer cites (`lesson:`), or in a document it cites (`doc:`): a
  statement or a reference document, read with `read_document` or found by Meko (the brief's `K1`,
  a search's). Only when cited, so the answer says where it comes from.

A negative figure matches its amount ("₱5,050.00 more than the surplus" for -₱5,050.00).
Written at a lower precision a value is rounded half up to it ("2.1 months", "₱12,460").
Never a match: a number run into letters (`W1`), a number with a multiplier (`150k`, `₱2M`,
"12 thousand"), or one written with more than 6 decimals. Agents write numbers as the tools show
them. A specialist's summary, which the orchestrator reads, may name the turn's own refs exactly
(`debt1-W1`, `figure:debt1-W1:<ref>`, `fact:<ref>`, and the brief's `D1`, `P1`, `M1`, `K1`, `L1`);
the reply, the options and the reason may not.
Other spelled-out numbers ("two options") aren't checked.

The texts: the reply, each option's label and summary, the resolution's reason and each
specialist's summary. A text that fails is sent back once with the numbers named
(`regenerated`); if it fails again it is shown with those numbers flagged (`fail`), never silently.
Every check is a `number_check` row.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from kako.agents.answers import Citation
from kako.agents.bills import beside
from kako.agents.checks import Number, Subject, TextCheck
from kako.agents.every_plan import EveryPlan
from kako.agents.tools import MESSAGE_CHARS, TurnState, said_amounts
from kako.engine.dates import add_months
from kako.engine.figures import Figure
from kako.facts.attributes import attribute
from kako.facts.model import FactRow, FactValue
from kako.facts.proposals import parse_fact, parse_life_event
from kako.facts.reading import MAX_DIGITS, MAX_PLACES, Kind, Token, scan

SHOWN_UNMATCHED: Final = 12  # the most unmatched numbers named back to the model


# --- What a number may be ------------------------------------------------------------------------


@dataclass
class Pool:
    """Every value a number may match, by kind, with what it is (the first source wins)."""

    money: dict[Decimal, str] = field(default_factory=dict)  # pesos, not negative
    months: dict[Decimal, str] = field(default_factory=dict)
    percent: dict[Decimal, str] = field(default_factory=dict)
    counts: dict[Decimal, str] = field(default_factory=dict)
    dates: dict[date, str] = field(default_factory=dict)
    # Days the household wrote with no year ("from Feb 1"): they match only a day with no year.
    days: dict[tuple[int, int], str] = field(default_factory=dict)
    refs: set[str] = field(default_factory=set)  # the turn's refs, for a specialist's summary

    def add_figure(self, figure: Figure, ref: str) -> None:
        self.refs.add(ref)
        value = figure.value
        if value is None:
            return
        if isinstance(value, date):
            self.dates.setdefault(value, ref)
        elif figure.unit == "centavos":
            self.money.setdefault(abs(Decimal(value)) / 100, ref)
        elif figure.unit == "months":
            self.months.setdefault(Decimal(value), ref)
        elif figure.unit == "ratio":
            if figure.key.endswith("_months"):
                self.months.setdefault(Decimal(value), ref)
            else:
                self.percent.setdefault(abs(Decimal(value)) * 100, ref)
        else:
            self.counts.setdefault(Decimal(value), ref)

    def add_number(self, kind: Kind, value: Decimal | date, ref: str) -> None:
        if isinstance(value, date):
            self.dates.setdefault(value, ref)
            return
        target = {
            "money": self.money,
            "months": self.months,
            "percent": self.percent,
        }.get(kind, self.counts)
        target.setdefault(abs(value), ref)


def _add_fact(pool: Pool, fact: FactRow, name: str) -> None:
    pool.refs.add(name)
    if fact.value_money is not None:
        pool.money.setdefault(Decimal(fact.value_money) / 100, name)
    if fact.value_rate is not None:
        pool.percent.setdefault(fact.value_rate * 100, name)
    if fact.value_int is not None:
        pool.counts.setdefault(Decimal(fact.value_int), name)
        pool.months.setdefault(Decimal(fact.value_int), name)
    if fact.value_date is not None:
        pool.dates.setdefault(fact.value_date, name)
    pool.dates.setdefault(fact.valid_from, name)  # "from Dec 1, 2026": when it took effect


def _held(state: TurnState) -> list[tuple[str, str | None, FactValue | None, date]]:
    """The changes this turn proposed (pending), each named by its change: a life event's day, and
    each fact's attribute, value and the day it takes effect."""
    found: list[tuple[str, str | None, FactValue | None, date]] = []
    for change in state.proposed:
        name = f"proposed:{change.ref}"
        for held in change.proposals:
            if held.kind == "life_event":
                found.append((name, None, None, parse_life_event(held.payload).occurs_on))
            else:
                fact = parse_fact(held.kind, held.payload)
                found.append((name, fact.attribute, fact.value, fact.valid_from))
    return found


def _add_held(pool: Pool, name: str, key: str | None, value: FactValue | None, on: date) -> None:
    pool.refs.add(name)
    pool.dates.setdefault(on, name)
    kind = attribute(key).value_type if key is not None else None
    if kind == "money" and isinstance(value, int):
        pool.money.setdefault(Decimal(value) / 100, name)
    elif kind == "rate" and isinstance(value, Decimal):
        pool.percent.setdefault(value * 100, name)
    elif kind == "int" and isinstance(value, int):
        pool.counts.setdefault(Decimal(value), name)
    elif kind == "date" and isinstance(value, date):
        pool.dates.setdefault(value, name)


def _add_said(pool: Pool, message: str) -> None:
    """The numbers in the household's own words, as `said`."""
    said = said_amounts(message)
    for centavos in said:  # 20k and 1.5M too, which the reader reads as scaled
        pool.money.setdefault(Decimal(centavos) / 100, "said")
    for token in scan(message):
        for day in token.dates:
            pool.dates.setdefault(day, "said")
        if token.day_of is not None:
            pool.days.setdefault(token.day_of, "said")
        if token.kind == "month" and token.year_month is not None:
            pool.dates.setdefault(date(*token.year_month, 1), "said")
        if token.value is None or token.places > MAX_PLACES:
            continue
        if token.kind == "number":
            # A bare number is a count ("2 kids"), and an amount only from ₱100, as the tools
            # take amounts from the household's words ("4000 extra").
            pool.counts.setdefault(token.value, "said")
            if int(token.value * 100) in said:
                pool.money.setdefault(token.value, "said")
        elif token.pools == ("years",):
            pool.months.setdefault(token.value * 12, "said")
        else:
            target = {"money": pool.money, "months": pool.months, "percent": pool.percent}
            target[token.kind].setdefault(token.value, "said")


def _add_value(pool: Pool, key: str, value: FactValue, name: str) -> None:
    """A what-if's value of `key`, as a fact's would be."""
    pool.refs.add(name)
    kind = attribute(key).value_type
    if kind == "money" and isinstance(value, int):
        pool.money.setdefault(Decimal(value) / 100, name)
    elif kind == "rate" and isinstance(value, Decimal):
        pool.percent.setdefault(value * 100, name)
    elif kind == "int" and isinstance(value, int):
        pool.counts.setdefault(Decimal(value), name)
        pool.months.setdefault(Decimal(value), name)
    elif isinstance(value, date):
        pool.dates.setdefault(value, name)


def _add_quoted(pool: Pool, text: str, name: str) -> None:
    """Every number in a cited document, under its ref: amounts of any size, percentages,
    months, counts and dates."""
    for token in scan(text):
        for day in token.dates:
            pool.dates.setdefault(day, name)
        if token.kind == "month" and token.year_month is not None:
            pool.dates.setdefault(date(*token.year_month, 1), name)
        if token.value is None or token.places > MAX_PLACES:
            continue
        if token.kind == "number":
            pool.counts.setdefault(token.value, name)
            pool.money.setdefault(token.value, name)
        elif token.pools == ("years",):
            pool.months.setdefault(token.value * 12, name)
            pool.counts.setdefault(token.value, name)
        else:
            target = {"money": pool.money, "months": pool.months, "percent": pool.percent}
            target[token.kind].setdefault(token.value, name)


def _add_calculation(pool: Pool, state: TurnState, ref: str) -> None:
    calc = state.calculations[ref]
    name = f"calc:{ref}"
    pool.refs |= {ref, name}
    result = calc.result
    if calc.unit == "pesos":
        pool.money.setdefault(abs(result), name)
    elif calc.unit == "percent":
        pool.percent.setdefault(abs(result) * 100, name)
    elif calc.unit == "months":
        pool.months.setdefault(result, name)
    else:
        pool.counts.setdefault(result, name)
        pool.money.setdefault(abs(result), name)
    for i in calc.inputs:  # "₱9,050.00 a month for 12 months is …"
        if i.shown.endswith("%"):
            pool.percent.setdefault(abs(i.value) * 100, name)
        else:
            pool.money.setdefault(abs(i.value), name)
            pool.counts.setdefault(i.value, name)
            pool.months.setdefault(i.value, name)
    for constant in calc.constants:
        pool.counts.setdefault(constant, name)
        pool.months.setdefault(constant, name)
        pool.percent.setdefault(constant, name)


def _add_bill(pool: Pool, state: TurnState, ref: str) -> None:
    """A bill compared this turn: its amount, what each way asks for and costs, the day it brings
    the goal, and how far apart they are, each worked out by the engine or by code from it."""
    compared = state.bills[ref]
    bill = f"bill:{ref}"
    pool.refs |= {ref, bill}
    pool.money.setdefault(Decimal(compared.bill.amount) / 100, bill)
    pool.dates.setdefault(compared.screen.on, bill)
    if compared.screen.without is not None and compared.screen.without.on is not None:
        pool.dates.setdefault(compared.screen.without.on, bill)
    if compared.screen.target is not None:
        pool.dates.setdefault(compared.screen.target, bill)
    for n, (way, line) in enumerate(zip(compared.ways, compared.screen.ways, strict=True)):
        name = f"way:{compared.ref_of(n)}"
        pool.refs |= {compared.ref_of(n), name}
        for centavos in (way.now, way.payment, way.cost):
            pool.money.setdefault(Decimal(centavos) / 100, name)
        for share in (way.terms.down, way.terms.monthly, way.terms.kept):
            pool.percent.setdefault(share * 100, name)
        pool.months.setdefault(Decimal(way.terms.months), name)
        pool.counts.setdefault(Decimal(way.terms.months), name)
        if line.when.on is not None:
            pool.dates.setdefault(line.when.on, name)
        if line.later is not None:
            pool.months.setdefault(Decimal(abs(line.later)), name)
        if line.lesson is not None:  # "held 1 of 1 time, last tried on Jan 12, 2027"
            _add_quoted(pool, line.lesson.went, name)
    for b in beside(compared):
        pool.money.setdefault(Decimal(b.more) / 100, f"way:{b.ref} beside way:{b.than}")
        pool.months.setdefault(Decimal(b.later), f"way:{b.ref} beside way:{b.than}")


def _add_every_plan(pool: Pool, plan: EveryPlan) -> None:
    """Every plan tried this turn: how many, through which bad months, each plan the agent was
    given with its figures, and how far it stands from today's plan."""
    tried, name = plan.tried, f"tried:{plan.ref}"
    today, start = tried.own[0], tried.snapshot.on
    pool.refs.add(plan.ref)
    for centavos in (tried.bill, tried.target, plan.more):
        if centavos:  # "₱0" says nothing was found, and would let a wrong "₱0.00 more" through
            pool.money.setdefault(Decimal(centavos) / 100, name)
    for count in (len(tried.plain), len(tried.bad), len(tried.beaten_by(today))):
        pool.counts.setdefault(Decimal(count), name)
    pool.months.setdefault(Decimal(tried.without), name)
    done = sorted(t.month for t in tried.plain if t.month is not None)
    for month in (*done[:1], *done[-1:], *(b.month for b in tried.bad[-1:])):
        pool.dates.setdefault(add_months(start, month), name)
    if plan.target is not None:
        pool.dates.setdefault(plan.target, name)
    for n, row in enumerate(plan.rows):
        ref, trial = f"tried:{plan.ref_of(n)}", row.trial
        pool.refs |= {plan.ref_of(n), ref}
        pool.money.setdefault(Decimal(trial.interest) / 100, ref)
        pool.counts.setdefault(Decimal(len(trial.short)), ref)
        for on in (row.view.on, row.view.latest):
            if on is not None:
                pool.dates.setdefault(on, ref)
        if trial.rule is not None:
            pool.money.setdefault(Decimal(trial.rule.keep) / 100, ref)
            pool.percent.setdefault(Decimal(trial.rule.on_debts), ref)
        else:
            pool.counts.setdefault(Decimal(len(tried.beaten_by(trial))), ref)
        if n == 0 or trial.month is None or today.month is None:
            continue  # today's plan beside itself is ₱0 and 0 months apart, which says nothing
        beside = f"{ref} beside today's plan"
        pool.months.setdefault(Decimal(abs(trial.month - today.month)), beside)
        pool.money.setdefault(Decimal(abs(trial.interest - today.interest)) / 100, beside)
        pool.counts.setdefault(Decimal(abs(len(trial.short) - len(today.short))), beside)


def pool_of(state: TurnState, cited: Sequence[Citation] = ()) -> Pool:
    """Everything a number in this turn may match: the turn's run first, then each what-if in the
    order it ran, the snapshot's facts, the what-ifs' allocations, the household's own words."""
    pool = Pool()
    refs = state.refs
    for figure in state.run.figures:
        pool.add_figure(figure, f"figure:{refs.figure(figure)}")
    for ref, what_if in state.what_ifs.items():
        for figure in what_if.run.figures:
            pool.add_figure(figure, f"figure:{ref}:{refs.figure(figure)}")
    for fact in state.snapshot.facts:
        _add_fact(pool, fact, f"fact:{refs.fact(fact)}")
    replan = state.inputs.replan
    if replan is not None:  # what changed: the figures and facts the household last decided on
        for figure in replan.before.figures:
            pool.add_figure(figure, f"before:figure:{refs.figure(figure)}")
        for change in (*replan.diff.fact_changes, *(f for r in replan.revisit for f in r.facts)):
            for row in (change.old, change.new):
                if row is not None:
                    _add_fact(pool, row, f"before:fact:{refs.fact(row)}")
    for ref, what_if in state.what_ifs.items():
        for a in what_if.allocations:
            pool.money.setdefault(Decimal(a.centavos) / 100, f"allocation:{ref}:{a.entity_ref}")
    for name, key, value, on in _held(state):  # what this turn proposed, from their words
        _add_held(pool, name, key, value, on)
    # The household's words: this turn's message, then its earlier messages in the session,
    # which a reply may quote back ("you asked about ₱200,000 a month").
    for words in (state.message, *(t.message for t in state.inputs.earlier)):
        _add_said(pool, words[:MESSAGE_CHARS])
    pool.dates.setdefault(state.snapshot.on, "date:today")
    pool.refs |= set(state.what_ifs)
    # What a what-if changed: each value it used, the household's or assumed, and a new item's.
    for ref, what_if in state.what_ifs.items():
        for used in (*what_if.changes, *(v for n in what_if.new for v in n.values)):
            _add_value(pool, used.attribute, used.after, f"what-if:{ref}")
    for ref, dated in state.dated_runs.items():  # figures on another date
        pool.refs.add(ref)
        pool.dates.setdefault(dated.on, f"date:{ref}")
        for figure in dated.run.figures:
            pool.add_figure(figure, f"figure:{ref}:{refs.figure(figure)}")
    for ref, fact in state.history_facts.items():  # values Kako held over time
        _add_fact(pool, fact, f"history:{ref}")
        if fact.valid_to is not None:
            pool.dates.setdefault(fact.valid_to, f"history:{ref}")
    for ref in state.calculations:
        _add_calculation(pool, state, ref)
    for ref in state.bills:
        _add_bill(pool, state, ref)
    for plan in state.tries.values():
        _add_every_plan(pool, plan)
    for citation in cited:  # a document or a lesson the answer cites: its numbers, under its ref
        if citation.kind in ("knowledge", "lesson"):
            _add_quoted(pool, citation.shown, citation.ref)
    # The brief's own refs (D1, P1, M1, K1), which a specialist's summary may name too.
    brief = state.brief
    named: tuple[tuple[str, Iterable[str]], ...] = (
        ("decision", brief.decisions),
        ("proposal", brief.proposals),
        ("memory", brief.memories),
        ("doc", brief.knowledge),
        ("lesson", brief.lessons),
    )
    for prefix, short_refs in named:
        pool.refs |= {r for ref in short_refs for r in (ref, f"{prefix}:{ref}")}
    return pool


# --- Matching ----------------------------------------------------------------------------------


def _round(value: Decimal, places: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _find(candidates: dict[Decimal, str], value: Decimal, places: int) -> str | None:
    exact = candidates.get(value)
    if exact is not None:
        return exact
    return next((ref for c, ref in candidates.items() if _round(c, places) == value), None)


def _match(token: Token, pool: Pool) -> str | None:
    if token.kind in ("code", "scaled"):
        return None
    if token.dates:
        return next((pool.dates[d] for d in token.dates if d in pool.dates), None)
    if token.day_of is not None:
        month, day = token.day_of
        known = next((r for d, r in pool.dates.items() if (d.month, d.day) == (month, day)), None)
        return known or pool.days.get(token.day_of)
    if token.kind in ("date",):
        return None  # a date that is no real day
    if token.year_month is not None and token.kind == "month":
        year, month = token.year_month
        return next((r for d, r in pool.dates.items() if (d.year, d.month) == (year, month)), None)
    value, places = token.value, token.places
    if value is None or places > MAX_PLACES or len(value.as_tuple().digits) > MAX_DIGITS:
        return None
    for name in token.pools:
        if name == "years":
            found = _find(pool.months, value * 12, places) or _find(pool.counts, value, places)
        else:
            found = _find(getattr(pool, name), value, places)
        if found is not None:
            return found
    if token.year_month is not None:  # a bare year
        return next((r for d, r in pool.dates.items() if d.year == token.year_month[0]), None)
    return None


def check_text(
    subject: Subject,
    label: str,
    text: str,
    pool: Pool,
    names: Iterable[str] = (),
    *,
    refs_allowed: bool = False,
) -> TextCheck:
    """Every number in `text`, each with what it matched. With `refs_allowed` (a specialist's
    summary, which only the orchestrator reads) a ref of this turn is a ref, not a number."""
    numbers = []
    for token in scan(text, names):
        match = _match(token, pool)
        if refs_allowed and token.text in pool.refs:  # "P1" would read as one peso otherwise
            match = "ref"
        numbers.append(Number(token.text, token.kind, match))
    return TextCheck(subject, label, text, tuple(numbers))


def names_of(state: TurnState) -> tuple[str, ...]:
    """The household's own names (people and things), left out of the check."""
    return (*(name for name, _ in state.inputs.people), *(e.name for e in state.entities))


def check_texts(
    state: TurnState,
    texts: Sequence[tuple[Subject, str, str]],
    *,
    refs_allowed: bool = False,
    cited: Sequence[Citation] = (),
) -> tuple[TextCheck, ...]:
    pool = pool_of(state, cited)
    names = names_of(state)
    return tuple(
        check_text(s, label, text, pool, names, refs_allowed=refs_allowed)
        for s, label, text in texts
    )


def mismatch(checks: Sequence[TextCheck]) -> str:
    """What the model is told when a text fails: each number that matched nothing, and where."""

    def listed(refs: bool) -> str:
        named = list(
            dict.fromkeys(
                f"{n.text!r} in {c.label}"
                for c in checks
                for n in c.unmatched
                if (n.kind == "code") == refs
            )
        )
        more = len(named) - SHOWN_UNMATCHED
        return "; ".join(named[:SHOWN_UNMATCHED]) + (f"; and {more} more" if more > 0 else "")

    parts = []
    numbers = listed(refs=False)
    if numbers:
        parts.append(
            f"the number check found numbers that match no figure, fact or what-if of this turn: "
            f"{numbers}. Write only figures exactly as a tool or the brief shows them (such as "
            "₱9,050.00 or 9 months), or leave the number out; never work one out. A sum you need "
            "is a calculation (calculate, then cite calc:C1); a number from a document passes "
            "once you cite that document in sources"
        )
    refs = listed(refs=True)
    if refs:
        parts.append(
            f"the text has refs or codes in it: {refs}. The reader sees plain words: take each "
            "one out and say what it shows, keeping the figures themselves as the tools show them"
        )
    return ". Also, ".join(parts)
