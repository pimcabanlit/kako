"""A worker to kill in the middle of a turn:

    python -m tests.support.turn_worker <session id> <model call's key>

It answers session 2's question in that session with the scripted model, up to the model call with
that key. There it says so on a line of its own and waits for a reply that never comes, as Kako does
while a model thinks, until the test kills it.
"""

from __future__ import annotations

import asyncio
import sys
import uuid

from kako.agents.ask import MEKO_CALLS, load_session, run_turn
from kako.db.engine import make_engine
from kako.db.meko_log import DbCallLog
from kako.meko.mcp import open_meko
from kako.settings import get_settings
from tests.support.dream_worker import ASKING as ASKING
from tests.support.dream_worker import Waits


async def _work(session_id: uuid.UUID, key: str) -> None:
    from tests.test_agents_turn import SEED, SESSION_2, _session_2_script

    settings = get_settings()
    assert settings.database_url is not None
    engine = make_engine(settings.database_url)
    session = await load_session(engine, session_id)
    async with open_meko(settings, DbCallLog(engine, session_id), max_calls=MEKO_CALLS) as meko:
        await run_turn(
            engine,
            meko,
            settings,
            Waits(_session_2_script(), key),
            session,
            message=SESSION_2,
            known_at=None,
            seed=SEED,
        )


if __name__ == "__main__":
    asyncio.run(_work(uuid.UUID(sys.argv[1]), sys.argv[2]))
