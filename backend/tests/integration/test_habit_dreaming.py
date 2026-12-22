"""Habits in dreaming, on Postgres with a scripted model (docs/build-plan.md, Phase 5b, task 4):
the run after Session 3 proposes a habit with its quotes, once, and only looks when there is a new
choice to read. No Meko: the demo's decisions here are the story's own rows."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kako.agents.brief_store import gather_brief
from kako.agents.chat import ModelError
from kako.db.fact_store import validate_household
from kako.db.metrics_read import read_dreams
from kako.db.proposal_store import ProposalError, approve, reject
from kako.dreaming import habit_store
from kako.dreaming.habit_store import Decided, _why
from kako.dreaming.habits import PastChoice
from kako.dreaming.job import DreamReport, end_session, run_dream
from kako.meko.fake import FakeMeko
from tests.conftest import MakeSettings
from tests.integration.test_promotion import DREAMT, _story
from tests.integration.test_proposals_api import _api
from tests.support.models import ScriptedBackend, calls

pytestmark = pytest.mark.integration

WHEN = "a family cost is coming"
DOES = "keeps cash for it instead of paying more on debt"
HABIT = f"When {WHEN}, the household {DOES}."
SLOT = "preference.habit:a-family-cost-is-coming"
QUOTES = {
    "c1": "The roof needs fixing before the big rains",
    "c2": "Lia starts school",
    "c3": "The family trip is coming in November",
}
KEY = "habits:2026-10-18"


def _habit(when: str = WHEN, does: str = DOES) -> dict[str, Any]:
    evidence = [{"choice": c, "quote": q} for c, q in QUOTES.items()]
    return {"when": when, "does": does, "evidence": evidence}


def _script(*habits: dict[str, Any], against: str = "", key: str = KEY) -> dict[str, Any]:
    """The finder hands in these; the checker sees each in every choice but `against`."""
    readings = [
        {
            "habit": f"h{n}",
            "choice": c,
            "applied": "yes",
            "did": "no" if c == against else "yes",
        }
        for n in range(1, len(habits) + 1)
        for c in QUOTES
    ]
    checked = calls(("submit_readings", {"readings": readings}))
    return {
        f"{key}/find/1": calls(("submit_habits", {"habits": list(habits)})),
        f"{key}/check#1/1": checked,
        f"{key}/check#2/1": checked,
    }


async def _dream(
    engine: AsyncEngine, make_settings: MakeSettings, session_id: uuid.UUID, script: dict[str, Any]
) -> tuple[DreamReport, ScriptedBackend]:
    settings = make_settings(model_strong="kako-strong", model_fast="kako-fast")
    backend = ScriptedBackend(script)
    run_id = await end_session(engine, session_id, DREAMT)
    return await run_dream(engine, FakeMeko(), settings, backend, run_id, now=DREAMT), backend


async def _proposal(engine: AsyncEngine, proposal_id: uuid.UUID | None) -> tuple[Any, list[Any]]:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT kind, status, payload, explanation FROM proposal WHERE id = :p"),
                {"p": proposal_id},
            )
        ).one()
        evidence = await conn.execute(
            text(
                "SELECT e.kind, e.quote, p.display_name FROM proposal_evidence e JOIN decision d "
                "ON d.id::text = e.ref JOIN person p ON p.id = e.person_id "
                "WHERE e.proposal_id = :p ORDER BY d.valid_from"
            ),
            {"p": proposal_id},
        )
        return row, list(evidence)


async def test_dreaming_after_session_3_proposes_the_habit_with_its_quotes(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with migrated.connect() as conn:
        household_id, people, sessions = await _story(conn)
    reworded = _habit("something big for the family is ahead", "holds on to its cash")
    report, backend = await _dream(
        migrated, make_settings, sessions["Session 3"], _script(_habit(), reworded)
    )
    assert report.habits is not None
    assert report.habits.error is None
    found, again = report.habits.outcomes
    assert (found.habit, found.status) == (HABIT, "proposed")
    # The same three choices in other words are the same habit: one proposal, not two.
    assert (again.status, again.proposal_id) == ("already", None)
    assert backend.keys() == [f"{KEY}/find/1", f"{KEY}/check#1/1", f"{KEY}/check#2/1"]
    assert found.proposal_id in report.proposed

    row, evidence = await _proposal(migrated, found.proposal_id)
    assert (row.kind, row.status) == ("preference_pattern", "pending")
    assert (row.payload["attribute"], row.payload["value"]) == ("preference.habit", HABIT)
    assert (row.payload["entity_id"], row.payload["valid_from"]) == (None, "2026-10-18")
    assert row.explanation == (
        "Dreaming noticed it in the household's choices in Session 1, Session 2 and Session 3, "
        "and none goes against it."
    )
    assert [(e.kind, e.quote, e.display_name) for e in evidence] == [
        (
            "decision",
            "The roof needs fixing before the big rains, and we want the cash ready for it.",
            "Jun",
        ),
        ("decision", "Lia starts school and we want cash on hand.", "Mara"),
        ("decision", "The family trip is coming in November, and we want cash for it.", "Jun"),
    ]
    async with migrated.connect() as conn:
        assert (await read_dreams(conn, household_id)).proposals == len(report.proposed)

    # Another session ends with no new choice: nothing new to read, so no model is asked.
    later, silent = await _dream(migrated, make_settings, sessions["Session 2"], {})
    assert (later.habits, silent.keys()) == (None, [])

    # Mara says yes: it is a fact of its own, beside the other preferences, and the brief names it.
    async with migrated.connect() as conn:
        assert found.proposal_id is not None
        await approve(
            conn,
            [found.proposal_id],
            person_id=people["mara"],
            decided_at=DREAMT + timedelta(hours=1),
        )
        await conn.commit()
        assert await validate_household(conn, household_id) == []
        brief, _ = await gather_brief(
            conn,
            None,
            household_id=household_id,
            on=date(2026, 12, 1),
            known_at=DREAMT + timedelta(days=1),
            message="",
            conversation_id=None,
            budget=6000,
        )
    line = next(x for x in brief.text.splitlines() if x.startswith(f"- {SLOT} = "))
    assert HABIT in line
    assert "proposed by dreaming, approved by Mara" in line


@pytest.mark.parametrize(
    ("habit", "against", "why"),
    [
        (_habit(), "c2", "they did otherwise in c2"),
        (_habit(does="keeps cash for three months"), "", "it holds a number"),
        (_habit(when="Lia needs something"), "", "it names a person"),
    ],
)
async def test_a_habit_that_doesnt_hold_is_listed_and_never_proposed(
    migrated: AsyncEngine,
    make_settings: MakeSettings,
    habit: dict[str, Any],
    against: str,
    why: str,
) -> None:
    async with migrated.connect() as conn:
        _, _, sessions = await _story(conn)
    report, _ = await _dream(
        migrated, make_settings, sessions["Session 3"], _script(habit, against=against)
    )
    assert report.habits is not None
    (outcome,) = report.habits.outcomes
    assert (outcome.status, outcome.proposal_id) == ("refused", None)
    assert why in outcome.reason
    async with migrated.connect() as conn:
        kept = (
            await conn.execute(
                text("SELECT counts->'habits' FROM dream_run WHERE id = :r"),
                {"r": report.dream_run_id},
            )
        ).scalar_one()
    assert kept["found"][0]["status"] == "refused"
    assert len(kept["read"]) == 3


async def test_a_no_is_final_and_a_failed_look_is_tried_again(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with migrated.connect() as conn:
        _, people, sessions = await _story(conn)
    # The model can't be asked: the run is done all the same, and says so.
    failed, _ = await _dream(
        migrated,
        make_settings,
        sessions["Session 1"],
        {"habits:2026-08-15/find/1": ModelError("no")},
    )
    assert failed.status == "done"
    assert failed.habits is not None
    assert failed.habits.error
    assert not failed.habits.outcomes
    # So the next run looks at the same choices, and finds it.
    report, _ = await _dream(migrated, make_settings, sessions["Session 3"], _script(_habit()))
    assert report.habits is not None
    (found,) = report.habits.outcomes
    assert found.proposal_id is not None
    async with migrated.connect() as conn:
        await reject(conn, [found.proposal_id], person_id=people["mara"], decided_at=DREAMT)
        await conn.commit()
        # As if the next run had something new to read.
        await conn.execute(text("UPDATE dream_run SET counts = counts - 'habits'"))
        await conn.commit()
    reworded = _script(_habit("a cost for the family is near"), key="habits:2026-09-15")
    after, _ = await _dream(migrated, make_settings, sessions["Session 2"], reworded)
    assert after.habits is not None
    assert [h.status for h in after.habits.outcomes] == ["already"]


def test_the_explanation_stays_short_however_long_the_history() -> None:
    choice = PastChoice("c1", "s", date(2026, 8, 15), "Jun", "?", ("A",), "A", "because")
    seen = [Decided(choice, uuid.uuid4(), None, f"{n} " + "x" * 118) for n in range(40)]
    assert len(_why(seen)) < 400
    assert "in earlier sessions, 37 x" in _why(seen)


async def test_a_habit_the_proposal_store_refuses_never_stops_the_run(
    migrated: AsyncEngine, make_settings: MakeSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with migrated.connect() as conn:
        _, _, sessions = await _story(conn)

    async def refuse(*args: object, **kwargs: object) -> None:
        raise ProposalError("too long")

    monkeypatch.setattr(habit_store, "propose", refuse)
    report, _ = await _dream(migrated, make_settings, sessions["Session 3"], _script(_habit()))
    assert report.status == "done"
    assert report.habits is not None
    (outcome,) = report.habits.outcomes
    assert (outcome.status, outcome.reason) == ("refused", "too long")


async def test_mara_answers_a_habit_in_the_app(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    """Task 5's done-when: the Noticed screen's reads and writes, with no command line."""
    async with migrated.connect() as conn:
        _, people, sessions = await _story(conn)
    await _dream(migrated, make_settings, sessions["Session 3"], _script(_habit()))
    async with _api(migrated, make_settings) as api:
        waiting = (await api.get("/api/v1/proposals")).json()
        (habit,) = [
            p for p in waiting if (p["change"] or {}).get("attribute") == "preference.habit"
        ]
        assert habit["from_dreaming"] is True
        assert [
            (e["said_by"], e["session"]["title"], e["session"]["on"]) for e in habit["evidence"]
        ] == [
            ("Jun", "Session 1", "2026-08-15"),
            ("Mara", "Session 2", "2026-09-15"),
            ("Jun", "Session 3", "2026-10-18"),
        ]
        body = {"proposal_ids": [habit["id"]], "person_id": str(people["mara"])}
        (kept,) = (await api.post("/api/v1/proposals/approve", json=body)).json()
        assert kept["status"] == "approved"
        # Sharing it is offered at once, and refused without the second yes.
        (share,) = [
            p
            for p in (await api.get("/api/v1/proposals")).json()
            if p["payload"].get("fact_id") == kept["written"][0]["id"]
        ]
        body["proposal_ids"] = [share["id"]]
        assert (await api.post("/api/v1/proposals/approve", json=body)).status_code == 409
        sure = await api.post("/api/v1/proposals/approve", json={**body, "confirm_promotion": True})
        assert sure.json()[0]["status"] == "approved"
