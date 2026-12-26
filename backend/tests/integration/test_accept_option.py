"""Accepting an option (the plan of Dec 22, step 2), on Postgres with the scripted model.

Session 4 offers two options. Jun accepts one through the API and says why. The choice is kept as a
decision in his words, with both options, the run behind each and the side each takes; the plan's
amounts become the option's from the plan's date; the plan is accepted. Again changes nothing; a
child, another option, an unknown one and a plan worked out from older facts are refused, and a
refusal leaves nothing behind. They can also change an option first: the engine shows their version,
and accepting it keeps both.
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
from kako.db.fact_store import NewFact, record_seed_fact, validate_household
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

    async def accept(self, option: str, who: str, words: str = WHY, **more: Any) -> httpx.Response:
        return await self.api.post(
            f"/api/v1/plans/{self.plan}/accept",
            json={"option": option, "person_id": str(self.people[who]), "words": words, **more},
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
        assert accepted["goes_on"] is False  # nothing was said of what a month leaves over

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
        late = await offered.accept(A, "Mara", leftover=True)
        assert late.status_code == 409  # not silently kept without what it asked for
        assert "nothing said of what a month leaves over" in late.json()["detail"]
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


async def test_what_a_month_leaves_over_goes_on_when_they_say_so(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with _offered(migrated, make_settings) as offered:
        assert (await offered.api.get("/api/v1/money")).json()["all_done"] is None
        done = await offered.accept(A, "Jun", leftover=True)
        assert done.status_code == 200, done.text
        accepted = done.json()["accepted"]
        assert accepted["goes_on"] is True
        said = await offered.rows(
            "SELECT f.entity_id, f.value_text, f.valid_from, f.source_kind, p.status, "
            "p.explanation, d.display_name FROM fact f JOIN proposal p ON p.id = f.proposal_id "
            "JOIN person d ON d.id = p.decided_by_person_id WHERE f.attribute = 'plan.leftover'"
        )
        assert [tuple(r) for r in said] == [
            (
                None, "next", date(2026, 12, 1), "session", "approved",
                f"Accepted {A}: what a month leaves over goes on to the debts, then the emergency "
                "fund, then the goals",
                "Jun",
            )
        ]  # fmt: skip
        # The decision doesn't rest on it: it is part of the choice, like the amounts.
        assumed = await offered.rows(
            "SELECT f.attribute FROM decision_assumption a JOIN fact f ON f.id = a.fact_id"
        )
        assert "plan.leftover" not in {a for (a,) in assumed}
        async with migrated.connect() as conn:
            assert await validate_household(conn, offered.household) == []

        # From the day it starts, the screens say it: the plan's card, the money screen, and every
        # plan tried.
        [plan] = (await offered.api.get("/api/v1/plans")).json()
        assert plan["accepted"] == accepted
        async with migrated.begin() as conn:
            await conn.execute(text("UPDATE household SET as_of_date = '2026-12-01'"))
        money = (await offered.api.get("/api/v1/money")).json()
        assert money["all_done"] == (
            "These dates count only the plan's monthly amounts. What a month leaves over goes on "
            "too, and with it everything is paid and filled by Jan 1, 2028."
        )
        tried = (await offered.api.get(f"/api/v1/plans/{offered.plan}/tried")).json()
        assert tried["options"][0]["goes_on"]["on"] == "2028-01-01"  # as its turn saw it, still
        events = (await offered.api.get("/api/v1/timeline")).json()["events"]
        [together] = [e for e in events if "leaves over" in str(e["changes"])]
        assert together["title"] == "The plan's amounts a month"
        assert [(c["title"], c["after"]) for c in together["changes"]] == [
            ("Credit card (planned amount a month)", "₱25,050.00"),
            ("Emergency fund (planned amount a month)", "₱0.00"),
            (
                "The household's place for what a month leaves over",
                "the next debt, then savings",
            ),
        ]
        every = (await offered.api.get("/api/v1/every-plan")).json()
        assert (every["shown"][0]["on"], every["beaten_by"]) == ("2028-01-01", 0)

        before = await offered.rows(COUNTS)
        again = await offered.accept(A, "Mara", "Again", leftover=True)
        assert (again.status_code, again.json()["already"]) == (200, True)
        assert await offered.rows(COUNTS) == before

        # A later choice needs no second word on it: it is still what the household does.
        async with migrated.begin() as conn:
            await conn.execute(text("UPDATE household SET as_of_date = '2026-12-02'"))
        next_plan = await _another_plan(offered, known_at=datetime.now(UTC))
        async with migrated.begin() as conn:
            changed = await _accept(conn, offered, next_plan, leftover=True)
        assert changed.accepted.goes_on is False
        async with migrated.begin() as conn:  # sent twice, it says the same: they said it before
            twice = await _accept(conn, offered, next_plan, leftover=True)
        assert (twice.already, twice.accepted) == (True, changed.accepted)
        assert len(await offered.rows("SELECT 1 FROM fact WHERE attribute = 'plan.leftover'")) == 1


async def test_it_takes_the_place_of_keeping_it(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with _offered(migrated, make_settings) as offered:
        kept = await _keep(offered)
        later = await _another_plan(offered, known_at=datetime.now(UTC))
        async with migrated.begin() as conn:
            done = await _accept(conn, offered, later, leftover=True)
        assert done.accepted.goes_on
        rows = await offered.rows(
            "SELECT id, value_text, status, valid_to, replaces FROM fact "
            "WHERE attribute = 'plan.leftover' ORDER BY valid_from"
        )
        assert [tuple(r)[1:] for r in rows] == [
            ("keep", "replaced", date(2026, 12, 1), None),
            ("next", "active", None, kept),
        ]
        assumed = await offered.rows("SELECT fact_id FROM decision_assumption")
        assert kept not in {a for (a,) in assumed}


async def _keep(offered: Offered) -> uuid.UUID:
    """The household said in November that what a month leaves over is kept."""
    async with offered.engine.begin() as conn:
        row = await record_seed_fact(
            conn,
            NewFact(
                household_id=offered.household,
                entity_id=None,
                attribute="plan.leftover",
                value="keep",
                valid_from=date(2026, 11, 1),
                source_kind="seed",
                source_ref="test",
            ),
            recorded_at=datetime.now(UTC),
        )
    return row.id


async def _accept(
    conn: AsyncConnection, offered: Offered, plan: uuid.UUID, *, leftover: bool = False
) -> Accepted:
    return await accept_option(
        conn,
        household_id=offered.household,
        plan_id=plan,
        option=B,
        person_id=offered.people["Jun"],
        words="We want cash on hand again.",
        now=datetime.now(UTC),
        leftover=leftover,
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


KEEP = "We want ₱10,000 put away each month before the card, from now on."


async def test_they_change_an_option_and_both_versions_are_kept(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with _offered(migrated, make_settings) as offered:
        path = f"/api/v1/plans/{offered.plan}/change"
        before = await offered.rows(COUNTS)

        # What option A can put money into, before anything is typed.
        look = (await offered.api.post(path, json={"option": A})).json()
        assert (look["label"], look["refused"], look["compared"]) == (None, None, None)
        things = {t["name"]: t for t in look["things"]}
        assert (things["Credit card"]["proposed"], things["Credit card"]["today"]) == (
            "25,050", "4,000",
        )  # fmt: skip
        assert things["Emergency fund"]["proposed"] == "0"
        card, fund = (things[n]["entity_id"] for n in ("Credit card", "Emergency fund"))

        # More than a month has: said, with how much. Not an amount: said too.
        over = (await offered.api.post(path, json={"option": A, "amounts": {fund: "100"}})).json()
        assert over["refused"] == (
            "that is ₱100.00 a month more than the household has left to plan"
        )
        typo = (await offered.api.post(path, json={"option": A, "amounts": {fund: "ten"}})).json()
        assert "in pesos, such as 4,000" in typo["refused"]

        # Their version, beside the option and today's plan.
        typed = {card: "15,050", fund: "10,000"}
        body = {"option": A, "amounts": typed}
        shown = (await offered.api.post(path, json=body)).json()
        label = f"{A}, but ₱15,050.00 to Credit card and ₱10,000.00 to Emergency fund"
        assert (shown["label"], shown["refused"]) == (label, None)
        compared = shown["compared"]
        assert [o["label"] for o in compared["options"]] == [A, label]
        paid = next(r for r in compared["rows"] if r["label"] == "Credit card paid off")
        assert paid["options"][0]["value"] != paid["options"][1]["value"]
        assert await offered.rows(COUNTS) == before  # a look writes nothing

        # A child can't, and a change that doesn't fit isn't kept.
        child = await offered.accept(A, "Lia", KEEP, changed=typed)
        assert child.status_code == 409
        wrong = await offered.accept(A, "Mara", KEEP, changed={fund: "100"})
        assert (wrong.status_code, "more than the household has" in wrong.json()["detail"]) == (
            409, True,
        )  # fmt: skip
        same = await offered.accept(A, "Mara", KEEP, changed={})
        assert "nothing is changed yet" in same.json()["detail"]
        assert await offered.rows(COUNTS) == before
        assert await offered.rows("SELECT 1 FROM scenario WHERE name = :n", n=label) == []

        done = await offered.accept(A, "Mara", KEEP, changed=typed)
        assert done.status_code == 200, done.text
        accepted = done.json()["accepted"]
        assert (accepted["option"], accepted["changed_from"], accepted["words"]) == (label, A, KEEP)
        assert [(a["name"], a["shown"]) for a in accepted["amounts"]] == [
            ("Credit card", "₱15,050.00"),
            ("Emergency fund", "₱10,000.00"),
        ]
        assert (await offered.api.get("/api/v1/plans")).json()[0]["accepted"] == accepted

        # Both are kept: the option as Kako proposed it, turned down in their words, and theirs,
        # with the run that worked it out.
        options = await offered.rows(
            "SELECT o.label, o.rejected_reason, o.changed_from, s.name FROM decision_option o "
            "JOIN calc_run r ON r.id = o.calc_run_id JOIN scenario s ON s.id = r.scenario_id "
            "WHERE o.decision_id = :d ORDER BY o.label",
            d=accepted["decision_id"],
        )
        assert [(x, why, was) for x, why, was, _ in options] == [
            (A, KEEP, None), (label, None, A), (B, KEEP, None),
        ]  # fmt: skip
        assert options[1][3] == label
        now = await offered.rows(
            "SELECT e.name, f.value_money FROM fact f JOIN entity e ON e.id = f.entity_id "
            "WHERE f.attribute = 'plan.allocation' AND f.valid_to IS NULL ORDER BY e.name"
        )
        assert [tuple(r) for r in now] == [
            ("Credit card", 1_505_000),
            ("Emergency fund", 1_000_000),
        ]
        async with migrated.connect() as conn:
            assert await validate_household(conn, offered.household) == []

        # The same change again changes nothing; other amounts, or the option itself, are refused.
        counts = await offered.rows(COUNTS)
        again = await offered.accept(A, "Jun", "Again", changed=typed)
        assert (again.status_code, again.json()["already"]) == (200, True)
        for more in ({"changed": {card: "20,000"}}, {}):
            late = await offered.accept(A, "Jun", "No, this", **more)
            assert (late.status_code, "already accepted" in late.json()["detail"]) == (409, True)
        assert await offered.rows(COUNTS) == counts

        # The next day's plan sees what theirs put in place, and takes its place.
        async with migrated.begin() as conn:
            await conn.execute(text("UPDATE household SET as_of_date = '2026-12-02'"))
        later = await _another_plan(offered, known_at=datetime.now(UTC))
        async with migrated.begin() as conn:
            await _accept(conn, offered, later)
        ((status,),) = await offered.rows(
            "SELECT status FROM decision WHERE id = :d", d=accepted["decision_id"]
        )
        assert status == "revised"
        missing = {"option": "C: neither"}
        assert (await offered.api.post(path, json=missing)).status_code == 404
