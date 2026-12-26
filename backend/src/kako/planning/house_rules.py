"""House rules in words (`engine/house_rules.py`; docs/data-model.md, "House rules").

Code writes every sentence, so a rule reads the same wherever it is shown: beside the change it came
from, in the question to the household, and next to a plan that breaks it. Pure.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from kako.agents.present import money
from kako.engine.house_rules import HouseRule


def rule_words(
    rule: HouseRule,
    names: Mapping[uuid.UUID, str],
    *,
    debts: frozenset[uuid.UUID] = frozenset(),
    full: int | None = None,
) -> str:
    """The rule as one sentence. `full`: what the emergency fund is filled to today, said when the
    rule is to fill it."""
    amount = money(rule.amount)
    if rule.kind == "fund_first":
        upto = "until it is full, at" if rule.amount == full else "until it holds"
        return f"Fill the emergency fund first, {upto} {amount}, before anything extra on the debts"
    if rule.kind == "keep_free":
        return f"Leave at least {amount} free every month, with no job"
    name = names[rule.entity_id] if rule.entity_id is not None else ""
    thing = name if "'s " in name else f"the {name}"  # Mika's college fund, the Credit card
    extra = " extra" if rule.entity_id in debts else ""
    where = f"on {thing}" if extra else f"into {thing}"
    if rule.kind == "at_least":
        return f"Put at least {amount}{extra} {where} every month"
    if rule.amount == 0:
        return f"Put nothing{extra} {where}"
    return f"Never put more than {amount}{extra} {where} in a month"
