"""Sessions layer: a planning session is one Meko conversation, and its turns as shown."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from kako.db.base import Base
from kako.db.models._columns import enum_check, fk, uuid_pk


class Session(Base):
    __tablename__ = "session"

    id: Mapped[uuid.UUID] = uuid_pk()
    household_id: Mapped[uuid.UUID] = fk("household.id")
    meko_conversation_id: Mapped[str] = mapped_column(Text, unique=True)
    title: Mapped[str] = mapped_column(Text)
    household_date: Mapped[date] = mapped_column(Date)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SessionParticipant(Base):
    __tablename__ = "session_participant"

    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("session.id"), primary_key=True)
    person_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("person.id"), primary_key=True)


class SessionTurn(Base):
    __tablename__ = "session_turn"
    __table_args__ = (UniqueConstraint("session_id", "meko_turn_seed"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    session_id: Mapped[uuid.UUID] = fk("session.id")
    meko_turn_seed: Mapped[str] = mapped_column(Text)
    said_by: Mapped[uuid.UUID | None] = fk("person.id", nullable=True)
    message: Mapped[str] = mapped_column(Text)
    shown: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TurnContext(Base):
    """What the agents of one turn were given, and what the orchestrator noted for the next turn.

    Written once with the turn's `session_turn` row: the brief as sent, the conversation's window
    (which earlier turns went word for word, as one line, or were left out), the brief's Meko
    search, and the orchestrator's `topic` and `asks`, which the next turn's session state reads.
    """

    __tablename__ = "turn_context"
    __table_args__ = (UniqueConstraint("session_id", "meko_turn_seed"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    session_id: Mapped[uuid.UUID] = fk("session.id")
    meko_turn_seed: Mapped[str] = mapped_column(Text)
    brief: Mapped[str] = mapped_column(Text)
    brief_tokens: Mapped[int] = mapped_column(Integer)
    history: Mapped[dict[str, Any]] = mapped_column(JSONB)
    search_query: Mapped[str | None] = mapped_column(Text, nullable=True)
    topic: Mapped[str | None] = mapped_column(Text, nullable=True)
    asks: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TurnRun(Base):
    """One turn while Kako works on it, from the message to the kept answer.

    Written before anything is asked, so a turn whose process died is still there to finish. At
    most one turn of a session is unfinished at a time.
    """

    __tablename__ = "turn_run"
    __table_args__ = (
        enum_check("turn_run", "architecture"),
        enum_check("turn_run", "status"),
        CheckConstraint("attempt >= 1 AND reused >= 0", name="counts"),
        UniqueConstraint("session_id", "meko_turn_seed"),
        Index(
            "ix_turn_run_one_unfinished",
            "session_id",
            unique=True,
            postgresql_where=text("status IN ('running', 'stopped')"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    session_id: Mapped[uuid.UUID] = fk("session.id")
    meko_turn_seed: Mapped[str] = mapped_column(Text)
    said_by: Mapped[uuid.UUID | None] = fk("person.id", nullable=True)
    message: Mapped[str] = mapped_column(Text)
    known_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    architecture: Mapped[str] = mapped_column(Text)
    recorded_replay: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(Text)
    attempt: Mapped[int] = mapped_column(Integer)
    reused: Mapped[int] = mapped_column(Integer, server_default=text("0"), default=0)
    why: Mapped[str | None] = mapped_column(Text)
    sealed: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TurnCall(Base):
    """One thing an unfinished turn asked a model or Meko, and what it was told.

    Written before a model is asked and completed with its reply. Deleted once the answer is
    sealed: it is a turn's working notes, not a record.
    """

    __tablename__ = "turn_call"
    __table_args__ = (
        enum_check("turn_call", "kind"),
        enum_check("turn_call", "agent"),
        CheckConstraint("worst_tokens >= 0 AND worst_cost_usd >= 0", name="not_negative"),
        CheckConstraint("(reply IS NULL) = (replied_at IS NULL)", name="replied"),
        UniqueConstraint("turn_run_id", "call_key", "request_sha256"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    turn_run_id: Mapped[uuid.UUID] = fk("turn_run.id")
    kind: Mapped[str] = mapped_column(Text)
    call_key: Mapped[str] = mapped_column(Text)
    request_sha256: Mapped[str] = mapped_column(Text)
    agent: Mapped[str | None] = mapped_column(Text)
    deployment: Mapped[str | None] = mapped_column(Text)
    worst_tokens: Mapped[int] = mapped_column(Integer)
    worst_cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reply: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True))
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
