"""The real-months test on made-up families: the saved table is what the code gives, and the rule
does what it is for (docs/data-model.md, "Real months against the plan")."""

from __future__ import annotations

import json

import pytest

from kako.cli import main
from kako.evals.months import RESULTS, Report, off, run


@pytest.fixture(scope="module")
def report() -> Report:
    return run()


def test_the_saved_table_is_what_the_code_gives(report: Report) -> None:
    assert json.loads(RESULTS.read_text(encoding="utf-8")) == report.as_json()


def test_the_rule_helps_the_families_that_spend_more_and_spares_the_others(report: Report) -> None:
    assert off(report.drifted, "learned") < off(report.drifted, "told")
    # What it is for: a number that was right is nearly always left alone, where always taking the
    # average would have made the date worse.
    assert sum(o.learned for o in report.steady) * 5 < len(report.steady)
    assert off(report.steady, "learned") < off(report.steady, "average")
    # And what it costs: it waits, so always taking the average is nearer for those who drift.
    assert off(report.drifted, "average") < off(report.drifted, "learned")


def test_the_command_prints_it_without_a_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("KAKO_DATABASE_URL", raising=False)
    assert main(["months", "--test"]) == 0
    out = capsys.readouterr().out
    assert "Spends 3 to 15% more than it told" in out
    assert "the rule changed the number for" in out
