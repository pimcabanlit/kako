"""What the household was asked about its real months, and where each question stands
(docs/data-model.md, "Real months against the plan", R-4)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Final, Literal, cast

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.db.models import Fact, Proposal, ProposalEvidence
from kako.db.proposal_store import WORKED_OUT
from kako.engine.months import months_named

FACT = cast(Table, Fact.__table__)
PROPOSAL = cast(Table, Proposal.__table__)
EVIDENCE = cast(Table, ProposalEvidence.__table__)

Standing = Literal["pending", "approved", "rejected", "expired", "taken_back"]
NO: Final = frozenset({"rejected", "taken_back"})


@dataclass(frozen=True)
class Asked:
    """One time the household was asked to use the average of a line's real months."""

    proposal_id: uuid.UUID
    entity_id: uuid.UUID
    attribute: str
    standing: Standing  # taken_back: approved, and the number retracted since
    replaces: uuid.UUID  # the amount it would take the place of
    months: frozenset[uuid.UUID]  # the real months it rests on
    last: date  # the last of them


async def asked_about_months(conn: AsyncConnection, household_id: uuid.UUID) -> list[Asked]:
    """Every such question, the oldest first."""
    worked_out = (
        select(EVIDENCE.c.proposal_id)
        .join(PROPOSAL, PROPOSAL.c.id == EVIDENCE.c.proposal_id)
        .where(PROPOSAL.c.household_id == household_id, EVIDENCE.c.kind == WORKED_OUT)
    )
    rows = await conn.execute(
        select(
            PROPOSAL.c.id, PROPOSAL.c.status, PROPOSAL.c.payload,
            EVIDENCE.c.kind, EVIDENCE.c.ref, FACT.c.status.label("fact_status"),
        )
        .join(EVIDENCE, EVIDENCE.c.proposal_id == PROPOSAL.c.id)
        .outerjoin(FACT, FACT.c.proposal_id == PROPOSAL.c.id)
        .where(PROPOSAL.c.id.in_(worked_out))
        .order_by(PROPOSAL.c.created_at, PROPOSAL.c.id)
    )  # fmt: skip
    found: dict[uuid.UUID, Asked] = {}
    months: dict[uuid.UUID, set[uuid.UUID]] = {}
    for row in rows:
        rests_on = months.setdefault(row.id, set())
        if row.kind != WORKED_OUT:
            rests_on.add(uuid.UUID(row.ref))
        elif named := months_named(row.ref):
            found[row.id] = Asked(
                row.id,
                uuid.UUID(row.payload["entity_id"]),
                row.payload["attribute"],
                "taken_back" if row.fact_status == "retracted" else row.status,
                uuid.UUID(row.payload["replaces"]),
                frozenset(),
                named[1],
            )
    return [
        Asked(a.proposal_id, a.entity_id, a.attribute, a.standing, a.replaces,
              frozenset(months[a.proposal_id]), a.last)
        for a in found.values()
    ]  # fmt: skip


__all__ = ["NO", "Asked", "Standing", "asked_about_months"]
