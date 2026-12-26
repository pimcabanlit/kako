"""The one table of results: written from the saved files, misses included, never out of date."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from kako.cli import main
from kako.evals import table
from kako.evals.results import TEST_SET_RESULTS, ResultsError


@pytest.fixture(scope="module")
def rows() -> dict[str, table.Measure]:
    return {m.id: m for m in table.measures()}


def _saved(name: str) -> dict[str, Any]:
    raw: dict[str, Any] = json.loads((TEST_SET_RESULTS / name).read_text(encoding="utf-8"))
    return raw


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The saved test-set results somewhere they can be changed."""
    here = tmp_path / "results"
    shutil.copytree(TEST_SET_RESULTS, here)
    monkeypatch.setattr(table, "TEST_SET_RESULTS", here)
    return here


def _change(folder: Path, name: str, raw: dict[str, Any]) -> None:
    (folder / name).write_text(json.dumps(raw), encoding="utf-8")


def test_the_page_and_the_readme_say_what_the_results_do(rows: dict[str, table.Measure]) -> None:
    """Change a result, or type a number into either page, and this fails."""
    assert table.out_of_date(tuple(rows.values())) == ()


def test_every_failed_check_is_listed() -> None:
    page = table.PAGE.read_text(encoding="utf-8")
    for name in ("specialists", "conversations-specialists", "open-questions-specialists"):
        raw = _saved(f"{name}.json")
        failed = [
            (one["id"], check["name"])
            for one in raw["results"]
            for turn in one.get("turns") or [one]
            for check in turn["checks"]
            if not check["passed"]
        ]
        assert len(failed) == raw["checks_total"] - raw["checks_passed"]
        for where, check in failed:
            assert any(
                line.startswith(f"- {where}") and check in line for line in page.splitlines()
            )


def test_a_worse_run_shows_worse(folder: Path) -> None:
    raw = _saved("open-questions-specialists.json")
    turn = next(t for one in raw["results"] for t in one["turns"] if t["checks"])
    check = turn["checks"][0]
    assert check["passed"]
    check["passed"], check["detail"] = False, "made up for this test"
    raw["checks_passed"] -= 1
    _change(folder, "open-questions-specialists.json", raw)
    row = next(m for m in table.measures() if m.id == "everyday")
    assert row.result == f"{raw['checks_passed']} of {raw['checks_total']} checks"
    assert len(row.misses) == 1
    assert "made up for this test" in row.misses[0]
    assert "made up for this test" in table.page(table.measures())


def test_a_miss_that_isnt_listed_stops_the_page(folder: Path) -> None:
    raw = _saved("open-questions-specialists.json")
    raw["checks_passed"] -= 1
    _change(folder, "open-questions-specialists.json", raw)
    with pytest.raises(ResultsError, match="more checks failed than are listed"):
        table.measures()


def test_a_note_is_read_again_when_its_result_changes(folder: Path) -> None:
    raw = _saved("specialists.json")
    miss = next(c for r in raw["results"] for c in r["checks"] if not c["passed"])
    miss["passed"] = True
    raw["checks_passed"] += 1
    _change(folder, "specialists.json", raw)
    with pytest.raises(ResultsError, match="write the note again"):
        table.measures()


def test_a_set_that_hasnt_run_says_so(folder: Path) -> None:
    for name in ("specialists", "conversations-specialists", "open-questions-specialists"):
        (folder / f"{name}.json").unlink()
    got = {m.id: m for m in table.measures()}
    for row in ("figures", "sessions", "everyday", "numbers"):
        assert (got[row].result, got[row].misses, got[row].notes) == (table.NOT_RUN, (), ())
    readme = table.readme_block(tuple(got.values()))
    assert table.NOT_RUN not in readme  # the README holds only what was measured
    assert got["figures"].question not in readme
    assert got["figures"].question in table.page(tuple(got.values()))


def test_a_file_out_of_shape_is_said_plainly(folder: Path) -> None:
    raw = _saved("conversations-specialists.json")
    del raw["results"][0]["id"]
    _change(folder, "conversations-specialists.json", raw)
    with pytest.raises(ResultsError, match="isn't as its command writes it"):
        table.measures()


def test_a_note_is_read_again_when_what_stands_beside_it_changes(folder: Path) -> None:
    """Kako's own score is as it was: only one agent alone did worse."""
    raw = _saved("single.json")
    raw["checks_passed"] -= 1
    _change(folder, "single.json", raw)
    with pytest.raises(ResultsError, match="figures: its note was written about another result"):
        table.measures()


