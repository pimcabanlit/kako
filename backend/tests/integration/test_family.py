"""The family with a mother abroad, in Postgres (`data/homecoming/family/`): it loads through the
fact store like any household, every rule passes, and once its real months are approved Kako's own
figure for the day Mara can come home moves with them. No model is asked anywhere."""

from __future__ import annotations

import asyncio
import shutil
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kako.db.fact_store import load_entities, load_facts, snapshot, validate_household
from kako.demo.files import FAMILY_DIR, read_demo
from kako.demo.load import load_demo
from kako.engine import compute

pytestmark = pytest.mark.integration

MANILA = timezone(timedelta(hours=8))
IN_JUNE = datetime(2026, 6, 1, 20, tzinfo=MANILA)
SIX_MONTHS_IN = datetime(2026, 12, 3, 20, tzinfo=MANILA)


async def _home(
    conn: AsyncConnection, household_id: uuid.UUID, on: date, known_at: datetime | None = None
) -> tuple[object, object, object]:
    """Kako's figures for Mara's return: the day, whether it keeps Christmas 2027, and what is
    left a month from then."""
    run = compute(
        await snapshot(conn, household_id, on, known_at), await load_entities(conn, household_id)
    )
    found = {f.key: f.value for f in run.figures if f.key.startswith("goal.")}
    return found["goal.projected_date"], found["goal.on_track"], found["goal.monthly_after"]


