"""The fact store: record, replace and retract facts, and read snapshots, in Postgres.

Every write is one transaction that locks the household's row first, so two writes to the same
household can't interleave. The rules are checked here before writing, with plain-language errors;
the database guard (migration 0003) and the check constraints refuse the same things again, so no
other code path can break them.

docs/data-model.md, "Facts": a change is a new fact that replaces the old one; a mistake is
retracted, never deleted; every non-seed fact comes from an approved proposal (V-08), and is
exactly the write that proposal's payload names, once ("Proposal payloads"). Only the seed loader
records a fact without a proposal (`record_seed_fact`), and a seed fact never replaces another.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, cast

from sqlalchemy import Table, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.db.models import Decision, Entity, Fact, Household, LifeEvent, Proposal
from kako.facts.attributes import RULE_PREFIX, Attribute, attribute, slot_of
from kako.facts.model import EntityRow, FactRow, FactValue, SourceKind
from kako.facts.proposals import (
    RECORD_KINDS,
    REPLACE_KINDS,
    RETRACT_KINDS,
    PayloadError,
    check_payload,
    fact_payload,
    retract_payload,
)
from kako.facts.rules import (
    ONE_AT_A_TIME,
    ApprovedRow,
    Violation,
    validate,
    windows_overlap,
)
from kako.facts.snapshot import Snapshot, take_snapshot
from kako.facts.values import FactValueError, check_window, value_columns

FACT = cast(Table, Fact.__table__)
ENTITY = cast(Table, Entity.__table__)
PROPOSAL = cast(Table, Proposal.__table__)


class FactStoreError(Exception):
    """A write the rules refuse. The message says why in plain words."""


@dataclass(frozen=True)
class NewFact:
    """A value to record. `valid_to` is set only for a period already known to have ended."""

    household_id: uuid.UUID
    entity_id: uuid.UUID | None
    attribute: str
    value: FactValue
    valid_from: date
    source_kind: SourceKind
    source_ref: str
    valid_to: date | None = None
    life_event_id: uuid.UUID | None = None


@asynccontextmanager
async def _atomic(conn: AsyncConnection) -> AsyncIterator[None]:
    """One transaction: the caller's (as a savepoint) or a new one."""
    if conn.in_transaction():
        async with conn.begin_nested():
            yield
    else:
        async with conn.begin():
            yield


def _fact_row(mapping: Any) -> FactRow:
    return FactRow(**{name: mapping[name] for name in FactRow.__dataclass_fields__})


async def _lock_household(conn: AsyncConnection, household_id: uuid.UUID) -> None:
    found = await conn.execute(
        select(Household.__table__.c.id)
        .where(Household.__table__.c.id == household_id)
        .with_for_update()
    )
    if found.scalar_one_or_none() is None:
        raise FactStoreError(f"household {household_id} doesn't exist")


async def _get_fact(conn: AsyncConnection, fact_id: uuid.UUID) -> FactRow:
    row = (await conn.execute(select(FACT).where(FACT.c.id == fact_id))).mappings().one_or_none()
    if row is None:
        raise FactStoreError(f"fact {fact_id} doesn't exist")
    return _fact_row(row)


async def load_facts(conn: AsyncConnection, household_id: uuid.UUID) -> list[FactRow]:
    """Every fact of a household, in every status, in one query."""
    result = await conn.execute(
        select(FACT).where(FACT.c.household_id == household_id).order_by(FACT.c.id)
    )
    return [_fact_row(row) for row in result.mappings()]


async def load_entities(conn: AsyncConnection, household_id: uuid.UUID) -> list[EntityRow]:
    result = await conn.execute(
        select(
            ENTITY.c.id,
            ENTITY.c.household_id,
            ENTITY.c.kind,
            ENTITY.c.name,
            ENTITY.c.opened_on,
            ENTITY.c.closed_on,
        )
        .where(ENTITY.c.household_id == household_id)
        .order_by(ENTITY.c.id)
    )
    return [EntityRow(**row) for row in result.mappings()]


async def snapshot(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    on: date,
    known_at: datetime | None = None,
) -> Snapshot:
    """What was true on `on`, as Kako knew it at `known_at` (None: now). One query."""
    return take_snapshot(household_id, await load_facts(conn, household_id), on, known_at)


