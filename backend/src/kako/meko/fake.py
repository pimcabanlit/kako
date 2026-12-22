"""`FakeMeko`: the Meko adapter in memory, for unit tests. No network.

It keeps conversations, memories and documents, and searches by shared words (a score from 0 to 1),
which is enough to test what Kako does with Meko's answers, not Meko's ranking. Every call goes
through the same quota guard as `McpMeko`, so the call counter is tested on it too.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from kako.meko.adapter import (
    Band,
    Context,
    DatapackMetrics,
    Document,
    Holding,
    KnowledgeHit,
    LoggedSearch,
    Memory,
    Promoted,
    Replay,
    SelfLearningUnavailable,
    Turn,
    check_agent_id,
    check_document,
)
from kako.meko.client import MekoError, MekoToolError
from kako.meko.quota import CallResult, MemoryCallLog, Quota


@dataclass
class _Conversation:
    title: str
    agent_id: str
    turns: list[Turn] = field(default_factory=list)


@dataclass
class _Memory:
    text: str
    metadata: dict[str, Any]
    agent_id: str
    conversation_id: str | None = None


@dataclass
class _Document:
    filename: str
    text: str
    document_id: str


def band_of(score: float | None) -> Band:
    """Meko's bands: high from 0.75, mid from 0.50, low below or with nothing found."""
    if score is None or score < 0.5:
        return "low"
    return "high" if score >= 0.75 else "mid"


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _found(document: _Document) -> str:
    """A document as Meko's search answers it: its name on a line, a Markdown heading on a second
    (without its #), then the rest."""
    name = document.filename.rsplit(".", 1)[0]
    first, _, rest = document.text.partition("\n")
    if document.filename.endswith(".md") and first.startswith("# "):
        return f"Document: {name}\nSection: {first[2:]}\n\n{rest.strip()}"
    return f"Document: {name}\n{document.text}"


def _score(query: str, text: str) -> float:
    asked = _words(query)
    return len(asked & _words(text)) / len(asked) if asked else 0.0


