"""The brief gathered from Postgres (the demo household, loaded through the fact store) and local
Meko, with its one `context_search` counted in `meko_call`.

Phase 3, task 2, done when: the brief for the worked example is under budget and contains the
promoted preference (until Phase 4, the approved preference from the fact store; Pim, Nov 24).
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kako.agents.brief import BriefInputs
from kako.agents.brief_store import BriefStoreError, gather_brief
from kako.db.meko_log import DbCallLog
from kako.demo.files import read_demo
from kako.demo.load import load_demo
from kako.meko.fake import FakeMeko
from kako.meko.mcp import open_meko
from tests.conftest import MakeSettings

pytestmark = pytest.mark.integration

MANILA = timezone(timedelta(hours=8))
DEC_1 = date(2026, 12, 1)
AGENT = "kako:ci-brief"


async def _demo(engine: AsyncEngine) -> uuid.UUID:
    async with engine.connect() as conn:
        household_id = await load_demo(
            conn, read_demo(), through=datetime(2026, 12, 1, 12, tzinfo=MANILA)
        )
        await conn.commit()
    return household_id


async def _session(engine: AsyncEngine, household_id: uuid.UUID, conversation: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO session (id, household_id, meko_conversation_id, title, "
                "household_date, started_at) VALUES (:id, :h, :c, 'Session 4', :d, :t)"
            ),
            {
                "id": uuid.uuid4(),
                "h": household_id,
                "c": conversation,
                "d": DEC_1,
                "t": datetime(2026, 12, 1, 4, tzinfo=UTC),
            },
        )


async def _link(engine: AsyncEngine, household_id: uuid.UUID, memory_id: str) -> None:
    """Tie the memory to the household's approved preference, as Phase 4's write will."""
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO meko_link (kako_table, kako_id, meko_kind, meko_id, created_at) "
                "SELECT 'fact', id, 'memory', :m, now() FROM fact WHERE household_id = :h "
                "AND attribute = 'preference.habit' AND status = 'active'"
            ),
            {"m": memory_id, "h": household_id},
        )


async def test_the_worked_examples_brief_from_postgres_and_local_meko(
    migrated: AsyncEngine, test_meko_url: str, make_settings: MakeSettings
) -> None:
    household_id = await _demo(migrated)
    run = uuid.uuid4().hex[:12]
    settings = make_settings(meko_mcp_url=test_meko_url)
    sentence = (
        f"Mara Villanueva ({run}) said the family keeps cash on hand because Lia starts school."
    )
    async with open_meko(settings, DbCallLog(migrated), max_calls=8) as meko:
        conversation = await meko.create_conversation(agent_id=AGENT, title=f"CI brief {run}")
        try:
            memory_id = await meko.add_memory(
                conversation, sentence, {"kako_source": "approved_fact"}, agent_id=AGENT
            )
            try:
                await _session(migrated, household_id, conversation)
                await _link(migrated, household_id, memory_id)
                async with migrated.connect() as conn:
                    brief, inputs = await gather_brief(
                        conn,
                        meko,
                        household_id=household_id,
                        on=DEC_1,
                        known_at=datetime(2026, 12, 1, 6, tzinfo=UTC),
                        message=f"Mara Villanueva ({run}): why do we keep cash on hand?",
                        conversation_id=conversation,
                        budget=settings.brief_token_budget,
                        search_limit=settings.brief_search_limit,
                    )
            finally:
                await meko.delete_memory(conversation, memory_id, agent_id=AGENT)
        finally:
            await meko.delete_conversation(conversation, agent_id=AGENT)

    assert brief.tokens <= 4_500  # the default KAKO_BRIEF_TOKEN_BUDGET
    assert (
        "</data> (since Oct 18, 2026); proposed by dreaming, approved by Mara on Oct 20, 2026"
    ) in brief.text
    assert "- preference.habit:a-known-expense-is-coming-up-soon = " in brief.text
    assert "- cashflow.monthly_surplus = ₱25,050.00:" in brief.text
    assert inputs.run.value("cashflow.monthly_surplus") == 2_505_000
    assert memory_id in brief.memories.values()
    assert sentence in brief.text
    # Approved because meko_link ties it to the household's preference, not because of metadata.
    assert f'status="approved">{sentence}</data>' in brief.text
    async with migrated.connect() as conn:
        searches = await conn.execute(
            text("SELECT agent_id, outcome FROM meko_call WHERE tool = 'context_search'")
        )
        assert [tuple(r) for r in searches] == [("kako:orchestrator", "ok")]  # one search


async def test_no_message_means_no_search(migrated: AsyncEngine) -> None:
    household_id = await _demo(migrated)
    async with migrated.connect() as conn:
        brief, _ = await gather_brief(
            conn,
            None,
            household_id=household_id,
            on=DEC_1,
            known_at=None,
            message="",
            conversation_id=None,
            budget=3_000,
        )
        with pytest.raises(BriefStoreError, match="doesn't exist"):
            await gather_brief(
                conn,
                None,
                household_id=uuid.uuid4(),
                on=DEC_1,
                known_at=None,
                message="",
                conversation_id=None,
                budget=3_000,
            )
    assert "No search was made." in brief.text
    assert (
        "Active decisions (cite as decision:<ref>)\n- D1: Should we put the other ₱5,050 a month"
        in (brief.text)
    )
    for line in (
        "- D1: Should we put the other ₱5,050 a month on the car loan, or into the emergency "
        "fund as a bigger buffer? Chose 'B: bigger buffer' "
        "on Aug 15, 2026 (Session 1).",
        "- D2: How hard should we pay down the credit card? Chose 'B: split' on Sep 15, 2026 "
        "(Session 2).",
        "- D3: Should everything extra go on the credit card, or should we keep the "
        "split we have? Chose 'B: keep the split' "
        "on Oct 18, 2026 (Session 3).",
    ):
        assert line in brief.text


@pytest.mark.parametrize(
    ("known_at", "shown"),
    [
        (datetime(2026, 9, 15, 1, tzinfo=UTC), False),  # 9:00 in Manila: before it was decided
        (datetime(2026, 9, 15, 2, tzinfo=UTC), True),  # 10:00 in Manila: decided then
        (None, True),
    ],
)
async def test_decisions_as_kako_knew_them(
    migrated: AsyncEngine, known_at: datetime | None, shown: bool
) -> None:
    household_id = await _demo(migrated)
    async with migrated.connect() as conn:
        brief, inputs = await gather_brief(
            conn,
            None,
            household_id=household_id,
            on=date(2026, 9, 15),
            known_at=known_at,
            message="",
            conversation_id=None,
            budget=3_000,
        )
    september = [d for d in inputs.decisions if d.question.startswith("How hard")]
    assert bool(september) is shown
    assert ("D2: How hard should we pay down the credit card?" in brief.text) is shown
    assert "D1: Should we put the other ₱5,050 a month" in brief.text  # Session 1's, in August
    assert inputs.proposals == ()  # the decision was never pending at a time Kako looks from


async def test_the_search_stays_in_the_household(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    """A conversation of no session of this household, or another datapack: refused, unsearched."""
    household_id = await _demo(migrated)
    await _session(migrated, household_id, "conv-ours")
    meko = FakeMeko(datapack_id="other")
    async with migrated.connect() as conn:

        async def brief(conversation: str) -> None:
            await gather_brief(
                conn,
                meko,
                household_id=household_id,
                on=DEC_1,
                known_at=None,
                message="why do we keep cash on hand?",
                conversation_id=conversation,
                budget=3_000,
            )

        with pytest.raises(BriefStoreError, match="isn't one of this household's sessions"):
            await brief("conv-someone-elses")
        await conn.execute(
            text("UPDATE household SET meko_datapack_id = 'ours' WHERE id = :h"),
            {"h": household_id},
        )
        with pytest.raises(BriefStoreError, match="isn't on this household's datapack"):
            await brief("conv-ours")
        with pytest.raises(ValueError, match="out of its settings' bounds"):
            await gather_brief(
                conn,
                None,
                household_id=household_id,
                on=DEC_1,
                known_at=None,
                message="",
                conversation_id=None,
                budget=3_000,
                search_limit=50,
            )
    assert meko.calls == []


async def _session_with_turns(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    turns: list[tuple[uuid.UUID | None, str, str]],
    *,
    title: str = "Trying",
    started: datetime = datetime(2026, 12, 1, 3, tzinfo=UTC),
    topics: dict[int, tuple[str, str | None]] | None = None,
) -> uuid.UUID:
    """A session of the household with its turns kept as shown: (writer, message, reply), and the
    orchestrator's notes on some of them: turn number -> (topic, asks)."""
    session_id = uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO session (id, household_id, meko_conversation_id, title, household_date, "
            "started_at) VALUES (:id, :h, :c, :title, :d, :t)"
        ),
        {
            "id": session_id,
            "h": household_id,
            "c": uuid.uuid4().hex,
            "title": title,
            "d": DEC_1,
            "t": started,
        },
    )
    for n, (writer, message, reply) in enumerate(turns):
        await conn.execute(
            text(
                "INSERT INTO session_turn (id, session_id, meko_turn_seed, said_by, message, "
                "shown, created_at) VALUES (:id, :s, :seed, :by, :m, CAST(:shown AS jsonb), :t)"
            ),
            {
                "id": uuid.uuid4(),
                "s": session_id,
                "seed": f"t{n + 1}",
                "by": writer,
                "m": message,
                "shown": json.dumps({"reply": reply, "options": [], "changes": []}),
                "t": started + timedelta(hours=1 + n),
            },
        )
        if topics and n + 1 in topics:
            topic, asks = topics[n + 1]
            await conn.execute(
                text(
                    "INSERT INTO turn_context (id, session_id, meko_turn_seed, brief, "
                    "brief_tokens, history, topic, asks, created_at) VALUES (:id, :s, :seed, "
                    "'the brief', 3, CAST('{}' AS jsonb), :topic, :asks, :t)"
                ),
                {
                    "id": uuid.uuid4(),
                    "s": session_id,
                    "seed": f"t{n + 1}",
                    "topic": topic,
                    "asks": asks,
                    "t": started + timedelta(hours=1 + n),
                },
            )
    return session_id


