"""Dreaming's two AI steps for habits: the finder, then the blind checker (`habits.py` decides).

Each is one structured call with one tool and nothing else. The checker's brief holds the habits
and every choice, never which choices the finder cited or what it quoted, so a habit has to be seen
again from scratch. It is asked twice, on its own each time, and a third time only when the two
disagree. The same checker reads an approved habit against the choices made since (`read_again`),
with no finder. A wrong shape goes back to the model once. Refs are `c1`, `h1`, never database
ids, so a recording replays on any database.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any, Final, get_args

from kako.agents.chat import ToolSpec
from kako.agents.model_manager import ModelManager
from kako.agents.present import day
from kako.agents.prompt_registry import SystemPrompt, load_prompt
from kako.agents.quoting import data, label, plain
from kako.agents.tool_loop import Tool, ToolInputError, ToolResult, run_agent
from kako.agents.tools import object_schema
from kako.agents.turn import TurnContext, short
from kako.dreaming.habits import (
    MAX_DOES,
    MAX_QUOTE,
    MAX_WHEN,
    Applied,
    Did,
    Habit,
    HabitError,
    PastChoice,
    Reading,
    Side,
    Weighed,
    agree,
    parse_habits,
    parse_readings,
    problems,
    settle,
    weigh,
)

FIND: Final = "find"
CHECK: Final = "check"
AGAIN: Final = "again"  # an approved habit read against later choices
MAX_CHOICES: Final = 40  # the latest ones read


def render_choices(choices: Sequence[PastChoice]) -> str:
    """The choices as both steps read them, people's words wrapped as data."""
    lines = ["## The household's choices, oldest first"]
    sittings = {s: n for n, s in enumerate(dict.fromkeys(c.sitting for c in choices), start=1)}
    for c in choices:
        others = "; ".join(label(o, typed=c.typed) for o in c.options if o != c.chosen) or "none"
        lines += [
            f"- {c.ref} (sitting {sittings[c.sitting]}, {day(c.on)}, "
            f"{plain(c.decided_by)} decided)",
            f"  Question: {data(c.question, source='household')}",
            f"  They chose: {label(c.chosen, MAX_QUOTE, typed=c.typed)}. Not chosen: {others}",
            f"  In their words: {data(c.words, limit=MAX_QUOTE, source='household')}",
        ]
    return "\n".join(lines)


def _habits_tool() -> Tool:
    async def submit_habits(arguments: dict[str, Any]) -> ToolResult:
        try:
            habits = parse_habits(arguments)
        except HabitError as exc:
            raise ToolInputError(str(exc)) from None
        return ToolResult("Received.", short(f"{len(habits)} habits"), value=habits)

    evidence = object_schema(
        {
            "choice": {"type": "string", "description": "A choice's ref, such as c1"},
            "quote": {"type": "string", "description": "Their exact words in that choice"},
        }
    )
    habit = object_schema(
        {
            "when": {
                "type": "string",
                "description": f'The situation, completing "When …"; at most {MAX_WHEN} characters',
            },
            "does": {
                "type": "string",
                "description": 'What they do then, completing "the household …"; at most '
                f"{MAX_DOES} characters",
            },
            "evidence": {"type": "array", "items": evidence},
        }
    )
    return Tool(
        ToolSpec(
            "submit_habits",
            "Hand in the habits the choices show, each with every choice that shows it; an empty "
            "list when none holds.",
            object_schema({"habits": {"type": "array", "items": habit}}),
        ),
        submit_habits,
        final=True,
        counted=False,
    )


def _readings_tool(habits: Sequence[str], choices: Sequence[str]) -> Tool:
    async def submit_readings(arguments: dict[str, Any]) -> ToolResult:
        try:
            readings = parse_readings(arguments, habits, choices)
        except HabitError as exc:
            raise ToolInputError(str(exc)) from None
        return ToolResult("Received.", short(f"{len(readings)} readings"), value=readings)

    reading = object_schema(
        {
            "habit": {"type": "string", "enum": list(habits)},
            "choice": {"type": "string", "enum": list(choices)},
            "applied": {"type": "string", "enum": list(get_args(Applied))},
            "did": {"type": "string", "enum": list(get_args(Did))},
        }
    )
    return Tool(
        ToolSpec(
            "submit_readings",
            "Hand in one reading for every habit with every choice.",
            object_schema({"readings": {"type": "array", "items": reading}}),
        ),
        submit_readings,
        final=True,
        counted=False,
    )


