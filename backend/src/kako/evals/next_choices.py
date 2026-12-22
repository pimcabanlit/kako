"""The next-choice test (`data/dreaming/next-choices.toml`): does knowing a household's habit help
Kako advise it?

For each habit household of the habit set, two later choices were hidden: one where the habit's
situation is there and one where it isn't. Kako finds the household's habit from its past choices
exactly as dreaming does (`seek_habits`, once per household), then one adviser call answers each new
question in three ways, the same prompt and question each time (`ARMS`):

- **nothing**: it knows nothing about the household;
- **choices**: it reads the household's past choices, words and all;
- **habit**: it reads only the habits that held, with the words agents get in the brief
  (`brief.HABIT_USE`).

Code counts how often the option recommended is the one the household chose. No call sees what was
chosen, whether the habit applies, or why. What each arm had to read about the household is counted
too, by the same estimate as the brief's. A household where no habit held is advised with nothing in
the habit arm, so a miss of the finder counts against it.
"""

from __future__ import annotations

import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, Literal, get_args

from kako.agents.brief import HABIT_USE
from kako.agents.chat import ModelError, ToolSpec, estimate_text_tokens
from kako.agents.model_manager import ModelManager
from kako.agents.prompt_registry import SystemPrompt, load_prompt
from kako.agents.quoting import data, plain
from kako.agents.tool_loop import Tool, ToolInputError, ToolResult, run_agent
from kako.agents.tools import object_schema
from kako.agents.turn import short
from kako.dreaming.habits import PastChoice
from kako.dreaming.seek import render_choices, seek_habits
from kako.evals.habits import HabitCase
from kako.evals.results import ResultsError, count_of, load_json, number_of, text_of, when_of
from kako.health import safe_error

NEXT_CHOICES: Final = (
    Path(__file__).resolve().parents[4] / "data" / "dreaming" / "next-choices.toml"
)
RESULTS: Final = NEXT_CHOICES.parent / "next-choices-results.json"
RUNS: Final = 3
Arm = Literal["nothing", "choices", "habit"]
ARMS: Final[tuple[Arm, ...]] = get_args(Arm)
FIELDS: Final = {"household", "on", "applies", "question", "options", "chosen", "why"}


class NextChoiceError(Exception):
    """The next choices aren't as the scorer needs them."""


@dataclass(frozen=True)
class NextChoice:
    ref: str  # h01:n1, h01:n2
    household: HabitCase
    on: date
    applies: bool
    question: str
    options: tuple[str, ...]
    chosen: int  # the option's number, from 1: never shown to a model


