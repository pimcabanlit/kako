"""House rules (docs/data-model.md, "House rules", H-1 to H-5): each kind worked out by hand, the
rules a change could stand for, a path held to a rule, and seeded splits where every rule that can
be kept is, with no money made or lost."""

from __future__ import annotations

import random
import uuid
from datetime import datetime

import pytest

from kako.agents.proposing import ATTRIBUTES as PROPOSED
from kako.agents.scenarios import CHANGEABLE
from kako.demo.files import FAMILY_DIR, read_demo
from kako.dreaming.classify import NOT_STATED
from kako.engine.house_rules import ATTRIBUTES, HouseRule, Split, broken, candidates, hold, keeps
from kako.engine.path import Walk, told, walk
from kako.engine.tried import price_rule
from kako.facts.attributes import CATALOG
from kako.facts.snapshot import take_snapshot
from kako.planning.house_rules import priced
from tests.support.facts import HOUSEHOLD, fact
from tests.support.villanueva import build
from tests.test_engine_path import ON
from tests.test_engine_path_properties import SEEDS, START, Drawn
from tests.test_tried import DEC_3, MANILA, _family, _snapshot

CARD, LOAN, FUND, TRIP = (uuid.UUID(int=n) for n in range(1, 5))
NAMES = {CARD: "card", LOAN: "loan", FUND: "fund", TRIP: "trip"}


def split(
    left: int = 20_000,
    card: int = 0,
    loan: int = 0,
    fund: int = 0,
    trip: int = 0,
    *,
    savings: int = 30_000,
    full: int = 150_000,
) -> Split:
    """A month in whole pesos: a card and a loan to pay, a fund to fill, a trip to save for."""
    return Split(
        left=left,
        put={CARD: card, LOAN: loan, FUND: fund, TRIP: trip},
        room={CARD: 80_000, LOAN: 200_000, FUND: full - savings, TRIP: 40_000},
        debts=frozenset({CARD, LOAN}),
        fund=FUND,
        savings=savings,
        reachable=frozenset({FUND}),
    )


def put(s: Split) -> dict[str, int]:
    return {NAMES[e]: amount for e, amount in s.put.items() if amount}


# --- Each kind, by hand (H-1, H-2, H-4) ----------------------------------------------------------


def test_the_savings_come_before_anything_extra_on_the_debts() -> None:
    first = HouseRule("fund_first", 60_000)
    # ₱30,000 of ₱60,000: all that went on the card fills the fund, the trip keeps its own.
    assert not keeps(first, split(card=15_000, fund=2_000, trip=3_000))
    assert put(hold([first], split(card=15_000, fund=2_000, trip=3_000))) == {
        "fund": 17_000,
        "trip": 3_000,
    }
    # ₱5,000 short: the debt that comes last gives first, and the rest is paid as planned.
    near = split(card=12_000, loan=4_000, savings=55_000)
    assert put(hold([first], near)) == {"card": 11_000, "fund": 5_000}
    # There already, or nothing extra on a debt: nothing moves.
    for s in (split(card=20_000, savings=60_000), split(fund=1_000)):
        assert keeps(first, s)
        assert hold([first], s) is s
    # A fund that is full at ₱40,000 is never asked for ₱60,000.
    assert keeps(first, split(card=10_000, fund=10_000, full=40_000))


def test_some_money_is_left_free() -> None:
    free = HouseRule("keep_free", 5_000)
    planned = split(card=12_000, fund=6_000, trip=2_000)
    assert not keeps(free, planned)
    # What comes last gives first: the trip, then the fund.
    assert put(hold([free], planned)) == {"card": 12_000, "fund": 3_000}
    # A month with only ₱3,000 left leaves all of it free, and that keeps the rule.
    short = split(left=3_000, card=3_000)
    assert put(hold([free], short)) == {}
    assert keeps(free, hold([free], short))


