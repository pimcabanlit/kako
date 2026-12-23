"""The session API: start a planning session, take a turn in it, read its trace.

- `POST /api/v1/sessions` starts a session: its Meko conversation and its row.
- `POST /api/v1/sessions/{id}/turns` answers the household's message (`agents.ask.run_turn`): the
  options with their figures and sources, any conflict and how it ended, the numbers the check
  flagged, the plan it stored and the turn Meko kept; the changes the household stated, pending
  for a yes (`person_id` names who wrote the message); and in a replan, what changed and why.
- `POST /api/v1/sessions/{id}/turns/{seed}/finish` finishes a turn that stopped partway
  (`agents.pick_up`). When Kako starts, it does so by itself for the turns its last process left.
- `GET /api/v1/sessions/{id}/trace` is the session's Meko calls as spans: local Meko's call log,
  or Meko Cloud's trace page.

Kako has no sign-in yet: the API serves one household on this machine (`kako api` listens on
127.0.0.1 only). A turn spends model tokens, so turns run one at a time: a second one is refused
while the first runs, on top of the model manager's per-turn budget and daily cap.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Annotated, Final, Literal, cast

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncEngine

from kako.agents.ask import (
    LOCAL_PREFIX,
    MEKO_CALLS,
    SessionError,
    Started,
    load_session,
    run_turn,
    start_session,
)
from kako.agents.bills import Family
from kako.agents.brief_store import BriefStoreError
from kako.agents.chat import ModelError
from kako.agents.orchestrator import OrchestratorError
from kako.agents.pick_up import after_a_crash, pick_up_turn
from kako.agents.recorded import ChatBackend
from kako.agents.shown import TurnOut, turn_shown
from kako.agents.tools import MESSAGE_CHARS
from kako.db.meko_log import DbCallLog
from kako.db.models import Household, LlmCall, Person, Session
from kako.db.moment import NotYet, past_moment
from kako.db.turn_journal import DIED, TURN_RUN, Run, unfinished
from kako.db.turn_store import StepRow, list_sessions, read_steps, read_turns
from kako.dreaming.job import DREAM_RUN, DreamError, end_session
from kako.health import safe_error
from kako.lessons.share import family_lessons
from kako.meko.adapter import Meko
from kako.meko.client import MekoError
from kako.meko.trace import local_trace
from kako.settings import Settings

logger = logging.getLogger(__name__)

HOUSEHOLD = cast(Table, Household.__table__)
PERSON = cast(Table, Person.__table__)
SESSION = cast(Table, Session.__table__)
LLM_CALL = cast(Table, LlmCall.__table__)
SEED: Final = re.compile(r"[a-z0-9][a-z0-9:_-]{0,39}")

OpenMeko = Callable[[DbCallLog, int], AbstractAsyncContextManager[Meko | None]]


@dataclass
class Services:
    """What the session routes use, built from settings (or by a test)."""

    settings: Settings
    engine: AsyncEngine
    open_meko: OpenMeko
    backend: Callable[[], ChatBackend]
    http: httpx.AsyncClient  # for local Meko's call log
    turn_lock: asyncio.Lock
    # The family's shared datapack, for lessons only; None: none is set (kako/lessons/share.py).
    open_shared: OpenMeko | None = None
    # Meko conversations the routes made for their own calls, by session key, so each is made
    # once per process (`conversation_create` is capped on Meko Cloud).
    conversations: dict[str, str] = field(default_factory=dict)


router = APIRouter(prefix="/api/v1/sessions", tags=["sessions"])


def _services(request: Request) -> Services:
    services: Services | None = getattr(request.app.state, "services", None)
    if services is None:
        raise HTTPException(503, "KAKO_DATABASE_URL is not set: sessions need the database")
    return services


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewSession(_In):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    household_id: uuid.UUID | None = None  # unset: the only household
    household_date: date | None = None  # unset: the household's own date


class NewTurn(_In):
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MESSAGE_CHARS)
    ]
    known_at: AwareDatetime | None = None
    seed: str | None = Field(default=None, description="The turn's id in the session; t1, t2…")
    person_id: uuid.UUID | None = Field(
        default=None, description="Who wrote the message: a person of the household"
    )


class SessionOut(BaseModel):
    id: uuid.UUID
    household_id: uuid.UUID
    title: str
    household_date: date
    meko_conversation_id: str | None
    trace_url: str | None


class SessionSummaryOut(BaseModel):
    """A session in the household's list: the session screen's sidebar."""

    id: uuid.UUID
    title: str
    household_date: date
    started_at: datetime
    ended_at: datetime | None
    turns: int
    last_at: datetime


class StepOut(BaseModel):
    """One tool call by one agent, as `agent_step` logged it."""

    seq: int
    agent: str
    tool: str
    input_summary: str
    result_summary: str
    outcome: str
    at: datetime


class PersonRef(BaseModel):
    id: uuid.UUID
    display_name: str


class KeptTurnOut(BaseModel):
    """A turn kept in the session: the household's message, who wrote it, the answer as shown
    then, and the agents' steps."""

    seed: str
    said_by: PersonRef | None
    message: str
    at: datetime
    answer: TurnOut
    steps: list[StepOut]


