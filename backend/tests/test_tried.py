"""Every plan tried (docs/data-model.md, "Every plan tried", T-1 to T-5): a plan that fits in a
sentence and a bad month worked out by hand, then the search held to the path walked the long way
round, and to what the docs say of the two households."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from kako.demo.files import FAMILY_DIR, read_demo
from kako.engine.path import BadMonth, Path, Rule, Walk, walk
from kako.engine.tried import FARTHEST, NothingToTry, Trial, Tried, rules, try_plans
from kako.facts.model import FactRow
from kako.facts.snapshot import Snapshot, take_snapshot
from kako.planning import tried as words
from tests.support.facts import HOUSEHOLD, fact
from tests.support.villanueva import DEC_1, build
from tests.test_engine_path import ON, Family
from tests.test_engine_path_properties import START, Drawn

MANILA = timezone(timedelta(hours=8))
JUN_1, DEC_3 = date(2026, 6, 1), date(2026, 12, 3)


def _family() -> Family:
    """₱50,000 comes in and ₱30,000 goes out. A ₱60,000 loan and a ₱12,000 one, with no interest,
    are paid ₱2,000 and ₱1,000 a month at least; ₱10,000 is in the fund, which is full at ₱90,000.
    So ₱17,000 a month is left to choose with."""
    f = Family()
    f.add("income", "Mara's pay",
          {"income.monthly_net": 50_000_00, "income.thirteenth_month": 48_000_00})  # fmt: skip
    f.add("expense", "Home", {"expense.monthly_amount": 30_000_00, "expense.essential": "yes"})
    for name, owed, rate, least in (
        ("Big loan", 60_000_00, "0.000001", 2_000_00),
        ("Small loan", 12_000_00, "0", 1_000_00),
    ):
        f.add("debt", name, {"debt.balance": owed, "debt.monthly_rate": Decimal(rate),
                             "debt.minimum_payment": least})  # fmt: skip
    f.add("account", "Fund", {"account.balance": 10_000_00, "account.liquid": "yes",
                              "account.purpose": "emergency"})  # fmt: skip
    f.says("household.emergency_months_target", 3)
    f.says("preference.debt_strategy", "avalanche")
    f.says("plan.leftover", "next")
    return f


def _snapshot(f: Family | Drawn, on: date = ON) -> Snapshot:
    return take_snapshot(HOUSEHOLD, f.facts, on)


def _months(path: Path, *names: str) -> list[tuple[int, ...]]:
    """What each of these is left at, month by month, in whole pesos (the big loan's rate only
    says which is dearer: it adds a few centavos)."""
    return [
        tuple(next((round(m.left / 100) for m in month.moves if m.name == n), 0) for n in names)
        for month in path.months
    ]


# --- One plan, by hand (T-1) ---------------------------------------------------------------------


def test_it_keeps_so_much_first_then_shares_out_the_rest() -> None:
    f = _family()
    path = walk(_snapshot(f), f.entities, rule=Rule(30_000_00, 50, "avalanche"), months=3)
    # Month 1: all ₱17,000 goes to the fund. Month 2: ₱3,000 fills it to ₱30,000, and half of the
    # other ₱14,000 goes on the big loan, half into the fund. Month 3: ₱8,500 each way.
    assert _months(path, "Big loan", "Small loan", "Fund") == [
        (58_000, 11_000, 27_000),
        (49_000, 10_000, 37_000),
        (38_500, 9_000, 45_500),
    ]
    assert [m.unplanned for m in path.months] == [0, 0, 0]


def test_the_order_is_the_rule_s_and_not_the_household_s() -> None:
    f = _family()
    path = walk(_snapshot(f), f.entities, rule=Rule(0, 100, "snowball"), months=2)
    # Month 1: ₱11,000 finishes the small loan, and the other ₱6,000 goes on the big one. Month 2:
    # what the small one took is part of what is left, ₱18,000.
    assert _months(path, "Big loan", "Small loan", "Fund") == [
        (52_000, 0, 10_000),
        (32_000, 0, 10_000),
    ]


def test_what_one_side_has_no_use_for_goes_to_the_other() -> None:
    f = _family()
    full = walk(_snapshot(f), f.entities, rule=Rule(0, 0, "avalanche"))
    # ₱17,000 a month into the fund: ₱78,000 after 4 months, so month 5 needs only ₱12,000 of it.
    assert _months(full, "Big loan", "Fund")[3:5] == [(52_000, 78_000), (45_000, 90_000)]
    debts = walk(_snapshot(f), f.entities, rule=Rule(0, 100, "avalanche"))
    # Every month pays ₱20,000 in all; the ₱72,000 owed is gone in month 4, and ₱8,000 is over.
    assert _months(debts, "Big loan", "Small loan", "Fund")[2:4] == [
        (3_000, 9_000, 10_000), (0, 0, 18_000)
    ]  # fmt: skip


def test_the_agreed_amounts_count_for_nothing_under_a_rule() -> None:
    f = _family()
    f.facts.append(fact(f.ids["Fund"], "plan.allocation", 15_000_00, "2026-12-01"))
    path = walk(_snapshot(f), f.entities, rule=Rule(0, 100, "avalanche"), months=1)
    assert _months(path, "Fund") == [(10_000,)]


@pytest.mark.parametrize(("keep", "on_debts"), [(-1, 50), (0, 101), (0, -1)])
def test_a_rule_nobody_could_follow_is_refused(keep: int, on_debts: int) -> None:
    with pytest.raises(ValueError, match="a rule keeps"):
        Rule(keep, on_debts, "avalanche")


# --- One bad month, by hand (T-2) ----------------------------------------------------------------


def _through(f: Family, rule: Rule | None, bad: BadMonth, months: int = 4) -> Walk:
    w = Walk(_snapshot(f), f.entities, (), rule=rule)
    w.bad = bad
    w.go(months, lambda _: None)
    return w


def test_a_bill_is_paid_from_the_savings_and_they_are_filled_again() -> None:
    f = _family()
    held = []
    w = Walk(_snapshot(f), f.entities, (), rule=Rule(30_000_00, 100, "avalanche"))
    w.bad = BadMonth(3, bill=40_000_00)
    w.go(5, lambda step: held.append((w.pool, round(w.owed[f.ids["Big loan"]] / 100))))
    # ₱27,000, then ₱30,000 with ₱14,000 on the loan. Month 3 is ₱23,000 short of the bill, which
    # leaves ₱7,000; month 4 puts all it has back, and month 5 is ₱6,000 short of ₱30,000.
    assert held == [
        (27_000_00, 58_000), (30_000_00, 42_000), (7_000_00, 40_000), (24_000_00, 38_000),
        (30_000_00, 25_000),
    ]  # fmt: skip


def test_a_pay_that_stops_takes_its_thirteenth_month_with_it() -> None:
    f = _family()
    pay = f.ids["Mara's pay"]
    # Without the pay a month is ₱33,000 short, and ₱10,000 is saved: it runs out at once.
    assert _through(f, None, BadMonth(1, pay_id=pay, without=3)).flag == "runs_out"
    f.facts = [f_ for f_ in f.facts if f_.attribute != "account.balance"]
    f.facts.append(fact(f.ids["Fund"], "account.balance", 200_000_00, "2026-12-01"))
    w = Walk(take_snapshot(HOUSEHOLD, f.facts, date(2026, 12, 1)), f.entities, ())
    w.bad = BadMonth(1, pay_id=pay, without=2)
    came: list[tuple[int, int]] = []
    w.go(3, lambda step: came.append((step.income, step.thirteenth)))
    assert came == [(0, 0), (0, 0), (50_000_00, 0)]  # December's 13th month doesn't come either


def test_a_smaller_pay_that_stops_leaves_the_others() -> None:
    f = _family()
    small = f.add("income", "Jun's pay", {"income.monthly_net": 5_000_00})
    w = _through(f, None, BadMonth(2, pay_id=small, without=1))
    assert w.flag is None


def test_a_pay_that_stops_for_a_year_comes_back() -> None:
    f = Family()
    f.add("income", "Pay", {"income.monthly_net": 50_000_00})
    f.add("expense", "Home", {"expense.monthly_amount": 30_000_00, "expense.essential": "yes"})
    f.add("account", "Fund", {"account.balance": 500_000_00, "account.liquid": "yes",
                              "account.purpose": "emergency"})  # fmt: skip
    f.add("goal", "Trip", {"goal.target_amount": 40_000_00, "goal.saved_amount": 0})
    f.says("household.emergency_months_target", 3)
    # A year of ₱30,000 months from the savings, in which nothing gets nearer, isn't the end of the
    # path: then ₱20,000 a month is left again, and the trip takes two.
    w = Walk(_snapshot(f), f.entities, (), rule=Rule(0, 100, "avalanche"))
    w.bad = BadMonth(1, pay_id=f.ids["Pay"], without=12)
    w.go(FARTHEST, lambda _: None)
    assert (w.done, w.pool, w.runs_dry()) == (14, 140_000_00, False)


def test_savings_used_up_a_little_every_month_run_out_later() -> None:
    f = Family()
    f.add("income", "Pay", {"income.monthly_net": 29_000_00})
    f.add("expense", "Home", {"expense.monthly_amount": 30_000_00, "expense.essential": "yes"})
    f.add("account", "Fund", {"account.balance": 60_000_00, "account.liquid": "yes",
                              "account.purpose": "emergency"})  # fmt: skip
    f.says("household.emergency_months_target", 3)
    w = Walk(_snapshot(f), f.entities, ())
    w.go(FARTHEST, lambda _: None)  # it ends after a year in which nothing got nearer
    assert (w.number, w.pool, w.flag, w.runs_dry()) == (12, 48_000_00, None, True)
    # With a 13th-month pay that makes up for the year and goes back into the fund, they hold.
    f.says("plan.leftover", "next")
    f.add("income", "Bonus", {"income.monthly_net": 0, "income.thirteenth_month": 12_000_00})
    steady = Walk(_snapshot(f), f.entities, ())
    steady.go(FARTHEST, lambda _: None)
    assert not steady.runs_dry()


# --- Every plan (T-1, T-3 to T-5) ----------------------------------------------------------------


def test_the_plain_plans_are_the_ones_a_person_could_say() -> None:
    every = rules(owing=2, target=231_000_00)
    assert len(every) == len(set(every)) == 110
    assert sorted({r.keep // 100_00 for r in every}) == [
        0, 250, 500, 750, 1000, 1250, 1500, 1750, 2000, 2250, 2310
    ]  # fmt: skip
    assert len(rules(owing=1, target=231_000_00)) == 55  # one debt has one order
    assert {r.on_debts for r in rules(owing=0, target=231_000_00)} == {0}
    assert rules(owing=1, target=None) == tuple(
        Rule(0, s, "avalanche") for s in (100, 75, 50, 25, 0)
    )


def _the_long_way(drawn: Drawn, trial: Trial, tried: Tried) -> Trial:
    """The same plan with every bad month walked from the first day, on its own."""
    snapshot = _snapshot(drawn)
    path = walk(snapshot, drawn.entities, rule=trial.rule, months=FARTHEST)
    short, latest = [], trial.month
    for bad in tried.bad:
        w = Walk(snapshot, drawn.entities, (), rule=trial.rule)
        w.bad = bad
        w.go(FARTHEST, lambda _: None)
        done = w.done
        if w.runs_dry():
            short.append(bad)
        elif latest is not None:
            latest = None if done is None else max(latest, done)
    interest = sum(m.interest for month in path.months for m in month.moves)
    idle = sum(month.unplanned for month in path.months)
    done = path.ready if path.goal_id else trial.month
    return Trial(trial.name, trial.rule, done, path.flag, interest, idle, tuple(short), latest)


@pytest.mark.parametrize("seed", range(40))
def test_the_search_finds_what_each_plan_does_walked_alone(seed: int) -> None:
    drawn = Drawn(seed, waits=seed % 2 == 0)
    if seed % 3 == 0:
        drawn.change_pay()
    try:
        tried = try_plans(_snapshot(drawn), drawn.entities, bill=60_000_00)
    except NothingToTry:
        return
    assert [t.name for t in tried.own] == ["today"]
    picked = [tried.own[0], *drawn.rng.sample(tried.plain, min(4, len(tried.plain)))]
    for trial in picked:
        if trial.month is not None:  # one that stops is never tried past where it stopped
            assert _the_long_way(drawn, trial, tried) == trial


@pytest.mark.parametrize("seed", range(40))
def test_the_picks_are_what_they_say(seed: int) -> None:
    drawn = Drawn(seed, waits=seed % 2 == 0)
    try:
        tried = try_plans(_snapshot(drawn), drawn.entities, bill=60_000_00)
    except NothingToTry:
        return
    done = [t for t in tried.plain if t.month is not None]
    assert (tried.soonest is None) == (not done)
    for trial in done:
        assert tried.soonest is not None
        assert tried.steadiest is not None
        assert (tried.soonest.month or 0) <= (trial.month or 0)
        assert len(tried.steadiest.short) <= len(trial.short)
    if tried.between is not None:
        assert tried.soonest is not None
        assert tried.steadiest is not None
        assert (tried.between.month or 0) <= (tried.soonest.month or 0) + 3
        assert len(tried.steadiest.short) < len(tried.between.short) < len(tried.soonest.short)
    for trial in tried.plain:
        assert not trial.beats(trial)
        better = tried.beaten_by(trial)
        assert all(not trial.beats(b) for b in better)
    for best in (tried.soonest, tried.steadiest):
        assert best is None or tried.beaten_by(best) == ()


@pytest.mark.parametrize("seed", range(40))
def test_everything_on_the_debts_first_is_the_plan_that_passes_on_what_is_left(seed: int) -> None:
    """The rule is written apart from the plan's own steps. Where the two mean the same, they agree
    to the centavo."""
    drawn = Drawn(seed, waits=False)
    # A plan still moves money into a fund nobody can reach. A rule fills only what it can use.
    drawn.facts = [f for f in drawn.facts if f.attribute != "account.liquid"]
    accounts = [e for e in drawn.entities if e.kind == "account"]
    drawn.facts += [fact(a.id, "account.liquid", "yes", START) for a in accounts]
    order = next(f.value_text for f in drawn.facts if f.attribute == "preference.debt_strategy")
    drawn.facts = [
        f for f in drawn.facts if f.attribute not in ("plan.allocation", "plan.leftover")
    ]
    drawn.facts.append(fact(None, "plan.leftover", "next", START))
    plan = drawn.walk()
    rule = walk(_snapshot(drawn), drawn.entities, rule=Rule(0, 100, order))  # type: ignore[arg-type]
    short = min(len(plan.months), len(rule.months))
    assert [_left(m) for m in plan.months[:short]] == [_left(m) for m in rule.months[:short]]
    assert (plan.ready, plan.flag) == (rule.ready, rule.flag)


def _left(month: Any) -> list[tuple[str, int]]:
    return [(m.name, m.left) for m in month.moves]


@pytest.mark.parametrize("seed", range(40))
def test_every_month_of_a_rule_adds_up_and_a_larger_bill_never_helps(seed: int) -> None:
    drawn = Drawn(seed, waits=True)
    rng = drawn.rng
    rule = Rule(rng.randint(0, 150_000_00), rng.choice([0, 25, 50, 100]), "snowball")
    path = walk(_snapshot(drawn), drawn.entities, rule=rule)
    for m in path.months:
        out = m.expenses + sum(v.amount for v in m.moves) + m.unplanned
        assert m.income + m.thirteenth + m.from_savings == out
    ends = []
    for bill in (0, 10_000_00, 40_000_00, 160_000_00):
        w = Walk(_snapshot(drawn), drawn.entities, (), rule=rule)
        w.bad = BadMonth(rng.randint(2, 2), bill=bill)
        w.go(FARTHEST, lambda _: None)
        ends.append((w.flag == "runs_out", FARTHEST + 1 if w.ready is None else w.ready))
    assert [out for out, _ in ends] == sorted(out for out, _ in ends)
    held = [month for out, month in ends if not out]
    assert held == sorted(held)


def test_a_plan_that_is_never_done_is_beaten_by_one_that_is() -> None:
    never = Trial("today", None, None, "runs_out", 5_00, 0, (), None)
    done = Trial(None, Rule(0, 100, "avalanche"), 40, None, 900_00, 0, (), 40)
    assert done.beats(never)
    assert not never.beats(done)


def test_nothing_to_try() -> None:
    f = Family()
    f.add("income", "Pay", {"income.monthly_net": 50_000_00})
    f.add("expense", "Home", {"expense.monthly_amount": 30_000_00, "expense.essential": "yes"})
    with pytest.raises(NothingToTry) as nothing:
        try_plans(_snapshot(f), f.entities)
    assert words.nothing(nothing.value, f.entities) == (
        "there is no debt to pay, no emergency fund to fill and no goal"
    )
    f.add("debt", "Loan", {"debt.balance": 5_000_00, "debt.monthly_rate": Decimal(0)})
    with pytest.raises(NothingToTry) as nothing:
        try_plans(_snapshot(f), f.entities)
    assert words.nothing(nothing.value, f.entities) == (
        "a fact is missing: Loan (minimum payment a month)"
    )


# --- The two households (docs/data-model.md) -----------------------------------------------------


def _tried(
    on: date, *, family: bool = True, told: Sequence[FactRow] = (), **asked: Any
) -> tuple[Tried, words.Asked]:
    home = build(demo=read_demo(FAMILY_DIR)) if family else build()
    known = datetime(on.year, on.month, on.day, 20, tzinfo=MANILA)
    tried = try_plans(
        take_snapshot(HOUSEHOLD, [*home.facts, *told], on, known), home.entities, **asked
    )
    return tried, words.asked_of(tried, home.entities)


def _said(tried: Tried, asked: words.Asked, trial: Trial | None) -> tuple[Any, ...]:
    assert trial is not None
    return (
        words.rule_title(trial.rule, asked) if trial.rule else trial.name,
        words.done_on(tried, trial.month), trial.interest, len(trial.short),
    )  # fmt: skip


def test_the_family_reaches_home_the_same_month_with_fewer_bad_months() -> None:
    tried, asked = _tried(DEC_3)
    today, best = tried.own[0], tried.soonest
    assert (len(tried.plain), len(tried.bad), tried.bill) == (110, 26, 115_500_00)
    assert _said(tried, asked, today) == ("today", date(2028, 1, 3), 10_250_78, 14)
    title = "Keep ₱100,000.00 first, then everything on the debts"
    assert _said(tried, asked, best) == (title, date(2028, 1, 3), 17_389_17, 6)
    assert best is tried.steadiest
    assert tried.between is None
    assert best is not None
    assert words.against(best, today) == (
        "The same month, ₱7,138.39 more interest, short in 8 fewer bad months."
    )
    assert words.beaten_words(tried, today, asked) == (
        "None of them beats it on every count (no later, no more interest, short in no more bad "
        "months)."
    )
    # The savings hold a bill that comes from April on, not from September.
    assert words.covered_from(tried, best, bill=True) == date(2027, 4, 3)
    assert words.covered_from(tried, today, bill=True) == date(2027, 8, 3)
    assert words.was_tried(tried, asked) == (
        "110 plans that fit in a sentence, each worked out month by month: once as things stand, "
        "and once for each of 26 bad months, a bill of ₱115,500.00 nobody planned or Mara's pay "
        "stopping for 3 months, in any month up to Jan 3, 2028."
    )


def test_half_a_year_earlier_keeping_some_cash_cost_one_month() -> None:
    tried, asked = _tried(JUN_1, bill=70_000_00)
    today = tried.own[0]
    assert _said(tried, asked, today) == ("today", date(2027, 11, 1), 32_874_14, 21)
    assert _said(tried, asked, tried.steadiest) == (
        "Keep ₱75,000.00 first, then everything on the debts", date(2027, 12, 1), 44_845_71, 4
    )  # fmt: skip
    assert tried.soonest is not None
    assert words.against(tried.soonest, today) == "It comes out the same."


def test_kako_s_own_plan_for_the_villanuevas_is_beaten_and_it_says_so() -> None:
    tried, asked = _tried(DEC_1, family=False)
    today = tried.own[0]
    assert (len(tried.plain), today.month) == (100, 23)
    assert _said(tried, asked, tried.soonest)[1:] == (date(2028, 7, 1), 27_348_24, 0)
    assert words.beaten_words(tried, today, asked) == (
        "44 of them beat it on every count (no later, no more interest, short in no more bad "
        "months). The soonest: Keep ₱200,000.00 first, then everything on the debts."
    )


def test_part_of_what_beats_it_is_the_13th_month_pay_nobody_planned_for() -> None:
    passed_on = fact(None, "plan.leftover", "next", "2026-12-01")
    tried, asked = _tried(DEC_1, family=False, told=[passed_on])
    today = tried.own[0]
    assert _said(tried, asked, today) == ("today", date(2028, 8, 1), 33_378_94, 2)
    assert len(tried.beaten_by(today)) == 22


# --- On screen ------------------------------------------------------------------------------------


def test_the_screen_shows_each_month_that_could_go_wrong() -> None:
    tried, asked = _tried(DEC_3)
    view = words.screen(tried, list(asked.entities.values()))
    assert (view.plans, view.bad, view.bill, view.pay) == (110, 26, "₱115,500.00", "Mara's pay")
    assert (view.months[0], view.months[-1], len(view.months)) == (DEC_3, date(2027, 12, 3), 13)
    assert view.days == "All of them are done on Jan 3, 2028."
    today, best = view.shown
    assert (today.title, today.plan, today.beside) == ("Your plan today", None, None)
    assert (best.title, best.plan) == (
        "The soonest, and the steadiest", "Keep ₱100,000.00 first, then everything on the debts"
    )  # fmt: skip
    # A bill in December would be more than either has; the steadier plan holds one from April on.
    bill, pay = (s.title for s in best.strips)
    assert (bill, pay) == ("A bill of ₱115,500.00", "Mara's pay stops for 3 months")
    assert [s.short.count(True) for s in today.strips] == [8, 6]
    assert best.strips[0].short == (True,) * 4 + (False,) * 9
    assert sum(sum(s.short) for s in best.strips) == best.short == 6


def test_every_plan_is_somewhere_on_the_chart() -> None:
    tried, asked = _tried(JUN_1, bill=70_000_00)
    view = words.screen(tried, list(asked.entities.values()))
    plain = [s for s in view.spots if not s.today]
    assert sum(s.plans for s in plain) == 110
    assert view.days == "All of them are done between Nov 1, 2027 and Jan 1, 2028."
    assert {s.picked for s in plain if s.picked} == {"The soonest", "The steadiest"}
    last = view.spots[-1]
    assert (last.today, last.plan, last.interest, last.short) == (
        True, "Your plan today", 32_874_14, 21
    )  # fmt: skip


def test_the_days_of_plans_that_are_never_done() -> None:
    tried, _ = _tried(DEC_3)
    done = tried.plain[0]
    never = replace(done, month=None, flag="runs_out", latest=None)
    some = replace(tried, plain=(done, never))
    assert words.days_words(some) == "1 of them is done on Jan 3, 2028. The other 1 never is."
    none = replace(tried, plain=(never,), soonest=None, steadiest=None)
    assert words.days_words(none) == "None of them is ever done."


# --- In words ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rule", "title", "whole"),
    [
        (Rule(0, 100, "avalanche"), "Everything on the debts first",
         "Each month, put everything left on the debts, the highest interest first, and once "
         "nothing is owed, into the emergency fund and the goals."),
        (Rule(20_000_00, 75, "snowball"),
         "Keep ₱20,000.00 first, then 75% of what is left on the debts",
         "Each month, first fill the emergency fund to ₱20,000.00, and again whenever some of it "
         "was used. Then put 75% of what is left on the debts, the smallest first, and the rest "
         "into the emergency fund, then the goals."),
        (Rule(90_000_00, 100, "avalanche"),
         "Fill the emergency fund, then everything on the debts",
         "Each month, first fill the emergency fund to its ₱90,000.00. Then put everything left on "
         "the debts, the highest interest first, and once nothing is owed, into the emergency fund "
         "and the goals."),
        (Rule(0, 0, "avalanche"), "Fill the emergency fund, then the debts",
         "Each month, put what is left into the emergency fund, then the goals. The debts get "
         "their minimum payments until those are full."),
    ],
)  # fmt: skip
def test_a_plan_in_a_sentence(rule: Rule, title: str, whole: str) -> None:
    asked = words.Asked({}, ("Card", "Loan"), 90_000_00)
    assert (words.rule_title(rule, asked), words.rule_words(rule, asked)) == (title, whole)


def test_one_debt_is_called_by_its_name_and_none_isn_t_mentioned() -> None:
    one, none = words.Asked({}, ("Loan",), 90_000_00), words.Asked({}, (), 90_000_00)
    rule = Rule(20_000_00, 100, "avalanche")
    assert words.rule_title(rule, one) == "Keep ₱20,000.00 first, then everything on the Loan"
    assert "put everything left on the Loan, and once" in words.rule_words(rule, one)
    assert (
        words.rule_title(Rule(0, 0, "avalanche"), none) == "Fill the emergency fund, then the goals"
    )
    assert "debt" not in words.rule_words(Rule(0, 0, "avalanche"), none)


def test_a_household_with_everything_done_is_told_so() -> None:
    f = Family()
    f.add("income", "Pay", {"income.monthly_net": 50_000_00})
    f.add("expense", "Home", {"expense.monthly_amount": 30_000_00, "expense.essential": "yes"})
    f.add("account", "Fund", {"account.balance": 90_000_00, "account.liquid": "yes",
                              "account.purpose": "emergency"})  # fmt: skip
    f.says("household.emergency_months_target", 3)
    tried = try_plans(_snapshot(f), f.entities)
    assert (tried.own[0].month, tried.bad) == (0, ())
    assert words.was_tried(tried, words.asked_of(tried, f.entities)) == (
        f"{len(tried.plain)} plans that fit in a sentence. Everything is already done, so no bad "
        "month was tried."
    )


def test_the_table_says_never_with_the_reason() -> None:
    tried, _ = _tried(DEC_3)
    never = Trial("today", None, None, "never_pays_off", 0, 0, (), None)
    assert words.trial_row(tried, never, "Your plan today") == (
        "Your plan today", "never (never paid off at this payment)", "-", "-", "-"
    )  # fmt: skip
