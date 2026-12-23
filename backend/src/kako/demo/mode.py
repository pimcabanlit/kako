"""Demo mode (Phase 3, task 9): the scripted sessions on local Meko, with recorded answers.

`kako demo run` is one command for judges and for the video's dry runs. It needs local Postgres (an
empty database, or one demo mode set up before) and local Meko running, and no Azure settings at
all: every model reply comes from a recording in `data/recorded/`, replayed strictly, so the turns
are the ones recorded on Foundry. It:

1. loads the demo household as it was before its first session (`prepare`), unless this database
   holds it already, and uploads the demo's documents to Meko's knowledge base (each file once: a
   second run adds none);
2. tells the story in time order (`Story`): what happened between the sessions is loaded up to each
   one, so a session finds the household as it was that day;
3. replays each session in `data/demo-household/sessions/` that has its recording, each turn kept
   like any other: the plan in Postgres, the turn in a new Meko conversation. A turn with an
   `approve` step has what it proposed approved, at its time in the story, by the adult it names;
   one with an `accept` step has the option chosen accepted, with the household's words, as "Accept
   this option" does. The rows of `changes.csv` and the decision such a session writes are left out
   of the story, and checked against what it wrote; on a database where they are written already,
   the session isn't replayed again. A session that `ends` is dreamed over, from the same recording;
4. plays what dreaming learns in the story (`learning.toml`, `learn`) at its time: the dreaming
   run over session 3 proposes the habit it found, Mara approves it, Jun confirms its sharing, and
   the habit and a decision record are shared in Meko;
5. with `--test-set`, replays the agent test set for each architecture that has its recording.

With `--your-turn` it stops at the last session's plan: what the story writes after it, the choice
on that plan included, stays unwritten, so whoever runs it makes that choice themselves.

Each reply is found by its call's key (turn seed, agent, call number). A request can differ from the
one recorded when this machine's Meko ranks the brief's search results differently (the scores of
near-equal excerpts depend on the CPU), so by default the reply is replayed anyway and the calls
whose request differed are counted and reported. `--strict` refuses them instead, as the tests on
the recording machine do.

Asking anything else needs live mode with a model key (`kako ask`, `kako api`).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final, cast

from sqlalchemy import Table, func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kako.agents.ask import MEKO_CALLS, Asked, run_turn, start_session
from kako.agents.chat import ChatReply, ChatRequest, ModelError
from kako.agents.recorded import ChatBackend, ReplayBackend
from kako.api.proposals import people
from kako.db.accept_store import AcceptedOption, AcceptError, accept_option, option_with
from kako.db.meko_log import DbCallLog
from kako.db.models import Decision, DecisionOption, Entity, Household, Proposal, Session
from kako.db.proposal_store import ProposalError, approve
from kako.demo.files import Change, DemoHousehold
from kako.demo.kb import AGENT, upload_demo_documents
from kako.demo.load import load_demo, tell_story
from kako.demo.sessions import Acceptance, DemoLearning, DemoSession
from kako.dreaming import job as dreaming
from kako.dreaming.memories import settle_memories
from kako.dreaming.promotion import propose_promotions
from kako.facts.proposals import FACT_KINDS, PayloadError, parse_fact, parse_life_event
from kako.meko.mcp import open_meko
from kako.settings import Settings
from kako.upkeep import sync as upkeep
from kako.upkeep.promote import SHARE_CALLS, share, shares_owed

HOUSEHOLD = cast(Table, Household.__table__)
ENTITY = cast(Table, Entity.__table__)
PROPOSAL = cast(Table, Proposal.__table__)
SESSION = cast(Table, Session.__table__)
DECISION = cast(Table, Decision.__table__)
OPTION = cast(Table, DecisionOption.__table__)
STATUS_CHECKS: Final = 10


class DemoModeError(Exception):
    """Demo mode can't run here, such as on Meko Cloud or a database with part of the story."""


@dataclass(frozen=True)
class Replayed:
    asked: list[Asked]
    calls: int  # model calls replayed
    drifted: tuple[str, ...]  # their keys whose request differed from the recording (lenient)
    dreamed: dreaming.DreamReport | None = None  # the dreaming run at its end, if it ends
    accepted: tuple[AcceptedOption, ...] = ()  # the options the household chose


@dataclass(frozen=True)
class Prepared:
    household_id: uuid.UUID
    loaded: bool  # False: the database held the demo already
    documents: int
    new_documents: int


