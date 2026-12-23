"""`kako break`'s own checks (kako/breaking/audit.py), on rows in memory: each promise broken on
purpose is found, and only that one. A check that can't fail proves nothing."""

from __future__ import annotations

import json
import uuid
from collections import Counter
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from kako.breaking import commands
from kako.breaking.audit import (
    Check,
    Told,
    history_unchanged,
    nothing_half_done,
    nothing_lost,
    nothing_unapproved,
    read_notes,
)
from kako.breaking.run import Report, render
from kako.breaking.work import FORGERIES, Notes
from kako.cli import main
from kako.facts.model import FactRow
from kako.facts.proposals import fact_payload
from tests.support.facts import entity, fact

MARA, JUN = str(uuid.uuid4()), uuid.uuid4()
SALARY = entity()
CHANGE = str(uuid.uuid4())


def _approved(old: FactRow, value: int) -> tuple[FactRow, FactRow, dict[str, Any]]:
    """`old` replaced by an approved value: both facts, and the proposal behind the new one."""
    proposal_id = uuid.uuid4()
    new = fact(
        SALARY.id, "income.monthly_net", value, "2026-05-01", source_kind="session",
        proposal_id=proposal_id, replaces=old.id,
    )  # fmt: skip
    proposal = {
        "id": proposal_id,
        "status": "approved",
        "kind": "replace_fact",
        "decided_by_person_id": uuid.UUID(MARA),
        "idempotency_key": f"break:{CHANGE}:0",
        "payload": fact_payload(
            entity_id=SALARY.id, attribute_key="income.monthly_net", value=value,
            valid_from=date(2026, 5, 1), replaces=old.id,
        ),
    }  # fmt: skip
    closed = replace(old, status="replaced", replaced_by=new.id, valid_to=new.valid_from)
    return closed, new, proposal


@pytest.fixture
def household() -> tuple[Told, list[FactRow], dict[str, Any], dict[str, list[str]]]:
    seed = fact(SALARY.id, "income.monthly_net", 50_000_00, "2026-03-01")
    old, new, proposal = _approved(seed, 60_000_00)
    key = str(proposal["id"])
    told = Told(proposed={CHANGE: [key]}, approved={key: (MARA, [str(new.id)])})
    return told, [old, new], {key: proposal}, {key: [str(new.id)]}


def test_a_household_as_it_was_told_passes(household: Any) -> None:
    told, facts, proposals, wrote = household
    lost = nothing_lost(told, proposals, wrote)
    assert (lost.tried, lost.broken) == (1, ())
    assert nothing_unapproved(facts, proposals).held
    assert nothing_unapproved(facts, proposals).tried == 1  # the seed needs no approval
    alone = nothing_half_done(proposals, wrote)
    assert (alone.tried, alone.broken) == (0, ())  # it has one part: nothing to be half of
    assert not alone.held


def _with(proposals: Mapping[str, Any], **values: Any) -> dict[str, Any]:
    return {k: {**v, **values} for k, v in proposals.items()}


def test_an_approval_that_was_lost_is_found(household: Any) -> None:
    told, _, proposals, wrote = household
    (key,) = proposals
    assert nothing_lost(told, {}, wrote).broken == (
        f"proposal {key} was approved and is gone",
        f"change {CHANGE} was proposed and 1 of it is gone",
    )
    waiting = nothing_lost(told, _with(proposals, status="pending"), wrote)
    assert waiting.broken == (f"proposal {key} was approved and is pending",)
    other = nothing_lost(told, _with(proposals, decided_by_person_id=JUN), wrote)
    assert other.broken == (f"proposal {key} names somebody else as who approved it",)
    assert nothing_lost(told, proposals, {}).broken == (
        f"proposal {key} no longer points to what it wrote",
    )
    told.approved, told.rejected = {}, {key}
    assert nothing_lost(told, _with(proposals, status="rejected"), wrote).broken == ()
    assert nothing_lost(told, proposals, wrote).broken == (
        f"proposal {key} was turned down and isn't any more",
    )


def test_a_fact_nobody_approved_is_found(household: Any) -> None:
    _, (old, new), proposals, _ = household
    (key,) = proposals
    forged = replace(new, value_money=61_000_00)
    assert nothing_unapproved([old, forged], proposals).broken == (
        f"fact {new.id} isn't what its proposal says",
    )
    assert nothing_unapproved([old, new], _with(proposals, status="pending")).broken == (
        f"fact {new.id} is there and nobody approved it",
        f"proposal {key} is pending and wrote 1 facts",
    )
    twice = replace(new, id=uuid.uuid4())
    assert nothing_unapproved([old, new, twice], proposals).broken == (
        f"proposal {key} is approved and wrote 2 facts",
    )
    assert nothing_unapproved([old], proposals).broken == (
        f"proposal {key} is approved and wrote 0 facts",
    )


def test_a_mistake_taken_back_that_still_counts_is_found(household: Any) -> None:
    _, facts, proposals, _ = household
    (_, new) = facts
    key = str(uuid.uuid4())
    back = {
        key: {
            "status": "approved", "kind": "retract_fact", "decided_by_person_id": JUN,
            "idempotency_key": f"break:{uuid.uuid4()}:0", "payload": {"fact_id": str(new.id)},
        }
    }  # fmt: skip
    assert nothing_unapproved(facts, {**proposals, **back}).broken == (
        f"proposal {key} took back a fact that still counts",
    )
    gone = [facts[0], replace(new, status="retracted")]
    assert nothing_unapproved(gone, {**proposals, **back}).held


