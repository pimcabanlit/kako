"""Habits in dreaming, on Postgres with a scripted model (docs/build-plan.md, Phase 5b, task 4):
the run after Session 3 proposes a habit with its quotes, once, and only looks when there is a new
choice to read. No Meko: the demo's decisions here are the story's own rows."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kako.agents.brief_store import gather_brief
from kako.agents.chat import ModelError
from kako.db.fact_store import validate_household
from kako.db.metrics_read import read_dreams
from kako.db.proposal_store import Evidence, ProposalError, approve, propose, reject
from kako.dreaming import habit_store
from kako.dreaming.habit_store import Decided, _why
from kako.dreaming.habits import PastChoice
from kako.dreaming.job import DreamReport, end_session, run_dream
from kako.meko.fake import FakeMeko
from tests.conftest import MakeSettings
from tests.integration.test_promotion import DREAMT, MANILA, _story
from tests.integration.test_proposals_api import _api
from tests.support.habits import HABIT, KEY, SLOT, again
from tests.support.habits import habit as _habit
from tests.support.habits import script as _script
from tests.support.models import ScriptedBackend, calls

pytestmark = pytest.mark.integration


async def _dream(
    engine: AsyncEngine,
    make_settings: MakeSettings,
    session_id: uuid.UUID,
    script: dict[str, Any],
    now: datetime = DREAMT,
) -> tuple[DreamReport, ScriptedBackend]:
    settings = make_settings(model_strong="kako-strong", model_fast="kako-fast")
    backend = ScriptedBackend(script)
    run_id = await end_session(engine, session_id, now)
    return await run_dream(engine, FakeMeko(), settings, backend, run_id, now=now), backend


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


LATER = (
    ("Session 5", datetime(2026, 11, 2, 19, tzinfo=MANILA), "The tuition is due, pay the card."),
    ("Session 6", datetime(2026, 11, 9, 19, tzinfo=MANILA), "The van needs tyres, still the card."),
)


async def _choose(
    engine: AsyncEngine, household_id: uuid.UUID, jun: uuid.UUID, title: str, at: datetime, why: str
) -> uuid.UUID:
    """A session with one accepted choice: all extra on the card, in Jun's words."""
    session_id = uuid.uuid4()
    options = [("All extra on the card", None), ("Keep the cash", "The card costs more")]
    payload = {
        "id": str(uuid.uuid4()),
        "session_id": str(session_id),
        "question": "Where should the extra money go?",
        "reasoning": why,
        "valid_from": at.date().isoformat(),
        "chosen": options[0][0],
        "options": [
            {
                "id": str(uuid.uuid4()),
                "label": label,
                "calc_run_id": None,
                "rejected_reason": rejected,
                "tags": [],
            }
            for label, rejected in options
        ],
        "assumptions": [],
        "plan_id": None,
        "revises": [],
    }
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO session (id, household_id, meko_conversation_id, title, "
                "household_date, started_at) VALUES (:i, :h, :c, :n, :d, :t)"
            ),
            {
                "i": session_id,
                "h": household_id,
                "c": f"local-{session_id.hex}",
                "n": title,
                "d": at.date(),
                "t": at,
            },
        )
        done = await propose(
            conn,
            household_id=household_id,
            kind="decision",
            payload=payload,
            explanation="Jun chose it.",
            idempotency_key=f"{session_id}:t1|decision|decision/{payload['id']}",
            evidence=[Evidence("turn", f"{session_id}:t1", why, jun)],
            today=at.date(),
            created_at=at,
        )
        await approve(conn, [done.proposal_id], person_id=jun, decided_at=at)
    return session_id


