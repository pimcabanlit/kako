"""The bill API: one bill, every way it can be paid, and the one the household chose.

- `POST /api/v1/bill`: the bill each way it can be paid: all of it now, the terms the household was
  offered, and what its lessons for that place say to ask for. Each with what it costs over the bill
  and the day it brings the goal that waits. It reads and saves nothing: it is a POST because what
  is asked doesn't fit an address, and an address is kept in a browser's history.
- `POST /api/v1/bill/choose`: an adult keeps one of them as the household's decision, in their own
  words. The ways are worked out again from the household's facts, never taken from the request.

Terms are typed as a person writes them (30%, 6, 1.5%) and read by code (`planning.ways`). Every
date and amount is the engine's; no model is asked. Kako has no sign-in yet: the app answers only on
loopback, and these routes take JSON only.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from kako.api.proposals import _json_only
from kako.api.sessions import _household, _services
from kako.db.bill_store import MAX_WORDS, Bill, choose_way, compare_ways
from kako.db.lesson_store import LessonError
from kako.db.proposal_store import ProposalError
from kako.engine import EngineInputError
from kako.engine.ways import TermsError
from kako.facts.proposals import MAX_LABEL, MAX_PLACE
from kako.planning.bill import MAX_NAME, MAX_OFFERS
from kako.planning.ways import read_bill, read_terms

router = APIRouter(prefix="/api/v1/bill", tags=["bill"])

Typed = Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)]
Place = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_PLACE)]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TermsIn(_In):
    """Terms as a person types them."""

    down: Typed = "0%"  # the share paid now
    months: Typed  # the payments after that, one a month
    monthly: Typed = "0%"  # the flat rate a month on the loan
    kept: Typed = "0%"  # the share of the loan the lender keeps


class OfferIn(TermsIn):
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME)
    ]


class BillIn(_In):
    amount: Typed  # 70,000
    on: date | None = None  # unset: the household's date
    place: Place = ""
    kind: Annotated[str, StringConstraints(max_length=20)] = "hospital"
    offers: Annotated[list[OfferIn], Field(max_length=MAX_OFFERS)] = []
    household_id: uuid.UUID | None = None  # unset: the only household


class ChooseIn(BillIn):
    chosen: Annotated[str, StringConstraints(min_length=1, max_length=MAX_LABEL)]  # a way's name
    words: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_WORDS)
    ]
    person_id: uuid.UUID  # the adult who decides (no sign-in yet)


class WhenOut(_Out):
    on: date | None
    within: str | None
    why_not: str | None


class LessonMarkOut(_Out):
    id: uuid.UUID
    ask_for: str
    state: str
    went: str


class WayOut(_Out):
    name: str
    terms: str
    now: str
    payment: str | None
    months: str | None
    cost: str
    free: bool
    when: WhenOut
    later: int | None
    doable: bool
    cheapest: bool
    soonest: bool
    lesson: LessonMarkOut | None


class BillOut(_Out):
    on: date
    amount: str
    goal: str | None
    target: date | None
    without: WhenOut | None
    ways: list[WayOut]
    apart: str | None
    first: str | None


class ChosenOut(_Out):
    decision_id: uuid.UUID
    already: bool


def read(body: BillIn) -> Bill:
    """What was typed, read by code; `TermsError` says what can't be."""
    return Bill(
        amount=read_bill(body.amount),
        on=body.on,
        place=" ".join(body.place.split()) or None,
        kind=body.kind,
        offers=tuple(
            (o.name, read_terms(o.down, o.months, o.monthly, o.kept)) for o in body.offers
        ),
    )


@router.post("", response_model=BillOut)
async def compare(body: BillIn, request: Request) -> BillOut:
    """The bill, each way it can be paid. Nothing is saved."""
    _json_only(request)
    services = _services(request)
    household, _ = await _household(services.engine, body.household_id)
    async with services.engine.connect() as conn:
        try:
            compared = await compare_ways(conn, household, read(body))
        except TermsError as exc:
            raise HTTPException(422, str(exc)) from None
        except EngineInputError as exc:
            raise HTTPException(409, f"the engine can't read these facts: {exc}") from exc
    return BillOut.model_validate(compared.screen)


@router.post("/choose", response_model=ChosenOut)
async def choose(body: ChooseIn, request: Request) -> ChosenOut:
    """Keep one of the ways as the household's decision."""
    _json_only(request)
    services = _services(request)
    household, _ = await _household(services.engine, body.household_id)
    async with services.engine.begin() as conn:
        try:
            chosen = await choose_way(
                conn, household, read(body), chosen=body.chosen, words=body.words,
                person_id=body.person_id, now=datetime.now(UTC),
            )  # fmt: skip
        except TermsError as exc:
            raise HTTPException(422, str(exc)) from None
        except (ProposalError, LessonError, EngineInputError) as exc:
            raise HTTPException(409, str(exc)) from None
    return ChosenOut.model_validate(chosen)
