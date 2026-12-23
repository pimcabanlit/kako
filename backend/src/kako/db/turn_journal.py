"""An unfinished turn in Postgres: `turn_run`, and what it was told, `turn_call`
(docs/architecture.md, "Turns that survive a crash").

A turn is written down before anything is asked, and moves through four states:

- `running`: a worker is on it, holding `turn_hold(session)` (`kako.db.hold`). Running with nobody
  holding it means its process died: `take_stock` finds those and marks them stopped.
- `stopped`: it can be finished. Its process died, or something outside Kako failed (the model's
  API, Meko, the database). `claim` starts the next attempt with everything it was told.
- `failed`: it can't be finished as it is; the household asks again.
- `kept`: its answer is in `session_turn`.

Only the attempt that claimed a run last may write its answer or its end: every such write checks
the run is still on that attempt, so a worker that was taken for dead and wakes up writes nothing.
The same check stands before each model call, so it buys nothing either.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal, cast

from sqlalchemy import Table, case, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kako.agents.chat import ChatReply, reply_from_json, reply_to_json
from kako.agents.journal import Ask, AskedCall, digest_of
from kako.agents.spend import LlmCallRecord
from kako.db.hold import held
from kako.db.llm_log import LLM_CALL, call_row
from kako.db.models import Session, SessionTurn, TurnCall, TurnRun

TURN_RUN = cast(Table, TurnRun.__table__)
TURN_CALL = cast(Table, TurnCall.__table__)
SESSION = cast(Table, Session.__table__)
SESSION_TURN = cast(Table, SessionTurn.__table__)

Status = Literal["running", "stopped", "failed", "kept"]
UNFINISHED: Final = ("running", "stopped")
DIED: Final = "Kako stopped while it was working on this."
LOST: Final = "Another attempt at this answer took over, so this one wrote nothing."
OVERTAKEN: Final = "Another message was sent before this one was answered."
BEGAN_LIVE: Final = (
    "this turn was begun on live models, and Kako is answering from a recording now. Nothing it "
    "finished is lost: start Kako with KAKO_MODEL_MODE=live to finish it"
)
BEGAN_RECORDED: Final = (
    "this turn was begun from a recording, and Kako is asking live models now, which costs money. "
    "Start Kako with KAKO_MODEL_MODE=replay to finish it, or send the message again"
)


class TurnRunError(Exception):
    """A turn that can't be started, or picked up, as asked."""


class TurnLostError(Exception):
    """This worker's attempt isn't the turn's latest any more: another one has it."""


def turn_hold(session_id: uuid.UUID) -> str:
    """The name a worker holds while it answers in this session: one turn at a time."""
    return f"kako:turns:{session_id}"


@dataclass(frozen=True)
class Run:
    """A turn being answered: what was asked, and which attempt this is."""

    id: uuid.UUID
    session_id: uuid.UUID
    seed: str
    said_by: uuid.UUID | None
    message: str
    known_at: datetime | None
    architecture: str
    recorded_replay: bool
    status: str
    attempt: int
    why: str | None
    started_at: datetime
    sealed: Mapping[str, Any] | None = None


COLUMNS: Final = (
    TURN_RUN.c.id,
    TURN_RUN.c.session_id,
    TURN_RUN.c.meko_turn_seed.label("seed"),
    TURN_RUN.c.said_by,
    TURN_RUN.c.message,
    TURN_RUN.c.known_at,
    TURN_RUN.c.architecture,
    TURN_RUN.c.recorded_replay,
    TURN_RUN.c.status,
    TURN_RUN.c.attempt,
    TURN_RUN.c.why,
    TURN_RUN.c.started_at,
    TURN_RUN.c.sealed,
)


async def _runs(conn: AsyncConnection, *where: Any, lock: bool = False) -> list[Run]:
    query = select(*COLUMNS).where(*where).order_by(TURN_RUN.c.started_at, TURN_RUN.c.id)
    rows = (await conn.execute(query.with_for_update() if lock else query)).mappings()
    return [Run(**row) for row in rows]


# --- Starting, and picking up --------------------------------------------------------------------


