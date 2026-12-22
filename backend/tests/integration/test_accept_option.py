"""Accepting an option (the plan of Dec 22, step 2), on Postgres with the scripted model.

Session 4 offers two options. Jun accepts one through the API and says why. The choice is kept as a
decision in his words, with both options, the run behind each and the side each takes; the plan's
amounts become the option's from the plan's date; the plan is accepted. Again changes nothing; a
child, another option, an unknown one and a plan worked out from older facts are refused, and a
refusal leaves nothing behind.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kako.api.app import create_app
from kako.api.sessions import Services
from kako.db.accept_store import Accepted, AcceptError, accept_option, asked
from kako.db.fact_store import validate_household
from tests.conftest import MakeSettings
from tests.integration.test_plans_api import _no_meko
from tests.integration.test_replan import (
    ASK,
    _people,
    _session_4,
    turn_1,
    turn_2,
)
from tests.integration.test_session_api import _probes
from tests.support.models import ScriptedBackend

pytestmark = pytest.mark.integration

A, B = "A: all extra on the card", "B: split"
WHY = "No big family cost is coming, so let's finish the card."


@dataclass(frozen=True)
class Offered:
    api: httpx.AsyncClient
    engine: AsyncEngine
    household: uuid.UUID
    plan: uuid.UUID
    people: dict[str, uuid.UUID]

    async def accept(self, option: str, who: str, words: str = WHY) -> httpx.Response:
        return await self.api.post(
            f"/api/v1/plans/{self.plan}/accept",
            json={"option": option, "person_id": str(self.people[who]), "words": words},
        )

    async def rows(self, sql: str, **params: Any) -> list[Any]:
        async with self.engine.connect() as conn:
            return list(await conn.execute(text(sql), params))


@asynccontextmanager
async def _offered(engine: AsyncEngine, make_settings: MakeSettings) -> AsyncIterator[Offered]:
    session, _, replanned = await _session_4(engine, make_settings, {**turn_1(), **turn_2()})
    assert replanned.saved is not None
    assert replanned.saved.plan_id is not None
    settings = make_settings(model_strong="kako-strong", model_fast="kako-fast")
    async with httpx.AsyncClient() as http:
        services = Services(
            settings, engine, _no_meko, lambda: ScriptedBackend({}), http, asyncio.Lock()
        )
        app = create_app(settings, probes=_probes(), services=services)
        app.state.services = services
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as api:
            yield Offered(
                api,
                engine,
                session.household_id,
                replanned.saved.plan_id,
                await _people(engine, session.household_id),
            )


COUNTS = (
    "SELECT (SELECT count(*) FROM proposal), (SELECT count(*) FROM fact), "
    "(SELECT count(*) FROM decision)"
)


async def test_a_choice_in_the_app_becomes_a_decision_in_their_words(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with _offered(migrated, make_settings) as offered:
        assert (await offered.api.get("/api/v1/plans")).json()[0]["accepted"] is None
        done = await offered.accept(A, "Jun", f"  {WHY}\n")
        assert done.status_code == 200, done.text
        body = done.json()
        assert body["already"] is False
        accepted = body["accepted"]
        assert (accepted["option"], accepted["words"], accepted["by"], accepted["on"]) == (
            A, WHY, "Jun", "2026-12-01",
        )  # fmt: skip

        # Both screens read it: the plan is the current one, and says who chose what and why.
        head = (await offered.api.get("/api/v1/plans")).json()[0]
        assert (head["status"], head["accepted"]) == ("accepted", accepted)
        plan = (await offered.api.get(f"/api/v1/plans/{offered.plan}")).json()["plan"]
        assert plan == head
        decisions = (await offered.api.get("/api/v1/decisions")).json()
        assert accepted["decision_id"] in str(decisions)

        # The decision: the question asked, every option with its run and side, and the facts.
        ((question, reasoning, status, said),) = await offered.rows(
            "SELECT d.question, d.reasoning, d.status, e.quote FROM decision d "
            "JOIN proposal_evidence e ON e.proposal_id = d.proposal_id WHERE d.id = :d",
            d=accepted["decision_id"],
        )
        assert (question, reasoning, status, said) == (asked(ASK), WHY, "active", WHY)
        options = await offered.rows(
            "SELECT o.label, o.rejected_reason, o.tags, r.scenario_id IS NOT NULL "
            "FROM decision_option o LEFT JOIN calc_run r ON r.id = o.calc_run_id "
            "WHERE o.decision_id = :d ORDER BY o.label",
            d=accepted["decision_id"],
        )
        assert [tuple(o) for o in options] == [
            (A, None, ["favours_speed"], True),
            (B, WHY, ["favours_flexibility"], True),
        ]
        assumed = await offered.rows(
            "SELECT f.attribute, f.value_money FROM decision_assumption a "
            "JOIN fact f ON f.id = a.fact_id WHERE a.decision_id = :d",
            d=accepted["decision_id"],
        )
        assert ("income.monthly_net", 6_800_000) in [tuple(a) for a in assumed]

        # The plan's amounts are the option's from the plan's date; the old ones are kept, ended.
        amounts = await offered.rows(
            "SELECT e.name, f.value_money, f.valid_from, f.valid_to, f.source_kind FROM fact f "
            "JOIN entity e ON e.id = f.entity_id WHERE f.attribute = 'plan.allocation' "
            "AND f.household_id = :h ORDER BY e.name, f.valid_from",
            h=offered.household,
        )
        now = {n: v for n, v, _, end, _ in amounts if end is None}
        assert now == {"Credit card": 2_505_000, "Emergency fund": 0}
        dec_1 = date(2026, 12, 1)
        assert all(start == dec_1 and kind == "session"
                   for _, _, start, end, kind in amounts if end is None)  # fmt: skip
        assert {n: v for n, v, _, end, _ in amounts if end == dec_1} == {
            "Credit card": 400_000,
            "Emergency fund": 505_000,
        }
        async with migrated.connect() as conn:
            broken = await validate_household(conn, offered.household)
        assert broken == []

        # The same yes again changes nothing; another option of a plan already accepted is refused.
        before = await offered.rows(COUNTS)
        again = await offered.accept(A, "Mara", "Again")
        assert (again.status_code, again.json()["already"]) == (200, True)
        assert again.json()["accepted"] == accepted
        other = await offered.accept(B, "Mara")
        assert other.status_code == 409
        assert "already accepted" in other.json()["detail"]
        assert await offered.rows(COUNTS) == before

        # A plan worked out before this choice is out of date: ask Kako again.
        stale = await _another_plan(offered, known_at=None)
        async with migrated.connect() as conn:
            with pytest.raises(AcceptError, match="facts have changed since plan v2"):
                await _accept(conn, offered, stale)

        # One worked out since, for the same day: one plan starts a day.
        same_day = await _another_plan(offered, known_at=datetime.now(UTC))
        async with migrated.connect() as conn:
            with pytest.raises(AcceptError, match=r"already accepted a plan .* Dec 1, 2026"):
                await _accept(conn, offered, same_day)

        # The next day, it takes the first one's place: the plan is replaced, the decision revised.
        async with migrated.begin() as conn:
            await conn.execute(text("UPDATE household SET as_of_date = '2026-12-02'"))
        async with migrated.begin() as conn:
            changed = await _accept(conn, offered, same_day)
        assert changed.accepted.on == date(2026, 12, 2)
        plans = (await offered.api.get("/api/v1/plans")).json()
        assert [(p["version"], p["status"]) for p in plans] == [
            (3, "accepted"), (2, "proposed"), (1, "replaced"),
        ]  # fmt: skip
        assert plans[2]["accepted"] == accepted  # what was chosen then is still told
        first = await offered.rows(
            "SELECT status, replaced_by FROM decision WHERE id = :d", d=accepted["decision_id"]
        )
        assert [tuple(r) for r in first] == [("revised", changed.accepted.decision_id)]


async def _accept(conn: AsyncConnection, offered: Offered, plan: uuid.UUID) -> Accepted:
    return await accept_option(
        conn,
        household_id=offered.household,
        plan_id=plan,
        option=B,
        person_id=offered.people["Jun"],
        words="We want cash on hand again.",
        now=datetime.now(UTC),
    )


async def _another_plan(offered: Offered, *, known_at: datetime | None) -> uuid.UUID:
    """The same plan proposed again, with its options: on the same run, or one known at a time."""
    plan = uuid.uuid4()
    async with offered.engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO plan (id, household_id, version, session_id, calc_run_id, status, "
                "summary, created_at) SELECT :new, household_id, "
                "(SELECT max(version) + 1 FROM plan), session_id, calc_run_id, 'proposed', "
                "summary, created_at FROM plan WHERE id = :old"
            ),
            {"new": plan, "old": offered.plan},
        )
        await conn.execute(
            text(
                "INSERT INTO recommendation (id, plan_id, area, specialist, text, entity_id, "
                "allocation, meko_turn_seed, option) SELECT gen_random_uuid(), :new, area, "
                "specialist, text, entity_id, allocation, meko_turn_seed, option "
                "FROM recommendation WHERE plan_id = :old"
            ),
            {"new": plan, "old": offered.plan},
        )
        if known_at is not None:
            run = uuid.uuid4()
            await conn.execute(
                text(
                    "INSERT INTO calc_run (id, household_id, as_of_date, known_at, snapshot_hash, "
                    "engine_version, created_at) SELECT :run, r.household_id, r.as_of_date, :at, "
                    "r.snapshot_hash, r.engine_version, :at FROM calc_run r "
                    "JOIN plan p ON p.calc_run_id = r.id WHERE p.id = :plan"
                ),
                {"run": run, "at": known_at, "plan": plan},
            )
            await conn.execute(
                text("UPDATE plan SET calc_run_id = :run WHERE id = :plan"),
                {"run": run, "plan": plan},
            )
    return plan


async def test_what_cannot_be_accepted_writes_nothing(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with _offered(migrated, make_settings) as offered:
        before = await offered.rows(COUNTS)
        child = await offered.accept(A, "Lia")
        assert child.status_code == 409
        assert "only an adult" in child.json()["detail"]
        assert (await offered.accept("C: neither", "Jun")).status_code == 404
        assert (await offered.accept(A, "Jun", "   ")).status_code == 422
        path = f"/api/v1/plans/{uuid.uuid4()}/accept"
        body = {"option": A, "person_id": str(offered.people["Jun"]), "words": WHY}
        assert (await offered.api.post(path, json=body)).status_code == 404
        form = await offered.api.post(f"/api/v1/plans/{offered.plan}/accept", data=body)
        assert form.status_code in (415, 422)
        outsider = {**body, "person_id": str(uuid.uuid4())}
        assert (
            await offered.api.post(f"/api/v1/plans/{offered.plan}/accept", json=outsider)
        ).status_code == 409
        too_exact = await offered.accept(A, "Jun", "Because 1.23456789 is my lucky number")
        assert too_exact.status_code == 409
        elsewhere = {**body, "household_id": str(uuid.uuid4())}
        assert (
            await offered.api.post(f"/api/v1/plans/{offered.plan}/accept", json=elsewhere)
        ).status_code == 404
        assert await offered.rows(COUNTS) == before
        assert (await offered.api.get("/api/v1/plans")).json()[0]["status"] == "proposed"
