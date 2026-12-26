"""The attribute catalog (docs/data-model.md, "Attribute catalog").

Every fact names one attribute. The attribute fixes the kind of entity it describes (or the
household itself), the type of its value (and so the one `value_*` column that is set, V-01), and,
for text, the values it allows. A new attribute is added here and in the data model together.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Final, Literal

ValueType = Literal["money", "rate", "int", "date", "text"]
EntityKind = Literal["income", "expense", "debt", "account", "goal"]

# The value column each type is stored in.
VALUE_COLUMN: Final[dict[ValueType, str]] = {
    "money": "value_money",
    "rate": "value_rate",
    "int": "value_int",
    "date": "value_date",
    "text": "value_text",
}


@dataclass(frozen=True)
class Attribute:
    key: str
    # The entity kinds it may describe. Empty: a household-wide fact (entity_id is null).
    entity_kinds: frozenset[EntityKind]
    value_type: ValueType
    # For text: the values allowed. None: free text in the household's words.
    choices: frozenset[str] | None = None
    # For int: the smallest value allowed.
    minimum: int | None = None
    maximum: int | None = None
    # Whether several may hold at once, each about its own situation (`slot_of`).
    several: bool = False
    # Whether it is about one calendar month: from its first day to the next month's (V-19).
    one_month: bool = False

    @property
    def household_wide(self) -> bool:
        return not self.entity_kinds


def _a(
    key: str,
    kinds: tuple[EntityKind, ...],
    value_type: ValueType,
    *,
    choices: tuple[str, ...] | None = None,
    minimum: int | None = None,
    maximum: int | None = None,
    several: bool = False,
    one_month: bool = False,
) -> Attribute:
    return Attribute(
        key,
        frozenset(kinds),
        value_type,
        frozenset(choices) if choices is not None else None,
        minimum,
        maximum,
        several,
        one_month,
    )


YES_NO = ("yes", "no")

CATALOG: Final[dict[str, Attribute]] = {
    a.key: a
    for a in (
        _a("income.monthly_net", ("income",), "money"),
        _a("income.thirteenth_month", ("income",), "money"),
        _a("income.pay_day", ("income",), "int", minimum=1, maximum=31),
        _a("income.after_goal", ("income",), "money"),
        _a("income.actual", ("income",), "money", one_month=True),
        _a("expense.monthly_amount", ("expense",), "money"),
        _a("expense.after_goal", ("expense",), "money"),
        _a("expense.actual", ("expense",), "money", one_month=True),
        _a("expense.essential", ("expense",), "text", choices=YES_NO),
        _a("debt.balance", ("debt",), "money"),
        _a("debt.monthly_rate", ("debt",), "rate"),
        _a("debt.annual_rate", ("debt",), "rate"),
        _a("debt.minimum_payment", ("debt",), "money"),
        _a("account.balance", ("account",), "money"),
        _a("account.liquid", ("account",), "text", choices=YES_NO),
        _a("account.purpose", ("account",), "text", choices=("emergency", "general")),
        _a("goal.target_amount", ("goal",), "money"),
        _a("goal.target_date", ("goal",), "date"),
        _a("goal.saved_amount", ("goal",), "money"),
        _a("goal.priority", ("goal",), "int", minimum=1),
        _a("goal.waits_for", ("goal",), "text", choices=("debts", "fund", "debts_and_fund")),
        _a("plan.allocation", ("debt", "account", "goal"), "money"),
        _a("plan.leftover", (), "text", choices=("next", "keep")),
        _a("rule.fund_first", (), "money"),
        _a("rule.keep_free", (), "money"),
        _a("rule.at_least", ("debt", "account", "goal"), "money"),
        _a("rule.at_most", ("debt", "account", "goal"), "money"),
        _a("household.emergency_months_target", (), "int", minimum=1, maximum=24),
        _a(
            "preference.debt_vs_flexibility",
            (),
            "text",
            choices=("speed", "balanced", "flexibility"),
        ),
        _a("preference.debt_strategy", (), "text", choices=("avalanche", "snowball")),
        _a("preference.note", (), "text"),
        _a("constraint.note", (), "text"),
        _a("preference.habit", (), "text", several=True),
    )
}


# What only the path and the real months read, and the house rules, which come from a change the
# household made to a plan (docs/data-model.md, "House rules"). No agent proposes one, so the tools
# the agents are given (and the recordings made with them) stay as they are.
FILE_ONLY: Final = frozenset(
    {
        "goal.waits_for",
        "income.after_goal",
        "expense.after_goal",
        "plan.leftover",
        "income.actual",
        "expense.actual",
        "rule.fund_first",
        "rule.keep_free",
        "rule.at_least",
        "rule.at_most",
    }
)

RULE_PREFIX: Final = "rule."  # every house rule's attribute starts so


def attribute(key: str) -> Attribute:
    """The catalog entry for `key`; a KeyError names an attribute that isn't in the catalog."""
    try:
        return CATALOG[key]
    except KeyError:
        raise KeyError(f"{key!r} is not in the attribute catalog") from None


# --- Habits ------------------------------------------------------------------------------------
# A habit dreaming found and a person approved: always this one sentence, so its situation can be
# read back out of it. A household can have several, one for each situation.

HABIT: Final = "preference.habit"
HABIT_FORM: Final = re.compile(r"When (?P<when>[^\n]+?), the household (?P<does>[^\n]+)\.")
SITUATION_WORDS: Final = 10  # how much of a habit's situation names it in a ref


def habit_sentence(when: str, does: str) -> str:
    """A habit as it is kept: "When <situation>, the household <behaviour>."."""
    return f"When {when.strip().rstrip('.')}, the household {does.strip().rstrip('.')}."


def slot_of(key: str, value: object) -> str:
    """What holds one value at a time (V-02), and what names the fact in a ref: the attribute, or
    for one that may hold several, the attribute with its situation, such as
    `preference.habit:a-family-cost-is-coming`."""
    attr = CATALOG.get(key)
    if attr is None or not attr.several:
        return key
    match = HABIT_FORM.fullmatch(str(value))
    situation = match["when"] if match else str(value)
    plain = unicodedata.normalize("NFKD", situation).encode("ascii", "ignore").decode().lower()
    words = re.findall(r"[a-z0-9]+", plain.replace("'", ""))
    return f"{key}:{'-'.join(words[:SITUATION_WORDS]) or 'unnamed'}"


def attribute_of(slot: str) -> str:
    """The attribute a slot is of."""
    return slot.partition(":")[0]
