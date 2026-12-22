"""The date API: when the goal that waits is reached, and why that day and not another.

- `GET /api/v1/date`: the day, beside the one the household set; what it still waits for; the day at
  the household's real months, and the range their better and worse halves give; how much more a
  month would reach it on time; every time the day moved, with what moved it; and what is owed and
  saved month by month, as it was, as the plan has it, and as the first plan had it. `goal` is null
  for a household with no goal that waits.

Read-only, and only the household's rows (`db.goal_date_read`, `planning.goal_date`). Every date and
amount comes from the engine or a fact, written out by code. Kako has no sign-in yet: the app
answers only on loopback (see `api.app`).
"""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from kako.api.sessions import _household, _services
from kako.db.goal_date_read import read_goal_date
from kako.engine import EngineInputError

router = APIRouter(prefix="/api/v1", tags=["date"])


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class WhenOut(_Out):
    on: date | None
    within: str | None
    why_not: str | None


class NeedOut(_Out):
    kind: str  # debts, fund, saved, after
    title: str
    on: date | None
    held: bool
    note: str | None


class LearnedLineOut(_Out):
    name: str
    told: str
    average: str
    without: date | None
    later: int


class LearnedOut(_Out):
    when: WhenOut
    later: int
    lines: list[LearnedLineOut]
    waiting: int  # proposals that wait for a yes
    kept: int  # the household turned them down


class RangeOut(_Out):
    better: WhenOut
    worse: WhenOut
    months: int


class TakesOut(_Out):
    amount: str | None  # null: no amount does
    learned: bool


class CauseOut(_Out):
    title: str
    detail: str
    moved: int


class MoveOut(_Out):
    on: date
    when: WhenOut
    moved: int | None
    causes: list[CauseOut]


class RoadPointOut(_Out):
    on: date
    owed: int  # centavos, for the chart
    saved: int
    owed_text: str
    saved_text: str


class RoadOut(_Out):
    behind: list[RoadPointOut]
    ahead: list[RoadPointOut]
    first: list[RoadPointOut]


class GoalDateOut(_Out):
    as_of: date
    name: str
    when: WhenOut
    target: date | None
    on_time: bool | None
    late: str | None
    needs: list[NeedOut]
    learned: LearnedOut | None
    range: RangeOut | None
    takes: list[TakesOut]
    moves: list[MoveOut]
    road: RoadOut


class DateOut(BaseModel):
    goal: GoalDateOut | None


@router.get("/date", response_model=DateOut)
async def read_date_screen(request: Request, household_id: uuid.UUID | None = None) -> DateOut:
    """When the household's goal that waits is reached, every date from the engine."""
    services = _services(request)
    household, _ = await _household(services.engine, household_id)
    async with services.engine.connect() as conn:
        try:
            found = await read_goal_date(conn, household)
        except EngineInputError as exc:
            detail = f"the engine can't read these facts: {exc}"
            raise HTTPException(status_code=409, detail=detail) from exc
    return DateOut(goal=None if found is None else GoalDateOut.model_validate(found))
