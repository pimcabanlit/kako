"""Load a made-up household into Postgres, through the same fact store a real household uses.

The seed goes in as seed facts. Each later change becomes a proposal an adult approved, and then the
write that proposal names, so V-08 holds for every fact after the seed (Pim, Nov 17). Each decision
of the story (`decisions.toml`) follows the change it names, or comes in its own moment in time
order with the changes, in a session row of its own, proposed and approved through the proposal
store like any other decision. A month that is over (`months.csv`) comes in on the day it was added,
one approved fact a line. `through` stops the replay at a point in the story; without it, only
the seed is loaded. Demo mode tells the story in pieces around the sessions it plays
(`tell_story`): `skip` leaves out the changes a session makes itself, `played` the decisions of the
sessions played (`demo/mode.py`).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from datetime import UTC, datetime, time
from typing import Any, cast

from sqlalchemy import Table, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.agents.ask import LOCAL_PREFIX
from kako.db.fact_store import (
    NewFact,
    load_facts,
    record_fact,
    record_seed_fact,
    replace_fact,
    snapshot,
)
from kako.db.models import Entity, Household, LifeEvent, Person, Proposal, Session
from kako.db.proposal_store import Evidence, approve, propose
from kako.decisions.assumptions import assumptions
from kako.demo.files import Change, DemoDecision, DemoHousehold, MonthFile
from kako.engine.months import ACTUAL
from kako.facts.proposals import (
    DecisionWrite,
    OptionWrite,
    decision_payload,
    fact_payload,
    idempotency_key,
    life_event_payload,
)

HOUSEHOLD = cast(Table, Household.__table__)
PERSON = cast(Table, Person.__table__)
ENTITY = cast(Table, Entity.__table__)
PROPOSAL = cast(Table, Proposal.__table__)
LIFE_EVENT = cast(Table, LifeEvent.__table__)
SESSION = cast(Table, Session.__table__)


class DemoLoadError(Exception):
    """The demo can't be loaded here, such as into a database that already holds it."""


def seed_time(demo: DemoHousehold) -> datetime:
    """When the seed is recorded: the start of the household's first day, in UTC."""
    return datetime.combine(demo.household.as_of_date, time(), tzinfo=UTC)


async def load_demo(
    conn: AsyncConnection,
    demo: DemoHousehold,
    *,
    through: datetime | None = None,
    skip: Collection[int] = (),
    played: Collection[str] = (),
) -> uuid.UUID:
    """Load the household, its seed, and the story up to `through` (`tell_story`; without it, only
    the seed). One transaction."""
    if through is not None and through.tzinfo is None:
        raise DemoLoadError("--through needs its time zone, such as 2026-12-01T12:00+08:00")
    async with conn.begin_nested() if conn.in_transaction() else conn.begin():
        existing = await conn.execute(
            select(HOUSEHOLD.c.id).where(HOUSEHOLD.c.name == demo.household.name)
        )
        if existing.first() is not None:
            raise DemoLoadError(f"{demo.household.name} is already loaded")
        h = demo.household
        household_id = uuid.uuid4()
        await conn.execute(
            HOUSEHOLD.insert().values(
                id=household_id,
                name=h.name,
                currency=h.currency,
                timezone=h.timezone,
                as_of_date=h.as_of_date,
                created_at=seed_time(demo),
            )
        )
        people: dict[str, uuid.UUID] = {}
        for person in demo.people:
            people[person.key] = uuid.uuid4()
            await conn.execute(
                PERSON.insert().values(
                    id=people[person.key],
                    household_id=household_id,
                    display_name=person.display_name,
                    role=person.role,
                    birth_year=person.birth_year,
                )
            )
        entities: dict[str, uuid.UUID] = {}
        for entity in demo.entities:
            entities[entity.key] = uuid.uuid4()
            await conn.execute(
                ENTITY.insert().values(
                    id=entities[entity.key],
                    household_id=household_id,
                    kind=entity.kind,
                    name=entity.name,
                    owner_person_id=people[entity.owner] if entity.owner else None,
                    opened_on=entity.opened_on,
                    closed_on=entity.closed_on,
                )
            )
        for seed in demo.facts:
            await record_seed_fact(
                conn,
                NewFact(
                    household_id=household_id,
                    entity_id=entities[seed.entity] if seed.entity else None,
                    attribute=seed.attribute,
                    value=seed.value,
                    valid_from=seed.valid_from,
                    source_kind="seed",
                    source_ref=seed.source_ref,
                ),
                recorded_at=seed_time(demo),
            )
        if through is not None:
            await tell_story(conn, demo, household_id, through=through, skip=skip, played=played)
        return household_id


