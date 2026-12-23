"""One bill in the household's own numbers, and the way it chose to pay (docs/data-model.md, "Ways
to pay a bill").

Comparing reads only. Choosing keeps a decision, through the proposal store like every other change
(V-08): the ways worked out again here from the household's facts, never taken from what the screen
sends back, the one an adult chose, what the engine says against each of the others, and their own
words for why. If a lesson said to ask for that way, the decision is said to rest on it (L-5), so it
is named the day the lesson is withdrawn.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final, cast

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.agents.present import money
from kako.agents.shown import BILL_SESSION
from kako.db.fact_store import load_entities, snapshot
from kako.db.lesson_store import mark_used, read_lessons
from kako.db.models import Decision, Household, Proposal, Session
from kako.db.proposal_store import Evidence, ProposalError, approve, propose
from kako.decisions.assumptions import assumptions
from kako.engine.dates import add_months
from kako.engine.ways import Terms, TermsError, Way
from kako.facts.proposals import MAX_OPTIONS, DecisionWrite, OptionWrite, decision_payload
from kako.facts.proposals import idempotency_key as key_of
from kako.facts.snapshot import Snapshot
from kako.lessons.kept import for_place
from kako.lessons.model import BILL_WORDS
from kako.planning.bill import BillScreen, Offer, bill_screen, offers_for, why_not_chosen

HOUSEHOLD = cast(Table, Household.__table__)
SESSION = cast(Table, Session.__table__)
PROPOSAL = cast(Table, Proposal.__table__)
DECISION = cast(Table, Decision.__table__)
MAX_WORDS: Final = 500
AHEAD: Final = 24  # how many months ahead of the household's date a bill can be


@dataclass(frozen=True)
class Bill:
    amount: int
    on: date | None = None  # None: the household's date
    place: str | None = None
    kind: str = "hospital"
    offers: tuple[tuple[str, Terms], ...] = ()

    @property
    def question(self) -> str:
        """ "How do we pay a hospital bill of ₱70,000.00 at San Roque Hospital?"."""
        where = f" at {self.place}" if self.place else ""
        return f"How do we pay {BILL_WORDS[self.kind]} of {money(self.amount)}{where}?"


@dataclass(frozen=True)
class Compared:
    screen: BillScreen
    snapshot: Snapshot
    offers: tuple[Offer, ...]
    ways: tuple[Way, ...]


@dataclass(frozen=True)
class Chosen:
    decision_id: uuid.UUID
    already: bool  # the same bill and the same way, chosen before: nothing changed


async def compare_ways(
    conn: AsyncConnection, household_id: uuid.UUID, bill: Bill, known_at: datetime | None = None
) -> Compared:
    """The bill each way it can be paid, the household's lessons for the place among them."""
    if bill.kind not in BILL_WORDS:
        raise TermsError(f"{bill.kind!r} isn't a kind of bill")
    today = (
        await conn.execute(select(HOUSEHOLD.c.as_of_date).where(HOUSEHOLD.c.id == household_id))
    ).scalar_one()
    on = bill.on or today
    if not today <= on <= add_months(today, AHEAD):
        raise TermsError(
            f"a bill is on {today} or in the {AHEAD} months after it: the plan before that is past"
        )
    kept = await read_lessons(conn, household_id) if bill.place else ()
    offers = offers_for(bill.offers, for_place(kept, bill.place or "", bill.kind))
    entities = await load_entities(conn, household_id)
    snap = await snapshot(conn, household_id, today, known_at)
    screen, ways = bill_screen(snap, entities, bill.amount, offers, on)
    return Compared(screen, snap, offers, ways)


def _key(household_id: uuid.UUID, bill: Bill, on: date, chosen: str) -> str:
    said = json.dumps(
        [
            bill.amount, on.isoformat(), (bill.place or "").lower(), bill.kind,
            [[name, t.down, t.months, t.monthly, t.kept] for name, t in bill.offers],
        ],
        default=str,
    )  # fmt: skip
    digest = hashlib.sha256(f"{household_id}:{said}".encode()).hexdigest()[:24]
    return key_of(f"bill:{digest}", "decision", chosen)


async def choose_way(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    bill: Bill,
    *,
    chosen: str,
    words: str,
    person_id: uuid.UUID,
    now: datetime,
) -> Chosen:
    """The way an adult chose to pay the bill, kept as a decision in the caller's transaction."""
    words = " ".join(words.split())
    if not 1 <= len(words) <= MAX_WORDS:
        raise ProposalError(f"say why in 1 to {MAX_WORDS} characters")
    compared = await compare_ways(conn, household_id, bill, now)
    on, by_name = compared.screen.on, {w.name: w for w in compared.ways}
    if chosen not in by_name:
        raise ProposalError(f"{chosen!r} isn't one of the ways to pay this bill")
    if by_name[chosen].path.flag == "runs_out":
        raise ProposalError(f"{chosen} can't be done: the savings run out on the way")
    key = _key(household_id, bill, on, chosen)
    before = await conn.execute(
        select(DECISION.c.id)
        .join(PROPOSAL, PROPOSAL.c.id == DECISION.c.proposal_id)
        .where(PROPOSAL.c.idempotency_key == key, DECISION.c.household_id == household_id)
    )
    if (found := before.scalar_one_or_none()) is not None:
        return Chosen(found, already=True)

    session_id = uuid.uuid4()
    conversation = f"{BILL_SESSION}{session_id.hex}"
    await conn.execute(
        SESSION.insert().values(
            id=session_id,
            household_id=household_id,
            meko_conversation_id=conversation,
            title=bill.question,
            household_date=on,
            started_at=now,
            ended_at=now,
        )
    )
    way = by_name[chosen]
    # The one chosen and as many others as a decision holds, in the order they were shown.
    others = [w for w in compared.ways if w.name != chosen][: MAX_OPTIONS - 1]
    write = DecisionWrite(
        id=uuid.uuid4(),
        session_id=session_id,
        question=bill.question,
        reasoning=words,
        valid_from=on,
        chosen=chosen,
        options=tuple(
            OptionWrite(
                uuid.uuid4(), w.name, None,
                None if w.name == chosen else why_not_chosen(w, way) or words, (),
            )
            for w in (way, *others)
        ),
        assumptions=assumptions(compared.snapshot.at(on)),
        plan_id=None,
        revises=(),
    )  # fmt: skip
    said = Evidence("turn", f"{conversation}:t1", words, person_id)
    made = await propose(
        conn,
        household_id=household_id,
        kind="decision",
        payload=decision_payload(write),
        explanation=f"{bill.question} {chosen}",
        idempotency_key=key,
        evidence=[said],
        today=on,
        created_at=now,
    )
    await approve(conn, [made.proposal_id], person_id=person_id, decided_at=now)
    lesson = next((o.lesson for o in compared.offers if o.name == chosen), None)
    if lesson is not None:
        await mark_used(
            conn, household_id, lesson.id, kind="decision", row_id=write.id, on=on, now=now
        )
    return Chosen(write.id, already=False)


__all__ = ["Bill", "Chosen", "Compared", "choose_way", "compare_ways"]
