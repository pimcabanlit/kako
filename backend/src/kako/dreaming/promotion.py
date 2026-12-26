"""Dreaming's step 5 against Postgres: what has held becomes a `promote` proposal
(docs/architecture.md, "How dreaming works").

An approved habit has held across the sessions of the choices behind it, so it is proposed for
collective memory once approved, and so is a house rule: it is how the household wants every plan
to be. An active decision is proposed for a decision record in shared
knowledge once two sessions have ended after it without revising it. Each is proposed once, ever: a
no is final. Approving one needs a second confirmation (`db/proposal_store.py`), and Meko upkeep
then shares it.

It runs at the end of each dreaming run and after each approval (the approvals API, `kako proposals
approve`), so a habit approved between sessions is offered for sharing at once. It writes only
pending proposals.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Final, cast

from sqlalchemy import Table, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.agents.shown import BILL_SESSION
from kako.db.models import Decision, Fact, Proposal, Session
from kako.db.proposal_store import MAX_QUOTE, RULE, Evidence, propose
from kako.facts.proposals import idempotency_key, promote_payload

DECISION = cast(Table, Decision.__table__)
PROPOSAL = cast(Table, Proposal.__table__)
SESSION = cast(Table, Session.__table__)
FACT = cast(Table, Fact.__table__)
HELD_FOR: Final = 2  # sessions ended after a decision, without revising it, before it is shared
SHARE_PREFERENCE: Final = (
    "Share this preference with every agent in Meko's collective memory, so each one starts from "
    "it. Promotion can't be undone: a promoted memory can't be changed or deleted, and a later "
    "change is shared as a new one."
)
SHARE_RULE: Final = (
    "Share this house rule with every agent in Meko's collective memory, so each one starts from "
    "it. Promotion can't be undone: a promoted memory can't be changed or deleted, and a later "
    "change is shared as a new one."
)
SHARE_DECISION: Final = (
    "Share this decision as a record in the household's shared knowledge (the question, the option "
    "chosen, the options turned down with their reasons, and what it rests on), so every agent "
    "finds it. Sharing can't be undone from Kako."
)


async def _key_taken(conn: AsyncConnection, key: str) -> bool:
    found = await conn.execute(select(PROPOSAL.c.id).where(PROPOSAL.c.idempotency_key == key))
    return found.first() is not None


async def propose_promotions(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    *,
    now: datetime,
    dream_run_id: uuid.UUID | None = None,
) -> list[uuid.UUID]:
    """Step 5: a pending `promote` proposal for each habit, rule and decision ready to share, once
    ever. Returns the new proposals."""
    made: list[uuid.UUID] = []
    preferences = await conn.execute(
        select(FACT.c.id, FACT.c.attribute, PROPOSAL.c.explanation, FACT.c.recorded_at)
        .join(PROPOSAL, PROPOSAL.c.id == FACT.c.proposal_id)
        .where(
            FACT.c.household_id == household_id,
            FACT.c.status == "active",
            FACT.c.valid_to.is_(None),
            or_(
                and_(
                    FACT.c.attribute.startswith("preference."),
                    PROPOSAL.c.kind == "preference_pattern",
                ),
                FACT.c.attribute.startswith(RULE),
            ),
            FACT.c.recorded_at <= now,
            PROPOSAL.c.status == "approved",
        )
        .order_by(FACT.c.recorded_at, FACT.c.id)
    )
    for fact_id, attribute, why, _ in list(preferences):
        share = SHARE_RULE if attribute.startswith(RULE) else SHARE_PREFERENCE
        made += await _offer(
            conn, household_id, "fact", fact_id, share,
            Evidence("fact", str(fact_id), why[:MAX_QUOTE]), now, dream_run_id,
        )  # fmt: skip
    later = (
        select(func.count())
        .select_from(SESSION)
        .where(
            SESSION.c.household_id == household_id,
            SESSION.c.ended_at > PROPOSAL.c.decided_at,
            SESSION.c.ended_at <= now,
            SESSION.c.id != DECISION.c.session_id,
            # A bill chosen on its screen keeps a session row, with no conversation in it.
            SESSION.c.meko_conversation_id.not_like(f"{BILL_SESSION}%"),
        )
        .scalar_subquery()
    )
    decisions = await conn.execute(
        select(DECISION.c.id, DECISION.c.reasoning, PROPOSAL.c.decided_by_person_id)
        .join(PROPOSAL, and_(PROPOSAL.c.id == DECISION.c.proposal_id))
        .where(
            DECISION.c.household_id == household_id,
            DECISION.c.status == "active",
            PROPOSAL.c.status == "approved",
            PROPOSAL.c.decided_at <= now,
            later >= HELD_FOR,
        )
        .order_by(PROPOSAL.c.decided_at, DECISION.c.id)
    )
    for decision_id, reasoning, person in list(decisions):
        made += await _offer(
            conn, household_id, "decision", decision_id, SHARE_DECISION,
            Evidence("decision", str(decision_id), reasoning[:MAX_QUOTE], person), now,
            dream_run_id,
        )  # fmt: skip
    return made


async def _offer(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    target: str,
    row_id: uuid.UUID,
    explanation: str,
    evidence: Evidence,
    now: datetime,
    dream_run_id: uuid.UUID | None,
) -> list[uuid.UUID]:
    key = idempotency_key(f"promote:{household_id}", "promote", f"{target}/{row_id}")
    if await _key_taken(conn, key):
        return []
    proposed = await propose(
        conn,
        household_id=household_id,
        kind="promote",
        payload=promote_payload(target, row_id),
        explanation=explanation,
        idempotency_key=key,
        evidence=[evidence],
        today=now.date(),
        created_at=now,
        dream_run_id=dream_run_id,
    )
    return [proposed.proposal_id]
