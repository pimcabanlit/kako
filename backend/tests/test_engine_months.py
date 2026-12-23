"""Real months against the plan (docs/data-model.md, R-1 to R-5), worked by hand: each month beside
what Kako held for it that day, when the average is the better guide, and the two halves."""

from __future__ import annotations

import random
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from kako.engine.dates import add_months
from kako.engine.months import (
    Line,
    RealMonth,
    average,
    halves,
    lines,
    month_after,
    months_named,
    try_on,
    worked_from,
)
from kako.engine.path import walk
from kako.facts.model import EntityRow, FactRow
from kako.facts.snapshot import take_snapshot
from kako.facts.values import FactValueError
from kako.planning.months import averages, date_rows, dates, line_rows
from tests.support.facts import HOUSEHOLD, at, entity, fact, replaced
from tests.test_engine_path import _waiting

MANILA = ZoneInfo("Asia/Manila")
MAY = date(2026, 5, 1)
DEC_1 = date(2026, 12, 1)


class House:
    """Told ₱20,000 a month for food from May 1, 2026; each real month recorded when it is over."""

    def __init__(self) -> None:
        self.food = entity("expense", "Food")
        self.entities: list[EntityRow] = [self.food]
        self.said = fact(
            self.food.id,
            "expense.monthly_amount",
            20_000_00,
            "2026-05-01",
            recorded_at=at("2026-05-01"),
        )
        self.facts: list[FactRow] = [self.said]

    def real(self, first: date, amount: int, of: EntityRow | None = None, **fields: Any) -> FactRow:
        who = of or self.food
        row = fact(
            who.id,
            f"{who.kind}.actual",
            amount,
            first.isoformat(),
            valid_to=add_months(first, 1),
            recorded_at=datetime.combine(add_months(first, 1), datetime.min.time(), UTC),
            source_kind="statement",
            proposal_id=uuid.uuid4(),
            **fields,
        )
        self.facts.append(row)
        return row

    def months(self, *amounts: int, first: date = MAY) -> None:
        for i, amount in enumerate(amounts):
            self.real(add_months(first, i), amount)

    def lines(self, on: date = DEC_1, known_at: datetime | None = None) -> tuple[Line, ...]:
        return lines(take_snapshot(HOUSEHOLD, self.facts, on, known_at), self.entities, MANILA)

    def line(self, on: date = DEC_1, known_at: datetime | None = None) -> Line:
        [found] = self.lines(on, known_at)
        return found


# --- R-1 and R-2: a real month, and what Kako held for it ----------------------------------------


def test_each_real_month_stands_beside_what_kako_held_on_its_first_day() -> None:
    house = House()
    house.months(23_000_00, 19_500_00)
    may, june = house.line().months
    assert (may.month, may.actual, may.expected, may.over) == (MAY, 23_000_00, 20_000_00, 3_000_00)
    assert (june.month, june.over) == (date(2026, 6, 1), -500_00)
    assert may.expected_id == june.expected_id == house.said.id
    assert may.actual_id == house.facts[1].id


def test_a_number_told_later_doesnt_change_what_was_expected_then() -> None:
    house = House()
    # On July 10 they say it has been ₱25,000 since June 1. June was planned at ₱20,000.
    old, new = replaced(house.said, 25_000_00, "2026-06-01", "2026-07-10")
    house.facts = [old, new]
    house.months(20_500_00, 24_000_00, 26_000_00, 25_500_00)
    found = house.line()
    assert [m.expected for m in found.months] == [20_000_00, 20_000_00, 20_000_00, 25_000_00]
    assert found.held.id == new.id
    # The new number is meant for June on.
    assert [m.month.month for m in found.stands_for] == [6, 7, 8]


def test_a_number_told_on_the_months_first_day_counts_for_it_and_one_told_after_doesnt() -> None:
    house = House()
    house.facts = [replace(house.said, recorded_at=datetime(2026, 5, 1, 15, 59, tzinfo=UTC))]
    house.months(23_000_00)
    assert house.line().months[0].expected == 20_000_00  # 11:59 at night on May 1 in Manila
    house.facts[0] = replace(house.said, recorded_at=datetime(2026, 5, 1, 16, 1, tzinfo=UTC))
    [may] = house.line().months
    assert (may.expected, may.expected_id, may.over) == (None, None, None)  # already May 2 there


