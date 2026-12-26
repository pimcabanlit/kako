"""What a household's change to a plan tells Kako (docs/data-model.md, "House rules", H-3).

A family changes an option Kako proposed and says why. Code lists the house rules that change could
stand for (`engine.house_rules.candidates`); a model reads the family's words and picks one, or says
that it was only for this time, or that the words don't say (`read_change.py`). It can't write a
rule or an amount of its own, and its answer needs their exact words behind it (`parse_heard`).
Whatever it picks is only a suggestion: a person says yes.

Pure: no database, model or clock.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from kako.agents.present import money
from kako.engine.house_rules import HouseRule, Split, candidates
from kako.facts.evidence import quote_pool
from kako.planning.house_rules import rule_words

THIS_TIME: Final = "this_time"
CANT_TELL: Final = "cant_tell"
MAX_WORDS: Final = 600  # the most of their words a prompt holds
MIN_QUOTE: Final = 10  # characters: a word or two is in anybody's words, and shows nothing
SMALLEST: Final = 100  # pesos: a smaller number in their words is a day or a count, not an amount
YEARS: Final = range(1990, 2101)


class ChangeError(ValueError):
    """What the model handed in can't be used, and why (it is told, once)."""


@dataclass(frozen=True)
class Change:
    """One option Kako proposed, as the household changed it."""

    question: str
    words: str  # why, in their words
    names: Mapping[uuid.UUID, str]
    proposed: Split
    changed: Split
    held: tuple[HouseRule, ...] = ()  # the house rules they kept when Kako proposed it

    @property
    def full(self) -> int | None:
        """What the emergency fund is filled to."""
        s = self.changed
        room = s.room.get(s.fund) if s.fund is not None else None
        return None if room is None else s.savings + room

    @property
    def rules(self) -> tuple[HouseRule, ...]:
        return candidates(self.proposed, self.changed, said_amounts(self.words), self.held)

    def in_words(self, rule: HouseRule) -> str:
        return rule_words(rule, self.names, debts=self.changed.debts, full=self.full)

    def amount_from(self, rule: HouseRule) -> str:
        """Where the rule's amount comes from, in a sentence: never worked out by anybody."""
        amount = money(rule.amount)
        if rule.amount in said_amounts(self.words):
            return f"{amount} is the amount you said."
        if rule.kind == "fund_first":
            return f"{amount} is what the emergency fund is filled to."
        if rule.kind == "keep_free":
            return f"{amount} is what your version leaves with no job each month."
        name = self.names[rule.entity_id] if rule.entity_id is not None else ""
        return f"{amount} a month is what your version puts into {name}."


@dataclass(frozen=True)
class Heard:
    """What the words were read as: a rule, only this time, or not said."""

    answer: str  # `this_time`, `cant_tell` or `rule`
    rule: HouseRule | None = None
    quote: str = ""  # their exact words behind it


def said_amounts(words: str) -> frozenset[int]:
    """The peso amounts in somebody's words, in centavos ("₱60,000", "60k"). A day, a count of
    months and a year are left out."""
    return frozenset(
        int(n * 100)
        for n in quote_pool([words]).numbers
        if n >= SMALLEST and n * 100 == int(n * 100) and n not in YEARS
    )


def _same(text: str) -> str:
    return " ".join(text.split()).casefold()


def parse_heard(raw: Mapping[str, Any], words: str, rules: Sequence[HouseRule]) -> Heard:
    """The model's answer, checked: one that was offered, with words they really said."""
    answer, quote = raw.get("answer"), raw.get("quote")
    if not isinstance(answer, str) or not isinstance(quote, str):
        raise ChangeError("answer and quote are both words")
    if answer == CANT_TELL:
        return Heard(CANT_TELL)
    if not quote.strip() or _same(quote) not in _same(words):
        raise ChangeError("quote must be copied exactly from what they said")
    quote = " ".join(quote.split())
    if len(quote) < MIN_QUOTE:
        raise ChangeError("quote must be the part of their words that shows it, not a word of it")
    if answer == THIS_TIME:
        return Heard(THIS_TIME, quote=quote)
    refs = {f"r{n}": r for n, r in enumerate(rules, start=1)}
    if answer not in refs:
        raise ChangeError(f"answer is one of {', '.join([*refs, THIS_TIME, CANT_TELL])}")
    return Heard("rule", refs[answer], quote)


__all__ = [
    "CANT_TELL",
    "MAX_WORDS",
    "MIN_QUOTE",
    "THIS_TIME",
    "Change",
    "ChangeError",
    "Heard",
    "parse_heard",
    "said_amounts",
]
