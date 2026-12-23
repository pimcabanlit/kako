"""One worker at a time on a named piece of work (kako/db/hold.py), on Postgres."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kako.db.engine import make_engine
from kako.db.hold import held, hold
from tests.conftest import MakeSettings

pytestmark = pytest.mark.integration

WORK, OTHER = "kako:test:work", "kako:test:other"


@pytest.fixture
async def engine(make_settings: MakeSettings, test_database_url: str) -> AsyncIterator[AsyncEngine]:
    url = make_settings(database_url=test_database_url).database_url
    assert url is not None
    engine = make_engine(url)
    yield engine
    await engine.dispose()


async def _held(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        assert await held(conn, []) == set()
        return await held(conn, [WORK, OTHER])


async def test_a_name_is_held_by_one_at_a_time_and_let_go_after(engine: AsyncEngine) -> None:
    async with hold(engine, WORK) as first:
        assert first
        assert await _held(engine) == {WORK}
        async with hold(engine, WORK) as second, hold(engine, OTHER) as elsewhere:
            assert (second, elsewhere) == (False, True)
        assert await _held(engine) == {WORK}  # the one refused let go of nothing
    assert await _held(engine) == set()
    async with hold(engine, WORK) as again:
        assert again


async def test_work_that_fails_lets_go(engine: AsyncEngine) -> None:
    with pytest.raises(ValueError, match="broken"):
        async with hold(engine, WORK):
            raise ValueError("broken")
    assert await _held(engine) == set()


async def test_a_holder_whose_connection_drops_lets_go_and_finishes(engine: AsyncEngine) -> None:
    async with hold(engine, WORK) as ours:
        assert ours
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid, 5000) FROM pg_locks "
                    "WHERE locktype = 'advisory' AND pid <> pg_backend_pid() AND database = "
                    "(SELECT oid FROM pg_database WHERE datname = current_database())"
                )
            )
        async with hold(engine, WORK) as next_one:
            assert next_one
    # The first block ended with no error, and its dead connection isn't used again.
    assert await _held(engine) == set()
