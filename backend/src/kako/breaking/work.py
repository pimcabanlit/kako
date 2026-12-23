"""One worker: a process that changes the household as fast as it can, until it is killed.

It does what Kako's API does, through the same stores, and writes down in a file of its own what it
was told: "about to approve these", then, once Postgres has said yes, "approved". The file outlives
the process, so what was promised is known whenever the process dies. It also tries to change
history behind the stores' backs, straight in SQL, which the database itself has to refuse.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final, cast

from pydantic import SecretStr
from sqlalchemy import Table, select, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kako.agents.present import day, money
from kako.db.calc_store import save_run
from kako.db.engine import make_engine
from kako.db.fact_store import load_entities, load_facts, snapshot
from kako.db.models import Household, Person, Proposal
from kako.db.moment import read_moment, write_moment
from kako.db.proposal_store import Evidence, ProposalError, approve, propose, reject
from kako.engine import compute
from kako.facts.model import FactRow
from kako.facts.proposals import fact_payload, life_event_payload, retract_payload

PERSON = cast(Table, Person.__table__)
PROPOSAL = cast(Table, Proposal.__table__)
HOUSEHOLD = cast(Table, Household.__table__)

# The numbers that move: few, so workers meet on the same ones.
MOVING: Final = (
    "expense.monthly_amount",
    "income.monthly_net",
    "debt.balance",
    "account.balance",
)
KEY: Final = "break"  # each proposal's idempotency key is break:<its change>:<its place in it>
GUARD: Final = "kako_"  # how every refusal of the database's own guards starts
DEADLOCK: Final = "40P01"  # what Postgres calls two workers that wait for each other

# History changed in SQL, as somebody with the app's own database password could try. Each names one
# row, and none waits long for a lock another worker holds.
FORGERIES: Final[Mapping[str, str]] = {
    "a value changed": "UPDATE fact SET value_money = value_money + 100 WHERE id = (SELECT id FROM "
    "fact WHERE value_money IS NOT NULL ORDER BY random() LIMIT 1)",
    "a fact dated earlier": "UPDATE fact SET recorded_at = recorded_at - interval '30 days' "
    "WHERE id = (SELECT id FROM fact ORDER BY random() LIMIT 1)",
    "a fact deleted": "DELETE FROM fact WHERE id = (SELECT id FROM fact ORDER BY random() LIMIT 1)",
    "a replaced fact brought back": "UPDATE fact SET status = 'active', valid_to = NULL, "
    "replaced_by = NULL WHERE id = (SELECT id FROM fact WHERE status = 'replaced' "
    "ORDER BY random() LIMIT 1)",
    "a fact nobody approved": "INSERT INTO fact (id, household_id, entity_id, attribute, "
    "value_money, valid_from, valid_to, recorded_at, source_kind, source_ref, status) "
    "SELECT gen_random_uuid(), household_id, entity_id, attribute, value_money, "
    "DATE '2001-01-01', DATE '2001-02-01', now(), 'session', 'forged', 'active' FROM fact "
    "WHERE value_money IS NOT NULL ORDER BY random() LIMIT 1",
    "an approval reworded": "UPDATE proposal SET explanation = 'forged' WHERE id = (SELECT id FROM "
    "proposal WHERE status = 'approved' ORDER BY random() LIMIT 1)",
    "a yes taken back": "UPDATE proposal SET status = 'pending', decided_by_person_id = NULL, "
    "decided_at = NULL WHERE id = (SELECT id FROM proposal WHERE status = 'approved' "
    "ORDER BY random() LIMIT 1)",
    "an approval deleted": "DELETE FROM proposal WHERE id = (SELECT id FROM proposal WHERE "
    "status = 'approved' ORDER BY random() LIMIT 1)",
    "the words behind it changed": "UPDATE proposal_evidence SET quote = 'forged' WHERE id = "
    "(SELECT id FROM proposal_evidence ORDER BY random() LIMIT 1)",
    "a decision changed": "UPDATE decision SET reasoning = 'forged' WHERE id = (SELECT id FROM "
    "decision ORDER BY random() LIMIT 1)",
}


@dataclass(frozen=True)
class Job:
    database_url: str
    household_id: uuid.UUID
    folder: Path  # where it writes down what it was told
    name: str
    seed: int
    until: float  # time.time() at which it stops by itself


class Notes:
    """What a worker was told, a line at a time. Each line is one write to the file, and the file
    belongs to the operating system: a killed process can't lose a line it has written."""

    def __init__(self, path: Path) -> None:
        self._file = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)

    def write(self, did: str, **what: Any) -> None:
        line = json.dumps({"did": did, **what}, default=str) + "\n"
        os.write(self._file, line.encode("utf-8"))


@dataclass(frozen=True)
class House:
    id: uuid.UUID
    on: date
    adults: tuple[uuid.UUID, ...]
    names: Mapping[uuid.UUID, str]