def check_target(settings: Settings) -> None:
    """Demo mode runs on local Meko and replays: it never spends Meko Cloud or a model call."""
    if settings.database_url is None:
        raise DemoModeError(
            "KAKO_DATABASE_URL is not set: point it at a local Postgres database for the demo"
        )
    if settings.meko_target != "local":
        raise DemoModeError(
            "demo mode runs on local Meko: set MEKO_MCP_URL to http://127.0.0.1:7777/mcp"
        )


def written_by_sessions(sessions: Collection[DemoSession]) -> frozenset[int]:
    """The changes the sessions that will replay write themselves: loading leaves them out."""
    return frozenset(n for s in sessions if s.recording.exists() for n in s.writes)


def after_the_sessions(demo: DemoHousehold, sessions: Collection[DemoSession]) -> frozenset[int]:
    """The changes the story makes once its last session is over: the choice on its last plan."""
    replayed = [s for s in sessions if s.recording.exists()]
    if not replayed:
        raise DemoModeError("no session has a recording, so there is no plan to choose from")
    last = max(s.known_at for s in replayed)
    return frozenset(c.seq for c in demo.changes if c.recorded_at > last) - written_by_sessions(
        replayed
    )


class Story:
    """What happens in the story around the sessions played, told in time order.

    On a household loaded now, `until` writes everything up to a moment but what the sessions (and
    `skip`) write themselves; on one that holds its whole story already, it does nothing."""

    def __init__(
        self,
        engine: AsyncEngine,
        demo: DemoHousehold,
        prepared: Prepared,
        sessions: Collection[DemoSession],
        *,
        skip: Collection[int] = (),
    ) -> None:
        self._engine = engine
        self._demo = demo
        self._household_id = prepared.household_id
        self._tell = prepared.loaded
        self._skip = written_by_sessions(sessions) | frozenset(skip)
        self._played = frozenset(
            s.title for s in sessions if s.recording.exists() and any(t.accept for t in s.turns)
        )
        self._told: datetime | None = None

    async def until(self, at: datetime) -> None:
        if not self._tell or (self._told is not None and at <= self._told):
            return
        async with self._engine.begin() as conn:
            await tell_story(
                conn,
                self._demo,
                self._household_id,
                after=self._told,
                through=at,
                skip=self._skip,
                played=self._played,
            )
        self._told = at

    async def rest(self) -> None:
        """Everything left of the story."""
        moments = [
            *(c.recorded_at for c in self._demo.changes),
            *(d.recorded_at for d in self._demo.decisions),
        ]
        if moments:
            await self.until(max(moments))


async def prepare(
    engine: AsyncEngine, settings: Settings, demo: DemoHousehold, *, left_out: int = 0
) -> Prepared:
    """The household as it was before its first session, and its documents searchable in Meko. A
    household loaded before must hold its whole story (but `left_out` of its changes)."""
    async with engine.connect() as conn:
        found = (
            await conn.execute(
                select(HOUSEHOLD.c.id).where(HOUSEHOLD.c.name == demo.household.name)
            )
        ).scalar_one_or_none()
        loaded = found is None
        if found is None:
            household_id = await load_demo(conn, demo)
            await conn.commit()
        else:
            household_id = found
            approved = (
                await conn.execute(
                    select(func.count()).where(
                        PROPOSAL.c.household_id == household_id, PROPOSAL.c.status == "approved"
                    )
                )
            ).scalar_one()
            if approved < len(demo.changes) - left_out:
                raise DemoModeError(
                    f"this database holds {demo.household.name} with {approved} of its "
                    f"{len(demo.changes)} changes: demo mode needs the whole story, so use an "
                    "empty database"
                )
    calls = DbCallLog(engine)
    bound = 1 + len(demo.documents) * (1 + STATUS_CHECKS)
    async with open_meko(settings, calls, max_calls=bound) as meko:
        conversation_id = await meko.create_conversation(
            agent_id=AGENT, title="Demo knowledge base", session_key="kako-demo-kb"
        )
        documents = await upload_demo_documents(
            meko, demo, conversation_id, checks=STATUS_CHECKS, pause=2.0
        )
    new = sum(1 for d in documents if not d.already_uploaded)
    return Prepared(household_id, loaded, len(documents), new)


