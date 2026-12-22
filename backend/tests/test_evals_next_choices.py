"""The next-choice test (`evals/next_choices.py`): the file, what each arm is told, the count."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from kako.agents.brief import HABIT_USE
from kako.agents.chat import ModelError
from kako.agents.model_manager import ModelManager
from kako.agents.spend import MemoryLlmLog
from kako.evals.habits import read_habit_set
from kako.evals.next_choices import (
    ARMS,
    NEXT_CHOICES,
    NextChoice,
    NextChoiceError,
    known,
    read_next_choices,
    read_next_run,
    render_next,
    run_next_choices,
)
from kako.evals.results import ResultsError
from tests.conftest import MakeSettings
from tests.support.models import ScriptedBackend, calls

CASES = read_habit_set()
AT = datetime(2026, 12, 22, tzinfo=UTC)


def _h01() -> tuple[NextChoice, ...]:
    return tuple(n for n in read_next_choices(CASES) if n.household.id == "h01")


def test_every_habit_household_has_one_choice_where_it_applies_and_one_where_not() -> None:
    choices = read_next_choices(CASES)
    assert len(choices) == 20
    assert {n.household.id for n in choices} == {c.id for c in CASES if c.kind == "habit"}
    # Always the same side would score well without knowing anything.
    assert 5 <= sum(n.chosen == 1 for n in choices) <= 15
    for n in choices:
        # The household's reason is never in the question, and no known choice is asked again.
        assert n.question not in {c.question for c in n.household.choices}


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [
        ("applies = false", "applies = true", "h01: one choice where the habit applies"),
        ("chosen = 2", "chosen = 3", "h01:n1: chosen is an option's number"),
        ("on = 2026-11-14", "on = 2026-01-14", "after the household's last known choice"),
        ('household = "h01"', 'household = "h04"', "for a habit household"),
        ("version = 1", "version = 2", "version must be 1"),
    ],
)
def test_a_broken_file_says_what(tmp_path: Path, old: str, new: str, error: str) -> None:
    path = tmp_path / "next.toml"
    path.write_text(NEXT_CHOICES.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")
    with pytest.raises(NextChoiceError, match=error):
        read_next_choices(CASES, path)


def _script(advice: dict[str, Any], *, found: bool = True) -> dict[str, Any]:
    quotes = {
        "c1": "Mika's enrolment fees are due soon",
        "c3": "Lola's cataract operation is next month",
        "c5": "The baptism is coming",
    }
    habit = {
        "when": "a family cost is coming",
        "does": "keeps the cash",
        "evidence": [{"choice": c, "quote": q} for c, q in quotes.items()],
    }
    readings = [
        {"habit": "h1", "choice": f"c{n}", "applied": "yes" if n % 2 else "no", "did": "yes"}
        for n in range(1, 7)
    ]
    checked = calls(("submit_readings", {"readings": readings}))
    return {
        "next:h01/find/1": calls(("submit_habits", {"habits": [habit] if found else []})),
        "next:h01/check#1/1": checked,
        "next:h01/check#2/1": checked,
        **advice,
    }


def _manager(make_settings: MakeSettings, script: dict[str, Any]) -> tuple[Any, ScriptedBackend]:
    backend = ScriptedBackend(script)
    settings = make_settings(model_strong="kako-strong", model_fast="kako-fast")
    return ModelManager(settings, backend, MemoryLlmLog()), backend


def _advice(option: int) -> Any:
    return calls(("submit_advice", {"option": option, "why": "It fits."}))


async def test_each_arm_is_told_only_its_own_and_code_counts(
    make_settings: MakeSettings, tmp_path: Path
) -> None:
    # The household chose 2 (savings, a reunion is coming) then 1 (the card, nothing is).
    picks = {"nothing": (1, 1), "choices": (2, 2), "habit": (2, 1)}
    advice = {
        f"next:h01:n{n}:{arm}:r1/advise/1": _advice(picks[arm][n - 1])
        for arm in ARMS
        for n in (1, 2)
    }
    manager, backend = _manager(make_settings, _script(advice))
    report = await run_next_choices(manager, _h01(), runs=1, mode="record", at=AT)
    tallies = {arm: report.tally(arm) for arm in ARMS}
    assert {a: (t.matched, t.asked, t.applies_matched) for a, t in tallies.items()} == {
        "nothing": (1, 2, 0),
        "choices": (1, 2, 1),
        "habit": (2, 2, 1),
    }
    assert tallies["habit"].read_tokens < tallies["choices"].read_tokens
    habit = "When a family cost is coming, the household keeps the cash."
    assert report.habits == (("h01", (habit,)),)
    assert report.model_calls == 9

    sent = {
        key: "\n".join(m.content for m in request.messages if m.content)
        for key, _, request in backend.requests
        if key.startswith("next:h01:")
    }
    assert len(sent) == 6
    for key, text in sent.items():
        assert (habit in text and HABIT_USE in text) is (":habit:" in key)
        assert ("Lola's cataract operation" in text) is (":choices:" in key)

    assert "Knowing only the habit Kako found: 2 of 2 recommendations match" in render_next(report)
    path = tmp_path / "saved.json"
    path.write_text(json.dumps(report.as_json()), encoding="utf-8")
    saved = read_next_run(path)
    assert saved is not None
    assert (saved.households, saved.runs, saved.arms) == (1, 1, tallies)


async def test_no_habit_found_advises_with_nothing_and_a_failed_call_is_no_match(
    make_settings: MakeSettings,
) -> None:
    advice: dict[str, Any] = {
        f"next:h01:n{n}:{arm}:r1/advise/1": _advice(1) for arm in ARMS for n in (1, 2)
    }
    advice["next:h01:n1:nothing:r1/advise/1"] = ModelError("no")
    manager, backend = _manager(make_settings, _script(advice, found=False))
    report = await run_next_choices(manager, _h01(), runs=1, mode="record", at=AT)
    assert report.habits == (("h01", ()),)
    first = report.results[0]
    assert (first.arm, first.matched) == ("nothing", False)
    assert first.error
    (system,) = [
        r.messages[0].content for k, _, r in backend.requests if k.startswith("next:h01:n1:habit:")
    ]
    assert "Nothing is known about this household." in system
    assert known("habit", (), ()) == known("nothing", (), ())


def test_a_broken_saved_run_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "saved.json"
    assert read_next_run(path) is None
    score = {
        "asked": 2,
        "matched": 3,
        "applies_asked": 1,
        "applies_matched": 1,
        "read_tokens": 9,
    }
    path.write_text(json.dumps({"arms": dict.fromkeys(ARMS, score)}), encoding="utf-8")
    with pytest.raises(ResultsError, match="matched more than it was asked"):
        read_next_run(path)
    path.write_text(json.dumps({"arms": {"habit": score}}), encoding="utf-8")
    with pytest.raises(ResultsError, match="arms are"):
        read_next_run(path)
