"""House rules against Postgres: what a household's changes to its plans say about every plan
(docs/data-model.md, "House rules"; docs/architecture.md, "How dreaming works").

- **What it reads** (`changes_to_read`): each plan the household changed before accepting it, once.
  A change no earlier run finished reading waits for this one, the oldest first, at most
  `MAX_CHANGES` a run.
- **What it proposes** (`propose_rule`): the rule the model picked from the ones code listed, as one
  `rule.*` fact with its price. Its evidence is everything the household said about the change and
  where the amount comes from. The proposal store works the change out again and refuses any other
  rule. A rule that waits for a yes and is about the same thing expires: the newer words are asked
  about instead.
- **What it doubts** (`doubt_rules`): a rule the household keeps and then breaks itself, by
  changing a plan and not saying that it was only for that time. It is asked once whether the rule
  still holds; a no keeps it. No model is asked.

Nothing here asks a model (`read_change.py` does) and nothing becomes a fact: a person approves.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Final, cast

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.agents.turn import short
from kako.db.changes_read import (
    ChangedPlan,
    Unreadable,
    change_ref,
    changed_plans,
    read_changed_plan,
)
from kako.db.fact_store import load_entities, load_facts
from kako.db.models import DreamRun, Fact, Proposal, Session
from kako.db.proposal_store import WORKED_OUT, Evidence, ProposalError, expire, propose
from kako.dreaming.corrections import THIS_TIME, Heard
from kako.engine.house_rules import ATTRIBUTES, HouseRule, broken
from kako.engine.inputs import Inputs
from kako.engine.path import waiting_goal
from kako.engine.tried import NothingToTry, price_rule
from kako.facts.model import FactRow
from kako.facts.proposals import PayloadError, fact_payload, idempotency_key, retract_payload
from kako.planning.house_rules import KIND_OF, Priced, priced, rule_words

DREAM_RUN = cast(Table, DreamRun.__table__)
FACT = cast(Table, Fact.__table__)
PROPOSAL = cast(Table, Proposal.__table__)
SESSION = cast(Table, Session.__table__)
MAX_CHANGES: Final = 5  # changes read in one run: each is one model call
BROKE_IT: Final = "the household changed a plan in a way that breaks it"


@dataclass(frozen=True)
class ChangeOutcome:
    """One changed plan, and what came of reading it."""

    decision_id: uuid.UUID
    # proposed, already (the household keeps it, or was just asked), this_time, cant_tell, refused,
    # unreadable, or doubted (a rule of theirs the change breaks, proposed for retracting)
    status: str
    rule: str = ""  # in words
    reason: str = ""
    proposal_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ChangesLook:
    """What one run's reading of the household's changes came to."""

    read: tuple[uuid.UUID, ...]  # the changes it finished with
    outcomes: tuple[ChangeOutcome, ...] = ()
    model_calls: int = 0
    error: str | None = None  # a step failed: the next run reads the rest


async def changes_to_read(
    conn: AsyncConnection, household_id: uuid.UUID, known_at: datetime
) -> list[uuid.UUID]:
    """The changed plans no earlier run finished with, oldest first."""
    every = await changed_plans(conn, household_id, known_at)
    if not every:
        return []
    runs = await conn.execute(
        select(DREAM_RUN.c.counts["changes"]["read"])
        .join(SESSION, SESSION.c.id == DREAM_RUN.c.session_id)
        .where(SESSION.c.household_id == household_id, DREAM_RUN.c.status == "done")
    )
    done = {i for (read,) in runs if isinstance(read, list) for i in read}
    return [d for d in every if str(d) not in done][:MAX_CHANGES]


async def price_of(plan: ChangedPlan, rule: HouseRule) -> Priced | str:
    """What keeping the rule changes in the plan Kako proposed, or why that can't be told. Most of
    a second of arithmetic, on a thread of its own."""
    goal = waiting_goal(Inputs(plan.snapshot, plan.entities))
    try:
        price = await asyncio.to_thread(
            price_rule, plan.snapshot, plan.entities, rule, plan.proposed
        )
    except NothingToTry:
        return "Kako can't work out what keeping it costs."
    return priced(price, plan.snapshot.on, goal.name if goal is not None else None)


async def _waiting(
    conn: AsyncConnection, household_id: uuid.UUID, rule: HouseRule
) -> list[tuple[uuid.UUID, int]]:
    """The rules of this kind about the same thing that wait for a yes, with their amounts."""
    rows = await conn.execute(
        select(PROPOSAL.c.id, PROPOSAL.c.payload).where(
            PROPOSAL.c.household_id == household_id,
            PROPOSAL.c.status == "pending",
            PROPOSAL.c.payload["attribute"].astext == ATTRIBUTES[rule.kind],
        )
    )
    about = str(rule.entity_id) if rule.entity_id is not None else None
    return [(i, int(p["value"])) for i, p in rows if p.get("entity_id") == about]


async def _doubts(
    conn: AsyncConnection, household_id: uuid.UUID, fact_id: uuid.UUID, status: str = "pending"
) -> list[uuid.UUID]:
    """The questions whether this rule still holds: the open ones, or those that ended so."""
    rows = await conn.execute(
        select(PROPOSAL.c.id).where(
            PROPOSAL.c.household_id == household_id,
            PROPOSAL.c.status == status,
            PROPOSAL.c.kind == "retract_fact",
            PROPOSAL.c.payload["fact_id"].astext == str(fact_id),
        )
    )
    return list(rows.scalars())


async def _in_force(
    conn: AsyncConnection, household_id: uuid.UUID, rule: HouseRule
) -> FactRow | None:
    """The rule of this kind about the same thing the household keeps, even one that starts later:
    the one a new amount replaces."""
    kept = [
        f
        for f in await load_facts(conn, household_id)
        if (f.entity_id, f.attribute) == (rule.entity_id, ATTRIBUTES[rule.kind])
        and f.status == "active"
        and f.valid_to is None
    ]
    return kept[0] if kept else None


async def propose_rule(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    plan: ChangedPlan,
    heard: Heard,
    price: Priced | str,
    *,
    on: date,
    now: datetime,
    dream_run_id: uuid.UUID | None = None,
) -> ChangeOutcome:
    """A pending proposal for the rule the household's words ask for, from `on`."""
    rule = heard.rule
    if rule is None:
        return ChangeOutcome(plan.decision_id, heard.answer, reason=heard.quote)
    words, attribute = plan.change.in_words(rule), ATTRIBUTES[rule.kind]
    held = await _in_force(conn, household_id, rule)
    if held is not None:  # a new amount starts after the one it replaces did
        on = max(on, held.valid_from + timedelta(days=1))
    if held is not None and held.value_money == rule.amount:
        return ChangeOutcome(plan.decision_id, "already", words, "the household keeps it")
    waiting = await _waiting(conn, household_id, rule)
    if any(amount == rule.amount for _, amount in waiting):
        return ChangeOutcome(plan.decision_id, "already", words, "it waits for a yes")
    kind = "new_fact" if held is None else "replace_fact"
    try:
        async with conn.begin_nested():
            # An older question about the same rule is what this one asks better.
            stale = [i for i, _ in waiting]
            if held is not None:
                stale += await _doubts(conn, household_id, held.id)
            if stale:
                await expire(conn, stale, at=now)
            done = await propose(
                conn,
                household_id=household_id,
                kind=kind,
                payload=fact_payload(
                    entity_id=rule.entity_id,
                    attribute_key=attribute,
                    value=rule.amount,
                    valid_from=on,
                    replaces=held.id if held is not None else None,
                ),
                explanation=(
                    f"You changed plan v{plan.plan_version} and said “{short(heard.quote, 280)}”. "
                    f"{price if isinstance(price, str) else price.words}"
                ),
                idempotency_key=idempotency_key(change_ref(plan.decision_id), kind, "rule"),
                evidence=[
                    Evidence("decision", str(plan.decision_id), plan.change.words, plan.decided_by),
                    Evidence(
                        WORKED_OUT, change_ref(plan.decision_id), plan.change.amount_from(rule)
                    ),
                ],
                today=on,
                created_at=now,
                dream_run_id=dream_run_id,
            )
    except (ProposalError, PayloadError) as exc:
        return ChangeOutcome(plan.decision_id, "refused", words, str(exc))
    return ChangeOutcome(plan.decision_id, "proposed", words, heard.quote, done.proposal_id)


