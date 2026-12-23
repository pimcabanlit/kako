"""One bill, paid in different ways (docs/data-model.md, "Ways to pay a bill", W-1 to W-3). The
terms and the path with each are worked out by hand on the household of `test_engine_path.py`, then
the family's hospital bill is held to what the docs say of it."""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from kako.demo.files import FAMILY_DIR, read_demo
from kako.engine.dates import add_months
from kako.engine.path import walk
from kako.engine.ways import MAX_MONTHS, Terms, TermsError, Way, owes, pay, ways
from kako.facts.snapshot import take_snapshot
from kako.planning.ways import (
    read_bill,
    read_terms,
    set_apart,
    table,
    terms_words,
    way_row,
    without_it,
)
from tests.support.facts import HOUSEHOLD
from tests.support.villanueva import build
from tests.test_engine_path import ON, Family, _waiting
from tests.test_engine_path_properties import Drawn

NOW = Terms()
APP = Terms(Decimal(0), 4, Decimal("0.10"), Decimal("0.20"))
NOTE = Terms(Decimal("0.5"), 4)


def _family() -> Family:
    """₱50,000 in and ₱30,000 out; a ₱15,000 loan paid ₱5,000 a month, ₱3,000 of it its minimum;
    ₱40,000 in the fund, and ₱10,000 more a month. It goes home in month 3."""
    f = _waiting()
    f.says("preference.debt_strategy", "avalanche")
    return f


def _pay(f: Family, bill: int, terms: Terms = NOW, name: str = "The bill") -> Way:
    return pay(take_snapshot(HOUSEHOLD, f.facts, ON), f.entities, bill, name, terms)


# --- What a way costs ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bill", "terms", "expected"),
    [
        (70_000_00, Terms(), (70_000_00, 0, 0, 0)),
        # Half now, the other half in four payments of ₱5,000.
        (40_000_00, NOTE, (20_000_00, 20_000_00, 20_000_00, 5_000_00)),
        # To hand over ₱40,000 after keeping 20%, a lender lends ₱50,000. 10% of that a month for
        # four months is ₱20,000 more: ₱70,000 in all.
        (40_000_00, APP, (0, 50_000_00, 70_000_00, 17_500_00)),
        # A centavo of the bill is never lost: half of ₱100.01 is ₱50.01 now, ₱50.00 later, and a
        # payment rounds up, so the last one is the smaller.
        (100_01, Terms(Decimal("0.5"), 3), (50_01, 50_00, 50_00, 16_67)),
    ],
)
def test_what_is_owed(bill: int, terms: Terms, expected: tuple[int, int, int, int]) -> None:
    assert owes(bill, terms) == expected


@pytest.mark.parametrize(
    "terms",
    [
        {"down": Decimal("1.1")},
        {"down": Decimal(0)},  # nothing now and no payments
        {"down": Decimal(1), "months": 3},  # payments with nothing left to pay
        {"down": Decimal(0), "months": MAX_MONTHS + 1},
        {"down": Decimal(0), "months": -1},
        {"down": Decimal(0), "months": 6, "monthly": Decimal(6)},  # 600%, not 6%
        {"down": Decimal(0), "months": 6, "kept": Decimal(1)},  # nothing left to hand over
    ],
)
def test_terms_nobody_could_be_offered_are_refused(terms: dict[str, Decimal | int]) -> None:
    with pytest.raises(TermsError):
        Terms(**terms)  # type: ignore[arg-type]


def test_a_bill_is_more_than_nothing() -> None:
    with pytest.raises(TermsError, match="more than ₱0"):
        _pay(_family(), 0)


# --- What a way does to the path -----------------------------------------------------------------


def test_a_bill_paid_now_is_spending_in_the_first_month_only() -> None:
    f = _family()
    way = _pay(f, 40_000_00)
    # Month 1: of 50,000, 30,000 goes on living, 40,000 on the bill and 3,000 on the loan: 23,000
    # short, out of the fund's 40,000.
    first, second = way.path.months[:2]
    assert (first.expenses, first.from_savings, f.left(first, "Fund")) == (
        70_000_00, 23_000_00, 17_000_00,
    )  # fmt: skip
    assert (second.expenses, second.from_savings) == (30_000_00, 0)
    # The loan had no extra that month, so it takes a month more: 12,000, 7,000, 2,000, 0.
    assert [f.left(m, "Loan") for m in way.path.months[:4]] == [12_000_00, 7_000_00, 2_000_00, 0]
    # The fund: 17, 27, 37, 47, then 62 with the loan's 5,000. Three months of 18,000 are in it.
    assert f.left(way.path.months[4], "Fund") == 62_000_00
    assert (way.path.ready, way.path.ready_on, way.cost) == (5, date(2027, 6, 1), 0)


