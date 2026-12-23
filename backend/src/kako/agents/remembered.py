"""What a turn looks up outside Kako, kept in its journal (`agents.journal`): each Meko search, and
the family's lessons for a bill. The next attempt of a turn that stopped reads them as they were.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from typing import Any, cast

from kako.agents.bills import Family
from kako.agents.journal import Journal
from kako.lessons.document import Found, found_from_json, found_to_json
from kako.meko.adapter import Context, KnowledgeHit, Meko, Memory


def context_to_json(context: Context) -> dict[str, Any]:
    return {
        "memories": [asdict(m) for m in context.memories],
        "knowledge": [asdict(k) for k in context.knowledge],
    }


def context_from_json(raw: Mapping[str, Any]) -> Context:
    return Context(
        tuple(Memory(**m) for m in raw["memories"]),
        tuple(KnowledgeHit(**k) for k in raw["knowledge"]),
    )


class _RememberingMeko:
    """Meko, but a search this turn has made already is answered as it was then: Meko ranks as its
    datapack stands, so the same search later may read differently and the brief with it."""

    def __init__(self, meko: Meko, journal: Journal) -> None:
        self._meko = meko
        self._journal = journal

    def __getattr__(self, name: str) -> Any:
        return getattr(self._meko, name)

    async def search_context(
        self, conversation_id: str, query: str, *, agent_id: str, limit: int = 5
    ) -> Context:
        async def ask() -> dict[str, Any]:
            return context_to_json(
                await self._meko.search_context(
                    conversation_id, query, agent_id=agent_id, limit=limit
                )
            )

        asked = {"query": query, "agent": agent_id, "limit": limit}
        return context_from_json(await self._journal.looked_up("meko/context", asked, ask))


def remembering(meko: Meko | None, journal: Journal) -> Meko | None:
    return None if meko is None else cast(Meko, _RememberingMeko(meko, journal))


def remembering_family(family: Family | None, journal: Journal) -> Family | None:
    if family is None:
        return None

    async def find(place: str, bill: str) -> tuple[Found, ...]:
        async def ask() -> list[dict[str, Any]]:
            return [found_to_json(f) for f in await family(place, bill)]

        said = await journal.looked_up("meko/lessons", {"place": place, "bill": bill}, ask)
        return tuple(found_from_json(f) for f in said)

    return find
