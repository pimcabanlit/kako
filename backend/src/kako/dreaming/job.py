"""The dreaming job (docs/architecture.md, "How dreaming works"): one `dream_run` per ended session.

Ending a session queues its run (`end_session`); `run_dream` does it:

1. **Read** the session's turns from Meko (only the turns Kako kept for this session, with their
   seed, date and speaker), the household's facts and life events (and those waiting for a yes).
2. **Extract** claims: the one model step (`extract.py`).
3. **Check in code and classify** (`classify.py`): same, new, replace, retract or conflict.
4. **Propose** what is new as pending proposals with `dream_run_id`, the quote as evidence (who said
   it, in which turn) and the idempotency key of the turn it was said in. A proposal the session
   already made from the same words is **already**: dreaming never proposes it twice.
   Then **habits**: when the household has made a choice no run has read, two AI steps look for a
   habit across all its choices and code counts (`seek.py`, `habits.py`, `habit_store.py`).
   And **changed plans**: for each option the household changed before accepting it, one AI step
   reads its words for a rule code listed (`read_change.py`, `rule_store.py`).
5. **Candidates.** The memories Meko extracted from the session on its own are shown to extraction
   as noted memories; each settles to waiting or delete (`candidates.py`), kept in the run's
   counts, and `memories.py` carries it out in Meko and `meko_link` (V-14).
6. **Real months.** Code sets the household's real months beside what Kako held for them and
   proposes a new number where they are the better guide (`months.py`). No model is asked.

The run is done once: a done run does nothing again; a failed one may run again, and what it
proposed the first time is found under its keys. One worker runs it at a time, holding a Postgres
lock that goes when the worker does (`db/hold.py`): a run whose worker was killed partway still says
`running`, with nobody holding it, and the next worker takes it up. Each start raises `attempt`, and
only the latest one may propose anything or write how the run ended (`_still_ours`). A new attempt
asks the model again, which may answer otherwise: what the run proposed already stands, and only
what is new to it is added (`MadeBefore`).

The model and the household's words never change a fact: a person approves each proposal
(`db.proposal_store.approve`).
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import Any, Final, Self, cast

from sqlalchemy import Table, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kako.agents.ask import AGENT as CONVERSATION_AGENT
from kako.agents.ask import LOCAL_PREFIX
from kako.agents.chat import ModelError
from kako.agents.model_manager import ModelManager
from kako.agents.present import Refs
from kako.agents.recorded import ChatBackend
from kako.agents.turn import StepLog, short
from kako.db.agent_steps import DbStepLog
from kako.db.fact_store import load_entities, load_facts
from kako.db.hold import held, hold
from kako.db.llm_log import DbLlmLog
from kako.db.models import DreamRun, Household, LifeEvent, Person, Proposal, Session
from kako.db.moment import read_moment, write_moment
from kako.db.proposal_store import Evidence, ProposalError, propose
from kako.dreaming.candidates import MAX_NOTED, Candidate, Noted, Settled, noted_memories, settle
from kako.dreaming.claims import SaidTurn
from kako.dreaming.classify import PROPOSING, Finding, Known, classify
from kako.dreaming.classify import Proposal as Proposing
from kako.dreaming.extract import DreamInputs, Extraction, extract, said_turns
from kako.dreaming.habit_store import (
    HabitLook,
    choices_to_read,
    doubt_habits,
    habits_to_read_again,
    look_json,
    propose_habits,
    with_doubts,
)
from kako.dreaming.months import propose_from_months
from kako.dreaming.promotion import propose_promotions
from kako.dreaming.read_change import read_change
from kako.dreaming.rule_store import (
    ChangeOutcome,
    ChangesLook,
    changed_plan,
    changes_json,
    changes_to_read,
    doubt_rules,
    price_of,
    propose_rule,
)
from kako.dreaming.seek import read_again, seek_habits
from kako.facts.evidence import text_unquoted
from kako.facts.proposals import PayloadError, idempotency_key, parse_life_event
from kako.facts.snapshot import take_snapshot
from kako.health import safe_error
from kako.meko.adapter import Meko
from kako.settings import Settings

DREAM_RUN = cast(Table, DreamRun.__table__)
SESSION = cast(Table, Session.__table__)
HOUSEHOLD = cast(Table, Household.__table__)
PERSON = cast(Table, Person.__table__)
PROPOSAL = cast(Table, Proposal.__table__)
LIFE_EVENT = cast(Table, LifeEvent.__table__)
MAX_LISTED: Final = 40  # findings kept in a run's counts
AGENT: Final = "kako:dreaming"
QUERY_CHARS: Final = 2_000  # the household's words, as the search for the session's memories
# Meko calls for one run and its settling: the turns, the memories, a delete for each.
MEKO_CALLS: Final = 2 + MAX_NOTED


class DreamError(Exception):
    """The run can't be done as asked (no such session, a session still open, no conversation)."""


