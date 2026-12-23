"""The lessons API: what someone learned about paying a bill at a place (docs/data-model.md,
"Lessons").

- `GET /api/v1/lessons`: the lessons the household keeps, with everything that happened to each and
  what rests on it, and whether a family datapack is set to share them through.
- `POST /api/v1/lessons`: an adult keeps what they learned, in their own words (every number must be
  in them, V-09). The words stay in the household.
- `POST /api/v1/lessons/{id}/test`: the lesson beside the way a real bill was paid, both worked out
  from what Kako knew the evening before. If it would have been better, it is offered for sharing:
  the offer waits on the Noticed screen with the document word for word, for two yeses.
- `POST /api/v1/lessons/find` and `/keep`: what others shared about a bill at a place, and keeping
  one. Nothing is kept until an adult says so, and only the document they read.
- `POST /api/v1/lessons/{id}/went` and `/withdraw`: how it went at the desk, and that it no longer
  holds; a withdrawal names every plan and decision that used it.
- `POST /api/v1/lessons/check`: bring the family datapack in line with the household's lessons, and
  learn which of the others' were withdrawn.

Kako has no sign-in yet, so the person is named in the request. Learning and keeping one take an
adult of the household; `test`, `find` and `check` write nothing a person decides, so they name
nobody. The app answers only on loopback, and these routes take JSON only.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal, cast
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import BaseModel, StringConstraints
from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.agents.present import money
from kako.agents.shown import WhenOut
from kako.api.bill import Place, TermsIn, Typed, _In, _Out
from kako.api.proposals import _json_only, _share_lessons
from kako.api.sessions import Services, _household, _services
from kako.db import lesson_store as store
from kako.db.fact_store import load_entities
from kako.db.meko_log import DbCallLog
from kako.db.models import Household, Person, Proposal
from kako.db.moment import write_moment
from kako.db.proposal_store import ProposalError, approve
from kako.engine import EngineInputError
from kako.engine.ways import Terms, TermsError, Way
from kako.facts.proposals import (
    MAX_ASK_FOR,
    MAX_TEXT,
    PayloadError,
    parse_promote,
)
from kako.health import safe_error
from kako.lessons.document import Found, LessonDoc, standing, write
from kako.lessons.kept import Kept, Relied
from kako.lessons.model import Lesson
from kako.lessons.share import FIND_CALLS, MAX_CALLS, LessonsOff, find_lessons, sync_lessons
from kako.meko.adapter import Meko
from kako.meko.client import MekoError
from kako.planning.goal_date import when_of
from kako.planning.lessons import event_words, headline, state, tried_words, went
from kako.planning.ways import read_bill, read_terms, terms_words

HOUSEHOLD = cast(Table, Household.__table__)
PERSON = cast(Table, Person.__table__)
PROPOSAL = cast(Table, Proposal.__table__)
LESSONS_OFF = "No family datapack is set, so nothing is shared and nothing is found."

router = APIRouter(prefix="/api/v1/lessons", tags=["lessons"])

Kind = Literal["hospital", "school", "utility", "rent", "other"]
Words = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_TEXT)]


# --- What goes out -------------------------------------------------------------------------------


class EventOut(_Out):
    kind: str  # tested, used, held, failed, withdrawn
    on: date
    words: str


class ReliedOut(_Out):
    kind: str  # plan, decision
    id: uuid.UUID
    words: str
    on: date
    status: str


class LessonOut(BaseModel):
    id: uuid.UUID
    ref: uuid.UUID
    title: str  # "A hospital bill at San Roque Hospital: ask for a promissory note"
    place: str
    kind: str
    ask_for: str
    terms: str  # in words
    learned_on: date
    own: bool
    shared_by: str
    state: str  # "yours, shared", "from Jun", "withdrawn on Mar 1, 2027"
    went: str  # "held 1 of 2 times, last tried on Jan 12, 2027"
    withdrawn_on: date | None
    tested: bool | None  # better than the way a real bill was paid; null: not tried
    offer: str | None  # the offer to share it: pending, approved, rejected; null: none yet
    shared: bool
    events: list[EventOut]
    relied: list[ReliedOut]


class LessonsOut(BaseModel):
    sharing: bool  # a family datapack is set
    lessons: list[LessonOut]


class FoundOut(BaseModel):
    ref: uuid.UUID
    title: str
    ask_for: str
    terms: str
    shared_by: str
    standing: str  # "held 1 of 1 time, last tried on Jan 12, 2027"
    kept: bool  # already here
    version: str  # the document this was read from; keeping it names it


class TriedWayOut(BaseModel):
    terms: str
    cost: str
    when: WhenOut


class TriedOut(BaseModel):
    words: str  # "₱36,000.01 less, and the goal 1 month sooner"
    passed: bool
    paid: TriedWayOut
    lesson: TriedWayOut
    offered: bool  # an offer to share it waits on the Noticed screen


class WithdrawnOut(BaseModel):
    relied: list[ReliedOut]


class EndedOut(BaseModel):
    title: str
    shared_by: str
    relied: list[ReliedOut]


class CheckedOut(BaseModel):
    ended: list[EndedOut]  # withdrawn by the person who shared it, found now
    waiting: int  # left for the next check
    problems: list[str]


# --- What comes in -------------------------------------------------------------------------------


class AboutIn(_In):
    place: Place
    kind: Kind = "hospital"
    household_id: uuid.UUID | None = None


class ByIn(_In):
    person_id: uuid.UUID
    household_id: uuid.UUID | None = None


class KeepIn(AboutIn):
    ref: uuid.UUID
    version: Annotated[str, StringConstraints(max_length=64)]  # as `find` gave it: what they read
    person_id: uuid.UUID


class LearnIn(AboutIn):
    ask_for: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_ASK_FOR)
    ]
    terms: TermsIn
    words: Words
    person_id: uuid.UUID


class TestIn(_In):
    bill: Typed
    paid: TermsIn
    on: date  # the day it was paid
    household_id: uuid.UUID | None = None


class WentIn(ByIn):
    outcome: Literal["held", "failed"]
    words: Words
    tell_others: bool = False


class WithdrawIn(ByIn):
    words: Words


# --- Shared steps --------------------------------------------------------------------------------


@asynccontextmanager
async def _refusing() -> AsyncIterator[None]:
    """What the rules refuse, as an answer a person can read."""
    try:
        yield
    except TermsError as exc:
        raise HTTPException(422, str(exc)) from None
    except (store.LessonError, ProposalError, PayloadError, EngineInputError) as exc:
        raise HTTPException(409, str(exc)) from None


async def _head(conn: AsyncConnection, household_id: uuid.UUID) -> tuple[date, ZoneInfo]:
    row = (
        await conn.execute(
            select(HOUSEHOLD.c.as_of_date, HOUSEHOLD.c.timezone).where(
                HOUSEHOLD.c.id == household_id
            )
        )
    ).one()
    return row.as_of_date, ZoneInfo(row.timezone)


async def _family[T](services: Services, calls: int, work: Callable[[Meko], Awaitable[T]]) -> T:
    """Something asked of the family datapack."""
    if services.open_shared is None:
        raise HTTPException(503, LESSONS_OFF)
    try:
        async with services.open_shared(DbCallLog(services.engine), calls) as meko:
            if meko is None:
                raise HTTPException(503, LESSONS_OFF)
            return await work(meko)
    except LessonsOff as exc:
        raise HTTPException(503, str(exc)) from None
    except MekoError as exc:
        raise HTTPException(502, f"Meko didn't answer: {safe_error(exc)}") from None


def _terms(body: TermsIn, bill: int | None = None) -> Terms:
    return read_terms(body.down, body.months, body.monthly, body.kept, bill=bill)


def _relied(rows: tuple[Relied, ...]) -> list[ReliedOut]:
    return [ReliedOut.model_validate(r) for r in rows]


async def _offers(conn: AsyncConnection, household_id: uuid.UUID) -> dict[uuid.UUID, str]:
    """Where the offer to share each lesson stands."""
    rows = await conn.execute(
        select(PROPOSAL.c.payload, PROPOSAL.c.status).where(
            PROPOSAL.c.household_id == household_id, PROPOSAL.c.kind == "promote"
        )
    )
    named = [(parse_promote(payload), status) for payload, status in rows]
    return {row_id: status for (target, row_id), status in named if target == "lesson"}


def _out(kept: Kept, relied: tuple[Relied, ...], offer: str | None) -> LessonOut:
    lesson = kept.lesson
    return LessonOut(
        id=kept.id,
        ref=lesson.ref,
        title=headline(lesson),
        place=lesson.place,
        kind=lesson.bill,
        ask_for=lesson.ask_for,
        terms=terms_words(lesson.terms),
        learned_on=lesson.learned_on,
        own=kept.own,
        shared_by=kept.shared_by,
        state=state(kept),
        went=went(kept),
        withdrawn_on=kept.withdrawn_on,
        tested=kept.test.passed if kept.test is not None else None,
        offer=offer,
        shared=kept.shared,
        events=[EventOut(kind=e.kind, on=e.on, words=event_words(e)) for e in kept.events],
        relied=_relied(relied),
    )


async def _read(conn: AsyncConnection, household_id: uuid.UUID) -> list[LessonOut]:
    offers = await _offers(conn, household_id)
    return [
        _out(k, await store.relied_on(conn, k.id), offers.get(k.id))
        for k in await store.read_lessons(conn, household_id)
    ]


async def _one(conn: AsyncConnection, household_id: uuid.UUID, lesson_id: uuid.UUID) -> LessonOut:
    found = next((k for k in await _read(conn, household_id) if k.id == lesson_id), None)
    if found is None:
        raise HTTPException(404, "no such lesson in this household")
    return found


async def _adult(conn: AsyncConnection, household_id: uuid.UUID, person_id: uuid.UUID) -> None:
    row = await conn.execute(
        select(PERSON.c.role).where(PERSON.c.id == person_id, PERSON.c.household_id == household_id)
    )
    if row.scalar_one_or_none() != "adult":
        raise HTTPException(409, "only an adult of the household can do this")


# --- Routes --------------------------------------------------------------------------------------


@router.get("", response_model=LessonsOut)
async def lessons(request: Request, household_id: uuid.UUID | None = None) -> LessonsOut:
    """The household's lessons, the last learned first."""
    services = _services(request)
    household, _ = await _household(services.engine, household_id)
    async with services.engine.connect() as conn:
        return LessonsOut(
            sharing=services.open_shared is not None, lessons=await _read(conn, household)
        )