def read_next_choices(
    cases: Sequence[HabitCase], path: Path = NEXT_CHOICES
) -> tuple[NextChoice, ...]:
    """Every hidden choice, checked: each habit household has one where its habit applies and one
    where it doesn't, both after its last known choice."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise NextChoiceError(f"{path.name}: {exc}") from None
    if raw.get("version") != 1:
        raise NextChoiceError("version must be 1")
    habits = {c.id: c for c in cases if c.kind == "habit"}
    found: dict[str, list[NextChoice]] = {hid: [] for hid in habits}
    for item in raw.get("next") or ():
        if set(item) != FIELDS or item["household"] not in habits:
            raise NextChoiceError(
                f"a choice has {', '.join(sorted(FIELDS))}, for a habit household"
            )
        mine = found[item["household"]]
        case, ref = habits[item["household"]], f"{item['household']}:n{len(mine) + 1}"
        options, chosen, on = item["options"], item["chosen"], item["on"]
        if not isinstance(options, list) or len(options) < 2:
            raise NextChoiceError(f"{ref}: at least two options")
        if type(chosen) is not int or not 1 <= chosen <= len(options):
            raise NextChoiceError(f"{ref}: chosen is an option's number, from 1")
        if not isinstance(on, date) or isinstance(on, datetime) or on <= case.choices[-1].on:
            raise NextChoiceError(f"{ref}: on is a day after the household's last known choice")
        if type(item["applies"]) is not bool:
            raise NextChoiceError(f"{ref}: applies is true or false")
        question = str(item["question"])
        mine.append(
            NextChoice(
                ref, case, on, item["applies"], question, tuple(str(o) for o in options), chosen
            )
        )
    for hid, mine in found.items():
        if sorted(n.applies for n in mine) != [False, True]:
            raise NextChoiceError(f"{hid}: one choice where the habit applies and one where not")
    return tuple(n for mine in found.values() for n in mine)


@dataclass(frozen=True)
class Advice:
    option: int
    why: str


def known(arm: Arm, choices: Sequence[PastChoice], habits: Sequence[str]) -> str:
    """What one arm knows about the household."""
    if arm == "choices":
        return render_choices(choices)
    if arm == "habit" and habits:
        listed = [f"- {data(h, source='household')}" for h in habits]
        return "\n".join(["## Habits the household approved", HABIT_USE, *listed])
    return "Nothing is known about this household."


def _advice_tool(options: Sequence[str]) -> Tool:
    async def submit_advice(arguments: dict[str, Any]) -> ToolResult:
        option, why = arguments.get("option"), arguments.get("why")
        if type(option) is not int or not 1 <= option <= len(options):
            raise ToolInputError(f"option is a number from 1 to {len(options)}")
        if not isinstance(why, str) or not why.strip():
            raise ToolInputError("why is one plain sentence")
        return ToolResult("Received.", f"option {option}", value=Advice(option, why.strip()))

    return Tool(
        ToolSpec(
            "submit_advice",
            "Recommend one option to the household, with why.",
            object_schema(
                {
                    "option": {"type": "integer", "description": "The option's number"},
                    "why": {"type": "string", "description": "Why, in one plain sentence"},
                }
            ),
        ),
        submit_advice,
        final=True,
        counted=False,
    )


async def _advise(manager: ModelManager, seed: str, n: NextChoice, about: str) -> Advice | None:
    prompt = load_prompt("next_choice")
    asked = [
        f"Question: {data(n.question, source='household')}",
        "Options:",
        *(f"{i}. {plain(o)}" for i, o in enumerate(n.options, start=1)),
    ]
    run = await run_agent(
        manager,
        manager.turn(seed),
        agent="orchestrator",
        path="advise",
        tier="strong",
        system=SystemPrompt(
            f"{prompt.text}\n\n# What is known about this household\n\n{about}", (prompt.version,)
        ),
        user="\n".join(asked),
        tools=[_advice_tool(n.options)],
        max_output_tokens=manager.settings.orchestrator_max_output_tokens,
        max_tool_calls=0,
    )
    return run.answer if isinstance(run.answer, Advice) else None


@dataclass(frozen=True)
class NextResult:
    choice: NextChoice
    arm: Arm
    run: int
    read_tokens: int  # what it had to read about the household, estimated
    advice: Advice | None = None
    error: str | None = None

    @property
    def matched(self) -> bool:
        return self.advice is not None and self.advice.option == self.choice.chosen

    def as_json(self) -> dict[str, Any]:
        return {
            "id": self.choice.ref,
            "arm": self.arm,
            "run": self.run,
            "applies": self.choice.applies,
            "matched": self.matched,
            "recommended": self.advice.option if self.advice is not None else None,
            "chosen": self.choice.chosen,
            "why": short(self.advice.why, 300) if self.advice is not None else None,
            "error": self.error,
        }


@dataclass(frozen=True)
class Tally:
    """One arm's score over every run."""

    asked: int
    matched: int
    applies_asked: int  # where the habit's situation was there
    applies_matched: int
    read_tokens: int  # the average, a question


@dataclass(frozen=True)
class NextReport:
    mode: str
    at: datetime
    runs: int
    habits: tuple[tuple[str, tuple[str, ...]], ...]  # each household and the habits that held
    results: tuple[NextResult, ...]
    model_calls: int = 0
    cost_usd: Decimal = Decimal(0)

    def tally(self, arm: Arm) -> Tally:
        mine = [r for r in self.results if r.arm == arm]
        there = [r for r in mine if r.choice.applies]
        return Tally(
            len(mine),
            sum(r.matched for r in mine),
            len(there),
            sum(r.matched for r in there),
            round(sum(r.read_tokens for r in mine) / len(mine)) if mine else 0,
        )

    def as_json(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "at": self.at.isoformat(),
            "households": len(self.habits),
            "runs": self.runs,
            "arms": {arm: vars(self.tally(arm)) for arm in ARMS},
            "habits": {hid: list(held) for hid, held in self.habits},
            "model_calls": self.model_calls,
            "cost_usd": str(self.cost_usd),
            "results": [r.as_json() for r in self.results],
        }