def test_at_least_and_at_most_are_about_one_thing() -> None:
    least, most = HouseRule("at_least", 5_000, FUND), HouseRule("at_most", 8_000, CARD)
    planned = split(card=17_000, trip=3_000)
    assert put(hold([least], planned)) == {"card": 15_000, "fund": 5_000}
    # What the card may not take goes to the next open thing.
    assert put(hold([most], planned)) == {"card": 8_000, "loan": 9_000, "trip": 3_000}
    assert put(hold([least, most], planned)) == {
        "card": 8_000,
        "loan": 4_000,
        "fund": 5_000,
        "trip": 3_000,
    }
    # Money with no job is used before anything else gives.
    assert put(hold([least], split(card=10_000))) == {"card": 10_000, "fund": 5_000}
    # A thing that needs less gets what it needs, and one that is done asks for nothing.
    assert keeps(least, split(card=18_000, fund=2_000, savings=148_000))
    done = Split(20_000, {CARD: 20_000}, {CARD: 80_000}, frozenset({CARD}), None, 0)
    assert keeps(least, done)


def test_nothing_extra_on_a_debt_is_a_rule_and_nothing_at_least_is_not() -> None:
    none = HouseRule("at_most", 0, LOAN)
    assert put(hold([none], split(loan=6_000))) == {"card": 6_000}
    for kind, amount, about in (
        ("at_least", 0, CARD),
        ("keep_free", 0, None),
        ("keep_free", 5, CARD),
        ("at_most", 5, None),
        ("fund_first", -5, None),
    ):
        with pytest.raises(ValueError, match=kind):
            HouseRule(kind, amount, about)  # type: ignore[arg-type]


def test_only_a_rule_the_month_could_keep_counts_as_broken() -> None:
    rules = [HouseRule("keep_free", 15_000), HouseRule("at_least", 10_000, CARD)]
    s = split(card=8_000, fund=12_000)  # ₱20,000 can't do both: leaving money free comes first
    assert broken(rules, s) == (rules[0],)


# --- The rules a change could stand for (H-3) ----------------------------------------------------


def test_a_change_lists_every_rule_it_could_stand_for() -> None:
    kako, family = split(card=15_000, fund=5_000), split(fund=20_000)
    found = candidates(kako, family, said=[60_000])
    assert HouseRule("fund_first", 60_000) in found  # they said it
    assert HouseRule("fund_first", 150_000) in found  # until it is full
    assert HouseRule("at_most", 0, CARD) in found
    assert HouseRule("at_least", 20_000, FUND) in found
    # An amount nobody said, and a rule that asks for more than there is, are never listed.
    assert {r.amount for r in found} <= {0, 20_000, 60_000, 150_000}
    assert not [r for r in found if r.kind == "at_least" and r.amount > 20_000]
    # Every one is broken by Kako's split and kept by theirs.
    assert all(not keeps(r, kako) and keeps(r, family) for r in found)


def test_a_rule_they_keep_can_be_loosened() -> None:
    """Kako's split keeps the old amount, so it keeps the looser one too: it is listed because the
    family's own split breaks the rule they had."""
    floor, less = HouseRule("at_least", 8_000, FUND), HouseRule("at_least", 3_000, FUND)
    kako, family = split(card=12_000, fund=8_000), split(card=17_000, fund=3_000)
    assert less not in candidates(kako, family, said=[3_000])
    found = candidates(kako, family, said=[3_000], held=[floor])
    assert less in found
    assert floor not in found
    assert set(found) - set(candidates(kako, family, said=[3_000])) == {less}

    ceiling, more = HouseRule("at_most", 5_000, CARD), HouseRule("at_most", 9_000, CARD)
    kako, family = split(card=5_000, fund=15_000), split(card=9_000, fund=11_000)
    assert more in candidates(kako, family, said=[9_000], held=[ceiling])
    slack, smaller = HouseRule("keep_free", 6_000), HouseRule("keep_free", 4_000)
    kako, family = split(card=14_000), split(card=16_000)
    assert smaller in candidates(kako, family, said=[4_000], held=[slack])
    # A rule their split still keeps isn't loosened, whatever amount they mention.
    assert candidates(kako, kako, said=[4_000], held=[slack]) == ()


def test_a_change_that_moves_nothing_is_no_rule() -> None:
    same = split(card=15_000, fund=5_000)
    assert candidates(same, same, said=[5_000, 15_000]) == ()