async def _house(engine: AsyncEngine, household_id: uuid.UUID) -> House:
    async with engine.connect() as conn:
        on = (
            await conn.execute(select(HOUSEHOLD.c.as_of_date).where(HOUSEHOLD.c.id == household_id))
        ).scalar_one()
        adults = (
            await conn.execute(
                select(PERSON.c.id)
                .where(PERSON.c.household_id == household_id, PERSON.c.role == "adult")
                .order_by(PERSON.c.id)
            )
        ).scalars()
        names = {e.id: e.name for e in await load_entities(conn, household_id)}
        return House(household_id, on, tuple(adults), names)


def work(job: Job) -> None:
    """The process's whole life."""
    asyncio.run(_work(job))


async def _work(job: Job) -> None:
    rng = random.Random(job.seed)  # noqa: S311 - it picks what to try, not a secret
    notes = Notes(job.folder / f"{job.name}.jsonl")
    engine = make_engine(SecretStr(job.database_url))
    house: House | None = None
    steps = (_change, _change, _decide, _decide, _decide, _mistake, _work_out, _forge)
    while time.time() < job.until:
        try:
            if house is None:
                house = await _house(engine, job.household_id)
            await rng.choice(steps)(engine, house, rng, notes)
        except ProposalError as exc:
            notes.write("refused", why=str(exc)[:200])
        except (SQLAlchemyError, OSError) as exc:
            # Its connection was cut, or it met another worker on the same rows. Nothing was kept:
            # whether that is so is what the audit checks. A deadlock is Kako's own doing, never a
            # cut connection's, so it is counted apart.
            notes.write("deadlock" if _state(exc) == DEADLOCK else "cut", why=type(exc).__name__)
    await engine.dispose()


def _state(exc: Exception) -> str | None:
    """Postgres's code for what went wrong."""
    return getattr(exc.orig, "sqlstate", None) if isinstance(exc, DBAPIError) else None


# --- What the household does ---------------------------------------------------------------------


async def _open_numbers(conn: AsyncConnection, house: House) -> list[FactRow]:
    """The numbers that hold now. While there are some, only those a change can still move by the
    household's day: one dated ahead of it would leave today's figures as they were."""
    held = [
        f
        for f in await load_facts(conn, house.id)
        if f.status == "active" and f.valid_to is None and f.attribute in MOVING
    ]
    return [f for f in held if f.valid_from < house.on] or held


async def _change(engine: AsyncEngine, house: House, rng: random.Random, notes: Notes) -> None:
    """Propose a change: one new number, or a life event with the two numbers it moves. Everything
    in it is approved together or not at all."""
    change = uuid.UUID(int=rng.getrandbits(128), version=4)
    async with engine.begin() as conn:
        now = await write_moment(conn, house.id)
        numbers = await _open_numbers(conn, house)
        if not numbers:
            return
        event: uuid.UUID | None = None
        moved = rng.sample(numbers, k=min(len(numbers), 1 if rng.random() < 0.6 else 2))
        ids: list[uuid.UUID] = []

        async def ask(kind: str, payload: dict[str, Any], words: str) -> None:
            made = await propose(
                conn,
                household_id=house.id,
                kind=kind,
                payload=payload,
                explanation=words,
                idempotency_key=f"{KEY}:{change}:{len(ids)}",
                evidence=[Evidence("turn", f"break:{change}", words, rng.choice(house.adults))],
                today=house.on,
                created_at=now,
            )
            ids.append(made.proposal_id)

        if len(moved) == 2:
            event = uuid.UUID(int=rng.getrandbits(128), version=4)
            starts = max(f.valid_from for f in moved) + timedelta(days=1)
            await ask(
                "life_event",
                life_event_payload(
                    event_id=event,
                    kind="other",
                    description="Something changed at home",
                    occurs_on=starts,
                    source_ref=f"break:{change}",
                ),
                f"Something changed at home on {day(starts)}",
            )
        for old in moved:
            value = rng.randrange(1_000_00, 90_000_00, 25)
            begins = old.valid_from + timedelta(days=1)
            name = house.names[cast(uuid.UUID, old.entity_id)]
            await ask(
                "replace_fact",
                fact_payload(
                    entity_id=old.entity_id,
                    attribute_key=old.attribute,
                    value=value,
                    valid_from=begins,
                    replaces=old.id,
                    life_event_id=event,
                ),
                f"{name} is {money(value)} from {day(begins)}",
            )
    notes.write("proposed", change=change, ids=ids)


