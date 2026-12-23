"""`kako break` on Postgres (kako/breaking/), a short run of it.

First the whole thing for a few seconds: workers killed and cut off, every promise holding, and its
database gone afterwards. Then a household worked on by one worker, whose rows are then changed
behind the database's guards, one way at a time: each time the check for it says so.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kako.breaking import run as breaking
from kako.breaking.audit import Told, audit, fact_content, read_notes
from kako.breaking.work import FORGERIES, Job, work
from kako.demo.files import read_demo
from kako.demo.load import load_demo
from tests.conftest import MakeSettings

pytestmark = pytest.mark.integration

MANILA = timezone(timedelta(hours=8))


async def test_it_is_killed_and_cut_off_and_keeps_every_promise(
    migrated: AsyncEngine,
    make_settings: MakeSettings,
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(breaking, "TURN_KILLS", 2)
    said: list[str] = []
    report = await breaking.try_to_break(
        make_settings(database_url=test_database_url),
        seconds=5, workers=4, seed=11, keep=False, say=said.append,
    )  # fmt: skip
    assert [(c.id, c.broken) for c in report.checks] == [
        (name, ())
        for name in (
            "paid_once", "nothing_lost", "nothing_unapproved", "nothing_half_done",
            "history_unchanged", "rules_hold", "answers_again",
        )
    ]  # fmt: skip
    assert report.held
    assert not report.broke
    assert (report.forged, report.deadlocks) == (0, 0)
    assert report.checks[0].tried == 13  # Session 4's model calls
    assert all(c.tried > 0 for c in report.checks), report
    assert min(report.turn_kills, report.kills, report.yeses, report.forgeries) > 0
    (name,) = [line.removeprefix("A database of its own: ") for line in said if "its own" in line]
    assert name.startswith(breaking.PREFIX)
    async with migrated.connect() as conn:
        left = await conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name})
        assert left.first() is None


async def test_an_address_that_leads_elsewhere_is_refused_before_anything_is_written(
    migrated: AsyncEngine, make_settings: MakeSettings, test_database_url: str
) -> None:
    """`?database=…` wins over the name in the address, so every kill and write would have landed in
    the household's own database."""
    async with migrated.connect() as conn:
        before = (await conn.execute(text("SELECT count(*) FROM household"))).scalar_one()
        ours = (await conn.execute(text("SELECT current_database()"))).scalar_one()
    twice = f"{test_database_url}{'&' if '?' in test_database_url else '?'}database={ours}"
    said: list[str] = []
    with pytest.raises(breaking.BreakError, match="leads to its own database"):
        await breaking.try_to_break(
            make_settings(database_url=twice), seconds=1, workers=2, seed=1, keep=False,
            say=said.append,
        )  # fmt: skip
    assert said == []
    async with migrated.connect() as conn:
        after = (await conn.execute(text("SELECT count(*) FROM household"))).scalar_one()
        left = await conn.execute(
            text("SELECT datname FROM pg_database WHERE datname LIKE :ours"),
            {"ours": f"{breaking.PREFIX}%"},
        )
        assert (after, left.all()) == (before, [])


async def _worked_on(engine: AsyncEngine, folder: Path) -> tuple[uuid.UUID, Told, dict[str, str]]:
    async with engine.connect() as conn:
        household_id = await load_demo(
            conn, read_demo(), through=datetime(2026, 11, 20, 19, tzinfo=MANILA)
        )
        await conn.commit()
    url = engine.url.render_as_string(hide_password=False)
    job = Job(url, household_id, folder, "00001", 3, time.time() + 4)
    await asyncio.to_thread(work, job)
    async with engine.connect() as conn:
        return household_id, read_notes(folder), await fact_content(conn, household_id)


async def _broken(
    conn: AsyncConnection, household_id: uuid.UUID, told: Told, seen: dict[str, str]
) -> set[str]:
    return {c.id for c in await audit(conn, household_id, told, seen) if not c.held}