async def test_the_family_s_real_months_move_the_day_mara_comes_home(
    migrated: AsyncEngine,
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from kako.cli import main

    async with migrated.connect() as conn:
        household_id = await load_demo(conn, read_demo(FAMILY_DIR), through=SIX_MONTHS_IN)
        await conn.commit()
        assert await validate_household(conn, household_id) == []
        real = [f for f in await load_facts(conn, household_id) if f.attribute.endswith(".actual")]
        assert len(real) == 6 * 9  # nine lines a month
        assert all(f.proposal_id is not None and f.status == "active" for f in real)
        june = [f for f in real if f.source_ref == "months/2026-06.csv"]
        assert {(f.valid_from, f.valid_to) for f in june} == {(date(2026, 6, 1), date(2026, 7, 1))}

        # Told: home by Christmas 2027. In June it held; with the balances of December, not quite.
        assert await _home(conn, household_id, date(2026, 6, 1), IN_JUNE) == (
            date(2027, 11, 1), 1, 15_500_00,
        )  # fmt: skip
        assert await _home(conn, household_id, SIX_MONTHS_IN.date()) == (
            date(2028, 1, 3), 0, 15_500_00,
        )  # fmt: skip

    monkeypatch.setenv("KAKO_DATABASE_URL", test_database_url)
    assert await asyncio.to_thread(main, ["months", "--propose"]) == 0
    out = capsys.readouterr().out
    assert "at the numbers Kako has: Jan 3, 2028" in out
    assert "at the averages worth proposing: May 3, 2028" in out
    async with migrated.connect() as conn:
        waiting = [
            str(r[0])
            for r in await conn.execute(text("SELECT id FROM proposal WHERE status = 'pending'"))
        ]
    assert len(waiting) == 3  # food, Lola's medicine, utilities
    approve = ["proposals", "approve", *waiting, "--by", "Mara", "--no-meko"]
    assert await asyncio.to_thread(main, approve) == 0

    async with migrated.connect() as conn:
        # From January, what the months said: the day moves, and less is left once she is home.
        assert await _home(conn, household_id, SIX_MONTHS_IN.date()) == (
            date(2028, 5, 3), 0, 10_190_00,
        )  # fmt: skip
        assert await validate_household(conn, household_id) == []
        # What Kako said in June is still what it said in June.
        assert await _home(conn, household_id, date(2026, 6, 1), IN_JUNE) == (
            date(2027, 11, 1), 1, 15_500_00,
        )  # fmt: skip


async def test_a_month_is_known_only_once_it_was_added(migrated: AsyncEngine) -> None:
    async with migrated.connect() as conn:
        added_aug = datetime(2026, 8, 3, 19, tzinfo=MANILA)
        household_id = await load_demo(conn, read_demo(FAMILY_DIR), through=added_aug)
        months = {
            f.valid_from
            for f in await load_facts(conn, household_id)
            if f.attribute == "expense.actual"
        }
        assert months == {date(2026, 6, 1), date(2026, 7, 1)}


async def test_the_command_says_what_it_loaded(
    migrated: AsyncEngine,
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    from kako.cli import main

    monkeypatch.setenv("KAKO_DATABASE_URL", test_database_url)
    load = ["demo", "load", "--through", SIX_MONTHS_IN.isoformat(), "--data"]

    # Food can't have a cost before it opened (V-06): said in words, and nothing is loaded.
    copy = tmp_path / "family"
    shutil.copytree(FAMILY_DIR, copy)
    entities = (copy / "entities.csv").read_text(encoding="utf-8")
    assert "food,expense,Food,,," in entities
    (copy / "entities.csv").write_text(
        entities.replace("food,expense,Food,,,", "food,expense,Food,,2026-07-15,"), encoding="utf-8"
    )
    assert await asyncio.to_thread(main, [*load, str(copy)]) == 1
    assert "Nothing loaded: " in capsys.readouterr().err

    assert await asyncio.to_thread(main, [*load, str(FAMILY_DIR)]) == 0
    said = capsys.readouterr().out
    assert "33 seed facts, 12 approved changes and 6 months that are over." in said
    assert f"KAKO_DOCUMENTS_DIR={FAMILY_DIR}" in said


async def test_a_hospital_bill_is_set_out_every_way_it_can_be_paid(
    migrated: AsyncEngine,
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from kako.cli import main

    async with migrated.connect() as conn:
        household_id = await load_demo(conn, read_demo(FAMILY_DIR), through=SIX_MONTHS_IN)
        await conn.commit()
        before = await load_facts(conn, household_id)
    monkeypatch.setenv("KAKO_DATABASE_URL", test_database_url)
    ask = ["bill", "70,000", "--on", "2027-01-12"]
    app = ["--offer", "Lending app", "0%", "6", "6%", "15%"]
    note = ["--offer", "Hospital note", "30%", "6", "0%", "0%"]
    assert await asyncio.to_thread(main, [*ask, *app, *note]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[1] == "With no bill: Mara comes home for good: Jan 3, 2028, in 13 months."
    assert lines[3].endswith("can't be done: the savings run out on the way")
    assert "₱42,000.00" in lines[4]
    assert lines[4].endswith("May 3, 2028")
    assert "₱0.00" in lines[5]
    assert lines[5].endswith("Mar 3, 2028")
    assert lines[7] == (
        "  Hospital note: 30% now, the rest in 6 payments, one a month, with no interest"
    )
    # Asking wrote nothing down.
    async with migrated.connect() as conn:
        assert await load_facts(conn, household_id) == before
        assert (await conn.execute(text("SELECT count(*) FROM scenario"))).scalar_one() == 0
    # Terms a person can't have meant, and amounts, are refused in words.
    for wrong, said in [
        (["bill", "0"], "a bill is more than ₱0"),
        ([*ask, "--offer", "App", "0%", "0", "6%", "0%"], "what isn't paid now needs payments"),
        ([*ask, "--offer", "App", "0", "6", "6%", "0%"], "the share paid now is a percentage"),
        ([*ask, "--known-at", "2026-12-03T20:00"], "--known-at needs its time zone"),
    ]:
        assert await asyncio.to_thread(main, wrong) == 1
        assert said in capsys.readouterr().err


async def test_every_plan_is_tried_and_set_beside_today_s(
    migrated: AsyncEngine,
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from kako.cli import main

    async with migrated.connect() as conn:
        household_id = await load_demo(conn, read_demo(FAMILY_DIR), through=SIX_MONTHS_IN)
        await conn.commit()
        before = await load_facts(conn, household_id)
    monkeypatch.setenv("KAKO_DATABASE_URL", test_database_url)
    assert await asyncio.to_thread(main, ["every-plan"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith(
        "Reyes household on 2026-12-03. 110 plans that fit in a sentence, each worked out month by "
        "month: once as things stand, and once for each of 26 bad months"
    )
    assert [" ".join(line.split()) for line in lines[2:4]] == [
        "Your plan today Jan 3, 2028 ₱10,250.78 14 of 26 May 3, 2028",
        "The soonest, and the steadiest Jan 3, 2028 ₱17,389.17 6 of 26 May 3, 2028",
    ]
    assert lines[-1] == "  These are counts of the bad months tried, not how likely one is."
    # With a pay that never stops, only the bill is left to go wrong.
    assert await asyncio.to_thread(main, ["every-plan", "--bill", "70,000", "--without", "0"]) == 0
    first = capsys.readouterr().out.splitlines()[0]
    assert "each of 13 bad months, a bill of ₱70,000.00 nobody planned, in any month up to" in first
    assert await asyncio.to_thread(main, ["every-plan", "--bill", "0"]) == 1
    assert "a bill is more than ₱0" in capsys.readouterr().err
    # Asking wrote nothing down.
    async with migrated.connect() as conn:
        assert await load_facts(conn, household_id) == before
        assert (await conn.execute(text("SELECT count(*) FROM scenario"))).scalar_one() == 0
