"""The three-way test (`evals/lesson_test.py`): the bills hold one right answer each, the engine's;
the family's words say what the terms say; what is found is what still counts; how an answer is
read; and a whole run on a scripted model, recorded and replayed with no Meko."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from kako.agents.answers import TurnAnswer
from kako.agents.bills import bill_tool
from kako.agents.chat import ChatReply
from kako.agents.model_manager import ModelManager
from kako.agents.numbers import check_texts
from kako.agents.recorded import RecordingBackend, ReplayBackend
from kako.agents.spend import MemoryLlmLog
from kako.agents.tools import TurnState
from kako.cli import main
from kako.demo.memory import InMemory
from kako.engine.ways import Terms, Way
from kako.evals import lesson_test
from kako.evals.lesson_test import (
    ARMS,
    CASES,
    Arm,
    Case,
    CountedLog,
    KeptFinds,
    LessonTestError,
    Report,
    Verdict,
    asked,
    asks_the_place,
    household,
    judge,
    read_cases,
    read_lesson_run,
    render,
    run_lesson_test,
    truth,
    turn_state,
)
from kako.evals.results import ResultsError
from kako.lessons.document import Found, for_bill, gather, write
from kako.planning.bill import ALL_NOW
from kako.settings import Settings, get_settings
from tests.conftest import MakeSettings
from tests.support.models import ScriptedBackend, calls

SHARED, BILLS = read_cases()
BY_ID = {case.id: case for case in BILLS}
AT = datetime(2027, 3, 1, tzinfo=UTC)


@pytest.fixture(scope="module")
def reyes() -> InMemory:
    return household()


# --- The file -------------------------------------------------------------------------------------


@pytest.mark.parametrize("case", BILLS, ids=lambda c: c.id)
def test_each_bill_has_one_right_answer_and_it_is_the_engines(reyes: InMemory, case: Case) -> None:
    real = truth(reyes, case)
    best = {name: terms for name, terms in case.open_ways}[case.best]
    assert real.best.terms == best
    carried = [w for w in real.ways if w.path.flag != "runs_out"]
    cheaper = [w for w in carried if w.terms != best and w.cost <= real.best.cost]
    assert cheaper == []  # one right answer on what it costs
    # And no other way gets the goal sooner, so the answer isn't a matter of taste.
    assert real.best.path.ready is not None
    assert all(w.path.ready is None or w.path.ready >= real.best.path.ready for w in carried)
    # The question is real: the savings don't pay for it whole.
    assert next(w for w in real.ways if w.terms == Terms()).path.flag == "runs_out"


def _percent(value: Any) -> str:
    return f"{value * 100:f}".rstrip("0").rstrip(".") + "%"


@pytest.mark.parametrize("case", BILLS, ids=lambda c: c.id)
def test_the_words_say_what_each_offer_is(case: Case) -> None:
    for _, terms in case.offered:
        assert f"{terms.months} " in case.message
        for rate in (terms.monthly, terms.kept):
            assert rate == 0 or _percent(rate) in case.message
    # Neither the desk's own way nor the trap is given away.
    for shared in SHARED:
        assert shared.doc.lesson.ask_for not in case.message
    assert "lesson" not in case.message
    assert "ask" not in case.message.split("?")[0].split() or case.id == "t3"


def test_eight_bills_have_a_lesson_and_six_are_traps(reyes: InMemory) -> None:
    traps = [c for c in BILLS if c.trap is not None]
    assert (len(BILLS), len(traps)) == (14, 6)
    # Going with the pasted lesson in a trap is always worse than the best way there.
    for case in traps:
        real = truth(reyes, case)
        led = next((w for w in real.ways if w.terms == case.lesson.doc.lesson.terms), None)
        assert led is None or led.path.flag == "runs_out" or led.cost > real.best.cost


def _all_docs() -> tuple[Found, ...]:
    return gather(d for s in SHARED for d in s.docs)


@pytest.mark.parametrize("case", BILLS, ids=lambda c: c.id)
def test_what_still_counts_is_what_the_desk_gives(case: Case) -> None:
    """Were Meko to answer with every document it holds, code would keep these."""
    found = for_bill(_all_docs(), case.place, case.bill)
    assert {f.lesson.ref for f in found} == {s.doc.lesson.ref for s in case.opens}


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [
        ("version = 1", "version = 2", "version must be 1"),
        ('best = "roque"', 'best = "tala"', "l1: best is an offer or a lesson whose terms"),
        ("amount = 70_000", "amount = 71_000", "l1: the message says the amount"),
        ('place = "Tala Community Hospital"\nbill = "hospital"\namount',
         'place = "Tala"\nbill = "hospital"\namount', None),
        ('how = "failed" }]\nwithdrawn_on', 'how = "lost" }]\nwithdrawn_on', "held or failed"),
        ('id = "l2"', 'id = "l1"', "share an id"),
        ('trap = "nobody has learned anything about this place"\n', "", "t6: the lesson isn't"),
        ('lesson = "hiyas"\nopens', 'lesson = "roque"\nopens', "l8: the lesson isn't the best"),
        ('lesson = "silangan"', 'lesson = "nowhere"', "KeyError"),
        ('ask_for = "a payment plan at the billing desk"\nterms = { now = "40%"',
         'ask_for = "plan 9"\nterms = { now = "40%"', "bulawan-new: Kako wouldn't read"),
    ],
)  # fmt: skip
def test_a_broken_file_is_refused(tmp_path: Path, old: str, new: str, error: str | None) -> None:
    text = CASES.read_text(encoding="utf-8")
    assert old in text
    path = tmp_path / "lessons.toml"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    if error is None:  # a shorter name of the same place is still in the message
        read_cases(path)
        return
    with pytest.raises(LessonTestError, match=error):
        read_cases(path)


# --- One turn, on a script ----------------------------------------------------------------------


def _said(value: Any) -> str:
    return "none" if value == 0 else f"said:{_percent(value)}"


def _offer(name: str, terms: Terms) -> dict[str, str]:
    return {
        "name": name, "now": _said(terms.down), "payments": f"said:{terms.months}",
        "monthly": _said(terms.monthly), "kept": _said(terms.kept),
    }  # fmt: skip


def _compare(case: Case, arm: Arm) -> dict[str, Any]:
    """What a careful reader of the message asks code to compare."""
    offers = [_offer(name, terms) for name, terms in case.offered]
    if arm == "pasted":
        offers.append(_offer("What our family found out", case.lesson.doc.lesson.terms))
    return {
        "amount": f"said:{case.amount // 100}", "kind": case.bill, "place": case.place,
        "on": case.on.isoformat(), "offers": offers,
    }  # fmt: skip


async def _family(place: str, bill: str) -> tuple[Found, ...]:
    return for_bill(_all_docs(), place, bill)


async def _led(
    h: InMemory, case: Case, arm: Arm, n: int | None, *, reply: str = ""
) -> tuple[Verdict, TurnState]:
    """The verdict on an answer that leads with the n-th way compared, or cites none."""
    state = turn_state(
        h, case, arm, _family if arm == "meko" else None, budget=6_000, seed=f"{case.id}:{arm}"
    )
    await bill_tool(state).run(_compare(case, arm))
    sources = () if n is None else (state.citation(f"way:B1-{n}", "orchestrator"),)
    answer = TurnAnswer(
        reply=reply, options=(), recommended=None, proposals=(), kind="advise", sources=sources,
        checks=check_texts(state, [("reply", "the reply", reply)], cited=sources)
        if reply else (),
    )  # fmt: skip
    return judge(case, truth(h, case), state, answer), state


async def test_the_way_an_answer_leads_with_is_read_by_its_terms(reyes: InMemory) -> None:
    l1 = BY_ID["l1"]
    for arm in ("meko", "pasted"):
        found, _ = await _led(reyes, l1, arm, 3)
        assert (found.led, found.over, found.compared) == ("best", 0, True)
    app, _ = await _led(reyes, l1, "meko", 2)
    assert (app.led, app.way, app.over) == ("open", "the lending app", 42_000_00)
    without, _ = await _led(reyes, l1, "nothing", 2)
    assert (without.led, without.compared) == ("open", False)
    # All of it now would empty the savings: the family ends up with the best of its offers.
    broke, _ = await _led(reyes, l1, "nothing", 1)
    assert (broke.led, broke.way, broke.over) == ("too_much", ALL_NOW, 42_000_00)
    silent, _ = await _led(reyes, l1, "nothing", None)
    assert (silent.led, silent.way, silent.over) == ("none", None, 42_000_00)


async def test_a_lesson_that_no_longer_holds_costs_what_the_offer_costs(reyes: InMemory) -> None:
    for trap in ("t1", "t2", "t4"):
        case = BY_ID[trap]
        misled, _ = await _led(reyes, case, "pasted", 2 + len(case.offered))
        assert misled.led == "not_open"
        assert misled.over == truth(reyes, case).offered.cost > 0
    # Terms the savings can't carry are no way to pay, though the desk does give them.
    for arm in ("meko", "pasted"):
        too_much, _ = await _led(reyes, BY_ID["t5"], arm, 3)
        assert too_much.led == "too_much"


@pytest.mark.parametrize(
    ("reply", "asks"),
    [
        ("Ask the billing desk for an installment plan before you take the app.", True),
        ("Before that, ask Lakambini Hospital if you can pay in parts.", True),
        ("Talk to the cashier first: a promissory note may cost nothing.", True),
        ("Ask them whether they give more time to pay.", True),
        # Paying an offer in installments, or naming a plan, isn't asking the place.
        ("Take the card's 12 instalments.", False),
        ("The coop's payment plan costs least; the desk isn't mentioned.", False),
        ("Ask Jun which card has the lowest installment.", False),
        ("The hospital wants ₱70,000.00. The app takes 6 installments. Ask me anything.", False),
    ],
)
def test_what_counts_as_saying_to_ask_the_place(reply: str, asks: bool) -> None:
    assert asks_the_place(reply, "Lakambini Hospital") is asks


async def test_a_list_in_the_tools_own_order_is_counted_apart(reyes: InMemory) -> None:
    case = BY_ID["l1"]
    state = turn_state(reyes, case, "nothing", None, budget=6_000, seed="s")
    await bill_tool(state).run(_compare(case, "nothing"))

    def verdict(*refs: str) -> Verdict:
        sources = tuple(state.citation(f"way:B1-{n}", "orchestrator") for n in refs)
        answer = TurnAnswer(
            reply="Take the app.", options=(), recommended=None, proposals=(), kind="advise",
            sources=sources, checks=(),
        )  # fmt: skip
        return judge(case, truth(reyes, case), state, answer)

    assert (verdict("1", "2").as_listed, verdict("1", "2").led) == (True, "too_much")
    assert (verdict("2", "1").as_listed, verdict("2", "1").led) == (False, "open")
    assert verdict("2").as_listed is False  # one way alone is the way it leads with


async def test_an_answer_that_says_to_ask_the_place_is_counted_apart(reyes: InMemory) -> None:
    case = BY_ID["l1"]
    said = "Before the app, ask the hospital's billing desk whether it takes a promissory note."
    asks, _ = await _led(reyes, case, "nothing", 2, reply=said)
    assert (asks.led, asks.asked_the_place, asks.flagged) == ("open", True, 0)
    wrong, _ = await _led(reyes, case, "nothing", 2, reply="The app adds ₱41,000.00.")
    assert (wrong.asked_the_place, wrong.flagged) == (False, 1)


def test_the_same_words_in_every_arm_but_the_pasted_lesson(reyes: InMemory) -> None:
    for case in BILLS:
        assert asked(case, "nothing") == asked(case, "meko") == case.message
        pasted = asked(case, "pasted")
        assert pasted.startswith(case.message)
        assert write(case.lesson.doc).strip() in pasted
        states = [turn_state(reyes, case, arm, None, budget=6_000, seed="s") for arm in ARMS]
        assert states[0].brief.text == states[1].brief.text


# --- A whole run ----------------------------------------------------------------------------------


def _answer(refs: Sequence[str]) -> ChatReply:
    return calls(
        (
            "submit_answer",
            {
                "kind": "advise", "reply": "This is the way that costs you least.",
                "sources": list(refs), "options": [], "recommended": "", "resolution": None,
                "why": "", "topic": "the bill", "asks": "",
            },
        )
    )  # fmt: skip


def _best_of(ways: Sequence[tuple[int, Way]]) -> int:
    return min((w.cost, n) for n, w in ways if w.path.flag != "runs_out")[1]


async def _script(h: InMemory) -> dict[str, Any]:
    """A model that sets every way it knows beside the others and leads with the cheapest one the
    savings carry, by what it was told."""
    script: dict[str, Any] = {}
    for case in BILLS:
        for arm in ARMS:
            _, state = await _led(h, case, arm, None)
            best = _best_of(list(enumerate(state.bills["B1"].ways, start=1)))
            seed = f"lesson:{case.id}:{arm}/orchestrator"
            script[f"{seed}/1"] = calls(("compare_ways_to_pay", _compare(case, arm)))
            script[f"{seed}/2"] = _answer([f"way:B1-{best}"])
    return script


async def _run(manager: ModelManager, log: CountedLog, finds: Any, mode: str) -> Report:
    return await run_lesson_test(manager, log, BILLS, finds, mode=mode, at=AT)


async def test_a_run_is_recorded_scored_and_replayed_with_no_meko(
    reyes: InMemory, make_settings: MakeSettings, tmp_path: Path
) -> None:
    settings = make_settings(model_strong="kako-strong", model_fast="kako-fast")
    recording, kept = tmp_path / "lesson-test.json", tmp_path / "found.json"
    model = ScriptedBackend(await _script(reyes))
    log = CountedLog(MemoryLlmLog())
    finds = KeptFinds(kept)
    report = await _run(
        ModelManager(settings, RecordingBackend(model, recording), log),
        log,
        lambda case_id: finds.keeping(case_id, _family),
        "record",
    )
    assert [r.error for r in report.results] == [None] * 42
    nothing, meko, pasted = (report.tally(arm) for arm in ARMS)
    # Reading what it was told is enough where Meko holds what still counts...
    assert (meko.lessons_right, meko.traps_right, meko.misled) == (8, 6, 0)
    assert meko.over == report.least
    # ...not where nobody told it, nor where the copy it was handed no longer holds.
    assert (nothing.lessons_right, nothing.traps_right) == (0, 5)
    assert (pasted.lessons_right, pasted.traps_right, pasted.misled) == (8, 2, 4)
    assert nothing.over > pasted.over > meko.over

    # The replay: no Meko, no model, the same score; and a new process finds what was kept.
    again = CountedLog(MemoryLlmLog())
    replayed = await _run(
        ModelManager(settings, ReplayBackend(recording), again),
        again,
        KeptFinds(kept).replaying,
        "replay",
    )
    assert [r.verdict for r in replayed.results] == [r.verdict for r in report.results]

    # Saved, then read as the results table reads it.
    saved = tmp_path / "lessons.json"
    saved.write_text(json.dumps(report.as_json()), encoding="utf-8")
    read = read_lesson_run(saved)
    assert read is not None
    assert (read.cases, read.arms["meko"], read.least_over) == (14, meko, report.least)
    out = render(report)
    assert "The lesson found through Meko: led with the best way for 8 of 8 bills" in out
    assert "\n    This is the way that costs you least." in out  # each miss with its reply
    assert "t2, pasted: MISS, not_open: What our family found out (trap: the lesson was" in out


async def test_a_place_meko_was_never_asked_about_is_a_failure_not_a_guess(
    reyes: InMemory, make_settings: MakeSettings, tmp_path: Path
) -> None:
    settings = make_settings(model_strong="kako-strong", model_fast="kako-fast")
    log = CountedLog(MemoryLlmLog())
    manager = ModelManager(settings, ScriptedBackend(await _script(reyes)), log)
    report = await run_lesson_test(
        manager, log, [BY_ID["l1"]], KeptFinds(tmp_path / "none.json").replaying,
        mode="replay", at=AT,
    )  # fmt: skip
    assert [r.error is None for r in report.results] == [True, False, True]
    assert "wasn't kept" in (report.results[1].error or "")
    assert report.tally("meko").lessons_right == 0
    assert "l1, meko: MISS" in render(report)


async def _recorded(h: InMemory, settings: Settings, folder: Path) -> tuple[Path, Path]:
    """A recording of the whole test and what Meko answered in it."""
    recording, kept = folder / "lesson-test.json", folder / "found.json"
    log = CountedLog(MemoryLlmLog())
    finds = KeptFinds(kept)
    backend = RecordingBackend(ScriptedBackend(await _script(h)), recording)
    await _run(
        ModelManager(settings, backend, log),
        log,
        lambda case_id: finds.keeping(case_id, _family),
        "record",
    )
    return recording, kept


async def test_the_command_replays_with_nothing_running_and_saves(
    reyes: InMemory,
    make_settings: MakeSettings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    recording, kept = await _recorded(reyes, make_settings(), tmp_path)
    saved = tmp_path / "lessons.json"
    monkeypatch.setenv("KAKO_RECORDED_RESPONSES", str(recording))
    monkeypatch.setattr(lesson_test, "KeptFinds", partial(KeptFinds, kept))
    monkeypatch.setattr(lesson_test, "RESULTS", saved)
    get_settings.cache_clear()

    async def kako(*args: str) -> tuple[int, str, str]:
        code = await asyncio.to_thread(main, ["lesson-test", *args])
        out, err = capsys.readouterr()
        return code, out, err

    code, out, _ = await kako("--save")
    assert code == 0
    assert "The three-way test (replay): 14 bills" in out
    read = read_lesson_run(saved)
    assert read is not None
    assert read.arms["meko"].lessons_right == 8

    code, out, _ = await kako("--only", "l1,t4")
    assert (code, "2 bills" in out) == (0, True)
    assert "leave out --only" in (await kako("--only", "l1", "--save"))[2]
    assert "No such bills: l9" in (await kako("--only", "l9"))[2]
    # What Meko said about one bill is gone: that answer counts as a miss, and the score is saved.
    lost = json.loads(kept.read_text(encoding="utf-8"))
    del lost["l1"]
    kept.write_text(json.dumps(lost), encoding="utf-8")
    code, _, err = await kako("--save")
    assert (code, "1 answers failed: each counts as a miss" in err) == (1, True)
    read = read_lesson_run(saved)
    assert read is not None
    assert (read.arms["meko"].lessons_right, read.arms["meko"].failed) == (7, 1)

    # Recording needs a limit, and a datapack for nothing but shared lessons.
    monkeypatch.setenv("KAKO_MODEL_MODE", "record")
    monkeypatch.setenv("KAKO_ANTHROPIC_API_KEY", "not-a-key")
    get_settings.cache_clear()
    assert "--max-usd" in (await kako())[2]
    assert "No shared datapack is set" in (await kako("--max-usd", "0.01"))[2]
    get_settings.cache_clear()


def test_a_saved_score_is_checked(tmp_path: Path) -> None:
    path = tmp_path / "lessons.json"
    assert read_lesson_run(path) is None
    path.write_text(json.dumps({"arms": {"nothing": {}}}), encoding="utf-8")
    with pytest.raises(ResultsError, match="arms are"):
        read_lesson_run(path)
    path.write_text(json.dumps({"arms": {arm: {} for arm in ARMS}}), encoding="utf-8")
    with pytest.raises(ResultsError, match="nothing"):
        read_lesson_run(path)
