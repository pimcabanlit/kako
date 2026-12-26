"""House rules in a session, through the API on Postgres with the scripted model: a household that
approved one is asked with it, the option that sets it aside says so with the words that did, on the
answer, the kept turn and the plan screen, and their own amounts are told when they break it."""

from __future__ import annotations

import copy
import json
from datetime import date, datetime

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kako.api.app import create_app
from kako.api.sessions import services_from
from kako.db.fact_store import NewFact, record_seed_fact
from kako.demo.files import read_demo
from kako.demo.load import load_demo
from tests.conftest import MakeSettings
from tests.integration.test_session_api import MANILA, _probes
from tests.support.models import ScriptedBackend, calls
from tests.test_agents_house_rules import RULE, WORDS
from tests.test_agents_turn import SEED, SESSION_2, _session_2_script

pytestmark = pytest.mark.integration

SAID = "I'd rather clear the card fast"


async def test_an_option_says_which_rule_it_sets_aside(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with migrated.connect() as conn:
        household = await load_demo(
            conn, read_demo(), through=datetime(2026, 9, 15, 9, tzinfo=MANILA)
        )
        rows = await conn.execute(text("SELECT name, id FROM entity"))
        things = {name: entity for name, entity in rows}
        await record_seed_fact(
            conn,
            NewFact(
                household, things["Emergency fund"], "rule.at_least", 5_000_00,
                date(2026, 9, 1), "seed", "test",
            ),
            recorded_at=datetime(2026, 9, 1, tzinfo=MANILA),
        )  # fmt: skip
        await conn.commit()
    script = _session_2_script()
    handed = copy.deepcopy(json.loads(script[f"{SEED}/orchestrator/2"].tool_calls[0].arguments))
    handed["sets_aside"] = [{"rule": RULE, "said": SAID}]
    script[f"{SEED}/orchestrator/2"] = calls(("submit_answer", handed))
    settings = make_settings(model_strong="kako-strong", model_fast="kako-fast", meko_off=True)
    backend = ScriptedBackend(script)

    async with httpx.AsyncClient() as http:
        services = services_from(settings, migrated, http)
        services.backend = lambda: backend
        app = create_app(settings, probes=_probes(), services=services)
        app.state.services = services
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as api:
            made = await api.post(
                "/api/v1/sessions", json={"title": "Session 2", "household_date": "2026-09-15"}
            )
            turns = f"/api/v1/sessions/{made.json()['id']}/turns"
            asked = await api.post(turns, json={"message": SESSION_2, "seed": SEED})
            assert asked.status_code == 200, asked.text
            plan = asked.json()["plan"]["id"]
            kept = (await api.get(turns)).json()["turns"][0]
            screen = (await api.get(f"/api/v1/plans/{plan}")).json()

            async def look(card: str, fund: str) -> list[str]:
                typed = {str(things["Credit card"]): card, str(things["Emergency fund"]): fund}
                answer = await api.post(
                    f"/api/v1/plans/{plan}/change", json={"option": "B: split", "amounts": typed}
                )
                assert answer.status_code == 200, answer.text
                found = answer.json()
                assert found["refused"] is None
                return list(found["breaks"])

            less, more = await look("6,000", "3,000"), await look("3,000", "6,000")

    broken = [[{"words": WORDS, "said": SAID}], []]
    assert [o["breaks"] for o in asked.json()["options"]] == broken
    assert [o["breaks"] for o in kept["answer"]["options"]] == broken
    assert [o["breaks"] for o in screen["options"]] == broken
    assert (less, more) == ([WORDS], [])
    system = backend.requests[0][2].messages
    assert f"- {RULE}: {WORDS}" in "".join(m.content or "" for m in system)
