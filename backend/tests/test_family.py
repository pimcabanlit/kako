"""The family with a mother abroad (`data/homecoming/family/`): its files add up, each mistake in a
month's file is named, and its real months move the date Mara can come home (docs/data-model.md,
"The family with a mother abroad")."""

from __future__ import annotations

import csv
import shutil
from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from kako.demo.files import FAMILY_DIR, DemoDataError, DemoHousehold, parse_money, read_demo
from kako.engine.arith import round_half_up
from kako.engine.dates import add_months
from kako.engine.inputs import Override
from kako.engine.months import Line, halves, lines
from kako.engine.path import walk
from kako.facts.snapshot import take_snapshot
from kako.planning.goal_date import goal_date
from kako.planning.money import money_screen
from kako.planning.months import averages
from tests.support.facts import HOUSEHOLD, fact
from tests.support.villanueva import Villanueva, build

MANILA = timezone(timedelta(hours=8))
JUN_1 = date(2026, 6, 1)
DEC_3 = date(2026, 12, 3)
MONTHS = [add_months(JUN_1, n) for n in range(6)]


@pytest.fixture(scope="module")
def files() -> DemoHousehold:
    return read_demo(FAMILY_DIR)


@pytest.fixture(scope="module")
def family(files: DemoHousehold) -> Villanueva:
    return build(demo=files)


def _date(
    family: Villanueva,
    on: date,
    overrides: Iterable[Override] = (),
    known_at: datetime | None = None,
) -> date | None:
    """The month Mara can come home for good."""
    snapshot = take_snapshot(HOUSEHOLD, family.facts, on, known_at)
    return walk(snapshot, family.entities, overrides).ready_on


def _lines(family: Villanueva) -> tuple[Line, ...]:
    snapshot = take_snapshot(HOUSEHOLD, family.facts, DEC_3)
    return lines(snapshot, family.entities, ZoneInfo("Asia/Manila"))


def test_every_month_is_added_up_from_its_rows(files: DemoHousehold) -> None:
    assert [m.first for m in files.months] == MONTHS
    assert [m.source_ref for m in files.months] == [f"months/{m:%Y-%m}.csv" for m in MONTHS]
    june = dict(files.months[0].actuals)
    # June's food, by hand: 3,530.00 + 900.00 + 3,990.50 + 3,190.00 + 1,000.00 + 3,539.50.
    assert june["food"] == 16_150_00
    assert june["jun_pay"] == 24_000_00  # two halves
    assert set(june) == {e.key for e in files.entities if e.kind in ("income", "expense")}


def test_the_family_s_books_balance_every_month(files: DemoHousehold) -> None:
    """What came in, less what went out, is exactly what the two debts were paid: each statement's
    opening balance and interest, less its closing balance."""
    kinds = {e.key: e.kind for e in files.entities}

    held = {
        (f.entity, f.valid_from): f.value
        for f in [*files.facts, *files.changes]
        if f.attribute == "debt.balance"
    }

    def paid(debt: str, rate: str, month: date) -> int:
        with (FAMILY_DIR / f"statements/{debt}-{month:%Y-%m}.csv").open(encoding="utf-8") as f:
            opening, interest, payment, closing = (
                parse_money(r["amount"]) for r in csv.DictReader(f)
            )
        assert (opening, closing) == (held[debt, month], held[debt, add_months(month, 1)])
        assert interest == round_half_up(opening * Decimal(rate))
        assert opening + interest + payment == closing
        return -payment

    for month in files.months:
        left = sum(a if kinds[k] == "income" else -a for k, a in month.actuals)
        assert left == paid("card", "0.03", month.first) + paid("loan", "0.02", month.first)


def test_every_source_named_is_a_file(files: DemoHousehold) -> None:
    named = {c.source_ref for c in files.changes} | {
        f.source_ref for f in files.facts if not f.source_ref.startswith("told:")
    }
    assert {str(d.relative_to(FAMILY_DIR)) for d in files.documents} == named
    assert all((FAMILY_DIR / m.source_ref).exists() for m in files.months)


