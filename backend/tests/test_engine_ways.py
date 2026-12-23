"""One bill, paid in different ways (docs/data-model.md, "Ways to pay a bill", W-1 to W-3). The
terms and the path with each are worked out by hand on the household of `test_engine_path.py`, then
the family's hospital bill is held to what the docs say of it."""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from kako.demo.files import FAMILY_DIR, read_demo
from kako.engine.dates import add_months
from kako.engine.path import walk
from kako.engine.ways import MAX_MONTHS, Terms, TermsError, Way, owes, pay, ways
from kako.facts.snapshot import take_snapshot
from kako.planning.ways import (
    comes_first,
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


@pytest.mark.parametrize("day", [date(2027, 2, 1), date(2027, 2, 12), date(2027, 2, 28)])
def test_a_bill_ahead_falls_in_the_month_that_holds_its_day(day: date) -> None:
    f = _family()
    snapshot = take_snapshot(HOUSEHOLD, f.facts, ON)
    usual = walk(snapshot, f.entities).months[0]
    paid = pay(snapshot, f.entities, 40_000_00, "The bill", NOW, day)
    first, second, third = paid.path.months[:3]
    # Month 1 is the household's own: 5,000 on the loan and 10,000 into the fund's 40,000.
    assert (first.moves, first.expenses) == (usual.moves, 30_000_00)
    # Month 2: 70,000 out for living and the bill, and the loan's 3,000: 23,000 short.
    assert (second.expenses, second.from_savings, f.left(second, "Fund")) == (
        70_000_00, 23_000_00, 27_000_00,
    )  # fmt: skip
    assert (third.expenses, third.from_savings) == (30_000_00, 0)


@pytest.mark.parametrize(
    ("day", "opens", "home"),
    [
        (date(2027, 1, 1), 1, date(2027, 5, 1)),  # the last payment is due the day they go home
        (date(2027, 1, 12), 2, date(2027, 6, 1)),  # due May 12, so not home on May 1
        (date(2027, 1, 30), 2, date(2027, 6, 1)),
        (date(2027, 2, 1), 2, date(2027, 6, 1)),
    ],
)
def test_the_first_payment_is_a_month_after_the_bill(day: date, opens: int, home: date) -> None:
    """Each payment falls in the path's month that holds its day, so nobody goes home with a
    payment still due."""
    f = _family()
    snapshot = take_snapshot(HOUSEHOLD, f.facts, ON)
    note = pay(snapshot, f.entities, 40_000_00, "Note", NOTE, day)
    left = {m.number: f.left(m, "Note") for m in note.path.months if m.number in range(opens, 9)}
    assert list(left.values()) == [15_000_00, 10_000_00, 5_000_00, 0]
    assert all("Note" not in {x.name for x in m.moves} for m in note.path.months[: opens - 1])
    # The half paid at the desk is in the month of the bill itself.
    desk = next(m for m in note.path.months if m.expenses == 50_000_00)
    assert add_months(ON, desk.number - 1) <= day < desk.on
    assert note.path.ready_on == home
    assert add_months(day, 4) <= home


def test_a_goal_reached_before_the_bill_isnt_moved_by_it() -> None:
    """With no bill it is April 1: a bill after that day moves nothing, whatever its size, and
    one that falls due on it is still to be paid."""
    f = _family()
    snapshot = take_snapshot(HOUSEHOLD, f.facts, ON)
    own = walk(snapshot, f.entities)
    assert own.ready_on == date(2027, 4, 1)
    names = {e.id: e for e in f.entities}
    for day in (date(2027, 4, 2), date(2028, 11, 20)):
        for terms in (NOW, NOTE, APP):
            after = pay(snapshot, f.entities, 500_000_00, "The bill", terms, day)
            assert (after.after_goal, after.path) == (True, own)
            assert after.cost == _pay(f, 500_000_00, terms).cost
    assert comes_first([after], names) == (
        "Home for good: Apr 1, 2027, in 3 months. That is before this bill, so no way of paying it "
        "moves that day. Kako compares what each way costs, but not whether the savings can carry "
        "it by then."
    )
    small, large = (
        pay(snapshot, f.entities, bill, "The bill", NOW, date(2027, 4, 1))
        for bill in (5_000_00, 500_000_00)
    )
    assert (small.path.ready_on, small.path.flag) == (date(2027, 5, 1), None)
    assert (large.path.ready_on, large.path.flag) == (None, "runs_out")
    assert not small.after_goal
    assert comes_first([small], names) is None
    assert comes_first([], names) is None


def test_a_pay_that_ends_after_the_goal_doesnt_blame_a_bill_after_it() -> None:
    """The pay abroad ends in September, long after they are home: ₱100 in December doesn't make
    the savings run out on the way there."""
    f = _family()
    f.entities[:] = [
        replace(e, closed_on=date(2027, 9, 1)) if e.kind == "income" else e for e in f.entities
    ]
    snapshot = take_snapshot(HOUSEHOLD, f.facts, ON)
    way = pay(snapshot, f.entities, 100_00, "The bill", NOW, date(2027, 12, 10))
    assert (way.after_goal, way.path.flag) == (True, None)
    assert way.path.ready_on == walk(snapshot, f.entities).ready_on == date(2027, 4, 1)


def test_a_bill_isnt_before_the_day_the_path_starts() -> None:
    f = _family()
    snapshot = take_snapshot(HOUSEHOLD, f.facts, ON)
    with pytest.raises(TermsError, match="before the day the path starts"):
        pay(snapshot, f.entities, 40_000_00, "The bill", NOW, date(2026, 12, 31))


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
    # The same bill some months ahead: the months before it are the household's own, untouched.
    ahead = rng.randint(1, 18)
    later = pay(snapshot, drawn.entities, bill, "The bill", terms, add_months(ON, ahead))
    assert (later.now, later.owed, later.payment) == (way.now, way.owed, way.payment)
    usual = walk(snapshot, drawn.entities, months=ahead)
    for month, own in zip(later.path.months[:ahead], usual.months, strict=False):
        assert (month.moves, month.expenses, month.unplanned) == (
            own.moves, own.expenses, own.unplanned,
        )  # fmt: skip
    if later.after_goal:
        assert usual.ready is not None
        assert usual.ready < ahead
        assert later.path == walk(snapshot, drawn.entities)
    else:
        assert later.path.ready is None or later.path.ready > ahead
    # Nobody goes home with a payment still due, whatever the day of the bill.
    day = add_months(ON, ahead) + timedelta(days=rng.randint(1, 27))
    mid = pay(snapshot, drawn.entities, bill, "The bill", terms, day)
    waits = walk(snapshot, drawn.entities)
    if mid.path.ready_on is not None and not mid.after_goal:
        assert mid.path.ready_on > day
        assert waits.ready_on is None or waits.ready_on <= mid.path.ready_on
        owing = [m for month in mid.path.months for m in month.moves if m.name == "The bill"]
        if any(n.kind == "debts" for n in mid.path.needs):
            assert owing[-1].left == 0
            assert mid.path.ready_on >= add_months(day, len(owing))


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
    """The ₱70,000 of January 12, before the family has looked at its real months: from its own
    date, so the day with no bill is the one on its date screen."""
    family = build(demo=read_demo(FAMILY_DIR))
    snapshot = take_snapshot(HOUSEHOLD, family.facts, date(2026, 12, 3))
    assert walk(snapshot, family.entities).ready_on == date(2028, 1, 3)
    offers = [
        ("All of it now", Terms()),
        ("Lending app", read_terms("0%", "6", "6%", "15%")),
        ("Instalment note", read_terms("30%", "6", "0%", "0%")),
    ]
    found = ways(snapshot, family.entities, 70_000_00, offers, date(2027, 1, 12))
    names = {e.id: e for e in family.entities}
    assert table([way_row(w, names) for w in found]) == [
        "way to pay              now  then a month       for       costs",
        "All of it now    ₱70,000.00             -         -       ₱0.00  "
        "can't be done: the savings run out on the way",
        "Lending app           ₱0.00    ₱18,666.67  6 months  ₱42,000.00  "
        "Mara comes home for good: May 3, 2028",
        "Instalment note  ₱21,000.00     ₱8,166.67  6 months       ₱0.00  "
        "Mara comes home for good: Mar 3, 2028",
    ]
    assert set_apart(found[2], found[1]) == (
        "Instalment note: 2 months sooner and ₱42,000.00 cheaper than Lending app"
    )
