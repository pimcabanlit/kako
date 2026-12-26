"""Why a family changed a plan: what the model is shown, its answer checked in code, and the trial's
set and scoring, with a scripted model (docs/data-model.md, "House rules", H-3)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from kako.agents.model_manager import ModelManager, _claude_tool, chat_backend
from kako.agents.spend import MemoryLlmLog
from kako.demo.sessions import RECORDED_DIR
from kako.dreaming.corrections import (
    CANT_TELL,
    THIS_TIME,
    ChangeError,
    Heard,
    parse_heard,
    said_amounts,
)
from kako.dreaming.read_change import _reading_tool, read_change, render_change
from kako.engine.house_rules import HouseRule
from kako.evals.changes import (
    CHANGES,
    RESULTS,
    ChangeCase,
    ChangeSetError,
    read_change_set,
    render_changes,
    run_changes,
)
from tests.conftest import MakeSettings
from tests.support.models import ScriptedBackend, calls, says

CASES = read_change_set()
K01 = CASES[0]
AT = datetime(2026, 12, 26, tzinfo=UTC)


def _answer(answer: str, quote: str = "") -> Any:
    return calls(("submit_reading", {"answer": answer, "quote": quote}))


def _right(case: ChangeCase) -> Any:
    if case.expect is None:
        return _answer(THIS_TIME, case.change.words)
    return _answer(f"r{case.change.rules.index(case.expect) + 1}", case.change.words)


def _manager(make_settings: MakeSettings, script: dict[str, Any]) -> ModelManager:
    return ModelManager(make_settings(), ScriptedBackend(script), MemoryLlmLog())


# --- Amounts and answers --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "pesos"),
    [
        ("₱60,000 in the bank", {60_000}),
        ("leave us 3k, or 4,500 pesos", {3_000, 4_500}),
        ("before the 20th, in 3 months, at 10%", set()),
        ("until 2028", set()),
        ("nothing at all", set()),
    ],
)
def test_the_amounts_in_their_words(words: str, pesos: set[int]) -> None:
    assert said_amounts(words) == {p * 100 for p in pesos}


def test_an_answer_needs_words_they_said() -> None:
    rules, words = K01.change.rules, K01.change.words
    heard = parse_heard({"answer": "r1", "quote": "we want  ₱60,000 in the bank"}, words, rules)
    assert heard == Heard("rule", rules[0], "we want ₱60,000 in the bank")
    assert parse_heard({"answer": CANT_TELL, "quote": ""}, words, rules) == Heard(CANT_TELL)
    for raw in (
        {"answer": "r1", "quote": "always keep some savings"},
        {"answer": THIS_TIME, "quote": ""},
        {"answer": "r1", "quote": "the"},
        {"answer": f"r{len(rules) + 1}", "quote": words},
        {"answer": "r0", "quote": words},
        {"answer": 1, "quote": words},
    ):
        with pytest.raises(ChangeError):
            parse_heard(raw, words, rules)


def test_a_rules_amount_says_where_it_comes_from() -> None:
    fund = next(e for e, name in K01.change.names.items() if name == "Emergency fund")
    froms = {
        HouseRule("fund_first", 60_000_00): "₱60,000.00 is the amount you said.",
        HouseRule("fund_first", 150_000_00): "₱150,000.00 is what the emergency fund is filled to.",
        HouseRule("keep_free", 2_000_00): (
            "₱2,000.00 is what your version leaves with no job each month."
        ),
        HouseRule("at_least", 9_000_00, fund): (
            "₱9,000.00 a month is what your version puts into Emergency fund."
        ),
    }
    assert {r: K01.change.amount_from(r) for r in froms} == froms


# --- What the model sees --------------------------------------------------------------------------


def test_the_model_reads_both_plans_and_codes_own_sentences() -> None:
    text = render_change(K01.change, K01.change.rules)
    assert "Kako ₱15,000.00, theirs ₱0.00" in text
    assert (
        "- r1: Fill the emergency fund first, until it holds ₱60,000.00, before anything extra on "
        "the debts" in text
    )
    assert "- r2: Fill the emergency fund first, until it is full, at ₱150,000.00" in text
    [line] = [n for n in text.splitlines() if "borrow at 10%" in n]
    assert line.startswith('<data source="household">')
    assert line.endswith("</data>")
    # Nothing it is scored by is in there.
    assert K01.why not in text
    assert "k01" not in text


def test_the_tool_is_strict_on_claude() -> None:
    assert _claude_tool(_reading_tool(K01.change, K01.change.rules).spec)["strict"] is True


def test_a_made_up_quote_goes_back_once(make_settings: MakeSettings) -> None:
    script = {
        "t/change/1": _answer("r1", "we never want to borrow"),
        "t/change/2": _answer("r1", "₱60,000 in the bank"),
    }
    manager = _manager(make_settings, script)
    heard, used = asyncio.run(read_change(manager, manager.turn("t"), K01.change))
    assert heard is not None
    assert (heard.rule, used) == (K01.expect, 2)
    manager = _manager(make_settings, {"t/change/1": says("Yes.")})
    assert asyncio.run(read_change(manager, manager.turn("t"), K01.change)) == (None, 1)


# --- The set --------------------------------------------------------------------------------------


def test_the_set_has_two_of_each_kind_and_four_for_one_time() -> None:
    kinds = [c.expect.kind if c.expect else THIS_TIME for c in CASES]
    assert {k: kinds.count(k) for k in kinds} == {
        "fund_first": 2, "keep_free": 2, "at_least": 2, "at_most": 2, THIS_TIME: 4,
    }  # fmt: skip
    # Every one leaves the model a choice, so none is right by itself.
    assert all(len(c.change.rules) >= 2 for c in CASES)


def _run(make_settings: MakeSettings, wrong: dict[str, Any]) -> Any:
    script = {
        f"changes:{c.id}:r{n}/change/1": wrong.get(c.id, _right(c))
        for c in CASES
        for n in (1, 2, 3)
    }
    manager = _manager(make_settings, script)
    return asyncio.run(run_changes(manager, CASES, runs=3, mode="replay", at=AT))


def test_the_pass_mark(make_settings: MakeSettings) -> None:
    def rule(cid: str, n: int) -> Any:
        [case] = [c for c in CASES if c.id == cid]
        return _answer(f"r{n}", case.change.words)

    assert _run(make_settings, {}).tallies == ((8, 8, 0, 4),) * 3
    slip = _run(make_settings, {"k01": rule("k01", 2), "k09": rule("k09", 1)})
    assert slip.passed
    assert slip.tallies[0] == (7, 8, 1, 4)
    assert not _run(make_settings, {c: rule(c, 1) for c in ("k09", "k10")}).passed
    missed = _run(make_settings, {c: _answer(CANT_TELL) for c in ("k01", "k02")})
    assert not missed.passed
    text = render_changes(missed)
    assert "FAIL (needs 7 of 8 right" in text
    assert "k01 run 1: MISS: cant_tell" in text
    assert missed.as_json()["runs"][0] == {"right": 6, "rules": 8, "false": 0, "once": 4}


def test_an_answer_that_never_came_is_right_about_nothing(make_settings: MakeSettings) -> None:
    manager = _manager(
        make_settings,
        {"changes:k09:r1/change/1": says("Hm.")},
    )
    [k09] = [c for c in CASES if c.id == "k09"]
    report = asyncio.run(run_changes(manager, [k09], runs=1, mode="replay", at=AT))
    assert (report.results[0].right, report.whole) == (False, False)
    assert "Not scored for a pass" in render_changes(report)
    json.dumps(report.as_json())


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        ('id = "k02"', 'id = "k01"', "each id once"),
        ("theirs = 20000", "theirs = 21000", "more is put somewhere than is left"),
        ("amount = 60000", "amount = 61000", "doesn't list the rule"),
        ('expect = "this_time"\nwhy', 'expect = "never"\nwhy', "a rule or this_time"),
        ("left = 20000", 'left = "20000"', "whole number of pesos"),
        ("version = 1", "version = 2", "version 1"),
    ],
)
def test_a_broken_set_says_where(tmp_path: Path, old: str, new: str, why: str) -> None:
    text = CHANGES.read_text(encoding="utf-8")
    broken = tmp_path / "changes.toml"
    broken.write_text(text.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(ChangeSetError, match=why):
        read_change_set(broken)


def test_the_saved_result_is_what_its_recording_gives(make_settings: MakeSettings) -> None:
    """The trial on Claude, replayed with the requests Kako sends today: a prompt or a rule's
    sentence that changed since would be refused here."""
    settings = make_settings(
        model_mode="replay", recorded_responses=RECORDED_DIR / "changes.json", replay_strict=True
    )
    manager = ModelManager(settings, chat_backend(settings), MemoryLlmLog())
    saved = json.loads(RESULTS.read_text(encoding="utf-8"))
    report = asyncio.run(
        run_changes(manager, CASES, runs=3, mode="replay", at=datetime.fromisoformat(saved["at"]))
    )
    assert report.as_json()["results"] == saved["results"]
    assert report.as_json()["runs"] == saved["runs"]
    assert report.passed == saved["passed"]
