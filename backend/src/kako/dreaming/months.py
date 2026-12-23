"""Dreaming's last step against Postgres: what the household's real months say about its numbers
(docs/data-model.md, "Real months against the plan"; the rules are `engine/months.py`).

No model is asked. Code sets each real month beside what Kako held for it, and where the average of
the months would have predicted unseen months better than the number held now, that average becomes
a pending proposal: each month it rests on as evidence, and the words saying what was worked out.
A person says yes or no like to any other proposal. One question about a line at a time, kept in
step with its months: when a month is added or taken back, or the number held now changes, the one
that waits expires and what the months say now is asked instead. After a no, or a yes that was taken
back, the line is asked about again only once two more months are in.

It runs at the end of each dreaming run, and with `kako months --propose`.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final, Literal, cast
from zoneinfo import ZoneInfo

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.agents.present import day, money
from kako.db.fact_store import load_entities, load_facts
from kako.db.models import Household
from kako.db.months_asked import NO, Asked, asked_about_months
from kako.db.proposal_store import WORKED_OUT, Evidence, expire, propose
from kako.engine.dates import add_months
from kako.engine.months import AMOUNT, Line, lines, month_after, worked_from
from kako.facts.proposals import fact_payload, fact_target, idempotency_key
from kako.facts.snapshot import Snapshot, take_snapshot

HOUSEHOLD = cast(Table, Household.__table__)
AFTER_A_NO: Final = 2  # more real months before the same line is asked about again


@dataclass(frozen=True)
class Looked:
    """One line whose months are the better guide, and what became of it."""

    line: Line
    outcome: Literal["proposed", "waiting", "refused_lately"]
    proposal_id: uuid.UUID | None = None


def month_words(day_: date) -> str:
    return day_.strftime("%B %Y")


def explanation(line: Line) -> str:
    """Why it is proposed: the two numbers, and how far off each was on months it hadn't seen."""
    first, last = line.stands_for[0].month, line.stands_for[-1].month
    spent = "came in at" if line.kind == "income" else "came to"
    return (
        f"{line.name} {spent} {money(line.average or 0)} a month on average from "
        f"{month_words(first)} to {month_words(last)}; Kako has {money(line.held_amount)}. "
        f"Kako tried both on the last {len(line.tried.months)} months: {money(line.held_amount)} "
        f"missed by {money(line.tried.held_missed)} in all, and the average of the months before "
        f"each one by {money(line.tried.average_missed)}."
    )


def _evidence(line: Line, starts: date) -> list[Evidence]:
    months = line.stands_for
    each = [
        Evidence(
            "fact", str(m.actual_id), f"{line.name}, {month_words(m.month)}: {money(m.actual)}"
        )
        for m in months
    ]
    said = (
        f"{money(line.average or 0)} a month is the average of these {len(months)} months. "
        f"It starts on {day(starts)}."
    )
    return [*each, Evidence(WORKED_OUT, worked_from(months[0].month, months[-1].month), said)]


def _still_asks(asked: Asked, found: Sequence[Line]) -> bool:
    """Whether a question that waits is still the one the months ask: the same months, against the
    number held now."""
    return any(
        line.why_not is None
        and (line.entity_id, AMOUNT[line.kind]) == (asked.entity_id, asked.attribute)
        and line.held.id == asked.replaces
        and {m.actual_id for m in line.stands_for} == asked.months
        for line in found
    )


async def look_at_months(
    conn: AsyncConnection, household_id: uuid.UUID, on: date, known_at: datetime
) -> tuple[Snapshot, Sequence[Line]]:
    """The household's lines with real months on a date, as Kako knew them at a time."""
    zone = (
        await conn.execute(select(HOUSEHOLD.c.timezone).where(HOUSEHOLD.c.id == household_id))
    ).scalar_one()
    snapshot = take_snapshot(household_id, await load_facts(conn, household_id), on, known_at)
    return snapshot, lines(snapshot, await load_entities(conn, household_id), ZoneInfo(zone))


async def propose_from_months(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    *,
    on: date,
    now: datetime,
    dream_run_id: uuid.UUID | None = None,
) -> list[Looked]:
    """A pending proposal for each line whose months are the better guide, from the first month that
    starts on or after `on`. A question that waits and no longer says what the months say expires
    first."""
    # One look at a time, and no approval between reading the questions and asking a new one.
    await conn.execute(
        select(HOUSEHOLD.c.id).where(HOUSEHOLD.c.id == household_id).with_for_update()
    )
    _, found = await look_at_months(conn, household_id, on, now)
    starts = month_after(on)
    asked = await asked_about_months(conn, household_id)
    # A look at an earlier day (an older session dreamed over late) can't judge a question that
    # rests on a month it doesn't see.
    stale = [
        a.proposal_id
        for a in asked
        if a.standing == "pending" and add_months(a.last, 1) <= on and not _still_asks(a, found)
    ]
    if stale:
        await expire(conn, stale, at=now)
    made: list[Looked] = []
    for line in found:
        if line.why_not is not None or line.average is None:
            continue
        attribute = AMOUNT[line.kind]
        before = [a for a in asked if (a.entity_id, a.attribute) == (line.entity_id, attribute)]
        if any(a.standing == "pending" and a.proposal_id not in stale for a in before):
            made.append(Looked(line, "waiting"))
            continue
        noes = [a.last for a in before if a.standing in NO]
        if noes and line.stands_for[-1].month < add_months(max(noes), AFTER_A_NO):
            made.append(Looked(line, "refused_lately"))
            continue
        proposed = await propose(
            conn,
            household_id=household_id,
            kind="replace_fact",
            payload=fact_payload(
                entity_id=line.entity_id,
                attribute_key=attribute,
                value=line.average,
                valid_from=starts,
                replaces=line.held.id,
            ),
            explanation=explanation(line),
            # Its place in the line's own count of questions: each is asked once.
            idempotency_key=idempotency_key(
                f"months:{household_id}:{len(before) + 1}",
                "replace_fact",
                fact_target(line.entity_id, attribute, starts),
            ),
            evidence=_evidence(line, starts),
            today=on,
            created_at=now,
            dream_run_id=dream_run_id,
        )
        made.append(Looked(line, "proposed", proposed.proposal_id))
    return made