class RunningOut(BaseModel):
    """The session's turn running now, with the steps its agents have taken so far."""

    seed: str
    said_by: uuid.UUID | None
    message: str
    started_at: datetime
    steps: list[StepOut]


class StoppedOut(BaseModel):
    """The session's turn that stopped before it was answered, and what it has to go on from."""

    seed: str
    said_by: uuid.UUID | None
    message: str
    started_at: datetime
    why: str
    finished_calls: int  # model calls it won't ask, or pay for, again
    can_finish: bool  # not once its session has ended


class TurnsOut(BaseModel):
    session: SessionSummaryOut
    turns: list[KeptTurnOut]
    running: RunningOut | None
    stopped: StoppedOut | None


class PartOut(BaseModel):
    step: str
    ms: int
    n: int | None


class SpanOut(BaseModel):
    tool: str
    agent_id: str
    at: datetime
    ms: int
    ok: bool
    error_code: str
    parts: list[PartOut]


class TraceOut(BaseModel):
    session_id: uuid.UUID
    meko_conversation_id: str | None
    source: Literal["local_call_log", "cloud_trace_page", "none"]
    trace_url: str | None
    spans: list[SpanOut]
    truncated: bool = False  # the call log was read only in part (its page or time bound)


def _session_out(services: Services, s: Started) -> SessionOut:
    conversation = s.conversation_id if s.in_meko else None
    return SessionOut(
        id=s.session_id,
        household_id=s.household_id,
        title=s.title,
        household_date=s.on,
        meko_conversation_id=conversation,
        trace_url=services.settings.meko_trace_url(conversation) if conversation else None,
    )


async def _household(engine: AsyncEngine, household_id: uuid.UUID | None) -> tuple[uuid.UUID, date]:
    async with engine.connect() as conn:
        query = select(HOUSEHOLD.c.id, HOUSEHOLD.c.as_of_date).order_by(HOUSEHOLD.c.created_at)
        if household_id is not None:
            query = query.where(HOUSEHOLD.c.id == household_id)
        rows = (await conn.execute(query.limit(2))).all()
    if not rows:
        raise HTTPException(404, "no such household")
    if household_id is None and len(rows) > 1:
        raise HTTPException(422, "more than one household: name household_id")
    return rows[0][0], rows[0][1]


async def _started(services: Services, session_id: uuid.UUID) -> Started:
    try:
        return await load_session(services.engine, session_id)
    except SessionError as exc:
        status = 404 if "no such" in str(exc) else 409
        raise HTTPException(status, str(exc)) from None


@router.post("", response_model=SessionOut, status_code=201)
async def create_session(body: NewSession, request: Request) -> SessionOut:
    """Start a planning session for the household: a Meko conversation and its row."""
    services = _services(request)
    household_id, as_of = await _household(services.engine, body.household_id)
    calls = DbCallLog(services.engine)
    try:
        async with services.open_meko(calls, 1) as meko:
            started = await start_session(
                services.engine,
                meko,
                household_id=household_id,
                on=body.household_date or as_of,
                title=body.title,
                call_log=calls,
            )
    except MekoError as exc:
        raise HTTPException(502, f"Meko: {safe_error(exc)}") from None
    return _session_out(services, started)