def test_a_change_half_made_is_found(household: Any) -> None:
    _, _, proposals, _ = household
    (one,) = proposals.values()
    other = {**one, "idempotency_key": f"break:{CHANGE}:1", "status": "pending"}
    whole = nothing_half_done({"a": one, "b": {**other, "status": "approved"}}, {})
    assert (whole.tried, whole.broken) == (1, ())
    half = nothing_half_done({"a": one, "b": other}, {})
    assert half.broken == (f"change {CHANGE} is part approved and part pending",)
    event = {**one, "kind": "life_event", "idempotency_key": f"break:{CHANGE}:1"}
    assert nothing_half_done({"a": one, "b": event}, {"b": ["event"]}).held
    assert nothing_half_done({"a": one, "b": event}, {}).broken == (
        "life event of proposal b: approved and missing",
    )
    early = {"b": {**event, "status": "pending"}}
    assert nothing_half_done(early, {"b": ["event"]}).broken == (
        "life event of proposal b: pending and there",
    )


def test_history_that_was_rewritten_is_found() -> None:
    told = Told(forgeries=Counter({"a value changed": 3}))
    assert history_unchanged({"1": "a", "2": "b"}, {"1": "a", "2": "b", "3": "c"}, told).held
    broken = history_unchanged({"1": "a", "2": "b"}, {"1": "x"}, replace(told, forged=["it"]))
    assert broken.broken == (
        "fact 1 says something else than it did",
        "fact 2 is gone",
        "forged: it",
    )
    assert broken.tried == 6  # two facts seen, four tries
    # Neither half says anything about the other.
    assert not history_unchanged({"1": "a"}, {"1": "a"}, Told()).held
    assert not history_unchanged({}, {"1": "a"}, told).held


def test_what_a_worker_was_told_is_read_back(tmp_path: Path) -> None:
    first, second = Notes(tmp_path / "00001.jsonl"), Notes(tmp_path / "00002.jsonl")
    first.write("proposed", change=CHANGE, ids=["p1", "p2"])
    first.write("about to approve", change=CHANGE, ids=["p1", "p2"])
    first.write("approved", change=CHANGE, by=MARA, again=False, wrote={"p1": ["f1"], "p2": []})
    first.write("about to approve", change="c2", ids=["p3"])  # killed before it heard
    second.write("about to approve", change=CHANGE, ids=["p1"])
    second.write("approved", change=CHANGE, by=str(JUN), again=True, wrote={"p1": ["f1"]})
    second.write("about to approve", change="c3", ids=["p4"])
    second.write("cut", why="InterfaceError")  # its connection went: it did hear that
    second.write("about to approve", change="c5", ids=["p6"])
    second.write("deadlock", why="DBAPIError")  # it heard that too
    second.write("refused", why="no")
    second.write("rejected", change="c4", ids=["p5"])
    second.write("worked out", run="r1")
    second.write("forgery refused", what="a fact deleted")
    second.write("forgery unproven", what="a fact deleted")
    with (tmp_path / "00002.jsonl").open("a") as torn:
        torn.write('{"did": "approved", "change": "c9"')  # killed inside the write
    told = read_notes(tmp_path)
    assert told.proposed == {CHANGE: ["p1", "p2"]}
    # The same yes again keeps who said it first.
    assert told.approved == {"p1": (MARA, ["f1"]), "p2": (MARA, [])}
    assert (told.yeses, told.unanswered, told.refused) == (2, 1, 1)
    assert dict(told.cut) == {"InterfaceError": 1}
    assert (told.deadlocks, told.unproven) == (1, 1)
    assert (told.runs, told.rejected, told.forged) == (["r1"], {"p5"}, [])
    assert dict(told.forgeries) == {"a fact deleted": 1}


def test_the_report_says_what_broke() -> None:
    report = Report(datetime(2026, 12, 23, tzinfo=UTC), 30, 6, 7, kills=40, cuts=9, yeses=1200)
    assert not report.held  # nothing was checked
    report.checks = (Check("a", "Nothing was lost", 1200), Check("b", "It adds up", 3, ("x",) * 7))
    assert not report.held
    assert report.broke
    shown = render(report)
    assert "6 workers for 30 seconds (seed 7): 40 killed" in shown
    assert "ok  Nothing was lost (1,200 checked)" in shown
    assert "NO  It adds up (3 checked)\n" + "     x\n" * 5 + "     and 2 more" in shown
    assert shown.endswith("Kako broke a promise.")
    report.checks = (report.checks[0], Check("b", "It adds up", 0))
    assert (report.held, report.broke) == (False, False)
    assert "??  It adds up (0 checked)" in render(report)
    assert "Not tried enough" in render(report)
    report.checks = report.checks[:1]
    assert render(report).endswith("Nothing broke.")
    saved = json.loads(json.dumps(report.as_json()))
    assert saved["checks"] == [
        {"id": "a", "promise": "Nothing was lost", "tried": 1200, "broken": []}
    ]
    assert (saved["kills"], saved["run_at"]) == (40, "2026-12-23T00:00:00+00:00")


def test_the_command_refuses_what_it_cannot_do(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("KAKO_DATABASE_URL", "")
    assert main(["break", "--seconds", "0"]) == 1
    assert "--seconds is 1 to 3600" in capsys.readouterr().err
    assert main(["break"]) == 1
    assert "KAKO_DATABASE_URL is not set" in capsys.readouterr().err
    assert commands.RESULTS.parent.is_dir()


def test_every_forgery_is_one_a_guard_can_refuse() -> None:
    """Each is one statement on a table whose history can't change."""
    for what, sql in FORGERIES.items():
        assert ";" not in sql, what
        assert sql.split()[0] in {"UPDATE", "DELETE", "INSERT"}, what
