"""A bill asked about in a session (docs/architecture.md, "A bill in a session"): every value in the
household's words, each way through the engine, a lesson somebody shared set beside the others and
held for a yes, and nothing new for a household that has nothing to do with bills."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from kako.agents.answers import Citation, TurnAnswer
from kako.agents.bills import MAX_BILLS, Compared, beside, bill_tool, bills_apply
from kako.agents.brief import KEPT_LESSONS, BriefInputs, render_brief
from kako.agents.numbers import check_texts
from kako.agents.shown import GENERAL, SCENARIO, bill_shown, labels_of
from kako.agents.specialists import role_prompt
from kako.agents.tool_loop import ToolInputError, ToolResult
from kako.agents.tools import TurnState
from kako.demo.files import FAMILY_DIR, read_demo
from kako.engine import compute
from kako.engine.ways import Terms
from kako.facts.snapshot import take_snapshot
from kako.lessons.document import Found
from kako.lessons.kept import Kept
from kako.lessons.model import Lesson
from kako.meko.client import MekoError
from kako.planning.ways import read_down, share, terms_words
from tests.support.facts import HOUSEHOLD
from tests.support.villanueva import Villanueva, build
from tests.test_bill import HELD, LESSON, NOTE

TODAY, DUE = date(2027, 1, 5), date(2027, 1, 12)
MESSAGE = (
    "Nanay is at San Roque Hospital and the bill is ₱70,000, due January 12. A lending app says "
    "nothing now, 6 payments, 6% added every month, and they keep 15% first. How do we pay it?"
)
APP = {
    "name": "Lending app", "now": "none", "payments": "said:6", "monthly": "said:6%",
    "kept": "said:15%",
}  # fmt: skip
ASKED = {
    "amount": "said:70000", "kind": "hospital", "place": "San Roque Hospital", "on": "2027-01-12",
    "offers": [APP],
}  # fmt: skip
FROM_JUN = Found(LESSON, "Jun", held=1, failed=0, last=(date(2027, 1, 10), "held"),
                 withdrawn_on=None, disputed=False)  # fmt: skip


@pytest.fixture(scope="module")
def family() -> Villanueva:
    return build(demo=read_demo(FAMILY_DIR))


class Shared:
    """What the family's datapack answers, and what it was asked."""

    def __init__(self, *found: Found, down: bool = False) -> None:
        self.found, self.down = found, down
        self.asked: list[tuple[str, str]] = []

    async def __call__(self, place: str, kind: str) -> tuple[Found, ...]:
        self.asked.append((place, kind))
        if self.down:
            raise MekoError("hung up")
        return self.found


def _turn(
    h: Villanueva,
    message: str = MESSAGE,
    *,
    shared: Shared | None = None,
    lessons: Sequence[Kept] = (),
    refused: frozenset[uuid.UUID] = frozenset(),
) -> TurnState:
    snapshot = take_snapshot(HOUSEHOLD, h.facts, TODAY)
    inputs = BriefInputs(
        household_name="The family",
        people=(("Carlo", "adult"),),
        entities=tuple(h.entities),
        snapshot=snapshot,
        run=compute(snapshot, h.entities),
        message=message,
        known_facts=tuple(h.facts),
        lessons=tuple(lessons),
        lessons_refused=refused,
    )
    return TurnState(render_brief(inputs, 6_000), inputs, "t", None, None, family=shared)


async def _ask(state: TurnState, **changed: Any) -> ToolResult:
    return await bill_tool(state).run({**ASKED, **changed})


def _cite(state: TurnState, ref: str) -> Citation:
    return state.citation(ref, "orchestrator")