@router.get("", response_model=list[SessionSummaryOut])
async def read_sessions(
    request: Request, household_id: uuid.UUID | None = None
) -> list[SessionSummaryOut]:
    """The household's sessions, the most recently active first."""
    services = _services(request)
    household, _ = await _household(services.engine, household_id)
    async with services.engine.connect() as conn:
        rows = await list_sessions(conn, household)
    return [SessionSummaryOut(**row.__dict__) for row in rows]


def _step_out(step: StepRow) -> StepOut:
    return StepOut(
        seq=step.seq,
        agent=step.agent,
        tool=step.tool,
        input_summary=step.input_summary,
        result_summary=step.result_summary,
        outcome=step.outcome,
        at=step.created_at,
    )


@router.get("/{session_id}/turns", response_model=TurnsOut)
async def read_session_turns(session_id: uuid.UUID, request: Request) -> TurnsOut:
    """The session's turns as the household saw them, each with its agents' steps; the turn
    running now, with the steps taken so far; and the one that stopped before it was answered."""
    services = _services(request)
    async with services.engine.connect() as conn:
        household = (
            await conn.execute(select(SESSION.c.household_id).where(SESSION.c.id == session_id))
        ).scalar_one_or_none()
        if household is None:
            raise HTTPException(404, "no such session")
        every = await list_sessions(conn, household)
        summary = next((r for r in every if r.id == session_id), None)
        if summary is None:  # a bill chosen on its screen: a row, and no conversation
            raise HTTPException(404, "no such session")
        turns = await read_turns(conn, session_id)
        running = stopped = None
        left = await unfinished(conn, session_id)
        if left is not None and left.working:
            steps = await read_steps(conn, session_id, {left.run.seed: left.run.attempt})
            running = RunningOut(
                seed=left.run.seed,
                said_by=left.run.said_by,
                message=left.run.message,
                started_at=left.run.started_at,
                steps=[_step_out(s) for s in steps.get(left.run.seed, ())],
            )
        elif left is not None:
            stopped = StoppedOut(
                seed=left.run.seed,
                said_by=left.run.said_by,
                message=left.run.message,
                started_at=left.run.started_at,
                why=left.run.why or DIED,
                finished_calls=left.finished_calls,
                can_finish=summary.ended_at is None,
            )
    return TurnsOut(
        session=SessionSummaryOut(**summary.__dict__),
        turns=[
            KeptTurnOut(
                seed=t.seed,
                said_by=PersonRef(id=t.said_by, display_name=t.said_by_name or "")
                if t.said_by is not None
                else None,
                message=t.message,
                at=t.created_at,
                answer=TurnOut.model_validate(t.shown),
                steps=[_step_out(s) for s in t.steps],
            )
            for t in turns
        ],
        running=running,
        stopped=stopped,
    )


@router.get("/{session_id}", response_model=SessionOut)
async def read_session(session_id: uuid.UUID, request: Request) -> SessionOut:
    services = _services(request)
    return _session_out(services, await _started(services, session_id))


@router.post("/{session_id}/turns", response_model=TurnOut)
async def take_turn(session_id: uuid.UUID, body: NewTurn, request: Request) -> TurnOut:
    """Answer the household's message in the session. One turn runs at a time."""
    services = _services(request)
    session = await _started(services, session_id)
    async with _one_turn(services):
        seed = await _seed(services.engine, session_id, body.seed)
        if body.person_id is not None:
            await _person(services.engine, session.household_id, body.person_id)
        if body.known_at is not None:
            try:
                async with services.engine.begin() as conn:
                    await past_moment(conn, session.household_id, body.known_at)
            except NotYet as exc:
                raise HTTPException(422, f"known_at: {exc}") from None
        async with _for_a_turn(services, session) as (meko, family):
            asked = await run_turn(
                services.engine,
                meko,
                services.settings,
                services.backend(),
                session,
                message=body.message,
                known_at=body.known_at,
                seed=seed,
                speaker=body.person_id,
                family=family,
            )
    return asked.shown or turn_shown(asked, services.settings)