@dataclass(frozen=True)
class Attempt:
    """One start of a run, by the worker that holds it."""

    run_id: uuid.UUID
    number: int  # `dream_run.attempt`

    @property
    def lost(self) -> str:
        return (
            f"attempt {self.number} lost its hold on the run and a later one took it up: that one "
            "says what the run proposed and how it ended"
        )


@dataclass(frozen=True)
class Outcome:
    """One finding as the run reports it, with the proposals it made."""

    finding: Finding
    outcome: str  # the finding's, or `already` (the session proposed it) or `refused`
    reason: str
    proposal_ids: tuple[uuid.UUID, ...] = ()


@dataclass(frozen=True)
class DreamReport:
    dream_run_id: uuid.UUID
    session_id: uuid.UUID
    status: str  # done, failed, or the run's status when there was nothing to do
    ran: bool  # False: the run was done already (or running elsewhere), nothing was done
    outcomes: tuple[Outcome, ...] = ()
    model_calls: int = 0
    error: str | None = None
    candidates: tuple[Candidate, ...] = ()
    promotions: tuple[uuid.UUID, ...] = ()  # promote proposals made
    from_months: tuple[uuid.UUID, ...] = ()  # numbers its real months are the better guide to
    habits: HabitLook | None = None  # None: there was nothing new to look at
    changes: ChangesLook | None = None  # the plans they changed; None: no new one
    attempt: int = 0  # which start of the run this was: past 1, an earlier one failed or died

    @property
    def proposed(self) -> tuple[uuid.UUID, ...]:
        """Every proposal the run made: from the session's words, the habits in the
        household's choices, the plans it changed, promotions, and what its real months say."""
        looked = self.habits.outcomes if self.habits is not None else ()
        habits = tuple(h.proposal_id for h in looked if h.proposal_id is not None)
        said = tuple(i for o in self.outcomes for i in o.proposal_ids)
        changed = self.changes.outcomes if self.changes is not None else ()
        rules = tuple(c.proposal_id for c in changed if c.proposal_id is not None)
        return said + habits + rules + self.promotions + self.from_months


async def end_session(engine: AsyncEngine, session_id: uuid.UUID, at: datetime) -> uuid.UUID:
    """End a session (once) and queue its dreaming run (once): the run's id."""
    if at.tzinfo is None:
        raise DreamError("the end time must carry its time zone")
    async with engine.begin() as conn:
        row = (
            await conn.execute(
                select(SESSION.c.id, SESSION.c.ended_at)
                .where(SESSION.c.id == session_id)
                .with_for_update()
            )
        ).first()
        if row is None:
            raise DreamError("no such session")
        if row.ended_at is None:
            await conn.execute(
                update(SESSION).where(SESSION.c.id == session_id).values(ended_at=at)
            )
        await conn.execute(
            insert(DREAM_RUN)
            .values(id=uuid.uuid4(), session_id=session_id, status="queued")
            .on_conflict_do_nothing(index_elements=["session_id"])
        )
        run_id = (
            await conn.execute(select(DREAM_RUN.c.id).where(DREAM_RUN.c.session_id == session_id))
        ).scalar_one()
    return cast(uuid.UUID, run_id)


def _hold_name(run_id: uuid.UUID) -> str:
    return f"kako:dream_run:{run_id}"


async def queued_runs(engine: AsyncEngine) -> list[uuid.UUID]:
    """The runs waiting, oldest session first: queued, failed (to try again), or running with
    nobody holding them, whose worker died."""
    async with engine.connect() as conn:
        rows = list(
            await conn.execute(
                select(DREAM_RUN.c.id, DREAM_RUN.c.status)
                .join(SESSION, SESSION.c.id == DREAM_RUN.c.session_id)
                .where(DREAM_RUN.c.status != "done")
                .order_by(SESSION.c.ended_at, DREAM_RUN.c.id)
            )
        )
        busy = await held(conn, [_hold_name(r.id) for r in rows if r.status == "running"])
        return [r.id for r in rows if _hold_name(r.id) not in busy]


