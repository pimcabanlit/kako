"""The trial of the step that reads why a family changed a plan (`data/dreaming/changes.toml`):
twelve made-up changes, eight that ask for something from now on and four only for that time.

A change is scored in code: the rule the model picked is the one written down before the first run,
or it isn't. A rule that isn't the right one counts as missed, and any rule on a one-time change as
false. It passes when every one of 3 runs gets at least 7 of the 8 right, and at most 1 of the 4
false.
"""

from __future__ import annotations

import tomllib
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from kako.agents.chat import ModelError
from kako.agents.model_manager import ModelManager
from kako.dreaming.corrections import THIS_TIME, Change, Heard
from kako.dreaming.read_change import read_change
from kako.engine.house_rules import HouseRule, Split
from kako.health import safe_error

CHANGES: Final = Path(__file__).resolve().parents[4] / "data" / "dreaming" / "changes.toml"
RESULTS: Final = CHANGES.parent / "changes-results.json"
RUNS: Final = 3
RULES: Final = 8
ONCE: Final = 4
PASS_RIGHT: Final = 7
PASS_FALSE: Final = 1
SPACE: Final = uuid.UUID("6f1f7d0e-7d0b-4c1e-9d55-6b1f0a6f2c11")  # ids that are the same every time


class ChangeSetError(Exception):
    """The set isn't as the scorer needs it."""


@dataclass(frozen=True)
class ChangeCase:
    id: str
    why: str
    change: Change
    expect: HouseRule | None  # None: only for that time


def _pesos(item: dict[str, Any], key: str, where: str) -> int:
    value = item.get(key)
    if type(value) is not int or value < 0:
        raise ChangeSetError(f"{where}: {key} is a whole number of pesos")
    return value * 100


def _case(raw: dict[str, Any], seen: set[str]) -> ChangeCase:
    cid = str(raw.get("id"))
    if cid in seen:
        raise ChangeSetError(f"{cid}: each id once")
    seen.add(cid)
    left, savings = _pesos(raw, "left", cid), _pesos(raw, "savings", cid)
    names: dict[uuid.UUID, str] = {}
    room: dict[uuid.UUID, int | None] = {}
    kako: dict[uuid.UUID, int] = {}
    theirs: dict[uuid.UUID, int] = {}
    debts, fund = set[uuid.UUID](), None
    for thing in raw.get("things") or ():
        name, kind = str(thing.get("name")), thing.get("kind")
        if kind not in ("debt", "fund", "goal"):
            raise ChangeSetError(f"{cid}: {name} is a debt, the fund or a goal")
        e = uuid.uuid5(SPACE, f"{cid} {name}")
        names[e] = name
        if kind == "fund":
            fund = e
            room[e] = _pesos(thing, "full", cid) - savings
        else:
            room[e] = _pesos(thing, "room", cid)
        if kind == "debt":
            debts.add(e)
        kako[e], theirs[e] = _pesos(thing, "kako", cid), _pesos(thing, "theirs", cid)

    def split(put: dict[uuid.UUID, int]) -> Split:
        if sum(put.values()) > left:
            raise ChangeSetError(f"{cid}: more is put somewhere than is left")
        reachable = frozenset({fund} if fund is not None else ())
        return Split(left, put, room, frozenset(debts), fund, savings, reachable)

    change = Change(str(raw["question"]), str(raw["words"]), names, split(kako), split(theirs))
    expect = raw.get("expect")
    if expect == THIS_TIME:
        return ChangeCase(cid, str(raw.get("why")), change, None)
    if not isinstance(expect, dict):
        raise ChangeSetError(f"{cid}: expect is a rule or {THIS_TIME}")
    about = [e for e, n in names.items() if n == expect.get("about")]
    rule = HouseRule(expect["kind"], _pesos(expect, "amount", cid), about[0] if about else None)
    if rule not in change.rules:
        raise ChangeSetError(f"{cid}: code doesn't list the rule it expects")
    return ChangeCase(cid, str(raw.get("why")), change, rule)