@router.post("/{session_id}/turns/{seed}/finish", response_model=TurnOut)
async def finish_turn(session_id: uuid.UUID, seed: str, request: Request) -> TurnOut:
    """Finish a turn that stopped partway: the model calls it finished aren't asked again."""
    services = _services(request)
    async with _one_turn(services):
        return await _finish(services, session_id, seed)


async def _finish(services: Services, session_id: uuid.UUID, seed: str) -> TurnOut:
    session = await _started(services, session_id)
    async with _for_a_turn(services, session) as (meko, family):
        return await pick_up_turn(
            services.engine,
            meko,
            services.settings,
            services.backend(),
            session,
            seed,
            family=family,
        )


async def finish_after_a_crash(services: Services) -> None:
    """When Kako starts: finish the turns its last process left unanswered (`agents.pick_up`)."""

    async def finish(run: Run) -> None:
        async with services.turn_lock:  # beside the household's own turns, one at a time
            await _finish(services, run.session_id, run.seed)

    try:
        await after_a_crash(
            services.engine,
            finish,
            now=datetime.now(UTC),
            replays=services.settings.model_mode == "replay",
        )
    except Exception as exc:  # noqa: BLE001 - a database that is down must not stop Kako starting
        logger.warning("Couldn't look for turns to finish: %s", safe_error(exc))


@asynccontextmanager
async def _one_turn(services: Services) -> AsyncIterator[None]:
    if services.turn_lock.locked():
        raise HTTPException(429, "a turn is already running; try again when it ends")
    async with services.turn_lock:
        yield


@asynccontextmanager
async def _for_a_turn(
    services: Services, session: Started
) -> AsyncIterator[tuple[Meko | None, Family | None]]:
    """What a turn needs of Meko: the session's own, and the family's shared lessons if any. What
    stops the turn becomes the answer to the request."""
    engine = services.engine
    try:
        async with services.open_meko(DbCallLog(engine, session.session_id), MEKO_CALLS) as meko:
            if meko is None and session.in_meko:
                raise HTTPException(
                    409,
                    "this session is kept in Meko, and Meko is off here: start a new session",
                )
            family = None
            if services.open_shared is not None:
                family = family_lessons(
                    engine, services.open_shared, session.household_id, session.session_id
                )
            yield meko, family
    except SessionError as exc:
        raise HTTPException(409, str(exc)) from None
    except (ModelError, MekoError, BriefStoreError, OrchestratorError) as exc:
        raise HTTPException(502, f"the turn stopped: {safe_error(exc)}") from None


async def _person(engine: AsyncEngine, household_id: uuid.UUID, person_id: uuid.UUID) -> None:
    async with engine.connect() as conn:
        found = (
            await conn.execute(
                select(PERSON.c.id).where(
                    PERSON.c.id == person_id, PERSON.c.household_id == household_id
                )
            )
        ).first()
    if found is None:
        raise HTTPException(422, "person_id: no such person in this household")


async def _seed(engine: AsyncEngine, session_id: uuid.UUID, asked: str | None) -> str:
    """The turn's seed: as asked (a recorded demo replays by it), else t1, t2… in the session."""
    async with engine.connect() as conn:
        used: set[str] = set()
        for table in (TURN_RUN, LLM_CALL):  # a turn from before `turn_run` left only its calls
            seeds = select(table.c.meko_turn_seed).where(table.c.session_id == session_id)
            used |= {s for s in (await conn.execute(seeds.distinct())).scalars() if s}
    if asked is not None:
        if not SEED.fullmatch(asked):
            raise HTTPException(422, "seed: 1 to 40 of a-z, 0-9, ':', '_' or '-'")
        if asked in used:
            raise HTTPException(409, f"seed {asked!r} is already a turn of this session")
        return asked
    n = len(used) + 1
    while f"t{n}" in used:
        n += 1
    return f"t{n}"


