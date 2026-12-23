"""Finishing a turn that stopped (docs/architecture.md, "Turns that survive a crash").

`pick_up_turn` takes the next attempt at one, with everything the turn was told so far: the model
calls it finished aren't asked, or paid for, again. If its answer was sealed already, no model is
asked at all. `after_a_crash` does it, when Kako starts, for the turns whose process died.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy.ext.asyncio import AsyncEngine

from kako.agents.ask import (
    SessionError,
    Started,
    attempt_turn,
    check_meko,
    ending,
    keep_sealed,
    load_session,
)
from kako.agents.bills import Family
from kako.agents.kept import TEST_SET_TITLE
from kako.agents.recorded import ChatBackend
from kako.agents.shown import TurnOut, turn_shown
from kako.db.hold import hold
from kako.db.turn_journal import Run, TurnRunError, claim, take_stock, turn_hold
from kako.health import safe_error
from kako.meko.adapter import Meko
from kako.settings import Settings

logger = logging.getLogger(__name__)

# A crash isn't answered with a loop of them: after this many attempts, or this long, Kako waits
# for somebody to ask it to finish.
MOST_ATTEMPTS: Final = 3
STILL_WAITING: Final = timedelta(hours=1)


async def pick_up_turn(
    engine: AsyncEngine,
    meko: Meko | None,
    settings: Settings,
    backend: ChatBackend,
    session: Started,
    seed: str,
    *,
    family: Family | None = None,
) -> TurnOut:
    """Finish the turn `seed` of `session`, and keep it. Refused (`SessionError`) when somebody is
    on it, or it can't be finished."""
    check_meko(meko, session)
    async with hold(engine, turn_hold(session.session_id)) as ours:
        if not ours:
            raise SessionError("Kako is still answering in this session")
        try:
            run = await claim(engine, session.session_id, seed, replays=backend.replays)
        except TurnRunError as exc:
            raise SessionError(str(exc)) from None
        if run.sealed is not None:
            async with ending(engine, run):
                return await keep_sealed(engine, meko, session, run, run.sealed)
        asked = await attempt_turn(engine, meko, settings, backend, session, run, family=family)
    return asked.shown or turn_shown(asked, settings)


@dataclass(frozen=True)
class PickedUp:
    run: Run
    error: str | None  # why it stopped again; None: it is answered


async def _a_household_waits(engine: AsyncEngine, run: Run) -> bool:
    """Not once its session has ended, and not for the agent test set, which is only run again."""
    try:
        session = await load_session(engine, run.session_id)
    except SessionError:
        return False
    return not session.title.startswith(TEST_SET_TITLE)


async def after_a_crash(
    engine: AsyncEngine,
    finish: Callable[[Run], Awaitable[object]],
    *,
    now: datetime,
    replays: bool,
) -> list[PickedUp]:
    """Mark every turn whose process died, and `finish` those somebody is likely still waiting for:
    asked in the last hour, by a Kako that answers the way this one does (a turn of a recorded
    session is never finished by a paid model). One at a time, each at most `MOST_ATTEMPTS` times.
    The others wait for a person."""
    done = []
    for run in await take_stock(engine, now):
        if (
            run.attempt >= MOST_ATTEMPTS
            or now - run.started_at > STILL_WAITING
            or run.recorded_replay != replays
            or not await _a_household_waits(engine, run)
        ):
            continue
        error = None
        try:
            await finish(run)
        except Exception as exc:  # noqa: BLE001 - one turn's failure is its own: it stays stopped
            error = safe_error(exc)
            logger.warning("Couldn't finish turn %s after a crash: %s", run.seed, error)
        done.append(PickedUp(run, error))
    return done