def test_a_month_counts_once_it_is_over_and_only_while_it_is_held_as_true() -> None:
    house = House()
    house.months(23_000_00, 24_000_00)
    assert len(house.line(date(2026, 6, 30)).months) == 1
    assert len(house.line(date(2026, 7, 1)).months) == 2
    assert len(house.line(known_at=at("2026-06-15")).months) == 1  # June wasn't known yet
    june = house.facts[-1]
    house.facts[-1] = replace(
        june, status="retracted", retracted_at=at("2026-07-20"), retraction_reason="wrong file"
    )
    assert len(house.line().months) == 1
    assert len(house.line(known_at=at("2026-07-10")).months) == 2  # as Kako knew it then
    house.facts = [house.said]
    assert house.lines() == ()  # no real months, nothing to say


# --- R-3 and R-4: when the months are the better guide -------------------------------------------


def test_the_average_is_learned_when_it_predicts_unseen_months_better() -> None:
    house = House()
    house.months(23_000_00, 24_000_00, 22_600_00)
    line = house.line()
    # June is guessed from May (₱23,000, off by ₱1,000), July from both (₱23,500, off by ₱900).
    # ₱20,000 is off by ₱4,000 and ₱2,600.
    assert line.tried.months == (date(2026, 6, 1), date(2026, 7, 1))
    assert (line.tried.average_missed, line.tried.held_missed) == (1_900_00, 6_600_00)
    assert (line.average, line.why_not) == (23_200_00, None)


def test_a_number_that_holds_up_is_kept() -> None:
    house = House()
    house.months(20_400_00, 19_800_00, 20_100_00, 19_600_00)
    assert house.line().why_not == "no_better"
    # One bad month in a run of right ones isn't a habit.
    house = House()
    house.months(20_000_00, 20_000_00, 20_000_00, 32_000_00)
    line = house.line()
    assert (line.tried.average_missed, line.tried.held_missed) == (12_000_00, 12_000_00)
    assert line.why_not == "no_better"


def test_better_means_at_least_a_tenth_less_off() -> None:
    def tried(second: int, third: int) -> bool:
        months = [
            RealMonth(add_months(MAY, i), a, uuid.uuid4(), None, None)
            for i, a in enumerate((1_000, second, third))
        ]
        return try_on(months, 1_100, MAY).average_is_better

    # Held 1,100. June 1,010: off by 10, and 90. July 1,000: guessed 1,005, off by 5, and 100.
    assert tried(1_010, 1_000)
    # Both guessed as well as each other but for a tenth: 90 against 100 isn't enough, 89 is.
    line = [RealMonth(add_months(MAY, i), a, uuid.uuid4(), None, None) for i, a in
            enumerate((0, 90, 45))]  # fmt: skip
    exact = try_on(line, -10, MAY)
    assert (exact.average_missed, exact.held_missed) == (90, 155)
    assert exact.average_is_better
    assert not replace(exact, held_missed=100).average_is_better
    assert replace(exact, held_missed=101).average_is_better


def test_two_months_are_never_enough() -> None:
    house = House()
    house.months(30_000_00, 30_000_00)
    line = house.line()
    assert (len(line.tried.months), line.why_not, line.average) == (1, "few_months", 30_000_00)
    house.months(30_000_00, first=date(2026, 7, 1))
    assert house.line().why_not is None


def test_a_number_already_agreed_to_change_or_already_right_isnt_asked_about() -> None:
    house = House()
    house.months(23_000_00, 24_000_00, 22_600_00)
    old, new = replaced(house.said, 26_000_00, "2027-01-01", "2026-11-20")
    ahead = [old, new, *house.facts[1:]]
    line = lines(take_snapshot(HOUSEHOLD, ahead, DEC_1), house.entities, MANILA)[0]
    assert (line.why_not, line.held_until) == ("agreed_ahead", date(2027, 1, 1))
    # Before they agreed to it, it was open.
    house.facts = ahead
    assert house.line(known_at=at("2026-11-10")).why_not is None
    level = House()
    level.months(19_000_00, 21_000_00, 20_000_00)
    assert level.line().why_not == "same"


def test_only_the_latest_twelve_months_say_what_a_line_comes_to() -> None:
    house = House()
    house.months(*[40_000_00] * 3, *[22_000_00] * 12)
    line = house.line(date(2027, 8, 1))
    assert (len(line.months), len(line.stands_for), line.average) == (15, 12, 22_000_00)
    assert len(line.tried.months) == 11


