"""Lessons to and from the family's shared datapack (docs/data-model.md, "Lessons", L-3 to L-5).

Each household's Kako keeps its own datapack. The shared one holds only lesson documents, written by
code (`document.py`), and it is the only thing two households have in common. `find_lessons` reads
it. `sync_lessons` brings it in line with the household's rows, as Meko upkeep does with memories:

- a lesson approved for sharing is uploaded, and linked;
- a result a person agreed to tell is uploaded, and linked;
- a lesson its owner withdrew: the note is uploaded first, then the lesson's document is deleted, so
  a run that stops in between leaves the note behind, which is enough for everyone else;
- a lesson somebody else shared is looked up, and once its owner has withdrawn it, it is withdrawn
  here too, with every plan and decision that used it named.

A document is only ever read back through `document.read`, which refuses anything Kako wouldn't have
written itself. Meko decides who may write there; Kako doesn't sign what it writes, so a person with
access could write a lesson of their own, withdraw another's, or add a result. The first still needs
a yes and is worked out by the engine, the second only makes a lesson stop counting, and the third
is why a result is a count of what people said, never a chance.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, cast

from sqlalchemy import Table, delete, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kako.db.hold import hold
from kako.db.lesson_store import read_lessons, withdrawn_by_owner
from kako.db.meko_log import DbCallLog
from kako.db.models import MekoLink, Proposal
from kako.db.moment import write_moment
from kako.facts.proposals import parse_promote
from kako.health import safe_error
from kako.lessons.document import (
    Doc,
    Found,
    LessonDoc,
    ResultDoc,
    WithdrawnDoc,
    filename,
    for_bill,
    gather,
    read,
    write,
)
from kako.lessons.kept import Event, Kept, Relied
from kako.lessons.model import BILL_WORDS
from kako.meko.adapter import KnowledgeHit, Meko
from kako.meko.client import MekoCallLimitError, MekoError, MekoToolError, is_not_found
from kako.meko.quota import MekoQuotaError
from kako.settings import Settings

PROPOSAL = cast(Table, Proposal.__table__)
MEKO_LINK = cast(Table, MekoLink.__table__)
AGENT: Final = "kako:lessons"
SEARCH_LIMIT: Final = 10
MAX_CALLS: Final = 60  # Meko calls one run makes at most
FIND_CALLS: Final = 4  # a conversation and three searches


class LessonsOff(Exception):
    """No shared datapack is set, so nothing is shared and nothing is found."""


@dataclass
class LessonReport:
    shared: int = 0  # lessons put in the shared datapack
    told: int = 0  # results put there
    withdrawn: int = 0  # the household's own, taken back from it
    ended: list[tuple[Kept, tuple[Relied, ...]]] = field(default_factory=list)
    # ^ others' lessons found withdrawn, each with what used it here
    waiting: int = 0  # left for the next run
    busy: bool = False  # another run held the household
    problems: list[str] = field(default_factory=list)


def shared_settings(settings: Settings) -> Settings:
    """The same Meko, on the shared datapack."""
    shared = settings.meko_shared_datapack_id
    if shared is None:
        raise LessonsOff(
            "No shared datapack is set (KAKO_MEKO_SHARED_DATAPACK_ID): lessons stay in this "
            "household."
        )
    if shared == settings.meko_datapack_id:
        raise LessonsOff(
            "The shared datapack is the household's own (KAKO_MEKO_SHARED_DATAPACK_ID and "
            "KAKO_MEKO_DATAPACK_ID are the same): lessons need one of their own, so nothing else "
            "of the household's is ever in it."
        )
    return settings.model_copy(update={"meko_datapack_id": shared})


@asynccontextmanager
async def open_shared(
    engine: AsyncEngine, settings: Settings, *, max_calls: int
) -> AsyncIterator[Meko]:
    """The shared datapack, every call counted in `meko_call`."""
    from kako.meko.mcp import open_meko

    shared = shared_settings(settings)
    async with open_meko(shared, DbCallLog(engine), max_calls=max_calls) as meko:
        yield meko


# --- Finding -------------------------------------------------------------------------------------


async def _conversation(meko: Meko, household_id: uuid.UUID) -> str:
    return await meko.create_conversation(
        agent_id=AGENT, title="Lessons", session_key=f"kako-lessons-{household_id}"
    )


async def _search(meko: Meko, conversation_id: str, query: str) -> tuple[KnowledgeHit, ...]:
    return await meko.search_knowledge(conversation_id, query, agent_id=AGENT, limit=SEARCH_LIMIT)


def _docs(hits: Iterable[KnowledgeHit]) -> list[Doc]:
    return [doc for hit in hits if (doc := read(hit.text)) is not None]


def heading(doc: Doc) -> str:
    """A document's own first line, which is what a search for it asks."""
    return write(doc).split("\n", 1)[0].removeprefix("# ")


