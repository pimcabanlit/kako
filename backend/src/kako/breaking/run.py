"""The other side of `kako break`: it makes a database, starts the workers, kills them, cuts their
connections, and asks the audit what is left.

First one session is answered while the process answering it is killed again and again (Session 4,
from its recording: no model, no Meko). Then workers change the same household at the same time.
"""

from __future__ import annotations

import asyncio
import contextlib
import multiprocessing
import os
import random
import sys
import tempfile
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from multiprocessing.process import BaseProcess
from pathlib import Path
from typing import Any, Final, cast

from pydantic import SecretStr
from sqlalchemy import Table, func, select, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from kako.agents.ask import load_session, run_turn, start_session
from kako.agents.pick_up import pick_up_turn
from kako.agents.recorded import ReplayBackend, read_recording
from kako.api.proposals import people
from kako.breaking.audit import SHOWN, Check, Told, audit, fact_content, paid_once, read_notes
from kako.breaking.work import Job, work
from kako.db.engine import make_engine
from kako.db.hold import held
from kako.db.models import Proposal, SessionTurn, TurnRun
from kako.db.proposal_store import approve
from kako.db.turn_journal import turn_hold
from kako.demo.files import read_demo
from kako.demo.load import load_demo
from kako.demo.sessions import DemoSession, read_sessions
from kako.settings import Settings

PROPOSAL = cast(Table, Proposal.__table__)
SESSION_TURN = cast(Table, SessionTurn.__table__)
TURN_RUN = cast(Table, TurnRun.__table__)

PREFIX: Final = "kako_break_"
SESSION: Final = "Session 4"
TURN_KILLS: Final = 8  # how often one turn is killed before it may finish
A_TURN: Final = 60.0  # seconds one attempt may take, with nothing to wait for
Say = Callable[[str], None]


class BreakError(Exception):
    """The run can't start, or its own part failed: it says nothing about Kako's promises."""


@dataclass
class Report:
    at: datetime
    seconds: int
    workers: int
    seed: int
    turn_kills: int = 0
    kills: int = 0
    cuts: int = 0
    yeses: int = 0
    unanswered: int = 0
    refused: int = 0
    lost_connection: int = 0
    deadlocks: int = 0
    forgeries: int = 0  # refused by a guard of the database
    forged: int = 0  # let through
    unproven: int = 0  # met a lock, a cut connection or no row to change
    checks: tuple[Check, ...] = field(default=())

    @property
    def held(self) -> bool:
        return bool(self.checks) and all(c.held for c in self.checks)

    @property
    def broke(self) -> bool:
        return any(c.broken for c in self.checks)

    def as_json(self) -> dict[str, Any]:
        numbers = {
            k: getattr(self, k)
            for k in (
                "seconds", "workers", "seed", "turn_kills", "kills", "cuts", "yeses", "unanswered",
                "refused", "lost_connection", "deadlocks", "forgeries", "forged", "unproven",
            )
        }  # fmt: skip
        return {
            "run_at": self.at.isoformat(),
            **numbers,
            "checks": [
                {"id": c.id, "promise": c.promise, "tried": c.tried, "broken": list(c.broken)}
                for c in self.checks
            ],
        }


# --- A database of its own -----------------------------------------------------------------------


@contextlib.asynccontextmanager
async def own_database(server: SecretStr, *, keep: Callable[[], bool]) -> AsyncIterator[SecretStr]:
    """A new, empty database on the same Postgres server, dropped at the end unless `keep` says to
    leave it. Only the name made here is ever dropped."""
    name = f"{PREFIX}{uuid.uuid4().hex[:12]}"
    url = make_url(server.get_secret_value())
    admin = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{name}"'))
        try:
            own = url.set(database=name)
            await _only_in(own, name)
            yield SecretStr(own.render_as_string(hide_password=False))
        finally:
            if not keep():
                async with admin.connect() as conn:
                    await conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    finally:
        await admin.dispose()