async def tell_story(
    conn: AsyncConnection,
    demo: DemoHousehold,
    household_id: uuid.UUID,
    *,
    after: datetime | None = None,
    through: datetime,
    skip: Collection[int] = (),
    played: Collection[str] = (),
) -> None:
    """What happened after `after` (None: from the start) up to `through`, in time order, in the
    caller's transaction: every change but those in `skip`, and every decision but those of the
    sessions in `played` (their titles), each after the change it follows. The household's date
    moves on to `through`'s day."""

    async def ids(table: Table, name: str) -> dict[str, uuid.UUID]:
        rows = await conn.execute(
            select(table.c[name], table.c.id).where(table.c.household_id == household_id)
        )
        return {row[0]: row[1] for row in rows}

    by_name, entity_names = await ids(PERSON, "display_name"), await ids(ENTITY, "name")
    people = {p.key: by_name[p.display_name] for p in demo.people}
    entities = {e.key: entity_names[e.name] for e in demo.entities}
    events: dict[str, uuid.UUID] = {}

    def due(at: datetime) -> bool:
        return at <= through and (after is None or at > after)

    decisions = [
        (n, d) for n, d in enumerate(demo.decisions, start=1)
        if d.session not in played and due(d.recorded_at)
    ]  # fmt: skip
    # Decisions in their own moment (no `after`), by time, each before the next change.
    own = sorted((nd for nd in decisions if nd[1].after is None), key=lambda nd: nd[1].recorded_at)
    months = [m for m in demo.months if due(m.recorded_at)]
    for change in demo.changes:
        if not due(change.recorded_at):
            continue
        while months and months[0].recorded_at <= change.recorded_at:
            await _keep_month(conn, demo, household_id, months.pop(0), people, entities)
        while own and own[0][1].recorded_at < change.recorded_at:
            await _decide(conn, household_id, *own.pop(0), people)
        if change.seq not in skip:
            await _apply(conn, household_id, change, people, entities, events)
        for n, decision in decisions:
            if decision.after == change.seq:
                await _decide(conn, household_id, n, decision, people)
    for month in months:
        await _keep_month(conn, demo, household_id, month, people, entities)
    while own:
        await _decide(conn, household_id, *own.pop(0), people)
    await conn.execute(
        update(HOUSEHOLD)
        .where(HOUSEHOLD.c.id == household_id, HOUSEHOLD.c.as_of_date < through.date())
        .values(as_of_date=through.date())
    )


async def _decide(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    n: int,
    decision: DemoDecision,
    people: Mapping[str, uuid.UUID],
) -> None:
    """A decision of the story: its session, then a `decision` proposal with the household's words
    as evidence, approved by the person who decided, at the moment it was recorded."""
    session_id = uuid.uuid4()
    await conn.execute(
        SESSION.insert().values(
            id=session_id,
            household_id=household_id,
            meko_conversation_id=f"{LOCAL_PREFIX}{uuid.uuid4().hex}",  # no Meko conversation
            title=decision.session,
            household_date=decision.session_date,
            started_at=decision.recorded_at,
            ended_at=decision.recorded_at,
        )
    )
    snap = await snapshot(conn, household_id, decision.valid_from, decision.recorded_at)
    write = DecisionWrite(
        id=uuid.uuid4(),
        session_id=session_id,
        question=decision.question,
        reasoning=decision.reasoning,
        valid_from=decision.valid_from,
        chosen=decision.chosen,
        options=tuple(
            OptionWrite(uuid.uuid4(), o.label, None, o.rejected_reason, o.tags)
            for o in decision.options
        ),
        assumptions=assumptions(snap),
        plan_id=None,
        revises=(),
    )
    person = people[decision.decided_by]
    proposed = await propose(
        conn,
        household_id=household_id,
        kind="decision",
        payload=decision_payload(write),
        explanation=f"{decision.session}: {decision.chosen}",
        idempotency_key=idempotency_key(f"demo:{household_id}", "decision", f"decision/{n}"),
        evidence=[Evidence("turn", f"{decision.session}: decision", decision.quote, person)],
        today=decision.valid_from,
        created_at=decision.recorded_at,
    )
    await approve(conn, [proposed.proposal_id], person_id=person, decided_at=decision.recorded_at)