async def _claim_run(engine: AsyncEngine, run_id: uuid.UUID, at: datetime) -> Any:
    """Start the run's next attempt, unless it is done (None). Only while holding the run: one
    that says it is running then has no worker."""
    async with engine.begin() as conn:
        row = (
            await conn.execute(
                update(DREAM_RUN)
                .where(DREAM_RUN.c.id == run_id, DREAM_RUN.c.status != "done")
                .values(
                    status="running",
                    started_at=at,
                    finished_at=None,
                    attempt=DREAM_RUN.c.attempt + 1,
                )
                .returning(DREAM_RUN.c.session_id, DREAM_RUN.c.attempt)
            )
        ).first()
        return row


async def _still_ours(conn: AsyncConnection, attempt: Attempt) -> None:
    """Refuse to write for a run a later attempt has taken up. The row stays locked until the
    transaction ends, so none can start in the middle of it."""
    latest = (
        await conn.execute(
            select(DREAM_RUN.c.attempt)
            .where(DREAM_RUN.c.id == attempt.run_id)
            .with_for_update(read=True)
        )
    ).scalar_one()
    if latest != attempt.number:
        raise DreamError(attempt.lost)


async def _finish(
    engine: AsyncEngine,
    attempt: Attempt,
    status: str,
    at: datetime,
    counts: dict[str, Any],
) -> bool:
    """Write how this attempt ended; False, writing nothing, once a later one has started."""
    async with engine.begin() as conn:
        row = (
            await conn.execute(
                update(DREAM_RUN)
                .where(DREAM_RUN.c.id == attempt.run_id, DREAM_RUN.c.attempt == attempt.number)
                .values(status=status, finished_at=at, counts=counts)
                .returning(DREAM_RUN.c.id)
            )
        ).first()
        return row is not None


@dataclass(frozen=True)
class DreamSession:
    id: uuid.UUID
    household_id: uuid.UUID
    household_name: str
    conversation_id: str
    on: date
    datapack_id: str | None


async def read_session(conn: AsyncConnection, session_id: uuid.UUID) -> DreamSession:
    row = (
        await conn.execute(
            select(
                SESSION.c.id,
                SESSION.c.household_id,
                SESSION.c.meko_conversation_id,
                SESSION.c.household_date,
                SESSION.c.ended_at,
                HOUSEHOLD.c.name,
                HOUSEHOLD.c.meko_datapack_id,
            )
            .join(HOUSEHOLD, HOUSEHOLD.c.id == SESSION.c.household_id)
            .where(SESSION.c.id == session_id)
        )
    ).first()
    if row is None:
        raise DreamError("no such session")
    if row.ended_at is None:
        raise DreamError("the session hasn't ended: dreaming runs after it")
    return DreamSession(
        row.id,
        row.household_id,
        row.name,
        row.meko_conversation_id,
        row.household_date,
        row.meko_datapack_id,
    )


async def people(conn: AsyncConnection, household_id: uuid.UUID) -> list[Any]:
    rows = await conn.execute(
        select(PERSON.c.id, PERSON.c.display_name, PERSON.c.role)
        .where(PERSON.c.household_id == household_id)
        .order_by(PERSON.c.role, PERSON.c.display_name)
    )
    return list(rows)


async def household_known(
    conn: AsyncConnection, household_id: uuid.UUID, known_at: datetime | None
) -> tuple[Known, tuple[tuple[str, date, str], ...]]:
    """What Kako holds as known at `known_at`, as classification compares with it, and the life
    events it has (kind, day, description) for the brief. Life events waiting for a yes count, so
    a fact names the one the session already proposed."""
    facts = tuple(await load_facts(conn, household_id))
    entities = await load_entities(conn, household_id)
    refs = Refs.of(entities)
    events_query = select(
        LIFE_EVENT.c.id, LIFE_EVENT.c.kind, LIFE_EVENT.c.occurs_on, LIFE_EVENT.c.description
    ).where(LIFE_EVENT.c.household_id == household_id)
    pending_query = select(PROPOSAL.c.payload).where(
        PROPOSAL.c.household_id == household_id,
        PROPOSAL.c.kind == "life_event",
        PROPOSAL.c.status == "pending",
    )
    if known_at is not None:
        events_query = events_query.where(LIFE_EVENT.c.recorded_at <= known_at)
        pending_query = pending_query.where(PROPOSAL.c.created_at <= known_at)
    events = list(await conn.execute(events_query))
    pending = [parse_life_event(r.payload) for r in await conn.execute(pending_query)]
    known = Known(
        household_id,
        facts,
        {refs.by_id[e.id]: e for e in entities},
        (
            *((e.id, e.kind, e.occurs_on) for e in events),
            *((p.id, p.kind, p.occurs_on) for p in pending),
        ),
        known_at,
    )
    return known, tuple((e.kind, e.occurs_on, e.description) for e in events)