# --- Splits drawn at random ----------------------------------------------------------------------


def _drawn(rng: random.Random) -> Split:
    left = rng.randint(0, 30_000)
    amounts, over = [], left
    for _ in range(4):
        amounts.append(rng.choice([0, rng.randint(0, over)]))
        over -= amounts[-1]
    s = split(left, savings=rng.randint(0, 150_000))
    rooms = [None if r is None else rng.randint(0, r) for r in s.room.values()]
    limited = dict(zip(s.room, rooms, strict=True))
    placed = {e: min(a, limited[e] or 0) for e, a in zip(s.room, amounts, strict=True)}
    return Split(left, placed, limited, s.debts, FUND, s.savings, s.reachable)


@pytest.mark.parametrize("seed", range(300))
def test_holding_a_split_moves_money_and_never_makes_any(seed: int) -> None:
    rng = random.Random(seed)  # noqa: S311 (test data)
    s = _drawn(rng)
    every = [
        HouseRule("fund_first", rng.randint(1, 160_000)),
        HouseRule("keep_free", rng.randint(1, 10_000)),
        HouseRule("at_least", rng.randint(1, 12_000), rng.choice([CARD, LOAN, FUND, TRIP])),
        HouseRule("at_most", rng.randint(0, 12_000), rng.choice([CARD, LOAN, FUND, TRIP])),
    ]
    for rules in ([r] for r in every):  # one alone can always be kept
        held = hold(rules, s)
        assert keeps(rules[0], held)
        assert hold(rules, held) is held
    held = hold(every, s)
    # Together, the first three to give way in turn; the fund's cap can stand in the way of filling
    # it, and then no debt gets anything extra.
    assert [keeps(r, held) for r in (every[3], every[1], every[0])] == [True, True, True]
    for one in (held, *(hold([r], s) for r in every)):
        assert sum(one.put.values()) <= s.left
        assert all(a >= 0 and a <= (s.room[e] or 0) for e, a in one.put.items())


# --- A path held to a rule (H-4) and what it costs (H-5) -----------------------------------------


def test_the_path_keeps_the_households_rules() -> None:
    f = _family()
    [big] = [e for e in f.entities if e.name == "Big loan"]
    f.facts.append(fact(big.id, "plan.allocation", 17_000_00, "2026-01-01"))
    rule = fact(None, "rule.fund_first", 30_000_00, "2026-01-01")
    f.facts.append(rule)
    path = walk(_snapshot(f), f.entities, months=3)
    fund = [round(m.left / 100) for p in path.months for m in p.moves if m.name == "Fund"]
    loan = [round(m.amount / 100) for p in path.months for m in p.moves if m.name == "Big loan"]
    # ₱17,000 fills the fund in month 1, ₱3,000 more in month 2, and the loan gets the rest.
    assert fund == [27_000, 30_000, 30_000]
    assert loan == [2_000, 16_000, 19_000]
    assert all(rule.id in month.fact_ids for month in path.months)


def test_a_rule_is_priced_on_the_plan_it_changes() -> None:
    f = _family()
    for name, amount in (("Big loan", 12_000_00), ("Fund", 5_000_00)):
        [thing] = [e for e in f.entities if e.name == name]
        f.facts.append(fact(thing.id, "plan.allocation", amount, "2026-01-01"))
    snapshot = _snapshot(f)
    price = price_rule(snapshot, f.entities, HouseRule("fund_first", 60_000_00))
    assert len(price.kept.short) < len(price.without.short)
    # The plan already keeps ₱5,000 in the fund a month: a rule it keeps anyway changes nothing.
    [fund] = [e for e in f.entities if e.name == "Fund"]
    idle = price_rule(snapshot, f.entities, HouseRule("at_least", 5_000_00, fund.id))
    assert idle.kept.marks == idle.without.marks