async def _keep_month(
    conn: AsyncConnection,
    demo: DemoHousehold,
    household_id: uuid.UUID,
    month: MonthFile,
    people: Mapping[str, uuid.UUID],
    entities: Mapping[str, uuid.UUID],
) -> None:
    """What one month came to: one fact a line, for that month alone (V-19), each approved by the
    person who added the month."""
    row = {e.key: e for e in demo.entities}
    for key, amount in month.actuals:
        new = NewFact(
            household_id=household_id,
            entity_id=entities[key],
            attribute=ACTUAL["income" if row[key].kind == "income" else "expense"],
            value=amount,
            valid_from=month.first,
            valid_to=month.end,
            source_kind="statement",
            source_ref=month.source_ref,
        )
        payload = fact_payload(
            entity_id=new.entity_id,
            attribute_key=new.attribute,
            value=new.value,
            valid_from=new.valid_from,
            valid_to=new.valid_to,
        )
        proposal_id = await _proposal(
            conn,
            household_id,
            "new_fact",
            payload,
            people[month.decided_by],
            at=month.recorded_at,
            key=f"month/{month.first:%Y-%m}/{key}",
            explanation=f"{row[key].name}, {month.first:%B %Y}, added up from {month.source_ref}",
        )
        await record_fact(conn, new, proposal_id=proposal_id, recorded_at=month.recorded_at)


async def _proposal(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    kind: str,
    payload: dict[str, Any],
    decided_by: uuid.UUID,
    *,
    at: datetime,
    key: str,
    explanation: str,
) -> uuid.UUID:
    proposal_id = uuid.uuid4()
    await conn.execute(
        PROPOSAL.insert().values(
            id=proposal_id,
            household_id=household_id,
            kind=kind,
            payload=payload,
            explanation=explanation,
            status="approved",
            decided_by_person_id=decided_by,
            decided_at=at,
            idempotency_key=f"demo:{household_id}:{key}",
            created_at=at,
        )
    )
    return proposal_id


async def _apply(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    change: Change,
    people: Mapping[str, uuid.UUID],
    entities: Mapping[str, uuid.UUID],
    events: dict[str, uuid.UUID],
) -> None:

    async def approved(kind: str, payload: dict[str, Any]) -> uuid.UUID:
        return await _proposal(
            conn,
            household_id,
            kind,
            payload,
            people[change.decided_by],
            at=change.recorded_at,
            key=str(change.seq),
            explanation=change.explanation,
        )

    if change.kind == "life_event":
        if change.life_event is None:
            raise DemoLoadError(f"life event {change.seq} has no key")
        events[change.life_event] = uuid.uuid4()
        payload = life_event_payload(
            event_id=events[change.life_event],
            kind=change.attribute,
            description=str(change.value),
            occurs_on=change.valid_from,
            source_ref=change.source_ref,
        )
        proposal_id = await approved("life_event", payload)
        await conn.execute(
            LIFE_EVENT.insert().values(
                id=events[change.life_event],
                household_id=household_id,
                kind=change.attribute,
                description=str(change.value),
                occurs_on=change.valid_from,
                recorded_at=change.recorded_at,
                source_ref=change.source_ref,
                proposal_id=proposal_id,
            )
        )
        return
    new = NewFact(
        household_id=household_id,
        entity_id=entities[change.entity] if change.entity else None,
        attribute=change.attribute,
        value=change.value,
        valid_from=change.valid_from,
        source_kind=change.source_kind,
        source_ref=change.source_ref,
        life_event_id=events[change.life_event] if change.life_event else None,
    )
    current = [
        f
        for f in await load_facts(conn, household_id)
        if (f.entity_id, f.attribute) == (new.entity_id, new.attribute)
        and f.status == "active"
        and f.valid_to is None
    ]
    replaces = current[0].id if current and change.kind != "new_fact" else None
    if change.kind == "replace_fact" and replaces is None:
        raise DemoLoadError(f"change {change.seq} replaces a fact that isn't there")
    payload = fact_payload(
        entity_id=new.entity_id,
        attribute_key=new.attribute,
        value=new.value,
        valid_from=new.valid_from,
        replaces=replaces,
        life_event_id=new.life_event_id,
    )
    proposal_id = await approved(change.kind, payload)
    if replaces is None:
        await record_fact(conn, new, proposal_id=proposal_id, recorded_at=change.recorded_at)
    else:
        await replace_fact(
            conn, replaces, new, proposal_id=proposal_id, recorded_at=change.recorded_at
        )
