"""What the date screen reads (docs/build-plan.md, Phase 5c, task 5), on the family with a mother
abroad: the day Mara can come home, each time it moved and why, and what her family's real months
would change, before anyone answers, after a no and after a yes. No model is asked."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from kako.api.app import create_app
from kako.api.sessions import Services
from kako.db.models import Household, Person
from kako.db.proposal_store import approve, list_proposals, reject
from kako.demo.files import FAMILY_DIR, read_demo
from kako.demo.load import load_demo
from kako.dreaming.months import propose_from_months
from tests.conftest import MakeSettings
from tests.integration.test_history_api import _no_meko
from tests.integration.test_session_api import _probes
from tests.support.models import ScriptedBackend

pytestmark = pytest.mark.integration

MANILA = timezone(timedelta(hours=8))
DEC_3 = datetime(2026, 12, 3, 20, tzinfo=MANILA)


@asynccontextmanager
async def _api(
    engine: AsyncEngine, make_settings: MakeSettings
) -> AsyncIterator[httpx.AsyncClient]:
    settings = make_settings()
    async with httpx.AsyncClient() as http:
        services = Services(
            settings, engine, _no_meko, lambda: ScriptedBackend({}), http, asyncio.Lock()
        )
        app = create_app(settings, probes=_probes(), services=services)
        app.state.services = services
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as api:
            yield api


async def _screen(api: httpx.AsyncClient) -> dict[str, Any]:
    response = await api.get("/api/v1/date")
    assert response.status_code == 200, response.text
    goal = response.json()["goal"]
    assert goal is not None
    return dict(goal)


async def test_the_date_screen_before_and_after_the_household_answers(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with migrated.connect() as conn:
        household_id = await load_demo(conn, read_demo(FAMILY_DIR), through=DEC_3)
        await conn.commit()
        mara = (
            await conn.execute(select(Person.id).where(Person.display_name == "Mara"))
        ).scalar_one()

    async with _api(migrated, make_settings) as api:
        household = (await api.get("/api/v1/household")).json()
        assert household["waiting_goal"] == "Mara comes home for good"
        other = await api.get("/api/v1/date", params={"household_id": str(uuid.uuid4())})
        assert other.status_code == 404

        goal = await _screen(api)
        assert (goal["name"], goal["as_of"]) == ("Mara comes home for good", "2026-12-03")
        assert goal["when"] == {"on": "2028-01-03", "within": "in 13 months", "why_not": None}
        assert (goal["target"], goal["on_time"], goal["late"]) == ("2027-12-25", False, "9 days")
        assert [(n["kind"], n["on"], n["held"]) for n in goal["needs"]] == [
            ("debts", "2027-06-03", False), ("fund", "2028-01-03", False),
            ("after", "2026-12-03", True),
        ]  # fmt: skip
        # The money screen dates the loan's end by the plan's own amounts: Aug 3, 2027.
        assert [n["note"] for n in goal["needs"]] == [
            "2 months sooner than at the plan's amounts alone: what a month leaves over goes to "
            "the debts too, 13th-month pay included",
            None, None,
        ]  # fmt: skip
        assert [(m["on"], m["moved"]) for m in goal["moves"]] == [
            ("2026-06-01", None), ("2026-07-03", 1), ("2026-08-03", 0), ("2026-09-03", 0),
            ("2026-10-03", 0), ("2026-11-03", 1), ("2026-12-03", 0),
        ]  # fmt: skip
        assert (goal["learned"]["when"]["on"], goal["learned"]["later"]) == ("2028-05-03", 4)
        # The months can say it before anyone has been asked.
        assert (goal["learned"]["waiting"], goal["learned"]["kept"]) == (0, 0)
        road = goal["road"]
        assert [p["owed_text"] for p in road["behind"]][::6] == ["₱265,000.00", "₱152,704.95"]
        assert (len(road["ahead"]), road["ahead"][-1]["owed_text"]) == (13, "₱0.00")

        async with migrated.connect() as conn:
            await propose_from_months(conn, household_id, on=date(2026, 12, 3), now=DEC_3)
            await conn.commit()
            waiting = await list_proposals(conn, household_id, status="pending")
        assert len(waiting) == 3
        assert (await _screen(api))["learned"]["waiting"] == 3

        # Lola's medicine stays as it was told; the other two are taken.
        medicine = next(p for p in waiting if p.payload["value"] == 3_768_33)
        async with migrated.connect() as conn:
            await reject(conn, [medicine.id], person_id=mara, decided_at=DEC_3)
            await conn.commit()
        learned = (await _screen(api))["learned"]
        assert (learned["waiting"], learned["kept"]) == (2, 1)
        async with migrated.connect() as conn:
            rest = [p.id for p in waiting if p.id != medicine.id]
            await approve(conn, rest, person_id=mara, decided_at=DEC_3)
            await conn.commit()

        goal = await _screen(api)
        assert (goal["when"]["on"], goal["late"]) == ("2028-04-03", "3 months")
        last = goal["moves"][-1]
        assert (last["on"], last["moved"]) == ("2026-12-03", 3)
        most = last["causes"][0]
        assert (most["title"], most["moved"]) == ("Food: ₱14,000.00 a month, now ₱17,276.67", 2)
        # What is left to learn is the number they kept.
        assert [n["name"] for n in goal["learned"]["lines"]] == ["Lola's medicine"]
        assert (goal["learned"]["waiting"], goal["learned"]["kept"]) == (0, 1)

        # The goal waits from June 1, 2026, so a household dated the day before has none yet.
        async with migrated.begin() as conn:
            await conn.execute(update(Household).values(as_of_date=date(2026, 5, 31)))
        assert (await api.get("/api/v1/household")).json()["waiting_goal"] is None


async def test_a_household_whose_goals_wait_for_nothing_has_no_date_screen(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with migrated.connect() as conn:
        await load_demo(conn, read_demo(), through=datetime(2026, 12, 1, 12, tzinfo=MANILA))
        await conn.commit()
    async with _api(migrated, make_settings) as api:
        assert (await api.get("/api/v1/household")).json()["waiting_goal"] is None
        response = await api.get("/api/v1/date")
        assert (response.status_code, response.json()) == (200, {"goal": None})


async def test_every_plan_code_can_try_beside_today_s(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with migrated.connect() as conn:
        await load_demo(conn, read_demo(FAMILY_DIR), through=DEC_3)
        await conn.commit()
    async with _api(migrated, make_settings) as api:
        found = (await api.get("/api/v1/every-plan")).json()
        assert (found["plans"], found["bad"], found["bill"]) == (110, 26, "₱115,500.00")
        assert [(p["title"], p["on"], p["interest"], p["short"]) for p in found["shown"]] == [
            ("Your plan today", "2028-01-03", "₱10,250.78", 14),
            ("The soonest, and the steadiest", "2028-01-03", "₱17,389.17", 6),
        ]
        assert found["shown"][1]["plan"] == "Keep ₱100,000.00 first, then everything on the debts"
        assert sum(s["plans"] for s in found["spots"] if not s["today"]) == 110

        # Another bill, typed as a person writes it, and a pay that never stops.
        asked = {"bill": "₱70,000", "without": 0}
        other = (await api.get("/api/v1/every-plan", params=asked)).json()
        assert (other["bill"], other["bad"]) == ("₱70,000.00", 13)
        assert [s["title"] for s in other["shown"][0]["strips"]] == ["A bill of ₱70,000.00"]

        for wrong, status, said in [
            ({"bill": "0"}, 422, "a bill is more than ₱0"),
            ({"bill": "lots"}, 422, "an amount in pesos"),
            ({"household_id": str(uuid.uuid4())}, 404, "household"),
        ]:
            refused = await api.get("/api/v1/every-plan", params=wrong)
            assert refused.status_code == status, refused.text
            assert said in refused.json()["detail"]
        assert (await api.get("/api/v1/every-plan", params={"without": 13})).status_code == 422