def test_an_ordinary_month_is_split_before_any_rule_moves_it() -> None:
    f = _family()
    ids = {e.name: e.id for e in f.entities}
    f.facts.append(fact(ids["Big loan"], "plan.allocation", 12_000_00, "2026-01-01"))
    f.facts.append(fact(None, "rule.fund_first", 30_000_00, "2026-01-01"))
    snapshot = _snapshot(f)
    month = Walk(snapshot, told(snapshot, f.entities), ()).month()
    # ₱50,000 less ₱30,000 of bills and ₱3,000 of least payments; the plan's own ₱12,000 stays.
    assert month.left == 17_000_00
    assert {e: amount for e, amount in month.put.items() if amount} == {ids["Big loan"]: 12_000_00}
    assert (month.fund, month.savings) == (ids["Fund"], 10_000_00)


def test_a_price_says_what_moves_and_what_doesnt() -> None:
    f = _family()
    ids = {e.name: e.id for e in f.entities}
    for name, amount in (("Big loan", 12_000_00), ("Fund", 5_000_00)):
        f.facts.append(fact(ids[name], "plan.allocation", amount, "2026-01-01"))
    snapshot = _snapshot(f)
    said = priced(price_rule(snapshot, f.entities, HouseRule("fund_first", 60_000_00)), ON, None)
    assert [r.title for r in said.rows] == [
        "Everything paid and saved",
        "Interest until then",
        "Bad months that empty the savings",
    ]
    assert said.rows[2].better is True
    assert said.words.startswith("In the plan Kako proposed, keeping it means: everything paid")
    idle = priced(
        price_rule(snapshot, f.entities, HouseRule("at_least", 1_00, ids["Big loan"])), ON, None
    )
    assert [r.better for r in idle.rows] == [None, None, None]
    assert "on the same day; the same interest; " in idle.words
    assert idle.words.endswith("bad months, as before.")
    # A goal that waits is named, as they named it.
    home = priced(price_rule(snapshot, f.entities, HouseRule("keep_free", 1_00)), ON, "Mama home")
    assert home.rows[0].title == "Mama home reached"


@pytest.mark.parametrize("seed", SEEDS)
def test_a_path_with_rules_still_adds_up(seed: int) -> None:
    drawn = Drawn(seed, waits=seed % 2 == 0)
    rng = random.Random(seed)  # noqa: S311 (test data)
    plain = drawn.walk()
    least = rng.choice([*drawn.debts, drawn.fund])
    most = rng.choice([drawn.fund, *drawn.goals])
    said = [
        fact(None, "rule.fund_first", rng.randint(1, 100_000_00), START),
        fact(None, "rule.keep_free", rng.randint(1, 5_000_00), START),
        fact(least, "rule.at_least", rng.randint(1, 5_000_00), START),
        fact(most, "rule.at_most", rng.randint(0, 5_000_00), START),
    ]
    path = walk(take_snapshot(HOUSEHOLD, [*drawn.facts, *said], ON), drawn.entities)
    assert path.missing == plain.missing
    for month in path.months:
        came = month.income + month.thirteenth + month.from_savings
        went = month.expenses + sum(m.amount for m in month.moves) + month.unplanned
        assert came == went
        assert month.unplanned >= 0
        assert all(m.left >= 0 and m.amount >= 0 for m in month.moves)
        assert {f.id for f in said} & set(month.fact_ids)


@pytest.mark.parametrize(
    ("first", "interest", "short"),
    [(50_000, 12_496_70, 14), (60_000, 13_537_51, 10), (100_000, 17_389_17, 6)],
)
def test_what_savings_first_costs_the_family_abroad(first: int, interest: int, short: int) -> None:
    home = build(demo=read_demo(FAMILY_DIR))
    snapshot = take_snapshot(HOUSEHOLD, home.facts, DEC_3, datetime(2026, 12, 3, 20, tzinfo=MANILA))
    price = price_rule(snapshot, home.entities, HouseRule("fund_first", first * 100))
    today, kept = price.without, price.kept
    assert len(price.bad) == 26
    assert (today.month, today.interest, len(today.short)) == (13, 10_250_78, 14)
    assert (kept.month, kept.interest, len(kept.short)) == (13, interest, short)


def test_no_agent_can_state_a_rule() -> None:
    """One comes from a change the household made and a person's yes, never from a tool."""
    for key in ATTRIBUTES.values():
        assert key in CATALOG
        assert key not in PROPOSED
        assert key in NOT_STATED
        assert key not in CHANGEABLE
