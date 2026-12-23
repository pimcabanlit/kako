"""A turn is written down before it is asked: `turn_run`, and what it was told, `turn_call`.

Until now a turn left a row only once its answer was kept, so one whose process died was lost, with
everything its finished model calls had cost. `turn_run` holds the household's message from the
moment Kako starts on it, and `turn_call` each model call and Meko search with its reply, so the
next attempt asks only for what is missing (docs/architecture.md, "Turns that survive a crash").

`ix_turn_run_one_unfinished` lets one turn of a session be unfinished at a time.

Turns kept before this migration have no `turn_run` row. The way back is `alembic downgrade 0013`,
which drops both tables: a turn unfinished then is lost, as every unfinished turn was before.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "turn_run",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("meko_turn_seed", sa.Text(), nullable=False),
        sa.Column("said_by", sa.Uuid(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("known_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("architecture", sa.Text(), nullable=False),
        sa.Column("recorded_replay", sa.Boolean(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("reused", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("why", sa.Text(), nullable=True),
        sa.Column("sealed", JSON, nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "architecture IN ('specialists', 'single')", name=op.f("ck_turn_run_architecture")
        ),
        sa.CheckConstraint(
            "status IN ('running', 'stopped', 'failed', 'kept')", name=op.f("ck_turn_run_status")
        ),
        sa.CheckConstraint("attempt >= 1 AND reused >= 0", name=op.f("ck_turn_run_counts")),
        sa.ForeignKeyConstraint(
            ["session_id"], ["session.id"], name=op.f("fk_turn_run_session_id_session")
        ),
        sa.ForeignKeyConstraint(
            ["said_by"], ["person.id"], name=op.f("fk_turn_run_said_by_person")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_turn_run")),
        sa.UniqueConstraint(
            "session_id", "meko_turn_seed", name=op.f("uq_turn_run_session_id_meko_turn_seed")
        ),
    )
    op.create_index(
        "ix_turn_run_one_unfinished",
        "turn_run",
        ["session_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('running', 'stopped')"),
    )
    op.create_table(
        "turn_call",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("turn_run_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("call_key", sa.Text(), nullable=False),
        sa.Column("request_sha256", sa.Text(), nullable=False),
        sa.Column("agent", sa.Text(), nullable=True),
        sa.Column("deployment", sa.Text(), nullable=True),
        sa.Column("worst_tokens", sa.Integer(), nullable=False),
        sa.Column("worst_cost_usd", sa.Numeric(12, 6), nullable=False),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reply", JSON, nullable=True),
        sa.Column("replied_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('model', 'search')", name=op.f("ck_turn_call_kind")),
        sa.CheckConstraint(
            "agent IN ('orchestrator', 'budget', 'debt', 'savings', 'goals', 'dreaming')",
            name=op.f("ck_turn_call_agent"),
        ),
        sa.CheckConstraint(
            "worst_tokens >= 0 AND worst_cost_usd >= 0", name=op.f("ck_turn_call_not_negative")
        ),
        sa.CheckConstraint(
            "(reply IS NULL) = (replied_at IS NULL)", name=op.f("ck_turn_call_replied")
        ),
        sa.ForeignKeyConstraint(
            ["turn_run_id"], ["turn_run.id"], name=op.f("fk_turn_call_turn_run_id_turn_run")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_turn_call")),
        sa.UniqueConstraint(
            "turn_run_id",
            "call_key",
            "request_sha256",
            name=op.f("uq_turn_call_turn_run_id_call_key_request_sha256"),
        ),
    )


def downgrade() -> None:
    op.drop_table("turn_call")
    op.drop_index("ix_turn_run_one_unfinished", table_name="turn_run")
    op.drop_table("turn_run")