async def doubt_rules(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    plan: ChangedPlan,
    heard: Heard,
    *,
    on: date,
    now: datetime,
    dream_run_id: uuid.UUID | None = None,
) -> list[ChangeOutcome]:
    """A pending retraction for each rule kept since before this change that the change breaks,
    asked once. A change that was only for that time doubts nothing, and one that asks for another
    amount, or an earlier one still waiting, already asks about the rule it would replace."""
    if heard.answer == THIS_TIME:
        return []
    rows = await conn.execute(
        select(FACT.c.id, FACT.c.attribute, FACT.c.entity_id, FACT.c.value_money).where(
            FACT.c.household_id == household_id,
            FACT.c.attribute.in_(list(KIND_OF)),
            FACT.c.status == "active",
            FACT.c.valid_to.is_(None),
            FACT.c.recorded_at < plan.decided_at,
        )
    )
    held = {HouseRule(KIND_OF[r.attribute], r.value_money, r.entity_id): r.id for r in rows}
    names = {e.id: e.name for e in await load_entities(conn, household_id)}
    outcomes = []
    for rule in broken(held, plan.change.changed):
        new = heard.rule
        if new is not None and (new.kind, new.entity_id) == (rule.kind, rule.entity_id):
            continue
        if await _waiting(conn, household_id, rule):
            continue  # another amount for it waits for a yes: that question comes first
        if await _doubts(conn, household_id, held[rule], "rejected"):
            continue  # asked, and they said it holds
        words = rule_words(rule, names, debts=plan.change.changed.debts)
        target = f"fact/{held[rule]}"
        if await _doubts(conn, household_id, held[rule], "expired"):
            # A new amount closed the question, and this rule still holds: they said no to it.
            target += f"/{plan.decision_id}"
        try:
            async with conn.begin_nested():
                done = await propose(
                    conn,
                    household_id=household_id,
                    kind="retract_fact",
                    payload=retract_payload(held[rule], BROKE_IT),
                    explanation=(
                        f"You changed plan v{plan.plan_version} in a way that breaks this rule. "
                        "Does it still hold?"
                    ),
                    idempotency_key=idempotency_key("rule-doubted", "retract_fact", target),
                    evidence=[
                        Evidence(
                            "decision", str(plan.decision_id), plan.change.words, plan.decided_by
                        )
                    ],
                    today=on,
                    created_at=now,
                    dream_run_id=dream_run_id,
                )
        except (ProposalError, PayloadError) as exc:
            outcomes.append(ChangeOutcome(plan.decision_id, "refused", words, str(exc)))
            continue
        if done.created:
            outcomes.append(
                ChangeOutcome(plan.decision_id, "doubted", words, BROKE_IT, done.proposal_id)
            )
    return outcomes


async def changed_plan(
    conn: AsyncConnection, household_id: uuid.UUID, decision_id: uuid.UUID
) -> ChangedPlan | ChangeOutcome:
    """The change to read, or why it can't be: nothing will change that, so it is done with."""
    try:
        return await read_changed_plan(conn, household_id, decision_id)
    except Unreadable as exc:
        return ChangeOutcome(decision_id, "unreadable", reason=str(exc))


def changes_json(look: ChangesLook) -> dict[str, Any]:
    """A look as its run keeps it: what it finished with is never read again."""
    kept: dict[str, Any] = {
        "read": [str(i) for i in look.read],
        "model_calls": look.model_calls,
        "found": [
            {
                "decision": str(o.decision_id),
                "status": o.status,
                "rule": short(o.rule, 400),
                "reason": short(o.reason, 200),
                "proposal_id": str(o.proposal_id) if o.proposal_id else None,
            }
            for o in look.outcomes
        ],
    }
    if look.error is not None:
        kept["error"] = short(look.error, 200)
    return kept


__all__ = [
    "MAX_CHANGES",
    "ChangeOutcome",
    "ChangesLook",
    "changed_plan",
    "changes_json",
    "changes_to_read",
    "doubt_rules",
    "price_of",
    "propose_rule",
]