async def find_lessons(
    meko: Meko, household_id: uuid.UUID, place: str, bill: str
) -> tuple[Found, ...]:
    """L-4: the shared lessons for this kind of bill at this place that still count, with how each
    went for others. A search returns what reads alike and never says "nothing fits", so code keeps
    only those whose own fields say this place and this bill. Withdrawals and results are each
    looked for by themselves, so a long list of lessons can't push one out of sight."""
    about = f"{BILL_WORDS[bill]} at {place}"
    conversation_id = await _conversation(meko, household_id)
    docs: list[Doc] = []
    for words in ("A way to pay", "Withdrawn: a way to pay", "How a lesson went:"):
        docs += _docs(await _search(meko, conversation_id, f"{words} {about}"))
    return for_bill(gather(docs), place, bill)


def family_lessons(
    engine: AsyncEngine,
    open_shared: Callable[[DbCallLog, int], AbstractAsyncContextManager[Meko | None]],
    household_id: uuid.UUID,
    session_id: uuid.UUID | None = None,
) -> Callable[[str, str], Awaitable[tuple[Found, ...]]]:
    """What a turn asks when someone brings up a bill (`agents.bills`): the family's lessons for a
    kind of bill at a place, its Meko calls counted under the session."""

    async def find(place: str, bill: str) -> tuple[Found, ...]:
        try:
            async with open_shared(DbCallLog(engine, session_id), FIND_CALLS) as meko:
                return () if meko is None else await find_lessons(meko, household_id, place, bill)
        except LessonsOff as exc:
            raise MekoError(str(exc)) from None

    return find


# --- Keeping the shared datapack in line ---------------------------------------------------------


async def _approved_to_share(conn: AsyncConnection, household_id: uuid.UUID) -> set[uuid.UUID]:
    rows = await conn.execute(
        select(PROPOSAL.c.payload).where(
            PROPOSAL.c.household_id == household_id,
            PROPOSAL.c.kind == "promote",
            PROPOSAL.c.status == "approved",
        )
    )
    named = [parse_promote(payload) for payload in rows.scalars()]
    return {row_id for target, row_id in named if target == "lesson"}


async def _links(conn: AsyncConnection, table: str) -> dict[uuid.UUID, str]:
    rows = await conn.execute(
        select(MEKO_LINK.c.kako_id, MEKO_LINK.c.meko_id).where(MEKO_LINK.c.kako_table == table)
    )
    return {r.kako_id: r.meko_id for r in rows}


def _result(kept: Kept, event: Event) -> ResultDoc:
    return ResultDoc(
        lesson=kept.lesson.ref,
        report=event.id,
        place=kept.lesson.place,
        bill=kept.lesson.bill,
        outcome="held" if event.kind == "held" else "failed",
        on=event.on,
    )


@dataclass(frozen=True)
class Owed:
    """One thing the shared datapack doesn't say yet."""

    kind: str  # share, tell, withdraw, check
    kept: Kept
    event: Event | None = None
    key: str | None = None  # the shared document's, to take it back