async def begin(
    engine: AsyncEngine,
    *,
    session_id: uuid.UUID,
    seed: str,
    said_by: uuid.UUID | None,
    message: str,
    known_at: datetime | None,
    architecture: str,
    recorded_replay: bool,
    now: datetime,
) -> Run:
    """Write a new turn down before anything is asked. Called holding `turn_hold`, so an unfinished
    turn found here has nobody on it: the household has moved on, and it can't be finished."""
    run_id = uuid.uuid4()
    async with engine.begin() as conn:
        for old in await _runs(
            conn, TURN_RUN.c.session_id == session_id, TURN_RUN.c.status.in_(UNFINISHED), lock=True
        ):
            await _charge_lost(conn, old)
            await _drop_calls(conn, old.id)
            await _set(conn, old, "failed", OVERTAKEN, now)
        taken = await conn.execute(
            select(SESSION_TURN.c.id).where(
                SESSION_TURN.c.session_id == session_id, SESSION_TURN.c.meko_turn_seed == seed
            )
        )
        made = await conn.execute(
            insert(TURN_RUN)
            .values(
                id=run_id,
                session_id=session_id,
                meko_turn_seed=seed,
                said_by=said_by,
                message=message,
                known_at=known_at,
                architecture=architecture,
                recorded_replay=recorded_replay,
                status="running",
                attempt=1,
                started_at=now,
            )
            .on_conflict_do_nothing(index_elements=["session_id", "meko_turn_seed"])
        )
        if taken.first() is not None or made.rowcount != 1:
            raise TurnRunError(f"this session already has a turn {seed!r}")
        (run,) = await _runs(conn, TURN_RUN.c.id == run_id)
    return run


async def claim(engine: AsyncEngine, session_id: uuid.UUID, seed: str, *, replays: bool) -> Run:
    """Start the next attempt at an unfinished turn. Called holding `turn_hold`. The model calls
    that were out when the last attempt ended are logged at the most they could have cost.

    `replays`: this Kako answers from a recording. A turn is finished only the way it was begun,
    checked before anything changes: one begun from a recording never starts spending, and one that
    paid for its replies doesn't lose them to a recording that lacks the next. An answer that is
    sealed asks no model, so it is kept either way."""
    async with engine.begin() as conn:
        found = await _runs(
            conn,
            TURN_RUN.c.session_id == session_id,
            TURN_RUN.c.meko_turn_seed == seed,
            lock=True,
        )
        if not found:
            raise TurnRunError(f"this session has no turn {seed!r} to finish")
        (run,) = found
        if run.status not in UNFINISHED:
            raise TurnRunError(
                "this turn is answered already"
                if run.status == "kept"
                else f"this turn can't be finished: send the message again. {run.why or ''}".strip()
            )
        if run.architecture != "specialists":
            raise TurnRunError("this turn is one of the test set's: run the test set again")
        if run.sealed is None and run.recorded_replay != replays:
            raise TurnRunError(BEGAN_LIVE if replays else BEGAN_RECORDED)
        await _charge_lost(conn, run)
        await conn.execute(
            update(TURN_RUN)
            .where(TURN_RUN.c.id == run.id)
            .values(status="running", attempt=TURN_RUN.c.attempt + 1, why=None, finished_at=None)
        )
        (run,) = await _runs(conn, TURN_RUN.c.id == run.id)
    return run


async def _charge_lost(conn: AsyncConnection, run: Run) -> int:
    """Log each model call that got no reply and no failure either: its process died while it was
    out, so it may have been billed. Counted once, at its worst case, on the day it was asked."""
    lost = (
        await conn.execute(
            delete(TURN_CALL)
            .where(
                TURN_CALL.c.turn_run_id == run.id,
                TURN_CALL.c.kind == "model",
                TURN_CALL.c.reply.is_(None),
            )
            .returning(
                TURN_CALL.c.agent,
                TURN_CALL.c.deployment,
                TURN_CALL.c.worst_tokens,
                TURN_CALL.c.worst_cost_usd,
                TURN_CALL.c.asked_at,
            )
        )
    ).all()
    if lost:
        await conn.execute(
            LLM_CALL.insert(),
            [
                {
                    "id": uuid.uuid4(),
                    "session_id": run.session_id,
                    "meko_turn_seed": run.seed,
                    "agent": call.agent,
                    "deployment": call.deployment,
                    "input_tokens": 0,
                    "output_tokens": 0 if run.recorded_replay else call.worst_tokens,
                    "cached_tokens": 0,
                    "latency_ms": 0,
                    "cost_usd": call.worst_cost_usd,
                    "outcome": "error",
                    "recorded_replay": run.recorded_replay,
                    "prompts": {},
                    "created_at": call.asked_at,
                }
                for call in lost
            ],
        )
    return len(lost)


