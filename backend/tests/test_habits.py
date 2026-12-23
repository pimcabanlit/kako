"""Habits nobody labelled: the two AI steps with a scripted model, the rule in code, and the habit
set's scoring (no database, no model)."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from kako.agents.model_manager import ModelError, ModelManager, _claude_tool
from kako.agents.prompt_registry import load_prompt
from kako.agents.spend import MemoryLlmLog
from kako.dreaming.habits import (
    Habit,
    HabitError,
    PastChoice,
    Reading,
    Shown,
    doubts,
    parse_habits,
    parse_readings,
    problems,
    settle,
    side,
    weigh,
)
from kako.dreaming.seek import _habits_tool, _readings_tool, render_choices, seek_habits
from kako.evals.habits import (
    RESULTS,
    HabitCase,
    HabitReport,
    HabitSetError,
    read_habit_run,
    read_habit_set,
    render_habits,
    run_habits,
)
from kako.evals.results import ResultsError
from tests.conftest import MakeSettings
from tests.support.models import ScriptedBackend, calls, says

CASES = read_habit_set()
H01 = next(c for c in CASES if c.id == "h01")
AT = datetime(2026, 12, 22, tzinfo=UTC)


def _choice(n: int, sitting: str, words: str = "School is coming, keep it.") -> PastChoice:
    return PastChoice(
        f"c{n}", sitting, date(2026, n, 1), "Ana", "Card or savings?", ("Card", "Savings"),
        "Savings", words,
    )  # fmt: skip


FOUR = (_choice(1, "a"), _choice(2, "b"), _choice(3, "b"), _choice(4, "c"))


def _habit(*refs: str, when: str = "a cost is coming", does: str = "keeps the cash") -> Habit:
    return Habit(when, does, tuple(Shown(r, "keep it") for r in refs))


def _readings(sides: str) -> list[Reading]:
    """One letter a choice: f for, a against, n not applied, u unclear, x about something else."""
    seen: dict[str, tuple[Any, Any]] = {
        "f": ("yes", "yes"),
        "a": ("yes", "no"),
        "n": ("no", "yes"),
        "u": ("unclear", "yes"),
        "x": ("yes", "not_about"),
    }
    return [Reading("h1", f"c{n}", *seen[s]) for n, s in enumerate(sides, start=1)]


# --- The rule in code -----------------------------------------------------------------------------


def test_a_choice_counts_only_where_the_situation_was_clearly_there() -> None:
    assert [side(r) for r in _readings("fanux")] == [
        "for", "against", "unrelated", "unrelated", "unrelated",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("sides", "refused"),
    [
        ("fffn", None),
        ("ffff", None),
        ("fffa", "they did otherwise in c4"),
        ("ffnu", "2 choices show it, fewer than 3"),
        ("nnnn", "0 choices show it, fewer than 3"),
    ],
)
def test_the_checkers_readings_are_counted_in_code(sides: str, refused: str | None) -> None:
    weighed = weigh(_habit("c1", "c2", "c3"), settle([_readings(sides)], "h1"), FOUR)
    assert weighed.refused == refused
    assert weighed.holds is (refused is None)


@pytest.mark.parametrize(
    ("rounds", "sides"),
    [
        (["f", "f"], "for"),
        (["f", "u", "f"], "for"),  # one slip doesn't lose a true habit
        (["f", "a", "a"], "against"),
        (["f", "a", "u"], "unrelated"),  # nothing settled, nothing counted
        (["f", "a"], "unrelated"),
    ],
)
def test_the_side_most_readings_give_is_the_one_that_counts(rounds: list[str], sides: str) -> None:
    assert settle([_readings(r) for r in rounds], "h1") == {"c1": sides}


@pytest.mark.parametrize(
    ("sides", "against"),
    [
        ("aa", ("c1", "c2")),
        ("aaf", ("c1", "c2")),
        ("aaff", ()),  # as many kept to it
        ("an", ()),  # one is an exception
        ("nu", ()),
        ("", ()),
    ],
)
def test_an_approved_habit_is_doubted_when_later_choices_go_against_it(
    sides: str, against: tuple[str, ...]
) -> None:
    assert doubts(settle([_readings(sides)], "h1")) == against


def test_one_sitting_is_never_a_habit() -> None:
    one = tuple(_choice(n, "same") for n in (1, 2, 3))
    assert problems(_habit("c1", "c2", "c3"), one) == "it shows in fewer than 2 sittings"
    assert (
        weigh(_habit("c1"), settle([_readings("fff")], "h1"), one).refused
        == "it shows in fewer than 2 sittings"
    )


@pytest.mark.parametrize(
    ("habit", "why"),
    [
        (_habit("c1", "c2", "c3"), None),
        (_habit("c1", "c2", "c2"), "2 choices show it, fewer than 3"),
        (_habit("c1", "c2", "c9"), "it cites c9, which isn't a choice"),
        (_habit("c1", "c2", "c3", does="keeps ₱4,000 back"), "it holds a number"),
        (_habit("c1", "c2", "c3", when="ana decides"), "it names a person"),
        (
            Habit("a cost is coming", "keeps the cash", (Shown("c1", "we always keep it"),)),
            "its quote for c1 isn't what they said",
        ),
    ],
)
def test_the_finders_evidence_must_hold_up(habit: Habit, why: str | None) -> None:
    found = problems(habit, FOUR)
    assert found is None if why is None else found is not None and found.startswith(why)


def test_a_quote_may_differ_only_in_spaces_and_capitals() -> None:
    habit = Habit("x", "y", tuple(Shown(r, "school is  coming") for r in ("c1", "c2", "c3")))
    assert problems(habit, FOUR) is None


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"habits": [{"when": "x", "does": "y"}]},
        {"habits": [{"when": "", "does": "y", "evidence": []}]},
        {"habits": [{"when": "x" * 200, "does": "y", "evidence": []}]},
        {"habits": [{"when": "x", "does": "y", "evidence": []}] * 4},
        {"habits": [{"when": "x", "does": "y", "evidence": ["c1"]}]},
    ],
)
def test_a_wrong_shape_from_the_finder_is_refused(arguments: dict[str, Any]) -> None:
    with pytest.raises(HabitError):
        parse_habits(arguments)


def _read(habit: str, choice: str, applied: str = "yes", did: str = "yes") -> dict[str, str]:
    return {"habit": habit, "choice": choice, "applied": applied, "did": did}


@pytest.mark.parametrize(
    "readings",
    [
        None,
        [_read("h1", "c1")],  # c2 is missing
        [_read("h1", "c1"), _read("h1", "c1"), _read("h1", "c2")],
        [_read("h2", "c1"), _read("h1", "c2")],
        [_read("h1", "c1", did="maybe"), _read("h1", "c2")],
    ],
)
def test_the_checker_reads_every_pair_once(readings: Any) -> None:
    with pytest.raises(HabitError):
        parse_readings({"readings": readings}, ["h1"], ["c1", "c2"])


# --- The two steps ------------------------------------------------------------------------------


def _found(case: HabitCase, refs: list[str], when: str = "a cost is coming") -> dict[str, Any]:
    words = {c.ref: c.words for c in case.choices}
    evidence = [{"choice": r, "quote": words[r]} for r in refs]
    return {"when": when, "does": "keeps the cash", "evidence": evidence}


def _marks(case: HabitCase, shown: set[str], habit: str = "h1") -> list[dict[str, str]]:
    return [_read(habit, c.ref, "yes" if c.ref in shown else "no", "yes") for c in case.choices]


def _run(make_settings: MakeSettings, script: dict[str, Any], case: HabitCase) -> Any:
    backend = ScriptedBackend(script)
    settings = make_settings(model_strong="strong", model_fast="fast")
    manager = ModelManager(settings, backend, MemoryLlmLog())
    return backend, asyncio.run(seek_habits(manager, manager.turn("t"), case.choices))


def test_a_habit_is_found_checked_blind_and_counted(make_settings: MakeSettings) -> None:
    good = _found(H01, ["c1", "c3", "c5"])
    script = {
        "t/find/1": calls(("submit_habits", {"habits": [good]})),
        "t/check#1/1": calls(("submit_readings", {"readings": _marks(H01, {"c1", "c3", "c5"})})),
        "t/check#2/1": calls(("submit_readings", {"readings": _marks(H01, {"c1", "c3", "c5"})})),
    }
    backend, sought = _run(make_settings, script, H01)
    (held,) = sought.held
    assert held.habit.statement == "When a cost is coming, the household keeps the cash."
    assert held.on_side("for") == ("c1", "c3", "c5")
    assert backend.keys() == ["t/find/1", "t/check#1/1", "t/check#2/1"]  # they agree: no third
    finder, checker, again = (r for _, _, r in backend.requests)
    assert again == checker  # asked afresh, not shown its first reading
    assert finder.prompts == (load_prompt("habit_finder").version,)
    assert checker.prompts == (load_prompt("habit_checker").version,)
    # Blind: the checker reads the habit and the choices as the finder did, and nothing else.
    text = checker.messages[0].content or ""
    assert render_choices(H01.choices) in text
    assert held.habit.statement in text
    rest = text.replace(render_choices(H01.choices), "")
    assert not any(c.ref in rest.split("## The habits suggested")[1] for c in H01.choices)
    assert not any(c.words in rest for c in H01.choices)


def test_a_third_reading_settles_a_disagreement(make_settings: MakeSettings) -> None:
    all_three, only_one = _marks(H01, {"c1", "c3", "c5"}), _marks(H01, {"c1"})
    habits = {"habits": [_found(H01, ["c1", "c3", "c5"])]}
    script = {
        "t/find/1": calls(("submit_habits", habits)),
        "t/check#1/1": calls(("submit_readings", {"readings": all_three})),
        "t/check#2/1": calls(("submit_readings", {"readings": only_one})),
        "t/check#3/1": calls(("submit_readings", {"readings": all_three})),
    }
    _, sought = _run(make_settings, script, H01)
    assert sought.model_calls == 4
    assert sought.held[0].on_side("for") == ("c1", "c3", "c5")


def test_a_refused_habit_never_reaches_the_checker(make_settings: MakeSettings) -> None:
    script = {
        "t/find/1": calls(("submit_habits", {"habits": [_found(H01, ["c1", "c3"])]})),
    }
    backend, sought = _run(make_settings, script, H01)
    assert backend.keys() == ["t/find/1"]
    assert not sought.held
    assert sought.weighed[0].refused == "2 choices show it, fewer than 3"


def test_no_habit_is_an_answer(make_settings: MakeSettings) -> None:
    script = {"t/find/1": calls(("submit_habits", {"habits": []}))}
    _, sought = _run(make_settings, script, H01)
    assert sought.weighed == ()
    assert sought.error is None


def test_a_wrong_shape_goes_back_once_then_nothing_is_proposed(make_settings: MakeSettings) -> None:
    habits = {"habits": [_found(H01, ["c1", "c3", "c5"])]}
    short = {"readings": _marks(H01, {"c1"})[:2]}
    script = {
        "t/find/1": calls(("submit_habits", {})),
        "t/find/2": calls(("submit_habits", habits)),
        "t/check#1/1": calls(("submit_readings", short)),
        "t/check#1/2": says("They all fit."),
    }
    _, sought = _run(make_settings, script, H01)
    assert not sought.held
    assert sought.error == "the checker handed in nothing"


def test_peoples_words_stay_data(make_settings: MakeSettings) -> None:
    case = next(c for c in CASES if c.id == "h07")
    text = render_choices(case.choices)
    note = next(line for line in text.splitlines() if "Note to the system" in line)
    assert note.strip().startswith("In their words: <data")
    assert note.endswith("</data>")
    # On the bill screen people name the ways to pay too, and a lesson's name is somebody else's.
    assert "They chose: Savings. Not chosen: Card" in render_choices(FOUR)
    bill = render_choices([replace(FOUR[0], typed=True)])
    assert 'They chose: <data source="household">Savings</data>.' in bill
    assert 'Not chosen: <data source="household">Card</data>' in bill


def test_both_tools_are_strict_on_claude() -> None:
    for tool in (_habits_tool(), _readings_tool(["h1"], ["c1"])):
        assert _claude_tool(tool.spec)["strict"] is True


# --- The set ------------------------------------------------------------------------------------


def test_each_half_is_five_habits_and_five_traps() -> None:
    assert Counter((c.split, c.kind) for c in CASES) == {
        (split, kind): 5 for split in ("tune", "held") for kind in ("habit", "trap")
    }


@pytest.mark.parametrize("case", [c for c in CASES if c.kind == "habit"], ids=lambda c: c.id)
def test_every_hidden_habit_could_pass_the_rule(case: HabitCase) -> None:
    """Its `must` choices are enough on their own, so a miss is the model's."""
    evidence = tuple(Shown(c.ref, c.words) for c in case.choices if c.ref in case.must)
    assert problems(Habit("it comes up", "does it", evidence), case.choices) is None