async def _check_proposal(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    proposal_id: uuid.UUID | None,
    kinds: frozenset[str],
    expected: dict[str, Any],
) -> None:
    """The proposal is this household's, approved, of a kind that may make this write, and its
    payload is exactly this write (V-08)."""
    if proposal_id is None:
        raise FactStoreError("only the seed is recorded without an approved proposal (V-08)")
    row = (
        (
            await conn.execute(
                select(
                    PROPOSAL.c.household_id, PROPOSAL.c.status, PROPOSAL.c.kind, PROPOSAL.c.payload
                ).where(PROPOSAL.c.id == proposal_id)
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None or row["household_id"] != household_id:
        raise FactStoreError(f"proposal {proposal_id} isn't this household's")
    if row["status"] != "approved":
        raise FactStoreError(f"proposal {proposal_id} is {row['status']}, not approved (V-08)")
    if row["kind"] not in kinds:
        allowed = ", ".join(sorted(kinds))
        raise FactStoreError(f"a {row['kind']} proposal can't do this; it takes {allowed}")
    try:
        check_payload(row["payload"], expected)
    except PayloadError as exc:
        raise FactStoreError(f"proposal {proposal_id} doesn't approve this write: {exc}") from exc


async def _check_unused(conn: AsyncConnection, proposal_id: uuid.UUID) -> None:
    """A proposal writes one fact at most (and the database's unique key says so too)."""
    used = await conn.execute(select(FACT.c.id).where(FACT.c.proposal_id == proposal_id))
    if used.first() is not None:
        raise FactStoreError(f"proposal {proposal_id} has already written its fact")


def _payload_of(new: NewFact, replaces: uuid.UUID | None) -> dict[str, Any]:
    return fact_payload(
        entity_id=new.entity_id,
        attribute_key=new.attribute,
        value=new.value,
        valid_from=new.valid_from,
        valid_to=new.valid_to,
        replaces=replaces,
        life_event_id=new.life_event_id,
    )


async def _check_new(
    conn: AsyncConnection, new: NewFact
) -> tuple[Attribute, dict[str, FactValue | None]]:
    """The checks every new fact passes: catalog, value, entity, window and source."""
    try:
        attr = attribute(new.attribute)
        columns = value_columns(attr, new.value)
        check_window(attr, new.valid_from, new.valid_to)
    except (KeyError, FactValueError) as exc:
        raise FactStoreError(str(exc).strip("'\"")) from exc
    if new.valid_to is not None and new.valid_to <= new.valid_from:
        raise FactStoreError("a fact's window must end after it starts")
    if attr.household_wide:
        if new.entity_id is not None:
            raise FactStoreError(f"{attr.key} is about the household, not an entity")
    else:
        if new.entity_id is None:
            raise FactStoreError(f"{attr.key} needs an entity")
        entity = (
            (await conn.execute(select(ENTITY).where(ENTITY.c.id == new.entity_id)))
            .mappings()
            .one_or_none()
        )
        if entity is None or entity["household_id"] != new.household_id:
            raise FactStoreError(f"entity {new.entity_id} isn't this household's")
        if entity["kind"] not in attr.entity_kinds:
            raise FactStoreError(
                f"{attr.key} doesn't describe {entity['name']}, which is a {entity['kind']} entity"
            )
        if entity["opened_on"] is not None and new.valid_from < entity["opened_on"]:
            raise FactStoreError(f"{entity['name']} opened on {entity['opened_on']} (V-06)")
        if entity["closed_on"] is not None and new.valid_from >= entity["closed_on"]:
            raise FactStoreError(f"{entity['name']} closed on {entity['closed_on']} (V-06)")
    if not new.source_ref.strip():
        raise FactStoreError("a fact needs a source reference")
    return attr, columns


async def _check_no_overlap(
    conn: AsyncConnection, new: NewFact, replaces: uuid.UUID | None = None
) -> None:
    """V-02: one value at a time for an entity and attribute (for a habit, one situation),
    besides the one it replaces."""
    slot = slot_of(new.attribute, new.value)
    for fact in await load_facts(conn, new.household_id):
        if (
            fact.entity_id == new.entity_id
            and fact.slot == slot
            and fact.id != replaces
            and fact.status in ("active", "replaced")
            and windows_overlap(fact.valid_from, fact.valid_to, new.valid_from, new.valid_to)
        ):
            raise FactStoreError(
                f"{slot} already has a value from {fact.valid_from}; replace it instead (V-02)"
            )


async def _check_one_at_a_time(conn: AsyncConnection, new: NewFact) -> None:
    """V-16 and V-18: at most one emergency fund, and one goal that waits, on any date."""
    for rule, what in ONE_AT_A_TIME.items():
        if not what.holds(new.attribute, new.value):
            continue
        for fact in await load_facts(conn, new.household_id):
            if (
                what.holds(fact.attribute, fact.value)
                and fact.status in ("active", "replaced")
                and fact.entity_id != new.entity_id
                and windows_overlap(fact.valid_from, fact.valid_to, new.valid_from, new.valid_to)
            ):
                raise FactStoreError(f"there is already another {what.name} then ({rule})")


def _row_values(
    new: NewFact,
    columns: dict[str, FactValue | None],
    *,
    proposal_id: uuid.UUID | None,
    recorded_at: datetime,
    replaces: uuid.UUID | None,
) -> dict[str, Any]:
    if recorded_at.tzinfo is None:
        raise FactStoreError("recorded_at must carry its time zone (UTC)")
    return {
        "id": uuid.uuid4(),
        "household_id": new.household_id,
        "entity_id": new.entity_id,
        "attribute": new.attribute,
        **columns,
        "valid_from": new.valid_from,
        "valid_to": new.valid_to,
        "replaces": replaces,
        "replaced_by": None,
        "status": "active",
        "recorded_at": recorded_at,
        "retracted_at": None,
        "retraction_reason": None,
        "source_kind": new.source_kind,
        "source_ref": new.source_ref,
        "proposal_id": proposal_id,
        "life_event_id": new.life_event_id,
    }


async def _record(
    conn: AsyncConnection,
    new: NewFact,
    proposal_id: uuid.UUID | None,
    recorded_at: datetime,
) -> FactRow:
    async with _atomic(conn):
        await _lock_household(conn, new.household_id)
        _, columns = await _check_new(conn, new)
        if proposal_id is not None:
            await _check_proposal(
                conn, new.household_id, proposal_id, RECORD_KINDS, _payload_of(new, None)
            )
            await _check_unused(conn, proposal_id)
        await _check_no_overlap(conn, new)
        await _check_one_at_a_time(conn, new)
        values = _row_values(
            new, columns, proposal_id=proposal_id, recorded_at=recorded_at, replaces=None
        )
        await conn.execute(FACT.insert().values(values))
        return await _get_fact(conn, values["id"])


async def record_seed_fact(
    conn: AsyncConnection, new: NewFact, *, recorded_at: datetime
) -> FactRow:
    """Load one fact of the household's seed: what was true before the first session. Only the
    seed loader calls this; everything after the seed comes through `record_fact`."""
    if new.source_kind != "seed":
        raise FactStoreError("only a seed fact is loaded without a proposal")
    return await _record(conn, new, None, recorded_at)


async def record_fact(
    conn: AsyncConnection,
    new: NewFact,
    *,
    proposal_id: uuid.UUID,
    recorded_at: datetime,
) -> FactRow:
    """Record the value an approved proposal names, for an entity and attribute that has no
    value in that window yet."""
    if new.source_kind == "seed":
        raise FactStoreError("a seed fact is loaded with record_seed_fact, without a proposal")
    if proposal_id is None:
        raise FactStoreError("only the seed is recorded without an approved proposal (V-08)")
    return await _record(conn, new, proposal_id, recorded_at)


async def replace_fact(
    conn: AsyncConnection,
    old_id: uuid.UUID,
    new: NewFact,
    *,
    proposal_id: uuid.UUID,
    recorded_at: datetime,
) -> FactRow:
    """A change in the household's life: the new value starts, and the old one ends that day.

    The old fact must be open (`active`, no end). The new one is inserted first, then the old one
    is closed (`valid_to` = the new start, `replaced_by` = the new fact, `replaced`), in one
    transaction. The proposal's payload names the old fact and the new value.
    """
    if new.source_kind == "seed":
        raise FactStoreError("a seed fact never replaces another; changes come through proposals")
    async with _atomic(conn):
        await _lock_household(conn, new.household_id)
        old = await _get_fact(conn, old_id)
        if old.household_id != new.household_id:
            raise FactStoreError(f"fact {old_id} isn't this household's")
        if (old.entity_id, old.attribute) != (new.entity_id, new.attribute):
            raise FactStoreError("a replacement is for the same entity and attribute")
        if old.status != "active" or old.valid_to is not None:
            raise FactStoreError(
                f"fact {old_id} is {old.status}"
                + (f" and ended {old.valid_to}" if old.valid_to else "")
                + "; only an open, active fact can be replaced"
            )
        if new.valid_from <= old.valid_from:
            raise FactStoreError(
                f"the new value must start after {old.valid_from}, when the old one started"
            )
        if new.valid_to is not None:
            raise FactStoreError("a replacement starts open; it ends when it is replaced")
        if recorded_at < old.recorded_at:
            raise FactStoreError("a replacement can't be recorded before the fact it replaces")
        _, columns = await _check_new(conn, new)
        await _check_proposal(
            conn, new.household_id, proposal_id, REPLACE_KINDS, _payload_of(new, old.id)
        )
        await _check_unused(conn, proposal_id)
        if attribute(new.attribute).several:  # a habit can change into another's situation
            await _check_no_overlap(conn, new, old.id)
        await _check_one_at_a_time(conn, new)
        values = _row_values(
            new, columns, proposal_id=proposal_id, recorded_at=recorded_at, replaces=old.id
        )
        await conn.execute(FACT.insert().values(values))
        await conn.execute(
            update(FACT)
            .where(FACT.c.id == old.id)
            .values(valid_to=new.valid_from, replaced_by=values["id"], status="replaced")
        )
        return await _get_fact(conn, values["id"])


async def retract_fact(
    conn: AsyncConnection,
    fact_id: uuid.UUID,
    *,
    reason: str,
    proposal_id: uuid.UUID,
    retracted_at: datetime,
) -> FactRow:
    """A mistake: the fact was never true. It stays, marked retracted with the reason.

    Only an `active` fact can be retracted; a fact already replaced keeps its place in the
    history (retract its replacement first). If the fact had replaced an earlier one, that one is
    opened again in the same transaction: it was true all along. A house rule is the exception: it
    is taken back because it no longer holds, so the amounts it had before go with it, the latest
    first.
    """
    if not reason.strip():
        raise FactStoreError("a retraction needs a reason")
    if retracted_at.tzinfo is None:
        raise FactStoreError("retracted_at must carry its time zone (UTC)")
    async with _atomic(conn):
        fact = await _get_fact(conn, fact_id)
        await _lock_household(conn, fact.household_id)
        fact = await _get_fact(conn, fact_id)  # read again under the lock
        if fact.status != "active":
            hint = "; retract its replacement first" if fact.status == "replaced" else ""
            raise FactStoreError(f"fact {fact_id} is {fact.status}{hint}")
        if retracted_at < fact.recorded_at:
            raise FactStoreError("a fact can't be retracted before it was recorded")
        await _check_proposal(
            conn, fact.household_id, proposal_id, RETRACT_KINDS, retract_payload(fact.id, reason)
        )
        await conn.execute(
            update(FACT)
            .where(FACT.c.id == fact.id)
            .values(status="retracted", retracted_at=retracted_at, retraction_reason=reason)
        )
        if fact.replaces is not None:
            reopened = await conn.execute(
                update(FACT)
                .where(FACT.c.id == fact.replaces, FACT.c.replaced_by == fact.id)
                .values(status="active", valid_to=None, replaced_by=None)
            )
            if reopened.rowcount != 1:
                raise FactStoreError(
                    f"fact {fact.replaces}, which {fact_id} replaced, doesn't name it back (V-04)"
                )
            if fact.attribute.startswith(RULE_PREFIX):
                await _end_rule(conn, fact.replaces, reason, retracted_at)
        return await _get_fact(conn, fact.id)


async def _end_rule(
    conn: AsyncConnection, fact_id: uuid.UUID, reason: str, retracted_at: datetime
) -> None:
    """Take back the amounts a house rule had before the one that was just retracted. Each was just
    opened again, as every chain is."""
    earlier: uuid.UUID | None = fact_id
    while earlier is not None:
        fact = await _get_fact(conn, earlier)
        await conn.execute(
            update(FACT)
            .where(FACT.c.id == fact.id)
            .values(status="retracted", retracted_at=retracted_at, retraction_reason=reason)
        )
        if fact.replaces is not None:
            await conn.execute(
                update(FACT)
                .where(FACT.c.id == fact.replaces, FACT.c.replaced_by == fact.id)
                .values(status="active", valid_to=None, replaced_by=None)
            )
        earlier = fact.replaces


async def validate_household(conn: AsyncConnection, household_id: uuid.UUID) -> list[Violation]:
    """Rules V-01 to V-08, V-16, V-18 and V-19 over everything stored for one household."""
    approved = await conn.execute(
        select(PROPOSAL.c.id).where(
            PROPOSAL.c.household_id == household_id, PROPOSAL.c.status == "approved"
        )
    )
    rows: list[ApprovedRow] = []
    for model, table in ((Decision, "decision"), (LifeEvent, "life_event")):
        t = model.__table__
        result = await conn.execute(
            select(t.c.id, t.c.proposal_id).where(t.c.household_id == household_id)
        )
        rows += [ApprovedRow(table, r.id, r.proposal_id) for r in result]
    return validate(
        await load_facts(conn, household_id),
        await load_entities(conn, household_id),
        set(approved.scalars()),
        rows,
    )
