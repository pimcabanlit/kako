"""The plans a household changed before accepting them, as the look for house rules reads them
(docs/data-model.md, "House rules", H-3).

Each is a decision whose chosen option names the one it changed. Kako's split and the household's
are worked out again on the snapshot of the turn that proposed the plan (`compare_read`), which can
always be taken again: facts are never overwritten. So the rules a change could stand for are the
same whenever they are asked for: when dreaming reads the change, when the rule is proposed, and
again when an adult says yes.

`rule_refused` is that second and third time: a proposal that writes a house rule has to name the
change it comes from, and the rule has to be one code lists for it. Reads only, and only the
household's rows.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final, cast

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.db.accept_store import accepted_options
from kako.db.compare_read import NotComparable, read_options
from kako.db.models import Decision, DecisionOption, Plan, Proposal, Recommendation
from kako.dreaming.corrections import Change
from kako.engine import EngineInputError, Override
from kako.engine.house_rules import HouseRule, Split
from kako.engine.path import Stopped, Walk, told
from kako.facts.model import EntityRow
from kako.facts.snapshot import Snapshot
from kako.planning.house_rules import KIND_OF, rules_held

DECISION = cast(Table, Decision.__table__)
OPTION = cast(Table, DecisionOption.__table__)
PLAN = cast(Table, Plan.__table__)
PROPOSAL = cast(Table, Proposal.__table__)
REC = cast(Table, Recommendation.__table__)
FROM_CHANGE: Final = "change:"  # the ref of what code worked out from a changed plan


def change_ref(decision_id: uuid.UUID) -> str:
    return f"{FROM_CHANGE}{decision_id}"


@dataclass(frozen=True)
class ChangedPlan:
    """One plan the household changed, and what it said."""

    decision_id: uuid.UUID
    decided_by: uuid.UUID | None
    decided_at: datetime
    starts: date  # the day their version starts
    seed: str  # the turn that proposed the plan
    plan_version: int
    option: str  # Kako's option they changed
    snapshot: Snapshot  # the household as that turn saw it
    entities: list[EntityRow]
    proposed: list[Override]  # Kako's amounts
    change: Change


class Unreadable(Exception):
    """The change can't be worked out again. The message says why."""


async def changed_plans(
    conn: AsyncConnection, household_id: uuid.UUID, known_at: datetime
) -> list[uuid.UUID]:
    """The decisions that changed one of Kako's options, approved by `known_at`, oldest first."""
    rows = await conn.execute(
        select(DECISION.c.id)
        .join(OPTION, OPTION.c.id == DECISION.c.chosen_option_id)
        .join(PROPOSAL, PROPOSAL.c.id == DECISION.c.proposal_id)
        .where(
            DECISION.c.household_id == household_id,
            OPTION.c.changed_from.is_not(None),
            PROPOSAL.c.status == "approved",
            PROPOSAL.c.decided_at <= known_at,
        )
        .order_by(PROPOSAL.c.decided_at, DECISION.c.id)
    )
    return list(rows.scalars())


def _month(
    snapshot: Snapshot, entities: Sequence[EntityRow], overrides: Sequence[Override]
) -> Split:
    return Walk(snapshot, told(snapshot, entities), overrides).month()


async def read_changed_plan(
    conn: AsyncConnection, household_id: uuid.UUID, decision_id: uuid.UUID
) -> ChangedPlan:
    """One changed plan, worked out again. Raises Unreadable when it isn't one of this household's,
    or its facts can't tell what a month has left."""
    row = (
        await conn.execute(
            select(
                DECISION.c.question,
                PROPOSAL.c.payload["plan_id"].astext.label("plan_id"),
                PROPOSAL.c.decided_by_person_id,
                PROPOSAL.c.decided_at,
            )
            .join(OPTION, OPTION.c.id == DECISION.c.chosen_option_id)
            .join(PROPOSAL, PROPOSAL.c.id == DECISION.c.proposal_id)
            .where(
                DECISION.c.id == decision_id,
                DECISION.c.household_id == household_id,
                OPTION.c.changed_from.is_not(None),
            )
        )
    ).one_or_none()
    if row is None or row.plan_id is None:
        raise Unreadable(f"decision {decision_id} isn't a plan this household changed")
    plan_id = uuid.UUID(row.plan_id)
    choice = (await accepted_options(conn, household_id))[plan_id]
    version, seed = (
        await conn.execute(
            select(PLAN.c.version, REC.c.meko_turn_seed)
            .join(REC, REC.c.plan_id == PLAN.c.id)
            .where(PLAN.c.id == plan_id)
            .limit(1)
        )
    ).one()
    try:
        found = await read_options(conn, household_id, plan_id)
        if found is None or choice.changed_from is None:
            raise Unreadable(f"decision {decision_id} isn't a plan this household changed")
        proposed = dict(found.options)[choice.changed_from]
        on = found.snapshot.on
        theirs = [
            Override(uuid.uuid4(), a.entity_id, "plan.allocation", a.centavos, on)
            for a in choice.amounts
        ]
        kako = _month(found.snapshot, found.entities, proposed)
        own = _month(found.snapshot, found.entities, theirs)
    except (NotComparable, EngineInputError) as exc:
        raise Unreadable(str(exc)) from None
    except Stopped as exc:
        raise Unreadable(f"what a month has left can't be told: {exc}") from None
    return ChangedPlan(
        decision_id=decision_id,
        decided_by=row.decided_by_person_id,
        decided_at=row.decided_at,
        starts=choice.on,
        seed=seed,
        plan_version=version,
        option=choice.changed_from,
        snapshot=found.snapshot,
        entities=found.entities,
        proposed=proposed,
        change=Change(
            row.question,
            choice.words,
            {e.id: e.name for e in found.entities},
            kako,
            own,
            tuple(rules_held(found.snapshot)),
        ),
    )


async def rule_refused(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    attribute: str,
    entity_id: uuid.UUID | None,
    amount: object,
    named: Sequence[tuple[str, str]],  # each piece of evidence: its kind and ref
) -> str | None:
    """Why this house rule can't be written, or None: it has to rest on one change the household
    made to a plan, and be a rule code lists for that change."""
    refs = [ref for kind, ref in named if kind == "worked_out"]
    decisions = [ref for kind, ref in named if kind == "decision"]
    if len(refs) != 1 or len(decisions) != 1 or refs[0] != f"{FROM_CHANGE}{decisions[0]}":
        return "a house rule comes from one change the household made to a plan, and names it"
    try:
        plan = await read_changed_plan(conn, household_id, uuid.UUID(decisions[0]))
        rule = HouseRule(KIND_OF[attribute], cast(int, amount), entity_id)
    except (ValueError, Unreadable) as exc:
        return str(exc)
    return None if rule in plan.change.rules else "the household's change doesn't ask for this rule"


__all__ = [
    "FROM_CHANGE",
    "ChangedPlan",
    "Unreadable",
    "change_ref",
    "changed_plans",
    "read_changed_plan",
    "rule_refused",
]