async def session_turns(
    meko: Meko, session: DreamSession, names: dict[uuid.UUID, str]
) -> list[SaidTurn]:
    """The household's turns Kako kept for this session, in order: a message with no seed, or
    one that names another session, isn't one of them."""
    if session.conversation_id.startswith(LOCAL_PREFIX):
        raise DreamError("the session has no Meko conversation to read its turns from")
    if session.datapack_id is not None and meko.datapack_id != session.datapack_id:
        raise DreamError("Meko isn't on this household's datapack")
    turns = []
    # Meko answers conversation_get only to the agent that created the conversation (the
    # orchestrator, tested on local Meko 1.20261116.0); dreaming's own writes use its own id.
    for turn in await meko.read_turns(session.conversation_id, agent_id=CONVERSATION_AGENT):
        meta = turn.metadata
        seed = meta.get("kako_turn")
        if not isinstance(seed, str) or meta.get("kako_session_id") != str(session.id):
            continue
        person: uuid.UUID | None = None
        try:
            person = uuid.UUID(str(meta["kako_said_by"])) if "kako_said_by" in meta else None
        except ValueError:
            person = None
        if person not in names:
            person = None
        try:
            on = date.fromisoformat(str(meta.get("kako_household_date")))
        except ValueError:
            on = session.on
        turns.append(SaidTurn(seed, turn.input, on, person, names.get(person) if person else None))
    return turns


def memory_query(turns: Sequence[SaidTurn]) -> str:
    """What finds the session's memories: the household's own words (Meko extracts from them)."""
    return " ".join(t.text for t in turns)[:QUERY_CHARS]


async def session_noted(
    meko: Meko, conversation_id: str, turns: Sequence[SaidTurn]
) -> tuple[Noted, ...]:
    """The memories Meko extracted from the session on its own (one search), as candidates."""
    if not turns:
        return ()
    found = await meko.search_memories(conversation_id, memory_query(turns), agent_id=AGENT)
    return noted_memories(found, conversation_id)


async def dream_over(
    manager: ModelManager,
    steps: StepLog,
    *,
    session_id: uuid.UUID | None,
    inputs: DreamInputs,
    known: Known,
) -> tuple[Extraction, list[Finding]]:
    """Extraction and the checks over some turns: the claims and what dreaming makes of them.
    The run's model calls are keyed `dream:<first turn's seed>/extract/<n>`, so a recording
    replays on any database."""
    if not inputs.turns:
        return Extraction((), 0), []
    turn = manager.turn(f"dream:{inputs.turns[0].seed}", session_id=session_id, steps=steps)
    extraction = await extract(manager, turn, inputs)
    if extraction.claims is None:
        return extraction, []
    return extraction, classify(extraction.claims, inputs.turns, known, new_id=uuid.uuid4)


async def _existing(conn: AsyncConnection, keys: Sequence[str]) -> set[str]:
    """Which of these keys a proposal has already."""
    if not keys:
        return set()
    rows = await conn.execute(
        select(PROPOSAL.c.idempotency_key).where(PROPOSAL.c.idempotency_key.in_(list(keys)))
    )
    return set(rows.scalars())


def _about(key: str) -> str:
    """What a proposal is about, whichever turn it was said in: its key without the source."""
    return key.partition("|")[2]


