"""Habits against Postgres: the household's choices as the two AI steps read them, and what they
find as `preference_pattern` proposals (docs/architecture.md, "How dreaming works", step 4).

- **When it looks** (`choices_to_read`): only with enough choices for a habit to hold (`habits.py`),
  and only when they aren't the ones an earlier run already read, so a session with no new choice
  asks no model.
- **What it proposes** (`propose_habits`): each habit that held, as one `preference.habit` fact. Its
  evidence is every choice the checker saw it in, in the household's words. A habit resting on
  mostly the same choices as one proposed before is the same habit in other words: it is never
  proposed again, even after a no.
- **What it doubts** (`habits_to_read_again`, `doubt_habits`): an approved habit is read again once
  the household has made two choices since it was proposed. When enough of them went the other way
  (`habits.doubts`), it is proposed for retracting, with those choices quoted. It is asked once: a
  no keeps the habit.

Nothing here asks a model (`seek.py` does) and nothing becomes a fact: a person approves each one.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any, Final, cast

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.agents.shown import BILL_SESSION
from kako.agents.turn import short
from kako.db.fact_store import snapshot
from kako.db.models import (
    Decision,
    DecisionOption,
    DreamRun,
    Fact,
    Person,
    Proposal,
    ProposalEvidence,
    Session,
)
from kako.db.proposal_store import MAX_EVIDENCE, MAX_QUOTE, Evidence, ProposalError, propose
from kako.dreaming.habits import (
    MIN_AGAINST,
    PastChoice,
    Side,
    Weighed,
    doubts,
    mostly_the_same,
    worth_a_look,
)
from kako.dreaming.seek import MAX_CHOICES, Sought
from kako.facts.attributes import HABIT, slot_of
from kako.facts.proposals import PayloadError, fact_payload, idempotency_key, retract_payload

DECISION = cast(Table, Decision.__table__)
OPTION = cast(Table, DecisionOption.__table__)
PROPOSAL = cast(Table, Proposal.__table__)
EVIDENCE = cast(Table, ProposalEvidence.__table__)
SESSION = cast(Table, Session.__table__)
PERSON = cast(Table, Person.__table__)
FACT = cast(Table, Fact.__table__)
DREAM_RUN = cast(Table, DreamRun.__table__)
NAMED: Final = 3  # sessions an explanation names; it is short whatever the history
SAME: Final = "it rests on mostly the same choices as one proposed before"
OTHERWISE: Final = "the household's later choices went the other way"


@dataclass(frozen=True)
class Decided:
    """A choice as the AI steps read it, and the rows it comes from."""

    choice: PastChoice
    decision_id: uuid.UUID
    decided_by: uuid.UUID | None
    session_title: str
    decided_at: datetime | None = None


@dataclass(frozen=True)
class HabitOutcome:
    """One habit the finder handed in, and what came of it."""

    habit: str
    # proposed, already (proposed or held before), refused (it didn't hold) or doubted (an approved
    # one, proposed for retracting)
    status: str
    reason: str
    decisions: tuple[uuid.UUID, ...] = ()  # the choices it was seen in
    proposal_id: uuid.UUID | None = None


@dataclass(frozen=True)
class HabitLook:
    """What one run's look for habits came to; no look at all is None on the report."""

    read: tuple[uuid.UUID, ...]  # the decisions read, oldest first
    outcomes: tuple[HabitOutcome, ...] = ()
    model_calls: int = 0
    error: str | None = None  # a step failed: the next run looks at the same choices again


async def household_decisions(
    conn: AsyncConnection, household_id: uuid.UUID, known_at: datetime
) -> list[Decided]:
    """Every choice the household approved by `known_at`, oldest first, the latest ones read."""
    rows = list(
        await conn.execute(
            select(
                DECISION.c.id,
                DECISION.c.session_id,
                DECISION.c.question,
                DECISION.c.reasoning,
                DECISION.c.chosen_option_id,
                SESSION.c.title,
                SESSION.c.household_date,
                SESSION.c.meko_conversation_id,
                PROPOSAL.c.decided_by_person_id,
                PROPOSAL.c.decided_at,
                PERSON.c.display_name,
            )
            .join(SESSION, SESSION.c.id == DECISION.c.session_id)
            .join(PROPOSAL, PROPOSAL.c.id == DECISION.c.proposal_id)
            .outerjoin(PERSON, PERSON.c.id == PROPOSAL.c.decided_by_person_id)
            .where(
                DECISION.c.household_id == household_id,
                PROPOSAL.c.status == "approved",
                PROPOSAL.c.decided_at <= known_at,
            )
            .order_by(SESSION.c.household_date, PROPOSAL.c.decided_at, DECISION.c.id)
        )
    )[-MAX_CHOICES:]
    options: dict[uuid.UUID, list[tuple[str, uuid.UUID]]] = {}
    for o in await conn.execute(
        select(OPTION.c.id, OPTION.c.decision_id, OPTION.c.label)
        .where(OPTION.c.decision_id.in_([r.id for r in rows]))
        .order_by(OPTION.c.label)
    ):
        options.setdefault(o.decision_id, []).append((o.label, o.id))
    return [
        Decided(
            PastChoice(
                f"c{n}",
                str(r.session_id),
                r.household_date,
                r.display_name or "someone",
                r.question,
                tuple(label for label, _ in options.get(r.id, ())),
                next((x for x, i in options.get(r.id, ()) if i == r.chosen_option_id), ""),
                r.reasoning,
                r.meko_conversation_id.startswith(BILL_SESSION),
            ),
            r.id,
            r.decided_by_person_id,
            r.title,
            r.decided_at,
        )
        for n, r in enumerate(rows, start=1)
    ]


