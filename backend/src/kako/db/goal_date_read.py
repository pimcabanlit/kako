"""What the date screen reads: every fact of the household's, on its date, and whether its real
months have been asked about. Reads only, and only the household's rows; `planning.goal_date` works
out the rest.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import cast
from zoneinfo import ZoneInfo

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.db.fact_store import load_entities, load_facts
from kako.db.models import Household
from kako.db.months_asked import NO, asked_about_months
from kako.planning.goal_date import GoalDate, goal_date

HOUSEHOLD = cast(Table, Household.__table__)


async def read_goal_date(conn: AsyncConnection, household_id: uuid.UUID) -> GoalDate | None:
    """The date screen for the household on its date; None when no goal of its waits."""
    head = (
        await conn.execute(
            select(HOUSEHOLD.c.as_of_date, HOUSEHOLD.c.timezone).where(
                HOUSEHOLD.c.id == household_id
            )
        )
    ).one()
    facts = await load_facts(conn, household_id)
    entities = await load_entities(conn, household_id)
    zone = ZoneInfo(head.timezone)
    screen = goal_date(household_id, facts, entities, head.as_of_date, zone)
    if screen is None or screen.learned is None:
        return screen
    last = {
        (a.entity_id, a.attribute): a.standing
        for a in await asked_about_months(conn, household_id)
        if a.standing != "expired"
    }
    stand = [last.get((line.entity_id, line.attribute)) for line in screen.learned.lines]
    learned = replace(
        screen.learned, waiting=stand.count("pending"), kept=sum(s in NO for s in stand)
    )
    return replace(screen, learned=learned)


__all__ = ["read_goal_date"]