def test_a_goal_waits_for_the_last_payment_of_a_note() -> None:
    f = _family()
    way = _pay(f, 40_000_00, NOTE, "Note")
    # Month 1: living and the half paid now take all of the 50,000, so the loan's 3,000 and the
    # note's 5,000 come out of the fund.
    assert [m.from_savings for m in way.path.months] == [8_000_00, 0, 0, 0]
    assert [f.left(m, "Note") for m in way.path.months] == [15_000_00, 10_000_00, 5_000_00, 0]
    assert [f.left(m, "Fund") for m in way.path.months] == [
        32_000_00, 42_000_00, 52_000_00, 62_000_00,
    ]  # fmt: skip
    assert (way.path.ready, way.cost) == (4, 0)


def test_what_a_lender_charges_is_paid_before_anyone_goes_home() -> None:
    f = _family()
    way = _pay(f, 40_000_00, APP, "App")
    # 30,000 for living, 3,000 for the loan and 17,500 for the app is 500 short, four months long.
    assert [m.from_savings for m in way.path.months[:5]] == [500_00] * 4 + [0]
    assert [f.left(m, "App") for m in way.path.months[:4]] == [52_500_00, 35_000_00, 17_500_00, 0]
    # The loan only ever got its minimum: 12, 9, 6, 3 and gone in month 5.
    assert (way.path.ready, way.cost) == (6, 30_000_00)


def test_a_bill_isnt_blamed_for_savings_that_run_out_anyway() -> None:
    """₱60,000 out and ₱50,000 in, with ₱100,000 saved and no goal that waits: the savings end with
    or without the bill, and both are said."""
    f = Family()
    f.add("income", "Pay", {"income.monthly_net": 50_000_00})
    f.add("expense", "Living", {"expense.monthly_amount": 60_000_00, "expense.essential": "yes"})
    fund = {
        "account.balance": 100_000_00, "account.liquid": "yes", "account.purpose": "emergency",
        "plan.allocation": 0,
    }  # fmt: skip
    f.add("account", "Fund", fund)
    f.says("household.emergency_months_target", 6)
    names = {e.id: e for e in f.entities}
    without = walk(take_snapshot(HOUSEHOLD, f.facts, ON), f.entities)
    assert (without.goal_id, without.flag) == (None, "runs_out")
    line = "With no bill the plan stops anyway: the savings run out on the way."
    assert without_it(without, names) == line
    assert way_row(_pay(f, 1_00), names)[-1] == "can't be done: the savings run out on the way"

    waits = _family()
    snapshot = take_snapshot(HOUSEHOLD, waits.facts, ON)
    said = without_it(walk(snapshot, waits.entities), {e.id: e for e in waits.entities})
    assert said == "With no bill: Home for good: Apr 1, 2027, in 3 months."
    assert without_it(replace(without, flag=None), names) is None


def test_the_ways_are_set_beside_each_other_in_the_order_given() -> None:
    f = _family()
    snapshot = take_snapshot(HOUSEHOLD, f.facts, ON)
    offers = [("Now", Terms()), ("App", APP), ("Note", NOTE)]
    found = ways(snapshot, f.entities, 40_000_00, offers)
    assert walk(snapshot, f.entities).ready == 3  # with no bill
    assert [(w.name, w.path.ready, w.cost) for w in found] == [
        ("Now", 5, 0), ("App", 6, 30_000_00), ("Note", 4, 0),
    ]  # fmt: skip
    now, app, note = found
    assert set_apart(note, app) == "Note: 2 months sooner and ₱30,000.00 cheaper than App"
    assert set_apart(note, now) == "Note: 1 month sooner than Now"
    assert set_apart(app, note) is None
    # Nothing about the household itself was changed by asking.
    assert walk(snapshot, f.entities).ready == 3


def test_a_way_the_savings_can_t_carry_says_so() -> None:
    f = _family()
    way = _pay(f, 70_000_00)  # 53,000 short with 40,000 saved
    assert (way.path.ready, way.path.flag) == (None, "runs_out")
    names = {e.id: e for e in f.entities}
    assert way_row(way, names)[-1] == "can't be done: the savings run out on the way"
    note = _pay(f, 70_000_00, Terms(Decimal("0.3"), 6), "Note")
    assert note.path.ready is not None
    assert set_apart(note, way) is None  # one of them has no month to be sooner than


def test_two_debts_and_no_strategy_is_a_question_not_a_no() -> None:
    f = _waiting()  # one loan: it never needed to say which debt comes first
    way = _pay(f, 40_000_00, NOTE)
    assert way.path.flag == "strategy_missing"
    names = {e.id: e for e in f.entities}
    assert way_row(way, names)[-1] == "no month: no payoff strategy chosen"