PLANTED = {
    "a value changed": (
        "UPDATE fact SET value_money = value_money + 100 WHERE id = (SELECT f.id FROM fact f "
        "JOIN proposal p ON p.id = f.proposal_id WHERE p.idempotency_key LIKE 'break:%' "
        "AND f.value_money IS NOT NULL ORDER BY f.id LIMIT 1)",
        {"nothing_unapproved", "history_unchanged"},
    ),
    "an approval forgotten": (
        "UPDATE proposal SET status = 'pending', decided_by_person_id = NULL, decided_at = NULL "
        "WHERE id = (SELECT f.proposal_id FROM fact f JOIN proposal p ON p.id = f.proposal_id "
        "WHERE p.idempotency_key LIKE 'break:%' AND f.life_event_id IS NULL ORDER BY f.id LIMIT 1)",
        {"nothing_lost", "nothing_unapproved"},
    ),
    "half a change undone": (
        "UPDATE proposal SET status = 'rejected' WHERE id = (SELECT proposal_id FROM life_event "
        "WHERE source_ref LIKE 'break:%' ORDER BY id LIMIT 1)",
        {"nothing_lost", "nothing_half_done"},
    ),
    "a run that claims to have known more": (
        "UPDATE calc_run SET known_at = now() + interval '1 hour' WHERE id = "
        "(SELECT id FROM calc_run ORDER BY created_at LIMIT 1)",
        {"answers_again"},
    ),
    "a figure changed": (
        "UPDATE figure SET value_numeric = value_numeric + 1 WHERE id = (SELECT id FROM figure "
        "WHERE value_numeric IS NOT NULL ORDER BY id LIMIT 1)",
        {"answers_again"},
    ),
    "a no turned into a wait": (
        "UPDATE proposal SET status = 'pending', decided_by_person_id = NULL, decided_at = NULL "
        "WHERE id = (SELECT id FROM proposal WHERE status = 'rejected' ORDER BY id LIMIT 1)",
        {"nothing_lost"},
    ),
    "a life event gone": (
        "UPDATE life_event SET proposal_id = (SELECT proposal_id FROM fact WHERE proposal_id "
        "IS NOT NULL ORDER BY id LIMIT 1) WHERE id = (SELECT id FROM life_event "
        "WHERE source_ref LIKE 'break:%' ORDER BY id LIMIT 1)",
        {"nothing_half_done"},
    ),
    "two values at once": (
        "UPDATE fact SET valid_to = valid_to + 1 WHERE id = (SELECT id FROM fact "
        "WHERE status = 'replaced' AND replaced_by IS NOT NULL ORDER BY id LIMIT 1)",
        {"rules_hold"},
    ),
}


async def test_each_promise_broken_behind_the_guards_is_found(
    migrated: AsyncEngine, tmp_path: Path
) -> None:
    household_id, told, seen = await _worked_on(migrated, tmp_path)
    async with migrated.connect() as conn:
        assert await _broken(conn, household_id, told, seen) == set()
        for what, (sql, expected) in PLANTED.items():
            nested = await conn.begin_nested()
            for table in ("fact", "proposal", "life_event", "calc_run", "figure"):
                await conn.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
            await conn.execute(text("ALTER TABLE fact DROP CONSTRAINT ex_fact_no_overlap"))
            done = await conn.execute(text(sql))
            assert done.rowcount == 1, what
            assert await _broken(conn, household_id, told, seen) >= expected, what
            await nested.rollback()
        assert await _broken(conn, household_id, told, seen) == set()


async def test_a_promise_with_nothing_to_check_is_not_called_kept(migrated: AsyncEngine) -> None:
    """A run so short that nobody approved, tried or worked anything out has shown nothing."""
    async with migrated.connect() as conn:
        household_id = await load_demo(
            conn, read_demo(), through=datetime(2026, 11, 20, 19, tzinfo=MANILA)
        )
        seen = await fact_content(conn, household_id)
        checks = await audit(conn, household_id, Told(), seen)
    assert not any(c.broken for c in checks)
    assert {c.id for c in checks if not c.held} == {
        "nothing_lost", "nothing_half_done", "history_unchanged", "answers_again",
    }  # fmt: skip
    report = breaking.Report(datetime.now(MANILA), 1, 2, 1, checks=checks)
    assert (report.held, report.broke) == (False, False)
    said = breaking.render(report)
    assert "??  History was never rewritten (0 checked)" in said
    assert said.splitlines()[-1].startswith("Not tried enough")


async def test_every_forgery_is_refused_by_a_guard_of_the_database(
    migrated: AsyncEngine, tmp_path: Path
) -> None:
    """Each on a household where it has something to change."""
    await _worked_on(migrated, tmp_path)
    for what, sql in FORGERIES.items():
        async with migrated.connect() as conn:
            with pytest.raises(Exception, match="kako_"):
                await conn.execute(text(sql))
            await conn.rollback()
        assert what
    assert os.listdir(tmp_path)
