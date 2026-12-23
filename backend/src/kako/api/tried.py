"""Every plan tried, over the API (docs/data-model.md, "Every plan tried", T-1 to T-5).

- `GET /api/v1/every-plan`: every plan that fits in a sentence, each worked out month by month as
  things stand and through every bad month tried, beside the household's own. `bill` is the bill
  tried, as a person types it (three months of essential spending when it isn't given), and
  `without` how many months the largest pay stops.

A look: nothing is written, and only the household's rows are read. Every date and amount comes from
the engine. Kako has no sign-in yet: the app answers only on loopback (see `api.app`).
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from kako.api.sessions import _household, _services
from kako.db.tried_read import NoPlans, read_every_plan
from kako.engine import EngineInputError
from kako.engine.tried import WITHOUT
from kako.engine.ways import TermsError
from kako.planning.ways import read_bill

router = APIRouter(prefix="/api/v1", tags=["every plan"])


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class StripOut(_Out):
    title: str
    short: list[bool]


class PlanOut(_Out):
    title: str
    plan: str | None  # null: the household's own
    how: str | None
    on: date | None
    why_not: str | None
    interest: str
    short: int
    latest: date | None
    beside: str | None
    strips: list[StripOut]


class SpotOut(_Out):
    plans: int
    plan: str
    on: date
    interest: int  # centavos, for the chart
    interest_text: str
    short: int
    today: bool
    picked: str | None


class EveryPlanOut(_Out):
    as_of: date
    plans: int
    bad: int
    bill: str
    pay: str | None
    without: int
    words: str
    days: str
    beaten: str
    beaten_by: int
    months: list[date]
    shown: list[PlanOut]
    spots: list[SpotOut]


@router.get("/every-plan", response_model=EveryPlanOut)
async def read_plans_tried(
    request: Request,
    household_id: uuid.UUID | None = None,
    bill: Annotated[str | None, Query(max_length=20)] = None,
    without: Annotated[int, Query(ge=0, le=12)] = WITHOUT,
) -> EveryPlanOut:
    """Every plan code can try, beside today's."""
    services = _services(request)
    household, _ = await _household(services.engine, household_id)
    try:
        amount = read_bill(bill) if bill and bill.strip() else None
    except TermsError as exc:
        raise HTTPException(422, str(exc)) from None
    async with services.engine.connect() as conn:
        try:
            found = await read_every_plan(conn, household, bill=amount, without=without)
        except NoPlans as exc:
            raise HTTPException(409, str(exc)) from None
        except EngineInputError as exc:
            raise HTTPException(409, f"the engine can't read these facts: {exc}") from exc
    return EveryPlanOut.model_validate(found)
