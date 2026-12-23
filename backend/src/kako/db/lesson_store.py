"""Lessons in Postgres (docs/data-model.md, "Lessons"): proposing one, trying one, and what happened
to it since.

A lesson enters the household through a proposal like everything else Kako keeps: one a person
learned (their own words are its evidence), or one somebody else shared (the document as it was read
is its evidence). After that it never changes. Each thing that happens to it is a new event: it was
tested against what the bill really cost, a plan or a decision used it, it held, it failed, or it
was withdrawn. So how a lesson came to be trusted can be read back, and when one is withdrawn, every
plan and decision that used it can be named.

Nothing here talks to Meko: `lessons/share.py` carries documents to and from the shared datapack.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import date, datetime
from typing import Any, Final, Literal, cast

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.agents.present import day, money
from kako.db.fact_store import load_entities, snapshot
from kako.db.models import (
    Decision,
    Lesson,
    LessonEvent,
    MekoLink,
    Person,
    Plan,
    Proposal,
    Session,
)
from kako.db.proposal_store import Evidence, Proposed, lesson_row, propose
from kako.engine.ways import Terms, Way, ways
from kako.facts.proposals import MAX_TEXT, idempotency_key, promote_payload
from kako.lessons import document as documents
from kako.lessons import model
from kako.lessons.kept import Event, EventKind, Kept, Relied
from kako.planning.ways import terms_words

LESSON = cast(Table, Lesson.__table__)
EVENT = cast(Table, LessonEvent.__table__)
PROPOSAL = cast(Table, Proposal.__table__)
PERSON = cast(Table, Person.__table__)
PLAN = cast(Table, Plan.__table__)
DECISION = cast(Table, Decision.__table__)
SESSION = cast(Table, Session.__table__)
MEKO_LINK = cast(Table, MekoLink.__table__)

SHARE_LESSON: Final = (
    "Share this lesson with your family, word for word as below. It says where, what to ask for "
    "and the terms, and nothing about what you paid or owe. You can withdraw it later, which takes "
    "it back and tells everyone who keeps it, but what someone has read can't be unread."
)


class LessonError(Exception):
    """Something a lesson's rules refuse. The message says why."""


# --- Reading -------------------------------------------------------------------------------------


async def read_lessons(
    conn: AsyncConnection, household_id: uuid.UUID, known_at: datetime | None = None
) -> tuple[Kept, ...]:
    """The household's lessons, the last learned first; with `known_at`, as Kako knew them then."""
    then = [] if known_at is None else [PROPOSAL.c.decided_at <= known_at]
    rows = list(
        (
            await conn.execute(
                select(LESSON, PERSON.c.display_name.label("learned_by"))
                .join(PROPOSAL, PROPOSAL.c.id == LESSON.c.proposal_id)
                .join(PERSON, PERSON.c.id == PROPOSAL.c.decided_by_person_id)
                .where(LESSON.c.household_id == household_id, *then)
                .order_by(LESSON.c.learned_on.desc(), LESSON.c.place, LESSON.c.id)
            )
        ).mappings()
    )
    ids = [r["id"] for r in rows]
    events: dict[uuid.UUID, list[Event]] = {i: [] for i in ids}
    if not ids:
        return ()
    found = await conn.execute(
        select(EVENT, PERSON.c.display_name.label("person"))
        .outerjoin(PERSON, PERSON.c.id == EVENT.c.person_id)
        .where(
            EVENT.c.lesson_id.in_(ids),
            *([] if known_at is None else [EVENT.c.recorded_at <= known_at]),
        )
        .order_by(EVENT.c.recorded_at, EVENT.c.id)
    )
    for e in found.mappings():
        events[e["lesson_id"]].append(
            Event(
                id=e["id"],
                kind=e["kind"],
                on=e["on_date"],
                person=e["person"],
                words=e["words"],
                tell_others=e["tell_others"],
                plan_id=e["plan_id"],
                decision_id=e["decision_id"],
                cost_less=e["cost_less"],
                months_sooner=e["months_sooner"],
                passed=e["passed"],
                recorded_at=e["recorded_at"],
            )
        )
    linked = await conn.execute(
        select(MEKO_LINK.c.kako_id).where(
            MEKO_LINK.c.kako_table == "lesson", MEKO_LINK.c.kako_id.in_(ids)
        )
    )
    shared = set(linked.scalars())
    return tuple(
        Kept(
            id=r["id"],
            lesson=model.lesson_of(lesson_row(r)),
            own=r["origin"] == "own",
            shared_by=r["shared_by"] or r["learned_by"],
            shared=r["id"] in shared,
            events=tuple(events[r["id"]]),
        )
        for r in rows
    )