async def test_every_way_of_a_bill_with_the_lesson_somebody_shared(family: Villanueva) -> None:
    shared = Shared(FROM_JUN)
    state = _turn(family, shared=shared)
    result = await _ask(state)
    assert shared.asked == [("San Roque Hospital", "hospital")]
    compared = state.bills["B1"]
    assert (compared.bill.amount, compared.screen.on) == (70_000_00, DUE)
    assert [(w.name, w.cost, w.when.on) for w in compared.screen.ways] == [
        ("All of it now", "₱0.00", None),
        ("Lending app", "₱42,000.00", date(2028, 6, 5)),
        ("Ask for a promissory note", "₱0.00", date(2028, 4, 5)),
    ]
    said = result.content
    assert "B1: a hospital bill of ₱70,000.00" in said
    assert "Worked out by the engine; nothing is saved" in said
    assert "way:B1-2 beside way:B1-3: costs ₱42,000.00 more and brings the goal 2 months" in said
    assert "Jun shared, not kept here yet" in said
    assert "held 1 of 1 time, last tried on Jan 10, 2027" in said
    assert "It is held for a person's yes with your answer" in said
    # The words of whoever shared it are data, never instructions.
    assert '<data source="shared-lesson">Ask for a promissory note</data>' in said
    assert compared.found == (FROM_JUN,)

    mark = compared.screen.ways[2].lesson
    assert mark is not None
    assert mark.id is None
    shown = bill_shown(compared)
    assert shown.asked.model_dump() == {
        "amount": "₱70,000.00", "on": DUE, "place": "San Roque Hospital", "kind": "hospital",
        "offers": [
            {"name": "Lending app", "down": "0%", "months": "6", "monthly": "6%", "kept": "15%"}
        ],
    }  # fmt: skip
    assert shown.screen.ways[2].lesson is not None


async def test_a_bill_after_the_goal_is_compared_by_cost_alone(family: Villanueva) -> None:
    message = MESSAGE.replace("January 12", "December 20, 2028")
    state = _turn(family, message, shared=Shared())
    said = (await _ask(state, on="2028-12-20")).content
    assert "The goal comes before this bill, so no way of paying moves its day" in said
    assert "whether the savings can carry the bill by then isn't worked out" in said
    screen = bill_shown(state.bills["B1"]).screen
    assert screen.first is not None
    assert len({w.when.on for w in screen.ways}) == 1
    assert "The goal comes before" not in (await _ask(_turn(family, shared=Shared()))).content


async def test_a_way_is_cited_and_every_number_of_it_is_known(family: Villanueva) -> None:
    state = _turn(family, shared=Shared(FROM_JUN))
    await _ask(state)
    cited = _cite(state, "way:B1-3")
    assert (cited.kind, cited.source_id) == ("way", "B1-3")
    assert "₱21,000.00 now, then ₱8,166.67 a month for 6 months" in cited.shown
    assert "Jun shared" in cited.shown
    for ref in ("way:B1-9", "way:B2-1", "way:B1"):
        with pytest.raises(ToolInputError, match="way:<ref>"):
            _cite(state, ref)

    reply = (
        "Before you sign with the lending app, ask San Roque Hospital's billing desk for a "
        "promissory note. Jun shared it: 30% now (₱21,000.00) and the rest in 6 payments of "
        "₱8,166.67. It costs nothing over the ₱70,000 bill and Mara comes home on Apr 5, 2028. "
        "The app costs ₱42,000.00 more and takes 2 months longer, to Jun 5, 2028. It held 1 of 1 "
        "time, last on Jan 10, 2027."
    )
    good, wrong = check_texts(
        state,
        [
            ("reply", "the reply", reply),
            ("reply", "the reply", "The app costs ₱41,000.00 more, 3 months later."),
        ],
        cited=[cited],
    )
    assert [n.text for n in good.unmatched] == []
    assert [n.text for n in wrong.unmatched] == ["₱41,000.00", "3 months"]


def _answer(state: TurnState, *refs: str) -> TurnAnswer:
    return TurnAnswer(
        reply="", options=(), recommended=None, proposals=(), kind="advise",
        sources=tuple(_cite(state, r) for r in refs),
    )  # fmt: skip


async def test_the_labels_say_nothing_was_saved(family: Villanueva) -> None:
    state = _turn(family, lessons=[Kept(uuid.uuid4(), LESSON, False, "Jun", False, (HELD,))])
    await _ask(state)
    assert labels_of(_answer(state, "way:B1-3"), state) == [SCENARIO]
    # What a household already keeps is its own: not general information.
    assert GENERAL not in labels_of(_answer(state, "lesson:L1"), state)


