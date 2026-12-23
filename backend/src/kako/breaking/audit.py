"""What Kako promised, checked after it was killed: each promise against the rows Postgres holds and
what the workers wrote down before they died (`work.Notes`).

It reads everything again from the database. Nothing here repairs, and nothing is left out because
it was unlucky timing: a promise either held for every row or it is broken.
"""

from __future__ import annotations

import json
import uuid
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from sqlalchemy import Table, func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.breaking.work import KEY
from kako.db.calc_store import CALC_RUN, load_run
from kako.db.fact_store import load_entities, load_facts, validate_household
from kako.db.models import LifeEvent, LlmCall, Proposal, SessionTurn
from kako.engine import compute
from kako.facts.model import FactRow
from kako.facts.proposals import FACT_KINDS, canonical_payload, fact_payload
from kako.facts.snapshot import take_snapshot

PROPOSAL = cast(Table, Proposal.__table__)
LIFE_EVENT = cast(Table, LifeEvent.__table__)
LLM_CALL = cast(Table, LlmCall.__table__)
SESSION_TURN = cast(Table, SessionTurn.__table__)
SHOWN = 5  # how many broken rows a report names


@dataclass(frozen=True)
class Check:
    """One promise, how much it was tried on, and every row that broke it."""

    id: str
    promise: str
    tried: int
    broken: tuple[str, ...] = ()

    @property
    def held(self) -> bool:
        """Kept, and tried: a check that had nothing to look at has shown nothing."""
        return self.tried > 0 and not self.broken


@dataclass
class Told:
    """Everything the workers wrote down, dead or alive."""

    proposed: dict[str, list[str]] = field(default_factory=dict)  # by change: its proposals
    approved: dict[str, tuple[str, list[str]]] = field(default_factory=dict)  # proposal: who, wrote
    rejected: set[str] = field(default_factory=set)
    runs: list[str] = field(default_factory=list)
    yeses: int = 0  # approvals answered yes, the repeated ones too
    unanswered: int = 0  # approvals asked for whose answer nobody lived to hear
    refused: int = 0
    cut: Counter[str] = field(default_factory=Counter)
    deadlocks: int = 0
    forged: list[str] = field(default_factory=list)
    forgeries: Counter[str] = field(default_factory=Counter)  # refused, by what was tried
    unproven: int = 0  # tries that met a lock, a cut connection or no row to change


def read_notes(folder: Path) -> Told:
    told = Told()
    for path in sorted(folder.glob("*.jsonl")):
        asked: str | None = None
        for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
            if not line.endswith("\n"):  # killed inside the write: it told nobody anything
                continue
            note = json.loads(line)
            did = note["did"]
            if did == "about to approve":
                asked = note["change"]
                told.unanswered += 1
                continue
            if asked is not None:  # it lived to hear this one's answer
                told.unanswered -= 1
                asked = None
            if did == "proposed":
                told.proposed[note["change"]] = note["ids"]
            elif did == "approved":
                told.yeses += 1
                for proposal_id, wrote in note["wrote"].items():
                    if not note["again"]:
                        told.approved[proposal_id] = (note["by"], wrote)
                    else:
                        told.approved.setdefault(proposal_id, ("", wrote))
            elif did == "rejected":
                told.rejected.update(note["ids"])
            elif did == "worked out":
                told.runs.append(note["run"])
            elif did == "refused":
                told.refused += 1
            elif did == "cut":
                told.cut[note["why"]] += 1
            elif did == "deadlock":
                told.deadlocks += 1
            elif did == "forgery unproven":
                told.unproven += 1
            elif did == "forged":
                told.forged.append(note["what"])
            elif did == "forgery refused":
                told.forgeries[note["what"]] += 1
    return told


# --- The promises --------------------------------------------------------------------------------


def _names(fact: FactRow) -> dict[str, Any]:
    """What an approved proposal has to name for this fact to be here."""
    return canonical_payload(
        fact_payload(
            entity_id=fact.entity_id,
            attribute_key=fact.attribute,
            value=fact.value,
            valid_from=fact.valid_from,
            # A replacement starts open; its end is written when it is replaced in turn.
            valid_to=None if fact.replaces is not None or fact.replaced_by else fact.valid_to,
            replaces=fact.replaces,
            life_event_id=fact.life_event_id,
        )
    )


