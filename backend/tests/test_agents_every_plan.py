"""Every plan tried, asked for in a session (docs/architecture.md, "Every plan in a session"): what
the agent is told, what it may cite, every number of it known to the number check, a split of its
own set beside the plans, and nothing new for a household that waits for no day."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from kako.agents.answers import Citation, TurnAnswer
from kako.agents.brief import BriefInputs, render_brief
from kako.agents.every_plan import (
    MAX_TRIES,
    _target_words,
    every_plan_tool,
    plans_apply,
    row_words,
    summary,
)
from kako.agents.model_manager import ModelManager
from kako.agents.numbers import check_texts
from kako.agents.prompt_registry import SystemPrompt
from kako.agents.shown import SCENARIO, labels_of, tried_shown
from kako.agents.specialists import role_prompt
from kako.agents.spend import MemoryLlmLog
from kako.agents.tool_loop import ToolInputError, ToolResult, run_agent
from kako.agents.tools import TurnState, what_if_tool
from kako.demo.files import FAMILY_DIR, read_demo
from kako.engine import compute
from kako.engine.tried import try_plans
from kako.facts.model import FactRow
from kako.facts.snapshot import take_snapshot
from kako.planning.tried import GOES_ON
from tests.conftest import MakeSettings
from tests.support.facts import HOUSEHOLD
from tests.support.models import ScriptedBackend, calls, says
from tests.support.villanueva import Villanueva, build

TODAY = date(2027, 1, 5)
MESSAGE = (
    "Is our plan the best we can do for Mara? What if the roof goes, ₱80,000, or there's no work "
    "for 6 months?"
)
USUAL = {"bill": "usual", "without": "usual", "what_ifs": []}


@pytest.fixture(scope="module")
def family() -> Villanueva:
    return build(demo=read_demo(FAMILY_DIR))


def _turn(
    h: Villanueva,
    message: str = MESSAGE,
    *,
    on: date = TODAY,
    facts: Sequence[FactRow] | None = None,
) -> TurnState:
    snapshot = take_snapshot(HOUSEHOLD, h.facts if facts is None else facts, on)
    inputs = BriefInputs(
        household_name="The family",
        people=(("Carlo", "adult"),),
        entities=tuple(h.entities),
        snapshot=snapshot,
        run=compute(snapshot, h.entities),
        message=message,
        known_facts=tuple(h.facts),
    )
    return TurnState(render_brief(inputs, 6_000), inputs, "t", None, None)


async def _try(state: TurnState, **changed: Any) -> ToolResult:
    return await every_plan_tool(state).run({**USUAL, **changed})


async def _split(state: TurnState, *allocations: tuple[str, str]) -> None:
    """A what-if of the turn that only moves the surplus."""
    asked = [{"entity": ref, "amount": amount} for ref, amount in allocations]
    await what_if_tool(state, changes=True).run({"allocations": asked, "changes": [], "new": []})


def _cite(state: TurnState, ref: str) -> Citation:
    return state.citation(ref, "orchestrator")


async def test_the_agent_is_told_what_code_tried(family: Villanueva) -> None:
    state = _turn(family)
    result = await _try(state)
    plan = state.tries["E1"]
    tried = try_plans(state.snapshot, state.entities)
    assert (len(plan.tried.plain), len(plan.tried.bad)) == (len(tried.plain), len(tried.bad))
    assert [(r.view.on, r.view.interest, r.view.short) for r in plan.rows] == [
        (date(2028, 2, 5), "₱10,250.78", 14),
        (date(2028, 2, 5), "₱17,389.17", 6),
    ]
    assert result.summary == (
        "E1: 110 plans through 26 bad months, 0 better than today's on every count"
    )
    said = result.content
    assert said.startswith("E1: 110 plans that fit in a sentence")
    assert "nothing is saved" in said
    assert "not how likely one is" in said
    assert "tried:E1-1 Your plan today: done on Feb 5, 2028" in said
    assert "comes up short in 14 of 26 bad months" in said
    assert "None of them beats it on every count" in said
    assert "Beside today's plan: The same month, ₱7,138.39 more interest, short in 8 fewer" in said
    assert "To follow it: Each month, first fill the emergency fund to ₱100,000.00" in said
    # The choice of plan can't move the day it is set for; the tool says so, and what would.
    assert "None of these plans reaches it by Dec 25, 2027" in said
    assert "₱3,500.00 more a month, earned or not spent" in said
    # The household's names are data, never instructions.
    bare = re.sub(r"<data[^>]*>.*?</data>", "", said)
    assert "Mara" not in bare
    assert '<data source="household">Mara comes home for good</data>' in said


async def test_the_day_it_is_set_for_is_reached_or_was_never_set(family: Villanueva) -> None:
    far = [
        replace(f, value_date=date(2028, 6, 1)) if f.attribute == "goal.target_date" else f
        for f in family.facts
    ]
    state = _turn(family, facts=far)
    said = (await _try(state)).content
    assert "At least one of these plans reaches it by Jun 1, 2028." in said
    assert "Today's plan already does." in said
    assert state.tries["E1"].more == 0

    unset = [f for f in family.facts if f.attribute != "goal.target_date"]
    state = _turn(family, facts=unset)
    said = (await _try(state)).content
    assert "set for" not in said
    assert "more a month, earned" not in said
    assert state.tries["E1"].target is None


async def test_a_bill_and_a_pause_in_the_household_s_words(family: Villanueva) -> None:
    state = _turn(family)
    said = (await _try(state, bill="said:80000", without="said:6")).content
    assert "a bill of ₱80,000.00 nobody planned" in said
    assert "stopping for 6 months" in said
    assert (state.tries["E1"].tried.bill, state.tries["E1"].tried.without) == (80_000_00, 6)


async def test_a_split_of_the_turn_s_is_set_beside_the_plans(family: Villanueva) -> None:
    # Without its sentence for what a month leaves over, so that saying it is worth something.
    bare = [f for f in family.facts if f.attribute != "plan.leftover"]
    state = _turn(family, facts=bare)
    await _split(state, ("debt:credit-card", "rest"))
    said = (await _try(state, what_ifs=["orch-W1", "orch-W1"])).content
    rows = state.tries["E1"].rows
    assert [(r.split, r.goes_on) for r in rows[:3]] == [
        (None, False),
        ("orch-W1", False),
        ("orch-W1", True),
    ]
    assert "tried:E1-2 orch-W1 (₱17,950.00 a month to the <data" in said
    assert f"; and {GOES_ON})" in said
    assert rows[1].name == "₱17,950.00 a month to the Credit card"
    assert rows[2].name.endswith("and what is left over goes on")
    # How many plans beat a split is for the agent to see before it offers it.
    beaten = len(state.tries["E1"].tried.beaten_by(rows[1].trial))
    assert beaten > 0
    assert f"  Of the {len(state.tries['E1'].tried.plain)}: {beaten} of them beat" in said


async def test_a_plan_is_cited_and_every_number_of_it_is_known(family: Villanueva) -> None:
    state = _turn(family)
    await _try(state)
    cited = _cite(state, "tried:E1-2")
    assert (cited.kind, cited.source_id) == ("tried", "E1-2")
    assert cited.shown.startswith("The soonest, and the steadiest: Keep ₱100,000.00 first")
    assert "comes up short in 6 of 26 bad months" in cited.shown
    for ref in ("tried:E1-9", "tried:E1-0", "tried:E2-1", "tried:E1", "tried:E1-x"):
        with pytest.raises(ToolInputError, match="tried:<ref>"):
            _cite(state, ref)

    reply = (
        "Of the 110 plans, none beats yours on every count, so yours is a fair one. Mara comes "
        "home on Feb 5, 2028 with it, for ₱10,250.78 of interest, and it comes up short in 14 of "
        "the 26 bad months. Keeping ₱100,000 first costs ₱7,138.39 more interest and comes up "
        "short in 6 of them, 8 fewer. None reaches Dec 25, 2027: that takes ₱3,500 more a month. "
        "A bad month here is a bill of ₱115,500 or no pay for 3 months."
    )
    good, wrong, nothing = check_texts(
        state,
        [
            ("reply", "the reply", reply),
            ("reply", "the reply", "It costs ₱7,000.00 more and is short in 5 bad months."),
            ("reply", "the reply", "Keeping ₱100,000 first costs ₱0.00 more interest."),
        ],
        cited=[cited],
    )
    assert [n.text for n in good.unmatched] == []
    assert [n.text for n in wrong.unmatched] == ["₱7,000.00", "5"]
    assert [n.text for n in nothing.unmatched] == ["₱0.00"]


async def test_the_answer_shows_the_plans_and_says_nothing_was_saved(family: Villanueva) -> None:
    state = _turn(family)
    await _try(state, bill="said:80000")
    answer = TurnAnswer(
        reply="", options=(), recommended=None, proposals=(), kind="advise",
        sources=(_cite(state, "tried:E1-1"),),
    )  # fmt: skip
    assert labels_of(answer, state) == [SCENARIO]
    shown = tried_shown(state.tries["E1"])
    assert (shown.ref, shown.goal, shown.bill, shown.without, shown.bad) == (
        "E1", "Mara comes home for good", "₱80,000.00", 3, 26,
    )  # fmt: skip
    assert "<data" not in shown.model_dump_json()
    assert [r.beside is None for r in shown.rows] == [True, *[False] * (len(shown.rows) - 1)]
    assert shown.rows[0].how is None
    assert shown.rows[1].how is not None


@pytest.mark.parametrize(
    ("changed", "why"),
    [
        ({"bill": "said:90000"}, "isn't something the household wrote"),
        ({"bill": "80000"}, "said:<value>"),
        ({"bill": None}, "bill"),
        ({"without": "said:5"}, "5 isn't something the household wrote"),
        ({"without": "said:80000"}, "1 to 12 months"),
        ({"without": 6}, "without"),
        ({"what_ifs": "orch-W1"}, "a list of at most 3"),
        ({"what_ifs": ["a", "b", "c", "d"]}, "a list of at most 3"),
        ({"what_ifs": ["orch-W1"]}, "no what-if 'orch-W1' this turn"),
    ],
)
async def test_what_a_model_could_get_wrong(
    family: Villanueva, changed: dict[str, Any], why: str
) -> None:
    state = _turn(family)
    with pytest.raises(ToolInputError, match=why):
        await _try(state, **changed)
    assert state.tries == {}


async def test_only_a_split_is_set_beside_the_plans(family: Villanueva) -> None:
    state = _turn(family, "What if Mara's pay goes up by 5000?")
    raise_ = {"fact": "income:mara-s-pay/income.monthly_net", "value": "+said:5000"}
    await what_if_tool(state, changes=True).run({"allocations": [], "changes": [raise_], "new": []})
    with pytest.raises(ToolInputError, match="changes more than where the money goes"):
        await _try(state, what_ifs=["orch-W1"])

    state = _turn(family, "Put 40000 on the card?")
    await _split(state, ("debt:credit-card", "said:40000"))
    with pytest.raises(ToolInputError, match="more than a month leaves"):
        await _try(state, what_ifs=["orch-W1"])


async def test_a_split_is_named_with_what_it_leaves_as_it_is(family: Villanueva) -> None:
    """₱5,000 for the fund doesn't stop the ₱12,500 the card gets each month, and the plan is tried
    with both: its name says both, to the agent and to the household."""
    state = _turn(family, "Put ₱5,000 in the fund?")
    await _split(state, ("account:emergency-fund", "said:5000"))
    said = (await _try(state, what_ifs=["orch-W1"])).content
    assert state.tries["E1"].rows[1].name == (
        "₱5,000.00 a month to the Emergency fund and ₱12,500.00 a month to the Credit card"
    )
    assert re.search(r"orch-W1 \(₱5,000\.00 a month to .* and ₱12,500\.00 a month to ", said)


async def test_the_day_can_be_reached_by_a_split_when_no_plain_plan_does(
    family: Villanueva,
) -> None:
    """What the tool says of the day counts every plan it lists, today's and the turn's too."""
    state = _turn(family)
    await _try(state)
    plan = state.tries["E1"]
    late = replace(plan, rows=plan.rows[1:], target=date(2028, 1, 1))
    assert "None of these plans reaches it by Jan 1, 2028" in _target_words(late)
    sooner = replace(plan.rows[0], view=replace(plan.rows[0].view, on=date(2027, 12, 5)))
    assert "At least one of these plans reaches it by Jan 1, 2028" in _target_words(
        replace(late, rows=(sooner, *late.rows))
    )


async def test_two_calls_in_one_reply_each_keep_their_own_ref(
    family: Villanueva, make_settings: MakeSettings
) -> None:
    """The tool loop runs them together, and the second can end first: each result the model reads
    is the one kept under its ref, and a third call is refused."""
    state = _turn(family)
    asked = [("try_every_plan", USUAL),
             ("try_every_plan", {**USUAL, "bill": "said:80000", "without": "said:6"}),
             ("try_every_plan", USUAL)]  # fmt: skip
    backend = ScriptedBackend(
        {"t/orchestrator/1": calls(*asked), "t/orchestrator/2": says("It holds up.")}
    )
    models = ModelManager(make_settings(model_strong="kako-strong"), backend, MemoryLlmLog())
    await run_agent(
        models, models.turn("t"), agent="orchestrator", path="orchestrator", tier="strong",
        system=SystemPrompt("s"), user="u", tools=[every_plan_tool(state)], max_output_tokens=100,
    )  # fmt: skip
    first, second, third = [m.content or "" for m in backend.requests[1][2].messages[-3:]]
    assert first.startswith("E1: ")
    assert "a bill of ₱115,500.00 nobody planned" in first
    assert second.startswith("E2: ")
    assert "a bill of ₱80,000.00 nobody planned" in second
    assert "at most 2 times" in third
    assert [(r, p.tried.bill) for r, p in state.tries.items()] == [
        ("E1", 115_500_00), ("E2", 80_000_00),
    ]  # fmt: skip


async def test_at_most_twice_a_turn(family: Villanueva) -> None:
    state = _turn(family)
    for _ in range(MAX_TRIES):
        await _try(state)
    assert list(state.tries) == ["E1", "E2"]
    with pytest.raises(ToolInputError, match="at most 2 times"):
        await _try(state)


async def test_nothing_to_try_is_said_in_plain_words(family: Villanueva) -> None:
    unknown = [f for f in family.facts if f.attribute != "debt.balance"]
    state = _turn(family, facts=unknown)
    with pytest.raises(ToolInputError) as refused:
        await _try(state)
    assert str(refused.value) == (
        'nothing to try: a fact is missing: <data source="household">Credit card</data> (balance)'
    )
    assert state.tries == {}


async def test_a_plan_that_never_gets_there_says_why(family: Villanueva) -> None:
    state = _turn(family)
    await _try(state)
    plan = state.tries["E1"]
    never = plan.rows[0]
    view = replace(never.view, on=None, why_not="the savings run out")
    assert row_words(plan, replace(never, view=view)) == "never done: the savings run out"
    assert summary(plan).startswith("110 plans")


# --- Only where it applies -----------------------------------------------------------------------


def test_a_household_that_waits_for_no_day_sees_none_of_it(family: Villanueva) -> None:
    demo = build()
    state = _turn(demo, on=date(2026, 12, 1))
    assert not plans_apply(state)
    with pytest.raises(ToolInputError) as refused:
        _cite(state, "tried:E1-1")
    assert "tried:" not in str(refused.value).partition("use ")[2]
    assert plans_apply(_turn(family))


def test_the_prompt_is_added_only_with_the_tool() -> None:
    bills = role_prompt("orchestrator", "bills").text
    both = role_prompt("orchestrator", "bills", "every_plan")
    assert [p.name for p in both.prompts][-2:] == ["bills", "every_plan"]
    assert "try_every_plan" not in bills
    assert both.text.startswith(bills)
    assert "You never make up a plan" in both.text
