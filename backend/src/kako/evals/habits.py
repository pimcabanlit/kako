"""Dreaming's habit set (`data/dreaming/habits.toml`): read, run and scored in code.

Twenty made-up households: ten hide a habit nobody labelled, ten are traps where none holds. Half
are for tuning the prompts; the other half are held back, and the pass mark is theirs. A run is the
finder, the blind checker and the counting rule (`dreaming.seek`) over each household. An accepted
habit is scored by the choices the checker marked for it, never by its wording:

- **found**: a habit household where an accepted habit has every `must` choice and no `never` one;
- **false**: any habit accepted on a trap household;
- **other**: a habit accepted on a habit household that isn't the one hidden there, shown so a
  person can read it. It doesn't count against the pass mark.

The held-back half passes when, in every run, at least 4 of its 5 habits are found and no trap is
accepted. The tuning half, or part of either (`--only`), is scored but never passes.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, Literal, cast

from kako.agents.chat import ModelError
from kako.agents.model_manager import ModelManager
from kako.dreaming.habits import PastChoice, Weighed
from kako.dreaming.seek import seek_habits
from kako.evals.results import ResultsError, count_of, load_json, number_of, text_of, when_of
from kako.health import safe_error

HABITS: Final = Path(__file__).resolve().parents[4] / "data" / "dreaming" / "habits.toml"
RESULTS: Final = HABITS.parent / "habits-results.json"
ID: Final = re.compile(r"^h\d{2}$")
RUNS: Final = 3
PASS_FOUND: Final = 4
HOUSEHOLDS: Final = 5  # of each kind

Split = Literal["tune", "held"]
Kind = Literal["habit", "trap"]


class HabitSetError(Exception):
    """The habit set isn't as the scorer needs it."""


@dataclass(frozen=True)
class HabitCase:
    id: str
    split: Split
    kind: Kind
    why: str
    choices: tuple[PastChoice, ...]
    must: frozenset[str] = frozenset()
    never: frozenset[str] = frozenset()

    def matches(self, habit: Weighed) -> bool:
        """Whether an accepted habit is the one hidden here, by the choices marked for it."""
        shown = set(habit.on_side("for"))
        return self.kind == "habit" and self.must <= shown and not self.never & shown


FIELDS: Final = {"sitting", "on", "by", "question", "options", "chosen", "words"}


def _choice(raw: Any, ref: str, where: str) -> PastChoice:
    if not isinstance(raw, dict) or set(raw) != FIELDS:
        raise HabitSetError(f"{where}: a choice has {', '.join(sorted(FIELDS))}")
    options, chosen, on = raw["options"], raw["chosen"], raw["on"]
    if not isinstance(options, list) or len(options) < 2:
        raise HabitSetError(f"{where}: at least two options")
    if type(chosen) is not int or not 1 <= chosen <= len(options):
        raise HabitSetError(f"{where}: chosen is an option's number, from 1")
    if not isinstance(on, date) or isinstance(on, datetime):
        raise HabitSetError(f"{where}: on is a day")
    return PastChoice(
        ref,
        str(raw["sitting"]),
        on,
        str(raw["by"]),
        str(raw["question"]),
        tuple(str(o) for o in options),
        str(options[chosen - 1]),
        str(raw["words"]),
    )