async def paid_once(
    conn: AsyncConnection, session_id: uuid.UUID, calls: Mapping[str, int]
) -> Check:
    """Every question of the session has one answer, and each of the model calls it needs (`calls`,
    by the turn's seed) was finished, and paid for, once."""
    asked = await conn.execute(
        select(LLM_CALL.c.meko_turn_seed, func.count())
        .where(LLM_CALL.c.session_id == session_id, LLM_CALL.c.outcome == "ok")
        .group_by(LLM_CALL.c.meko_turn_seed)
    )
    paid = {seed: n for seed, n in asked}
    kept = await conn.execute(
        select(SESSION_TURN.c.meko_turn_seed, func.count())
        .where(SESSION_TURN.c.session_id == session_id)
        .group_by(SESSION_TURN.c.meko_turn_seed)
    )
    answers = {seed: n for seed, n in kept}
    broken = [
        f"{seed} needs {n} model calls and {paid.get(seed, 0)} were paid for"
        for seed, n in calls.items()
        if paid.get(seed, 0) != n
    ]
    broken += [
        f"{seed} has {answers.get(seed, 0)} answers" for seed in calls if answers.get(seed) != 1
    ]
    return Check(
        "paid_once",
        "Each answer was given once, and no finished model call was paid for twice",
        sum(calls.values()),
        tuple(broken),
    )


def nothing_lost(
    told: Told, proposals: Mapping[str, Any], wrote: Mapping[str, Sequence[str]]
) -> Check:
    """Every yes a worker heard is in the database: approved, by whom it was, with what it wrote. A
    no it heard is still a no."""
    broken = [
        f"proposal {i} was turned down and isn't any more"
        for i in sorted(told.rejected)
        if i not in proposals or proposals[i]["status"] != "rejected"
    ]
    for proposal_id, (by, rows) in told.approved.items():
        kept = proposals.get(proposal_id)
        if kept is None or kept["status"] != "approved":
            state = "gone" if kept is None else kept["status"]
            broken.append(f"proposal {proposal_id} was approved and is {state}")
        elif by and str(kept["decided_by_person_id"]) != by:
            broken.append(f"proposal {proposal_id} names somebody else as who approved it")
        elif sorted(rows) != sorted(wrote.get(proposal_id, ())):
            broken.append(f"proposal {proposal_id} no longer points to what it wrote")
    for change, ids in told.proposed.items():
        gone = [i for i in ids if i not in proposals]
        if gone:
            broken.append(f"change {change} was proposed and {len(gone)} of it is gone")
    return Check("nothing_lost", "Nothing approved was lost", len(told.approved), tuple(broken))


def nothing_unapproved(facts: Sequence[FactRow], proposals: Mapping[str, Any]) -> Check:
    """Every fact after the seed is exactly what an approved proposal says, and no proposal wrote
    twice or not at all."""
    broken = []
    by_proposal: dict[str, list[FactRow]] = defaultdict(list)
    after_seed = [f for f in facts if f.source_kind != "seed"]
    for fact in after_seed:
        kept = proposals.get(str(fact.proposal_id))
        by_proposal[str(fact.proposal_id)].append(fact)
        if kept is None or kept["status"] != "approved" or kept["decided_by_person_id"] is None:
            broken.append(f"fact {fact.id} is there and nobody approved it")
        elif kept["kind"] not in FACT_KINDS or canonical_payload(kept["payload"]) != _names(fact):
            broken.append(f"fact {fact.id} isn't what its proposal says")
    status = {str(f.id): f.status for f in facts}
    for proposal_id, kept in proposals.items():
        if kept["kind"] in FACT_KINDS:
            wrote = len(by_proposal[proposal_id])
            if wrote != (1 if kept["status"] == "approved" else 0):
                broken.append(f"proposal {proposal_id} is {kept['status']} and wrote {wrote} facts")
        elif (
            kept["kind"] == "retract_fact"
            and kept["status"] == "approved"
            and status.get(kept["payload"]["fact_id"]) != "retracted"
        ):
            broken.append(f"proposal {proposal_id} took back a fact that still counts")
    return Check(
        "nothing_unapproved",
        "Nothing is there that nobody approved, and nothing was written twice",
        len(after_seed),
        tuple(broken),
    )


def nothing_half_done(proposals: Mapping[str, Any], wrote: Mapping[str, Sequence[str]]) -> Check:
    """A change with several parts is there whole or not at all: its proposals were all decided the
    same way, and its life event is there when they were approved and only then. That each approved
    number wrote its one fact is `nothing_unapproved`'s to say."""
    changes: dict[str, set[str]] = defaultdict(set)
    parts: Counter[str] = Counter()
    for kept in proposals.values():
        source, _, rest = kept["idempotency_key"].partition(":")
        if source == KEY:
            changes[rest.split(":")[0]].add(kept["status"])
            parts[rest.split(":")[0]] += 1
    broken = [
        f"change {change} is part {' and part '.join(sorted(states))}"
        for change, states in changes.items()
        if len(states) > 1
    ]
    for proposal_id, kept in proposals.items():
        if kept["kind"] == "life_event" and (kept["status"] == "approved") != bool(
            wrote.get(proposal_id)
        ):
            there = "there" if wrote.get(proposal_id) else "missing"
            broken.append(f"life event of proposal {proposal_id}: {kept['status']} and {there}")
    whole = sum(1 for n in parts.values() if n > 1)
    return Check("nothing_half_done", "No change was half made", whole, tuple(broken))


