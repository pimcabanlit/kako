"""What "every plan tried" reads: the household's facts on its date. Reads only, and only the
household's rows; `engine.tried` tries the plans and `planning.tried` puts them in words. Nothing is
stored.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import cast

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.db.fact_store import load_entities, snapshot
from kako.db.models import Household
from kako.engine.tried import NothingToTry, try_plans
from kako.planning.tried import TriedView, nothing, screen

HOUSEHOLD = cast(Table, Household.__table__)


class NoPlans(Exception):
    """No plan can be tried on these facts; the message says why, in words."""


async def read_every_plan(
    conn: AsyncConnection, household_id: uuid.UUID, *, bill: int | None, without: int
) -> TriedView:
    """Every plan that fits in a sentence, tried on the household's date and set beside its own. A
    second or so of arithmetic, on a thread of its own so that nothing else waits for it."""
    on = (
        await conn.execute(select(HOUSEHOLD.c.as_of_date).where(HOUSEHOLD.c.id == household_id))
    ).scalar_one()
    entities = await load_entities(conn, household_id)
    snap = await snapshot(conn, household_id, on)

    def work() -> TriedView:
        return screen(try_plans(snap, entities, bill=bill, without=without), entities)

    try:
        return await asyncio.to_thread(work)
    except NothingToTry as exc:
        raise NoPlans(f"Nothing to try: {nothing(exc, entities)}.") from None


__all__ = ["NoPlans", "read_every_plan"]
