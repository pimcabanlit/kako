"""The demo's story played in time order (docs/build-plan.md, Phase 5b, task 3): Sessions 1 to 3 as
real conversations, each ending in an option accepted with the household's words, then what
dreaming learns from the three. The model is scripted, so this proves the machinery whatever the
recordings in data/recorded/ hold; test_demo_mode.py plays those."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kako.agents.chat import ChatReply
from kako.agents.recorded import RecordedCall, write_recording
from kako.db.fact_store import validate_household
from kako.demo.files import read_demo
from kako.demo.mode import (
    DemoModeError,
    Story,
    already_played,
    learn,
    prepare,
    replay_session,
)
from kako.demo.sessions import DemoSession, check_writes, read_learning, read_sessions
from kako.settings import get_settings
from tests.integration.test_demo_mode import demo_env as demo_env
from tests.integration.test_meko_adapter import throwaway_datapack
from tests.support.habits import habit, script
from tests.support.models import calls

pytestmark = pytest.mark.integration

CARD, CAR, FUND = "debt:credit-card", "debt:car-loan", "account:emergency-fund"
NOTHING = calls(("submit_claims", {"claims": []}))


def _put(**amounts: str) -> list[dict[str, str]]:
    refs = {"card": CARD, "car": CAR, "fund": FUND}
    return [{"entity": refs[k], "amount": v} for k, v in amounts.items()]


def _answer(
    seed: str, first: Any, second: Any, labels: tuple[str, str], source: str = "said"
) -> dict[str, ChatReply]:
    """A turn that tries two splits and offers both."""
    options = [
        {
            "label": label,
            "what_if": f"orch-W{n}",
            "summary": "Runs through the engine.",
            "sources": [f"figure:orch-W{n}:savings.months_to_target", source],
            "specialists": [],
        }
        for n, label in enumerate(labels, start=1)
    ]
    answer = {
        "reply": "Here are both ways.",
        "options": options,
        "recommended": "",
        "resolution": {"what_if": "", "rejected": "", "reason": ""},
        "why": "",
    }
    return {
        f"{seed}/orchestrator/1": calls(
            ("run_what_if", {"allocations": first}), ("run_what_if", {"allocations": second})
        ),
        f"{seed}/orchestrator/2": calls(("submit_answer", answer)),
    }


SCRIPT = {
    "session-1": {
        **_answer(
            "s1:t1",
            _put(car="said:5050", fund="none"),
            _put(car="none", fund="said:5050"),
            ("A: car loan early", "B: bigger buffer"),
        ),
        "dream:s1:t1/extract/1": NOTHING,
    },
    "session-2": {
        **_answer(
            "s2:t1",
            _put(card="rest", fund="none"),
            _put(card="said:4000", fund="rest"),
            ("A: all extra on the card", "B: split"),
        ),
        "dream:s2:t1/extract/1": NOTHING,
    },
    "session-3": _answer(
        "s3:t1",
        _put(card="rest", fund="none"),
        _put(card="fact:debt:credit-card/plan.allocation", fund="rest"),
        ("A: all on the card", "B: keep the split"),
        source="fact:debt:credit-card/plan.allocation",
    ),
    "learning": {
        "dream:s3:t1/extract/1": NOTHING,
        # The habit the story approves (changes.csv, row 6), found over the three choices.
        **script(
            habit(
                "a known expense is coming up soon",
                "keeps part of the extra money in the cash fund instead of putting it all on debt",
            )
        ),
    },
}


def _recorded(folder: Path, name: str) -> Path:
    path = folder / f"{name}.json"
    write_recording(path, {k: RecordedCall(k, "0" * 64, r) for k, r in SCRIPT[name].items()})
    return path


async def test_three_choices_in_the_app_and_what_dreaming_learns_from_them(
    migrated: AsyncEngine,
    demo_env: None,
    test_meko_url: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    demo = read_demo()
    sessions = tuple(
        replace(s, recording=_recorded(tmp_path, s.name))
        for s in read_sessions(people=frozenset(p.key for p in demo.people))
        if s.name in SCRIPT
    )
    check_writes(sessions, demo)
    learning = read_learning(demo=demo, recorded=tmp_path)
    assert learning is not None
    _recorded(tmp_path, "learning")
    async with throwaway_datapack(test_meko_url) as datapack_id:
        monkeypatch.setenv("KAKO_MEKO_DATAPACK_ID", datapack_id)
        get_settings.cache_clear()
        await _play(migrated, sessions, learning)
    get_settings.cache_clear()


async def _play(engine: AsyncEngine, sessions: tuple[DemoSession, ...], learning: Any) -> None:
    demo, settings = read_demo(), get_settings()
    prepared = await prepare(engine, settings, demo)
    story = Story(engine, demo, prepared, sessions, skip={learning.writes})
    chosen = []
    for session in sessions:
        assert not await already_played(engine, demo, session, prepared.household_id)
        await story.until(session.known_at)
        played = await replay_session(engine, settings, demo, session, prepared.household_id)
        chosen += [(c.by, c.option, c.words) for c in played.accepted]
        assert await already_played(engine, demo, session, prepared.household_id)
    assert chosen == [
        (
            "Jun",
            "B: bigger buffer",
            "The roof needs fixing before the big rains, and we want the cash ready for it.",
        ),
        ("Mara", "B: split", "Lia starts school and we want cash on hand."),
        (
            "Jun",
            "B: keep the split",
            "The family trip is coming in November, and we want cash for it.",
        ),
    ]
    await story.until(learning.dreamt_at)
    learned = await learn(engine, settings, demo, learning, prepared.household_id)
    assert (learned.already, learned.promoted, learned.shared) == (False, 2, 2)
    await story.rest()

    async with engine.connect() as conn:
        assert await validate_household(conn, prepared.household_id) == []
        decisions = list(
            await conn.execute(
                text(
                    "SELECT s.title, d.question, d.status, o.tags FROM decision d "
                    "JOIN session s ON s.id = d.session_id "
                    "JOIN decision_option o ON o.id = d.chosen_option_id ORDER BY d.valid_from"
                )
            )
        )
        plans = list(
            (await conn.execute(text("SELECT status FROM plan ORDER BY version"))).scalars()
        )
        facts = (await conn.execute(text("SELECT count(*) FROM fact"))).scalar_one()
        as_of = (await conn.execute(text("SELECT as_of_date FROM household"))).scalar_one()
    # One decision a session, in the question's own words. Each later choice leaves the amounts of
    # the one before it standing, so all three are in force.
    assert [tuple(d) for d in decisions] == [
        (told.session, told.question, "active", ["favours_flexibility"]) for told in demo.decisions
    ]
    assert plans == ["replaced", "replaced", "accepted"]
    # The story ends where `kako demo load` ends: every row of changes.csv, once.
    assert facts == len(demo.facts) + sum(c.kind != "life_event" for c in demo.changes)
    assert as_of.isoformat() == "2026-12-01"


async def test_a_choice_no_option_offers_is_refused(
    migrated: AsyncEngine, demo_env: None, tmp_path: Path
) -> None:
    demo, settings = read_demo(), get_settings()
    (one,) = (
        s
        for s in read_sessions(people=frozenset(p.key for p in demo.people))
        if s.name == "session-1"
    )
    turn = one.turns[0]
    assert turn.accept is not None
    other = replace(turn, accept=replace(turn.accept, amounts={"card": 100}))
    session = replace(one, recording=_recorded(tmp_path, "session-1"), turns=(other,))
    prepared = await prepare(migrated, settings, demo)
    await Story(migrated, demo, prepared, [session]).until(session.known_at)
    with pytest.raises(DemoModeError, match="no option comes to the amounts the story accepts"):
        await replay_session(migrated, settings, demo, session, prepared.household_id)
