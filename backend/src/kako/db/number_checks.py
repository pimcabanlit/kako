"""The number check in Postgres: one `number_check` row per text checked (V-10).

A row is written when a text is sent back for its numbers (`regenerated`) and when a text is final
(`pass`, or `fail` with its unmatched numbers flagged). A turn's checks are written with its answer,
in one transaction: each is about a text the household can read, or one it was spared. Never edited.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import cast

from sqlalchemy import Table
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.agents.checks import CheckRecord
from kako.db.models import NumberCheck

NUMBER_CHECK = cast(Table, NumberCheck.__table__)


async def write_checks(
    conn: AsyncConnection,
    records: Sequence[CheckRecord],
    *,
    session_id: uuid.UUID | None,
    calc_run_id: uuid.UUID,
) -> None:
    """Keep each check of a turn's texts, held against the turn's run (its what-ifs are runs of the
    same snapshot), in the caller's transaction."""
    if not records:
        return
    await conn.execute(
        NUMBER_CHECK.insert(),
        [
            {
                "id": uuid.uuid4(),
                "session_id": session_id,
                "calc_run_id": calc_run_id,
                "subject": r.subject,
                "subject_id": r.subject_id,
                "checked_text": r.checked_text,
                "numbers": [n.as_json() for n in r.numbers],
                "result": r.result,
                "created_at": r.created_at,
            }
            for r in records
        ],
    )
