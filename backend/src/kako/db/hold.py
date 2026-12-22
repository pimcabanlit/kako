"""One worker at a time on a named piece of work, let go the moment that worker dies.

`hold` takes a Postgres advisory lock on a connection of its own and keeps it while the work runs.
Postgres drops the lock when the connection closes, whether the worker finished, crashed or was
killed, so the next one can start at once: there is no timeout to guess and no row to clean up.
`held` says which names someone holds now.

A worker cut off from the database loses its lock while it still runs. A hold alone can't stop it,
so whatever the work writes last must also check that its turn hasn't passed to another
(`dream_run.attempt`, kako/dreaming/job.py).

The lock belongs to a database session, so this needs a direct connection to Postgres or a pooler in
session mode; one in transaction mode would hand the lock to someone else.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kako.health import safe_error

logger = logging.getLogger(__name__)

TAKE = text("SELECT pg_try_advisory_lock(hashtextextended(:name, 0))")
LET_GO = text("SELECT pg_advisory_unlock(hashtextextended(:name, 0))")
# A bigint lock is kept in pg_locks as its two halves, with objsubid 1.
HELD = text(
    """
    SELECT n.name FROM unnest(CAST(:names AS text[])) AS n(name)
    WHERE EXISTS (
        SELECT 1 FROM pg_locks l
        WHERE l.locktype = 'advisory' AND l.granted AND l.objsubid = 1
          AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database())
          AND ((l.classid::bigint << 32) | l.objid::bigint) = hashtextextended(n.name, 0)
    )
    """
)


@asynccontextmanager
async def hold(engine: AsyncEngine, name: str) -> AsyncIterator[bool]:
    """Hold `name` for the length of the block: True if it is ours, False if another holds it.
    It never waits."""
    async with engine.connect() as conn:
        # Autocommit: the connection sits idle for minutes, and must not keep a transaction open.
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        if not (await conn.execute(TAKE, {"name": name})).scalar_one():
            yield False
            return
        try:
            yield True
        finally:
            try:
                await conn.execute(LET_GO, {"name": name})
            except BaseException as exc:
                # Back in the pool, a connection that kept its lock would hold the name for as
                # long as this process runs. Closed, it can't, so the work isn't failed for it.
                await conn.invalidate()
                if not isinstance(exc, Exception):
                    raise
                logger.warning("Closed the connection that held %s: %s", name, safe_error(exc))


async def held(conn: AsyncConnection, names: Sequence[str]) -> set[str]:
    """Which of these names someone holds now."""
    if not names:
        return set()
    return set((await conn.execute(HELD, {"names": list(names)})).scalars())