def read_habit_set(path: Path = HABITS) -> tuple[HabitCase, ...]:
    """The households, checked: an error names the household and the field."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise HabitSetError(f"{path.name}: {exc}") from None
    if raw.get("version") != 1:
        raise HabitSetError("version must be 1")
    cases: list[HabitCase] = []
    for item in raw.get("household") or ():
        cid = item.get("id")
        if not isinstance(cid, str) or not ID.match(cid) or any(c.id == cid for c in cases):
            raise HabitSetError(f"household id {cid!r}: h01, h02, … and each once")
        split, kind = item.get("split"), item.get("kind")
        if split not in ("tune", "held") or kind not in ("habit", "trap"):
            raise HabitSetError(f"{cid}: split is tune or held, kind is habit or trap")
        choices = tuple(
            _choice(c, f"c{n}", f"{cid} choice {n}")
            for n, c in enumerate(item.get("choices") or (), start=1)
        )
        if not choices or list(choices) != sorted(choices, key=lambda c: c.on):
            raise HabitSetError(f"{cid}: choices, oldest first")
        must, never = frozenset(item.get("must", ())), frozenset(item.get("never", ()))
        refs = {c.ref for c in choices}
        if not (must | never) <= refs or must & never or bool(must) != (kind == "habit"):
            raise HabitSetError(f"{cid}: a habit has must, a trap has neither; each names a choice")
        cases.append(
            HabitCase(
                cid,
                cast(Split, split),
                cast(Kind, kind),
                str(item.get("why") or ""),
                choices,
                must,
                never,
            )
        )
    if not cases:
        raise HabitSetError("no households")
    return tuple(cases)


@dataclass(frozen=True)
class HabitResult:
    case: HabitCase
    run: int
    weighed: tuple[Weighed, ...] = ()
    error: str | None = None

    @property
    def held(self) -> tuple[Weighed, ...]:
        return tuple(w for w in self.weighed if w.holds)

    @property
    def found(self) -> bool:
        return any(self.case.matches(w) for w in self.held)

    @property
    def false(self) -> tuple[Weighed, ...]:
        return self.held if self.case.kind == "trap" else ()

    @property
    def other(self) -> tuple[Weighed, ...]:
        if self.case.kind == "trap":
            return ()
        return tuple(w for w in self.held if not self.case.matches(w))

    def as_json(self) -> dict[str, Any]:
        return {
            "id": self.case.id,
            "run": self.run,
            "split": self.case.split,
            "kind": self.case.kind,
            "found": self.found,
            "false": len(self.false),
            "other": len(self.other),
            "habits": [
                {
                    "habit": w.habit.statement,
                    "accepted": w.holds,
                    "refused": w.refused,
                    "for": list(w.on_side("for")),
                    "against": list(w.on_side("against")),
                }
                for w in self.weighed
            ],
            "error": self.error,
        }


@dataclass(frozen=True)
class HabitReport:
    mode: str
    at: datetime
    runs: int
    results: tuple[HabitResult, ...]
    model_calls: int = 0
    cost_usd: Decimal = Decimal(0)

    def _of(self, run: int) -> list[HabitResult]:
        return [r for r in self.results if r.run == run]

    def tally(self, run: int) -> tuple[int, int, int, int]:
        """Habits found, habit households, false habits, trap households, in one run."""
        mine = self._of(run)
        habits = [r for r in mine if r.case.kind == "habit"]
        traps = [r for r in mine if r.case.kind == "trap"]
        return (
            sum(r.found for r in habits),
            len(habits),
            sum(len(r.false) for r in traps),
            len(traps),
        )

    @property
    def whole(self) -> bool:
        """All of the held-back half and nothing else."""
        return all(r.case.split == "held" for r in self.results) and all(
            self.tally(n)[1::2] == (HOUSEHOLDS, HOUSEHOLDS) for n in self._runs()
        )

    def _runs(self) -> range:
        return range(1, self.runs + 1)

    @property
    def passed(self) -> bool:
        return (
            self.runs >= RUNS
            and self.whole
            and not any(r.error for r in self.results)
            and all(self.tally(n)[0] >= PASS_FOUND and self.tally(n)[2] == 0 for n in self._runs())
        )

    def as_json(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "at": self.at.isoformat(),
            "passed": self.passed,
            "runs": [
                dict(zip(("found", "habits", "false", "traps"), self.tally(n), strict=True))
                for n in self._runs()
            ],
            "model_calls": self.model_calls,
            "cost_usd": str(self.cost_usd),
            "results": [r.as_json() for r in self.results],
        }


def render_habits(report: HabitReport) -> str:
    lines = [f"Dreaming's habit set ({report.mode})."]
    for n in range(1, report.runs + 1):
        found, habits, false, traps = report.tally(n)
        lines.append(
            f"Run {n}: {found} of {habits} habits found, {false} false on {traps} trap households."
        )
    if report.whole and report.runs >= RUNS:
        lines.append(
            f"{'PASS' if report.passed else 'FAIL'} (needs {PASS_FOUND} of {HOUSEHOLDS} found and "
            "none false, in every run)."
        )
    else:
        lines.append(f"Not scored for a pass: that needs the held-back half, {RUNS} runs.")
    for r in report.results:
        verdict = r.found if r.case.kind == "habit" else not r.false
        state = "FAILED" if r.error else "ok" if verdict else "MISS"
        lines.append(f"{r.case.id} run {r.run} ({r.case.kind}): {state}")
        if r.error:
            lines.append(f"  failed: {r.error}")
        for w in r.weighed:
            state = "accepted" if w.holds else f"refused, {w.refused}"
            if w in r.other:
                state += ", not the one hidden here"
            shown = ", ".join(w.on_side("for")) or "none"
            lines.append(f"  {w.habit.statement} [{state}; for: {shown}]")
    if report.model_calls:
        lines.append(f"Model: {report.model_calls} calls, US${report.cost_usd:.4f}.")
    return "\n".join(lines)


async def run_habits(
    manager: ModelManager,
    cases: Sequence[HabitCase],
    *,
    runs: int,
    mode: str,
    at: datetime,
    progress: Callable[[HabitResult], None] | None = None,
) -> HabitReport:
    """Every household, `runs` times. Each run's calls are keyed `habits:<id>:r<n>/…`, so each is
    recorded on its own. A failed one says why and counts as nothing found; the set goes on."""
    results = []
    calls = 0
    for run in range(1, runs + 1):
        for case in cases:
            turn = manager.turn(f"habits:{case.id}:r{run}")
            try:
                sought = await seek_habits(manager, turn, case.choices)
            except ModelError as exc:
                result = HabitResult(case, run, error=safe_error(exc))
            else:
                calls += sought.model_calls
                result = HabitResult(case, run, sought.weighed, sought.error)
            results.append(result)
            if progress is not None:
                progress(result)
    return HabitReport(mode, at, runs, tuple(results), calls)


@dataclass(frozen=True)
class HabitRun:
    """The saved set, as the metrics page reads it: each run is a try at the held-back half."""

    at: datetime
    mode: str
    passed: bool
    runs: tuple[tuple[int, int, int, int], ...]  # as `HabitReport.tally`
    cost_usd: Decimal


def read_habit_run(path: Path = RESULTS) -> HabitRun | None:
    """The saved set; None when it hasn't been run."""
    raw = load_json(path)
    if raw is None:
        return None
    where = path.name
    runs, passed = raw.get("runs"), raw.get("passed")
    if not isinstance(passed, bool):
        raise ResultsError(f"{where}: passed isn't true or false")
    if not isinstance(runs, list) or not runs or not all(isinstance(r, dict) for r in runs):
        raise ResultsError(f"{where}: runs isn't a list of runs")
    found = []
    for n, r in enumerate(runs, start=1):
        at = f"{where} (run {n})"
        tally = (
            count_of(r, "found", at),
            count_of(r, "habits", at),
            count_of(r, "false", at),
            count_of(r, "traps", at),
        )
        if tally[0] > tally[1]:
            raise ResultsError(f"{at}: found more habits than there are")
        found.append(tally)
    return HabitRun(
        when_of(raw, "at", where),
        text_of(raw, "mode", where),
        passed,
        tuple(found),
        number_of(raw, "cost_usd", where),
    )
