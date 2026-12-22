"""A dreaming worker to kill: `python -m tests.support.dream_worker <run id> <model call's key>`.

It runs one dreaming run with the scripted model of `test_dreaming.py`, up to the model call with
that key. There it says so on a line of its own and waits for a reply that never comes, as a worker
does while a model thinks, until the test kills it.
"""

from __future__ import annotations

import asyncio
import sys
import uuid

from kako.agents.chat import ChatReply, ChatRequest
from kako.db.engine import make_engine
from kako.db.meko_log import DbCallLog
from kako.dreaming.job import MEKO_CALLS, run_dream
from kako.meko.mcp import open_meko
from kako.settings import get_settings
from tests.support.models import ScriptedBackend

ASKING = "asking"


class Waits(ScriptedBackend):
    """The scripted model, except that it never answers one call."""

    def __init__(self, script: dict[str, ChatReply], never: str) -> None:
        super().__init__(dict(script))
        self._never = never

    async def chat(self, request: ChatRequest, *, deployment: str, key: str) -> ChatReply:
        if key == self._never:
            print(ASKING, flush=True)
            await asyncio.Event().wait()
        return await super().chat(request, deployment=deployment, key=key)


async def _work(run_id: uuid.UUID, key: str) -> None:
    from tests.integration.test_dreaming import ENDED, script

    settings = get_settings()
    assert settings.database_url is not None
    engine = make_engine(settings.database_url)
    async with open_meko(settings, DbCallLog(engine), max_calls=MEKO_CALLS) as meko:
        await run_dream(engine, meko, settings, Waits(script(), key), run_id, now=ENDED)


if __name__ == "__main__":
    asyncio.run(_work(uuid.UUID(sys.argv[1]), sys.argv[2]))
