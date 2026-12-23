"""The options of a plan beside every plan tried (docs/data-model.md, "Every plan tried", T-6): one
household worked out by hand, then the demo household, and what the screens say of them."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

import pytest

from kako.demo.files import FAMILY_DIR, read_demo
from kako.engine import Override
from kako.engine import tried as engine
from kako.engine.dates import add_months
from kako.engine.path import Rule
from kako.engine.tried import NothingToTry, Offer, Tried, try_options, try_plans
from kako.facts.snapshot import Snapshot, take_snapshot
from kako.planning import tried as words
from kako.planning.money import money_screen
from kako.upkeep.sentences import fact_sentence
from tests.support.facts import HOUSEHOLD, entity, fact
from tests.support.villanueva import DEC_1, build
from tests.test_engine_path import ON, Family
from tests.test_engine_path_properties import Drawn

SENTENCE = fact(None, "plan.leftover", "next", "2026-12-01")
EVERY = "(no later, no more interest, short in no more bad months)"


def _family() -> Family:
    """₱50,000 comes in and ₱30,000 goes out, all of it essential. A ₱60,000 loan with no interest
    takes ₱2,000 a month at least; ₱10,000 is in the fund, which is full at ₱30,000. So ₱18,000 a
    month is left to choose with."""
    f = Family()
    f.add("income", "Pay", {"income.monthly_net": 50_000_00})
    f.add("expense", "Home", {"expense.monthly_amount": 30_000_00, "expense.essential": "yes"})
    f.add("debt", "Loan", {"debt.balance": 60_000_00, "debt.monthly_rate": Decimal(0),
                           "debt.minimum_payment": 2_000_00})  # fmt: skip
    f.add("account", "Fund", {"account.balance": 10_000_00, "account.liquid": "yes",
                              "account.purpose": "emergency"})  # fmt: skip
    f.says("household.emergency_months_target", 1)
    return f


def _snapshot(f: Family) -> Snapshot:
    return take_snapshot(HOUSEHOLD, f.facts, ON)


def _put(entity_id: uuid.UUID, amount: int, on: date = ON) -> Override:
    return Override(uuid.uuid4(), entity_id, "plan.allocation", amount, on)


def _on_the_loan(f: Family) -> tuple[Tried, Offer]:
    """₱10,000 more a month on the loan, tried against a ₱30,000 bill in each month."""
    options = [("A: ₱10,000 on the loan", [_put(f.ids["Loan"], 10_000_00)])]
    tried, (offer,) = try_options(_snapshot(f), f.entities, options, bill=30_000_00, without=0)
    return tried, offer


def test_what_an_option_leaves_out_by_hand() -> None:
    f = _family()
    tried, offer = _on_the_loan(f)
    # As it was said: ₱12,000 a month pays the loan in five months, and ₱8,000 a month has no job.
    # Then the ₱12,000 goes to the fund, which needs ₱20,000: ₱12,000 and ₱8,000. So month 7, and
    # of the ₱140,000 that was left to choose with, ₱60,000 went nowhere.
    assert (offer.said.month, offer.said.interest, offer.said.idle) == (7, 0, 60_000_00)
    # With all of it going on, the loan takes three months and the fund one.
    assert offer.goes_on is not None
    assert (offer.goes_on.month, offer.goes_on.idle) == (4, 0)
    # A ₱30,000 bill while the loan is open: ₱18,000 and the fund's ₱10,000 can't pay it. In month 4
    # the loan is gone, and ₱20,000 and the fund just can.
    assert [b.month for b in tried.bad] == [1, 2, 3, 4]
    assert [b.month for b in offer.said.short] == [1, 2, 3, 4]
    assert [b.month for b in offer.goes_on.short] == [1, 2, 3]
    assert offer.helps
    # Filling the fund first is done in month 4 too, and only the first month's bill is too much.
    best = tried.steadiest
    assert best is not None
    assert (best.month, len(best.short)) == (4, 1)
    assert best in tried.beaten_by(offer.goes_on)


def test_what_the_screen_says_of_it() -> None:
    f = _family()
    tried, offer = _on_the_loan(f)
    view = words.offers(tried, [offer], f.entities)
    assert (view.as_of, view.plans, view.bad) == (ON, len(tried.plain), 4)
    # Today's plan pays ₱2,000 a month: 30 months on the loan, then 10 in the fund.
    assert view.today == words.Outcome(add_months(ON, 40), None, "₱0.00", 4, view.plans)
    [shown] = view.options
    assert shown.label == "A: ₱10,000 on the loan"
    assert shown.said == words.Outcome(add_months(ON, 7), None, "₱0.00", 4, view.plans)
    assert shown.goes_on is not None
    assert (shown.goes_on.on, shown.goes_on.short) == (add_months(ON, 4), 3)
    assert shown.idle == ("This option says nothing about ₱60,000.00 that comes in by Aug 1, 2027.")
    assert shown.gain == "3 months sooner, the same interest, short in 1 fewer bad month."
    many = shown.goes_on.beaten_by
    assert 0 < many < view.plans
    assert shown.beaten.startswith(f"{many} of them beat it on every count {EVERY}. The soonest: ")


def test_a_household_that_already_says_so_is_not_asked_again() -> None:
    f = _family()
    f.says("plan.leftover", "next")
    tried, offer = _on_the_loan(f)
    assert offer.goes_on is None
    assert (offer.said.month, offer.said.idle, offer.helps) == (4, 0, False)
    [shown] = words.offers(tried, [offer], f.entities).options
    assert (shown.goes_on, shown.idle, shown.gain) == (None, None, None)


def test_an_option_that_gives_every_peso_a_job_gains_nothing_from_the_sentence() -> None:
    f = _family()
    f.change("Loan", "debt.balance", 200_000_00, "2026-12-10")
    options = [("All of it", [_put(f.ids["Loan"], 18_000_00)])]
    tried, (offer,) = try_options(_snapshot(f), f.entities, options, bill=30_000_00, without=0)
    # ₱20,000 a month pays the loan in ten months and fills the fund in the eleventh.
    assert (offer.said.month, offer.said.idle, offer.helps) == (11, 0, False)
    assert offer.goes_on is not None
    assert offer.goes_on.marks == offer.said.marks
    [shown] = words.offers(tried, [offer], f.entities).options
    assert (shown.idle, shown.gain) == (None, None)


def test_an_option_never_done_says_why_and_counts_nothing() -> None:
    f = _family()
    f.change("Loan", "debt.monthly_rate", Decimal("0.05"), "2026-12-10")  # type: ignore[arg-type]
    options = [("The minimum", [_put(f.ids["Loan"], 0)])]
    tried, (offer,) = try_options(_snapshot(f), f.entities, options, bill=30_000_00, without=0)
    assert offer.said.month is None
    [shown] = words.offers(tried, [offer], f.entities).options
    assert (shown.said.on, shown.said.why_not) == (None, "not within 30 years")
    assert shown.idle is None  # there is no day to count to
    assert shown.gain == "Done on Jun 1, 2027. Without it, this option never is."


def test_a_sentence_that_only_makes_it_steadier_says_so() -> None:
    """The goal needs the pay to go on afterwards, and nobody has said it does: no plan ever gets
    there. The sentence still fills the fund faster."""
    f = Family()
    f.add("income", "Pay", {"income.monthly_net": 40_000_00})
    f.add("expense", "Home", {"expense.monthly_amount": 30_000_00, "expense.essential": "yes"})
    f.add("account", "Fund", {"account.balance": 50_000_00, "account.liquid": "yes",
                              "account.purpose": "emergency"})  # fmt: skip
    f.add("goal", "Home for good", {"goal.waits_for": "fund", "goal.priority": 1})
    f.says("household.emergency_months_target", 3)
    options = [("₱1,000 in the fund", [_put(f.ids["Fund"], 1_000_00)])]
    tried, (offer,) = try_options(_snapshot(f), f.entities, options)
    assert offer.goes_on is not None
    assert (offer.said.month, offer.goes_on.month, offer.helps) == (None, None, True)
    counts = (len(tried.bad), len(offer.said.short), len(offer.goes_on.short))
    assert counts == (48, 48, 7)
    [shown] = words.offers(tried, [offer], f.entities).options
    assert shown.gain == "Still never done, but short in 41 fewer bad months."
    assert words.against(offer.goes_on, offer.said) == (
        "It is never done either, short in 41 fewer bad months."
    )


def test_something_kako_was_told_of_later_is_not_missing() -> None:
    f = _family()
    later = entity("account", "House fund")
    f.entities.append(later)
    before = try_plans(_snapshot(f), f.entities)
    assert before.soonest is not None
    f.facts.append(fact(later.id, "account.balance", 5_000_00, "2026-12-01"))
    with pytest.raises(NothingToTry) as nothing:  # told of now, and not all there is to say
        try_plans(_snapshot(f), f.entities)
    assert words.nothing(nothing.value, f.entities) == (
        "a fact is missing: House fund (available at short notice (yes or no))"
    )
    with pytest.raises(NothingToTry):
        try_plans(take_snapshot(HOUSEHOLD, [], ON), f.entities)


@pytest.mark.parametrize("seed", [*range(40), 258])
def test_the_sentence_never_makes_an_option_worse(
    seed: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Money with no job isn't saved either, so giving it one can only help: no later, no more
    interest, short in no more bad months."""
    one = (Rule(0, 100, "avalanche"),)
    monkeypatch.setattr(engine, "rules", lambda owing, target: one)  # only the options count here
    for waits in (False, True):
        drawn = Drawn(seed, waits=waits)
        if seed % 3 == 0:
            drawn.change_pay()
        put = _put((drawn.debts or [drawn.fund])[0], drawn.rng.randint(0, 20_000_00))
        snapshot = take_snapshot(HOUSEHOLD, drawn.facts, ON)
        try:
            _, (offer,) = try_options(snapshot, drawn.entities, [("A", [put])], bill=60_000_00)
        except NothingToTry:
            continue
        if offer.goes_on is None:
            continue
        assert offer.helps or offer.goes_on.marks == offer.said.marks


