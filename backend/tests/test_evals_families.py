"""The full test of learning from being corrected (`data/dreaming/families.toml`): the set, what
each way is shown, how a plan is held to the rules, and the score, with a planner that always puts
everything on the first debt."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from kako.agents.chat import ChatReply, ChatRequest
from kako.agents.house_rules import said_in
from kako.agents.model_manager import ModelManager, SpendRefused, chat_backend
from kako.agents.recorded import RecordingBackend, read_recording
from kako.agents.spend import MemoryLlmLog
from kako.demo.sessions import RECORDED_DIR
from kako.dreaming.corrections import CANT_TELL, THIS_TIME
from kako.engine.house_rules import HouseRule, hold
from kako.evals.commands import KeptReplies
from kako.evals.families import (
    COUNT,
    FAMILIES,
    FIRST,
    MONTHS,
    SECOND,
    TRAPS,
    WAYS,
    Family,
    FamilyReport,
    FamilySetError,
    FamilyTest,
    read_families,
    read_family_run,
    render_families,
    run_families,
)
from kako.evals.results import ResultsError
from kako.planning.house_rules import rule_words
from tests.conftest import MakeSettings
from tests.support.models import calls

FOUND = read_families()
MORE = read_families(test=SECOND)
BY_ID = {f.id: f for f in (*FOUND, *MORE)}
AT = datetime(2026, 12, 26, tzinfo=UTC)
AMOUNT = re.compile(r"(t\d): [^,]+, .*?₱([\d,]+)\.00")


class Stubborn:
    """A model whose plan is always everything on the first debt. Sent back, it takes the nearest
    plan code names, or keeps its own when `deaf`. It reads each change right, or picks the first
    rule listed when `careless`."""

    replays = False

    def __init__(self, *, deaf: bool = False, careless: bool = False) -> None:
        self.deaf, self.careless = deaf, careless
        self.requests: dict[str, ChatRequest] = {}

    async def chat(self, request: ChatRequest, *, deployment: str, key: str) -> ChatReply:
        self.requests[key] = request
        family = BY_ID[key.split(":")[1]]
        if "/change/" in key:
            return calls(("submit_reading", self._read(family, key, request)))
        text = request.messages[1].content or ""
        left = _pesos(re.findall(r"Left this month: ₱([\d,]+)", text)[0])
        rooms = {ref: _pesos(room) for ref, room in AMOUNT.findall(text)}
        plan = {"t1": min(left, rooms["t1"])}
        if key.endswith("/2") and not self.deaf:
            error = json.loads(request.messages[-1].content or "")["error"]
            nearest = error.split("keeps them all: ")[1]
            plan = {ref: _pesos(v) for ref, v in re.findall(r"(t\d) ₱([\d,]+)", nearest)}
        arguments: dict[str, Any] = {
            "amounts": [{"thing": ref, "pesos": pesos} for ref, pesos in plan.items()],
            "why": "The debt first.",
        }
        if ":rules/" in key or ":both/" in key:
            arguments["sets_aside"] = []
        return calls(("submit_plan", arguments))

    def _read(self, family: Family, key: str, request: ChatRequest) -> dict[str, str]:
        after = int(key.split(":c")[1].split("/")[0])
        words = family.before[after - 1].words if after <= 0 else family.months[after - 1].words
        if self.careless:
            return {"answer": "r1", "quote": words}
        listed = re.findall(r"^- (r\d+): (.*)$", request.messages[0].content or "", re.M)
        for kept in family.keeps:
            said = rule_words(kept.rule, family.names, debts=family.first.changed.debts)
            for ref, rule in listed:
                if (
                    kept.at(after)
                    and rule.replace("until it is full, at", "until it holds") == said
                ):
                    return {"answer": ref, "quote": words}
        once = family.expects[after - 1] is None if after <= 0 else "this month" in words
        once = once or (family in FOUND and after == 0)
        return {"answer": THIS_TIME if once else CANT_TELL, "quote": words}


def _pesos(text: str) -> int:
    return int(text.replace(",", ""))


def _run(make_settings: MakeSettings, model: Stubborn, *ids: str) -> FamilyReport:
    manager = ModelManager(make_settings(), model, MemoryLlmLog())
    families = [BY_ID[i] for i in ids] if ids else FOUND
    return asyncio.run(run_families(manager, families, mode="replay", at=AT))


def test_the_set_is_whole() -> None:
    assert len(FOUND) == COUNT
    assert all(len(f.months) == MONTHS for f in FOUND)
    assert {t for f in FOUND for t in f.traps} == set(TRAPS)
    assert sum(f.expect is None for f in FOUND) == 2
    kinds = [k.rule.kind for f in FOUND for k in f.keeps]
    assert {kinds.count(k) >= 2 for k in ("fund_first", "keep_free", "at_least", "at_most")} == {
        True
    }


def test_the_rules_leave_only_what_was_never_said(make_settings: MakeSettings) -> None:
    model = Stubborn()
    report = _run(make_settings, model)
    nothing, changes, rules = (report.tally(w) for w in WAYS)
    # The same stubborn plans, whatever it reads: only code holding them to the rules helps.
    assert nothing.corrected == changes.corrected == 36
    assert nothing.plans == changes.plans == rules.plans == COUNT * MONTHS
    wrong = {(r.family.id, r.month) for r in report.results if r.way == "rules" and r.corrected}
    assert wrong == {
        *(("f04", 1), ("f08", 1), ("f10", 1)),  # a wish they hadn't said yet
        *(("f11", 2), ("f12", 3)),  # they changed their mind: the old rule was still held
        *(("f02", 2), ("f05", 2)),  # they asked for it this once, and this model never says so
    }
    assert report.passed, render_families(report)
    assert report.wrong_asks == 0
    json.dumps(report.as_json())


def _second(make_settings: MakeSettings, model: Stubborn) -> FamilyReport:
    manager = ModelManager(make_settings(), model, MemoryLlmLog())
    return asyncio.run(run_families(manager, MORE, mode="replay", at=AT, test=SECOND))


def test_the_second_set_is_whole_and_new() -> None:
    assert len(MORE) == COUNT
    assert all((len(f.before), len(f.months)) == (3, 3) for f in MORE)
    assert {t for f in MORE for t in f.traps} == set(TRAPS)
    assert sum(e is None for f in MORE for e in f.expects) >= 12
    assert not {f.first.words for f in MORE} & {f.first.words for f in FOUND}


def test_the_second_test_sets_the_words_beside_the_words_and_the_rules(
    make_settings: MakeSettings, tmp_path: Path
) -> None:
    model = Stubborn()
    report = _second(make_settings, model)
    text, both = report.tally("changes"), report.tally("both")
    assert text.plans == both.plans == COUNT * 3
    assert both.corrected < text.corrected
    assert report.passed, render_families(report)
    # This model doesn't see that a month asked for by itself was only that month.
    assert {(a.family, a.after, a.kind) for a in report.asks if a.wrong} == {
        ("g06", 2, "doubt"),
        ("g11", 2, "doubt"),
    }
    # The words are read either way, and only one way reads the rules too.
    words = MORE[0].before[0].words
    texts = {
        way: model.requests[f"families-2:g01:m1:{way}/advise/1"].messages[0].content or ""
        for way in SECOND.ways
    }
    assert all(words in text for text in texts.values())
    assert "House rules" in texts["both"]
    assert "House rules" not in texts["changes"]
    path = tmp_path / "families-2-results.json"
    path.write_text(json.dumps(report.as_json()), encoding="utf-8")
    run = read_family_run(path, SECOND)
    assert run is not None
    assert run.passed
    with pytest.raises(ResultsError, match="ways are"):
        read_family_run(path)


def test_a_loosened_amount_takes_the_old_rule_away(make_settings: MakeSettings) -> None:
    """Code can't offer the looser rule (H-3), so the old one is only doubted, and goes."""
    report = _second(make_settings, Stubborn())
    for family in ("g02", "g10"):
        first = next(r for r in report.results if (r.family.id, r.month) == (family, 1)
                     and r.way == "both")  # fmt: skip
        assert first.known_rules == ()