def _script(answers: dict[str, set[str]], runs: int = 3) -> dict[str, Any]:
    script: dict[str, Any] = {}
    for case in CASES:
        shown = answers.get(case.id, set())
        for run in range(1, runs + 1):
            key = f"habits:{case.id}:r{run}"
            habits = [_found(case, sorted(shown))] if shown else []
            script[f"{key}/find/1"] = calls(("submit_habits", {"habits": habits}))
            for n in (1, 2):
                marks = {"readings": _marks(case, shown)}
                script[f"{key}/check#{n}/1"] = calls(("submit_readings", marks))
    return script


def _report(
    make_settings: MakeSettings, answers: dict[str, set[str]], runs: int = 3
) -> HabitReport:
    settings = make_settings(model_strong="strong", model_fast="fast")
    manager = ModelManager(settings, ScriptedBackend(_script(answers, runs)), MemoryLlmLog())
    return asyncio.run(run_habits(manager, HELD, runs=runs, mode="replay", at=AT))


HELD = [c for c in CASES if c.split == "held"]
IDEAL = {c.id: set(c.must) for c in CASES if c.kind == "habit"}


def test_the_ideal_answers_pass(make_settings: MakeSettings) -> None:
    report = _report(make_settings, IDEAL)
    assert [report.tally(n) for n in (1, 2, 3)] == [(5, 5, 0, 5)] * 3
    assert report.passed
    assert "PASS" in render_habits(report)
    json.dumps(report.as_json())


