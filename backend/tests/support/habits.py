"""A habit the scripted finder hands in over the demo household's first three choices, and the blind
checker's readings of it."""

from __future__ import annotations

from typing import Any

from tests.support.models import calls

WHEN = "a family cost is coming"
DOES = "keeps cash for it instead of paying more on debt"
HABIT = f"When {WHEN}, the household {DOES}."
SLOT = "preference.habit:a-family-cost-is-coming"
QUOTES = {
    "c1": "The roof needs fixing before the big rains",
    "c2": "Lia starts school",
    "c3": "The family trip is coming in November",
}
KEY = "habits:2026-10-18"


def habit(when: str = WHEN, does: str = DOES) -> dict[str, Any]:
    evidence = [{"choice": c, "quote": q} for c, q in QUOTES.items()]
    return {"when": when, "does": does, "evidence": evidence}


def again(*sides: str, key: str) -> dict[str, Any]:
    """The checker reads an approved habit against c4, c5, …: `for`, `against` or `unrelated`."""
    readings = [
        {
            "habit": "h1",
            "choice": f"c{n}",
            "applied": "no" if side == "unrelated" else "yes",
            "did": "no" if side == "against" else "yes",
        }
        for n, side in enumerate(sides, start=4)
    ]
    checked = calls(("submit_readings", {"readings": readings}))
    return {f"{key}/again#1/1": checked, f"{key}/again#2/1": checked}


def script(*habits: dict[str, Any], against: str = "", key: str = KEY) -> dict[str, Any]:
    """The finder hands in these; the checker sees each in every choice but `against`."""
    readings = [
        {
            "habit": f"h{n}",
            "choice": c,
            "applied": "yes",
            "did": "no" if c == against else "yes",
        }
        for n in range(1, len(habits) + 1)
        for c in QUOTES
    ]
    checked = calls(("submit_readings", {"readings": readings}))
    return {
        f"{key}/find/1": calls(("submit_habits", {"habits": list(habits)})),
        f"{key}/check#1/1": checked,
        f"{key}/check#2/1": checked,
    }