@dataclass(frozen=True)
class Sought:
    """What one look for habits came to."""

    weighed: tuple[Weighed, ...]
    model_calls: int
    error: str | None = None  # a step handed in nothing: no habit is proposed

    @property
    def held(self) -> tuple[Weighed, ...]:
        return tuple(w for w in self.weighed if w.holds)


async def _find(
    manager: ModelManager, turn: TurnContext, choices: Sequence[PastChoice]
) -> tuple[tuple[Habit, ...] | None, int]:
    prompt = load_prompt("habit_finder")
    run = await run_agent(
        manager,
        turn,
        agent="dreaming",
        path=FIND,
        tier="strong",
        system=SystemPrompt(f"{prompt.text}\n\n{render_choices(choices)}", (prompt.version,)),
        user="Read the choices and call submit_habits once.",
        tools=[_habits_tool()],
        max_output_tokens=manager.settings.orchestrator_max_output_tokens,
        max_tool_calls=0,
    )
    return (run.answer if isinstance(run.answer, tuple) else None), run.model_calls


async def _check(
    manager: ModelManager,
    turn: TurnContext,
    habits: Sequence[str],
    choices: Sequence[PastChoice],
    path: str,
) -> tuple[tuple[Reading, ...] | None, int]:
    prompt = load_prompt("habit_checker")
    refs = [f"h{n}" for n in range(1, len(habits) + 1)]
    listed = "\n".join(
        f"- {ref}: {data(h, limit=MAX_QUOTE, source='finder')}"
        for ref, h in zip(refs, habits, strict=True)
    )
    system = f"{prompt.text}\n\n## The habits suggested\n{listed}\n\n{render_choices(choices)}"
    run = await run_agent(
        manager,
        turn,
        agent="dreaming",
        path=path,
        tier="strong",
        system=SystemPrompt(system, (prompt.version,)),
        user="Read every habit against every choice and call submit_readings once.",
        tools=[_readings_tool(refs, [c.ref for c in choices])],
        max_output_tokens=manager.settings.orchestrator_max_output_tokens,
        max_tool_calls=0,
    )
    return (run.answer if isinstance(run.answer, tuple) else None), run.model_calls


async def _read_blind(
    manager: ModelManager,
    turn: TurnContext,
    habits: Sequence[str],
    choices: Sequence[PastChoice],
    path: str,
) -> tuple[list[tuple[Reading, ...]] | None, int]:
    """The checker's readings of these habits, twice, and a third time where the two disagree;
    None when a round handed in nothing."""
    rounds: list[tuple[Reading, ...]] = []
    calls = 0
    while len(rounds) < 2 or (len(rounds) == 2 and not agree(*rounds)):
        readings, more = await _check(manager, turn, habits, choices, f"{path}#{len(rounds) + 1}")
        calls += more
        if readings is None:
            return None, calls
        rounds.append(readings)
    return rounds, calls


async def read_again(
    manager: ModelManager,
    turn: TurnContext,
    habits: Sequence[str],
    choices: Sequence[PastChoice],
) -> tuple[list[dict[str, Side]] | None, int]:
    """Each approved habit's side for each of these choices, and the model calls it took; None when
    the checker handed in nothing."""
    rounds, calls = await _read_blind(manager, turn, habits, choices, AGAIN)
    if rounds is None:
        return None, calls
    return [settle(rounds, f"h{n}") for n in range(1, len(habits) + 1)], calls


async def seek_habits(
    manager: ModelManager,
    turn: TurnContext,
    choices: Sequence[PastChoice],
    people: Collection[str] = (),
) -> Sought:
    """Find habits, check them blind, and count. Nothing is stored and nothing is proposed here.
    `people`: the household's names, which no habit may hold."""
    choices = tuple(choices)[-MAX_CHOICES:]
    found, calls = await _find(manager, turn, choices)
    if found is None:
        return Sought((), calls, "the finder handed in nothing")
    refused = {h: problems(h, choices, people) for h in found}
    sound = [h for h in dict.fromkeys(found) if refused[h] is None]
    checked: dict[Habit, Weighed] = {}
    if sound:
        rounds, more = await _read_blind(
            manager, turn, [h.statement for h in sound], choices, CHECK
        )
        calls += more
        if rounds is None:
            return Sought((), calls, "the checker handed in nothing")
        for n, habit in enumerate(sound, start=1):
            checked[habit] = weigh(habit, settle(rounds, f"h{n}"), choices)
    return Sought(
        tuple(
            checked[h] if h in checked else Weighed(h, {}, refused[h]) for h in dict.fromkeys(found)
        ),
        calls,
    )
