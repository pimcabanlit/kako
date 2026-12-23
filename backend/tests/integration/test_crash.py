"""Turns that survive a crash (docs/architecture.md): Phase 5c, task 6's done-when.

A turn is killed at every commit it makes, one after another, and picked up each time: the answer is
the one it would have given, no model call that had finished is asked again, and everything the
answer writes is there once. Then once for real: a worker process is killed while a model thinks,
and Kako finishes the answer when it starts. The rest is who may finish what, and when.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kako.agents.ask import Asked, SessionError, Started, run_turn, start_session
from kako.agents.chat import ChatReply, ChatRequest, ModelError
from kako.agents.pick_up import after_a_crash, pick_up_turn
from kako.agents.recorded import RecordedCall, write_recording
from kako.agents.shown import TurnOut
from kako.api.app import create_app
from kako.api.sessions import Services
from kako.db.hold import hold
from kako.db.meko_log import DbCallLog
from kako.db.proposal_store import Evidence, approve, propose
from kako.db.turn_journal import (
    BEGAN_LIVE,
    BEGAN_RECORDED,
    DIED,
    OVERTAKEN,
    Run,
    begin,
    turn_hold,
)
from kako.demo.files import read_demo
from kako.demo.load import load_demo
from kako.facts.proposals import idempotency_key, life_event_payload
from kako.meko.adapter import Meko
from kako.meko.fake import FakeMeko
from kako.meko.mcp import open_meko
from kako.settings import Settings, get_settings
from tests.conftest import MakeSettings
from tests.integration.test_session_api import _probes
from tests.support.crash import Crash, DyingBackend, Killed
from tests.support.dream_worker import ASKING
from tests.support.models import ScriptedBackend
from tests.test_agents_turn import SEED, SESSION_2
from tests.test_agents_turn import _session_2_script as script

pytestmark = pytest.mark.integration

MANILA = timezone(timedelta(hours=8))
SEP_15 = date(2026, 9, 15)
CALLS = set(script())  # session 2's six model calls, by key
LAST = f"{SEED}/orchestrator/2"
ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\b[0-9a-f]{32,64}\b")


@dataclass
class Home:
    """The demo household on the day of session 2, with a Meko in memory."""

    engine: AsyncEngine
    settings: Settings
    meko: FakeMeko
    household_id: uuid.UUID

    async def session(self, title: str = "Session 2") -> Started:
        return await start_session(
            self.engine, self.meko, household_id=self.household_id, on=SEP_15, title=title
        )

    async def ask(
        self,
        session: Started,
        backend: ScriptedBackend,
        *,
        seed: str = SEED,
        message: str = SESSION_2,
    ) -> Asked:
        return await run_turn(
            self.engine,
            self.meko if session.in_meko else None,
            self.settings,
            backend,
            session,
            message=message,
            known_at=None,
            seed=seed,
        )

    async def pick_up(
        self, session: Started, backend: ScriptedBackend, seed: str = SEED
    ) -> TurnOut:
        return await pick_up_turn(self.engine, self.meko, self.settings, backend, session, seed)

    async def rows(self, sql: str, session: Started, **params: Any) -> list[tuple[Any, ...]]:
        async with self.engine.connect() as conn:
            found = await conn.execute(text(sql), {"s": session.session_id, **params})
            return [tuple(r) for r in found]

    async def one(self, sql: str, session: Started, **params: Any) -> Any:
        [(value,)] = await self.rows(sql, session, **params)
        return value

    async def run(self, session: Started, seed: str = SEED) -> tuple[Any, ...] | None:
        """The turn's row: status, attempt, reused, whether its answer is sealed, and why."""
        found = await self.rows(
            "SELECT status, attempt, reused, sealed IS NOT NULL, why FROM turn_run "
            "WHERE session_id = :s AND meko_turn_seed = :t",
            session,
            t=seed,
        )
        return found[0] if found else None

    async def told(self, session: Started) -> tuple[set[str], set[str]]:
        """The model calls the turn holds a reply to, and those that were out."""
        rows = await self.rows(
            "SELECT c.call_key, c.reply IS NOT NULL FROM turn_call c "
            "JOIN turn_run r ON r.id = c.turn_run_id "
            "WHERE r.session_id = :s AND c.kind = 'model'",
            session,
        )
        return {k for k, replied in rows if replied}, {k for k, replied in rows if not replied}

    async def written(self, session: Started) -> dict[str, int]:
        """What the household, or a later turn, would read of the answer, counted."""
        counts = {
            "plan": "SELECT count(*) FROM plan WHERE session_id = :s",
            "recommendation": "SELECT count(*) FROM recommendation r JOIN plan p "
            "ON p.id = r.plan_id WHERE p.session_id = :s",
            "source": "SELECT count(*) FROM recommendation_source x JOIN recommendation r "
            "ON r.id = x.recommendation_id JOIN plan p ON p.id = r.plan_id "
            "WHERE p.session_id = :s",
            "reconciliation": "SELECT count(*) FROM reconciliation r JOIN plan p "
            "ON p.id = r.plan_id WHERE p.session_id = :s",
            "what-if": "SELECT count(DISTINCT calc_run_id) FROM agent_step WHERE session_id = :s",
            "number_check": "SELECT count(*) FROM number_check WHERE session_id = :s",
            "session_turn": "SELECT count(*) FROM session_turn WHERE session_id = :s",
            "turn_context": "SELECT count(*) FROM turn_context WHERE session_id = :s",
        }
        return {name: await self.one(sql, session) for name, sql in counts.items()}

    async def total(self) -> dict[str, int]:
        """The tables an answer writes that don't name its session, counted whole."""
        async with self.engine.connect() as conn:
            return {
                table: (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()  # noqa: S608
                for table in ("calc_run", "scenario", "scenario_override", "figure", "proposal")
            }

    def in_meko(self, session: Started) -> int:
        return len(self.meko.conversations[session.conversation_id].turns)


@pytest.fixture
async def home(migrated: AsyncEngine, make_settings: MakeSettings) -> Home:
    async with migrated.connect() as conn:
        household_id = await load_demo(
            conn, read_demo(), through=datetime(2026, 9, 15, 9, tzinfo=MANILA)
        )
        await conn.commit()
    settings = make_settings(
        model_strong="kako-strong", model_fast="kako-fast", daily_spend_cap_usd="50"
    )
    return Home(migrated, settings, FakeMeko(), household_id)


def _said(shown: TurnOut) -> dict[str, Any]:
    """An answer as the household reads it: without its ids, its plan's number and its cost."""
    raw = shown.model_dump(mode="json")
    del raw["cost"]
    raw["plan"].pop("version", None)
    said: dict[str, Any] = json.loads(ID.sub("<id>", json.dumps(raw)))
    return said


async def test_killed_at_every_commit_a_turn_is_finished_once_and_never_paid_twice(
    home: Home,
) -> None:
    counting = Crash()
    whole = await home.session("Never killed")
    before = await home.total()
    with counting.of(home.engine):
        asked = await home.ask(whole, ScriptedBackend(script()))
    assert asked.shown is not None
    answer, everything = _said(asked.shown), await home.written(whole)
    assert everything["plan"] == everything["session_turn"] == home.in_meko(whole) == 1
    after = await home.total()
    one = {table: after[table] - before[table] for table in after}
    assert one["scenario"] == 4  # each what-if, and the specialists' asks together
    assert counting.commits > 2 * len(CALLS)  # each model call is written before and after

    seen = set()
    for at in range(1, counting.commits + 1):
        crash = Crash(at)
        session = await home.session(f"Killed at commit {at}")
        first = DyingBackend(script(), crash)
        with crash.of(home.engine), pytest.raises(Killed):
            await home.ask(session, first)
        where = f"killed at commit {at} of {counting.commits}"

        run = await home.run(session)
        if run is None:  # it hadn't begun: nothing asked, nothing spent, nothing to finish
            assert (at, first.requests) == (1, []), where
            assert await home.total() == after, where
            seen.add("before it began")
            continue
        assert run[:2] == ("running", 1), where  # a dead process writes no end
        sealed = run[3]
        finished, out = await home.told(session)
        written = await home.written(session)
        if sealed:  # all of the answer, or nothing of it
            assert {**written, "session_turn": 1, "turn_context": 1} == everything, where
            assert (finished, out) == (set(), set()), where
        else:
            assert not any(written.values()), where
            assert finished | out <= CALLS, where
        seen.add("sealed" if sealed else f"{len(finished)} finished")

        # The next process: its model would fail the test if it were asked for a finished call.
        rest = {k: v for k, v in script().items() if k not in finished and not sealed}
        second = ScriptedBackend(rest)
        shown = await home.pick_up(session, second)
        assert sorted(second.keys()) == sorted(rest), where
        assert _said(shown) == answer, where
        assert (shown.cost.attempts, shown.cost.reused_calls) == (
            (1, 0) if sealed else (2, len(finished))
        ), where
        assert await home.written(session) == everything, where
        after = {table: after[table] + one[table] for table in after}
        assert await home.total() == after, where
        assert home.in_meko(session) == 1, where
        assert await home.run(session) == (
            "kept", 2, 0 if sealed else len(finished), False, None
        ), where  # fmt: skip
        assert await home.told(session) == (set(), set()), where

        # Paid for once each, and what was out when it died counted at the most it could cost.
        spent = await home.rows(
            "SELECT outcome, count(*), min(cost_usd) FROM llm_call WHERE session_id = :s "
            "GROUP BY outcome ORDER BY outcome",
            session,
        )
        assert [(o, n) for o, n, _ in spent] == [
            *([("error", len(out))] if out else []),
            ("ok", len(CALLS)),
        ], where
        assert all(cost > Decimal(0) for _, _, cost in spent), where
        if out:
            seen.add("a call was out")
    # The kill reached every kind of moment.
    assert seen >= {"before it began", "a call was out", "sealed"}
    assert seen >= {f"{n} finished" for n in (0, 1, 5, 6)}


async def test_a_killed_worker_and_kako_finishes_when_it_starts(
    migrated: AsyncEngine,
    test_database_url: str,
    test_meko_url: str,
    make_settings: MakeSettings,
) -> None:
    """The real thing: a process, `kill -9`, Postgres, Meko, and Kako starting again."""
    async with migrated.connect() as conn:
        household_id = await load_demo(
            conn, read_demo(), through=datetime(2026, 9, 15, 9, tzinfo=MANILA)
        )
        await conn.commit()
    settings = make_settings(
        meko_mcp_url=test_meko_url, model_strong="kako-strong", model_fast="kako-fast"
    )
    async with open_meko(settings, DbCallLog(migrated), max_calls=1) as meko:
        session = await start_session(
            migrated, meko, household_id=household_id, on=SEP_15, title="Session 2"
        )
    home = Home(migrated, settings, FakeMeko(), household_id)
    asked: list[ScriptedBackend] = []

    def backend() -> ScriptedBackend:  # only the reply that never came
        asked.append(ScriptedBackend({LAST: script()[LAST]}))
        return asked[-1]

    @asynccontextmanager
    async def adapter(log: DbCallLog, max_calls: int) -> AsyncIterator[Meko | None]:
        async with open_meko(settings, log, max_calls=max_calls) as opened:
            yield opened

    path = f"/api/v1/sessions/{session.session_id}/turns"
    async with httpx.AsyncClient(timeout=30) as http:
        services = Services(settings, migrated, adapter, backend, http, asyncio.Lock())

        @asynccontextmanager
        async def kako(*, starting: bool) -> AsyncIterator[httpx.AsyncClient]:
            """Kako's API: `starting` as a new process does, which looks for unfinished turns."""
            app = create_app(settings, probes=None if starting else _probes(), services=services)
            app.state.services = services
            transport = httpx.ASGITransport(app=app)
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as api,
            ):
                yield api

        worker = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "tests.support.turn_worker", str(session.session_id), LAST,
            stdout=asyncio.subprocess.PIPE,
            cwd=Path(__file__).parents[2],
            env={
                "PATH": os.environ.get("PATH", ""),
                "HOME": os.environ.get("HOME", ""),
                "KAKO_DATABASE_URL": test_database_url,
                "MEKO_MCP_URL": test_meko_url,
                "KAKO_MODEL_STRONG": "kako-strong",
                "KAKO_MODEL_FAST": "kako-fast",
            },
        )  # fmt: skip
        try:
            assert worker.stdout is not None
            line = await asyncio.wait_for(worker.stdout.readline(), timeout=30)
            assert line.decode().strip() == ASKING
            async with kako(starting=False) as api:
                # Another process answers it now: its steps show here, and it is that one's alone.
                live = (await api.get(path)).json()
                assert live["running"]["message"] == SESSION_2
                assert {s["agent"] for s in live["running"]["steps"]} == {
                    "orchestrator", "debt", "savings"
                }  # fmt: skip
                busy = await api.post(f"{path}/{SEED}/finish")
                assert (busy.status_code, busy.json()["detail"]) == (
                    409,
                    "Kako is still answering in this session",
                )
        finally:
            worker.kill()  # SIGKILL: it can't clean up
            await worker.wait()

        async with kako(starting=False) as api:
            for _ in range(50):  # as soon as Postgres sees its connection gone
                left = (await api.get(path)).json()
                if left["stopped"]:
                    break
                await asyncio.sleep(0.1)
            assert left["running"] is None
            assert left["stopped"]["why"] == DIED
            assert left["stopped"]["finished_calls"] == 5
            assert left["turns"] == []
            assert not any(b.requests for b in asked)

        async with kako(starting=True) as api:  # nobody asks: Kako does it by itself
            for _ in range(100):
                after = (await api.get(path)).json()
                if after["turns"]:
                    break
                await asyncio.sleep(0.1)
        [turn] = after["turns"]
        assert (after["running"], after["stopped"]) == (None, None)

    try:
        # One reply bought, five kept.
        assert [b.keys() for b in asked if b.requests] == [[LAST]]
        assert [o["label"] for o in turn["answer"]["options"]] == [
            "A: all extra on the card", "B: split",
        ]  # fmt: skip
        cost = turn["answer"]["cost"]
        assert (cost["attempts"], cost["reused_calls"], cost["model_calls"]) == (2, 5, 7)
        assert [s["seq"] for s in turn["steps"]] == list(range(1, len(turn["steps"]) + 1))
        assert await home.rows(
            "SELECT outcome, count(*) FROM llm_call WHERE session_id = :s GROUP BY 1 ORDER BY 1",
            session,
        ) == [("error", 1), ("ok", 6)]
        # Meko was searched once for the brief, and holds the turn once.
        searches = await home.rows(
            "SELECT tool, count(*) FROM meko_call WHERE session_id = :s GROUP BY 1 ORDER BY 1",
            session,
        )
        assert ("context_search", 1) in searches
        async with open_meko(settings, DbCallLog(migrated)) as meko:
            [kept] = await meko.read_turns(session.conversation_id, agent_id="kako:orchestrator")
        assert (kept.input, kept.output) == (SESSION_2, turn["answer"]["reply"])
    finally:
        async with open_meko(settings, DbCallLog(migrated)) as meko:
            await meko.delete_conversation(session.conversation_id, agent_id="kako:orchestrator")