async def _only_in(url: URL, name: str) -> None:
    """Refuse to go on unless the address leads to the database just made. Everything after this
    writes, kills and cuts there, and an address can name a database twice (`?database=…` wins) or
    go through a pooler that always leads to one."""
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            there = (await conn.execute(text("SELECT current_database()"))).scalar_one()
    finally:
        await engine.dispose()
    if there != name:
        raise BreakError(
            "KAKO_DATABASE_URL leads to its own database whichever one is asked for, so nothing "
            "was tried. Give it an address with the database's name after the last slash only"
        )


# --- Processes to kill ---------------------------------------------------------------------------


def _context() -> Any:
    """New processes that start in a few milliseconds where the system can fork one that has Kako
    loaded already, and from nothing elsewhere (Windows)."""
    if "forkserver" in multiprocessing.get_all_start_methods():
        context = multiprocessing.get_context("forkserver")
        context.set_forkserver_preload(["kako.breaking.run"])
        return context
    return multiprocessing.get_context("spawn")


async def _gone(process: BaseProcess, within: float = 10.0) -> bool:
    until = time.monotonic() + within
    while process.is_alive():
        if time.monotonic() > until:
            return False
        await asyncio.sleep(0.01)
    return True


@dataclass(frozen=True)
class TurnJob:
    settings: Settings
    session_id: uuid.UUID
    message: str
    known_at: datetime
    seed: str
    speaker: uuid.UUID


def answer(job: TurnJob, started: Any) -> None:
    """A process that answers one turn, or takes it up where the last one was killed."""
    asyncio.run(_answer(job, started))


async def _answer(job: TurnJob, started: Any) -> None:
    assert job.settings.database_url is not None  # noqa: S101 - `try_to_break` sets it
    assert job.settings.recorded_responses is not None  # noqa: S101
    engine = make_engine(job.settings.database_url)
    backend = ReplayBackend(job.settings.recorded_responses, strict=False)
    session = await load_session(engine, job.session_id)
    async with engine.connect() as conn:
        begun = await conn.execute(
            select(TURN_RUN.c.id).where(
                TURN_RUN.c.session_id == job.session_id, TURN_RUN.c.meko_turn_seed == job.seed
            )
        )
        again = begun.first() is not None
    if again:  # Postgres takes a moment to see that the last process is gone
        async with engine.connect() as conn:
            while await held(conn, [turn_hold(job.session_id)]):  # noqa: ASYNC110 - not our event
                await asyncio.sleep(0.02)
    started.set()
    if again:
        await pick_up_turn(engine, None, job.settings, backend, session, job.seed)
    else:
        await run_turn(
            engine, None, job.settings, backend, session,
            message=job.message, known_at=job.known_at, seed=job.seed, speaker=job.speaker,
        )  # fmt: skip
    await engine.dispose()


# --- One answer, killed on the way ---------------------------------------------------------------


async def _killed_on_the_way(
    context: Any, engine: AsyncEngine, job: TurnJob, rng: random.Random
) -> int:
    """Answer one turn in processes that are killed at random moments, until one lives to finish
    it. Returns how many were killed."""
    kills = 0
    while True:
        started = context.Event()
        process: BaseProcess = context.Process(target=answer, args=(job, started), daemon=True)
        process.start()
        await asyncio.to_thread(started.wait, A_TURN)
        if kills < TURN_KILLS:
            await _gone(process, rng.uniform(0.02, 0.45))
            if process.is_alive():
                process.kill()
                kills += 1
                await _gone(process)
        elif not await _gone(process, A_TURN):
            process.kill()
            raise BreakError(f"the answer to {job.seed} took more than {A_TURN:.0f} seconds")
        async with engine.connect() as conn:
            kept = (
                await conn.execute(
                    select(func.count()).where(
                        SESSION_TURN.c.session_id == job.session_id,
                        SESSION_TURN.c.meko_turn_seed == job.seed,
                    )
                )
            ).scalar_one()
        if kept:
            return kills
        if process.exitcode == 1:
            raise BreakError(f"the answer to {job.seed} failed by itself, with nothing killing it")


