"""When Kako knew something, by one clock.

Every fact and decision carries the time Kako learned it, and every set of figures the time it was
worked out from. Reading the household "as known then" is only true if no two of those times can
cross: nothing may be dated before a reading that didn't see it.

So both take the household's row lock before they look at the clock, and the clock is Postgres's:
the same one for every process and machine. A writer holds the lock until it has committed
(`write_moment`), so once a reader has it (`read_moment`), everything dated earlier can be seen and
whatever comes later is dated later. A reader lets go at once: the moment stays true however long
it reads, or thinks, afterwards.

Found by `kako break` (docs/architecture.md, "Trying to break it"): both used to take their own
computer's time whenever they got to it.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import cast

from sqlalchemy import Table, func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.db.models import Household

HOUSEHOLD = cast(Table, Household.__table__)


async def clock(conn: AsyncConnection) -> datetime:
    """Postgres's time now, not the time the transaction began."""
    now: datetime = (await conn.execute(select(func.clock_timestamp()))).scalar_one()
    return now


async def read_moment(conn: AsyncConnection, household_id: uuid.UUID) -> datetime:
    """A moment to read the household at: pass it as `known_at`. It waits for a write that is under
    way. Use it in a transaction of its own: until that ends, nobody can write."""
    household = select(HOUSEHOLD.c.id).where(HOUSEHOLD.c.id == household_id)
    (await conn.execute(household.with_for_update(read=True))).scalar_one()
    return await clock(conn)


class NotYet(ValueError):
    """A moment that hasn't come: nobody can say what will be known by then."""


async def past_moment(
    conn: AsyncConnection, household_id: uuid.UUID, known_at: datetime
) -> datetime:
    """An earlier moment somebody asked to read the household at. One still ahead is refused: a
    change made before it came would count as already seen."""
    now = await read_moment(conn, household_id)
    if known_at > now:
        raise NotYet(f"{known_at.isoformat()} hasn't come yet: Kako can't know what will be known")
    return known_at


async def write_moment(conn: AsyncConnection, household_id: uuid.UUID) -> datetime:
    """The time to date a write with, taken once it is this transaction's turn to write. Everything
    the household decided before it can be seen from here on."""
    household = select(HOUSEHOLD.c.id).where(HOUSEHOLD.c.id == household_id)
    (await conn.execute(household.with_for_update())).scalar_one()
    return await clock(conn)
