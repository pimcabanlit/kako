"""Every plan tried in a session, through the API with a scripted model (docs/architecture.md,
"Every plan in a session"): Carlo asks if the plan is the best the family can do, code tries every
plan that fits in a sentence, and the answer cites the ones it speaks of. Nothing is written but the
turn, and the date screen, asked with the same bill and pause, shows the same figures."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import MakeSettings
from tests.integration.test_bill_api import _get, _kako, _rows
from tests.integration.test_bill_chat import _answer, _sent, _session, _turn
from tests.integration.test_lessons import _home
from tests.support.models import ScriptedBackend, calls

pytestmark = pytest.mark.integration

ASKS = (
    "Is our plan the best we can do to bring Mara home? What if the roof goes, ₱80,000, or there's "
    "no work for 5 months?"
)
THEIRS = {"bill": "said:80000", "without": "said:5", "what_ifs": []}
WRITTEN = ("fact", "decision", "proposal", "plan", "scenario")


async def test_carlo_asks_if_there_is_a_better_plan(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    home = await _home(migrated)
    before = [await _rows(home, table) for table in WRITTEN]
    async with _kako(home, make_settings) as api:
        screen = await _get(api, "every-plan?bill=80,000&without=5")
    today, best = screen["shown"][0], screen["shown"][1]
    reply = (
        f"None of the plans I had code try beats yours on every count. Mara comes home on the "
        f"same day either way. Keeping some back first comes up short in {best['short']} of the "
        f"{screen['bad']} bad months tried, instead of {today['short']}, and costs "
        f"{best['interest']} of interest instead of {today['interest']}."
    )
    wrong = "There is a plan that brings Mara home 7 months sooner."
    model = ScriptedBackend(
        {
            "t1/orchestrator/1": calls(("try_every_plan", THEIRS)),
            "t1/orchestrator/2": _answer(reply, ["tried:E1-1", "tried:E1-2", "said"]),
            # A plan nobody tried: the check doesn't know the number, and sends the answer back.
            "t2/orchestrator/1": calls(("try_every_plan", THEIRS)),
            "t2/orchestrator/2": _answer(wrong, ["tried:E1-1"]),
            "t2/orchestrator/3": _answer(reply, ["tried:E1-2"]),
            # Tried, and not spoken of: nothing to show.
            "t3/orchestrator/1": calls(("try_every_plan", THEIRS)),
            "t3/orchestrator/2": _answer("Ask me again after the roof is seen.", ["said"]),
        }
    )
    async with _kako(home, make_settings, model=model) as api:
        session = await _session(api)
        said = await _turn(api, session, home, ASKS)
        assert (said["flagged"], said["options"], said["changes"]) == ([], [], [])
        assert (said["kind"], said["labels"]) == ("advise", ["Scenario, nothing saved"])
        assert [s["kind"] for s in said["sources"]] == ["tried", "tried", "conversation"]
        (tried,) = said["tries"]
        assert (tried["bill"], tried["without"], tried["bad"]) == ("₱80,000.00", 5, screen["bad"])
        assert (tried["words"], tried["beaten"]) == (screen["words"], screen["beaten"])
        assert [_figures(row) for row in tried["rows"]] == [_figures(p) for p in screen["shown"]]
        assert "<data" not in str(tried)

        # What the model read: today's plan with its ref, and that nothing is saved.
        read = _sent(model, "t1/orchestrator/2").messages
        (told,) = [m.content for m in read if m.role == "tool"]
        assert "- tried:E1-1 Your plan today: done on" in told
        assert "nothing is saved" in told

        again = await _turn(api, session, home, ASKS)
        assert (again["flagged"], again["reply"]) == ([], reply)
        sent_back = _sent(model, "t2/orchestrator/3").messages[-1].content
        assert "7 months" in sent_back

        assert (await _turn(api, session, home, ASKS))["tries"] == []

        # Kept with the turn, for the screen to open again; the steps name the tool.
        turns = (await _get(api, f"sessions/{session}/turns"))["turns"]
        assert [len(t["answer"]["tries"]) for t in turns] == [1, 1, 0]
        assert turns[0]["answer"]["tries"] == [tried]
        assert turns[0]["steps"][0]["tool"] == "try_every_plan"
        assert "plans through" in turns[0]["steps"][0]["result_summary"]
    assert [await _rows(home, table) for table in WRITTEN] == before


def _figures(plan: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(plan[k] for k in ("title", "plan", "on", "interest", "short", "beside"))