async def lessons_owed(conn: AsyncConnection, household_id: uuid.UUID) -> list[Owed]:
    """What the household owes the shared datapack, withdrawals first, and the lessons of others to
    look up."""
    approved = await _approved_to_share(conn, household_id)
    lessons, events = await _links(conn, "lesson"), await _links(conn, "lesson_event")
    take_back, share, tell, look = [], [], [], []
    for kept in await read_lessons(conn, household_id):
        key = lessons.get(kept.id)
        gone = next((e for e in kept.events if e.kind == "withdrawn"), None)
        if gone is not None:
            # Approved is enough, linked or not: a run may have stopped right after its upload.
            if kept.own and kept.id in approved and gone.id not in events:
                take_back.append(Owed("withdraw", kept, gone, key))
            continue
        # L-3: only while its last test passed. It may have been tried again since the yes.
        holds = kept.test is not None and kept.test.passed is True
        if kept.own and key is None and kept.id in approved and holds:
            share.append(Owed("share", kept))
        if not kept.own or (kept.id in approved and (key is not None or holds)):
            tell += [
                Owed("tell", kept, e)
                for e in kept.events
                if e.kind in ("held", "failed") and e.tell_others and e.id not in events
            ]
        if not kept.own:
            look.append(Owed("check", kept))
    return [*take_back, *share, *tell, *look]


# The Meko calls one item can make at most: taking a lesson back uploads the note, asks whether the
# document is still there, searches for it and deletes it.
CALLS: Final = {"withdraw": 4, "share": 1, "tell": 1, "check": 1}


async def sync_lessons(
    engine: AsyncEngine, meko: Meko, household_id: uuid.UUID, *, now: datetime
) -> LessonReport:
    """Bring the shared datapack in line with the household's lessons, and learn which of the
    others' were withdrawn. One run a household at a time; what a run leaves, the next picks up."""
    report = LessonReport()
    async with hold(engine, f"lessons of household {household_id}") as ours:
        if not ours:
            report.busy = True
            return report
        async with engine.connect() as conn:
            owed = await lessons_owed(conn, household_id)
        if not owed:
            return report
        try:
            conversation_id = await _conversation(meko, household_id)
        except (MekoQuotaError, MekoCallLimitError):
            report.waiting = len(owed)
            return report
        left = MAX_CALLS - 1
        for n, item in enumerate(owed):
            if CALLS[item.kind] > left:
                report.waiting = len(owed) - n
                return report
            left -= CALLS[item.kind]
            try:
                await _carry_out(engine, meko, household_id, conversation_id, item, now, report)
            except (MekoQuotaError, MekoCallLimitError):
                report.waiting = len(owed) - n
                return report
            except MekoError as exc:
                report.problems.append(
                    f"{item.kind}: the lesson about {item.kept.lesson.about}: {safe_error(exc)}"
                )
    return report


async def _upload(meko: Meko, conversation_id: str, doc: Doc) -> str:
    text = write(doc)
    if read(text) != doc:  # it would be read by no one
        raise MekoError("its document doesn't read back the same, so it isn't shared")
    document = await meko.upload_document(
        conversation_id, filename(doc), text.encode("utf-8"), agent_id=AGENT
    )
    return document.key


async def _carry_out(
    engine: AsyncEngine,
    meko: Meko,
    household_id: uuid.UUID,
    conversation_id: str,
    item: Owed,
    now: datetime,
    report: LessonReport,
) -> None:
    kept, event = item.kept, item.event
    if item.kind == "share":
        key = await _upload(meko, conversation_id, kept.as_document())
        await _link(engine, "lesson", kept.id, key, now)
        report.shared += 1
    elif item.kind == "tell" and event is not None:
        key = await _upload(meko, conversation_id, _result(kept, event))
        await _link(engine, "lesson_event", event.id, key, now)
        report.told += 1
    elif item.kind == "withdraw" and event is not None:
        lesson = kept.lesson
        note = WithdrawnDoc(lesson.ref, lesson.place, lesson.bill, event.on)
        key = await _upload(meko, conversation_id, note)
        await _take_back(meko, conversation_id, kept.as_document(), item.key)
        async with engine.begin() as conn:
            await conn.execute(delete(MEKO_LINK).where(*_is("lesson", kept.id)))
            await conn.execute(MEKO_LINK.insert().values(_row("lesson_event", event.id, key, now)))
        report.withdrawn += 1
    elif item.kind == "check":
        await _look_up(engine, meko, household_id, conversation_id, kept, report)


