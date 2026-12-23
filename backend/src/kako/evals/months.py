"""The real-months test: made-up families, no model (docs/data-model.md, "Real months against the
plan"; docs/build-plan.md, Phase 5c, task 4).

Each family saves what a month leaves toward one amount. It told Kako what it spends a month. Half
of the families really spend 3 to 15% more than they said; in the other half the number was right
and there is nothing to learn. Every month swings by a few percent of its own. After six real
months, the engine says when the amount is saved, and the family's own later months say when it
was. Four ways to choose the number for spending are held to that:

- **told**: the number the family gave;
- **learned**: Kako's rule, the average only where it predicts unseen months better (R-3, R-4);
- **average**: always the average of the months;
- **last month**: always the latest month.

The rows, the rule and the dates are the engine's own (`engine/months.py`, `engine/path.py`); only
the families are made up, from a seed, so a run always gives the same table. A date more than ten
years away counts as ten years.
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path
from statistics import fmean
from typing import Any, Final

from kako.engine.dates import add_months
from kako.engine.inputs import Override
from kako.engine.months import Line, halves, lines
from kako.engine.path import walk
from kako.facts.attributes import attribute
from kako.facts.model import EntityRow, FactRow, FactValue
from kako.facts.snapshot import Snapshot, take_snapshot
from kako.facts.values import value_columns

RESULTS: Final = (
    Path(__file__).resolve().parents[4] / "data" / "test-set" / "results" / "months.json"
)
START: Final = date(2026, 1, 1)
SEEN: Final = 6  # real months before the question is asked
FAMILIES: Final = 300  # of each half
SEED: Final = 20261223
SPENDS_MORE: Final = (0.03, 0.15)  # how much more than they said half of the families spend
LONGEST: Final = 120  # months: a date further away counts as this one
WAYS: Final = ("told", "learned", "average", "last month")
NAMESPACE: Final = uuid.UUID("6f0f2c0a-5a0e-4c53-9d0c-0b8d0a2f7c11")


@dataclass(frozen=True)
class Family:
    pay: int
    told: int
    months: tuple[int, ...]  # what it really spends, month by month, to the end of the story
    target: int


@dataclass(frozen=True)
class Outcome:
    learned: bool  # whether the rule changed the number
    truth: int  # months after the question until the amount was really saved
    said: dict[str, int]  # the engine's answer, by way
    inside: bool  # the truth is between the better and the worse half's dates


@dataclass(frozen=True)
class Report:
    drifted: tuple[Outcome, ...]  # families that spend more than they said
    steady: tuple[Outcome, ...]  # families whose number was right

    def as_json(self) -> dict[str, Any]:
        def side(found: Sequence[Outcome]) -> dict[str, Any]:
            return {
                "families": len(found),
                "months_off": {w: round(off(found, w), 1) for w in WAYS},
                "number_changed": sum(o.learned for o in found),
                "inside_the_range": sum(o.inside for o in found),
            }

        return {
            "seed": SEED,
            "real_months": SEEN,
            "spends_more_than_told": side(self.drifted),
            "told_right": side(self.steady),
        }


def off(found: Sequence[Outcome], way: str) -> float:
    """How far the engine's date was from the real one, in months, on average."""
    return fmean(abs(o.said[way] - o.truth) for o in found)


def family(rng: random.Random, *, drifts: bool) -> Family:
    pay = round(rng.uniform(60_000, 160_000)) * 100
    told = round(pay * rng.uniform(0.55, 0.8))
    really = told * (1 + (rng.uniform(*SPENDS_MORE) if drifts else 0.0))
    swing = rng.uniform(0.04, 0.12)
    months = tuple(max(0, round(really * (1 + rng.gauss(0, swing)))) for _ in range(SEEN + LONGEST))
    return Family(pay, told, months, round((pay - told) * rng.uniform(18, 48)))


def ask(f: Family, n: int) -> Outcome:
    """The question after `SEEN` real months, asked of the engine, and what really happened."""
    on = add_months(START, SEEN)
    saved = sum(f.pay - spent for spent in f.months[:SEEN])
    snapshot, entities = _household(f, n, on, max(saved, 0))
    [line] = lines(snapshot, entities, UTC)
    learned = line.why_not is None
    mean, last = line.average or 0, line.months[-1].actual
    split = halves(on, [line])
    if split is None:
        raise AssertionError("six months always split in halves")
    better = _months(snapshot, entities, split.better)
    worse = _months(snapshot, entities, split.worse)
    truth = _really(f, saved)
    said = {
        "told": _months(snapshot, entities),
        "learned": _months(snapshot, entities, _as_if(line, mean, on) if learned else ()),
        "average": _months(snapshot, entities, _as_if(line, mean, on)),
        "last month": _months(snapshot, entities, _as_if(line, last, on)),
    }
    return Outcome(learned, truth, said, better <= truth <= worse)