async def turned_down(
    conn: AsyncConnection, household_id: uuid.UUID, known_at: datetime | None = None
) -> frozenset[uuid.UUID]:
    """The lessons the household said no to, by what everyone who holds one calls it: it isn't asked
    again."""
    then = [] if known_at is None else [PROPOSAL.c.decided_at <= known_at]
    refs = await conn.execute(
        select(PROPOSAL.c.payload["ref"].astext).where(
            PROPOSAL.c.household_id == household_id,
            PROPOSAL.c.kind == "lesson",
            PROPOSAL.c.status == "rejected",
            *then,
        )
    )
    return frozenset(uuid.UUID(ref) for ref in refs.scalars())


async def read_lesson(conn: AsyncConnection, household_id: uuid.UUID, lesson_id: uuid.UUID) -> Kept:
    kept = next((k for k in await read_lessons(conn, household_id) if k.id == lesson_id), None)
    if kept is None:
        raise LessonError(f"the household keeps no lesson {lesson_id}")
    return kept


async def relied_on(conn: AsyncConnection, lesson_id: uuid.UUID) -> tuple[Relied, ...]:
    """Every plan and decision that used the lesson, the newest first. A withdrawn lesson still
    names them: that is what makes withdrawing it mean something."""
    found = [
        Relied("plan", r.id, f"plan {r.version}", r.household_date, r.status)
        for r in await conn.execute(
            select(PLAN.c.id, PLAN.c.version, PLAN.c.status, SESSION.c.household_date)
            .join(EVENT, EVENT.c.plan_id == PLAN.c.id)
            .join(SESSION, SESSION.c.id == PLAN.c.session_id)
            .where(EVENT.c.lesson_id == lesson_id)
        )
    ]
    found += [
        Relied("decision", r.id, r.question, r.valid_from, r.status)
        for r in await conn.execute(
            select(DECISION.c.id, DECISION.c.question, DECISION.c.valid_from, DECISION.c.status)
            .join(EVENT, EVENT.c.decision_id == DECISION.c.id)
            .where(EVENT.c.lesson_id == lesson_id)
        )
    ]
    return tuple(sorted(found, key=lambda r: (-r.on.toordinal(), r.kind, str(r.id))))


# --- Keeping one ---------------------------------------------------------------------------------


def _ref(household_id: uuid.UUID, lesson: model.Lesson) -> uuid.UUID:
    """The same lesson told twice is one lesson."""
    said = json.dumps([str(part) for part in lesson.content])
    return uuid.uuid5(household_id, f"lesson:{said}")


async def propose_lesson(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    lesson: model.Lesson,
    *,
    words: str,
    person_id: uuid.UUID,
    now: datetime,
) -> Proposed:
    """A lesson a person of the household learned, held for a yes. `words` are how they told it:
    every number of the lesson must be in them (V-09), and they stay in the household."""
    lesson = replace(lesson, ref=_ref(household_id, lesson))
    return await propose(
        conn,
        household_id=household_id,
        kind="lesson",
        payload=model.lesson_payload(lesson),
        explanation=f"Keep what was learned about {lesson.about}: {terms_words(lesson.terms)}.",
        idempotency_key=idempotency_key(f"lesson:{household_id}", "lesson", str(lesson.ref)),
        evidence=[Evidence("turn", f"told:{lesson.ref}", words, person_id)],
        today=lesson.learned_on,
        created_at=now,
    )