@dataclass(frozen=True)
class MadeBefore:
    """What earlier attempts at this run proposed from the session's words."""

    about: dict[str, uuid.UUID]  # each proposal by what it is about (`_about`)
    events: dict[uuid.UUID, tuple[uuid.UUID, Proposing]]  # by the life event's id

    @classmethod
    async def read(cls, conn: AsyncConnection, attempt: Attempt, session_id: uuid.UUID) -> Self:
        rows = await conn.execute(
            select(
                PROPOSAL.c.id, PROPOSAL.c.kind, PROPOSAL.c.payload, PROPOSAL.c.idempotency_key
            ).where(
                PROPOSAL.c.dream_run_id == attempt.run_id,
                PROPOSAL.c.idempotency_key.startswith(f"{session_id}:", autoescape=True),
            )
        )
        about: dict[str, uuid.UUID] = {}
        events: dict[uuid.UUID, tuple[uuid.UUID, Proposing]] = {}
        for r in rows:
            about[_about(r.idempotency_key)] = r.id
            if r.kind == "life_event":
                event = parse_life_event(r.payload)
                shown = f"Life event ({event.kind}): {event.description}"
                target = r.idempotency_key.rpartition("|")[2]
                events[event.id] = (r.id, Proposing(r.kind, r.payload, target, shown))
        return cls(about, events)

    def event(self, f: Finding) -> Outcome | None:
        """A life event Kako has only because this run proposed it, once: still this run's."""
        if f.outcome != "same" or f.proposals or f.life_event_id is None:
            return None
        proposal_id, proposal = self.events.pop(f.life_event_id, (None, None))
        if proposal_id is None or proposal is None:
            return None
        finding = replace(f, outcome="new", reason="", proposals=(proposal,))
        return Outcome(finding, "new", "", (proposal_id,))


def _noted_evidence(noted: Sequence[Noted], f: Finding) -> list[Evidence]:
    """The noted memories a claim names, as evidence the household sees (never a quote for
    V-09), when they hold no number the claim's quote doesn't."""
    if f.turn is None:
        return []
    return [
        Evidence("extracted_memory", n.memory_id, n.text)
        for n in noted
        if not text_unquoted(n.text, [f.quote], today=f.turn.said_on)
    ]


async def _propose(
    engine: AsyncEngine,
    session: DreamSession,
    attempt: Attempt,
    findings: list[Finding],
    now: datetime | None,
    named: dict[int, list[Noted]] | None = None,
) -> list[Outcome]:
    """Each claim's proposals in one transaction (a life event with its facts, a retraction with
    the value that takes its place), checked again by the store. Refused: reported, never
    dropped. What an earlier attempt proposed is reported as this run's, never made again."""
    outcomes: list[Outcome] = []
    by_claim: dict[int, list[Finding]] = {}
    order = {id(f): n for n, f in enumerate(findings)}
    async with engine.connect() as conn:
        before = await MadeBefore.read(conn, attempt, session.id)
    for f in findings:
        if f.outcome in PROPOSING and f.turn is not None:
            by_claim.setdefault(f.claim, []).append(f)
        elif (event := before.event(f)) is not None:
            order[id(event.finding)] = order[id(f)]
            outcomes.append(event)
        else:
            outcomes.append(Outcome(f, f.outcome, f.reason))
    for group in by_claim.values():
        keyed = [
            (f, p, idempotency_key(f"{session.id}:{f.turn.seed}", p.kind, p.target))
            for f in group
            if f.turn is not None
            for p in f.proposals
        ]
        async with engine.connect() as conn:
            existing = await _existing(conn, [k for _, _, k in keyed])
        fresh: set[int] = set()
        for f in group:
            keys = [k for g, _, k in keyed if g is f]
            ours = tuple(before.about[_about(k)] for k in keys if _about(k) in before.about)
            if ours:
                outcomes.append(Outcome(f, f.outcome, f.reason, ours))
            elif existing.intersection(keys):
                outcomes.append(Outcome(f, "already", "proposed in the session already"))
            else:
                fresh.add(id(f))
        if not fresh:
            continue
        made: dict[int, list[uuid.UUID]] = {}
        try:
            async with engine.begin() as conn:
                await _still_ours(conn, attempt)
                at = await _dated(conn, session, now)
                for f, p, key in keyed:
                    if id(f) not in fresh or f.turn is None:
                        continue
                    evidence = [
                        Evidence(
                            "turn",
                            f"{session.conversation_id}:{f.turn.seed}",
                            f.quote,
                            f.turn.person_id,
                        ),
                        *(Evidence("fact", str(e.fact_id), e.quote) for e in f.evidence),
                        *_noted_evidence((named or {}).get(f.claim, ()), f),
                    ]
                    done = await propose(
                        conn,
                        household_id=session.household_id,
                        kind=p.kind,
                        payload=p.payload,
                        explanation=f"Dreaming found it in the session: “{short(f.quote, 280)}”",
                        idempotency_key=key,
                        evidence=evidence,
                        today=f.turn.said_on,
                        created_at=at,
                        dream_run_id=attempt.run_id,
                    )
                    made.setdefault(id(f), []).append(done.proposal_id)
        except (ProposalError, PayloadError) as exc:
            outcomes += [
                Outcome(f, "refused", f"the store refused it: {exc}")
                for f in group
                if id(f) in fresh
            ]
            continue
        outcomes += [
            Outcome(f, f.outcome, f.reason, tuple(made.get(id(f), ())))
            for f in group
            if id(f) in fresh
        ]
    return sorted(outcomes, key=lambda o: order[id(o.finding)])


