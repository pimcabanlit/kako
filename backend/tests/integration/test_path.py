"""A goal that waits, in Postgres: V-18 on a write, `kako path`, and a run stored with its new flags
(migration 0011). Phase 5c, task 3, done when: a dated goal's month comes out of the engine with
every month before it, and each step says which facts it read."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kako.db.calc_store import load_run, save_run
from kako.db.fact_store import (
    FactStoreError,
    NewFact,
    load_entities,
    record_seed_fact,
    snapshot,
    validate_household,
)
from kako.db.proposal_store import Evidence, approve, propose
from kako.engine import compute
from kako.facts.proposals import fact_payload
from tests.integration.test_fact_store import House
from tests.support.facts import at
from tests.test_engine_path import ON, Family, _waiting

pytestmark = pytest.mark.integration


async def _write(conn: AsyncConnection, family: Family) -> dict[str, uuid.UUID]:
    """The family of the engine's own tests, written through the fact store."""
    house = await House(conn).build()
    await conn.execute(text("UPDATE household SET as_of_date = :on"), {"on": ON})
    await conn.execute(text("DELETE FROM entity"))
    names = {e.id: e.name for e in family.entities}
    ids = {e.name: await house._entity(e.kind, e.name) for e in family.entities}
    for row in family.facts:
        await record_seed_fact(
            conn,
            NewFact(
                household_id=house.id,
                entity_id=ids[names[row.entity_id]] if row.entity_id else None,
                attribute=row.attribute,
                value=row.value,
                valid_from=row.valid_from,
                source_kind="seed",
                source_ref="facts.csv:1",
            ),
            recorded_at=at("2026-12-01"),
        )
    return {**ids, "household": house.id, "Ana": house.ana}


async def test_the_months_come_out_with_the_facts_each_one_read(
    migrated: AsyncEngine,
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from kako.cli import main

    monkeypatch.setenv("KAKO_DATABASE_URL", test_database_url)
    async with migrated.begin() as conn:
        ids = await _write(conn, _waiting(fund_months=6))
        old = (
            await conn.execute(text("SELECT id FROM fact WHERE attribute = 'income.monthly_net'"))
        ).scalar_one()
        # A pay cut from March 1, said and approved in December.
        payload = fact_payload(
            entity_id=ids["Pay abroad"],
            attribute_key="income.monthly_net",
            value=38_000_00,
            valid_from=date(2027, 3, 1),
            replaces=old,
        )
        said = Evidence("turn", "c:t1", "My pay goes down to ₱38,000 on March 1.", ids["Ana"])
        made = await propose(
            conn,
            household_id=ids["household"],
            kind="replace_fact",
            payload=payload,
            explanation="A pay cut",
            evidence=[said],
            created_at=at("2026-12-15"),
            idempotency_key="cut",
            today=ON,
        )
        await approve(conn, [made.proposal_id], person_id=ids["Ana"], decided_at=at("2026-12-15"))

    assert await asyncio.to_thread(main, ["path"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "Testhouse household from 2027-01-01"
    assert lines[2].split()[:5] == ["1", "Feb", "1,", "2027", "₱50,000.00"]
    assert lines[4] == "  now: Pay abroad (take-home pay a month): ₱38,000.00, from Mar 1, 2027"
    assert "₱38,000.00" in lines[5]
    # The loan is gone in month 3, with the fund at ₱63,000. The ₱8,000 left a month from then takes
    # it past six months of ₱18,000 (₱108,000) in month 9.
    assert lines[-4:] == [
        "Home for good: Oct 1, 2027, in 9 months.",
        "  every debt is paid: from month 3",
        "  the emergency fund covers the months after it: from month 9",
        "  what comes in afterwards covers what goes out: from month 3",
    ]

    assert await asyncio.to_thread(main, ["path", "--facts", "3"]) == 0
    third = capsys.readouterr().out.splitlines()
    assert "Pay abroad (take-home pay a month): ₱38,000.00, from Mar 1, 2027" in third
    assert not any("₱50,000.00" in line for line in third)
    assert await asyncio.to_thread(main, ["path", "--facts", "2", "--months", "2"]) == 0
    assert any("₱50,000.00" in line for line in capsys.readouterr().out.splitlines())
    assert await asyncio.to_thread(main, ["path", "--facts", "9", "--months", "2"]) == 1
    # As Kako knew it on December 10, before the cut was said.
    assert await asyncio.to_thread(main, ["path", "--known-at", "2026-12-10T09:00+08:00"]) == 0
    assert "now: Pay abroad" not in capsys.readouterr().out


@pytest.mark.parametrize(("home_pay", "flag"), [(20_000_00, None), (17_000_00, "short_after")])
async def test_a_run_with_a_goal_that_waits_is_stored_and_read_back(
    migrated: AsyncEngine, home_pay: int, flag: str | None
) -> None:
    async with migrated.begin() as conn:
        ids = await _write(conn, _waiting(home_pay=home_pay))
        home = ids["Home for good"]
        assert await validate_household(conn, ids["household"]) == []
        snap = await snapshot(conn, ids["household"], ON, at("2027-01-01"))
        run = compute(snap, await load_entities(conn, ids["household"]))
        assert run.get("goal.months_to_target", home).flag == flag
        run_id = await save_run(conn, run, created_at=at("2027-01-01"))
        assert await load_run(conn, run_id) == run


async def test_v18_one_goal_waits_at_a_time(migrated: AsyncEngine) -> None:
    async with migrated.begin() as conn:
        house = await House(conn).build()
        first, second = [await house._entity("goal", n) for n in ("Come home", "Retire")]
        waits = house.new("goal.waits_for", "fund", "2026-03-01")
        await record_seed_fact(
            conn, NewFact(**{**waits.__dict__, "entity_id": first}), recorded_at=at("2026-03-01")
        )
        with pytest.raises(FactStoreError, match="another goal that waits then \\(V-18\\)"):
            await record_seed_fact(
                conn,
                NewFact(**{**waits.__dict__, "entity_id": second, "valid_from": date(2026, 6, 1)}),
                recorded_at=at("2026-06-01"),
            )