async def propose_received(
    conn: AsyncConnection, household_id: uuid.UUID, found: documents.Found, *, now: datetime
) -> Proposed:
    """A lesson somebody else shared, held for a yes. Its evidence is the document itself, as it
    was read."""
    if not found.in_force:
        raise LessonError(f"this lesson can't be kept: {documents.standing(found)}")
    lesson = found.lesson
    return await propose(
        conn,
        household_id=household_id,
        kind="lesson",
        payload=model.lesson_payload(lesson, shared_by=found.shared_by),
        explanation=(
            f"Keep the lesson {found.shared_by} shared about {lesson.about}: "
            f"{terms_words(lesson.terms)}. So far: {documents.standing(found)}."
        ),
        idempotency_key=idempotency_key(f"lesson:{household_id}", "lesson", str(lesson.ref)),
        evidence=[
            Evidence(
                "lesson",
                str(lesson.ref),
                documents.write(documents.LessonDoc(lesson, found.shared_by)),
            )
        ],
        today=lesson.learned_on,
        created_at=now,
    )


# --- What happens to it --------------------------------------------------------------------------


async def _add(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    lesson_id: uuid.UUID,
    kind: EventKind,
    *,
    on: date,
    now: datetime,
    **values: Any,
) -> uuid.UUID:
    if now.tzinfo is None:
        raise LessonError("recorded_at must carry its time zone (UTC)")
    # Locked, so two events can't both slip in around a withdrawal.
    row = (
        await conn.execute(
            select(LESSON.c.household_id).where(LESSON.c.id == lesson_id).with_for_update()
        )
    ).first()
    if row is None or row.household_id != household_id:
        raise LessonError(f"the household keeps no lesson {lesson_id}")
    gone = select(EVENT.c.on_date).where(
        EVENT.c.lesson_id == lesson_id, EVENT.c.kind == "withdrawn"
    )
    withdrawn = (await conn.execute(gone)).scalar_one_or_none()
    if withdrawn is not None:
        raise LessonError(f"the lesson was withdrawn on {day(withdrawn)}, which ends it")
    event_id = uuid.uuid4()
    await conn.execute(
        EVENT.insert().values(
            {
                "id": event_id,
                "lesson_id": lesson_id,
                "kind": kind,
                "on_date": on,
                "tell_others": False,
                "recorded_at": now,
            }
            | values
        )
    )
    return event_id


async def try_lesson(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    lesson_id: uuid.UUID,
    *,
    bill: int,
    paid: Terms,
    on: date,
    known_at: datetime | None,
    now: datetime,
) -> tuple[model.Tried, Way, Way]:
    """L-2: the lesson's terms set beside the way the household paid a real bill, both walked by the
    engine from what was true and known then. What was tried, and the two ways, theirs first."""
    kept = await read_lesson(conn, household_id, lesson_id)
    entities = await load_entities(conn, household_id)
    snap = await snapshot(conn, household_id, on, known_at)
    offers = [("Paid", paid), ("The lesson", kept.lesson.terms)]
    was, would = ways(snap, entities, bill, offers)
    result = model.tried(would, was)
    await _add(
        conn,
        household_id,
        lesson_id,
        "tested",
        on=on,
        now=now,
        words=f"A bill of {money(bill)}, paid {terms_words(paid)}",
        cost_less=result.cost_less,
        months_sooner=result.months_sooner,
        passed=result.passed,
    )
    return result, was, would


async def mark_used(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    lesson_id: uuid.UUID,
    *,
    kind: Literal["plan", "decision"],
    row_id: uuid.UUID,
    on: date,
    now: datetime,
) -> bool:
    """A plan or a decision of the household's rests on the lesson. False: already said."""
    column = EVENT.c.plan_id if kind == "plan" else EVENT.c.decision_id
    already = await conn.execute(
        select(EVENT.c.id).where(EVENT.c.lesson_id == lesson_id, column == row_id)
    )
    if already.first() is not None:
        return False
    table = PLAN if kind == "plan" else DECISION
    owner = await conn.execute(select(table.c.household_id).where(table.c.id == row_id))
    if owner.scalar_one_or_none() != household_id:
        raise LessonError(f"the household has no {kind} {row_id}")
    await _add(conn, household_id, lesson_id, "used", on=on, now=now, **{f"{kind}_id": row_id})
    return True


