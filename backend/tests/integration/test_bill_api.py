"""The bill screen and the lessons behind it, through the API (docs/build-plan.md, Phase 5c, task
5): a ₱70,000 hospital bill set out each way it can be paid, a way an adult chooses kept as a
decision, and a lesson that starts in Jun's Kako, is found and kept in Carlo's, decides his next
bill, comes back as "it held" and is withdrawn. Two databases and one shared datapack, as on two
laptops. No model is asked."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kako.agents.recorded import ChatBackend
from kako.api.app import create_app
from kako.api.sessions import Services
from kako.dreaming.promotion import propose_promotions
from kako.lessons.document import LessonDoc, WithdrawnDoc, read
from kako.meko.adapter import Meko
from kako.meko.client import MekoError
from kako.meko.fake import FakeMeko
from tests.conftest import MakeSettings
from tests.integration.test_history_api import _no_meko
from tests.integration.test_lessons import HIS_WORDS, PLACE, Home, _home, another

__all__ = ["another"]  # the second database, a fixture
pytestmark = pytest.mark.integration

APP = {"name": "The lending app", "months": "6", "monthly": "6%", "kept": "15%"}
NOTE = {"name": "The hospital's note", "down": "30%", "months": "6"}
BILL = {"amount": "70,000", "on": "2027-01-12", "place": PLACE, "offers": [APP]}
ASK_FOR = "a promissory note at the billing desk"
LESSON = {
    "place": PLACE,
    "ask_for": ASK_FOR,
    "terms": {"down": "30%", "months": "6"},
    "words": HIS_WORDS,
}


@asynccontextmanager
async def _kako(
    home: Home,
    make_settings: MakeSettings,
    shared: Meko | None = None,
    *,
    down: bool = False,
    model: ChatBackend | None = None,
) -> AsyncIterator[httpx.AsyncClient]:
    """One person's Kako; `shared` is the family datapack, if they set one."""

    def backend() -> ChatBackend:
        return model or pytest.fail("no model")

    @asynccontextmanager
    async def family(_log: Any, _max: int) -> AsyncIterator[Meko | None]:
        if down:
            raise MekoError("the server hung up")
        yield shared

    settings = make_settings(model_strong="kako-strong", model_fast="kako-fast")
    async with httpx.AsyncClient() as http:
        app = create_app(settings)
        app.state.services = Services(
            settings, home.engine, _no_meko, backend, http, asyncio.Lock(),
            open_shared=family if shared or down else None,
        )  # fmt: skip
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as api:
            yield api


async def _post(api: httpx.AsyncClient, path: str, body: Any = None, *, code: int = 200) -> Any:
    response = await api.post(f"/api/v1/{path}", json=body or {})
    assert response.status_code == code, response.text
    return response.json()


async def _get(api: httpx.AsyncClient, path: str) -> Any:
    response = await api.get(f"/api/v1/{path}")
    assert response.status_code == 200, response.text
    return response.json()


