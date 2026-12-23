"""Every plan tried, for the agents (docs/architecture.md, "Every plan in a session").

A family asks "is our plan the best we can do?" or "what if something goes wrong before Mara is
home?". A model asked that would guess a plan or two and sound sure of them. `try_every_plan` hands
the question to code instead (`engine/tried.py`, T-1 to T-6): every plan that fits in a sentence is
walked month by month, as things stand and through every bad month tried, and the agent is given
today's plan, the few plans worth showing, and how each compares. So the model explains the choice
and never makes one up:

- a plan it may speak of is a row with a ref (`tried:E1-3`), its figures the engine's;
- a split it worked out itself is tried like the others, so a weak one shows, to the agent first;
- a bill or a pause the household named is a `said:` spec checked against their words, as in a
  what-if; `usual` is the engine's own.

The tool saves nothing and changes no plan.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import TYPE_CHECKING, Any, Final

from kako.agents.answers import Citation
from kako.agents.bills import Said
from kako.agents.chat import ToolSpec
from kako.agents.present import day, money
from kako.agents.quoting import data
from kako.agents.tool_loop import Tool, ToolInputError, ToolResult
from kako.agents.turn import keep_in_order, short
from kako.engine import EngineInputError
from kako.engine.inputs import Override
from kako.engine.looks import more_needed
from kako.engine.tried import WITHOUT, NothingToTry, Offer, Trial, Tried, try_options
from kako.facts.model import EntityRow
from kako.planning.tried import (
    GOES_ON,
    TITLES,
    Asked,
    PlanView,
    asked_of,
    beaten_words,
    days_words,
    nothing,
    picks,
    view,
    was_tried,
)

if TYPE_CHECKING:
    from kako.agents.tools import TurnState, WhatIf

MAX_TRIES: Final = 2  # a turn
MAX_SPLITS: Final = 3  # what-ifs set beside the plans, each time
MAX_WITHOUT: Final = 12  # months a pay can stop
USUAL: Final = "usual"


@dataclass(frozen=True)
class Row:
    """A plan worth speaking of: today's, a split of the turn's, or a plain one."""

    trial: Trial
    view: PlanView  # as the household reads it
    split: str | None = None  # the what-if it is
    goes_on: bool = False  # that split with "what a month leaves over goes on" said too

    @property
    def name(self) -> str:
        """The plan as the household reads it, in a line."""
        return self.view.title if self.view.plan is None else f"{self.view.title}: {self.view.plan}"


@dataclass(frozen=True)
class EveryPlan:
    """What one call tried, and the rows it handed the agent."""

    ref: str  # E1
    tried: Tried
    rows: tuple[Row, ...]
    words: str  # what was tried
    days: str  # when they are done, all of them together
    beaten: str  # whether any beats today's plan
    goal: str | None
    target: date | None  # the day the goal is set for
    more: int | None  # what more a month reaches it by then; None: no amount, or nothing to reach

    def ref_of(self, n: int) -> str:
        return f"{self.ref}-{n + 1}"


def plans_apply(state: TurnState) -> bool:
    """Whether the household is waiting for a day: only then does the choice of plan move it."""
    return any(f.attribute == "goal.waits_for" for f in state.snapshot.facts)


# --- Reading what was asked -----------------------------------------------------------------------


def _bill(said: Said, raw: Any) -> int | None:
    return None if raw == USUAL else said.amount(raw, "bill")


def _without(said: Said, raw: Any) -> int:
    if raw == USUAL:
        return WITHOUT
    count = said.count(raw, "without")
    if not 1 <= count <= MAX_WITHOUT:
        raise ToolInputError(f"without is 1 to {MAX_WITHOUT} months")
    return count


def _splits(state: TurnState, raw: Any) -> list[WhatIf]:
    if not isinstance(raw, list) or len(raw) > MAX_SPLITS:
        raise ToolInputError(f"what_ifs is a list of at most {MAX_SPLITS} what-if refs, or []")
    found = []
    for ref in dict.fromkeys(map(str, raw)):
        what_if = state.what_ifs.get(ref)
        if what_if is None:
            raise ToolInputError(f"no what-if {short(ref, 40)!r} this turn: run it first")
        if what_if.hypothetical or not what_if.allocations:
            raise ToolInputError(
                f"{ref} changes more than where the money goes: only a split can be set beside "
                "the plans"
            )
        if what_if.over_allocated:
            raise ToolInputError(f"{ref} asks for more than a month leaves, so it is no plan")
        found.append(what_if)
    return found


def _overrides(state: TurnState, what_if: WhatIf) -> list[Override]:
    on, seed = state.snapshot.on, state.snapshot.household_id
    return [
        Override(uuid.uuid5(seed, f"{what_if.ref}: {a.entity_id}"), a.entity_id,
                 "plan.allocation", a.centavos, on)
        for a in what_if.allocations
    ]  # fmt: skip


# --- What it found --------------------------------------------------------------------------------


def split_words(state: TurnState, what_if: WhatIf, names: dict[uuid.UUID, str]) -> str:
    """A split as the household reads it, whole: "₱5,000.00 a month to the Car loan and ₱2,000.00 a
    month to the Emergency fund". An amount the split didn't name goes on as it is (`kept`), and
    the plan was tried with it, so it is said too."""
    named = [
        f"{money(a.centavos)} a month to the {names.get(a.entity_id, a.entity_ref)}"
        for a in (*what_if.allocations, *state.kept(what_if.allocations))
        if a.centavos
    ]
    return " and ".join(named) if named else "nothing extra anywhere"


def _rows(
    state: TurnState,
    tried: Tried,
    offered: Sequence[Offer],
    splits: Sequence[WhatIf],
    asked: Asked,
    names: dict[uuid.UUID, str],
) -> tuple[Row, ...]:
    rows = [Row(tried.own[0], view(tried, TITLES["today"], tried.own[0], asked))]
    for offer, what_if in zip(offered, splits, strict=True):
        words = split_words(state, what_if, names)
        rows.append(Row(offer.said, view(tried, words, offer.said, asked), what_if.ref))
        if offer.goes_on is not None and offer.helps:
            title = f"{words}, and what is left over goes on"
            rows.append(
                Row(offer.goes_on, view(tried, title, offer.goes_on, asked), what_if.ref, True)
            )
    plain = [(title, t) for title, t in picks(tried) if t.rule is not None]
    return (*rows, *(Row(t, view(tried, title, t, asked)) for title, t in plain))


def row_words(plan: EveryPlan, row: Row) -> str:
    """One plan's figures in a line: the day, the interest, and how often it comes up short."""
    v = row.view
    if v.on is None:
        return f"never done: {v.why_not}"
    parts = [f"done on {day(v.on)}", f"{v.interest} of interest"]
    if plan.tried.bad:
        parts.append(f"comes up short in {v.short} of {len(plan.tried.bad)} bad months")
        if v.latest is not None and v.latest != v.on:
            parts.append(f"done by {day(v.latest)} in the worst of the others")
    return "; ".join(parts)