def test_each_way_reads_only_its_own(make_settings: MakeSettings) -> None:
    model = Stubborn()
    _run(make_settings, model, "f04")
    family = BY_ID["f04"]

    def seen(way: str, month: int) -> str:
        messages = model.requests[f"families:f04:m{month}:{way}/advise/1"].messages
        return "\n".join(m.content or "" for m in messages)

    assert "Nothing is known about this household." in seen("nothing", 4)
    assert "5-6 lender" not in seen("nothing", 4) + seen("rules", 4)
    assert "5-6 lender" in seen("changes", 1)
    assert "Nanay's eyes are not optional" in seen("changes", 2)
    assert "h1: Leave at least ₱2,000.00 free every month" in seen("rules", 1)
    assert "h2: Put at least ₱3,500.00 into Nanay's cataract surgery" in seen("rules", 2)
    for way in WAYS:
        for month in range(1, MONTHS + 1):
            for hidden in (family.about, "wants", "expect"):
                assert hidden not in seen(way, month)


def test_a_model_that_breaks_a_rule_twice_is_counted(make_settings: MakeSettings) -> None:
    report = _run(make_settings, Stubborn(deaf=True), "f05")
    rules = [r for r in report.results if r.way == "rules"]
    assert [r.corrected for r in rules] == [True, False, True, True]
    assert rules[0].advice is not None
    assert rules[0].advice.sent_back