async def choices_to_read(
    conn: AsyncConnection, household_id: uuid.UUID, known_at: datetime
) -> list[Decided]:
    """The choices to look for habits in, or none: too few for a habit to hold, or the very ones an
    earlier run read."""
    past = await household_decisions(conn, household_id, known_at)
    if not worth_a_look([d.choice for d in past]):
        return []
    ids = [str(d.decision_id) for d in past]
    runs = await conn.execute(
        select(DREAM_RUN.c.counts["habits"]["read"])
        .join(SESSION, SESSION.c.id == DREAM_RUN.c.session_id)
        .where(SESSION.c.household_id == household_id, DREAM_RUN.c.status == "done")
    )
    return [] if any(read == ids for (read,) in runs) else past


def _named(seen: Sequence[Decided]) -> str:
    """The latest sessions these choices were made in, in words."""
    every = list(dict.fromkeys(d.session_title for d in seen))
    titles = [short(t, 60) for t in every[-NAMED:]]
    if len(every) > NAMED:
        titles = ["earlier sessions", *titles]
    return titles[0] if len(titles) == 1 else ", ".join(titles[:-1]) + f" and {titles[-1]}"


def _why(seen: Sequence[Decided]) -> str:
    """Why, in plain words (no number is worked out)."""
    return (
        f"Dreaming noticed it in the household's choices in {_named(seen)}, and none goes "
        "against it."
    )


async def _proposed_before(
    conn: AsyncConnection, household_id: uuid.UUID
) -> list[tuple[str, set[str]]]:
    """Each habit ever proposed, whatever came of it: its slot and the decisions behind it."""
    rows = await conn.execute(
        select(PROPOSAL.c.id, PROPOSAL.c.payload["value"].astext.label("habit"), EVIDENCE.c.ref)
        .join(EVIDENCE, EVIDENCE.c.proposal_id == PROPOSAL.c.id)
        .where(
            PROPOSAL.c.household_id == household_id,
            PROPOSAL.c.kind == "preference_pattern",
            PROPOSAL.c.payload["attribute"].astext == HABIT,
            EVIDENCE.c.kind == "decision",
        )
    )
    found: dict[uuid.UUID, tuple[str, set[str]]] = {}
    for r in rows:
        found.setdefault(r.id, (slot_of(HABIT, r.habit), set()))[1].add(r.ref)
    return list(found.values())


async def _propose_one(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    weighed: Weighed,
    by_ref: dict[str, Decided],
    *,
    on: date,
    now: datetime,
    dream_run_id: uuid.UUID | None,
) -> HabitOutcome:
    habit = weighed.habit.statement
    seen = [by_ref[ref] for ref in by_ref if ref in weighed.on_side("for")]
    decisions = tuple(d.decision_id for d in seen)
    if weighed.refused is not None:
        return HabitOutcome(habit, "refused", weighed.refused, decisions)
    ids = {str(i) for i in decisions}
    slot = slot_of(HABIT, habit)
    for other, behind in await _proposed_before(conn, household_id):
        if other == slot or mostly_the_same(ids, behind):
            return HabitOutcome(habit, "already", SAME, decisions)
    if (await snapshot(conn, household_id, on, now)).get(None, slot) is not None:
        return HabitOutcome(habit, "already", "the household holds it", decisions)
    source = "habit:" + hashlib.sha256(",".join(sorted(ids)).encode()).hexdigest()[:24]
    done = await propose(
        conn,
        household_id=household_id,
        kind="preference_pattern",
        payload=fact_payload(
            entity_id=None, attribute_key=HABIT, value=habit, valid_from=on, replaces=None
        ),
        explanation=_why(seen),
        idempotency_key=idempotency_key(source, "preference_pattern", f"household/{HABIT}"),
        evidence=[
            Evidence("decision", str(d.decision_id), d.choice.words[:MAX_QUOTE], d.decided_by)
            for d in seen[-MAX_EVIDENCE:]
        ],
        today=on,
        created_at=now,
        dream_run_id=dream_run_id,
    )
    return HabitOutcome(habit, "proposed", "", decisions, done.proposal_id)