def read_change_set(path: Path = CHANGES) -> tuple[ChangeCase, ...]:
    """The changes, checked: an error names the change and what is wrong."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ChangeSetError(f"{path.name}: {exc}") from None
    seen: set[str] = set()
    cases = []
    for item in raw.get("change") or ():
        try:
            cases.append(_case(item, seen))
        except (KeyError, ValueError) as exc:
            raise ChangeSetError(f"{item.get('id')}: {exc}") from None
    if raw.get("version") != 1 or not cases:
        raise ChangeSetError("version 1, with changes")
    return tuple(cases)


@dataclass(frozen=True)
class ChangeResult:
    case: ChangeCase
    run: int
    heard: Heard | None = None
    error: str | None = None

    @property
    def rule(self) -> HouseRule | None:
        return self.heard.rule if self.heard is not None else None

    @property
    def right(self) -> bool:
        """The rule expected, or no rule on a change that was only for that time. An answer that
        never came is right about nothing."""
        return self.heard is not None and self.rule == self.case.expect

    def as_json(self) -> dict[str, Any]:
        rule = self.rule
        return {
            "id": self.case.id,
            "run": self.run,
            "expected": "rule" if self.case.expect is not None else THIS_TIME,
            "right": self.right,
            "answer": self.heard.answer if self.heard is not None else None,
            "rule": self.case.change.in_words(rule) if rule is not None else None,
            "quote": self.heard.quote if self.heard is not None else None,
            "error": self.error,
        }


@dataclass(frozen=True)
class ChangeReport:
    mode: str
    at: datetime
    runs: int
    results: tuple[ChangeResult, ...]
    model_calls: int = 0
    cost_usd: Decimal = Decimal(0)

    def tally(self, run: int) -> tuple[int, int, int, int]:
        """Rules read right, changes with a rule, one-time changes read as a rule, one-time ones."""
        mine = [r for r in self.results if r.run == run]
        rules = [r for r in mine if r.case.expect is not None]
        once = [r for r in mine if r.case.expect is None]
        return (
            sum(r.right for r in rules),
            len(rules),
            sum(r.rule is not None for r in once),
            len(once),
        )

    @property
    def tallies(self) -> tuple[tuple[int, int, int, int], ...]:
        return tuple(self.tally(n) for n in range(1, self.runs + 1))

    @property
    def whole(self) -> bool:
        return self.runs >= RUNS and all(t[1::2] == (RULES, ONCE) for t in self.tallies)

    @property
    def passed(self) -> bool:
        return (
            self.whole
            and not any(r.error for r in self.results)
            and all(t[0] >= PASS_RIGHT and t[2] <= PASS_FALSE for t in self.tallies)
        )

    def as_json(self) -> dict[str, Any]:
        names = ("right", "rules", "false", "once")
        return {
            "mode": self.mode,
            "at": self.at.isoformat(),
            "passed": self.passed,
            "runs": [dict(zip(names, t, strict=True)) for t in self.tallies],
            "model_calls": self.model_calls,
            "cost_usd": str(self.cost_usd),
            "results": [r.as_json() for r in self.results],
        }


def render_changes(report: ChangeReport) -> str:
    lines = [f"Why a family changed a plan ({report.mode})."]
    for n, (right, rules, false, once) in enumerate(report.tallies, start=1):
        lines.append(
            f"Run {n}: the right rule on {right} of {rules}; a rule on {false} of {once} that were "
            "only for that time."
        )
    if report.whole:
        lines.append(
            f"{'PASS' if report.passed else 'FAIL'} (needs {PASS_RIGHT} of {RULES} right and at "
            f"most {PASS_FALSE} of {ONCE} false, in every run)."
        )
    else:
        lines.append(f"Not scored for a pass: that needs every change, {RUNS} runs.")
    for r in report.results:
        change = r.case.change
        said = r.error or (
            change.in_words(r.rule) if r.rule else r.heard.answer if r.heard else "no answer"
        )
        lines.append(f"{r.case.id} run {r.run}: {'ok' if r.right else 'MISS'}: {said}")
        if not r.right and r.case.expect is not None:
            lines.append(f"  expected: {change.in_words(r.case.expect)}")
    if report.model_calls:
        lines.append(f"Model: {report.model_calls} calls, US${report.cost_usd:.4f}.")
    return "\n".join(lines)


async def run_changes(
    manager: ModelManager,
    cases: Sequence[ChangeCase],
    *,
    runs: int,
    mode: str,
    at: datetime,
    progress: Callable[[ChangeResult], None] | None = None,
) -> ChangeReport:
    """Every change, `runs` times, each call keyed `changes:<id>:r<n>/…`. One that fails says why
    and counts as wrong; the set goes on."""
    results = []
    calls = 0
    for run in range(1, runs + 1):
        for case in cases:
            turn = manager.turn(f"changes:{case.id}:r{run}")
            try:
                heard, more = await read_change(manager, turn, case.change)
            except ModelError as exc:
                result = ChangeResult(case, run, error=safe_error(exc))
            else:
                calls += more
                result = ChangeResult(
                    case, run, heard, None if heard is not None else "nothing usable was handed in"
                )
            results.append(result)
            if progress is not None:
                progress(result)
    return ChangeReport(mode, at, runs, tuple(results), calls)