@pytest.mark.parametrize("seed", range(60))
def test_every_payment_is_made_and_adds_up(seed: int) -> None:
    drawn = Drawn(seed, waits=seed % 2 == 0)
    rng = random.Random(seed)  # noqa: S311 - seeded so a failure repeats
    months = rng.randint(1, 24)
    terms = Terms(
        down=Decimal(rng.randint(0, 99)) / 100,
        months=months,
        monthly=Decimal(rng.randint(0, 10)) / 100,
        kept=Decimal(rng.randint(0, 30)) / 100,
    )
    bill = rng.randint(100_00, 100_000_00)
    snapshot = take_snapshot(HOUSEHOLD, drawn.facts, ON)
    way = pay(snapshot, drawn.entities, bill, "The bill", terms)
    assert way.now + way.owed == bill + way.cost
    assert way.cost >= 0
    if not terms.monthly and not terms.kept:
        assert way.cost == 0
    assert 0 <= way.payment * months - way.owed < months  # rounded up, by less than a centavo each
    paid = [m for month in way.path.months for m in month.moves if m.name == "The bill"]
    assert all(m.interest == 0 for m in paid)
    if paid and paid[-1].left == 0:
        assert sum(m.amount for m in paid) == way.owed
        assert len(paid) == -(-way.owed // way.payment)  # the lender's schedule, no sooner
    # In these 60, a dearer way of paying the same share now never gets anyone home sooner. In
    # 10,000 it happened once (docs/data-model.md).
    dearer = pay(
        snapshot, drawn.entities, bill, "The bill",
        replace(terms, monthly=terms.monthly + Decimal("0.05")),
    )  # fmt: skip
    if way.path.ready is None and way.path.flag == "runs_out":
        assert dearer.path.ready is None
    if dearer.path.ready is not None:
        assert way.path.ready is not None
        assert way.path.ready <= dearer.path.ready


# --- In words ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("terms", "words"),
    [
        (Terms(), "all of it now"),
        (
            Terms(Decimal("0.3"), 6),
            "30% now, the rest in 6 payments, one a month, with no interest",
        ),
        (
            Terms(Decimal(0), 6, Decimal("0.06"), Decimal("0.15")),
            "nothing now, all of it in 6 payments, one a month, with 6% of the loan added every "
            "month, and 15% of the loan kept by the lender first",
        ),
        (
            Terms(Decimal(0), 1, Decimal("0.015")),
            "nothing now, all of it in 1 payment a month later, with 1.5% of the loan added every "
            "month",
        ),
    ],
)
def test_the_terms_read_as_a_phrase(terms: Terms, words: str) -> None:
    assert terms_words(terms) == words


def test_terms_are_read_as_a_person_types_them() -> None:
    assert read_terms("0%", "6", "6%", "15%") == Terms(
        Decimal(0), 6, Decimal("0.06"), Decimal("0.15")
    )
    assert read_terms("30 %", " 6 ", "1.5%", "0%").monthly == Decimal("0.015")
    for typed, said in [
        (("30", "6", "0%", "0%"), "the share paid now is a percentage"),
        (("30%", "six", "0%", "0%"), "the payments are a whole number"),
        (("30%", "6", "-1%", "0%"), "the rate a month is a percentage"),
        (("30%", "6", "0%", "150%"), "the share a lender keeps is at least 0"),
    ]:
        with pytest.raises(TermsError, match=said):
            read_terms(*typed)


def test_a_bill_is_read_as_a_person_types_it() -> None:
    for typed in ("70000", "70,000", "₱70,000.00", " ₱ 70000.0 "):
        assert read_bill(typed) == 70_000_00
    for typed in ("7,00,00", "70k", "-5", "0", "70.005", ""):
        with pytest.raises(TermsError):
            read_bill(typed)


# --- The family's hospital bill ------------------------------------------------------------------


def test_lola_s_hospital_bill_three_ways() -> None:
    """The ₱70,000 of January 12, before the family has looked at its real months."""
    family = build(demo=read_demo(FAMILY_DIR))
    on = date(2027, 1, 12)
    snapshot = take_snapshot(HOUSEHOLD, family.facts, on)
    assert walk(snapshot, family.entities).ready_on == add_months(on, 13)
    offers = [
        ("All of it now", Terms()),
        ("Lending app", read_terms("0%", "6", "6%", "15%")),
        ("Instalment note", read_terms("30%", "6", "0%", "0%")),
    ]
    found = ways(snapshot, family.entities, 70_000_00, offers)
    names = {e.id: e for e in family.entities}
    assert table([way_row(w, names) for w in found]) == [
        "way to pay              now  then a month       for       costs",
        "All of it now    ₱70,000.00             -         -       ₱0.00  "
        "can't be done: the savings run out on the way",
        "Lending app           ₱0.00    ₱18,666.67  6 months  ₱42,000.00  "
        "Mara comes home for good: Jun 12, 2028",
        "Instalment note  ₱21,000.00     ₱8,166.67  6 months       ₱0.00  "
        "Mara comes home for good: Apr 12, 2028",
    ]
    assert set_apart(found[2], found[1]) == (
        "Instalment note: 2 months sooner and ₱42,000.00 cheaper than Lending app"
    )