@router.post("", response_model=LessonOut)
async def learn(body: LearnIn, request: Request) -> LessonOut:
    """Keep what an adult learned. They tell it and say yes in one step."""
    _json_only(request)
    services = _services(request)
    household, _ = await _household(services.engine, body.household_id)
    async with services.engine.begin() as conn, _refusing():
        now = await write_moment(conn, household)
        await _adult(conn, household, body.person_id)
        today, _ = await _head(conn, household)
        place, ask_for = " ".join(body.place.split()), " ".join(body.ask_for.split())
        lesson = Lesson(household, place, body.kind, ask_for, _terms(body.terms), today)
        made = await store.propose_lesson(
            conn, household, lesson, words=body.words, person_id=body.person_id, now=now
        )
        return await _kept(conn, household, made.proposal_id, body.person_id, now)


async def _kept(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    proposal_id: uuid.UUID,
    person_id: uuid.UUID,
    now: datetime,
) -> LessonOut:
    (decided,) = await approve(conn, [proposal_id], person_id=person_id, decided_at=now)
    return await _one(conn, household_id, decided.written[0].row_id)


@router.post("/find", response_model=list[FoundOut])
async def find(body: AboutIn, request: Request) -> list[FoundOut]:
    """What others in the family shared about this kind of bill at this place, and still holds."""
    _json_only(request)
    services = _services(request)
    household, _ = await _household(services.engine, body.household_id)
    found = await _find(services, household, body)
    async with services.engine.connect() as conn:
        here = {k.lesson.ref for k in await store.read_lessons(conn, household)}
    return [
        FoundOut(
            ref=f.lesson.ref,
            title=headline(f.lesson),
            ask_for=f.lesson.ask_for,
            terms=terms_words(f.lesson.terms),
            shared_by=f.shared_by,
            standing=standing(f),
            kept=f.lesson.ref in here,
            version=_version(f),
        )
        for f in found
    ]


