"""The model's one step on a changed plan: which rule, if any, the household's words ask for.

One structured call with one tool, no search and no other tool. It sees Kako's split and the
household's, their words, and the rules code listed, each as code's own sentence. A wrong shape goes
back once. Refs are `r1`, never database ids, so a recording replays on any database.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from kako.agents.chat import ToolSpec
from kako.agents.model_manager import ModelManager
from kako.agents.present import money
from kako.agents.prompt_registry import PromptName, SystemPrompt, load_prompt
from kako.agents.quoting import data, plain
from kako.agents.tool_loop import Tool, ToolInputError, ToolResult, run_agent
from kako.agents.tools import object_schema
from kako.agents.turn import TurnContext, short
from kako.dreaming.corrections import (
    CANT_TELL,
    MAX_WORDS,
    THIS_TIME,
    Change,
    ChangeError,
    Heard,
    parse_heard,
)
from kako.engine.house_rules import HouseRule


def render_change(change: Change, rules: Sequence[HouseRule]) -> str:
    """What the reader sees, every number written by code."""
    a, b = change.proposed, change.changed
    lines = [
        "## What they were deciding",
        f"Question: {data(change.question, source='household')}",
        f"Left this month after the bills and every debt's least payment: {money(b.left)}",
        f"In the savings they can reach today: {money(b.savings)}"
        + (f"; the emergency fund is full at {money(change.full)}" if change.full else ""),
        "",
        "## Kako's plan and theirs, for the month",
    ]
    for e in b.room:
        extra = " (extra, on top of its least payment)" if e in b.debts else ""
        lines.append(
            f"- {plain(change.names[e])}{extra}: Kako {money(a.into(e))}, theirs {money(b.into(e))}"
        )
    lines += [
        f"- With no job: Kako {money(a.free)}, theirs {money(b.free)}",
        "",
        "## Why, in their words",
        data(change.words, limit=MAX_WORDS, source="household"),
        "",
        "## The rules their change could stand for",
        *(f"- r{n}: {plain(change.in_words(r), 200)}" for n, r in enumerate(rules, start=1)),
    ]
    return "\n".join(lines)


def _reading_tool(change: Change, rules: Sequence[HouseRule]) -> Tool:
    async def submit_reading(arguments: dict[str, Any]) -> ToolResult:
        try:
            heard = parse_heard(arguments, change.words, rules)
        except ChangeError as exc:
            raise ToolInputError(str(exc)) from None
        return ToolResult("Received.", short(heard.answer), value=heard)

    answers = [*(f"r{n}" for n in range(1, len(rules) + 1)), THIS_TIME, CANT_TELL]
    return Tool(
        ToolSpec(
            "submit_reading",
            "Hand in the one rule their words ask for, this_time or cant_tell.",
            object_schema(
                {
                    "answer": {"type": "string", "enum": answers},
                    "quote": {
                        "type": "string",
                        "description": "Their exact words behind it; empty for cant_tell",
                    },
                }
            ),
        ),
        submit_reading,
        final=True,
        counted=False,
    )


async def read_change(
    manager: ModelManager,
    turn: TurnContext,
    change: Change,
    *,
    reader: PromptName = "change_reader",
) -> tuple[Heard | None, int]:
    """What the words ask for, and the model calls it took; None when nothing usable was handed in.
    A change that could stand for no rule asks no model."""
    rules = change.rules
    if not rules:
        return Heard(CANT_TELL), 0
    prompt = load_prompt(reader)
    run = await run_agent(
        manager,
        turn,
        agent="dreaming",
        path="change",
        tier="strong",
        system=SystemPrompt(f"{prompt.text}\n\n{render_change(change, rules)}", (prompt.version,)),
        user="Read their words and call submit_reading once.",
        tools=[_reading_tool(change, rules)],
        max_output_tokens=manager.settings.orchestrator_max_output_tokens,
        max_tool_calls=0,
    )
    return (run.answer if isinstance(run.answer, Heard) else None), run.model_calls