async def _dated(conn: AsyncConnection, session: DreamSession, now: datetime | None) -> datetime:
    """The time a proposal carries: the story's, when it was given, or this write's own."""
    return now or await write_moment(conn, session.household_id)


async def look_for_habits(
    engine: AsyncEngine,
    manager: ModelManager,
    session: DreamSession,
    attempt: Attempt,
    names: Sequence[str],
    read_at: datetime,
    now: datetime | None,
    steps: StepLog,
) -> HabitLook | None:
    """Two AI steps over the household's choices, then a proposal for each habit that holds
    (`habit_store.py`), and the approved habits read again against the choices made
    since; None when there is nothing new to read. Its model calls are keyed
    `habits:<the session's date>/…`, the same on any database. A model that can't be asked ends
    the look, not the run: what the session said is proposed, and the next run looks again."""
    async with engine.connect() as conn:
        past = await choices_to_read(conn, session.household_id, read_at)
        held = await habits_to_read_again(conn, session.household_id, past) if past else []
    if not past:
        return None
    turn = manager.turn(
        f"habits:{session.on.isoformat()}",
        session_id=session.id,
        steps=steps,
    )
    try:
        sought = await seek_habits(manager, turn, [d.choice for d in past], names)
    except ModelError as exc:
        return HabitLook(tuple(d.decision_id for d in past), error=safe_error(exc))
    async with engine.begin() as conn:
        await _still_ours(conn, attempt)
        look = await propose_habits(
            conn,
            session.household_id,
            past,
            sought,
            on=session.on,
            now=await _dated(conn, session, now),
            dream_run_id=attempt.run_id,
        )
    if not held or look.error is not None:
        return look
    since = {d.choice.ref for h in held for d in h.since}
    choices = [d.choice for d in past if d.choice.ref in since]
    try:
        sides, calls = await read_again(manager, turn, [h.habit for h in held], choices)
    except ModelError as exc:
        return with_doubts(look, (), 0, safe_error(exc))
    if sides is None:
        return with_doubts(look, (), calls, "the checker handed in nothing for an approved habit")
    async with engine.begin() as conn:
        await _still_ours(conn, attempt)
        doubted = await doubt_habits(
            conn,
            session.household_id,
            held,
            sides,
            on=session.on,
            now=await _dated(conn, session, now),
            dream_run_id=attempt.run_id,
        )
    return with_doubts(look, doubted, calls, None)