async def _speaker(conn: AsyncConnection, household_id: uuid.UUID, person_id: uuid.UUID) -> None:
    role = await conn.execute(
        select(PERSON.c.role).where(PERSON.c.id == person_id, PERSON.c.household_id == household_id)
    )
    if role.scalar_one_or_none() != "adult":
        raise LessonError("only an adult of the household says how a lesson went")


def _said(words: str) -> str:
    if not words.strip() or len(words) > MAX_TEXT:
        raise LessonError(f"say what happened, in 1 to {MAX_TEXT} characters")
    return words.strip()


async def record_result(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    lesson_id: uuid.UUID,
    outcome: documents.Outcome,
    *,
    words: str,
    person_id: uuid.UUID,
    tell_others: bool,
    on: date,
    now: datetime,
) -> uuid.UUID:
    """How it went at the desk, in the person's own words, which stay here: others are told only
    that it held or failed, where and when, and only if the person says so."""
    await _speaker(conn, household_id, person_id)
    return await _add(
        conn,
        household_id,
        lesson_id,
        outcome,
        on=on,
        now=now,
        words=_said(words),
        person_id=person_id,
        tell_others=tell_others,
    )


async def withdraw(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    lesson_id: uuid.UUID,
    *,
    words: str,
    person_id: uuid.UUID,
    on: date,
    now: datetime,
) -> tuple[Relied, ...]:
    """L-5: the lesson no longer counts. One's own is taken back for everybody; somebody else's
    stops counting in this household only. Returns every plan and decision that used it."""
    await _speaker(conn, household_id, person_id)
    kept = await read_lesson(conn, household_id, lesson_id)
    await _add(
        conn,
        household_id,
        lesson_id,
        "withdrawn",
        on=on,
        now=now,
        words=_said(words),
        person_id=person_id,
        tell_others=kept.own,
    )
    return await relied_on(conn, lesson_id)


async def withdrawn_by_owner(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    lesson_id: uuid.UUID,
    *,
    on: date,
    now: datetime,
) -> tuple[Relied, ...]:
    """The person who shared it took it back: found in the shared datapack, so no one here says
    it."""
    await _add(conn, household_id, lesson_id, "withdrawn", on=on, now=now)
    return await relied_on(conn, lesson_id)


# --- Offering it to others -----------------------------------------------------------------------


async def offer_to_share(
    conn: AsyncConnection, household_id: uuid.UUID, lesson_id: uuid.UUID, *, now: datetime
) -> Proposed:
    """A proposal to share the household's own lesson, once ever: its evidence is the document,
    word for word as it would be shared, so what is approved is what leaves."""
    kept = await read_lesson(conn, household_id, lesson_id)
    text = documents.write(kept.as_document())
    if documents.read(text) != kept.as_document():
        raise LessonError("the lesson can't be written as a document that reads back the same")
    return await propose(
        conn,
        household_id=household_id,
        kind="promote",
        payload=promote_payload("lesson", lesson_id),
        explanation=SHARE_LESSON,
        idempotency_key=idempotency_key(
            f"promote:{household_id}", "promote", f"lesson/{lesson_id}"
        ),
        evidence=[Evidence("lesson", str(kept.lesson.ref), text)],
        today=now.date(),
        created_at=now,
    )


__all__ = [
    "LessonError",
    "mark_used",
    "offer_to_share",
    "propose_lesson",
    "propose_received",
    "read_lesson",
    "read_lessons",
    "record_result",
    "relied_on",
    "try_lesson",
    "turned_down",
    "withdraw",
    "withdrawn_by_owner",
]
