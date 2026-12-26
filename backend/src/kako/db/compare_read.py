"""What "before and after" reads: a plan's turn and its options, to set each option beside today's
plan (`planning.compare`).

Reads only, and only the household's rows. Today's plan is the snapshot the turn's run read: the
facts true on its date as Kako knew them then (`calc_run.as_of_date`, `calc_run.known_at`). Facts
are never overwritten, so it is taken again exactly, and its hash must be the stored run's; each
option is that snapshot with its allocations (`recommendation.allocation`) as overrides, the
what-if the agents ran. `db/tried_read.py` sets the same options beside every plan tried.
`read_changed` sets an option beside the household's own version of it, as they type its amounts.
Nothing is written.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.db.accept_store import NoSuchPlan, own_version
from kako.db.calc_store import load_run
from kako.db.fact_store import load_entities, load_facts
from kako.db.models import Plan, Recommendation
from kako.engine import EngineInputError, Override
from kako.engine.inputs import Inputs
from kako.facts.model import EntityRow
from kako.facts.snapshot import Snapshot, take_snapshot
from kako.planning.changed import ChangeRefused, Thing, read_amount, things
from kako.planning.compare import Comparison, comparison
from kako.planning.house_rules import broken_by

PLAN = cast(Table, Plan.__table__)
REC = cast(Table, Recommendation.__table__)


class NotComparable(Exception):
    """The plan's turn can't be taken again exactly, so its options aren't compared."""


@dataclass(frozen=True)
class Options:
    """A plan's options as its turn saw them: the household then, and each option's amounts."""

    snapshot: Snapshot
    entities: list[EntityRow]
    options: list[tuple[str, list[Override]]]


async def read_options(
    conn: AsyncConnection, household_id: uuid.UUID, plan_id: uuid.UUID
) -> Options | None:
    """The plan's options with the facts they were worked out from, or None when the household has
    no such plan. Raises NotComparable when its snapshot can't be taken again as it was."""
    run_id = (
        await conn.execute(
            select(PLAN.c.calc_run_id).where(
                PLAN.c.id == plan_id, PLAN.c.household_id == household_id
            )
        )
    ).scalar_one_or_none()
    if run_id is None:
        return None
    run = await load_run(conn, run_id)
    facts = await load_facts(conn, household_id)
    entities = await load_entities(conn, household_id)
    snapshot = take_snapshot(household_id, facts, run.as_of, run.known_at)
    if snapshot.hash != run.snapshot_hash:
        raise NotComparable(
            "the facts this plan was worked out from can't be read back as they were"
        )
    recs = (
        await conn.execute(
            select(REC.c.option, REC.c.entity_id, REC.c.allocation)
            .where(REC.c.plan_id == plan_id)
            .order_by(REC.c.option, REC.c.id)
        )
    ).all()
    options: dict[str, list[Override]] = {}
    for label, entity_id, allocation in recs:
        found = options.setdefault(label, [])
        if entity_id is not None and allocation is not None:
            found.append(
                Override(uuid.uuid4(), entity_id, "plan.allocation", int(allocation), run.as_of)
            )
    return Options(snapshot, entities, list(options.items()))


async def read_compare(
    conn: AsyncConnection, household_id: uuid.UUID, plan_id: uuid.UUID
) -> Comparison | None:
    """The plan's options beside today's plan, or None when the household has no such plan.
    Raises NotComparable when they can't be compared."""
    found = await read_options(conn, household_id, plan_id)
    if found is None:
        return None
    try:
        return comparison(plan_id, found.snapshot, found.entities, found.options)
    except EngineInputError as exc:
        raise NotComparable(f"the engine can't run this plan's options: {exc}") from None


@dataclass(frozen=True)
class Changed:
    """An option as the household is changing it."""

    things: tuple[Thing, ...]  # what it can put money into, with the option's amounts and today's
    label: str | None  # what its version would be called; None while it can't be kept
    refused: str | None  # why it can't be kept as typed; None before anything is typed, too
    compared: Comparison | None  # the option and its version beside today's plan
    breaks: tuple[str, ...] = ()  # the house rules their version doesn't keep, in words


async def read_changed(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    plan_id: uuid.UUID,
    option: str,
    typed: Mapping[uuid.UUID, str],
) -> Changed:
    """What the option becomes with the amounts typed, before anybody accepts it. Raises NoSuchPlan
    for a plan or an option the household doesn't have, NotComparable as above."""
    found = await read_options(conn, household_id, plan_id)
    if found is None:
        raise NoSuchPlan("no such plan")
    offered = dict(found.options)
    if option not in offered:
        raise NoSuchPlan(f"the plan has no option {option!r}")
    options = {
        label: {o.entity_id: int(cast(int, o.value)) for o in values if o.entity_id is not None}
        for label, values in found.options
    }
    try:
        among = things(Inputs(found.snapshot, found.entities), options[option])
    except EngineInputError as exc:
        raise NotComparable(f"the engine can't run this plan's options: {exc}") from None
    if not typed:
        return Changed(among, None, None, None)
    try:
        amounts = {e: read_amount(text) for e, text in typed.items()}
        version = own_version(found.snapshot, found.entities, options, option, amounts)
    except ChangeRefused as exc:
        return Changed(among, None, str(exc), None)
    on = found.snapshot.on
    own = [Override(uuid.uuid4(), e, "plan.allocation", v, on) for e, v in version.amounts.items()]
    beside = [(option, offered[option]), (version.label, own)]
    compared = comparison(plan_id, found.snapshot, found.entities, beside)
    broke = broken_by(found.snapshot, found.entities, own)
    words = () if broke is None else tuple(words for _, words in broke.rules)
    return Changed(among, version.label, None, compared, words)
