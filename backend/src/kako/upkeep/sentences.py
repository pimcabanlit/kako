"""The one sentence Kako keeps in Meko for a fact (docs/data-model.md, "What Kako keeps in Meko").

Pure: no database, Meko or clock. A sentence names the household and the thing in full, because
Meko's search boosts named entities, and carries the dates in its words, because Meko keeps a
memory's metadata on update but can't change it. A fact in force reads in the present tense; a
replaced one in the past tense, with the day it ended ("until Nov 30, 2026"); a retracted fact has
no sentence: its memory is deleted. Memories are context for agents, never the source of a number:
figures come from the engine.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Final

from kako.agents.present import day, fact_value
from kako.engine.house_rules import HouseRule
from kako.engine.months import ACTUAL
from kako.facts.attributes import HABIT
from kako.facts.model import EntityRow, FactRow
from kako.planning.house_rules import KIND_OF, rule_words

# What each attribute is, in plain words, after the thing it describes.
PHRASES: Final[dict[str, str]] = {
    "income.monthly_net": "take-home pay a month",
    "income.thirteenth_month": "13th-month pay",
    "income.pay_day": "pay day (day of the month)",
    "income.after_goal": "take-home pay a month once the goal is reached",
    "income.actual": "what came in that month",
    "expense.monthly_amount": "amount a month",
    "expense.actual": "what it came to that month",
    "expense.after_goal": "amount a month once the goal is reached",
    "expense.essential": "essential (yes or no)",
    "debt.balance": "balance",
    "debt.monthly_rate": "interest rate",
    "debt.annual_rate": "interest rate",
    "debt.minimum_payment": "minimum payment a month",
    "account.balance": "balance",
    "account.liquid": "available at short notice (yes or no)",
    "account.purpose": "purpose",
    "goal.target_amount": "target amount",
    "goal.target_date": "target date",
    "goal.saved_amount": "amount saved",
    "goal.priority": "priority among goals (1 is first)",
    "goal.waits_for": "what it waits for",
    "plan.allocation": "planned amount a month",
    "plan.leftover": "place for what a month leaves over",
    "rule.fund_first": "savings to have before anything extra goes on the debts",
    "rule.keep_free": "amount to leave free each month",
    "rule.at_least": "least to put here each month",
    "rule.at_most": "most to put here each month",
    "household.emergency_months_target": "emergency fund target, in months of essential spending",
    "preference.debt_vs_flexibility": (
        "preference between paying debt off faster (speed) and keeping cash on hand (flexibility)"
    ),
    "preference.debt_strategy": "debt payoff strategy",
    "preference.note": "preference, in its own words",
    "constraint.note": "constraint, in its own words",
    "preference.habit": "habit, found by dreaming",
}


def subject(fact: FactRow, entity: EntityRow | None) -> str:
    """What the fact is about, in words: "Mara's salary (take-home pay a month)"."""
    phrase = PHRASES.get(fact.attribute, fact.attribute)
    return f"{entity.name} ({phrase})" if entity is not None else f"the household's {phrase}"


def _habit_sentence(fact: FactRow, household: str, habit: str) -> str:
    """A habit is a sentence already: it is kept whole, with whose it is and since when."""
    if fact.status == "replaced" and fact.valid_to is not None:
        until = fact.valid_to - timedelta(days=1)
        return (
            f"In the {household}, from {day(fact.valid_from)} until {day(until)}, "
            f"this habit held: {habit}"
        )
    return f"In the {household}, from {day(fact.valid_from)}, this habit holds: {habit}"


def _rule_sentence(fact: FactRow, household: str, entity: EntityRow | None) -> str:
    """A house rule is a sentence of its own too."""
    rule = HouseRule(KIND_OF[fact.attribute], fact.value_money or 0, fact.entity_id)
    names = {entity.id: entity.name} if entity is not None else {}
    debts = frozenset(e for e in names if entity is not None and entity.kind == "debt")
    words = rule_words(rule, names, debts=debts)
    if fact.status == "replaced" and fact.valid_to is not None:
        until = fact.valid_to - timedelta(days=1)
        return (
            f"In the {household}, from {day(fact.valid_from)} until {day(until)}, "
            f"this house rule held for every plan: {words}."
        )
    return (
        f"In the {household}, from {day(fact.valid_from)}, "
        f"this house rule holds for every plan: {words}."
    )


def fact_sentence(fact: FactRow, household: str, entity: EntityRow | None) -> str | None:
    """The fact as one sentence, or None for a retracted fact (Meko must not find it again) and
    for what one month came to (a statement's row, not something to remember: what the months
    taught is a fact of its own).
    A preference shared in collective memory is its sentence while in force, kept as it was."""
    if fact.status == "retracted" or fact.attribute in ACTUAL.values():
        return None
    subject_ = subject(fact, entity)
    value = fact_value(fact)
    if fact.attribute == HABIT:
        return _habit_sentence(fact, household, value)
    if fact.attribute in KIND_OF:
        return _rule_sentence(fact, household, entity)
    if fact.status == "replaced" and fact.valid_to is not None:
        until = fact.valid_to - timedelta(days=1)  # valid_to is the replacement's first day
        return (
            f"In the {household}, from {day(fact.valid_from)} until {day(until)}, "
            f"{subject_} was {value}."
        )
    return f"In the {household}, from {day(fact.valid_from)}, {subject_} is {value}."