async def one_session(
    context: Any,
    engine: AsyncEngine,
    settings: Settings,
    household_id: uuid.UUID,
    people: dict[str, uuid.UUID],
    session: DemoSession,
    rng: random.Random,
) -> tuple[int, Check]:
    """Session 4 answered by processes that keep dying, and what its answers cost."""
    settings = settings.model_copy(update={"recorded_responses": session.recording})
    here = await start_session(
        engine, None, household_id=household_id, on=session.on, title=session.title
    )
    kills = 0
    for turn in session.turns:
        job = TurnJob(
            settings, here.session_id, turn.message, session.known_at_of(turn), turn.seed,
            people[turn.speaker],
        )  # fmt: skip
        kills += await _killed_on_the_way(context, engine, job, rng)
        if turn.approve is not None:
            async with engine.begin() as conn:
                waiting = (
                    await conn.execute(select(PROPOSAL.c.id).where(PROPOSAL.c.status == "pending"))
                ).scalars()
                await approve(
                    conn, list(waiting), person_id=people[turn.approve.by],
                    decided_at=turn.approve.at,
                )  # fmt: skip
    keys = read_recording(session.recording)
    calls = {t.seed: sum(1 for key in keys if key.startswith(f"{t.seed}/")) for t in session.turns}
    async with engine.connect() as conn:
        return kills, await paid_once(conn, here.session_id, calls)


# --- Everyone at once ----------------------------------------------------------------------------


async def everyone_at_once(
    context: Any,
    engine: AsyncEngine,
    job: Callable[[int], Job],
    report: Report,
    rng: random.Random,
    household_id: uuid.UUID,
) -> dict[str, str]:
    """Keep `report.workers` workers busy until the time is up, killing one or cutting a connection
    every fraction of a second. Returns every fact seen on the way, as it was first seen."""
    count = 0

    def new() -> BaseProcess:
        nonlocal count
        count += 1
        process: BaseProcess = context.Process(target=work, args=(job(count),), daemon=True)
        process.start()
        return process

    seen: dict[str, str] = {}
    crew = [new() for _ in range(report.workers)]
    until = time.time() + report.seconds
    look = 0.0
    while time.time() < until:
        await asyncio.sleep(rng.uniform(0.1, 0.4))
        n = rng.randrange(len(crew))
        if rng.random() < 0.7:
            if crew[n].is_alive():
                crew[n].kill()
                report.kills += 1
                await _gone(crew[n])
        else:
            async with engine.connect() as conn:
                cut = await conn.execute(
                    text(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND pid <> pg_backend_pid() "
                        "AND backend_type = 'client backend' "
                        "AND application_name <> :ours ORDER BY random() LIMIT 1"
                    ),
                    {"ours": PREFIX},
                )
                report.cuts += sum(1 for (done,) in cut if done)
        crew = [p if p.is_alive() else new() for p in crew]
        if time.time() > look:
            look = time.time() + 2
            async with engine.connect() as conn:
                for fact, says in (await fact_content(conn, household_id)).items():
                    seen.setdefault(fact, says)
    for process in crew:
        if not await _gone(process):
            process.kill()  # stuck: what it left is checked like any other death
            report.kills += 1
            await _gone(process)
    return seen