async def replay_session(
    engine: AsyncEngine,
    settings: Settings,
    demo: DemoHousehold,
    session: DemoSession,
    household_id: uuid.UUID,
    *,
    strict: bool = False,
    shown: Callable[[Asked], None] | None = None,
    backend: ChatBackend | None = None,
) -> Replayed:
    """One scripted session: a new session, each turn answered from its recording (or `backend`,
    for a test that records one)."""
    backend = backend or ReplayBackend(session.recording, strict=strict)
    replay = settings.model_copy(
        update={"model_mode": "replay", "recorded_responses": session.recording}
    )
    calls = DbCallLog(engine)
    asked: list[Asked] = []
    accepted: dict[uuid.UUID, AcceptedOption] = {}  # by the plan it is an option of
    async with engine.connect() as conn:
        by_name = await people(conn, household_id)
    ids = {p.key: by_name[p.display_name.lower()] for p in demo.people}
    async with open_meko(replay, calls, max_calls=1 + MEKO_CALLS * len(session.turns)) as meko:
        started = await start_session(
            engine,
            meko,
            household_id=household_id,
            on=session.on,
            title=session.title,
            call_log=calls,
        )
        for turn in session.turns:
            answer = await run_turn(
                engine,
                meko,
                replay,
                backend,
                started,
                message=turn.message,
                known_at=session.known_at_of(turn),
                seed=turn.seed,
                speaker=ids[turn.speaker],
            )
            asked.append(answer)
            if shown is not None:
                shown(answer)
            if turn.approve is not None:
                if answer.proposal_errors or not answer.proposed:
                    raise DemoModeError(
                        f"{session.title}, turn {turn.seed}: nothing to approve"
                        + "".join(f"; {e}" for e in answer.proposal_errors)
                    )
                try:
                    async with engine.connect() as conn:
                        await approve(
                            conn,
                            [p.proposal_id for p in answer.proposed],
                            person_id=ids[turn.approve.by],
                            decided_at=turn.approve.at,
                        )
                        await conn.commit()
                except ProposalError as exc:
                    raise DemoModeError(f"{session.title}, turn {turn.seed}: {exc}") from None
            if turn.accept is not None:
                plan_id = answer.saved.plan_id if answer.saved is not None else None
                if plan_id is None:
                    raise DemoModeError(f"{session.title}, turn {turn.seed}: no option to accept")
                try:
                    accepted[plan_id] = await _accept(
                        engine, demo, session, turn.accept, household_id, plan_id, ids
                    )
                except (AcceptError, DemoModeError) as exc:
                    raise DemoModeError(f"{session.title}, turn {turn.seed}: {exc}") from None
    if session.writes:
        found = await written(engine, demo, session, household_id)
        missing = [n for n, key in found.items() if key is None]
        own = (str(started.session_id), *(f"accept:{p}" for p in accepted))
        theirs = [n for n, key in found.items() if key and not key.startswith(own)]
        if missing or theirs:
            raise DemoModeError(
                f"{session.title} didn't write changes.csv rows "
                + ", ".join(str(n) for n in [*missing, *theirs])
                + " as the story has them: record it again, or fix the rows"
            )
    dreamed = None
    if session.ends is not None:
        dreamed = await _dream(engine, replay, backend, started.session_id, session.ends)
    drifted = backend.drifted if isinstance(backend, ReplayBackend) else []
    made = sum(a.model_calls for a in asked) + (dreamed.model_calls if dreamed else 0)
    return Replayed(asked, made, tuple(drifted), dreamed, tuple(accepted.values()))


async def _accept(
    engine: AsyncEngine,
    demo: DemoHousehold,
    session: DemoSession,
    choice: Acceptance,
    household_id: uuid.UUID,
    plan_id: uuid.UUID,
    people: Mapping[str, uuid.UUID],
) -> AcceptedOption:
    """The option the story says was chosen, accepted with the household's words, and checked
    against the decision the story has: the same side of a preference."""
    async with engine.begin() as conn:
        entities = await _entities(conn, demo, household_id)
        option = await option_with(
            conn,
            household_id,
            plan_id,
            {entities[key]: centavos for key, centavos in choice.amounts.items()},
            choice.at,
        )
        if option is None:
            raise DemoModeError(
                "no option comes to the amounts the story accepts: record it again, or fix them"
            )
        done = await accept_option(
            conn,
            household_id=household_id,
            plan_id=plan_id,
            option=option,
            person_id=people[choice.by],
            words=choice.words,
            now=choice.at,
        )
        tags = (
            await conn.execute(
                select(OPTION.c.tags).where(
                    OPTION.c.decision_id == done.accepted.decision_id, OPTION.c.label == option
                )
            )
        ).scalar_one()
        (told,) = (d for d in demo.decisions if d.session == session.title)
        (chosen,) = (o for o in told.options if o.label == told.chosen)
        if set(tags) != set(chosen.tags):
            raise DemoModeError(
                f"the option it accepted leans to {', '.join(tags) or 'neither side'}, not "
                f"{', '.join(chosen.tags) or 'neither side'} as decisions.toml has it"
            )
        return done.accepted


