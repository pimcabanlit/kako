"""A bill asked about in a session, through the API with a scripted model (docs/architecture.md, "A
bill in a session"): Carlo asks how to pay the hospital, and what Jun found out on another laptop is
one of the ways, held for Carlo's yes. Kept, it is in every later session's brief; refused, it isn't
raised again; withdrawn, it is no longer offered. Two databases, one shared datapack."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kako.agents.chat import ChatReply, ChatRequest
from kako.lessons.share import sync_lessons
from kako.meko.fake import FakeMeko
from tests.conftest import MakeSettings
from tests.integration.test_bill_api import _get, _kako, _post, _rows
from tests.integration.test_lessons import PLACE, Home, _home, _now, _shared, another
from tests.support.models import ScriptedBackend, calls

__all__ = ["another"]  # the second database, a fixture
pytestmark = pytest.mark.integration

ASKS = (
    "Carlo here. Nanay is at San Roque Hospital and the bill is ₱70,000, due January 12. A lending "
    "app says nothing now, 6 payments, 6% added every month, and they keep 15% first. How do we "
    "pay it?"
)
COMPARE = {
    "amount": "said:70000", "kind": "hospital", "place": PLACE, "on": "2027-01-12",
    "offers": [
        {"name": "Lending app", "now": "none", "payments": "said:6", "monthly": "said:6%",
         "kept": "said:15%"},
    ],
}  # fmt: skip
WITH_JUN = (
    "Before you sign with the app, ask the billing desk for a promissory note: 30% now, "
    "₱21,000.00, and the rest in 6 payments of ₱8,166.67. Jun shared that with the family, and "
    "nobody has tried it since. It adds nothing to the bill. The app adds ₱42,000.00 and brings "
    "Mara home 2 months later. The desk may still say no."
)


def _answer(reply: str, sources: list[str], kind: str = "advise") -> ChatReply:
    return calls(
        (
            "submit_answer",
            {
                "kind": kind, "reply": reply, "sources": sources, "options": [],
                "recommended": "", "resolution": None, "why": "", "topic": "the hospital bill",
                "asks": "",
            },
        )
    )  # fmt: skip


def _script(**turns: tuple[str, list[str]]) -> dict[str, Any]:
    """Each turn compares the bill, then answers; `look_up` turns answer straight away."""
    script: dict[str, Any] = {}
    for seed, (reply, sources) in turns.items():
        if sources and sources[0].startswith("lesson:"):
            script[f"{seed}/orchestrator/1"] = _answer(reply, sources, "look_up")
        else:
            script[f"{seed}/orchestrator/1"] = calls(("compare_ways_to_pay", COMPARE))
            script[f"{seed}/orchestrator/2"] = _answer(reply, sources)
    return script


def _sent(model: ScriptedBackend, key: str) -> ChatRequest:
    return next(request for k, _, request in model.requests if k == key)


async def _session(api: Any) -> str:
    made = await api.post("/api/v1/sessions", json={"title": "The hospital"})
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


async def _turn(api: Any, session: str, home: Home, message: str = ASKS, code: int = 200) -> Any:
    body = {"message": message, "person_id": str(home.people["Carlo"])}
    return await _post(api, f"sessions/{session}/turns", body, code=code)


async def test_what_jun_learned_reaches_carlo_s_question(
    migrated: AsyncEngine, another: AsyncEngine, make_settings: MakeSettings
) -> None:
    family = FakeMeko()
    jun, carlo = await _home(migrated), await _home(another)
    lesson_id = await _shared(jun, family)
    facts, decisions = await _rows(carlo, "fact"), await _rows(carlo, "decision")
    without_it = "All of it now would empty the savings. The app adds ₱42,000.00 to the bill."
    known = "Jun's way: 30% now and the rest in 6 payments, with no interest. Not asked for yet."
    model = ScriptedBackend(
        _script(
            t1=(WITH_JUN, ["way:B1-3", "way:B1-2", "said"]),
            t2=(WITH_JUN, ["way:B1-3", "way:B1-2"]),
            t3=(known, ["lesson:L1"]),
            t4=(without_it, ["way:B1-2"]),
        )
    )
    async with _kako(carlo, make_settings, family, model=model) as api:
        session = await _session(api)
        said = await _turn(api, session, carlo)
        assert (said["flagged"], said["options"], said["not_proposed"]) == ([], [], [])
        assert said["labels"] == ["Scenario, nothing saved"]
        assert [s["kind"] for s in said["sources"]] == ["way", "way", "conversation"]

        # The ways, as the screen shows them, with the bill as the bill screen's form takes it.
        (bill,) = said["bills"]
        assert bill["asked"]["place"] == PLACE
        assert [(w["name"], w["cost"], w["when"]["on"]) for w in bill["screen"]["ways"]] == [
            ("All of it now", "₱0.00", None),
            ("Lending app", "₱42,000.00", "2028-05-03"),
            ("Ask for a promissory note at the billing desk", "₱0.00", "2028-03-03"),
        ]
        assert bill["screen"]["ways"][2]["lesson"] == {
            "id": None, "ask_for": "a promissory note at the billing desk",
            "state": "Jun shared, not kept here yet", "went": "heard, not tried by anyone yet",
        }  # fmt: skip
        # What the model was told: the lesson as data, and that nothing is saved.
        (told,) = [
            m.content for m in _sent(model, "t1/orchestrator/2").messages if m.role == "tool"
        ]
        assert '<data source="shared-lesson">Ask for a promissory note' in told
        assert "It is held for a person's yes" in told

        # Held for Carlo's yes, and nothing written: no lesson, no decision, no fact.
        (held,) = said["changes"]
        assert held["kind"] == "lesson"
        (pending,) = await _get(api, "proposals")
        assert (pending["id"], pending["status"]) == (held["proposal_id"], "pending")
        assert pending["explanation"].startswith("Keep the lesson Jun shared about a hospital bill")
        assert await _rows(carlo, "lesson") == 0
        assert (await _rows(carlo, "fact"), await _rows(carlo, "decision")) == (facts, decisions)

        # Asked again before the yes: the same proposal, not a second one. Kept with the turn, too.
        again = await _turn(api, session, carlo)
        assert again["changes"] == said["changes"]
        assert await _rows(carlo, "proposal WHERE kind = 'lesson'") == 1
        turns = (await _get(api, f"sessions/{session}/turns"))["turns"]
        assert [t["answer"]["bills"][0]["screen"] for t in turns] == [bill["screen"]] * 2
        steps = [s["tool"] for s in turns[0]["steps"]]
        assert steps[0] == "compare_ways_to_pay"

        # The bill screen reads the same bill from it.
        assert (await _post(api, "bill", bill["asked"]))["amount"] == "₱70,000.00"

        yes = {"proposal_ids": [held["proposal_id"]], "person_id": str(carlo.people["Carlo"])}
        await _post(api, "proposals/approve", yes)
        (kept,) = (await _get(api, "lessons"))["lessons"]
        assert (kept["state"], kept["own"]) == ("from Jun", False)

        # From now on it is in the brief, and an answer cites it with no lookup at all.
        asked = await _turn(api, session, carlo, "What do we know about paying San Roque?")
        assert (asked["flagged"], asked["changes"], asked["bills"]) == ([], [], [])
        assert [(s["kind"], s["ref"]) for s in asked["sources"]] == [("lesson", "lesson:L1")]
        assert asked["labels"] == []
        brief = _sent(model, "t3/orchestrator/1").messages[-1].content
        assert "- L1: <data" in brief

        # Jun takes it back; Carlo's next check learns it, and it is no longer a way to pay.
        await _withdrawn(jun, family, lesson_id)
        await sync_lessons(carlo.engine, family, carlo.id, now=_now(40))
        last = await _turn(api, session, carlo)
        assert [w["name"] for w in last["bills"][0]["screen"]["ways"]] == [
            "All of it now", "Lending app",
        ]  # fmt: skip
        assert (last["flagged"], last["changes"]) == ([], [])
        brief = _sent(model, "t4/orchestrator/1").messages[-1].content
        assert "so don't count on it" in brief
        assert "- L1:" not in brief


async def _withdrawn(jun: Home, family: FakeMeko, lesson_id: Any) -> None:
    from kako.db.lesson_store import withdraw

    async with jun.engine.begin() as conn:
        await withdraw(
            conn, jun.id, lesson_id, person_id=jun.people["Jun"], on=_now(0).date(),
            words="The desk stopped taking notes.", now=_now(30),
        )  # fmt: skip
    report = await sync_lessons(jun.engine, family, jun.id, now=_now(31))
    assert report.problems == []


async def test_a_no_is_kept(
    migrated: AsyncEngine, another: AsyncEngine, make_settings: MakeSettings
) -> None:
    family = FakeMeko()
    jun, carlo = await _home(migrated), await _home(another)
    await _shared(jun, family)
    app_only = "The app adds ₱42,000.00 to the bill. Ask the desk what else they take."
    model = ScriptedBackend(
        _script(
            t1=(WITH_JUN, ["way:B1-3"]),
            t2=(app_only, ["way:B1-2"]),
            t3=("Ask the desk what they take.", ["said"]),
        )
    )
    async with _kako(carlo, make_settings, family, model=model) as api:
        session = await _session(api)
        (held,) = (await _turn(api, session, carlo))["changes"]
        no = {"proposal_ids": [held["proposal_id"]], "person_id": str(carlo.people["Carlo"])}
        await _post(api, "proposals/reject", no)
        said = await _turn(api, session, carlo)
        assert (len(said["bills"][0]["screen"]["ways"]), said["changes"]) == (2, [])
        # A comparison the answer doesn't cite isn't shown.
        assert (await _turn(api, session, carlo))["bills"] == []
    assert await _rows(carlo, "lesson") == 0
    async with carlo.engine.connect() as conn:
        used = await conn.execute(text("SELECT DISTINCT outcome FROM agent_step"))
        assert [outcome for (outcome,) in used] == ["ok"]


async def test_without_the_family_the_bill_is_still_worked_out(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    home = await _home(migrated)
    reply = "The app adds ₱42,000.00 to the bill."
    model = ScriptedBackend(_script(t1=(reply, ["way:B1-2"]), t2=(reply, ["way:B1-2"])))
    async with _kako(home, make_settings, model=model) as api:
        said = await _turn(api, await _session(api), home)
        assert (len(said["bills"][0]["screen"]["ways"]), said["changes"]) == (2, [])
    async with _kako(home, make_settings, down=True, model=model) as api:
        said = await _turn(api, await _session(api), home)
        assert (len(said["bills"][0]["screen"]["ways"]), said["not_proposed"]) == (2, [])
    tools = [m.content for _, _, r in model.requests for m in r.messages if m.role == "tool"]
    assert any("couldn't be read just now" in t for t in tools)
    assert not any("hung up" in t for t in tools)
    assert json.dumps(said)