async def try_to_break(
    settings: Settings, *, seconds: int, workers: int, seed: int, keep: bool, say: Say
) -> Report:
    """The whole run. `keep`: leave its database for a look, whatever happened; a run that breaks a
    promise always leaves it."""
    if settings.database_url is None:
        raise BreakError("KAKO_DATABASE_URL is not set: it names the Postgres server to use")
    rng = random.Random(seed)  # noqa: S311 - it picks when to kill, not a secret
    report = Report(datetime.now(UTC), seconds, workers, seed)
    done = False
    async with own_database(
        settings.database_url, keep=lambda: keep or (done and report.broke)
    ) as url:
        say(f"A database of its own: {make_url(url.get_secret_value()).database}")
        await _migrate(url)
        ours = settings.model_copy(
            update={"database_url": url, "meko_off": True, "model_mode": "replay"}
        )
        engine = create_async_engine(
            url.get_secret_value(), connect_args={"server_settings": {"application_name": PREFIX}}
        )
        context = _context()
        try:
            demo = read_demo()
            (session,) = (
                s
                for s in read_sessions(people=frozenset(p.key for p in demo.people))
                if s.title == SESSION
            )
            async with engine.connect() as conn:
                household_id = await load_demo(conn, demo, through=session.known_at)
                await conn.commit()
                by_name = await people(conn, household_id)
            ids = {p.key: by_name[p.display_name.lower()] for p in demo.people}
            say(f"{SESSION}: each answer killed on the way, up to {TURN_KILLS} times")
            report.turn_kills, paid = await one_session(
                context, engine, ours, household_id, ids, session, rng
            )
            say(f"{workers} workers at once for {seconds} seconds")
            with tempfile.TemporaryDirectory(prefix=PREFIX) as folder:
                notes = Path(folder)
                ends = time.time() + seconds

                def job(n: int) -> Job:
                    return Job(
                        url.get_secret_value(), household_id, notes, f"{n:05}",
                        rng.getrandbits(32), ends,
                    )  # fmt: skip

                seen = await everyone_at_once(context, engine, job, report, rng, household_id)
                told = read_notes(notes)
            _count(report, told)
            async with engine.connect() as conn:
                report.checks = (paid, *(await audit(conn, household_id, told, seen)))
            done = True
        finally:
            await engine.dispose()
    return report


def _count(report: Report, told: Told) -> None:
    report.yeses = told.yeses
    report.unanswered = told.unanswered
    report.refused = told.refused
    report.lost_connection = sum(told.cut.values())
    report.deadlocks = told.deadlocks
    report.forgeries = sum(told.forgeries.values())
    report.forged = len(told.forged)
    report.unproven = told.unproven


async def _migrate(url: SecretStr) -> None:
    """Every migration, in a process of its own: Alembic reads the database from the settings."""
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", "from kako.cli import main; raise SystemExit(main(['migrate']))",
        env={**os.environ, "KAKO_DATABASE_URL": url.get_secret_value()},
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    _, problem = await process.communicate()
    if process.returncode:
        raise BreakError(f"the database can't be set up: {problem.decode()[-400:].strip()}")


def render(report: Report) -> str:
    """What was done to Kako, then each promise."""
    lines = [
        f"{report.workers} workers for {report.seconds} seconds (seed {report.seed}): "
        f"{report.kills} killed with SIGKILL, {report.cuts} database connections cut.",
        f"{report.yeses:,} approvals said yes, {report.unanswered} asked for by a worker that died "
        f"before it heard, {report.refused:,} refused, {report.deadlocks} deadlocks.",
        f"{report.forgeries:,} tries to rewrite history in SQL refused by the database, "
        f"{report.forged} let through, {report.unproven} that met a lock or nothing to change.",
        f"{SESSION} answered by processes killed {report.turn_kills} times on the way.",
        "",
    ]
    for c in report.checks:
        mark = "ok " if c.held else "NO " if c.broken else "?? "
        lines.append(f"{mark} {c.promise} ({c.tried:,} checked)")
        lines += [f"     {problem}" for problem in c.broken[:SHOWN]]
        if len(c.broken) > SHOWN:
            lines.append(f"     and {len(c.broken) - SHOWN} more")
    lines += [
        "",
        "Nothing broke."
        if report.held
        else "Kako broke a promise."
        if report.broke
        else "Not tried enough: a promise above had nothing to check. Give it more --seconds.",
    ]
    return "\n".join(lines)