class EndOut(BaseModel):
    session_id: uuid.UUID
    ended_at: datetime
    dream_run_id: uuid.UUID
    dream_status: str  # queued until `kako dream run` runs it; done or failed after


@router.post("/{session_id}/end", response_model=EndOut)
async def end(session_id: uuid.UUID, request: Request) -> EndOut:
    """End the session (no more turns) and queue its dreaming run, once: ending it again
    answers with the same run."""
    services = _services(request)
    async with services.turn_lock:  # never while one of its turns is running
        try:
            run_id = await end_session(services.engine, session_id, datetime.now(UTC))
        except DreamError as exc:
            raise HTTPException(404, str(exc)) from None
    async with services.engine.connect() as conn:
        row = (
            await conn.execute(
                select(SESSION.c.ended_at, DREAM_RUN.c.status)
                .join(DREAM_RUN, DREAM_RUN.c.session_id == SESSION.c.id)
                .where(SESSION.c.id == session_id)
            )
        ).one()
    return EndOut(
        session_id=session_id, ended_at=row.ended_at, dream_run_id=run_id, dream_status=row.status
    )


@router.get("/{session_id}/trace", response_model=TraceOut)
async def read_trace(session_id: uuid.UUID, request: Request) -> TraceOut:
    """The session's Meko calls as spans: from local Meko's call log, or a link to Meko Cloud's
    trace page."""
    services = _services(request)
    async with services.engine.connect() as conn:
        row = (
            await conn.execute(
                select(SESSION.c.meko_conversation_id, SESSION.c.started_at).where(
                    SESSION.c.id == session_id
                )
            )
        ).one_or_none()
    if row is None:
        raise HTTPException(404, "no such session")
    conversation, started_at = row
    if conversation.startswith(LOCAL_PREFIX):
        return TraceOut(
            session_id=session_id,
            meko_conversation_id=None,
            source="none",
            trace_url=None,
            spans=[],
        )
    settings = services.settings
    if settings.meko_target == "cloud":
        return TraceOut(
            session_id=session_id,
            meko_conversation_id=conversation,
            source="cloud_trace_page",
            trace_url=settings.meko_trace_url(conversation),
            spans=[],
        )
    try:
        trace = await local_trace(services.http, settings, conversation, since=started_at)
    except (MekoError, httpx.HTTPError) as exc:
        raise HTTPException(502, f"Meko: {safe_error(exc)}") from None
    return TraceOut(
        session_id=session_id,
        meko_conversation_id=conversation,
        source="local_call_log",
        trace_url=None,
        spans=[
            SpanOut(
                tool=s.tool,
                agent_id=s.agent_id,
                at=s.at,
                ms=s.ms,
                ok=s.ok,
                error_code=s.error_code,
                parts=[PartOut(step=p.step, ms=p.ms, n=p.n) for p in s.parts],
            )
            for s in trace.spans
        ],
        truncated=trace.truncated,
    )


def services_from(settings: Settings, engine: AsyncEngine, http: httpx.AsyncClient) -> Services:
    """The real services: Meko over MCP (counted in `meko_call`), and the model backend
    `KAKO_MODEL_MODE` asks for, built per turn."""
    from kako.agents.model_manager import chat_backend
    from kako.lessons.share import shared_settings
    from kako.meko.mcp import open_meko

    @asynccontextmanager
    async def meko(log: DbCallLog, max_calls: int) -> AsyncIterator[Meko | None]:
        if settings.meko_off:
            yield None  # KAKO_MEKO_OFF: every route goes on without Meko, and says so
            return
        async with open_meko(settings, log, max_calls=max_calls) as adapter:
            yield adapter

    @asynccontextmanager
    async def shared(log: DbCallLog, max_calls: int) -> AsyncIterator[Meko | None]:
        async with open_meko(shared_settings(settings), log, max_calls=max_calls) as adapter:
            yield adapter

    has_shared = settings.meko_shared_datapack_id is not None and not settings.meko_off
    return Services(
        settings,
        engine,
        meko,
        lambda: chat_backend(settings),
        http,
        asyncio.Lock(),
        open_shared=shared if has_shared else None,
    )