async def _take_back(meko: Meko, conversation_id: str, doc: LessonDoc, key: str | None) -> None:
    """Delete the lesson's document. Meko deletes by a document id that only a search result
    carries, and its key says whether the document is still there. With no key, it was shared only
    if a run stopped right after the upload."""
    if key is not None:
        try:
            await meko.document_status(conversation_id, key, agent_id=AGENT)
        except MekoToolError as exc:
            if is_not_found(exc):
                return  # an earlier run deleted it, then stopped
            raise
    hits = await _search(meko, conversation_id, heading(doc))
    ids = {h.document_id for h in hits if h.document_id and _is_lesson(h.text, doc)}
    if ids:
        await meko.delete_document(conversation_id, min(ids), agent_id=AGENT)
    elif key is not None:
        raise MekoError(
            "Meko's search didn't show the shared document, so it couldn't be deleted yet; its "
            "withdrawal is there for everyone to read"
        )


def _is_lesson(text: str, doc: LessonDoc) -> bool:
    found = read(text)
    return isinstance(found, LessonDoc) and found == doc


async def _look_up(
    engine: AsyncEngine,
    meko: Meko,
    household_id: uuid.UUID,
    conversation_id: str,
    kept: Kept,
    report: LessonReport,
) -> None:
    """Whether the person who shared a lesson has taken it back since."""
    lesson = kept.lesson
    query = heading(WithdrawnDoc(lesson.ref, lesson.place, lesson.bill, lesson.learned_on))
    gone = [
        doc.on
        for doc in _docs(await _search(meko, conversation_id, query))
        if isinstance(doc, WithdrawnDoc) and doc.lesson == lesson.ref
    ]
    if not gone:
        return
    async with engine.begin() as conn:
        now = await write_moment(conn, household_id)
        relied = await withdrawn_by_owner(conn, household_id, kept.id, on=min(gone), now=now)
    report.ended.append((kept, relied))


def _row(table: str, row_id: uuid.UUID, key: str, now: datetime) -> dict[str, Any]:
    return {
        "kako_table": table,
        "kako_id": row_id,
        "meko_kind": "document",
        "meko_id": key,
        "created_at": now,
        "agent_id": AGENT,
        "text": None,
    }


def _is(table: str, row_id: uuid.UUID) -> tuple[Any, ...]:
    return MEKO_LINK.c.kako_table == table, MEKO_LINK.c.kako_id == row_id


async def _link(
    engine: AsyncEngine, table: str, row_id: uuid.UUID, key: str, now: datetime
) -> None:
    async with engine.begin() as conn:
        await conn.execute(MEKO_LINK.insert().values(_row(table, row_id, key, now)))


async def sync_with(
    engine: AsyncEngine, settings: Settings, household_id: uuid.UUID, *, now: datetime
) -> LessonReport:
    """`sync_lessons` on the configured shared datapack."""
    async with open_shared(engine, settings, max_calls=MAX_CALLS) as meko:
        return await sync_lessons(engine, meko, household_id, now=now)


__all__ = [
    "AGENT",
    "FIND_CALLS",
    "MAX_CALLS",
    "LessonReport",
    "LessonsOff",
    "family_lessons",
    "find_lessons",
    "lessons_owed",
    "open_shared",
    "shared_settings",
    "sync_lessons",
    "sync_with",
]