def run(families: int = FAMILIES, seed: int = SEED) -> Report:
    rng = random.Random(seed)  # noqa: S311 - seeded so the table repeats
    drifted = [ask(family(rng, drifts=True), i) for i in range(families)]
    steady = [ask(family(rng, drifts=False), families + i) for i in range(families)]
    return Report(tuple(drifted), tuple(steady))


def render(report: Report) -> str:
    out = [
        f"After {SEEN} real months, how far off is the date the engine gives (months, average)?",
        "",
    ]
    out.append(f"{'':<34}" + "".join(f"{w:>12}" for w in WAYS))
    for title, found in (
        ("Spends 3 to 15% more than it told", report.drifted),
        ("Told it right", report.steady),
    ):
        out.append(f"{title:<34}" + "".join(f"{off(found, w):>12.1f}" for w in WAYS))
    out.append("")
    for title, found in (("spend more", report.drifted), ("told it right", report.steady)):
        n = len(found)
        out.append(
            f"Of {n} families that {title}: the rule changed the number for "
            f"{sum(o.learned for o in found)}, and the real date was between the better and the "
            f"worse half's dates for {sum(o.inside for o in found)}."
        )
    return "\n".join(out)


def _really(f: Family, saved: int) -> int:
    held, n = saved, SEEN
    while held < f.target and n < SEEN + LONGEST:
        held += f.pay - f.months[n]
        n += 1
    return n - SEEN


def _months(
    snapshot: Snapshot, entities: Sequence[EntityRow], overrides: Sequence[Override] = ()
) -> int:
    path = walk(snapshot, entities, overrides, months=LONGEST)
    return LONGEST if path.ready is None else path.ready


def _as_if(line: Line, amount: int, on: date) -> tuple[Override, ...]:
    return (Override(NAMESPACE, line.entity_id, "expense.monthly_amount", amount, on),)


def _household(f: Family, n: int, on: date, saved: int) -> tuple[Snapshot, tuple[EntityRow, ...]]:
    household = uuid.uuid5(NAMESPACE, f"family {n}")

    def entity(kind: str, name: str) -> EntityRow:
        return EntityRow(uuid.uuid5(household, name), household, kind, name, None, None)

    pay, spending, goal = (
        entity("income", "Pay"), entity("expense", "Spending"), entity("goal", "The amount"),
    )  # fmt: skip

    def fact(
        of: EntityRow | None, key: str, value: FactValue, first: date, until: date | None = None
    ) -> FactRow:
        columns: dict[str, Any] = dict(value_columns(attribute(key), value))
        return FactRow(
            id=uuid.uuid5(household, f"{of.name if of else ''}/{key}/{first}"),
            household_id=household,
            entity_id=of.id if of else None,
            attribute=key,
            **columns,
            valid_from=first,
            valid_to=until,
            replaces=None,
            replaced_by=None,
            status="active",
            recorded_at=datetime.combine(until or first, time.min, UTC),
            retracted_at=None,
            retraction_reason=None,
            source_kind="statement" if until else "seed",
            source_ref="made up",
            proposal_id=None,
            life_event_id=None,
        )

    rows = [
        fact(pay, "income.monthly_net", f.pay, START),
        fact(pay, "income.after_goal", f.pay * 10, START),
        fact(spending, "expense.monthly_amount", f.told, START),
        fact(spending, "expense.essential", "yes", START),
        fact(goal, "goal.waits_for", "debts", START),
        fact(goal, "goal.target_amount", f.target, START),
        fact(goal, "goal.saved_amount", saved, on),
        fact(None, "plan.leftover", "next", START),
    ]
    for i, spent in enumerate(f.months[:SEEN]):
        first = add_months(START, i)
        rows.append(fact(spending, "expense.actual", spent, first, add_months(first, 1)))
    return take_snapshot(household, rows, on), (pay, spending, goal)