async def _set(conn: AsyncConnection, run: Run, status: Status, why: str, now: datetime) -> None:
    """End a turn nobody is on."""
    await conn.execute(
        update(TURN_RUN)
        .where(TURN_RUN.c.id == run.id)
        .values(status=status, why=why, finished_at=now)
    )


async def _drop_calls(conn: AsyncConnection, run_id: uuid.UUID) -> None:
    await conn.execute(delete(TURN_CALL).where(TURN_CALL.c.turn_run_id == run_id))


# --- Ending --------------------------------------------------------------------------------------


def _ours(run: Run) -> tuple[Any, ...]:
    """Only while this attempt is the turn's latest, and still on it."""
    return (
        TURN_RUN.c.id == run.id,
        TURN_RUN.c.attempt == run.attempt,
        TURN_RUN.c.status == "running",
    )


async def stop(
    engine: AsyncEngine, run: Run, status: Literal["stopped", "failed"], why: str, now: datetime
) -> None:
    """The attempt ended without a kept answer. `stopped` leaves what it was told for the next one.
    A turn whose answer is sealed never fails: only an outage stands between it and being kept."""
    async with engine.begin() as conn:
        ended = (
            await conn.execute(
                update(TURN_RUN)
                .where(*_ours(run))
                .values(
                    status=case((TURN_RUN.c.sealed.is_not(None), "stopped"), else_=status),
                    why=why,
                    finished_at=now,
                )
                .returning(TURN_RUN.c.status)
            )
        ).scalar_one_or_none()
        if ended is not None:
            await _charge_lost(conn, run)
        if ended == "failed":
            await _drop_calls(conn, run.id)


async def _still_ours(conn: AsyncConnection, run: Run) -> None:
    """Checked before anything is asked: a worker that lost its turn buys nothing more for it."""
    found = await conn.execute(select(TURN_RUN.c.id).where(*_ours(run)).with_for_update(read=True))
    if found.first() is None:
        raise TurnLostError(LOST)


async def seal(conn: AsyncConnection, run: Run, sealed: Mapping[str, Any], reused: int) -> None:
    """The answer is decided and written, in the caller's transaction: from here on, every attempt
    tells the household this one, and no model is asked again."""
    done = await conn.execute(
        update(TURN_RUN).where(*_ours(run)).values(sealed=dict(sealed), reused=reused)
    )
    if done.rowcount != 1:
        raise TurnLostError(LOST)
    await _drop_calls(conn, run.id)


async def close(conn: AsyncConnection, run: Run, now: datetime) -> None:
    """The answer is kept, in the caller's transaction (`session_turn` has it from here on)."""
    done = await conn.execute(
        update(TURN_RUN).where(*_ours(run)).values(status="kept", sealed=None, finished_at=now)
    )
    if done.rowcount != 1:
        raise TurnLostError(LOST)


# --- Reading -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Unfinished:
    """A session's unfinished turn, whether somebody is on it now, and what it has been told."""

    run: Run
    working: bool
    finished_calls: int


async def _unfinished(conn: AsyncConnection, *where: Any) -> list[Unfinished]:
    runs = await _runs(conn, TURN_RUN.c.status.in_(UNFINISHED), *where)
    busy = await held(conn, [turn_hold(r.session_id) for r in runs if r.status == "running"])
    told = await conn.execute(
        select(TURN_CALL.c.turn_run_id, func.count())
        .where(
            TURN_CALL.c.turn_run_id.in_([r.id for r in runs]),
            TURN_CALL.c.kind == "model",
            TURN_CALL.c.reply.is_not(None),
        )
        .group_by(TURN_CALL.c.turn_run_id)
    )
    calls = {run_id: count for run_id, count in told}
    return [Unfinished(r, turn_hold(r.session_id) in busy, calls.get(r.id, 0)) for r in runs]


async def unfinished(conn: AsyncConnection, session_id: uuid.UUID) -> Unfinished | None:
    """The session's unfinished turn, if it has one (it never has two)."""
    found = await _unfinished(conn, TURN_RUN.c.session_id == session_id)
    return found[0] if found else None


async def all_unfinished(conn: AsyncConnection, household_id: uuid.UUID) -> list[Unfinished]:
    """The household's unfinished turns, the oldest first."""
    sessions = select(SESSION.c.id).where(SESSION.c.household_id == household_id)
    return await _unfinished(conn, TURN_RUN.c.session_id.in_(sessions))


