"""What an unfinished turn has been told (`agents.journal`), and how the model manager and the
turn's searches use it: a finished call is never asked, or paid for, twice."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from sqlalchemy.exc import OperationalError

from kako.agents.ask import _outside
from kako.agents.chat import (
    ChatReply,
    ChatRequest,
    Message,
    ToolCall,
    reply_from_json,
    reply_to_json,
)
from kako.agents.journal import MemoryJournal
from kako.agents.model_manager import ModelError, ModelManager, SpendRefused, TurnBudgetSpent
from kako.agents.orchestrator import OrchestratorError
from kako.agents.recorded import RecordingError
from kako.agents.remembered import remembering, remembering_family
from kako.agents.spend import MemoryLlmLog
from kako.lessons.document import Found, found_from_json, found_to_json
from kako.meko.client import MekoError
from kako.meko.fake import FakeMeko
from kako.settings import Settings
from tests.conftest import MakeSettings
from tests.support.models import ScriptedBackend, says
from tests.test_agents_bills import FROM_JUN

KEY = "t1/debt#1/1"
UPKEEP = "kako:upkeep"


class Killed(BaseException):
    """The process dies here."""


def ask(text: str = "How hard should we pay down the card?") -> ChatRequest:
    return ChatRequest(tier="fast", messages=(Message("user", text),), max_output_tokens=500)


@pytest.fixture
def settings(make_settings: MakeSettings) -> Settings:
    return make_settings(model_strong="kako-strong", model_fast="kako-fast")


def manager(
    settings: Settings, backend: ScriptedBackend, journal: MemoryJournal
) -> tuple[ModelManager, MemoryLlmLog]:
    async def no_wait(_: float) -> None:
        return None

    log = MemoryLlmLog()
    return ModelManager(settings, backend, log, journal=journal, sleep=no_wait), log


async def test_a_finished_call_is_not_asked_again(settings: Settings) -> None:
    journal = MemoryJournal()
    first, _ = manager(settings, ScriptedBackend({KEY: says("Card first.")}), journal)
    reply = await first.chat(ask(), turn=first.turn("t1"), agent="debt", key=KEY)
    assert [r.outcome for r in journal.records] == ["ok"]  # the reply and its row, together

    after = journal.next_attempt()
    nobody = ScriptedBackend({})  # a model that would fail the test if it were asked
    second, log = manager(settings, nobody, after)
    turn = second.turn("t1")
    assert await second.chat(ask(), turn=turn, agent="debt", key=KEY) == reply
    assert nobody.requests == []
    assert after.reused == 1
    assert (after.records, log.records) == ([], [])  # not a call: nothing logged, nothing charged
    # It still counts toward the turn's tokens, so stopping never buys a turn a bigger budget.
    assert turn.tokens_used == reply.total_tokens


async def test_a_reply_is_never_given_to_a_question_it_did_not_answer(settings: Settings) -> None:
    journal = MemoryJournal()
    first, _ = manager(settings, ScriptedBackend({KEY: says("Card first.")}), journal)
    await first.chat(ask("We owe ₱86,000."), turn=first.turn("t1"), agent="debt", key=KEY)

    after = journal.next_attempt()
    backend = ScriptedBackend({KEY: says("Read again.")})
    second, _ = manager(settings, backend, after)
    reply = await second.chat(  # the same call of the turn, after a fact has changed
        ask("We owe ₱60,000."), turn=second.turn("t1"), agent="debt", key=KEY
    )
    assert reply.text == "Read again."
    assert backend.keys() == [KEY]
    assert after.reused == 0


async def test_a_call_is_written_down_with_its_worst_case_before_it_is_sent(
    settings: Settings,
) -> None:
    journal = MemoryJournal()

    class Dies(ScriptedBackend):
        async def chat(self, request: ChatRequest, *, deployment: str, key: str) -> ChatReply:
            (call,) = journal.out.values()
            assert (call.key, call.agent, call.deployment) == (KEY, "debt", "kako-fast")
            assert call.request_sha256 == request.digest()
            raise Killed

    models, _ = manager(settings, Dies({}), journal)
    request = ask()
    turn = models.turn("t1")
    with pytest.raises(Killed):
        await models.chat(request, turn=turn, agent="debt", key=KEY)
    (call,) = journal.out.values()  # still out: nobody will ever know if it was billed
    assert call.worst_tokens == request.estimated_input_tokens() + 500
    assert call.worst_cost_usd > Decimal(0)
    assert journal.records == []
    assert turn.tokens_reserved == 0


async def test_a_failed_attempt_leaves_nothing_to_reuse(settings: Settings) -> None:
    journal = MemoryJournal()
    busy = ModelError("RateLimitError: 429", retryable=True)
    models, _ = manager(settings, ScriptedBackend({KEY: [busy, says("ok")]}), journal)
    await models.chat(ask(), turn=models.turn("t1"), agent="debt", key=KEY)
    assert [r.outcome for r in journal.records] == ["error", "ok"]
    assert journal.out == {}
    assert len(journal.replies) == 1

    journal = MemoryJournal()
    models, _ = manager(settings, ScriptedBackend({KEY: ModelError("400")}), journal)
    with pytest.raises(ModelError):
        await models.chat(ask(), turn=models.turn("t1"), agent="debt", key=KEY)
    assert (journal.out, journal.replies) == ({}, {})


async def test_a_refused_call_is_never_written_as_asked(make_settings: MakeSettings) -> None:
    settings = make_settings(model_fast="kako-fast", turn_token_budget=1_000)
    journal = MemoryJournal()
    models, log = manager(settings, ScriptedBackend({}), journal)
    long = ask("How hard should we pay down the card? " * 100)
    with pytest.raises(TurnBudgetSpent):
        await models.chat(long, turn=models.turn("t1"), agent="debt", key=KEY)
    assert journal.out == {}
    assert [r.outcome for r in log.records] == ["budget_exceeded"]


def test_a_reply_comes_back_whole() -> None:
    """Thinking blocks and all: the next call of the loop must send them back unchanged."""
    reply = ChatReply(
        "claude",
        "Let me check.",
        (ToolCall("toolu_1", "get_figures", '{"refs": ["debt.payoff_months"]}'),),
        1_200,
        80,
        900,
        finish_reason="tool_calls",
        latency_ms=2_100,
        cache_write_tokens=40,
        blocks=(
            {"type": "thinking", "thinking": "", "signature": "c2lnbmVk"},
            {"type": "tool_use", "id": "toolu_1", "name": "get_figures", "input": {}},
        ),
    )
    assert reply_from_json(json.loads(json.dumps(reply_to_json(reply)))) == reply


async def test_a_search_is_made_once_in_a_turn_however_many_attempts() -> None:
    meko = FakeMeko()
    conversation = await meko.create_conversation(agent_id="kako:orchestrator", title="t")
    await meko.add_memory(conversation, "The card is ₱86,000 today", {"n": 1}, agent_id=UPKEEP)
    journal = MemoryJournal()
    first = remembering(meko, journal)
    assert first is not None
    found = await first.search_context(conversation, "the card", agent_id="kako:debt", limit=3)
    assert found.memories

    await meko.add_memory(conversation, "A newer card memory", {}, agent_id=UPKEEP)
    second = remembering(meko, journal.next_attempt())
    assert second is not None
    assert (
        await second.search_context(conversation, "the card", agent_id="kako:debt", limit=3)
        == found
    )
    assert meko.calls.count("context_search") == 1
    other = await second.search_context(conversation, "the card", agent_id="kako:goals", limit=3)
    assert meko.calls.count("context_search") == 2  # another agent's search is its own
    assert len(other.memories) == 2
    assert remembering(None, journal) is None


async def test_the_familys_lessons_are_looked_up_once() -> None:
    asked: list[tuple[str, str]] = []

    async def family(place: str, bill: str) -> tuple[Found, ...]:
        asked.append((place, bill))
        return (FROM_JUN,)

    journal = MemoryJournal()
    first = remembering_family(family, journal)
    assert first is not None
    assert await first("San Roque Hospital", "hospital") == (FROM_JUN,)
    second = remembering_family(family, journal.next_attempt())
    assert second is not None
    assert await second("San Roque Hospital", "hospital") == (FROM_JUN,)
    assert asked == [("San Roque Hospital", "hospital")]
    assert found_from_json(json.loads(json.dumps(found_to_json(FROM_JUN)))) == FROM_JUN


@pytest.mark.parametrize(
    ("failure", "may_pass"),
    [
        (ModelError("503"), True),
        (MekoError("connection refused"), True),
        (OperationalError("SELECT 1", {}, Exception("server closed")), True),
        (ConnectionResetError(), True),
        (SpendRefused("today's cap"), True),  # tomorrow
        (TurnBudgetSpent("the turn's own budget"), False),
        (RecordingError("no reply recorded"), False),
        (OrchestratorError("stopped with no answer"), False),
        (ValueError("a bug"), False),
    ],
)
def test_what_stops_a_turn_and_what_fails_it(failure: Exception, may_pass: bool) -> None:
    assert _outside(failure) is may_pass
