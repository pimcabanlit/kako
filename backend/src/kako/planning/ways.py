"""Ways to pay a bill, in words (`engine/ways.py`; docs/data-model.md, "Ways to pay a bill"): one
row a way, the plan with no bill beside them, what sets two ways apart, and terms read from what a
person typed. `kako bill` prints the rows.

Pure: the ways worked out and the household's rows in, plain text out.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Final

from kako.agents.present import day, money
from kako.engine.path import Path
from kako.engine.ways import Terms, TermsError, Way
from kako.facts.model import EntityRow
from kako.facts.values import parse_money
from kako.planning.path import reached, why_not

HEADS: Final = ("way to pay", "now", "then a month", "for", "costs", "")
BILL: Final = re.compile(r"^(\d+|\d{1,3}(,\d{3})+)(\.\d{1,2})?$")
CENT: Final = Decimal("0.01")
FINEST: Final = Decimal("0.0001")  # the most decimals a share is typed with
SHARE: Final = re.compile(r"^(\d{1,3}(?:\.\d{1,4})?) ?%$")


def read_bill(text: str) -> int:
    """An amount typed as a person writes it: 70000, 70,000.00 or ₱70,000."""
    typed = text.strip().removeprefix("₱").strip()
    if BILL.match(typed) is None:
        raise TermsError(f"the bill is an amount in pesos, such as 70,000, not {text!r}")
    bill = parse_money(typed.replace(",", ""))
    if bill <= 0:
        raise TermsError("a bill is more than ₱0")
    return bill


def read_share(text: str, what: str) -> Decimal:
    """A share typed as a percentage: 30%, 1.5%."""
    found = SHARE.match(text.strip())
    if found is None:
        raise TermsError(f"{what} is a percentage, such as 30%, not {text!r}")
    return Decimal(found[1]) / 100


def read_down(text: str, bill: int | None) -> Decimal:
    """What is paid now, as a share of the bill: typed as one (30%), or, when the bill is known, as
    an amount with its peso sign (₱21,000). A bare 30 is neither, and is refused."""
    if bill is None or not text.strip().startswith("₱"):
        return read_share(text, "the share paid now")
    typed = text.strip().removeprefix("₱").strip()
    if BILL.match(typed) is None:
        raise TermsError(f"what is paid now is an amount such as ₱21,000, not {text!r}")
    now = parse_money(typed.replace(",", ""))
    if now > bill:
        raise TermsError("what is paid now is more than the bill")
    return Decimal(now) / bill


def read_terms(
    down: str, months: str, monthly: str, kept: str, *, bill: int | None = None
) -> Terms:
    """Terms as a person types them: what is paid now (a share, or an amount of a `bill` that is
    known), the payments, the flat rate a month and the share the lender keeps."""
    if not months.strip().isdigit():
        raise TermsError(f"the payments are a whole number of months, not {months!r}")
    return Terms(
        down=read_down(down, bill),
        months=int(months),
        monthly=read_share(monthly, "the rate a month"),
        kept=read_share(kept, "the share the lender keeps"),
    )


def share(value: Decimal) -> str:
    """30%, 1.5%. One worked out from an amount may not end (₱10,000 of ₱70,000): about 14.29%."""
    percent = value * 100
    if percent != percent.quantize(FINEST):
        return f"about {percent.quantize(CENT)}%"
    return f"{percent.normalize():f}%"


def terms_words(terms: Terms) -> str:
    """The terms in one phrase: "30% now, the rest in 6 payments a month, with no interest"."""
    if terms.months == 0:
        return "all of it now"
    parts = [f"{share(terms.down)} now" if terms.down else "nothing now"]
    rest = "the rest" if terms.down else "all of it"
    times = (
        "1 payment a month later" if terms.months == 1 else f"{terms.months} payments, one a month"
    )
    parts.append(f"{rest} in {times}")
    parts.append(
        f"with {share(terms.monthly)} of the loan added every month"
        if terms.monthly
        else "with no interest"
    )
    if terms.kept:
        parts.append(f"and {share(terms.kept)} of the loan kept by the lender first")
    return ", ".join(parts)


def _when(way: Way, entities: Mapping[uuid.UUID, EntityRow]) -> str:
    goal = entities.get(way.path.goal_id) if way.path.goal_id else None
    if way.path.ready_on is not None and goal is not None:
        return f"{goal.name}: {day(way.path.ready_on)}"
    if way.path.flag is None:
        return ""
    why = why_not(way.path, entities)
    return f"can't be done: {why}" if way.path.flag == "runs_out" else f"no month: {why}"


def without_it(path: Path, entities: Mapping[uuid.UUID, EntityRow]) -> str | None:
    """The plan with no bill to pay, in one line: when the goal is reached, or what stops it anyway,
    so a way to pay isn't blamed for it. None when there is nothing to say."""
    if path.goal_id is None and path.flag is not None:
        return f"With no bill the plan stops anyway: {why_not(path, entities)}."
    return next((f"With no bill: {line}" for line in reached(path, entities)), None)


def comes_first(found: Sequence[Way], entities: Mapping[uuid.UUID, EntityRow]) -> str | None:
    """When the goal is reached before the bill's day, no way of paying moves it: what is compared
    then, and what isn't. None when the bill comes first."""
    if not found or not found[0].after_goal:
        return None
    line = next(iter(reached(found[0].path, entities)))
    return (
        f"{line} That is before this bill, so no way of paying it moves that day. Kako compares "
        "what each way costs, but not whether the savings can carry it by then."
    )


def way_row(way: Way, entities: Mapping[uuid.UUID, EntityRow]) -> tuple[str, ...]:
    """One way's figures, in the order of `HEADS`."""
    n = way.terms.months
    return (
        way.name,
        money(way.now),
        money(way.payment) if n else "-",
        ("1 month" if n == 1 else f"{n} months") if n else "-",
        money(way.cost),
        _when(way, entities),
    )


def table(rows: Sequence[tuple[str, ...]]) -> list[str]:
    """`HEADS` and the rows, lined up: names and words to the left, amounts to the right."""
    every = [HEADS, *rows]
    last = len(HEADS) - 1
    widths = [max(len(r[i]) for r in every) for i in range(len(HEADS))]
    return [
        "  ".join(
            c.ljust(w) if i == 0 else c if i == last else c.rjust(w)
            for i, (c, w) in enumerate(zip(row, widths, strict=True))
        ).rstrip()
        for row in every
    ]


def set_apart(better: Way, worse: Way) -> str | None:
    """How much sooner and how much cheaper one way is than another; None when it is neither."""
    parts = []
    if better.path.ready is not None and worse.path.ready is not None:
        sooner = worse.path.ready - better.path.ready
        if sooner > 0:
            parts.append(f"{sooner} month{'s' if sooner > 1 else ''} sooner")
    less = worse.cost - better.cost
    if less > 0:
        parts.append(f"{money(less)} cheaper")
    return f"{better.name}: {' and '.join(parts)} than {worse.name}" if parts else None


__all__ = [
    "HEADS",
    "comes_first",
    "read_bill",
    "read_down",
    "read_share",
    "read_terms",
    "set_apart",
    "share",
    "table",
    "terms_words",
    "way_row",
    "without_it",
]