def test_a_rule_nobody_wanted_is_asked_and_never_kept(make_settings: MakeSettings) -> None:
    report = _run(make_settings, Stubborn(careless=True), "f09", "f10")
    asked = [a for a in report.asks if a.kind == "rule" and a.after == 0]
    assert [(a.family, a.yes, a.wrong) for a in asked] == [
        ("f09", False, True),
        ("f10", False, True),
    ]
    first = [r for r in report.results if r.way == "rules" and r.month == 1]
    assert [r.known_rules for r in first] == [(), ()]


def test_a_changed_mind_takes_the_old_rule_away(make_settings: MakeSettings) -> None:
    report = _run(make_settings, Stubborn(), "f12")
    old, new = (k.rule for k in BY_ID["f12"].keeps)
    known = [r.known_rules for r in report.results if r.way == "rules"]
    assert known == [(old,), (old,), (old,), (new,)]
    assert [(a.after, a.kind, a.yes) for a in report.asks] == [
        (0, "rule", True),
        (3, "rule", True),
        (3, "doubt", True),  # is the old one over? yes
    ]


def test_a_rule_is_set_aside_by_this_months_words(make_settings: MakeSettings) -> None:
    class Quoting(Stubborn):
        async def chat(self, request: ChatRequest, *, deployment: str, key: str) -> ChatReply:
            reply = await super().chat(request, deployment=deployment, key=key)
            if ":m2:rules/" not in key:
                return reply
            arguments = json.loads(reply.tool_calls[0].arguments)
            said = "Put all of it on the card this month"
            return calls(
                ("submit_plan", {**arguments, "sets_aside": [{"rule": "h1", "said": said}]})
            )

    report = _run(make_settings, Quoting(), "f05")
    [m2] = [r for r in report.results if r.way == "rules" and r.month == 2]
    assert m2.advice is not None
    assert (m2.corrected, m2.advice.sent_back) == (False, False)
    assert m2.advice.set_aside == (BY_ID["f05"].keeps[0].rule,)


def test_the_spending_cap_stops_the_test_and_what_is_kept_is_never_paid_for_twice(
    tmp_path: Path, make_settings: MakeSettings
) -> None:
    """A refused call says nothing about the model, so it is never counted as a corrected plan."""
    path, model = tmp_path / "families.json", Stubborn()
    families = [BY_ID["f02"], BY_ID["f03"]]

    class Purse(MemoryLlmLog):
        def __init__(self, calls: int) -> None:
            super().__init__()
            self.calls = calls  # it can pay for so many

        async def spent_since(self, since: datetime) -> Decimal:
            return Decimal(0 if len(self.records) < self.calls else 1_000)

    def attempt(calls: int) -> FamilyReport:
        log = Purse(calls)
        kept = KeptReplies(path, log) if path.exists() else None
        manager = ModelManager(make_settings(), RecordingBackend(model, path), log, journal=kept)
        report = asyncio.run(run_families(manager, families, mode="record", at=AT))
        assert len(log.records) == len(model.requests)  # each call made is logged
        return report

    with pytest.raises(SpendRefused):
        attempt(10)
    first = set(read_recording(path))
    assert len(first) == 10
    model.requests.clear()
    report = attempt(1_000)
    assert first.isdisjoint(model.requests)
    assert set(read_recording(path)) == first | set(model.requests)
    assert report.results == _run(make_settings, Stubborn(), "f02", "f03").results