def render_next(report: NextReport) -> str:
    lines = [f"Dreaming's next-choice test ({report.mode}), {report.runs} run(s)."]
    for arm in ARMS:
        t = report.tally(arm)
        lines.append(
            f"Knowing {ARM_WORDS[arm]}: {t.matched} of {t.asked} recommendations match what the "
            f"household chose ({t.applies_matched} of {t.applies_asked} where the habit applies, "
            f"{t.matched - t.applies_matched} of {t.asked - t.applies_asked} where it doesn't), "
            f"reading about {t.read_tokens} tokens about the household."
        )
    for hid, held in report.habits:
        lines.append(f"{hid}: " + ("; ".join(held) or "no habit held"))
    for r in report.results:
        if not r.matched:
            why = r.error or (r.advice.why if r.advice is not None else "no answer")
            lines.append(f"{r.choice.ref} run {r.run}, {r.arm}: MISS ({why})")
    if report.model_calls:
        lines.append(f"Model: {report.model_calls} calls, US${report.cost_usd:.4f}.")
    return "\n".join(lines)


ARM_WORDS: Final[dict[Arm, str]] = {
    "nothing": "nothing about it",
    "choices": "its past choices",
    "habit": "only the habit Kako found",
}


async def run_next_choices(
    manager: ModelManager,
    choices: Sequence[NextChoice],
    *,
    runs: int,
    mode: str,
    at: datetime,
    progress: Callable[[NextResult], None] | None = None,
) -> NextReport:
    """Find each household's habits once, then every question in every arm, `runs` times. A failed
    call says why and counts as no match; the test goes on."""
    habits: dict[str, tuple[str, ...]] = {}
    calls = 0
    for case in dict((n.household.id, n.household) for n in choices).values():
        try:
            sought = await seek_habits(manager, manager.turn(f"next:{case.id}"), case.choices)
        except ModelError:
            habits[case.id] = ()
        else:
            calls += sought.model_calls
            habits[case.id] = tuple(w.habit.statement for w in sought.held)
    results = []
    for run in range(1, runs + 1):
        for n in choices:
            for arm in ARMS:
                about = known(arm, n.household.choices, habits[n.household.id])
                result = NextResult(n, arm, run, estimate_text_tokens(about))
                try:
                    advice = await _advise(manager, f"next:{n.ref}:{arm}:r{run}", n, about)
                except ModelError as exc:
                    result = replace(result, error=safe_error(exc))
                else:
                    calls += 1
                    result = replace(result, advice=advice)
                results.append(result)
                if progress is not None:
                    progress(result)
    return NextReport(mode, at, runs, tuple(habits.items()), tuple(results), calls)


@dataclass(frozen=True)
class NextRun:
    """The saved test, as the metrics page reads it."""

    at: datetime
    mode: str
    households: int
    runs: int
    arms: dict[Arm, Tally]
    cost_usd: Decimal


def read_next_run(path: Path = RESULTS) -> NextRun | None:
    """The saved test; None when it hasn't been run."""
    raw = load_json(path)
    if raw is None:
        return None
    where = path.name
    arms = raw.get("arms")
    if not isinstance(arms, dict) or set(arms) != set(ARMS):
        raise ResultsError(f"{where}: arms are {', '.join(ARMS)}")
    read: dict[Arm, Tally] = {}
    for arm in ARMS:
        if not isinstance(arms[arm], dict):
            raise ResultsError(f"{where}: {arm} isn't a score")
        keys = ("asked", "matched", "applies_asked", "applies_matched", "read_tokens")
        t = read[arm] = Tally(*(count_of(arms[arm], k, f"{where} ({arm})") for k in keys))
        if not (t.matched <= t.asked and t.applies_matched <= t.applies_asked <= t.asked):
            raise ResultsError(f"{where}: {arm} matched more than it was asked")
    return NextRun(
        when_of(raw, "at", where),
        text_of(raw, "mode", where),
        count_of(raw, "households", where),
        count_of(raw, "runs", where),
        read,
        number_of(raw, "cost_usd", where),
    )