class FakeMeko:
    """The `Meko` interface in memory. `calls` lists each tool called, in order."""

    def __init__(self, quota: Quota | None = None, datapack_id: str | None = None) -> None:
        self.quota = quota or Quota(MemoryCallLog(), "local", 0)
        self.datapack_id = datapack_id
        self.conversations: dict[str, _Conversation] = {}
        self.sessions: dict[str, str] = {}
        self.memories: dict[str, _Memory] = {}
        self.documents: dict[str, _Document] = {}  # by upload key
        self.promoted: dict[str, _Memory] = {}  # collective memory: out of `memories` for good
        self.self_learning = True  # False: like local Meko, no self-learning tools
        self.search_log: dict[str, LoggedSearch] = {}  # each context_search, oldest first
        self.calls: list[str] = []

    @asynccontextmanager
    async def _call(
        self, tool: str, agent_id: str, conversation_id: str | None
    ) -> AsyncIterator[CallResult]:
        """Like McpMeko: the agent id is checked, then the call is counted, then made."""
        check_agent_id(agent_id)
        async with self.quota.call(tool, agent_id) as result:
            self.calls.append(tool)
            if conversation_id is not None and conversation_id not in self.conversations:
                raise MekoToolError(f"{tool} failed: conversation {conversation_id} not found")
            yield result

    async def create_conversation(
        self, *, agent_id: str, title: str, session_key: str | None = None
    ) -> str:
        async with self._call("conversation_create", agent_id, None):
            if session_key is not None and session_key in self.sessions:
                return self.sessions[session_key]
            conversation_id = uuid.uuid4().hex
            self.conversations[conversation_id] = _Conversation(title, agent_id)
            if session_key is not None:
                self.sessions[session_key] = conversation_id
            return conversation_id

    async def add_turn(self, conversation_id: str, turn: Turn, *, agent_id: str) -> str:
        async with self._call("conversation_add_message", agent_id, conversation_id):
            turns = self.conversations[conversation_id].turns
            if turn.seed is None or all(t.seed != turn.seed for t in turns):
                turns.append(turn)
            return hashlib.sha256(
                f"{conversation_id}:{turn.seed or len(turns)}".encode()
            ).hexdigest()

    async def read_turns(self, conversation_id: str, *, agent_id: str) -> list[Turn]:
        async with self._call("conversation_get", agent_id, conversation_id):
            return [replace(t, seed=None) for t in self.conversations[conversation_id].turns]

    async def delete_conversation(self, conversation_id: str, *, agent_id: str) -> None:
        async with self._call("conversation_delete", agent_id, conversation_id):
            if self.conversations[conversation_id].agent_id != agent_id:
                raise MekoToolError("conversation_delete failed: only its creator can delete it")
            del self.conversations[conversation_id]

    async def add_memory(
        self, conversation_id: str, text: str, metadata: dict[str, Any], *, agent_id: str
    ) -> str:
        async with self._call("memory_add", agent_id, conversation_id):
            memory_id = str(uuid.uuid4())
            self.memories[memory_id] = _Memory(text, dict(metadata), agent_id, conversation_id)
            return memory_id

    def _own(self, tool: str, memory_id: str, agent_id: str) -> _Memory:
        memory = self.memories.get(memory_id)
        if memory is None:
            raise MekoToolError(f"{tool} failed: memory {memory_id} not found")
        if memory.agent_id != agent_id:
            raise MekoToolError(f"{tool} failed: only the agent that wrote it can change it")
        return memory

    async def update_memory(
        self, conversation_id: str, memory_id: str, text: str, *, agent_id: str
    ) -> None:
        async with self._call("memory_update", agent_id, conversation_id):
            self._own("memory_update", memory_id, agent_id).text = text

    async def delete_memory(self, conversation_id: str, memory_id: str, *, agent_id: str) -> None:
        async with self._call("memory_delete_by_id", agent_id, conversation_id):
            self._own("memory_delete_by_id", memory_id, agent_id)
            del self.memories[memory_id]

    def _knowledge(self, query: str, limit: int) -> tuple[KnowledgeHit, ...]:
        hits = [
            KnowledgeHit(d.document_id, _found(d), _score(query, d.text))
            for d in self.documents.values()
        ]
        hits += [  # like Meko: a promoted memory is found in the knowledge base, by no document
            KnowledgeHit(None, m.text, _score(query, m.text)) for m in self.promoted.values()
        ]
        hits = [h for h in hits if h.score]
        return tuple(sorted(hits, key=lambda h: -(h.score or 0))[:limit])

    async def search_memories(
        self, conversation_id: str, query: str, *, agent_id: str, limit: int = 20
    ) -> tuple[Memory, ...]:
        _check_limit(limit)
        async with self._call("memory_search", agent_id, conversation_id) as result:
            found = [
                Memory(i, m.text, dict(m.metadata), score, m.agent_id, m.conversation_id)
                for i, m in self.memories.items()
                if m.conversation_id == conversation_id and (score := _score(query, m.text))
            ]
            found.sort(key=lambda m: -(m.score or 0))
            result.result_count = len(found[:limit])
            return tuple(found[:limit])

    async def find_memories(
        self, conversation_id: str, query: str, *, agent_id: str, limit: int = 10
    ) -> tuple[Memory, ...]:
        _check_limit(limit)
        async with self._call("memory_search", agent_id, conversation_id) as result:
            found = [
                Memory(i, m.text, dict(m.metadata), score, m.agent_id, m.conversation_id)
                for i, m in self.memories.items()
                if (score := _score(query, m.text))
            ]
            found.sort(key=lambda m: -(m.score or 0))
            result.result_count = len(found[:limit])
            return tuple(found[:limit])

    async def get_memory(
        self, conversation_id: str, memory_id: str, *, agent_id: str
    ) -> Memory | None:
        async with self._call("memory_get_by_id", agent_id, conversation_id):
            m = self.memories.get(memory_id)
            if m is None:
                return None
            return Memory(memory_id, m.text, dict(m.metadata), None, m.agent_id, m.conversation_id)

    async def promote_memories(
        self, conversation_id: str, memory_ids: list[str], *, agent_id: str
    ) -> tuple[str, ...]:
        if not memory_ids:
            return ()
        async with self._call("memory_promote", agent_id, conversation_id):
            done = []
            for memory_id in memory_ids:
                memory = self.memories.pop(memory_id, None)
                if memory is not None:  # like Meko: one not found is skipped and named
                    self.promoted[memory_id] = memory
                    done.append(memory_id)
            return tuple(done)

    async def promoted_memories(self, conversation_id: str, *, agent_id: str) -> Promoted:
        async with self._call("memory_get_all", agent_id, conversation_id):
            newest = list(self.promoted.items())[::-1][:20]
            return Promoted(
                tuple(
                    Memory(i, m.text, {}, None, m.agent_id, m.conversation_id) for i, m in newest
                ),
                len(self.promoted),
            )

    async def search_context(
        self, conversation_id: str, query: str, *, agent_id: str, limit: int = 5
    ) -> Context:
        _check_limit(limit)
        async with self._call("context_search", agent_id, conversation_id) as result:
            memories = [
                Memory(i, m.text, dict(m.metadata), _score(query, m.text))
                for i, m in self.memories.items()
            ]
            found = tuple(sorted((m for m in memories if m.score), key=lambda m: -(m.score or 0)))
            context = Context(found[:limit], self._knowledge(query, limit))
            result.result_count = len(context.memories) + len(context.knowledge)
            best = self._best(query)
            band = band_of(best)
            reason = (
                None if band == "high" else ("weak_match" if band == "low" else "partial_match")
            )
            log_id = str(uuid.uuid4())
            self.search_log[log_id] = LoggedSearch(
                log_id, query, band, best, reason, None if band == "high" else "coverage"
            )
            return context

    def _best(self, query: str) -> float | None:
        scores = [_score(query, m.text) for m in self.memories.values()]
        scores += [h.score or 0.0 for h in self._knowledge(query, 50)]
        best = max((x for x in scores if x), default=None)
        return round(best, 3) if best is not None else None

    async def logged_searches(
        self, conversation_id: str, *, agent_id: str, band: Literal["low", "mid"]
    ) -> tuple[LoggedSearch, ...]:
        async with self._call("selflearning_query_log", agent_id, conversation_id):
            if not self.self_learning:
                raise SelfLearningUnavailable("this Meko doesn't serve the self-learning tools")
            newest = [e for e in reversed(self.search_log.values()) if e.band == band]
            return tuple(newest[:10])

    async def replay_search(self, conversation_id: str, log_id: str, *, agent_id: str) -> Replay:
        async with self._call("selflearning_verify", agent_id, conversation_id):
            if not self.self_learning:
                raise SelfLearningUnavailable("this Meko doesn't serve the self-learning tools")
            logged = self.search_log.get(log_id)
            if logged is None:
                raise MekoToolError(f"selflearning_verify failed: {log_id} not found")
            after = self._best(logged.query)
            before = logged.score or 0.0
            outcome: Literal["improved", "no_change", "worse"] = (
                "improved"
                if (after or 0.0) > before
                else "worse"
                if (after or 0.0) < before
                else "no_change"
            )
            return Replay(outcome, logged.band, band_of(after), logged.score, after, False, False)

    async def search_knowledge(
        self, conversation_id: str, query: str, *, agent_id: str, limit: int = 5
    ) -> tuple[KnowledgeHit, ...]:
        _check_limit(limit)
        async with self._call("knowledgebase_search", agent_id, conversation_id) as result:
            hits = self._knowledge(query, limit)
            result.result_count = len(hits)
            return hits

    async def upload_document(
        self, conversation_id: str, filename: str, content: bytes, *, agent_id: str
    ) -> Document:
        check_document(filename, content)
        async with self._call("knowledgebase_upload_document", agent_id, conversation_id):
            key = f"{hashlib.sha256(content).hexdigest()}/{filename}"
            if key in self.documents:
                return Document(key, filename, "completed", already_uploaded=True)
            self.documents[key] = _Document(
                filename, content.decode("utf-8", "replace"), str(uuid.uuid4())
            )
            return Document(key, filename, "indexing")

    async def document_status(self, conversation_id: str, key: str, *, agent_id: str) -> Document:
        async with self._call("knowledgebase_document_status", agent_id, conversation_id):
            document = self.documents.get(key)
            if document is None:
                raise MekoToolError(f"knowledgebase_document_status failed: no document {key}")
            # Like Meko: the status names no document id; search hits carry it.
            return Document(key, document.filename, "completed")

    async def delete_document(
        self, conversation_id: str, document_id: str, *, agent_id: str
    ) -> None:
        async with self._call("knowledgebase_delete_document", agent_id, conversation_id):
            key = next((k for k, d in self.documents.items() if d.document_id == document_id), None)
            if key is None:
                raise MekoToolError(f"knowledgebase_delete_document failed: no {document_id}")
            del self.documents[key]

    async def datapack_metrics(
        self, conversation_id: str, *, agent_id: str, days: int = 0
    ) -> DatapackMetrics:
        """What the fake holds, at a token per four characters; every search counted relevant."""
        async with self._call("datapack_metrics", agent_id, conversation_id):
            knowledge = Holding(
                len(self.documents), sum(len(d.text) for d in self.documents.values()) // 4
            )
            memories = Holding(
                len(self.memories) + len(self.promoted),
                sum(len(m.text) for m in (*self.memories.values(), *self.promoted.values())) // 4,
            )
            conversations = Holding(
                len(self.conversations),
                sum(
                    (len(t.input) + len(t.output)) // 4
                    for c in self.conversations.values()
                    for t in c.turns
                ),
            )
            searches = len(self.search_log)
            return DatapackMetrics(
                datapack_id=self.datapack_id,
                datapack_name=None,
                days=days or 90,
                searches=searches,
                context_tokens=knowledge.tokens + memories.tokens + conversations.tokens,
                knowledge=knowledge,
                memories=memories,
                conversations=conversations,
                tokens_sent=None,
                tokens_saved=None,
                saved_pct=None,
                relevance_high=None,
                relevance_mid=None,
                relevance_low=None,
                relevant_pct=None,
            )


def _check_limit(limit: int) -> None:
    if not 1 <= limit <= 50:
        raise MekoError("a search asks for 1 to 50 results")