def history_unchanged(seen: Mapping[str, str], now: Mapping[str, str], told: Told) -> Check:
    """Every fact seen while the workers ran still says what it said, and no forgery got through."""
    broken = [
        f"fact {i} is gone" if i not in now else f"fact {i} says something else than it did"
        for i, says in seen.items()
        if now.get(i) != says
    ]
    broken += [f"forged: {what}" for what in told.forged]
    forgeries = sum(told.forgeries.values()) + len(told.forged)
    return Check(
        "history_unchanged",
        "History was never rewritten",
        # Both halves have to have looked at something.
        len(seen) + forgeries if seen and forgeries else 0,
        tuple(broken),
    )


async def rules_hold(conn: AsyncConnection, household_id: uuid.UUID, facts: int) -> Check:
    found = await validate_household(conn, household_id)
    return Check(
        "rules_hold",
        "Every rule of the fact history holds",
        facts,
        tuple(str(v) for v in found),
    )


async def answers_again(
    conn: AsyncConnection, household_id: uuid.UUID, facts: Sequence[FactRow], told: Told
) -> Check:
    """Every set of figures the database holds, one whose worker died before it could say so
    included, comes out the same, to the centavo, when it is worked out again from what Kako knew at
    that moment. A what-if's facts are checked, not its figures: its own changes aren't facts."""
    entities = await load_entities(conn, household_id)
    kept = await conn.execute(
        select(CALC_RUN.c.id, CALC_RUN.c.scenario_id.is_not(None))
        .where(CALC_RUN.c.household_id == household_id)
        .order_by(CALC_RUN.c.created_at, CALC_RUN.c.id)
    )
    here = {str(run_id): what_if for run_id, what_if in kept}
    broken = [f"figures {i} were kept and are gone" for i in told.runs if i not in here]
    for run_id, what_if in here.items():
        old = await load_run(conn, uuid.UUID(run_id))
        again = compute(take_snapshot(household_id, facts, old.as_of, old.known_at), entities)
        if again.snapshot_hash != old.snapshot_hash:
            broken.append(f"figures {run_id} were worked out from other facts than Kako says")
        elif not what_if and [(f.key, f.entity_id, f.value, f.flag) for f in again.figures] != [
            (f.key, f.entity_id, f.value, f.flag) for f in old.figures
        ]:
            broken.append(f"figures {run_id} come out differently")
    return Check(
        "answers_again", "Every old figure can be worked out again", len(here), tuple(broken)
    )


async def fact_content(conn: AsyncConnection, household_id: uuid.UUID) -> dict[str, str]:
    """What each fact says that can never change, by its id."""
    return {
        str(f.id): "|".join(
            str(x)
            for x in (
                f.entity_id, f.attribute, f.value, f.valid_from, f.replaces, f.recorded_at,
                f.source_kind, f.source_ref, f.proposal_id, f.life_event_id,
            )
        )
        for f in await load_facts(conn, household_id)
    }  # fmt: skip


async def audit(
    conn: AsyncConnection, household_id: uuid.UUID, told: Told, seen: Mapping[str, str]
) -> tuple[Check, ...]:
    facts = await load_facts(conn, household_id)
    proposals = {
        str(r["id"]): r
        for r in (
            await conn.execute(select(PROPOSAL).where(PROPOSAL.c.household_id == household_id))
        ).mappings()
    }
    wrote: dict[str, list[str]] = defaultdict(list)
    for fact in facts:
        if fact.proposal_id is not None:
            wrote[str(fact.proposal_id)].append(str(fact.id))
    for event_id, proposal_id in await conn.execute(
        select(LIFE_EVENT.c.id, LIFE_EVENT.c.proposal_id)
    ):
        wrote[str(proposal_id)].append(str(event_id))
    for proposal_id, kept in proposals.items():
        if kept["kind"] == "retract_fact" and kept["status"] == "approved":
            wrote[proposal_id].append(kept["payload"]["fact_id"])
    return (
        nothing_lost(told, proposals, wrote),
        nothing_unapproved(facts, proposals),
        nothing_half_done(proposals, wrote),
        history_unchanged(seen, await fact_content(conn, household_id), told),
        await rules_hold(conn, household_id, len(facts)),
        await answers_again(conn, household_id, facts, told),
    )