def test_a_learned_number_is_tried_only_on_months_after_it() -> None:
    house = House()
    house.months(23_000_00, 24_000_00, 22_600_00)
    old, new = replaced(house.said, 23_200_00, "2026-08-01", "2026-08-01")
    new = replace(new, source_kind="months", source_ref=worked_from(MAY, date(2026, 7, 1)))
    house.facts = [old, new, *house.facts[1:]]
    line = house.line(date(2026, 8, 1))
    # It rests on May to July, so they still say what the line comes to, and none was unseen.
    assert (len(line.stands_for), line.tried.months, line.why_not) == (3, (), "few_months")
    house.months(27_000_00, 27_000_00, first=date(2026, 8, 1))
    line = house.line(date(2026, 10, 1))
    assert line.tried.months == (date(2026, 8, 1), date(2026, 9, 1))
    # August is guessed at ₱23,200, off by ₱3,800; September at ₱24,150, off by ₱2,850. The number
    # held is off by ₱3,800 both times.
    assert (line.tried.average_missed, line.tried.held_missed) == (6_650_00, 7_600_00)
    assert (line.why_not, line.average) == (None, 24_720_00)


def test_an_average_is_to_the_centavo_half_up() -> None:
    assert average([1, 2]) == 2  # 1.5
    assert average([1, 1, 2]) == 1  # 1.33
    assert (month_after(date(2026, 12, 1)), month_after(date(2026, 12, 2))) == (
        DEC_1,
        date(2027, 1, 1),
    )
    assert worked_from(MAY, DEC_1) == "months:2026-05:2026-12"
    assert months_named("months:2026-05:2026-12") == (MAY, DEC_1)
    assert months_named("payslip:mara-2026-03") is None


# --- R-5: the better and the worse half ----------------------------------------------------------


def test_whole_months_are_ranked_by_what_they_left() -> None:
    house = House()
    pay = entity("income", "Pay")
    house.entities.append(pay)
    house.facts.append(
        fact(pay.id, "income.monthly_net", 50_000_00, "2026-05-01", recorded_at=at("2026-05-01"))
    )
    house.months(20_000_00, 26_000_00, 22_000_00, 24_000_00, 30_000_00)
    for i, amount in enumerate((50_000_00, 58_000_00, 50_000_00, 50_000_00, 50_000_00)):
        house.real(add_months(MAY, i), amount, pay)
    # Left: 30,000, 32,000 (dear food, but a good month), 28,000, 26,000, 20,000. The middle one,
    # July, is in neither half.
    found = house.lines()
    assert [line.name for line in found] == ["Pay", "Food"]
    split = halves(DEC_1, found)
    assert split is not None
    assert [o.value for o in split.better] == [54_000_00, 23_000_00]
    assert [o.value for o in split.worse] == [50_000_00, 27_000_00]
    assert (split.better_left, split.worse_left) == (31_000_00, 23_000_00)
    assert len(split.months) == 5
    # Three months aren't enough for two halves.
    assert halves(DEC_1, [replace(line, stands_for=line.stands_for[:3]) for line in found]) is None