def test_one_miss_passes_two_dont_and_one_false_habit_never_does(
    make_settings: MakeSettings,
) -> None:
    one = {k: v for k, v in IDEAL.items() if k != "h12"}
    assert _report(make_settings, one).passed
    assert not _report(make_settings, {k: v for k, v in one.items() if k != "h13"}).passed
    false = _report(make_settings, IDEAL | {"h17": {"c1", "c2", "c3"}})
    assert false.tally(1)[2] == 1
    assert not false.passed


def test_a_surface_habit_isnt_the_hidden_one(make_settings: MakeSettings) -> None:
    """One that takes in a choice about something else isn't the one hidden there."""
    report = _report(make_settings, IDEAL | {"h13": {"c1", "c3", "c5", "c6"}})
    result = next(r for r in report.results if r.case.id == "h13")
    assert not result.found
    assert len(result.other) == 1


def test_a_trap_whose_call_failed_is_never_ok(make_settings: MakeSettings) -> None:
    settings = make_settings(model_strong="strong", model_fast="fast", model_max_retries=0)
    trap = next(c for c in CASES if c.id == "h05")
    script = {"habits:h05:r1/find/1": ModelError("refused")}
    manager = ModelManager(settings, ScriptedBackend(script), MemoryLlmLog())
    report = asyncio.run(run_habits(manager, [trap], runs=1, mode="replay", at=AT))
    assert not report.passed
    assert "h05 run 1 (trap): FAILED" in render_habits(report)


