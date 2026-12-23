"""What an unfinished turn has been told already, so its next attempt asks only for the rest.

A turn takes minutes and several paid model calls, and the process it runs in can die at any moment.
Everything a turn hears from outside is therefore written down as it comes: each model reply, each
Meko search, the family's lessons. The next attempt runs the same code from the top. What it asks
again word for word is answered from the journal; anything else goes out.

"Word for word" is the whole rule. A reply is found by its call's key *and* the SHA-256 of the
request, so a reply is never put to a question it didn't answer: if a fact was approved while the
turn was down, the brief differs, and the models are asked afresh.

The journal is written in this order, so that no money goes unseen: a model call before it is sent
(`asked`, with the most it could cost), then its reply together with its `llm_call` row
(`settled`). A call that was out when the process died has no reply. It may have been billed, so the
next attempt logs it at its worst case before it asks again.

`kako.db.turn_journal.DbTurnJournal` keeps it in Postgres; `MemoryJournal` here is for tests.
"""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol, cast

from kako.agents.chat import CallAgent, ChatReply, canonical_json
from kako.agents.spend import LlmCallRecord

Ask = Callable[[], Awaitable[Any]]


@dataclass(frozen=True)
class AskedCall:
    """A model call about to be sent, and the most it could use."""

    key: str
    request_sha256: str
    agent: CallAgent
    deployment: str
    worst_tokens: int
    worst_cost_usd: Decimal  # nothing for a replay
    asked_at: datetime


class CallJournal(Protocol):
    """What the model manager needs of a turn's journal."""

    def finished(self, key: str, request_sha256: str) -> ChatReply | None:
        """The reply this very request got in an earlier attempt, if it got one."""
        ...

    async def asked(self, call: AskedCall) -> None:
        """Written before the request is sent."""
        ...

    async def settled(
        self, call: AskedCall, record: LlmCallRecord, reply: ChatReply | None
    ) -> None:
        """The call's `llm_call` row, and its reply (None: it failed), in one transaction."""
        ...


class Journal(CallJournal, Protocol):
    """A turn's whole journal: its model calls, and what it looked up outside Kako."""

    @property
    def reused(self) -> int:
        """Model calls this attempt was answered from the journal."""
        ...

    async def looked_up(self, what: str, asked: Mapping[str, Any], ask: Ask) -> Any:
        """What `ask` answers (plain JSON), kept under `what` and the arguments it was `asked`
        with, or what it answered an earlier attempt."""
        ...


def digest_of(asked: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(dict(asked)).encode()).hexdigest()


class MemoryJournal:
    """A journal in memory, for unit tests. `next_attempt` is what a new process would read."""

    def __init__(self, replies: Mapping[tuple[str, str], Any] | None = None) -> None:
        self.replies: dict[tuple[str, str], Any] = dict(replies or {})
        self.out: dict[tuple[str, str], AskedCall] = {}  # asked, with no reply yet
        self.records: list[LlmCallRecord] = []
        self.reused = 0

    def finished(self, key: str, request_sha256: str) -> ChatReply | None:
        reply = self.replies.get((key, request_sha256))
        if reply is None:
            return None
        self.reused += 1
        return cast(ChatReply, reply)

    async def asked(self, call: AskedCall) -> None:
        self.out[(call.key, call.request_sha256)] = call

    async def settled(
        self, call: AskedCall, record: LlmCallRecord, reply: ChatReply | None
    ) -> None:
        self.records.append(record)
        del self.out[(call.key, call.request_sha256)]
        if reply is not None:
            self.replies[(call.key, call.request_sha256)] = reply

    async def looked_up(self, what: str, asked: Mapping[str, Any], ask: Ask) -> Any:
        at = (what, digest_of(asked))
        if at not in self.replies:
            self.replies[at] = await ask()
        return self.replies[at]

    def next_attempt(self) -> MemoryJournal:
        return MemoryJournal(self.replies)
