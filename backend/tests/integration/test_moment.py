"""When Kako knew something (kako/db/moment.py), on Postgres.

A change approved while Kako is thinking is dated after what it read: its figures stay the ones they
were worked out from, and the plan they are in can't be accepted as if nothing had changed. That was
the defect `kako break` found: the turn was stored as knowing everything by the time it ended.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime, timedelta, tzinfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kako.agents.chat import ChatReply, ChatRequest
from kako.db.accept_store import AcceptError, accept_option
from kako.db.calc_store import load_run
from kako.db.compare_read import read_compare
from kako.db.fact_store import load_entities, snapshot
from kako.db.moment import NotYet, past_moment, read_moment, write_moment
from kako.db.proposal_store import Evidence, approve, propose
from kako.demo.files import read_demo
from kako.demo.load import load_demo
from kako.engine import compute
from kako.facts.proposals import fact_payload
from tests.conftest import MakeSettings
from tests.integration.test_accept_option import WHY, A
from tests.integration.test_replan import T2, _people, _session_4, turn_1, turn_2
from tests.support.models import ScriptedBackend

pytestmark = pytest.mark.integration

DEC_1 = date(2026, 12, 1)


async def _food_costs_more(engine: AsyncEngine, household_id: uuid.UUID, by: uuid.UUID) -> None:
    """Somebody tells Kako a new number in another window, and says yes to it."""
    async with engine.begin() as conn:
        entity, fact = (
            await conn.execute(
                text(
                    "SELECT e.id, f.id FROM fact f JOIN entity e ON e.id = f.entity_id "
                    "WHERE f.household_id = :h AND e.name = 'Food' AND f.valid_to IS NULL "
                    "AND f.attribute = 'expense.monthly_amount' AND f.status = 'active'"
                ),
                {"h": household_id},
            )
        ).one()
        words = "Food is ₱19,500.00 from Dec 1, 2026"
        made = await propose(
            conn,
            household_id=household_id,
            kind="replace_fact",
            payload=fact_payload(
                entity_id=entity,
                attribute_key="expense.monthly_amount",
                value=19_500_00,
                valid_from=DEC_1,
                replaces=fact,
            ),
            explanation=words,
            idempotency_key="test:food",
            evidence=[Evidence("turn", "elsewhere:t1", words, by)],
            today=DEC_1,
            created_at=datetime.now(UTC),
        )
    async with engine.begin() as conn:
        await approve(conn, [made.proposal_id], person_id=by)


class Interrupted(ScriptedBackend):
    """While the model writes the turn's last reply, somebody changes the household."""

    engine: AsyncEngine
    changed = False

    async def chat(self, request: ChatRequest, *, deployment: str, key: str) -> ChatReply:
        if key.startswith(T2) and not self.changed:
            self.changed = True
            async with self.engine.connect() as conn:
                household_id = (await conn.execute(text("SELECT id FROM household"))).scalar_one()
            people = await _people(self.engine, household_id)
            await _food_costs_more(self.engine, household_id, people["Mara"])
        return await super().chat(request, deployment=deployment, key=key)


async def test_a_change_approved_while_kako_thinks_puts_the_plan_out_of_date(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    backend = Interrupted({**turn_1(), **turn_2()})
    backend.engine = migrated
    session, _, replanned = await _session_4(migrated, make_settings, {}, backend)
    assert backend.changed
    assert replanned.saved is not None
    plan_id = replanned.saved.plan_id
    assert plan_id is not None
    people = await _people(migrated, session.household_id)
    async with migrated.connect() as conn:
        # Every run the turn kept says what it was worked out from.
        kept = (await conn.execute(text("SELECT id, as_of_date, known_at FROM calc_run"))).all()
        entities = await load_entities(conn, session.household_id)
        assert kept
        for run_id, on, known_at in kept:
            again = await snapshot(conn, session.household_id, on, known_at)
            assert again.hash == (await load_run(conn, run_id)).snapshot_hash
        stored = await load_run(conn, replanned.calc_run_id)
        assert stored.known_at is not None
        then = await snapshot(conn, session.household_id, stored.as_of, stored.known_at)
        assert [f.value for f in compute(then, entities).figures] == [
            f.value for f in stored.figures
        ]
        # The plan can still be compared with what was true when it was made ...
        assert await read_compare(conn, session.household_id, plan_id)
    # ... but not accepted: the food isn't in it.
    async with migrated.begin() as conn:
        now = await write_moment(conn, session.household_id)
        with pytest.raises(AcceptError, match="facts have changed since plan"):
            await accept_option(
                conn, household_id=session.household_id, plan_id=plan_id, option=A,
                person_id=people["Jun"], words=WHY, now=now,
            )  # fmt: skip


class AnHourFast(datetime):
    """The clock of a machine set an hour ahead."""

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:
        return datetime.now(tz) + timedelta(hours=1)


async def test_a_machine_whose_clock_is_wrong_dates_no_proposal(
    migrated: AsyncEngine, make_settings: MakeSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next turn reads what waits for a yes as of Postgres's clock: a change dated by a machine
    an hour ahead wouldn't be there yet."""
    monkeypatch.setattr("kako.agents.ask.datetime", AnHourFast)
    _, told, _ = await _session_4(migrated, make_settings, {**turn_1(), **turn_2()})
    assert told.proposed
    async with migrated.connect() as conn:
        ahead = await conn.execute(
            text("SELECT kind FROM proposal WHERE created_at > clock_timestamp()")
        )
        assert ahead.all() == []


async def test_a_moment_still_ahead_can_t_be_read_at(migrated: AsyncEngine) -> None:
    async with migrated.begin() as conn:
        through = datetime(2026, 11, 20, tzinfo=UTC)
        household_id = await load_demo(conn, read_demo(), through=through)
    async with migrated.begin() as conn:
        now = await read_moment(conn, household_id)
        assert await past_moment(conn, household_id, now) == now
        with pytest.raises(NotYet, match="hasn't come yet"):
            await past_moment(conn, household_id, now + timedelta(hours=1))


async def test_a_reading_waits_for_a_yes_under_way_and_is_dated_after_it(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    session, _, _ = await _session_4(migrated, make_settings, {**turn_1(), **turn_2()})
    household_id = session.household_id

    async def read() -> datetime:
        async with migrated.begin() as conn:
            return await read_moment(conn, household_id)

    async with migrated.connect() as writer:
        written = await write_moment(writer, household_id)
        reading = asyncio.create_task(read())
        await asyncio.sleep(0.2)
        assert not reading.done()  # what is being written may still be dated before now
        await writer.commit()
    assert await reading > written

    # Two readers don't wait for each other.
    async with migrated.connect() as one:
        first = await read_moment(one, household_id)
        assert await asyncio.wait_for(read(), 5) > first


async def test_a_yes_that_waited_is_dated_when_its_turn_came(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    session, _, _ = await _session_4(migrated, make_settings, {**turn_1(), **turn_2()})
    people = await _people(migrated, session.household_id)
    async with migrated.connect() as reader:
        read_at = await read_moment(reader, session.household_id)
        saying_yes = asyncio.create_task(
            _food_costs_more(migrated, session.household_id, people["Mara"])
        )
        await asyncio.sleep(0.2)
        assert not saying_yes.done()
        await reader.commit()
    await saying_yes
    async with migrated.connect() as conn:
        recorded = (await conn.execute(text("SELECT max(recorded_at) FROM fact"))).scalar_one()
    assert recorded > read_at