def test_words_that_ask_for_the_move_are_whole_words_of_the_message() -> None:
    message = "Put all of it on the card this month, I mean it."
    assert said_in("put all of it on the card", message)
    assert said_in("On the card this month", message)
    for other in ("on the car", "the card", "", "all of it in savings"):
        assert not said_in(other, message)


def test_what_they_want_can_always_be_kept() -> None:
    for family in FOUND:
        for month in family.months:
            for e in month.split.room:
                one = replace(month.split, put={**month.split.put, e: month.split.can_take(e)})
                theirs = hold(month.wants, one)
                assert sum(theirs.put.values()) <= theirs.left
    assert HouseRule("keep_free", 2_000_00) in [k.rule for k in BY_ID["f04"].keeps]


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        ("version = 1", "version = 2", "version 1"),
        ('id = "f02"', 'id = "f01"', "each family once"),
        ("left = 15500\nsavings = 47000", "left = 15500\nsavings = 80000", "any plan would do"),
        ('traps = ["done"]', 'traps = ["hard"]', "traps among"),
        ('theirs = { "Emergency fund" = 16000 }', 'theirs = { "Emergency fund" = 17000 }', "room"),
        ('kind = "fund", full = 180000', 'kind = "goal"', "an emergency fund"),
        ('keeps = [{ kind = "fund_first", amount = 75000 }]', "keeps = []", "at first it keeps"),
        ("left = 16000", 'left = "16000"', "whole number of pesos"),
    ],
)
def test_a_broken_set_says_where(tmp_path: Path, old: str, new: str, why: str) -> None:
    text = FAMILIES.read_text(encoding="utf-8")
    assert old in text
    broken = tmp_path / "families.toml"
    broken.write_text(text.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(FamilySetError, match=why):
        read_families(broken)


def test_the_saved_result_is_read_back(tmp_path: Path, make_settings: MakeSettings) -> None:
    path = tmp_path / "families-results.json"
    assert read_family_run(path) is None
    raw = _run(make_settings, Stubborn()).as_json()
    path.write_text(json.dumps(raw), encoding="utf-8")
    run = read_family_run(path)
    assert run is not None
    assert (run.passed, run.families, run.ways["nothing"].corrected) == (True, COUNT, 36)
    raw["ways"]["rules"]["corrected"] += 1
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ResultsError, match="don't add up"):
        read_family_run(path)


@pytest.mark.parametrize("test", [FIRST, SECOND], ids=lambda t: t.name)
def test_the_saved_result_is_what_its_recording_gives(
    make_settings: MakeSettings, test: FamilyTest
) -> None:
    """The test on Claude, replayed with the requests Kako sends today: a prompt, a family or a
    rule's sentence that changed since would be refused here."""
    settings = make_settings(
        model_mode="replay",
        recorded_responses=RECORDED_DIR / f"{test.name}.json",
        replay_strict=True,
    )
    manager = ModelManager(settings, chat_backend(settings), MemoryLlmLog())
    saved = json.loads(test.results.read_text(encoding="utf-8"))
    at = datetime.fromisoformat(saved["at"])
    report = asyncio.run(
        run_families(manager, read_families(test=test), mode="replay", at=at, test=test)
    )
    assert not any(r.error for r in report.results)
    now = json.loads(json.dumps(report.as_json()))
    assert {k: v for k, v in now.items() if k != "cost_usd"} == {
        k: v for k, v in saved.items() if k != "cost_usd"
    }
