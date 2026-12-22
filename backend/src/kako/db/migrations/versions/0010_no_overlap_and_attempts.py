"""The database refuses two values at once (V-02), and a dreaming run counts its attempts.

- `fact` gains the exclusion constraint `ex_fact_no_overlap`: for one household, entity (or the
  household itself) and attribute, the validity windows of facts that aren't retracted never
  overlap. Until now only code checked it (V-02), so a write that went around the fact store could
  leave a person with two salaries on one day. It is checked at commit, because a replacement is
  inserted before the fact it replaces is closed. A retracted fact keeps its window without
  blocking its correction. `preference.habit` is left out: a household may hold several at once, one
  for each situation, which the constraint can't read out of the sentence; code still checks it.
- `dream_run` gains `attempt`, how many times the run was started. A worker writes the run's end
  only while the run is still on its own attempt, so one that was taken for dead and wakes up later
  can't write over the worker that took its place (kako/dreaming/job.py). A run that had started
  before this migration counts as one attempt.

It needs the `btree_gist` extension, which comes with Postgres and which a database's owner may
create. The upgrade fails, changing nothing, if two facts already overlap: `kako validate` names
them.

The way back is `alembic downgrade 0009`, which drops the constraint and the column. No fact
changes.
The extension stays, as something else in the database may use it.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.execute(
        """
        ALTER TABLE fact ADD CONSTRAINT ex_fact_no_overlap EXCLUDE USING gist (
            household_id WITH =,
            coalesce(entity_id, '00000000-0000-0000-0000-000000000000'::uuid) WITH =,
            attribute WITH =,
            daterange(valid_from, valid_to) WITH &&
        ) WHERE (status <> 'retracted' AND attribute <> 'preference.habit')
        DEFERRABLE INITIALLY DEFERRED
        """
    )
    op.add_column(
        "dream_run",
        sa.Column("attempt", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.execute("UPDATE dream_run SET attempt = 1 WHERE status <> 'queued'")


def downgrade() -> None:
    op.drop_column("dream_run", "attempt")
    op.execute("ALTER TABLE fact DROP CONSTRAINT ex_fact_no_overlap")
