"""A process that dies at the nth commit of what it is doing, without a process to kill.

Everything a turn leaves behind when it dies is what it had committed, so dying at every commit in
turn covers every moment it could die at. `Crash` refuses that commit and every later one, and the
model answers nothing more, which is what a killed process looks like from outside.
`turn_worker.py` is the real thing, once.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from kako.agents.chat import ChatReply, ChatRequest
from tests.support.models import ScriptedBackend


class Killed(BaseException):
    """The process ends here: nothing after this runs."""


class Crash:
    def __init__(self, at: int | None = None) -> None:
        self.at = at  # None: never, and `commits` counts them
        self.commits = 0
        self.dead = False

    def _commit(self, _: Any) -> None:
        self.commits += 1
        if self.dead or self.commits == self.at:
            self.dead = True
            raise Killed

    @contextmanager
    def of(self, engine: AsyncEngine) -> Iterator[None]:
        event.listen(engine.sync_engine, "commit", self._commit)
        try:
            yield
        finally:
            event.remove(engine.sync_engine, "commit", self._commit)


class DyingBackend(ScriptedBackend):
    """The scripted model, asked by a process that may have died."""

    def __init__(self, script: dict[str, Any], crash: Crash, *, replays: bool = False) -> None:
        super().__init__(script, replays=replays)
        self._crash = crash

    async def chat(self, request: ChatRequest, *, deployment: str, key: str) -> ChatReply:
        if self._crash.dead:
            raise Killed
        return await super().chat(request, deployment=deployment, key=key)