async def look_at_changes(
    engine: AsyncEngine,
    manager: ModelManager,
    session: DreamSession,
    attempt: Attempt,
    read_at: datetime,
    now: datetime | None,
    steps: StepLog,
) -> ChangesLook | None:
    """One AI step on each plan the household changed since the last look, then a proposal for the
    rule its words ask for, with its price, or a doubt about a rule it broke (`rule_store.py`);
    None when no plan was changed. Its model calls are keyed `change:<the turn>/…`, the same on any
    database. A model that can't be asked ends the look, not the run: what was read is kept, and
    the next run reads the rest."""
    async with engine.connect() as conn:
        waiting = await changes_to_read(conn, session.household_id, read_at)
    if not waiting:
        return None
    read: list[uuid.UUID] = []
    outcomes: list[ChangeOutcome] = []
    model_calls, error = 0, None
    for decision_id in waiting:
        async with engine.connect() as conn:
            plan = await changed_plan(conn, session.household_id, decision_id)
        if isinstance(plan, ChangeOutcome):
            read.append(decision_id)
            outcomes.append(plan)
            continue
        turn = manager.turn(f"change:{plan.seed}", session_id=session.id, steps=steps)
        try:
            heard, calls = await read_change(manager, turn, plan.change)
        except ModelError as exc:
            error = safe_error(exc)
            break
        model_calls += calls
        if heard is None:
            # Asked twice and nothing usable. Finished with, so that it never hides a newer change,
            # and is never read after one: the newest words are the ones that count.
            read.append(decision_id)
            outcomes.append(
                ChangeOutcome(decision_id, "unreadable", reason="the reader handed in nothing")
            )
            continue
        price = await price_of(plan, heard.rule) if heard.rule is not None else ""
        on = max(session.on, plan.starts)
        async with engine.begin() as conn:
            await _still_ours(conn, attempt)
            at = await _dated(conn, session, now)
            dream = attempt.run_id
            outcomes.append(
                await propose_rule(
                    conn, session.household_id, plan, heard, price,
                    on=on, now=at, dream_run_id=dream,
                )
            )  # fmt: skip
            outcomes += await doubt_rules(
                conn, session.household_id, plan, heard, on=on, now=at, dream_run_id=dream
            )
        read.append(decision_id)
    return ChangesLook(tuple(read), tuple(outcomes), model_calls, error)


def _named(noted: Sequence[Noted], extraction: Extraction) -> dict[int, list[Noted]]:
    """The noted memories each claim names (by its position from 1); unknown refs are dropped."""
    by_ref = {n.ref: n for n in noted}
    return {
        c: [by_ref[r] for r in claim.memories if r in by_ref]
        for c, claim in enumerate(extraction.claims or (), start=1)
        if any(r in by_ref for r in claim.memories)
    }


def _fates(
    noted: Sequence[Noted],
    named: dict[int, list[Noted]],
    extraction: Extraction,
    outcomes: Sequence[Outcome],
    on: date,
) -> list[Candidate]:
    """Each noted memory's fate, from what the claims that name it came to."""
    claims = extraction.claims or ()
    by_ref: dict[str, list[Settled]] = {}
    for c, memories in named.items():
        mine = [o for o in outcomes if o.finding.claim == c]
        said_on = next((o.finding.turn.said_on for o in mine if o.finding.turn), on)
        settled = Settled(
            claims[c - 1].quote,
            said_on,
            tuple(dict.fromkeys(i for o in mine for i in o.proposal_ids)),
        )
        for n in memories:
            by_ref.setdefault(n.ref, []).append(settled)
    return settle(noted, by_ref)


def candidate_json(c: Candidate) -> dict[str, Any]:
    """A candidate as the run keeps it; `state` moves on as `memories.py` carries it out."""
    return {
        "ref": c.noted.ref,
        "memory_id": c.noted.memory_id,
        "agent_id": c.noted.agent_id,
        "text": short(c.noted.text, 200),
        "fate": c.fate,
        "state": c.fate,
        "reason": short(c.reason, 200),
        "proposal_ids": [str(i) for i in c.proposal_ids],
    }


def _counts(
    outcomes: Sequence[Outcome], extraction: Extraction, candidates: Sequence[Candidate] = ()
) -> dict[str, Any]:
    kinds = Counter(p.kind for o in outcomes if o.proposal_ids for p in o.finding.proposals)
    return {
        "memories": [candidate_json(c) for c in candidates],
        "claims": len(extraction.claims or ()),
        "model_calls": extraction.model_calls,
        "proposals": dict(sorted(kinds.items())),
        "outcomes": dict(sorted(Counter(o.outcome for o in outcomes).items())),
        "findings": [
            {
                "claim": o.finding.claim,
                "turn": o.finding.turn.seed if o.finding.turn else None,
                "outcome": o.outcome,
                "shown": short(o.finding.shown, 200),
                "reason": short(o.reason, 200),
            }
            for o in outcomes[:MAX_LISTED]
        ],
    }