def test_the_date_slips_as_the_months_come_in(family: Villanueva) -> None:
    """The story's three dates. Mara said she would be home by Christmas 2027. In June, on the
    numbers the family told Kako, that holds: November 2027. Six months later the balances alone
    say January 2028, and the real months say May."""
    in_june = _date(family, JUN_1, known_at=datetime(2026, 6, 1, 20, tzinfo=MANILA))
    assert in_june == date(2027, 11, 1)
    assert _date(family, DEC_3) == date(2028, 1, 3)
    found = _lines(family)
    learned = averages(found, DEC_3)
    assert [n.name for n in found if n.why_not is None] == ["Food", "Lola's medicine", "Utilities"]
    assert {o.valid_from for o in learned} == {date(2027, 1, 1)}
    assert _date(family, DEC_3, learned) == date(2028, 5, 3)


def test_one_odd_month_changes_no_number(family: Villanueva) -> None:
    """June had uniforms and shoes, and Carlo gave less in August. One month is not a pattern: both
    numbers stay as they were told."""
    found = {n.name: n for n in _lines(family)}
    assert [m.over for m in found["Lia's school"].months] == [1_500_00, 0, 0, 350_00, 0, 0]
    assert [m.over for m in found["Carlo's share"].months] == [0, 0, -1_000_00, 0, 0, 0]
    assert {found[n].why_not for n in ("Lia's school", "Carlo's share")} == {"no_better"}


def test_the_better_and_the_worse_months_give_a_range(family: Villanueva) -> None:
    found = halves(DEC_3, _lines(family))
    assert found is not None
    assert _date(family, DEC_3, found.better) == date(2028, 5, 3)
    assert _date(family, DEC_3, found.worse) == date(2028, 6, 3)


def test_the_money_screen_shows_where_they_stand(family: Villanueva) -> None:
    """Her return isn't money set aside, so it isn't listed among what they own."""
    screen = money_screen(family.facts, family.entities, HOUSEHOLD, DEC_3)
    assert [(h.name, h.amount) for h in screen.standing.owns] == [("Emergency fund", "₱30,000.00")]
    assert [(h.name, h.amount) for h in screen.standing.owes] == [
        ("Credit card", "₱6,768.80"),
        ("Placement loan", "₱145,936.15"),
    ]
    assert screen.standing.net == "-₱122,704.95"
    assert [(m.name, m.on, m.on_track) for m in screen.milestones] == [
        ("Credit card", date(2027, 1, 3), None),
        ("Placement loan", date(2027, 8, 3), None),
        ("Mara comes home for good", date(2028, 1, 3), False),
    ]


@pytest.mark.parametrize(
    ("saved", "owned"), [(None, None), (0, "₱30,000.00"), (5_000_00, "₱35,000.00")]
)
def test_a_goal_that_waits_and_has_an_amount_to_save_is_listed(
    family: Villanueva, saved: int | None, owned: str | None
) -> None:
    """Nobody has said what is saved: what the family owns isn't known, and the screen says so."""
    home = next(e.id for e in family.entities if e.kind == "goal")
    more = [fact(home, "goal.target_amount", 100_000_00, "2026-06-01")]
    if saved is not None:
        more.append(fact(home, "goal.saved_amount", saved, "2026-06-01"))
    screen = money_screen([*family.facts, *more], family.entities, HOUSEHOLD, DEC_3)
    assert [h.name for h in screen.standing.owns] == ["Emergency fund", "Mara comes home for good"]
    assert screen.standing.owned == owned
    assert (screen.standing.net is None) == (saved is None)


def test_the_date_screen_says_each_time_the_date_moved_and_why(family: Villanueva) -> None:
    """docs/data-model.md, "What moved the date", on the family: the two months the debts fell
    slower than planned each cost a month, and the other three cost none."""
    screen = goal_date(HOUSEHOLD, family.facts, family.entities, DEC_3, ZoneInfo("Asia/Manila"))
    assert screen is not None
    assert (screen.name, screen.when.on, screen.when.within) == (
        "Mara comes home for good", date(2028, 1, 3), "in 13 months",
    )  # fmt: skip
    assert (screen.target, screen.on_time, screen.late) == (date(2027, 12, 25), False, "9 days")
    assert [
        (m.on, m.when.on, m.moved, [(c.title, c.moved) for c in m.causes]) for m in screen.moves
    ] == [
        (JUN_1, date(2027, 11, 1), None, []),
        (date(2026, 7, 3), date(2027, 12, 3), 1, [("₱4,420.00 more owed than planned", 1)]),
        (date(2026, 8, 3), date(2027, 12, 3), 0, [("₱6,130.00 more owed than planned", 0)]),
        (date(2026, 9, 3), date(2027, 12, 3), 0, [("₱5,710.00 more owed than planned", 0)]),
        (date(2026, 10, 3), date(2027, 12, 3), 0, [("₱7,930.00 more owed than planned", 0)]),
        (date(2026, 11, 3), date(2028, 1, 3), 1, [("₱4,700.00 more owed than planned", 1)]),
        (DEC_3, date(2028, 1, 3), 0, [("₱6,360.00 more owed than planned", 0)]),
    ]  # fmt: skip