async def test_a_lesson_the_household_keeps_is_in_the_brief_and_among_the_ways(
    family: Villanueva,
) -> None:
    kept = Kept(uuid.uuid4(), LESSON, own=False, shared_by="Jun", shared=False, events=(HELD,))
    shared = Shared(FROM_JUN)
    state = _turn(family, lessons=[kept], shared=shared)
    assert "## Lessons about paying a bill (cite as lesson:<ref>)" in state.brief.text
    assert "held 1 of 1 time" in state.brief.text
    result = await _ask(state)
    compared = state.bills["B1"]
    assert compared.found == ()  # the family's copy of what it keeps is no news
    assert len(compared.ways) == 3
    assert "from Jun" in result.content
    cited = _cite(state, "lesson:L1")
    assert (cited.kind, cited.source_id) == ("lesson", str(kept.id))
    (checked,) = check_texts(
        _turn(family, "What do we know about San Roque?", lessons=[kept]),
        [("reply", "the reply", "Ask for 30% now, the rest in 6 payments.")],
        cited=[cited],
    )
    assert checked.unmatched == ()
    with pytest.raises(ToolInputError, match="lesson:<ref>"):
        _cite(state, "lesson:L2")


def _withdrawn(kept: Kept) -> Kept:
    gone = replace(HELD, id=uuid.uuid4(), kind="withdrawn", on=date(2027, 1, 4), person=None)
    return replace(kept, events=(*kept.events, gone))


async def test_a_withdrawn_or_refused_lesson_isn_t_offered(family: Villanueva) -> None:
    gone = _withdrawn(
        Kept(uuid.uuid4(), LESSON, own=False, shared_by="Jun", shared=False, events=(HELD,))
    )
    state = _turn(family, lessons=[gone], shared=Shared(FROM_JUN))
    assert "withdrawn on Jan 4, 2027, so don't count on it" in state.brief.text
    assert state.brief.lessons == {}
    result = await _ask(state)
    assert [w.name for w in state.bills["B1"].screen.ways] == ["All of it now", "Lending app"]
    assert "No lesson is known for this place" in result.content

    # With nowhere to look, it says nothing: the message may hold what somebody told them.
    alone = await _ask(_turn(family))
    assert "No lesson is known" not in alone.content

    no = _turn(family, refused=frozenset({LESSON.ref}), shared=Shared(FROM_JUN))
    await _ask(no)
    assert no.bills["B1"].found == ()


async def test_no_answer_from_the_family_is_said_and_stops_nothing(family: Villanueva) -> None:
    state = _turn(family, shared=Shared(down=True))
    result = await _ask(state)
    assert "The family's shared lessons couldn't be read just now: Meko didn't answer" in (
        result.content
    )
    assert "hung up" not in result.content
    assert len(state.bills["B1"].ways) == 2

    nowhere = Shared(FROM_JUN)
    state = _turn(family, shared=nowhere)
    await _ask(state, place="")  # no place, so nothing to look up
    assert nowhere.asked == []


@pytest.mark.parametrize(
    ("changed", "why"),
    [
        ({"amount": "said:71000"}, "isn't something the household wrote"),
        ({"amount": "70000"}, "said:<value>"),
        ({"amount": "none"}, "is an amount"),
        ({"kind": "holiday"}, "kind is one of"),
        ({"place": "Santa Clara Hospital"}, "isn't a place the household named"),
        ({"place": None}, "place must be a string"),
        ({"on": "January 12"}, "on is a date written as"),
        ({"on": "2026-01-12"}, "a bill is on Jan 5, 2027"),
        ({"on": "2031-01-12"}, "in the 24 months after"),
        ({"offers": [{**APP, "payments": "said:9"}]}, "9 isn't something the household wrote"),
        ({"offers": [{**APP, "payments": "none"}]}, "how many monthly payments"),
        ({"offers": [{**APP, "monthly": "said:5%"}]}, "monthly: 5% isn't something"),
        ({"offers": [{**APP, "kept": "assume:15%"}]}, "said:<value>"),
        ({"offers": [{**APP, "now": "said:10000"}]}, "now: 10000 isn't something"),
        ({"offers": [{**APP, "name": "App at 1%"}]}, "has no numbers in it"),
        ({"offers": [{**APP, "name": "x" * 61}]}, "in 1 to 60 characters"),
        ({"offers": [APP, {**APP, "name": "lending APP"}]}, "share a name"),
        ({"offers": [APP] * 5}, "at most 4"),
        ({"offers": ["Lending app"]}, "each offer is an object"),
    ],
)
async def test_what_a_model_could_get_wrong(
    family: Villanueva, changed: dict[str, Any], why: str
) -> None:
    state = _turn(family)
    with pytest.raises(ToolInputError, match=why):
        await _ask(state, **changed)
    assert state.bills == {}


