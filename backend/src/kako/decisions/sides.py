"""Which side of `preference.debt_vs_flexibility` each option of a plan takes, worked out in code.

Pure. The tags on the fixed list (`tags.py`, V-15) say what an option does with the money, so code
reads them from what each option puts where each month; no agent is asked, and nothing is guessed:

- `favours_speed`: it puts the most on debts, of options that differ in that.
- `favours_flexibility`: it puts the least on debts, and more into savings and goals than the
  options that favour speed.

An option between the two has no tag, and neither has any option of a plan whose options all put the
same on debts.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Monthly:
    """What an option comes to each month, in centavos."""

    to_debts: int  # extra payments, on top of the minimums
    kept: int  # into accounts and goals


def side_tags(options: Mapping[str, Monthly]) -> dict[str, tuple[str, ...]]:
    """Each option's tags, by its label."""
    tags: dict[str, tuple[str, ...]] = {label: () for label in options}
    amounts = {m.to_debts for m in options.values()}
    if len(amounts) < 2:
        return tags
    most, least = max(amounts), min(amounts)
    kept_by_fast = max(m.kept for m in options.values() if m.to_debts == most)
    for label, m in options.items():
        if m.to_debts == most:
            tags[label] = ("favours_speed",)
        elif m.to_debts == least and m.kept > kept_by_fast:
            tags[label] = ("favours_flexibility",)
    return tags