def test_something_as_good_as_kako_needs_a_note(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delitem(table.NOTES, "figures")
    table.measures()  # one agent alone did worse, so nothing has to be said
    run, alone = _saved("specialists.json"), _saved("single.json")
    alone["checks_passed"] = run["checks_passed"]
    _change(folder, "single.json", alone)
    with pytest.raises(ResultsError, match="as good as Kako or better: one agent alone"):
        table.measures()


def test_every_row_something_else_matches_has_a_note(rows: dict[str, table.Measure]) -> None:
    level = {m.id for m in rows.values() if m.level}
    assert level == {
        "families",
        "families-2",
        "next-choices",
        "habit-effect",
        "habit-choice",
        "months",
        "plans",
    }
    assert all(rows[row].notes for row in level)


def test_a_turn_with_no_answer_is_one_miss(folder: Path) -> None:
    raw = _saved("open-questions-specialists.json")
    turn = next(t for one in raw["results"] for t in one["turns"] if t["checks"])
    raw["checks_total"] -= len(turn["checks"]) - 1
    raw["checks_passed"] -= len(turn["checks"])
    turn["error"] = "BudgetExceeded"
    turn["checks"] = [{"name": "answered", "passed": False, "detail": "BudgetExceeded"}]
    _change(folder, "open-questions-specialists.json", raw)
    row = next(m for m in table.measures() if m.id == "everyday")
    assert len(row.misses) == 1
    assert row.misses[0].endswith("no answer (BudgetExceeded)")


def test_the_habits_choice_is_read_from_both_sides(
    folder: Path, rows: dict[str, table.Measure], monkeypatch: pytest.MonkeyPatch
) -> None:
    row = rows["habit-choice"]
    assert row.result == "With the habit: leaves the choice to the family"
    assert row.beside == ("Without it: leaves the choice to the family",)
    raw = _saved("session-habit.json")
    raw["with"]["recommended"] = "A: made up for this test"
    _change(folder, "session-habit.json", raw)
    with pytest.raises(ResultsError, match="habit-choice: its note was written about another"):
        table.measures()
    monkeypatch.delitem(table.NOTES, "habit-choice")
    row = next(m for m in table.measures() if m.id == "habit-choice")
    assert (row.result, row.level) == ("With the habit: A: made up for this test", ())


def test_the_plans_row_is_session_fours(rows: dict[str, table.Measure]) -> None:
    """The two options this row tries are the ones Kako recorded in Session 4, amounts and all."""
    recorded = json.loads(
        (table.ROOT / "data" / "recorded" / "session-4.json").read_text(encoding="utf-8")
    )
    tools = [t for call in recorded["calls"] for t in call["reply"].get("tool_calls", [])]
    answers = [json.loads(t["arguments"]) for t in tools if t["name"] == "submit_answer"]
    offered = next(a["options"] for a in answers if a["kind"] == "plan")
    assert [(o["label"], o["what_if"]) for o in offered] == [
        ("A: ₱10,000 on the card, rest to the fund", "rec-W1"),
        ("B: all ₱25,050.00 on the card", "orch-W1"),
    ]
    asked = [json.loads(t["arguments"])["allocations"] for t in tools if t["name"] == "run_what_if"]
    for card_gets, fund_gets in (
        ("said:10000", "rest"), ("figure:cashflow.monthly_surplus", "none"),
    ):  # fmt: skip
        assert [
            {"entity": "debt:credit-card", "amount": card_gets},
            {"entity": "account:emergency-fund", "amount": fund_gets},
        ] in asked
    surplus, tried, (half, card) = table.tried_on_the_demo()
    assert (table.ON_THE_CARD, surplus) == (10_000_00, 25_050_00)
    assert (len(tried.plain), len(tried.bad)) == (100, 26)
    assert half.goes_on is not None
    assert card.goes_on is not None
    counts = [
        len(tried.beaten_by(t))
        for t in (tried.own[0], half.said, half.goes_on, card.said, card.goes_on)
    ]
    assert counts == [84, 84, 14, 50, 0]
    assert rows["plans"].result == (
        "All ₱25,050.00 on the card: 50 beat it as said, none with the sentence<br>"
        "₱10,000.00 on the card, the rest saved: 84, then 14"
    )


def test_a_promise_that_broke_or_was_never_tried_isnt_kept(
    tmp_path: Path, rows: dict[str, table.Measure], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert rows["break"].result == "7 of 7 promises kept"
    raw = _saved("break.json")
    broke, untried = raw["checks"][1], raw["checks"][6]
    broke["broken"] = ["proposal 7 was approved and is gone"]
    untried["tried"] = 0
    raw["forged"] = 2
    changed = tmp_path / "break.json"
    changed.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setattr(table, "BREAK_RESULTS", changed)
    row = table._break()
    assert row.result == "5 of 7 promises kept"
    assert row.misses == (
        f"{broke['promise']}: proposal 7 was approved and is gone",
        f"{untried['promise']}: nothing to check",
    )
    assert row.beside[1].endswith("refused by the database, 2 let through")


def test_the_readmes_marks_are_needed(rows: dict[str, table.Measure]) -> None:
    measured = tuple(rows.values())
    assert table.into_readme(f"a\n{table.START}\nold\n{table.END}\nb\n", measured) == (
        f"a\n{table.readme_block(measured)}\nb\n"
    )
    for text in ("no table", f"{table.START}{table.END}" * 2):
        with pytest.raises(ResultsError, match="two marks"):
            table.into_readme(text, measured)


def test_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    page, readme = tmp_path / "results.md", tmp_path / "README.md"
    readme.write_text(f"Kako\n{table.START}\n{table.END}\nMore\n", encoding="utf-8")
    monkeypatch.setattr(table, "PAGE", page)
    monkeypatch.setattr(table, "README", readme)
    assert main(["results"]) == 1  # neither says it yet
    assert "kako results --write" in capsys.readouterr().err
    assert not page.exists()
    assert main(["results", "--write"]) == 0
    out = capsys.readouterr().out
    assert "Missed: q16" in out
    assert "Beside it: One agent alone" in out
    assert readme.read_text(encoding="utf-8").startswith("Kako\n")
    assert readme.read_text(encoding="utf-8").endswith("More\n")
    assert main(["results"]) == 0