def test_the_dates_move_with_the_months() -> None:
    f = _waiting(fund_months=12)  # ₱20,000 left a month; ₱216,000 afterwards
    f.says("plan.leftover", "next")
    living = next(e for e in f.entities if e.name == "Living")
    said = next(x for x in f.facts if x.attribute == "expense.monthly_amount")
    f.facts[f.facts.index(said)] = replace(
        said, valid_from=date(2026, 5, 1), recorded_at=at("2026-05-01")
    )
    house = House()
    house.food, house.facts = living, f.facts
    house.months(34_000_00, 36_000_00, 32_000_00, 38_000_00)
    on = date(2027, 1, 1)
    snapshot = take_snapshot(HOUSEHOLD, f.facts, on)
    found = lines(snapshot, f.entities, MANILA)
    assert [(line.average, line.why_not) for line in found] == [(35_000_00, None)]
    [learned] = averages(found, on)
    assert (learned.value, learned.valid_from) == (35_000_00, on)
    got = dates(snapshot, f.entities, found)
    # ₱15,000 of debt and ₱176,000 still to save: ₱191,000 at ₱20,000, ₱15,000, ₱17,000 or ₱13,000.
    assert got.held.ready == 10
    assert got.learned is not None
    assert got.learned.ready == 13
    assert got.better is not None
    assert got.better.ready == 12
    assert got.worse is not None
    assert got.worse.ready == 15
    names = {e.id: e for e in f.entities}
    assert date_rows(got, names) == [
        "Home for good",
        "  at the numbers Kako has: Nov 1, 2027",
        "  at the averages worth proposing: Feb 1, 2028",
        "  if every month were like the better half of the last 4: Jan 1, 2028",
        "  if every month were like the worse half: Apr 1, 2028",
    ]
    assert line_rows(found[0]) == [
        "Living: Kako has ₱30,000.00 a month",
        "  May 2026     ₱34,000.00  expected    ₱30,000.00  ₱4,000.00 over",
        "  Jun 2026     ₱36,000.00  expected    ₱30,000.00  ₱6,000.00 over",
        "  Jul 2026     ₱32,000.00  expected    ₱30,000.00  ₱2,000.00 over",
        "  Aug 2026     ₱38,000.00  expected    ₱30,000.00  ₱8,000.00 over",
        "  average of the last 4: ₱35,000.00",
        "  tried on 3 unseen: the average was off by ₱9,000.00 in all, ₱30,000.00 by ₱16,000.00",
        "  the average predicts unseen months better: worth proposing",
    ]


def test_a_half_stops_where_a_change_already_agreed_starts() -> None:
    f = _waiting(fund_months=12)
    living = next(e for e in f.entities if e.name == "Living")
    raised = f.change("Living", "expense.monthly_amount", 32_000_00, "2027-03-01")
    house = House()
    house.food, house.facts = living, f.facts
    house.facts = [
        replace(x, valid_from=date(2026, 5, 1), recorded_at=at("2026-05-01"))
        if x.replaced_by == raised.id
        else x
        for x in f.facts
    ]
    house.months(34_000_00, 36_000_00, 32_000_00, 38_000_00)
    snapshot = take_snapshot(HOUSEHOLD, house.facts, date(2027, 1, 1))
    split = halves(snapshot.on, lines(snapshot, f.entities, MANILA))
    assert split is not None
    path = walk(snapshot, f.entities, split.worse, months=4)
    assert [m.expenses for m in path.months] == [37_000_00] * 2 + [32_000_00] * 2


# --- Over made-up households ---------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(40))
def test_what_is_learned_always_beats_the_number_it_replaces_on_the_months_tried(seed: int) -> None:
    rng = random.Random(seed)  # noqa: S311 - seeded so a failure repeats
    house = House()
    drift = rng.uniform(0.9, 1.3)
    amounts = [
        max(0, round(20_000_00 * drift * rng.gauss(1, 0.1))) for _ in range(rng.randint(1, 16))
    ]
    house.months(*amounts)
    on = add_months(MAY, len(amounts) + rng.randint(0, 3))
    line = house.line(on)
    seen = amounts[-12:] if len(amounts) > 12 else amounts
    assert line.average == average(seen)
    held = sum(abs(a - 20_000_00) for a in seen[1:])
    guessed = sum(abs(a - average(seen[:i])) for i, a in enumerate(seen) if i)
    assert (line.tried.held_missed, line.tried.average_missed) == (held, guessed)
    learned = line.why_not is None
    assert learned == (len(seen) > 2 and guessed * 10 < held * 9 and line.average != 20_000_00)
    # A month recorded later changes nothing about what was seen before it.
    house.real(add_months(MAY, len(amounts)), 90_000_00)
    then = datetime.combine(add_months(MAY, len(amounts)), datetime.min.time(), UTC)
    assert house.line(on, known_at=then) == line


def test_a_real_month_is_exactly_one_calendar_month() -> None:
    from kako.facts.attributes import attribute
    from kako.facts.values import check_window

    actual = attribute("expense.actual")
    check_window(actual, date(2026, 12, 1), date(2027, 1, 1))
    check_window(actual, date(2026, 6, 1), date(2026, 7, 1))
    for first, end in (
        (date(2026, 6, 2), date(2026, 7, 2)),
        (date(2026, 6, 1), date(2026, 8, 1)),
        (date(2026, 6, 1), None),
    ):
        with pytest.raises(FactValueError, match="V-19"):
            check_window(actual, first, end)
    check_window(attribute("expense.monthly_amount"), date(2026, 6, 2), None)