def test_the_date_screen_says_what_the_real_months_would_change(family: Villanueva) -> None:
    screen = goal_date(HOUSEHOLD, family.facts, family.entities, DEC_3, ZoneInfo("Asia/Manila"))
    assert screen is not None
    learned = screen.learned
    assert learned is not None
    assert (learned.when.on, learned.later) == (date(2028, 5, 3), 4)
    # Food alone is three of the four months. Each is left out in turn, so they needn't add up.
    assert [(n.name, n.told, n.average, n.without, n.later) for n in learned.lines] == [
        ("Food", "₱14,000.00", "₱17,276.67", date(2028, 2, 3), 3),
        ("Lola's medicine", "₱3,000.00", "₱3,768.33", date(2028, 4, 3), 1),
        ("Utilities", "₱5,500.00", "₱6,765.00", date(2028, 4, 3), 1),
    ]
    assert screen.range is not None
    assert (screen.range.better.on, screen.range.worse.on) == (date(2028, 5, 3), date(2028, 6, 3))
    # Christmas 2027 is still within reach: so much more a month, earned or not spent.
    assert [(t.amount, t.learned) for t in screen.takes] == [
        ("₱900.00", False), ("₱8,300.00", True),
    ]  # fmt: skip


def test_a_household_with_no_goal_that_waits_has_no_date_screen() -> None:
    demo = build()
    zone = ZoneInfo("Asia/Manila")
    assert goal_date(HOUSEHOLD, demo.facts, demo.entities, date(2026, 12, 1), zone) is None


def _replace(name: str, old: str, new: str) -> Callable[[Path], None]:
    def edit(folder: Path) -> None:
        text = (folder / name).read_text(encoding="utf-8")
        assert old in text
        (folder / name).write_text(text.replace(old, new, 1), encoding="utf-8")

    return edit


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (
            _replace("months/2026-07.csv", "2026-07-03", "2026-08-03"),
            r"^months\.csv:3: months/2026-07\.csv:2: 2026-08-03 isn't in 2026-07",
        ),
        (
            _replace("months/2026-06.csv", ",food,", ",card,"),
            r"^months\.csv:2: months/2026-06\.csv:5: 'card' isn't an income or an expense",
        ),
        (
            _replace("months/2026-06.csv", "9000.00", "-9000.00"),
            r"months/2026-06\.csv:2: an amount is never negative",
        ),
        (
            _replace("months.csv", "2026-07-03T19:00:00", "2026-06-30T19:00:00"),
            r"^months\.csv:2: 2026-06 isn't over on 2026-06-30",
        ),
        (
            _replace("months.csv", "2026-07-03T19:00:00+08:00", "2026-07-03T19:00:00"),
            r"^months\.csv:2: recorded_at needs its time zone",
        ),
        (
            _replace("months.csv", "19:00:00+08:00,jun", "19:00:00+08:00,ana"),
            r"^months\.csv: 2026-06 isn't added by an adult",
        ),
        (
            _replace("months.csv", "19:00:00+08:00,jun", "19:00:00+08:00,lia"),  # she is seven
            r"^months\.csv: 2026-06 isn't added by an adult",
        ),
        (
            _replace("months.csv", "2026-07,2026-08-03", "2026-06,2026-08-03"),
            r"^months\.csv: 2026-06 is out of order",
        ),
        (
            lambda f: (f / "months/2026-09.csv").unlink(),
            r"^months\.csv:5: there is no months/2026-09\.csv",
        ),
    ],
)
def test_a_mistake_in_a_month_is_named(
    edit: Callable[[Path], None], message: str, tmp_path: Path
) -> None:
    copy = tmp_path / "family"
    shutil.copytree(FAMILY_DIR, copy)
    edit(copy)
    with pytest.raises(DemoDataError, match=message):
        read_demo(copy)
