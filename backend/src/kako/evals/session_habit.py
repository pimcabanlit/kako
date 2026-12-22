"""The learned habit's effect on the demo's Session 4: the same two turns played on a household that
learned the habit and on one that never did, and what Kako recommends in each.

Each side is a demo-mode replay (`kako demo run --save-effect`, and with `--without-learning`), so
the comparison costs no model call and anyone can run it again. Code reads the last turn's answer:
the option recommended, if any, what it puts where each month, and whether the answer cites the
habit. The two differ when the moves recommended do, whatever the options are called; a side that
recommends nothing differs from one that does.

Saved to `data/test-set/results/session-habit.json`, which the metrics page reads.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Literal

from kako.agents.shown import OptionOut, TurnOut
from kako.evals.results import TEST_SET_RESULTS, ResultsError, load_json, text_of, when_of
from kako.facts.attributes import HABIT

SESSION_RESULTS: Final = TEST_SET_RESULTS / "session-habit.json"
Side = Literal["with", "without"]


@dataclass(frozen=True)
class SessionSide:
    """What Kako recommended on one side."""

    run_at: datetime
    recommended: str | None  # the option's label; None: it left the choice open
    moves: tuple[tuple[str, str], ...]  # what goes where each month: (name, "₱10,000.00")
    cites_habit: bool
    reply: str


@dataclass(frozen=True)
class SessionHabit:
    session: str
    message: str
    with_side: SessionSide
    without_side: SessionSide

    @property
    def differs(self) -> bool:
        return self.with_side.moves != self.without_side.moves


def _cites_habit(shown: TurnOut) -> bool:
    cited = [*shown.sources, *(s for o in shown.options for s in o.sources)]
    return any(s.ref.removeprefix("fact:").startswith(HABIT) for s in cited)


def _moves(option: OptionOut | None) -> list[list[str]]:
    """What the option puts where, an empty move left out, so its wording never matters."""
    allocations = option.allocations if option is not None else []
    return sorted([a.name, a.shown] for a in allocations if a.centavos)


def side_json(shown: TurnOut, *, at: datetime) -> dict[str, Any]:
    option = next((o for o in shown.options if o.recommended), None)
    return {
        "run_at": at.isoformat(timespec="seconds"),
        "recommended": option.label if option is not None else None,
        "moves": _moves(option),
        "cites_habit": _cites_habit(shown),
        "reply": shown.reply,
    }


def save_side(
    side: Side,
    shown: TurnOut,
    *,
    session: str,
    message: str,
    at: datetime,
    path: Path = SESSION_RESULTS,
) -> None:
    """Write one side, keeping the other when it was measured on the same message."""
    kept = load_json(path) or {}
    if (kept.get("session"), kept.get("message")) != (session, message):
        kept = {}
    kept = {"session": session, "message": message, **kept, side: side_json(shown, at=at)}
    path.write_text(json.dumps(kept, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def _side(raw: Any, where: str) -> SessionSide:
    if not isinstance(raw, dict):
        raise ResultsError(f"{where} is missing")
    recommended, moves, cites = raw.get("recommended"), raw.get("moves"), raw.get("cites_habit")
    if recommended is not None and not isinstance(recommended, str):
        raise ResultsError(f"{where}: recommended isn't an option's label")
    if not isinstance(moves, list) or not all(
        isinstance(m, list) and len(m) == 2 and all(isinstance(x, str) for x in m) for m in moves
    ):
        raise ResultsError(f"{where}: moves isn't a list of names and amounts")
    if not isinstance(cites, bool):
        raise ResultsError(f"{where}: cites_habit isn't yes or no")
    return SessionSide(
        when_of(raw, "run_at", where),
        recommended,
        tuple((m[0], m[1]) for m in moves),
        cites,
        text_of(raw, "reply", where),
    )


def read_session_habit(path: Path = SESSION_RESULTS) -> SessionHabit | None:
    """The saved comparison; None until both sides are measured."""
    raw = load_json(path)
    if raw is None or "with" not in raw or "without" not in raw:
        return None
    where = path.name
    return SessionHabit(
        text_of(raw, "session", where),
        text_of(raw, "message", where),
        _side(raw["with"], f"{where} (with)"),
        _side(raw["without"], f"{where} (without)"),
    )
