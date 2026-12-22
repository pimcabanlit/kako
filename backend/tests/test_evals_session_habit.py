"""The habit's effect on Session 4 (`evals/session_habit.py`): what each side recommended, compared
by the moves and never by the wording."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from kako.agents.shown import AllocationOut, CostOut, MekoTurnOut, OptionOut, SourceOut, TurnOut
from kako.evals.results import ResultsError
from kako.evals.session_habit import Side, read_session_habit, save_side

AT = datetime(2026, 12, 23, tzinfo=UTC)
SLOT = "fact:preference.habit:a-known-expense-is-coming-up-soon"


def _option(label: str, recommended: bool, **pesos: int) -> OptionOut:
    names = {"card": "Credit card", "fund": "Emergency fund"}
    return OptionOut(
        label=label,
        summary="",
        what_if="orch-W1",
        recommended=recommended,
        allocations=[
            AllocationOut(
                entity=key, name=names[key], centavos=n * 100, shown=f"₱{n:,}.00", spec="rest"
            )
            for key, n in pesos.items()
        ],
        sources=[],
        specialists=[],
        recommendation_ids=[],
    )


def _shown(*options: OptionOut, cites: str | None = None) -> TurnOut:
    return TurnOut(
        session_id=uuid.uuid4(),
        seed="s4:t2",
        reply="Hi Jun.",
        options=list(options),
        recommended=next((o.label for o in options if o.recommended), None),
        resolution=None,
        flagged=[],
        proposals=[],
        changes=[],
        not_proposed=[],
        replan=None,
        plan=None,
        calc_run_id=None,
        meko=MekoTurnOut(conversation_id=None, message_id=None, error=None, trace_url=None),
        cost=CostOut(model_calls=1, input_tokens=1, output_tokens=1, usd="0"),
        sources=[SourceOut(kind="fact", ref=cites, shown="")] if cites else [],
    )


def _save(path: Path, side: Side, shown: TurnOut, message: str = "All on the card?") -> None:
    save_side(side, shown, session="Session 4", message=message, at=AT, path=path)


def test_the_two_sides_differ_by_what_they_recommend(tmp_path: Path) -> None:
    path = tmp_path / "session-habit.json"
    assert read_session_habit(path) is None
    card = _option("A: all on the card", True, card=25050, fund=0)
    split = _option("B: split", False, card=10000, fund=15050)
    _save(path, "with", _shown(card, split, cites=SLOT))
    assert read_session_habit(path) is None  # one side is no comparison

    split_first = _option("A: split it", True, fund=15050, card=10000)
    _save(path, "without", _shown(split_first))
    found = read_session_habit(path)
    assert found is not None
    assert found.with_side.recommended == "A: all on the card"
    assert found.with_side.moves == (("Credit card", "₱25,050.00"),)  # nothing to the fund
    assert (found.with_side.cites_habit, found.without_side.cites_habit) == (True, False)
    assert found.differs

    # The same moves under another label are the same recommendation.
    _save(path, "without", _shown(_option("B: the card first", True, card=25050)))
    same = read_session_habit(path)
    assert same is not None
    assert not same.differs
    # And recommending nothing is not the same as recommending something.
    _save(path, "without", _shown(_option("A: all on the card", False, card=25050)))
    open_choice = read_session_habit(path)
    assert open_choice is not None
    assert (open_choice.without_side.recommended, open_choice.differs) == (None, True)


def test_a_side_of_another_message_is_dropped(tmp_path: Path) -> None:
    path = tmp_path / "session-habit.json"
    _save(path, "with", _shown())
    _save(path, "without", _shown(), message="Something else?")
    assert set(json.loads(path.read_text(encoding="utf-8"))) == {"session", "message", "without"}


def test_a_broken_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "session-habit.json"
    _save(path, "with", _shown())
    _save(path, "without", _shown())
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["with"]["moves"] = [["Credit card"]]
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ResultsError, match="moves isn't a list"):
        read_session_habit(path)