async def _exec(engine: AsyncEngine, sql: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(text(sql))


async def test_a_worker_taken_for_dead_writes_nothing_when_it_wakes(home: Home) -> None:
    """Its connection to Postgres drops while the model thinks, another worker finishes the turn,
    and then the first one's reply comes."""
    session = await home.session()
    second: list[TurnOut] = []

    class CutOff(ScriptedBackend):
        async def chat(self, request: ChatRequest, *, deployment: str, key: str) -> ChatReply:
            if key == LAST and not second:
                await _exec(
                    home.engine,
                    "SELECT pg_terminate_backend(pid, 5000) FROM pg_locks "
                    "WHERE locktype = 'advisory' AND pid <> pg_backend_pid() AND database = "
                    "(SELECT oid FROM pg_database WHERE datname = current_database())",
                )
                second.append(await home.pick_up(session, ScriptedBackend({LAST: script()[LAST]})))
            return await super().chat(request, deployment=deployment, key=key)

    with pytest.raises(SessionError, match="Another attempt at this answer took over"):
        await home.ask(session, CutOff(script()))
    assert await home.run(session) == ("kept", 2, 5, False, None)
    assert (await home.written(session))["plan"] == 1
    assert await home.told(session) == (set(), set())
    assert home.in_meko(session) == 1
    # Its own last reply was real money, so it is logged beside the worst case it was charged.
    assert await home.rows(
        "SELECT outcome, count(*) FROM llm_call WHERE session_id = :s GROUP BY 1 ORDER BY 1",
        session,
    ) == [("error", 1), ("ok", 7)]


async def test_a_worker_taken_for_dead_asks_no_model_when_it_wakes(home: Home) -> None:
    """As above, but it wakes with more calls to make: it buys none of them."""
    session = await home.session()
    second: list[TurnOut] = []

    class CutOff(ScriptedBackend):
        async def chat(self, request: ChatRequest, *, deployment: str, key: str) -> ChatReply:
            if not second:
                await _exec(
                    home.engine,
                    "SELECT pg_terminate_backend(pid, 5000) FROM pg_locks "
                    "WHERE locktype = 'advisory' AND pid <> pg_backend_pid() AND database = "
                    "(SELECT oid FROM pg_database WHERE datname = current_database())",
                )
                second.append(await home.pick_up(session, ScriptedBackend(script())))
            return await super().chat(request, deployment=deployment, key=key)

    first = CutOff(script())
    with pytest.raises(SessionError, match="Another attempt at this answer took over"):
        await home.ask(session, first)
    assert first.keys() == [f"{SEED}/orchestrator/1"]  # the one it was waiting for, and no more
    assert await home.told(session) == (set(), set())
    assert (await home.written(session))["plan"] == 1


async def test_an_outage_stops_a_turn_and_it_is_finished_through_the_api(
    home: Home, make_settings: MakeSettings
) -> None:
    down = ModelError("InternalServerError: 503 overloaded")
    backends = [
        ScriptedBackend({**script(), LAST: down}),
        ScriptedBackend({LAST: down}),
        ScriptedBackend({LAST: script()[LAST]}),
    ]
    waiting = [*backends, ScriptedBackend({}), ScriptedBackend({})]

    @asynccontextmanager
    async def adapter(log: DbCallLog, max_calls: int) -> AsyncIterator[Meko | None]:
        yield home.meko

    async with httpx.AsyncClient() as http:
        services = Services(
            home.settings, home.engine, adapter, lambda: waiting.pop(0), http, asyncio.Lock()
        )
        app = create_app(home.settings, probes=_probes(), services=services)
        app.state.services = services
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as api:
            started = await api.post(
                "/api/v1/sessions", json={"title": "The card", "household_date": "2026-09-15"}
            )
            path = f"/api/v1/sessions/{started.json()['id']}/turns"
            first = await api.post(path, json={"message": SESSION_2, "seed": SEED})
            left = (await api.get(path)).json()["stopped"]
            again = await api.post(f"{path}/{SEED}/finish")
            done = await api.post(f"{path}/{SEED}/finish")
            after = (await api.get(path)).json()
            twice = await api.post(f"{path}/{SEED}/finish")
            never = await api.post(f"{path}/t9/finish")

    assert (first.status_code, again.status_code) == (502, 502)
    assert "503 overloaded" in first.json()["detail"]
    assert left["seed"] == SEED
    assert "503 overloaded" in left["why"]
    assert (left["finished_calls"], left["can_finish"]) == (5, True)
    assert done.status_code == 200, done.text
    assert (done.json()["cost"]["attempts"], done.json()["cost"]["reused_calls"]) == (3, 5)
    assert [b.keys() for b in backends[1:]] == [[LAST], [LAST]]
    assert after["stopped"] is None
    assert [t["answer"] for t in after["turns"]] == [done.json()]
    assert (twice.status_code, twice.json()["detail"]) == (409, "this turn is answered already")
    assert never.status_code == 409


async def test_a_turn_that_failed_is_never_offered_again(
    home: Home, make_settings: MakeSettings
) -> None:
    """Over its own token budget, the same turn would only stop there again."""
    small = make_settings(
        model_strong="kako-strong", model_fast="kako-fast", turn_token_budget=5_000
    )
    tight = Home(home.engine, small, home.meko, home.household_id)
    session = await tight.session()
    with pytest.raises(ModelError, match="token budget"):
        await tight.ask(session, ScriptedBackend(script()))
    run = await tight.run(session)
    assert run is not None
    assert (run[0], run[3]) == ("failed", False)
    assert "token budget" in run[4]
    assert await tight.told(session) == (set(), set())  # its notes are gone
    with pytest.raises(SessionError, match=r"can't be finished: send the message again"):
        await tight.pick_up(session, ScriptedBackend(script()))
    # The session goes on: the next message is a turn of its own.
    asked = await home.ask(session, _as("t2"), seed="t2")
    assert asked.shown is not None


def _as(seed: str) -> ScriptedBackend:
    """Session 2's replies, for a turn with another seed."""
    return ScriptedBackend({k.replace(SEED, seed, 1): v for k, v in script().items()})


async def _killed(home: Home, session: Started, never: str, *, replays: bool = False) -> None:
    """A turn whose process dies while the model call `never` is out."""
    crash = Crash()

    class Dies(DyingBackend):
        async def chat(self, request: ChatRequest, *, deployment: str, key: str) -> ChatReply:
            if key == never:
                crash.dead = True
            return await super().chat(request, deployment=deployment, key=key)

    with crash.of(home.engine), pytest.raises(Killed):
        await home.ask(session, Dies(script(), crash, replays=replays))


async def test_a_new_message_overtakes_a_turn_that_stopped(home: Home) -> None:
    session = await home.session()
    await _killed(home, session, LAST)
    asked = await home.ask(session, _as("t2"), seed="t2")
    assert asked.shown is not None
    assert asked.shown.cost.reused_calls == 0
    assert await home.run(session) == ("failed", 1, 0, False, OVERTAKEN)
    assert await home.told(session) == (set(), set())
    lost = await home.rows(
        "SELECT agent, cost_usd > 0, output_tokens > 0 FROM llm_call "
        "WHERE session_id = :s AND outcome = 'error' AND meko_turn_seed = :t",
        session,
        t=SEED,
    )
    assert lost == [("orchestrator", True, True)]  # the call that was out is still counted
    with pytest.raises(SessionError, match="Another message was sent"):
        await home.pick_up(session, ScriptedBackend(script()))


async def test_a_turn_is_finished_only_the_way_it_was_begun(home: Home) -> None:
    """Begun on live models, a recording can't finish it and lose what was paid for; begun from a
    recording, live models can't finish it and start spending. Refused before anything changes."""
    for replays, why in ((False, BEGAN_LIVE), (True, BEGAN_RECORDED)):
        session = await home.session()
        await _killed(home, session, LAST, replays=replays)
        before = (await home.run(session), await home.told(session))
        assert before == (("running", 1, 0, False, None), (CALLS - {LAST}, {LAST}))
        other = ScriptedBackend(script(), replays=not replays)
        with pytest.raises(SessionError) as refused:
            await home.pick_up(session, other)
        assert str(refused.value) == why
        assert other.requests == []
        assert (await home.run(session), await home.told(session)) == before
        # The way it was begun, it is finished with its one missing call.
        last = ScriptedBackend({LAST: script()[LAST]}, replays=replays)
        shown = await home.pick_up(session, last)
        assert (last.keys(), shown.cost.reused_calls) == ([LAST], 5)


async def test_a_sealed_answer_is_kept_by_either_kako(home: Home) -> None:
    """It asks no model, so it neither spends nor needs a recording."""
    counting = Crash()
    whole = await home.session()
    with counting.of(home.engine):
        await home.ask(whole, ScriptedBackend(script()))
    session, crash = await home.session(), Crash(counting.commits)
    with crash.of(home.engine), pytest.raises(Killed):
        await home.ask(session, DyingBackend(script(), crash))
    assert (await home.run(session) or ())[3] is True
    shown = await home.pick_up(session, ScriptedBackend({}, replays=True))
    assert [o.label for o in shown.options] == ["A: all extra on the card", "B: split"]
    assert (await home.run(session) or ())[0] == "kept"


async def test_an_answer_decided_before_the_crash_is_kept_before_the_next_turn(home: Home) -> None:
    counting = Crash()
    whole, session = await home.session(), await home.session()
    with counting.of(home.engine):
        await home.ask(whole, ScriptedBackend(script()))
    crash = Crash(counting.commits)  # its last commit: Meko was told, the household wasn't shown
    with crash.of(home.engine), pytest.raises(Killed):
        await home.ask(session, DyingBackend(script(), crash))
    assert (await home.run(session) or ())[3] is True
    assert home.in_meko(session) == 1

    backend = _as("t2")
    await home.ask(session, backend, seed="t2", message="And if we wait a month?")
    turns = await home.rows(
        "SELECT meko_turn_seed FROM session_turn WHERE session_id = :s ORDER BY created_at",
        session,
    )
    assert turns == [(SEED,), ("t2",)]
    assert home.in_meko(session) == 2
    # The next turn's agents read it as part of the conversation.
    (_, _, request) = backend.requests[0]
    assert any(SESSION_2 in m.content for m in request.messages)


async def test_a_fact_approved_while_a_turn_was_down_means_the_models_are_asked_again(
    home: Home,
) -> None:
    session = await home.session()
    await _killed(home, session, LAST)
    finished, _ = await home.told(session)
    assert len(finished) == 5
    async with home.engine.begin() as conn:
        jun = (
            await conn.execute(text("SELECT id FROM person WHERE display_name = 'Jun'"))
        ).scalar_one()
        done = await propose(
            conn,
            household_id=home.household_id,
            kind="life_event",
            payload=life_event_payload(
                event_id=uuid.uuid4(),
                kind="other",
                description="Lia starts at a new school",
                occurs_on=SEP_15,
                source_ref="a call",
            ),
            explanation="Jun said so",
            idempotency_key=idempotency_key("a-call", "life_event", "school"),
            evidence=[Evidence("turn", "a call", "Lia starts at a new school today.", jun)],
            today=SEP_15,
            created_at=datetime.now(UTC),
        )
        await approve(conn, [done.proposal_id], person_id=jun, decided_at=datetime.now(UTC))
    backend = ScriptedBackend(script())
    shown = await home.pick_up(session, backend)
    assert set(backend.keys()) == CALLS  # none of the old replies answered this brief
    assert shown.cost.reused_calls == 0
    assert "Lia starts at a new school" in backend.requests[0][2].messages[-1].content


async def test_which_turns_kako_finishes_by_itself(home: Home) -> None:
    now = datetime.now(UTC)
    finished: list[str] = []

    async def finish(run: Run) -> None:
        finished.append(run.seed)
        if run.seed == "unlucky":
            raise ModelError("503")

    async def left(seed: str, **values: Any) -> Started:
        session = await home.session(values.get("title", seed))
        await begin(
            home.engine,
            session_id=session.session_id,
            seed=seed,
            said_by=None,
            message=SESSION_2,
            known_at=None,
            architecture="specialists",
            recorded_replay=values.get("recorded", False),
            now=now - values.get("ago", timedelta(minutes=2)),
        )
        if "attempt" in values:
            async with home.engine.begin() as conn:
                await conn.execute(
                    text("UPDATE turn_run SET attempt = :a WHERE session_id = :s"),
                    {"a": values["attempt"], "s": session.session_id},
                )
        return session

    await left("unlucky", ago=timedelta(minutes=5))
    await left("just-now")
    old = await left("yesterday", ago=timedelta(days=1))
    await left("recorded", recorded=True)
    await left("tried-often", attempt=3)
    await left("q01", title="Agent test set")
    ended = await left("ended")
    async with home.engine.begin() as conn:
        await conn.execute(
            text("UPDATE session SET ended_at = now() WHERE id = :s"), {"s": ended.session_id}
        )
    busy = await left("another-process")
    async with hold(home.engine, turn_hold(busy.session_id)) as ours:
        assert ours
        done = await after_a_crash(home.engine, finish, now=now, replays=False)
    # Asked just now, by a Kako that pays for its models as this one does; the oldest first.
    assert finished == ["unlucky", "just-now"]
    assert [(p.run.seed, p.error) for p in done] == [
        ("unlucky", "ModelError: 503"),
        ("just-now", None),
    ]
    # The others are marked stopped, and wait for a person; the one being answered is left alone.
    assert await home.run(old, "yesterday") == ("stopped", 1, 0, False, DIED)
    assert (await home.run(busy, "another-process") or ())[0] == "running"
    # Marked once: the next start leaves them to whoever asks for them.
    finished.clear()
    again = await after_a_crash(home.engine, finish, now=now, replays=True)
    assert [p.run.seed for p in again] == []


async def test_the_commands_list_a_stopped_turn_and_finish_it(
    home: Home,
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    from kako.cli import main

    session = await start_session(
        home.engine, None, household_id=home.household_id, on=SEP_15, title="Session 2"
    )
    await _killed(home, session, LAST, replays=True)
    recording = tmp_path / "the-last-reply.json"
    write_recording(recording, {LAST: RecordedCall(LAST, "", script()[LAST])})
    for name, value in {
        "KAKO_DATABASE_URL": test_database_url,
        "KAKO_MODEL_MODE": "replay",
        "KAKO_RECORDED_RESPONSES": str(recording),
        "KAKO_REPLAY_STRICT": "false",
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()

    async with hold(home.engine, turn_hold(session.session_id)) as ours:  # somebody is on it
        assert ours
        assert await asyncio.to_thread(main, ["turns", "finish"]) == 0
        assert "Kako is answering it now." in capsys.readouterr().out
    assert await asyncio.to_thread(main, ["turns", "list"]) == 0
    listed = capsys.readouterr().out
    assert f"Stopped: {DIED}\n  5 finished model calls won't be asked again." in listed
    assert f"kako turns finish --session {session.session_id}" in listed

    assert await asyncio.to_thread(main, ["turns", "finish"]) == 0
    done = capsys.readouterr().out
    assert "B: split: Card paid off in 17 months" in done
    assert "Answered at attempt 2: 5 finished model calls weren't asked again." in done
    assert await asyncio.to_thread(main, ["turns", "list"]) == 0
    assert capsys.readouterr().out.strip() == "No turn is waiting."
    get_settings.cache_clear()