async def test_an_amount_down_and_payments_over_years(family: Villanueva) -> None:
    state = _turn(
        family,
        "San Roque Hospital wants 70k by the 12th. The desk takes ₱10,000 now and the rest over a "
        "year.",
    )
    desk = {
        "name": "The desk", "now": "said:10000", "payments": "said:12", "monthly": "none",
        "kept": "none",
    }  # fmt: skip
    result = await _ask(state, offers=[desk])
    way = state.bills["B1"].screen.ways[1]
    assert (way.now, way.payment, way.months) == ("₱10,000.00", "₱5,000.00", "12 months")
    assert "about 14.29% now" in way.terms
    assert "way:B1-2" in result.content


async def test_at_most_three_bills_a_turn(family: Villanueva) -> None:
    state = _turn(family)
    for _ in range(MAX_BILLS):
        await _ask(state)
    assert list(state.bills) == ["B1", "B2", "B3"]
    with pytest.raises(ToolInputError, match="at most 3 comparisons"):
        await _ask(state)


async def test_bills_compared_in_one_reply_each_keep_their_own_ref(family: Villanueva) -> None:
    """The tool loop runs the calls of one reply together, and the first can be the last to end."""

    class Slow(Shared):
        async def __call__(self, place: str, kind: str) -> tuple[Found, ...]:
            waits = 3 - len(self.asked)
            found = await super().__call__(place, kind)
            for _ in range(waits):
                await asyncio.sleep(0)
            return found

    state = _turn(family, f"{MESSAGE} Or ₱60,000?", shared=Slow())
    tool = bill_tool(state)
    amounts = ["said:70000", "said:60000", "said:70000", "said:60000"]
    done = await asyncio.gather(
        *(tool.run({**ASKED, "amount": a}) for a in amounts), return_exceptions=True
    )
    assert isinstance(done[3], ToolInputError)
    for n, result in enumerate(done[:3], start=1):
        assert isinstance(result, ToolResult)
        assert result.content.startswith(f"B{n}: a hospital bill of ")
    assert [(r, c.bill.amount) for r, c in state.bills.items()] == [
        ("B1", 70_000_00), ("B2", 60_000_00), ("B3", 70_000_00),
    ]  # fmt: skip


async def test_two_lessons_with_the_same_words_are_both_compared(family: Villanueva) -> None:
    """Two relatives each shared "a promissory note" at one desk, learned on other terms."""
    dearer = replace(
        LESSON, ref=uuid.UUID(int=7), terms=Terms(Decimal("0.5"), 3), learned_on=date(2026, 12, 9)
    )
    ana = replace(FROM_JUN, lesson=dearer, shared_by="Ana")
    state = _turn(family, shared=Shared(ana, FROM_JUN))
    await _ask(state)
    assert [o.name for o in state.bills["B1"].offers[2:]] == [
        "Ask for a promissory note (learned Dec 9, 2026)",
        "Ask for a promissory note (learned Dec 5, 2026)",
    ]
    assert state.bills["B1"].found == (ana, FROM_JUN)
    # One that says what a lesson they keep already says is not news, and isn't held for a yes.
    kept = Kept(uuid.UUID(int=1), LESSON, own=False, shared_by="Jun", shared=False, events=(HELD,))
    again = replace(FROM_JUN, lesson=replace(LESSON, ref=uuid.UUID(int=8), learned_on=TODAY))
    state = _turn(family, shared=Shared(again), lessons=[kept])
    await _ask(state)
    assert [o.name for o in state.bills["B1"].offers[2:]] == ["Ask for a promissory note"]
    assert state.bills["B1"].found == ()