def _render(state: TurnState, plan: EveryPlan) -> str:
    """What the agent reads: the household's names in it are wrapped as data."""
    tried = plan.tried
    quoted = [replace(e, name=data(e.name, source="household")) for e in state.entities]
    asked = asked_of(tried, quoted)
    names = {e.id: e.name for e in quoted}
    lines = [
        f"{plan.ref}: {was_tried(tried, asked)} Worked out by the engine; nothing is saved, and it "
        "counts the bad months tried, not how likely one is. Cite a plan as tried:<ref>.",
    ]
    if tried.goal_id is not None:
        set_for = f", set for {day(plan.target)}" if plan.target is not None else ""
        lines.append(f"Done is the day this goal is reached: {names[tried.goal_id]}{set_for}.")
    lines.append(f"The {len(tried.plain)} plans: {days_words(tried)}")
    for n, row in enumerate(plan.rows):
        own = row.trial.rule is None
        if row.split is not None:
            words = split_words(state, state.what_ifs[row.split], names)
            title = f"{row.split} ({words}{'; and ' + GOES_ON if row.goes_on else ''})"
        else:
            seen = view(tried, row.view.title, row.trial, asked)
            title = seen.title if seen.plan is None else f"{seen.title}. {seen.plan}"
        lines.append(f"- tried:{plan.ref_of(n)} {title}: {row_words(plan, row)}.")
        if row.view.beside is not None:
            lines.append(f"  Beside today's plan: {row.view.beside}")
        if own:
            lines.append(f"  Of the {len(tried.plain)}: {beaten_words(tried, row.trial, asked)}")
        elif row.trial.rule is not None:
            lines.append(f"  To follow it: {seen.how}")
    if plan.target is not None:
        lines.append(_target_words(plan))
    return "\n".join(lines)


def _target_words(plan: EveryPlan) -> str:
    """What the choice of plan can and can't do about the day the goal is set for."""
    if plan.target is None:
        return ""
    first = min((r.view.on for r in plan.rows if r.view.on is not None), default=None)
    by = day(plan.target)
    if first is not None and first <= plan.target:
        reach = f"At least one of these plans reaches it by {by}."
    else:
        reach = f"None of these plans reaches it by {by}: choosing between them is not enough."
    if plan.more == 0:
        return f"{reach} Today's plan already does."
    if plan.more is None:
        return f"{reach} No amount more a month was found that does it with today's plan."
    more = f"{money(plan.more)} more a month, earned or not spent"
    return f"{reach} With today's plan it takes {more}."