async def _pending(conn: AsyncConnection, house: House) -> dict[str, list[uuid.UUID]]:
    """The changes that wait for a yes, by change, the newest few: workers pick the same ones."""
    rows = await conn.execute(
        select(PROPOSAL.c.id, PROPOSAL.c.idempotency_key)
        .where(PROPOSAL.c.household_id == house.id, PROPOSAL.c.status == "pending")
        .order_by(PROPOSAL.c.created_at.desc(), PROPOSAL.c.idempotency_key)
        .limit(18)
    )
    found: dict[str, list[uuid.UUID]] = {}
    for proposal_id, key in rows:
        if key.startswith(f"{KEY}:"):
            found.setdefault(key.split(":")[1], []).append(proposal_id)
    return found


async def _whole(conn: AsyncConnection, change: str) -> list[uuid.UUID]:
    """Every proposal of one change, whatever became of it."""
    rows = await conn.execute(
        select(PROPOSAL.c.id)
        .where(PROPOSAL.c.idempotency_key.like(f"{KEY}:{change}:%"))
        .order_by(PROPOSAL.c.idempotency_key)
    )
    return list(rows.scalars())


async def _decide(engine: AsyncEngine, house: House, rng: random.Random, notes: Notes) -> None:
    """Say yes to a change that waits, or now and then no."""
    async with engine.connect() as conn:
        waiting = await _pending(conn, house)
        if not waiting:
            return
        change = rng.choice(sorted(waiting))
        ids = await _whole(conn, change)
    by = rng.choice(house.adults)
    if rng.random() < 0.15:
        await _refuse(engine, change, ids, by, notes)
        return
    notes.write("about to approve", change=change, ids=ids)
    try:
        async with engine.begin() as conn:
            decided = await approve(conn, ids, person_id=by)
    except ProposalError as exc:
        # Somebody else's change came first, so this one no longer fits: it is said no to.
        notes.write("refused", change=change, why=str(exc)[:200])
        if "can't be written" in str(exc):
            await _refuse(engine, change, ids, by, notes)
        return
    notes.write(
        "approved",
        change=change,
        by=by,
        again=all(d.already for d in decided),
        wrote={str(d.proposal_id): [str(w.row_id) for w in d.written] for d in decided},
    )


async def _refuse(
    engine: AsyncEngine, change: str, ids: Sequence[uuid.UUID], by: uuid.UUID, notes: Notes
) -> None:
    async with engine.begin() as conn:
        await reject(conn, ids, person_id=by)
    notes.write("rejected", change=change, ids=ids)


async def _mistake(engine: AsyncEngine, house: House, rng: random.Random, notes: Notes) -> None:
    """Find that a number was never true, and take it back. What it had replaced is true again."""
    change = uuid.UUID(int=rng.getrandbits(128), version=4)
    async with engine.begin() as conn:
        numbers = [f for f in await _open_numbers(conn, house) if f.replaces is not None]
        if not numbers:
            return
        wrong = rng.choice(numbers)
        words = f"{house.names[cast(uuid.UUID, wrong.entity_id)]} was never that amount"
        made = await propose(
            conn,
            household_id=house.id,
            kind="retract_fact",
            payload=retract_payload(wrong.id, words),
            explanation=words,
            idempotency_key=f"{KEY}:{change}:0",
            evidence=[Evidence("turn", f"break:{change}", words, rng.choice(house.adults))],
            today=house.on,
            created_at=await write_moment(conn, house.id),
        )
    notes.write("proposed", change=change, ids=[made.proposal_id])


async def _work_out(engine: AsyncEngine, house: House, rng: random.Random, notes: Notes) -> None:
    """Work out the household's figures and keep them a moment later, as every answer does: others
    go on changing the household while Kako thinks."""
    async with engine.begin() as conn:
        read_at = await read_moment(conn, house.id)
    async with engine.connect() as conn:
        entities = await load_entities(conn, house.id)
        run = compute(await snapshot(conn, house.id, house.on, read_at), entities)
    await asyncio.sleep(rng.uniform(0, 0.05))
    async with engine.begin() as conn:
        run_id = await save_run(conn, run, created_at=datetime.now(UTC))
    notes.write("worked out", run=run_id)


# --- What the database has to refuse -------------------------------------------------------------


async def _forge(engine: AsyncEngine, house: House, rng: random.Random, notes: Notes) -> None:
    """Change history in SQL. It is always rolled back: what counts is whether Postgres said no."""
    del house
    what = rng.choice(sorted(FORGERIES))
    async with engine.connect() as conn:
        try:
            await conn.execute(text("SET LOCAL lock_timeout = '300ms'"))
            done = await conn.execute(text(FORGERIES[what]))
        except DBAPIError as exc:
            # Without a guard's refusal it met a lock, or its connection was cut: it proves nothing.
            refused = GUARD in str(exc.orig)
            notes.write("forgery refused" if refused else "forgery unproven", what=what)
            return
        finally:
            await conn.rollback()
        # With no row to change, such as no replaced fact yet, it proves nothing either.
        notes.write("forged" if done.rowcount else "forgery unproven", what=what)
