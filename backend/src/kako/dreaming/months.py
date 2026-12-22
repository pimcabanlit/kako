"""Dreaming's last step against Postgres: what the household's real months say about its numbers
(docs/data-model.md, "Real months against the plan"; the rules are `engine/months.py`).

No model is asked. Code sets each real month beside what Kako held for it, and where the average of
the months would have predicted unseen months better than the number held now, that average becomes
a pending proposal: each month it rests on as evidence, and the words saying what was worked out.
A person says yes or no like to any other proposal. One question at a time: nothing is proposed for
a line while an earlier one waits, and after a no only once two more months are in.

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
from kako.db.models import Household, Proposal, ProposalEvidence
from kako.db.proposal_store import WORKED_OUT, Evidence, propose
from kako.engine.dates import add_months
from kako.engine.months import AMOUNT, Line, lines, month_after, months_named, worked_from
from kako.facts.proposals import fact_payload, fact_target, idempotency_key
from kako.facts.snapshot import Snapshot, take_snapshot

HOUSEHOLD = cast(Table, Household.__table__)
PROPOSAL = cast(Table, Proposal.__table__)
EVIDENCE = cast(Table, ProposalEvidence.__table__)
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


async def _asked(
    conn: AsyncConnection, household_id: uuid.UUID, line: Line
) -> tuple[str, date] | None:
    """The last time the household was asked about this line's months: the proposal's status, and
    the last month it rested on."""
    rows = await conn.execute(
        select(PROPOSAL.c.status, EVIDENCE.c.ref)
        .join(EVIDENCE, EVIDENCE.c.proposal_id == PROPOSAL.c.id)
        .where(
            PROPOSAL.c.household_id == household_id,
            PROPOSAL.c.payload["entity_id"].astext == str(line.entity_id),
            PROPOSAL.c.payload["attribute"].astext == AMOUNT[line.kind],
            EVIDENCE.c.kind == WORKED_OUT,
        )
    )
    found = [(status, named[1]) for status, ref in rows if (named := months_named(ref))]
    return max(found, key=lambda f: f[1], default=None)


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
    starts on or after `on`. The same months are never asked about twice."""
    _, found = await look_at_months(conn, household_id, on, now)
    starts = month_after(on)
    made: list[Looked] = []
    for line in found:
        if line.why_not is not None or line.average is None:
            continue
        last = line.stands_for[-1].month
        asked = await _asked(conn, household_id, line)
        if asked is not None and asked[0] == "pending":
            made.append(Looked(line, "waiting"))
            continue
        if asked is not None and asked[0] != "approved" and last < add_months(asked[1], AFTER_A_NO):
            made.append(Looked(line, "refused_lately"))
            continue
        attribute = AMOUNT[line.kind]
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
            idempotency_key=idempotency_key(
                f"months:{household_id}:{last:%Y-%m}",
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