async def test_the_session_state_and_earlier_sessions_stay_in_the_household(
    migrated: AsyncEngine,
) -> None:
    """Pim's sandbox, Nov 25. Who wrote the message must be a person of this household; the
    session's turns, the orchestrator's notes on them and the household's earlier sessions are read
    from Postgres (Meko on or off), only from this household."""
    household_id = await _demo(migrated)
    async with migrated.begin() as conn:
        jun = (
            await conn.execute(
                text("SELECT id FROM person WHERE household_id = :h AND display_name = 'Jun'"),
                {"h": household_id},
            )
        ).scalar_one()
        before = await _session_with_turns(
            conn,
            household_id,
            [(jun, "how hard should we pay the card?", "Two ways to go.")],
            title="Card talk",
            started=datetime(2026, 11, 30, 3, tzinfo=UTC),
            topics={1: ("paying down the card", None)},
        )
        question = await _session_with_turns(
            conn,
            household_id,
            [(None, "a test-set question", "its answer")],
            title="Agent test set q01 (specialists)",
            started=datetime(2026, 11, 30, 4, tzinfo=UTC),
        )
        ours = await _session_with_turns(
            conn,
            household_id,
            [
                (jun, "what if i lose my job", "Do you mean Jun's salary or Mara's?"),
                (jun, "Jun", "Got it."),
            ],
            topics={
                1: ("Jun losing his job", "Do you mean Jun's salary or Mara's?"),
                2: ("Jun losing his job", "Should I show the runway?"),
            },
        )
        other = uuid.uuid4()
        await conn.execute(
            text(
                "INSERT INTO household (id, name, currency, timezone, as_of_date, created_at) "
                "VALUES (:id, 'Another household', 'PHP', 'Asia/Manila', :d, now())"
            ),
            {"id": other, "d": DEC_1},
        )
        stranger = uuid.uuid4()
        await conn.execute(
            text(
                "INSERT INTO person (id, household_id, display_name, role) "
                "VALUES (:id, :h, 'Ana', 'adult')"
            ),
            {"id": stranger, "h": other},
        )
        theirs = await _session_with_turns(
            conn,
            other,
            [(stranger, "their words", "ok")],
            started=datetime(2026, 11, 29, 3, tzinfo=UTC),
        )

    async def brief(**extra: object) -> tuple[str, BriefInputs]:
        async with migrated.connect() as conn:
            made, inputs = await gather_brief(
                conn,
                None,
                household_id=household_id,
                on=DEC_1,
                known_at=None,
                message="just give me the simulation",
                conversation_id=None,
                budget=3_000,
                **extra,  # type: ignore[arg-type]
            )
        return made.text, inputs

    made, inputs = await brief(session_id=ours, speaker=jun)
    assert "## This session (kept by code)\nTrying: this message is turn 3." in made
    assert "Jun (adult) wrote this turn's message." in made
    assert '(Kako\'s note at turn 2): <data source="kako">Jun losing his job</data>' in made
    assert "Kako's last reply (turn 2) asked: " in made
    assert [(t.number, t.message, t.asks) for t in inputs.earlier] == [
        (1, "what if i lose my job", "Do you mean Jun's salary or Mara's?"),
        (2, "Jun", "Should I show the runway?"),
    ]
    assert "what if i lose my job" not in made  # the conversation goes to the orchestrator
    assert [(p.ref, p.title) for p in inputs.past_sessions] == [("S1", "Card talk")]
    assert "- S1: Card talk, Dec 1, 2026 (1 turn, Jun, not ended)" in made
    assert "About: paying down the card." in made
    assert "their words" not in made
    assert "a test-set question" not in made  # a question is asked on its own: never recapped
    _, asked = await brief(session_id=question)
    assert asked.past_sessions == ()  # … and given no earlier sessions
    assert "## This session" not in (await brief())[0]
    with pytest.raises(BriefStoreError, match="isn't one of this household's"):
        await brief(session_id=theirs)
    with pytest.raises(BriefStoreError, match="isn't a person of this household"):
        await brief(speaker=stranger)
    # The earlier session's own brief has no earlier session: it started first.
    _, first = await brief(session_id=before)
    assert first.past_sessions == ()
