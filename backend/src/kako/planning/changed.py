"""An option the household changed (docs/data-model.md, "Changing an option"): what it can put money
into, the amounts it typed read back, whether a month has that much, and what its own version is
called. The option Kako proposed stays as it was; the household's version stands beside it.

Pure: the turn's snapshot and the amounts in, plain text and centavos out.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from kako.agents.present import money
from kako.engine.figures import Run
from kako.engine.inputs import Inputs
from kako.facts.proposals import MAX_LABEL
from kako.facts.values import parse_money
from kako.planning.ways import BILL as TYPED

ALLOCATION: Final = "plan.allocation"
KINDS: Final = ("debt", "account", "goal")
MOST: Final = 100_000_000_00  # centavos: more than this a month is a slip of the finger


class ChangeRefused(ValueError):
    """The change can't be kept; the message says why, for the household to read."""


@dataclass(frozen=True)
class Thing:
    """Something a plan can put money into each month."""

    entity_id: uuid.UUID
    name: str
    kind: str
    proposed: int  # what the option puts into it, in centavos a month
    today: int  # what today's plan does


def as_typed(centavos: int) -> str:
    """An amount the way a person types it: 4,000 or 4,000.50."""
    return money(centavos).removeprefix("₱").removesuffix(".00")


def read_amount(text: str) -> int:
    """An amount a month as a person types it: 4000, 4,000.00 or ₱4,000. Nothing typed is ₱0."""
    typed = text.strip().removeprefix("₱").strip()
    if not typed:
        return 0
    if TYPED.match(typed) is None:
        raise ChangeRefused(f"an amount a month is in pesos, such as 4,000, not {text!r}")
    amount = parse_money(typed.replace(",", ""))
    if amount > MOST:
        raise ChangeRefused(f"{money(amount)} a month is too much to be meant")
    return amount


def _today(inputs: Inputs, entity_id: uuid.UUID) -> int:
    found = inputs.get(entity_id, ALLOCATION)
    return found.value if found is not None and isinstance(found.value, int) else 0


def things(inputs: Inputs, option: Mapping[uuid.UUID, int]) -> tuple[Thing, ...]:
    """What the household can put money into: each debt still owed, the emergency fund and each goal
    with an amount of its own, and anything the option or today's plan already pays into."""
    found = []
    for kind in KINDS:
        for e in inputs.open_entities(kind):
            today = _today(inputs, e.id)
            proposed = option.get(e.id, today)
            owed = inputs.get(e.id, "debt.balance")
            purpose = inputs.get(e.id, "account.purpose")
            open_to_it = (
                (kind == "debt" and owed is not None and owed.value != 0)
                or (kind == "account" and purpose is not None and purpose.value == "emergency")
                or (kind == "goal" and inputs.get(e.id, "goal.waits_for") is None)
            )
            if open_to_it or e.id in option or today:
                found.append(Thing(e.id, e.name, kind, proposed, today))
    return tuple(found)


def settle(
    label: str,
    options: Mapping[str, Mapping[uuid.UUID, int]],
    typed: Mapping[uuid.UUID, int],
    open_to: Sequence[Thing],
) -> dict[uuid.UUID, int]:
    """The household's own version of an option: its amounts, with the ones they typed in their
    place. An amount nobody named stays what today's plan has. Refused when it is an option as it
    stands."""
    today = {t.entity_id: t.today for t in open_to}
    for entity_id, amount in typed.items():
        if entity_id not in today:
            raise ChangeRefused("a plan can't put money into that")
        if not 0 <= amount <= MOST:
            raise ChangeRefused("an amount a month is ₱0 or more")
    option = options[label]
    changed = {e: v for e, v in {**option, **typed}.items() if e in option or v != today.get(e, 0)}
    month = _month(today, changed)
    for other, amounts in options.items():
        if _month(today, amounts) == month:
            raise ChangeRefused(
                "nothing is changed yet: accept the option as it is"
                if other == label
                else f"these are the amounts of {other!r}: accept that one instead"
            )
    return changed


def _month(
    today: Mapping[uuid.UUID, int], amounts: Mapping[uuid.UUID, int]
) -> dict[uuid.UUID, int]:
    return {e: v for e, v in {**today, **amounts}.items() if v}


def too_much(run: Run) -> str | None:
    """Why a month can't hold these amounts, or None when it can."""
    left = run.get("plan.unallocated")
    if not isinstance(left.value, int):
        return (
            "Kako can't tell what a month leaves over, so it can't tell whether these amounts fit"
        )
    if left.value < 0:
        return f"that is {money(-left.value)} a month more than the household has left to plan"
    return None


def label_of(
    label: str,
    option: Mapping[uuid.UUID, int],
    changed: Mapping[uuid.UUID, int],
    among: Sequence[Thing],
) -> str:
    """What the household's version is called: the option, but with the amounts that differ."""
    differ = [
        f"{money(changed.get(t.entity_id, t.today))} to {t.name}"
        for t in among
        if changed.get(t.entity_id, t.today) != option.get(t.entity_id, t.today)
    ]
    words = " and ".join(filter(None, [", ".join(differ[:-1]), *differ[-1:]]))
    full = f"{label}, but {words}"
    return full if len(full) <= MAX_LABEL else f"{label}, changed by the household"


__all__ = [
    "ChangeRefused",
    "Thing",
    "as_typed",
    "label_of",
    "read_amount",
    "settle",
    "things",
    "too_much",
]
