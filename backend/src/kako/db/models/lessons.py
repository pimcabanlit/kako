"""Lessons layer: what a person found out about a place, and what happened to it since."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from kako.db.base import Base
from kako.db.models._columns import RATE, enum_check, fk, uuid_pk


class Lesson(Base):
    """Never updated or deleted (migration 0013): what happens to a lesson is a `lesson_event`."""

    __tablename__ = "lesson"
    __table_args__ = (
        enum_check("lesson", "origin"),
        enum_check("lesson", "bill"),
        CheckConstraint(
            "down >= 0 AND down < 1 AND months BETWEEN 1 AND 60 "
            "AND monthly BETWEEN 0 AND 1 AND kept >= 0 AND kept < 1",
            name="terms",
        ),
        CheckConstraint("(origin = 'received') = (shared_by IS NOT NULL)", name="received"),
        UniqueConstraint("household_id", "ref"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    household_id: Mapped[uuid.UUID] = fk("household.id")
    ref: Mapped[uuid.UUID] = mapped_column(Uuid)
    origin: Mapped[str] = mapped_column(Text)
    place: Mapped[str] = mapped_column(Text)
    bill: Mapped[str] = mapped_column(Text)
    ask_for: Mapped[str] = mapped_column(Text)
    down: Mapped[Decimal] = mapped_column(RATE)
    months: Mapped[int] = mapped_column(Integer)
    monthly: Mapped[Decimal] = mapped_column(RATE)
    kept: Mapped[Decimal] = mapped_column(RATE)
    learned_on: Mapped[date] = mapped_column(Date)
    shared_by: Mapped[str | None] = mapped_column(Text)
    proposal_id: Mapped[uuid.UUID] = fk("proposal.id", unique=True)


class LessonEvent(Base):
    """Append only (migration 0013)."""

    __tablename__ = "lesson_event"
    __table_args__ = (
        enum_check("lesson_event", "kind"),
        CheckConstraint(
            "(kind = 'used') = (num_nonnulls(plan_id, decision_id) = 1) "
            "AND num_nonnulls(plan_id, decision_id) <= 1",
            name="used",
        ),
        CheckConstraint(
            "(kind = 'tested') = (cost_less IS NOT NULL) "
            "AND (kind = 'tested') = (passed IS NOT NULL) "
            "AND (kind = 'tested' OR months_sooner IS NULL)",
            name="tested",
        ),
        CheckConstraint(
            "kind IN ('held', 'failed', 'withdrawn') OR NOT tell_others", name="tell_others"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    lesson_id: Mapped[uuid.UUID] = fk("lesson.id")
    kind: Mapped[str] = mapped_column(Text)
    on_date: Mapped[date] = mapped_column(Date)
    person_id: Mapped[uuid.UUID | None] = fk("person.id", nullable=True)
    words: Mapped[str | None] = mapped_column(Text)
    tell_others: Mapped[bool] = mapped_column(Boolean)
    plan_id: Mapped[uuid.UUID | None] = fk("plan.id", nullable=True)
    decision_id: Mapped[uuid.UUID | None] = fk("decision.id", nullable=True)
    cost_less: Mapped[int | None] = mapped_column(BigInteger)
    months_sooner: Mapped[int | None] = mapped_column(Integer)
    passed: Mapped[bool | None] = mapped_column(Boolean)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