async def _rows(home: Home, table: str) -> int:
    async with home.engine.connect() as conn:
        return int((await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())  # noqa: S608


async def test_one_bill_each_way_and_the_way_an_adult_chooses(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    home = await _home(migrated)
    decisions, sessions = await _rows(home, "decision"), await _rows(home, "session")
    asked = {**BILL, "offers": [APP, NOTE]}
    async with _kako(home, make_settings) as api:
        screen = await _post(api, "bill", asked)
        assert (screen["amount"], screen["goal"]) == ("₱70,000.00", "Mara comes home for good")
        assert screen["without"]["on"] == "2028-01-03"
        assert [(w["name"], w["cost"], w["when"]["on"]) for w in screen["ways"]] == [
            ("All of it now", "₱0.00", None),
            ("The lending app", "₱42,000.00", "2028-05-03"),
            ("The hospital's note", "₱0.00", "2028-03-03"),
        ]
        # Looking saves nothing.
        assert await _rows(home, "decision") == decisions
        assert await _rows(home, "session") == sessions

        choice = {
            **asked, "chosen": "The hospital's note", "person_id": str(home.people["Jun"]),
            "words": "No interest, and Mara loses two months less.",
        }  # fmt: skip
        first = await _post(api, "bill/choose", choice)
        assert first["already"] is False
        again = await _post(api, "bill/choose", choice)
        assert again == {**first, "already": True}

        found = next(
            d
            for d in (await _get(api, "decisions"))["decisions"]
            if d["id"] == first["decision_id"]
        )
        assert found["question"] == (
            "How do we pay a hospital bill of ₱70,000.00 at San Roque Hospital?"
        )
        assert (found["on"], found["session_id"], found["session_title"]) == (
            "2027-01-12", None, "The bill screen",
        )  # fmt: skip
        assert found["reasoning"] == choice["words"]
        assert [(o["label"], o["reason"]) for o in found["options"]] == [
            ("The hospital's note", None),
            ("All of it now", "The savings run out on the way"),
            ("The lending app", "It costs ₱42,000.00 more, and the goal comes 2 months later"),
        ]
        assert (found["lessons"], found["revisit"]) == ([], [])
        # The row that holds the decision isn't a conversation: no list shows it as one.
        assert (await _get(api, "sessions")) == []
        async with home.engine.connect() as conn:
            row = (await conn.execute(text("SELECT id FROM session"))).scalar_one()
        assert (await api.get(f"/api/v1/sessions/{row}/turns")).status_code == 404

        # Two more bills are not two sessions the decision has held through, so nobody is asked to
        # share it.
        for amount in ("5,000", "6,000"):
            await _post(api, "bill/choose", {**choice, "amount": amount})
        async with home.engine.begin() as conn:
            later = datetime.now(UTC) + timedelta(days=1)
            assert await propose_promotions(conn, home.id, now=later) == []
        events = (await _get(api, "timeline"))["events"]
        assert [e["kind"] for e in events if e["title"] == found["question"]] == ["decision"]


async def test_what_the_bill_screen_refuses(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    home = await _home(migrated)
    his = str(home.people["Jun"])
    choice = {**BILL, "chosen": "The lending app", "words": "It is quick.", "person_id": his}
    async with _kako(home, make_settings) as api:
        for change, why in [
            ({"amount": "seventy"}, "an amount in pesos"),
            ({"on": "2026-12-02"}, "the plan before that is past"),
            ({"on": "2028-12-04"}, "in the 24 months after it"),
            ({"kind": "party"}, "isn't a kind of bill"),
            ({"offers": [{**APP, "months": "0"}]}, "payment"),
            ({"offers": [APP, APP]}, "share a name"),
        ]:  # fmt: skip
            said = await _post(api, "bill", {**BILL, **change}, code=422)
            assert why in str(said["detail"]), said
        await _post(api, "bill", {**BILL, "surprise": 1}, code=422)
        await _post(api, "bill", {**BILL, "household_id": str(uuid.uuid4())}, code=404)
        plain = await api.post("/api/v1/bill", content="{}", headers={"content-type": "text/plain"})
        assert plain.status_code in (415, 422)

        for change, why in [
            ({"chosen": "All of it now"}, "the savings run out on the way"),
            ({"chosen": "A cousin"}, "isn't one of the ways"),
            ({"person_id": str(home.people["Lia"])}, "adult"),
            ({"person_id": str(uuid.uuid4())}, "isn't in this household"),
        ]:  # fmt: skip
            said = await _post(api, "bill/choose", {**choice, **change}, code=409)
            assert why in said["detail"], said
        await _post(api, "bill/choose", {**choice, "words": " "}, code=422)
        assert await _rows(home, "session") == 0  # each refusal left nothing behind


async def test_a_lesson_from_jun_s_kako_decides_carlo_s_bill(
    migrated: AsyncEngine, another: AsyncEngine, make_settings: MakeSettings
) -> None:
    family = FakeMeko()
    jun, carlo = await _home(migrated), await _home(another)
    facts = await _rows(jun, "fact")
    his, hers = {"person_id": str(jun.people["Jun"])}, {"person_id": str(carlo.people["Carlo"])}
    async with (
        _kako(jun, make_settings, family) as juns,
        _kako(carlo, make_settings, family) as carlos,
    ):
        # Jun keeps what he learned; told twice, it is one lesson.
        assert await _get(juns, "lessons") == {"sharing": True, "lessons": []}
        lesson = await _post(juns, "lessons", {**LESSON, **his})
        assert (lesson["title"], lesson["own"], lesson["shared_by"], lesson["went"]) == (
            "A hospital bill at San Roque Hospital: ask for a promissory note at the billing desk",
            True, "Jun", "not asked for yet",
        )  # fmt: skip
        assert (lesson["tested"], lesson["offer"], lesson["shared"]) == (None, None, False)
        assert (await _post(juns, "lessons", {**LESSON, **his}))["id"] == lesson["id"]

        # Beside what he really paid: better, so an offer to share it waits for him.
        paid = {
            "bill": "60,000",
            "on": "2026-11-28",
            "paid": {k: APP[k] for k in APP if k != "name"},
        }
        tried = await _post(juns, f"lessons/{lesson['id']}/test", paid)
        assert (tried["words"], tried["passed"], tried["offered"]) == (
            "₱36,000.01 less, and the goal 1 month sooner", True, True,
        )  # fmt: skip
        assert (tried["paid"]["when"]["on"], tried["lesson"]["when"]["on"]) == (
            "2028-04-28", "2028-03-28",
        )  # fmt: skip
        (kept,) = (await _get(juns, "lessons"))["lessons"]
        assert (kept["tested"], kept["offer"], [e["kind"] for e in kept["events"]]) == (
            True, "pending", ["tested"],
        )  # fmt: skip
        # Nothing has left yet.
        assert family.documents == {}
        assert await _post(carlos, "lessons/find", {"place": PLACE}) == []
        (offer,) = await _get(juns, "proposals")
        assert (offer["kind"], offer["evidence"][0]["quote"].splitlines()[0]) == (
            "promote", f"# A way to pay a hospital bill at {PLACE}",
        )  # fmt: skip
        yes = {"proposal_ids": [offer["id"]], "confirm_promotion": True, **his}
        await _post(juns, "proposals/approve", yes)
        assert [type(read(d.text)) for d in family.documents.values()] == [LessonDoc]

        # Carlo's next bill: what the family knows about this desk, and only this desk.
        assert await _post(carlos, "lessons/find", {"place": "San Pedro Hospital"}) == []
        (found,) = await _post(carlos, "lessons/find", {"place": "san  roque hospital"})
        assert (found["shared_by"], found["ask_for"], found["kept"]) == ("Jun", ASK_FOR, False)
        assert found["standing"] == "heard, not tried by anyone yet"
        # Seen is not kept: the bill has no such way until Carlo says so.
        assert len((await _post(carlos, "bill", BILL))["ways"]) == 2
        # What is kept is what was read: another version is refused, and nothing is kept.
        keep = {"place": PLACE, "ref": found["ref"], "version": found["version"], **hers}
        other = await _post(carlos, "lessons/keep", {**keep, "version": "0" * 64}, code=409)
        assert "says something else now" in other["detail"]
        assert (await _get(carlos, "lessons"))["lessons"] == []
        mine = await _post(carlos, "lessons/keep", keep)
        assert (mine["own"], mine["state"], mine["ref"]) == (False, "from Jun", lesson["ref"])
        (found,) = await _post(carlos, "lessons/find", {"place": PLACE})
        assert found["kept"] is True

        way = (await _post(carlos, "bill", BILL))["ways"][-1]
        assert (way["name"], way["cost"], way["when"]["on"], way["soonest"]) == (
            f"Ask for {ASK_FOR}", "₱0.00", "2028-03-03", True,
        )  # fmt: skip
        assert way["lesson"] == {
            "id": mine["id"], "ask_for": ASK_FOR, "state": "from Jun", "went": "not asked for yet",
        }  # fmt: skip
        choice = {**BILL, **hers, "chosen": way["name"], "words": "Jun's way costs nothing more."}
        chosen = await _post(carlos, "bill/choose", choice)

        async def decision() -> Any:
            every = (await _get(carlos, "decisions"))["decisions"]
            return next(d for d in every if d["id"] == chosen["decision_id"])

        rests_on = {"title": mine["title"], "shared_by": "Jun", "withdrawn_on": None}
        assert ((await decision())["lessons"], (await decision())["revisit"]) == ([rests_on], [])

        # It held, and Carlo says the others may know.
        went = {**hers, "outcome": "held", "words": "They took 21,000.", "tell_others": True}
        mine = await _post(carlos, f"lessons/{mine['id']}/went", went)
        assert mine["went"] == "held 1 of 1 time, last tried on Dec 3, 2026"
        (found,) = await _post(juns, "lessons/find", {"place": PLACE})
        assert (found["standing"], found["kept"]) == (
            "held 1 of 1 time, last tried on Dec 3, 2026", True,
        )  # fmt: skip
        assert not any("21,000" in d.text for d in family.documents.values())  # his words stay

        # Jun takes it back. Carlo's Kako learns it on its next check, and names what used it.
        over = {**his, "words": "The desk stopped taking notes."}
        assert await _post(juns, f"lessons/{lesson['id']}/withdraw", over) == {"relied": []}
        assert any(isinstance(read(d.text), WithdrawnDoc) for d in family.documents.values())
        assert await _post(carlos, "lessons/find", {"place": PLACE}) == []
        checked = await _post(carlos, "lessons/check")
        assert (checked["waiting"], checked["problems"]) == (0, [])
        (ended,) = checked["ended"]
        assert (ended["title"], ended["shared_by"]) == (mine["title"], "Jun")
        assert [(r["kind"], r["id"]) for r in ended["relied"]] == [
            ("decision", chosen["decision_id"])
        ]
        (gone,) = (await _get(carlos, "lessons"))["lessons"]
        assert gone["withdrawn_on"] == "2026-12-03"
        assert [r["id"] for r in gone["relied"]] == [chosen["decision_id"]]
        found = await decision()
        assert found["lessons"] == [{**rests_on, "withdrawn_on": "2026-12-03"}]
        assert [(c["label"], c["title"]) for c in found["revisit"]] == [
            ("withdrawn", mine["title"])
        ]
        # The way is no longer offered, and the lesson takes nothing more.
        assert len((await _post(carlos, "bill", BILL))["ways"]) == 2
        said = await _post(carlos, f"lessons/{mine['id']}/went", went, code=409)
        assert "withdrawn on Dec 3, 2026" in said["detail"]

    # None of it touched the facts of either household.
    for home in (jun, carlo):
        assert await _rows(home, "fact") == facts


async def test_what_the_lessons_api_refuses(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    home = await _home(migrated)
    his = {"person_id": str(home.people["Jun"])}
    child = {"person_id": str(home.people["Lia"])}
    async with _kako(home, make_settings) as api:
        # With no family datapack, lessons are the household's own.
        assert await _get(api, "lessons") == {"sharing": False, "lessons": []}
        for path in ("lessons/find", "lessons/check"):
            said = await _post(api, path, {"place": PLACE} if "find" in path else None, code=503)
            assert "No family datapack is set" in said["detail"]

        said = await _post(api, "lessons", {**LESSON, **child}, code=409)
        assert "only an adult" in said["detail"]
        terms = {"down": "30%", "months": "9"}  # nobody said 9
        said = await _post(api, "lessons", {**LESSON, **his, "terms": terms}, code=409)
        assert "V-09" in said["detail"]
        await _post(api, "lessons", {**LESSON, **his, "terms": {"months": "soon"}}, code=422)
        await _post(api, "lessons", {**LESSON, **his, "kind": "party"}, code=422)
        assert await _rows(home, "proposal WHERE kind = 'lesson'") == 0

        lesson = await _post(api, "lessons", {**LESSON, **his})
        one = f"lessons/{lesson['id']}"
        paid = {"bill": "60,000", "on": "2026-11-28", "paid": {"months": "6", "monthly": "6%"}}
        said = await _post(api, f"{one}/test", {**paid, "on": "2026-12-04"}, code=422)
        assert "hasn't come yet" in said["detail"]
        # Keeping one names the page that was read.
        await _post(api, "lessons/keep", {"place": PLACE, "ref": lesson["ref"], **his}, code=422)
        # It passes, and there is nobody to share it with.
        tried = await _post(api, f"{one}/test", paid)
        assert (tried["passed"], tried["offered"]) == (True, False)
        went = {"outcome": "held", "words": "Yes."}
        await _post(api, f"{one}/went", {**went, **child}, code=409)
        await _post(api, f"lessons/{uuid.uuid4()}/went", {**went, **his}, code=404)
        await _post(api, f"lessons/{uuid.uuid4()}/withdraw", {"words": "No.", **his}, code=404)

    async with _kako(home, make_settings, down=True) as api:
        said = await _post(api, "lessons/find", {"place": PLACE}, code=502)
        assert said["detail"].startswith("Meko didn't answer: ")
        await _post(api, "lessons/find", {"place": "  "}, code=422)