def _version(found: Found) -> str:
    """The lesson's document in short: another one if a word or a number in it is another."""
    document = write(LessonDoc(found.lesson, found.shared_by))
    return hashlib.sha256(document.encode()).hexdigest()


async def _find(services: Services, household_id: uuid.UUID, body: AboutIn) -> tuple[Found, ...]:
    if not body.place:
        raise HTTPException(422, "say where the bill is")
    return await _family(
        services, FIND_CALLS, lambda meko: find_lessons(meko, household_id, body.place, body.kind)
    )


@router.post("/keep", response_model=LessonOut)
async def keep(body: KeepIn, request: Request) -> LessonOut:
    """Keep a lesson somebody else shared, read again from the family datapack: the one the adult
    read, or nothing."""
    _json_only(request)
    services = _services(request)
    household, _ = await _household(services.engine, body.household_id)
    found = await _find(services, household, body)
    one = next((f for f in found if f.lesson.ref == body.ref), None)
    if one is None:
        raise HTTPException(404, "nobody shares that lesson any more")
    if _version(one) != body.version:
        raise HTTPException(
            409, "that lesson says something else now: look again before you keep it"
        )
    async with services.engine.begin() as conn, _refusing():
        now = await write_moment(conn, household)
        await _adult(conn, household, body.person_id)
        made = await store.propose_received(conn, household, one, now=now)
        return await _kept(conn, household, made.proposal_id, body.person_id, now)