@pytest.mark.parametrize("answer", ["yes", "no"])
async def test_an_approved_habit_is_asked_about_once_later_choices_go_against_it(
    migrated: AsyncEngine, make_settings: MakeSettings, answer: str
) -> None:
    async with migrated.connect() as conn:
        household_id, people, sessions = await _story(conn)
    report, _ = await _dream(migrated, make_settings, sessions["Session 3"], _script(_habit()))
    assert report.habits is not None
    (found,) = report.habits.outcomes
    assert found.proposal_id is not None
    async with migrated.begin() as conn:
        (kept,) = await approve(
            conn, [found.proposal_id], person_id=people["mara"], decided_at=DREAMT
        )
    fact_id = kept.written[0].row_id

    # One later choice the other way is an exception: the finder looks, the habit isn't read again.
    nothing = calls(("submit_habits", {"habits": []}))
    title, at, why = LATER[0]
    fifth = await _choose(migrated, household_id, people["jun"], title, at, why)
    report, backend = await _dream(
        migrated, make_settings, fifth, {"habits:2026-11-02/find/1": nothing}, at
    )
    assert backend.keys() == ["habits:2026-11-02/find/1"]
    assert (report.habits is not None, report.habits and report.habits.outcomes) == (True, ())

    # The second: read again against the choices made since alone, and asked, in their words.
    title, at, why = LATER[1]
    sixth = await _choose(migrated, household_id, people["jun"], title, at, why)
    key = "habits:2026-11-09"
    script = {f"{key}/find/1": nothing, **again("against", "against", key=key)}
    report, backend = await _dream(migrated, make_settings, sixth, script, at)
    assert backend.keys() == [f"{key}/find/1", f"{key}/again#1/1", f"{key}/again#2/1"]
    sent = str(backend.requests[-1][2])
    assert HABIT in sent
    assert "The tuition is due" in sent
    assert "Lia starts school" not in sent
    assert report.habits is not None
    (doubt,) = report.habits.outcomes
    assert (doubt.status, doubt.habit, report.habits.model_calls) == ("doubted", HABIT, 3)
    row, evidence = await _proposal(migrated, doubt.proposal_id)
    assert (row.kind, row.status, row.payload["fact_id"]) == (
        "retract_fact",
        "pending",
        str(fact_id),
    )
    assert row.explanation == (
        "The household's choices in Session 5 and Session 6 went the other way. "
        "Does this habit still hold?"
    )
    assert [(e.quote, e.display_name) for e in evidence] == [(w, "Jun") for _, _, w in LATER]

    # A person decides: a yes ends it, a no keeps it, and neither is asked again.
    assert doubt.proposal_id is not None
    async with migrated.begin() as conn:
        decide = approve if answer == "yes" else reject
        await decide(conn, [doubt.proposal_id], person_id=people["mara"], decided_at=at)
        status = await conn.execute(text("SELECT status FROM fact WHERE id = :f"), {"f": fact_id})
        assert status.scalar_one() == ("retracted" if answer == "yes" else "active")
        assert await validate_household(conn, household_id) == []
        past = await habit_store.household_decisions(conn, household_id, at)
        assert len(past) == 5
        assert await habit_store.habits_to_read_again(conn, household_id, past) == []


async def test_a_habit_the_later_choices_keep_to_is_left_alone(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with migrated.connect() as conn:
        household_id, people, sessions = await _story(conn)
    report, _ = await _dream(migrated, make_settings, sessions["Session 3"], _script(_habit()))
    assert report.habits is not None
    (found,) = report.habits.outcomes
    assert found.proposal_id is not None
    async with migrated.begin() as conn:
        await approve(conn, [found.proposal_id], person_id=people["mara"], decided_at=DREAMT)
    for title, at, why in LATER:
        last = await _choose(migrated, household_id, people["jun"], title, at, why)
    key = "habits:2026-11-09"
    nothing = {f"{key}/find/1": calls(("submit_habits", {"habits": []}))}
    # The checker can't be asked: the run is done, says so, and the next one looks again.
    broken = {**nothing, f"{key}/again#1/1": ModelError("no")}
    report, _ = await _dream(migrated, make_settings, last, broken, at)
    assert report.status == "done"
    assert report.habits is not None
    assert report.habits.error
    async with migrated.connect() as conn:
        assert len(await habit_store.choices_to_read(conn, household_id, at)) == 5
        past = await habit_store.household_decisions(conn, household_id, at)
        (held,) = await habit_store.habits_to_read_again(conn, household_id, past)
        assert [d.session_title for d in held.since] == ["Session 5", "Session 6"]
        sides = [{"c4": "against", "c5": "for"}]
        assert (
            await habit_store.doubt_habits(
                conn,
                household_id,
                [held],
                sides,  # type: ignore[arg-type]
                on=at.date(),
                now=at,
            )
            == ()
        )