async def run_dream(
    engine: AsyncEngine,
    meko: Meko,
    settings: Settings,
    backend: ChatBackend,
    run_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> DreamReport:
    """Run one waiting dreaming run: queued, failed, or left running by a worker that died. A run
    that is done, or running elsewhere, does nothing. `now` is for a story told later: the time the
    run reads and proposes at. Without it each reading and each proposal is dated when its turn
    comes (`kako.db.moment`), since the model may think for minutes between them."""
    if now is not None and now.tzinfo is None:
        raise DreamError("now must carry its time zone")
    async with hold(engine, _hold_name(run_id)) as ours:
        claimed = await _claim_run(engine, run_id, now or datetime.now(UTC)) if ours else None
        if claimed is not None:
            attempt = Attempt(run_id, claimed.attempt)
            return await _run_attempt(
                engine, meko, settings, backend, attempt, claimed.session_id, now
            )
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                select(DREAM_RUN.c.session_id, DREAM_RUN.c.status, DREAM_RUN.c.attempt).where(
                    DREAM_RUN.c.id == run_id
                )
            )
        ).first()
    if row is None:
        raise DreamError("no such dreaming run")
    status = row.status if ours else "running"  # its worker may not have written that yet
    return DreamReport(run_id, row.session_id, status, ran=False, attempt=row.attempt)


async def _run_attempt(
    engine: AsyncEngine,
    meko: Meko,
    settings: Settings,
    backend: ChatBackend,
    attempt: Attempt,
    session_id: uuid.UUID,
    now: datetime | None,
) -> DreamReport:
    """One attempt at a run this worker holds, from its session's turns to its end."""
    try:
        async with engine.connect() as conn:
            session = await read_session(conn, session_id)
        read_at = now
        if read_at is None:
            async with engine.begin() as conn:
                read_at = await read_moment(conn, session.household_id)
        async with engine.connect() as conn:
            household = await people(conn, session.household_id)
            known, events = await household_known(conn, session.household_id, read_at)
        names = {p.id: p.display_name for p in household}
        # A session with no Meko conversation (one written outside a planning turn, such as a
        # decision of the demo's story) has no turns to read: its run is steps 4 and 5 alone.
        local = session.conversation_id.startswith(LOCAL_PREFIX)
        turns = () if local else said_turns(await session_turns(meko, session, names))
        noted = await session_noted(meko, session.conversation_id, turns)
        inputs = DreamInputs(
            session.household_name,
            tuple((p.display_name, p.role) for p in household),
            session.on,
            tuple(known.entities.values()),
            take_snapshot(session.household_id, known.facts, session.on, read_at).facts,
            events,
            turns,
            noted,
        )
        manager = ModelManager(settings, backend, DbLlmLog(engine))
        steps = DbStepLog(engine, session.id, attempt.number)
        extraction, findings = await dream_over(
            manager,
            steps,
            session_id=session.id,
            inputs=inputs,
            known=known,
        )
        if extraction.claims is None:
            raise DreamError("the extraction step handed in no claims")
        named = _named(noted, extraction)
        outcomes = await _propose(engine, session, attempt, findings, now, named)
        candidates = _fates(noted, named, extraction, outcomes, session.on)
        habits = await look_for_habits(
            engine, manager, session, attempt, list(names.values()), read_at, now, steps
        )
        changes = await look_at_changes(engine, manager, session, attempt, read_at, now, steps)
        async with engine.begin() as conn:
            await _still_ours(conn, attempt)
            at = await _dated(conn, session, now)
            promotions = await propose_promotions(
                conn, session.household_id, now=at, dream_run_id=attempt.run_id
            )
            looked = await propose_from_months(
                conn, session.household_id, on=session.on, now=at, dream_run_id=attempt.run_id
            )
            from_months = tuple(m.proposal_id for m in looked if m.proposal_id is not None)
    except Exception as exc:
        error = safe_error(exc)
        await _finish(engine, attempt, "failed", now or datetime.now(UTC), {"error": error})
        raise
    counts = _counts(outcomes, extraction, candidates)
    if habits is not None:
        counts["habits"] = look_json(habits)
    if changes is not None:
        counts["changes"] = changes_json(changes)
    counts["promotions"] = [str(i) for i in promotions]
    if from_months:
        counts["months"] = [str(i) for i in from_months]
    if not await _finish(engine, attempt, "done", now or datetime.now(UTC), counts):
        raise DreamError(attempt.lost)
    return DreamReport(
        attempt.run_id,
        session_id,
        "done",
        True,
        tuple(outcomes),
        extraction.model_calls
        + (habits.model_calls if habits is not None else 0)
        + (changes.model_calls if changes is not None else 0),
        habits=habits,
        changes=changes,
        candidates=tuple(candidates),
        promotions=tuple(promotions),
        from_months=from_months,
        attempt=attempt.number,
    )