async def _dream(
    engine: AsyncEngine,
    settings: Settings,
    backend: ChatBackend,
    session_id: uuid.UUID,
    at: datetime,
) -> dreaming.DreamReport:
    """End a session and dream over it, as `kako dream end` and `kako dream run` do."""
    run_id = await dreaming.end_session(engine, session_id, at)
    async with open_meko(settings, DbCallLog(engine), max_calls=dreaming.MEKO_CALLS) as meko:
        report = await dreaming.run_dream(engine, meko, settings, backend, run_id, now=at)
        await settle_memories(engine, meko, now=at, run_id=run_id)
    return report


async def _entities(
    conn: AsyncConnection, demo: DemoHousehold, household_id: uuid.UUID
) -> dict[str, uuid.UUID]:
    """The household's entities by their key in the demo files."""
    rows = await conn.execute(
        select(ENTITY.c.name, ENTITY.c.id).where(ENTITY.c.household_id == household_id)
    )
    by_name = {row[0]: row[1] for row in rows}
    return {e.key: by_name[e.name] for e in demo.entities if e.name in by_name}


async def already_played(
    engine: AsyncEngine, demo: DemoHousehold, session: DemoSession, household_id: uuid.UUID
) -> bool:
    """Whether what the session writes (its changes, and the decision it accepts) is in this
    database already. Refused when only part of it is."""
    rows = await written(engine, demo, session, household_id)
    held = [key is not None for key in rows.values()]
    if any(t.accept for t in session.turns):
        (told,) = (d for d in demo.decisions if d.session == session.title)
        async with engine.connect() as conn:
            found = await conn.execute(
                select(DECISION.c.id).where(
                    DECISION.c.household_id == household_id,
                    DECISION.c.valid_from == told.valid_from,
                    DECISION.c.reasoning == told.reasoning,
                )
            )
            held.append(found.first() is not None)
    if any(held) and not all(held):
        raise DemoModeError(
            f"{session.title}: this database holds part of what it writes; use an empty database"
        )
    return any(held)


async def written(
    engine: AsyncEngine, demo: DemoHousehold, session: DemoSession, household_id: uuid.UUID
) -> dict[int, str | None]:
    """For each change the session writes, the idempotency key of the approved proposal that wrote
    it as `changes.csv` has it (the same kind, entity, attribute, value and date), or None."""
    changes = {c.seq: c for c in demo.changes}
    async with engine.connect() as conn:
        entities = await _entities(conn, demo, household_id)
        rows = list(
            await conn.execute(
                select(PROPOSAL.c.kind, PROPOSAL.c.payload, PROPOSAL.c.idempotency_key).where(
                    PROPOSAL.c.household_id == household_id,
                    PROPOSAL.c.status == "approved",
                    PROPOSAL.c.kind.in_(("life_event", *FACT_KINDS)),
                )
            )
        )
    found: dict[int, str | None] = {}
    for seq in session.writes:
        change = changes[seq]
        entity_id = entities.get(change.entity) if change.entity else None
        found[seq] = next(
            (key for kind, payload, key in rows if _is(change, entity_id, kind, payload)), None
        )
    return found


def _is(change: Change, entity_id: uuid.UUID | None, kind: str, payload: object) -> bool:
    """Whether an approved proposal writes `change` as the story has it."""
    if kind != change.kind:
        return False
    try:
        if kind == "life_event":
            event = parse_life_event(payload)
            return (event.kind, event.occurs_on) == (change.attribute, change.valid_from)
        fact = parse_fact(kind, payload)
    except PayloadError:
        return False
    return (fact.entity_id, fact.attribute, fact.value, fact.valid_from) == (
        entity_id,
        change.attribute,
        change.value,
        change.valid_from,
    )


@dataclass(frozen=True)
class Learned:
    already: bool  # an earlier run played it: nothing done
    habit: uuid.UUID | None = None  # the habit's proposal dreaming made, now approved
    promoted: int = 0  # promotions approved with their second confirmation
    shared: int = 0  # of them, shared in Meko
    drifted: tuple[str, ...] = ()  # model calls replayed whose request differed
    others: tuple[str, ...] = ()  # other habits it noticed, each waiting for a yes


class _NoModel:
    """Dreaming over a session that wasn't played calls no model: it has no conversation."""

    @property
    def replays(self) -> bool:
        return True

    async def chat(self, request: ChatRequest, *, deployment: str, key: str) -> ChatReply:
        raise ModelError("what dreaming learns has no recording yet (learning.toml)")