async def propose_habits(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    past: Sequence[Decided],
    sought: Sought,
    *,
    on: date,
    now: datetime,
    dream_run_id: uuid.UUID | None = None,
) -> HabitLook:
    """A pending proposal, from `on`, for each habit that held and wasn't proposed before."""
    by_ref = {d.choice.ref: d for d in past}
    outcomes = []
    for w in sought.weighed:
        try:
            async with conn.begin_nested():
                outcome = await _propose_one(
                    conn, household_id, w, by_ref, on=on, now=now, dream_run_id=dream_run_id
                )
        except (ProposalError, PayloadError) as exc:  # one habit refused, never the whole run
            outcome = HabitOutcome(w.habit.statement, "refused", str(exc))
        outcomes.append(outcome)
    return HabitLook(
        tuple(d.decision_id for d in past), tuple(outcomes), sought.model_calls, sought.error
    )


@dataclass(frozen=True)
class Held:
    """An approved habit, and the choices made since it was proposed."""

    fact_id: uuid.UUID
    habit: str
    since: tuple[Decided, ...]


async def habits_to_read_again(
    conn: AsyncConnection, household_id: uuid.UUID, past: Sequence[Decided]
) -> list[Held]:
    """The approved habits with enough choices made since to doubt one; one is doubted once."""
    rows = list(
        await conn.execute(
            select(FACT.c.id, FACT.c.value_text, PROPOSAL.c.created_at)
            .join(PROPOSAL, PROPOSAL.c.id == FACT.c.proposal_id)
            .where(
                FACT.c.household_id == household_id,
                FACT.c.attribute == HABIT,
                FACT.c.status == "active",
            )
            .order_by(PROPOSAL.c.created_at, FACT.c.value_text)
        )
    )
    keys = {r.id: _doubt_key(r.id) for r in rows}
    asked = set(
        (
            await conn.execute(
                select(PROPOSAL.c.idempotency_key).where(
                    PROPOSAL.c.idempotency_key.in_(list(keys.values()))
                )
            )
        ).scalars()
    )
    held = [
        Held(
            r.id,
            r.value_text,
            tuple(d for d in past if d.decided_at is not None and d.decided_at > r.created_at),
        )
        for r in rows
        if keys[r.id] not in asked
    ]
    return [h for h in held if len(h.since) >= MIN_AGAINST]


def _doubt_key(fact_id: uuid.UUID) -> str:
    return idempotency_key("habit-doubted", "retract_fact", f"fact/{fact_id}")


async def doubt_habits(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    held: Sequence[Held],
    sides: Sequence[Mapping[str, Side]],
    *,
    on: date,
    now: datetime,
    dream_run_id: uuid.UUID | None = None,
) -> tuple[HabitOutcome, ...]:
    """A pending retraction for each approved habit the later choices went against, quoting them."""
    outcomes = []
    for h, side in zip(held, sides, strict=True):
        by_ref = {d.choice.ref: d for d in h.since}
        seen = [by_ref[r] for r in doubts({r: s for r, s in side.items() if r in by_ref})]
        if not seen:
            continue
        try:
            async with conn.begin_nested():
                done = await propose(
                    conn,
                    household_id=household_id,
                    kind="retract_fact",
                    payload=retract_payload(h.fact_id, OTHERWISE),
                    explanation=(
                        f"The household's choices in {_named(seen)} went the other way. "
                        "Does this habit still hold?"
                    ),
                    idempotency_key=_doubt_key(h.fact_id),
                    evidence=[
                        Evidence(
                            "decision", str(d.decision_id), d.choice.words[:MAX_QUOTE], d.decided_by
                        )
                        for d in seen[-MAX_EVIDENCE:]
                    ],
                    today=on,
                    created_at=now,
                    dream_run_id=dream_run_id,
                )
        except (ProposalError, PayloadError) as exc:
            outcomes.append(HabitOutcome(h.habit, "refused", str(exc)))
            continue
        outcomes.append(
            HabitOutcome(
                h.habit, "doubted", OTHERWISE, tuple(d.decision_id for d in seen), done.proposal_id
            )
        )
    return tuple(outcomes)


def with_doubts(
    look: HabitLook, outcomes: Sequence[HabitOutcome], model_calls: int, error: str | None
) -> HabitLook:
    """A look with what reading the approved habits again came to."""
    return replace(
        look,
        outcomes=(*look.outcomes, *outcomes),
        model_calls=look.model_calls + model_calls,
        error=look.error or error,
    )


def look_json(look: HabitLook) -> dict[str, Any]:
    """A look as its run keeps it. `read` is left out when a step failed, so the next run looks at
    the same choices again."""
    kept: dict[str, Any] = {
        "model_calls": look.model_calls,
        "found": [
            {
                "habit": short(o.habit, 400),
                "status": o.status,
                "reason": short(o.reason, 200),
                "decisions": [str(i) for i in o.decisions],
                "proposal_id": str(o.proposal_id) if o.proposal_id else None,
            }
            for o in look.outcomes
        ],
    }
    if look.error is None:
        kept["read"] = [str(i) for i in look.read]
    else:
        kept["error"] = short(look.error, 200)
    return kept