@router.post("/check", response_model=CheckedOut)
async def check(request: Request, household_id: uuid.UUID | None = None) -> CheckedOut:
    """Share what waits to be shared, and learn which of the others' lessons were withdrawn."""
    _json_only(request)
    services = _services(request)
    household, _ = await _household(services.engine, household_id)
    now = datetime.now(UTC)
    report = await _family(
        services,
        MAX_CALLS,
        lambda meko: sync_lessons(services.engine, meko, household, now=now),
    )
    return CheckedOut(
        ended=[
            EndedOut(title=headline(k.lesson), shared_by=k.shared_by, relied=_relied(relied))
            for k, relied in report.ended
        ],
        waiting=report.waiting,
        problems=report.problems,
    )


@router.post("/{lesson_id}/test", response_model=TriedOut)
async def test(lesson_id: uuid.UUID, body: TestIn, request: Request) -> TriedOut:
    """The lesson beside the way a real bill was paid, as Kako knew the household the evening
    before."""
    _json_only(request)
    services = _services(request)
    household, _ = await _household(services.engine, body.household_id)
    async with services.engine.begin() as conn, _refusing():
        now = await write_moment(conn, household)
        lesson = await _one(conn, household, lesson_id)
        today, zone = await _head(conn, household)
        if body.on > today:
            raise TermsError("that day hasn't come yet: try the lesson on a bill already paid")
        evening_before = datetime.combine(body.on, time(), zone) - timedelta(microseconds=1)
        bill = read_bill(body.bill)
        result, was, would = await store.try_lesson(
            conn, household, lesson_id, bill=bill, paid=_terms(body.paid, bill),
            on=body.on, known_at=evening_before, now=now,
        )  # fmt: skip
        names = {e.id: e for e in await load_entities(conn, household)}
        offered = False
        if lesson.own and result.passed and services.open_shared is not None:
            await store.offer_to_share(conn, household, lesson_id, now=now)
            # Offered once ever, so one already answered doesn't wait again.
            offered = (await _offers(conn, household)).get(lesson_id) == "pending"

    def out(way: Way) -> TriedWayOut:
        return TriedWayOut(
            terms=terms_words(way.terms),
            cost=money(way.cost),
            when=WhenOut.model_validate(when_of(way.path, names)),
        )

    return TriedOut(
        words=tried_words(result),
        passed=result.passed,
        paid=out(was),
        lesson=out(would),
        offered=offered,
    )


@router.post("/{lesson_id}/went", response_model=LessonOut)
async def how_it_went(
    lesson_id: uuid.UUID, body: WentIn, request: Request, tasks: BackgroundTasks
) -> LessonOut:
    """It held, or it failed, in the person's own words, which stay in the household."""
    _json_only(request)
    services = _services(request)
    household, _ = await _household(services.engine, body.household_id)
    async with services.engine.begin() as conn, _refusing():
        now = await write_moment(conn, household)
        await _one(conn, household, lesson_id)
        today, _ = await _head(conn, household)
        await store.record_result(
            conn, household, lesson_id, body.outcome, words=body.words, person_id=body.person_id,
            tell_others=body.tell_others, on=today, now=now,
        )  # fmt: skip
        out = await _one(conn, household, lesson_id)
    tasks.add_task(_share_lessons, services, household)
    return out


@router.post("/{lesson_id}/withdraw", response_model=WithdrawnOut)
async def take_back(
    lesson_id: uuid.UUID, body: WithdrawIn, request: Request, tasks: BackgroundTasks
) -> WithdrawnOut:
    """It no longer holds: the household's own is taken back for everyone, somebody else's stops
    counting here. Every plan and decision that used it is named."""
    _json_only(request)
    services = _services(request)
    household, _ = await _household(services.engine, body.household_id)
    async with services.engine.begin() as conn, _refusing():
        now = await write_moment(conn, household)
        await _one(conn, household, lesson_id)
        today, _ = await _head(conn, household)
        relied = await store.withdraw(
            conn, household, lesson_id, words=body.words, person_id=body.person_id, on=today,
            now=now,
        )  # fmt: skip
    tasks.add_task(_share_lessons, services, household)
    return WithdrawnOut(relied=_relied(relied))