async def learn(
    engine: AsyncEngine,
    settings: Settings,
    demo: DemoHousehold,
    learning: DemoLearning,
    household_id: uuid.UUID,
    *,
    strict: bool = False,
    backend: ChatBackend | None = None,
) -> Learned:
    """What dreaming learns in the story, played as it would happen: the dreaming run over the
    session proposes the habit, which must be `changes.csv` row `learning.writes`; the row's adult
    approves it at the row's time; what that offers for sharing (and what the run offered) is
    approved with its second confirmation by `learning.promote.by`; then each is shared in Meko.
    The run's model calls come from `learning.recording` (or `backend`, to record it)."""
    change = next(c for c in demo.changes if c.seq == learning.writes)
    async with engine.connect() as conn:
        by_name = await people(conn, household_id)
        session_id = (
            await conn.execute(
                select(SESSION.c.id).where(
                    SESSION.c.household_id == household_id, SESSION.c.title == learning.session
                )
            )
        ).scalar_one_or_none()
        done = (
            await conn.execute(
                select(PROPOSAL.c.payload).where(
                    PROPOSAL.c.household_id == household_id,
                    PROPOSAL.c.kind == change.kind,
                    PROPOSAL.c.status == "approved",
                )
            )
        ).all()
    if any(_is(change, None, change.kind, row.payload) for row in done):
        return Learned(already=True)
    if session_id is None:
        raise DemoModeError(f"no {learning.session} in this database to dream over")
    ids = {p.key: by_name[p.display_name.lower()] for p in demo.people}
    calls = DbCallLog(engine)
    if backend is None:
        backend = (
            ReplayBackend(learning.recording, strict=strict)
            if learning.recording.exists()
            else _NoModel()
        )
    report = await _dream(engine, settings, backend, session_id, learning.dreamt_at)
    look = report.habits
    if report.status != "done" or look is None or look.error is not None:
        why = look.error if look is not None and look.error else report.status
        raise DemoModeError(f"dreaming over {learning.session} didn't look for habits: {why}")
    noticed = {o.proposal_id: o.habit for o in look.outcomes if o.proposal_id is not None}
    habit = next((i for i, said in noticed.items() if said == change.value), None)
    if habit is None:
        raise DemoModeError(
            f"dreaming over {learning.session} didn't propose changes.csv row {change.seq}, but "
            + ("; ".join(f"“{h}”" for h in noticed.values()) or "no habit")
            + ": fix the row to the recorded habit"
        )
    try:
        async with engine.connect() as conn:
            await approve(
                conn, [habit], person_id=ids[change.decided_by], decided_at=change.recorded_at
            )
            await conn.commit()
            await propose_promotions(conn, household_id, now=change.recorded_at)
            await conn.commit()
            offered = list(
                (
                    await conn.execute(
                        select(PROPOSAL.c.id)
                        .where(
                            PROPOSAL.c.household_id == household_id,
                            PROPOSAL.c.kind == "promote",
                            PROPOSAL.c.status == "pending",
                        )
                        .order_by(PROPOSAL.c.created_at, PROPOSAL.c.id)
                    )
                ).scalars()
            )
            if offered:
                await approve(
                    conn,
                    offered,
                    person_id=ids[learning.promote.by],
                    decided_at=learning.promote.at,
                    confirm_promotion=True,
                )
                await conn.commit()
            owed = await shares_owed(conn, household_id)
    except (ProposalError, PayloadError) as exc:
        raise DemoModeError(f"what dreaming learned in {learning.session}: {exc}") from None
    bound = 1 + sum(SHARE_CALLS[item.target] for item in owed)
    async with engine.connect() as conn:
        name = (
            await conn.execute(select(HOUSEHOLD.c.name).where(HOUSEHOLD.c.id == household_id))
        ).scalar_one()
    async with open_meko(settings, calls, max_calls=bound) as meko:
        conversation_id = await meko.create_conversation(
            agent_id=upkeep.AGENT,
            title=f"Kako's memory of the {name}",
            session_key=upkeep.session_key(household_id),
        )
        for item in owed:
            await share(
                engine,
                meko,
                household_id,
                conversation_id,
                item,
                agent=upkeep.AGENT,
                now=learning.promote.at,
            )
    drifted = tuple(backend.drifted) if isinstance(backend, ReplayBackend) else ()
    others = tuple(said for i, said in noticed.items() if i != habit)
    return Learned(False, habit, len(offered), len(owed), drifted, others)