async def take_stock(engine: AsyncEngine, now: datetime) -> list[Run]:
    """Every turn whose process died, marked `stopped`, its lost calls charged; oldest first."""
    async with engine.begin() as conn:
        running = await _runs(conn, TURN_RUN.c.status == "running", lock=True)
        busy = await held(conn, sorted({turn_hold(r.session_id) for r in running}))
        died = [r for r in running if turn_hold(r.session_id) not in busy]
        for run in died:
            await _charge_lost(conn, run)
            await _set(conn, run, "stopped", DIED, now)
    return died


# --- The journal ---------------------------------------------------------------------------------


class DbTurnJournal:
    """`agents.journal.Journal` on `turn_call`: read once when an attempt starts, then written as
    the attempt goes. Each write commits on its own, so what is told outlives the process."""

    def __init__(self, engine: AsyncEngine, run: Run, told: Mapping[tuple[str, str], Any]) -> None:
        self._engine = engine
        self._run = run
        self._told = dict(told)
        self.reused = 0

    @classmethod
    async def open(cls, engine: AsyncEngine, run: Run) -> DbTurnJournal:
        async with engine.connect() as conn:
            rows = await conn.execute(
                select(
                    TURN_CALL.c.kind,
                    TURN_CALL.c.call_key,
                    TURN_CALL.c.request_sha256,
                    TURN_CALL.c.reply,
                ).where(TURN_CALL.c.turn_run_id == run.id, TURN_CALL.c.reply.is_not(None))
            )
            told = {
                (r.call_key, r.request_sha256): (
                    reply_from_json(r.reply) if r.kind == "model" else r.reply
                )
                for r in rows
            }
        return cls(engine, run, told)

    def finished(self, key: str, request_sha256: str) -> ChatReply | None:
        reply = self._told.get((key, request_sha256))
        if not isinstance(reply, ChatReply):
            return None
        self.reused += 1
        return reply

    async def asked(self, call: AskedCall) -> None:
        async with self._engine.begin() as conn:
            await _still_ours(conn, self._run)
            await conn.execute(
                insert(TURN_CALL)
                .values(
                    id=uuid.uuid4(),
                    turn_run_id=self._run.id,
                    kind="model",
                    call_key=call.key,
                    request_sha256=call.request_sha256,
                    agent=call.agent,
                    deployment=call.deployment,
                    worst_tokens=call.worst_tokens,
                    worst_cost_usd=call.worst_cost_usd,
                    asked_at=call.asked_at,
                )
                .on_conflict_do_nothing()
            )

    async def settled(
        self, call: AskedCall, record: LlmCallRecord, reply: ChatReply | None
    ) -> None:
        mine = (
            TURN_CALL.c.turn_run_id == self._run.id,
            TURN_CALL.c.call_key == call.key,
            TURN_CALL.c.request_sha256 == call.request_sha256,
        )
        async with self._engine.begin() as conn:
            await conn.execute(LLM_CALL.insert().values(call_row(record)))
            if reply is None:
                await conn.execute(delete(TURN_CALL).where(*mine))
                return
            await conn.execute(
                update(TURN_CALL)
                .where(*mine)
                .values(reply=reply_to_json(reply), replied_at=record.created_at)
            )

    async def looked_up(self, what: str, asked: Mapping[str, Any], ask: Ask) -> Any:
        at = (what, digest_of(asked))
        if at not in self._told:
            answer = await ask()
            now = func.now()
            async with self._engine.begin() as conn:
                await _still_ours(conn, self._run)
                await conn.execute(
                    insert(TURN_CALL)
                    .values(
                        id=uuid.uuid4(),
                        turn_run_id=self._run.id,
                        kind="search",
                        call_key=what,
                        request_sha256=at[1],
                        worst_tokens=0,
                        worst_cost_usd=0,
                        asked_at=now,
                        reply=answer,
                        replied_at=now,
                    )
                    .on_conflict_do_nothing()
                )
            self._told[at] = answer
        return self._told[at]


__all__ = [
    "DIED",
    "OVERTAKEN",
    "DbTurnJournal",
    "Run",
    "TurnLostError",
    "TurnRunError",
    "Unfinished",
    "all_unfinished",
    "begin",
    "claim",
    "close",
    "seal",
    "stop",
    "take_stock",
    "turn_hold",
    "unfinished",
]