# --- The tool -------------------------------------------------------------------------------------


def _work(
    state: TurnState, ref: str, bill: int | None, without: int, splits: Sequence[WhatIf]
) -> EveryPlan:
    options = [(s.ref, _overrides(state, s)) for s in splits]
    tried, offered = try_options(
        state.snapshot, state.entities, options, bill=bill, without=without
    )
    asked = asked_of(tried, state.entities)
    names = {e.id: e.name for e in state.entities}
    target = more = None
    if tried.goal_id is not None:
        fact = state.snapshot.get(tried.goal_id, "goal.target_date")
        target = fact.value_date if fact is not None else None
        if target is not None and target > state.snapshot.on:
            more = more_needed(state.snapshot, state.entities, target)
        else:
            target = None
    return EveryPlan(
        ref=ref,
        tried=tried,
        rows=_rows(state, tried, offered, splits, asked, names),
        words=was_tried(tried, asked),
        days=days_words(tried),
        beaten=beaten_words(tried, tried.own[0], asked),
        goal=None if tried.goal_id is None else names[tried.goal_id],
        target=target,
        more=more,
    )


def every_plan_tool(state: TurnState) -> Tool:
    async def try_every_plan(arguments: dict[str, Any]) -> ToolResult:
        if state.tries_asked >= MAX_TRIES:
            raise ToolInputError(f"at most {MAX_TRIES} times a turn")
        said = Said(state.said_words)
        bill = _bill(said, arguments.get("bill"))
        without = _without(said, arguments.get("without"))
        splits = _splits(state, arguments.get("what_ifs"))
        # Counted and named before the first await: calls in one reply run together, so each must
        # have its own ref, the same one whichever ends first, and none can pass the limit.
        state.tries_asked += 1
        ref = f"E{state.tries_asked}"
        try:
            # A second or so of arithmetic, on a thread of its own so that nothing waits for it.
            plan = await asyncio.to_thread(_work, state, ref, bill, without, splits)
        except NothingToTry as exc:
            quoted: list[EntityRow] = [
                replace(e, name=data(e.name, source="household")) for e in state.entities
            ]
            raise ToolInputError(f"nothing to try: {nothing(exc, quoted)}") from None
        except EngineInputError as exc:
            raise ToolInputError(f"the engine can't try these: {exc}") from None
        keep_in_order(state.tries, ref, plan)
        return ToolResult(_render(state, plan), short(f"{ref}: {summary(plan)}"))

    schema = {
        "bill": {
            "type": "string",
            "description": "The bill a bad month brings: said:70000, or usual (three months of "
            "essentials)",
        },
        "without": {
            "type": "string",
            "description": f"How many months the largest pay stops: said:6, or usual ({WITHOUT})",
        },
        "what_ifs": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Splits you ran this turn to set beside the plans: orch-W1, or []",
        },
    }
    return Tool(
        ToolSpec(
            "try_every_plan",
            "Every plan that fits in a sentence (how much to keep first, what share goes on the "
            "debts, which debt comes first), each worked out month by month as things stand and "
            "through every bad month: a bill nobody planned, or the largest pay stopping. Returns "
            "today's plan, the soonest, the steadiest and any split of yours beside them, how many "
            "beat today's on every count, and what a target date would take. Each is a ref you can "
            "cite: tried:E1-2. Saves nothing.",
            {
                "type": "object",
                "properties": schema,
                "required": list(schema),
                "additionalProperties": False,
            },
            strict=False,  # as compare_ways_to_pay: code checks every argument anyway
        ),
        try_every_plan,
    )


def summary(plan: EveryPlan) -> str:
    beaten = len(plan.tried.beaten_by(plan.tried.own[0]))
    bad = f" through {len(plan.tried.bad)} bad months" if plan.tried.bad else ""
    return f"{len(plan.tried.plain)} plans{bad}, {beaten} better than today's on every count"


def cite_tried(state: TurnState, ref: str) -> Citation | None:
    """`tried:E1-2`, resolved: the plan in words and its figures. None when the turn tried no such
    plan."""
    head, _, number = ref.partition("-")
    plan = state.tries.get(head)
    if plan is None or not number.isdigit() or not 1 <= int(number) <= len(plan.rows):
        return None
    row = plan.rows[int(number) - 1]
    return Citation("tried", f"tried:{ref}", ref, f"{row.name}: {row_words(plan, row)}")


__all__ = [
    "MAX_SPLITS",
    "MAX_TRIES",
    "EveryPlan",
    "Row",
    "cite_tried",
    "every_plan_tool",
    "plans_apply",
    "row_words",
    "split_words",
    "summary",
]