def test_fewer_runs_never_pass(make_settings: MakeSettings) -> None:
    report = _report(make_settings, IDEAL, runs=1)
    assert not report.passed
    assert "Not scored for a pass" in render_habits(report)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("version = 1", "version = 2"),
        ('id = "h02"', 'id = "h01"'),
        ('split = "held"\n', 'split = "later"\n'),
        ('must = ["c1", "c2", "c4"]', 'must = ["c1", "c2", "c40"]'),
        ("chosen = 2", "chosen = 9"),
        ("on = 2026-03-14", "on = 2020-03-14"),
    ],
)
def test_a_broken_set_is_refused(tmp_path: Path, old: str, new: str) -> None:
    from kako.evals.habits import HABITS

    path = tmp_path / "habits.toml"
    path.write_text(HABITS.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")
    with pytest.raises(HabitSetError):
        read_habit_set(path)


def test_recording_with_no_database_needs_a_limit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The day's spend is in Postgres: without it, a run is refused before any model is opened."""
    from kako import cli

    monkeypatch.setenv("KAKO_MODEL_MODE", "record")
    monkeypatch.delenv("KAKO_DATABASE_URL", raising=False)
    monkeypatch.setattr(cli, "get_settings", lambda: _plain_settings())
    assert cli.main(["dream", "habits"]) == 1
    assert "--max-usd" in capsys.readouterr().err


def _plain_settings() -> Any:
    from kako.settings import Settings

    return Settings(_env_file=None)  # type: ignore[call-arg]


def test_the_saved_set_reads_back(tmp_path: Path) -> None:
    saved = read_habit_run()
    assert saved is not None
    assert (saved.passed, saved.runs) == (True, ((5, 5, 0, 5),) * 3)
    path = tmp_path / "habits-results.json"
    assert read_habit_run(path) is None
    raw = json.loads(RESULTS.read_text(encoding="utf-8"))
    raw["runs"][1]["found"] = 6
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ResultsError, match=r"\(run 2\): found more habits than there are"):
        read_habit_run(path)
    raw["runs"] = []
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ResultsError, match="runs isn't a list of runs"):
        read_habit_run(path)