# --- The demo household --------------------------------------------------------------------------


def test_the_villanuevas_plan_with_the_sentence_added() -> None:
    home = build()
    names = {e.name: e.id for e in home.entities}
    snapshot = take_snapshot(HOUSEHOLD, home.facts, DEC_1, datetime(2026, 12, 31).astimezone())
    options = [("Everything on the card", [_put(names["Credit card"], 25_050_00, DEC_1)])]
    tried, offered = try_options(snapshot, home.entities, options)
    [shown] = words.offers(tried, offered, home.entities).options
    assert shown.idle is not None
    assert shown.idle.endswith(", 13th-month pay included.")
    assert offered[0].helps


def test_how_the_sentence_is_kept_in_meko() -> None:
    kept = fact(None, "plan.leftover", "keep", "2026-12-01")
    said = "In the Villanueva household, from Dec 1, 2026, the household's place for what a month "
    assert fact_sentence(SENTENCE, "Villanueva household", None) == (
        said + "leaves over is the next debt, then savings."
    )
    assert fact_sentence(kept, "Villanueva household", None) == (
        said + "leaves over is nowhere: it is kept."
    )


def test_the_money_screen_says_when_what_is_left_over_goes_on() -> None:
    home = build()
    assert money_screen(home.facts, home.entities, HOUSEHOLD, DEC_1).all_done is None
    said = money_screen([*home.facts, SENTENCE], home.entities, HOUSEHOLD, DEC_1)
    assert said.all_done == (
        "These dates count only the plan's monthly amounts. What a month leaves over goes on too, "
        "and with it everything is paid and filled by Aug 1, 2028."
    )
    assert said.milestones[-1].on > date(2028, 8, 1)


def test_the_money_screen_names_the_goal_that_waits() -> None:
    home = build(demo=read_demo(FAMILY_DIR))
    said = money_screen(home.facts, home.entities, HOUSEHOLD, date(2026, 12, 3))
    assert said.all_done is not None
    assert said.all_done.endswith("is reached by Jan 3, 2028.")
