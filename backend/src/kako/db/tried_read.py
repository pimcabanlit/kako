"""What "every plan tried" reads: the household's facts on its date, or for a plan's options, the
facts its turn was worked out from (`compare_read.read_options`). Reads only, and only the
household's rows; `engine.tried` tries the plans and `planning.tried` puts them in words. Nothing is
stored.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import cast

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.db.compare_read import NotComparable, read_options
from kako.db.fact_store import load_entities, snapshot
from kako.db.models import Household
from kako.engine import EngineInputError
from kako.engine.tried import NothingToTry, try_options, try_plans
from kako.planning.tried import OffersView, TriedView, nothing, offers, screen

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


async def read_options_tried(
    conn: AsyncConnection, household_id: uuid.UUID, plan_id: uuid.UUID
) -> OffersView | None:
    """A plan's options beside every plan that fits in a sentence (T-6), or None when the household
    has no such plan. Raises NotComparable when they can't be set beside anything."""
    found = await read_options(conn, household_id, plan_id)
    if found is None:
        return None

    def work() -> OffersView:
        tried, offered = try_options(found.snapshot, found.entities, found.options)
        return offers(tried, offered, found.entities)

    try:
        return await asyncio.to_thread(work)
    except NothingToTry as exc:
        raise NoPlans(f"Nothing to try: {nothing(exc, found.entities)}.") from None
    except EngineInputError as exc:
        raise NotComparable(f"the engine can't run this plan's options: {exc}") from None


__all__ = ["NoPlans", "read_every_plan", "read_options_tried"]