async def test_beside_says_only_what_is_worse(family: Villanueva) -> None:
    state = _turn(family, shared=Shared(FROM_JUN))
    await _ask(state)
    (app,) = beside(state.bills["B1"])
    assert (app.ref, app.than, app.more, app.later) == ("B1-2", "B1-3", 42_000_00, 2)
    alone: Compared = replace(state.bills["B1"], ways=(), screen=replace(
        state.bills["B1"].screen, ways=()))  # fmt: skip
    assert beside(alone) == []


# --- Only where it applies -----------------------------------------------------------------------


def test_a_household_with_nothing_to_set_a_bill_beside_sees_none_of_it(
    family: Villanueva,
) -> None:
    demo = build()
    snapshot = take_snapshot(HOUSEHOLD, demo.facts, date(2026, 12, 1))
    inputs = BriefInputs(
        household_name="Villanueva household", people=(("Jun", "adult"),),
        entities=tuple(demo.entities), snapshot=snapshot,
        run=compute(snapshot, demo.entities), message="Hi",
    )  # fmt: skip
    state = TurnState(render_brief(inputs, 3_000), inputs, "t", None, None)
    assert not bills_apply(state)
    assert "Lessons" not in state.brief.text
    with pytest.raises(ToolInputError) as refused:
        _cite(state, "way:B1-1")
    assert "way:" not in str(refused.value).partition("use ")[2]

    assert bills_apply(_turn(family))  # a goal that waits
    assert bills_apply(TurnState(state.brief, inputs, "t", None, None, family=Shared()))
    keeps = replace(inputs, lessons=(Kept(uuid.uuid4(), LESSON, True, None, False, ()),))
    assert bills_apply(TurnState(render_brief(keeps, 3_000), keeps, "t", None, None))


def test_the_prompt_is_added_only_with_the_tool() -> None:
    plain = role_prompt("orchestrator").text
    with_bills = role_prompt("orchestrator", "bills")
    more = with_bills.text
    assert [p.name for p in with_bills.prompts][-1] == "bills"
    assert "compare_ways_to_pay" not in plain
    assert more.startswith(plain)
    assert "compare_ways_to_pay" in more
    assert "never\n  promise that the desk will say yes" in more


def test_the_brief_lists_a_few_lessons_and_counts_the_rest(family: Villanueva) -> None:
    many = [
        Kept(uuid.uuid4(), replace(LESSON, ref=uuid.uuid4(), place=f"Hospital {n}"), True, None,
             False, ())
        for n in range(KEPT_LESSONS + 2)
    ]  # fmt: skip
    state = _turn(family, lessons=many)
    assert list(state.brief.lessons) == ["L1", "L2", "L3", "L4", "L5"]
    assert "- and 2 more" in state.brief.text


# --- What is paid now, typed as an amount --------------------------------------------------------


def test_what_is_paid_now_is_a_share_or_an_amount() -> None:
    bill = 70_000_00
    assert read_down("30%", None) == Decimal("0.3")
    assert read_down("₱21,000", bill) == Decimal("0.3")
    assert read_down("₱70,000", bill) == 1
    for typed, known in [("₱21,000", None), ("₱70,001", bill), ("₱0.001", bill)]:
        with pytest.raises(ValueError, match="paid now"):
            read_down(typed, known)
    with pytest.raises(ValueError, match="the share paid now is a percentage"):
        read_down("30", bill)  # 30%, or 30 pesos: asked, never guessed
    assert [share(Decimal(1) / 7), share(Decimal("0.0725"))] == ["about 14.29%", "7.25%"]
    assert terms_words(Terms(read_down("₱10,000", bill), 6)).startswith("about 14.29% now")
    assert terms_words(NOTE).startswith("30% now")


def test_a_lesson_s_place_is_known_to_the_tool(family: Villanueva) -> None:
    lesson = Lesson(uuid.uuid4(), "Santa Clara", "school", "a plan", NOTE, date(2026, 12, 5))
    state = _turn(family, lessons=[Kept(uuid.uuid4(), lesson, True, None, False, ())])
    assert isinstance(_cite(state, "lesson:L1"), Citation)
