"""An option the household changed, and why a proposal was turned down.

- `decision_option.changed_from`: the label of the option the household changed to make this one,
  its own version. Its amounts are its run's scenario, so it must have a run.
- `proposal.rejected_because`: why not, in the household's words, when they said. Only a rejected
  proposal has one; it is written with the no and, like every decided proposal, never changes.

The way back is `alembic downgrade 0014`, which drops both columns: which option was changed and the
reasons are lost, the choices themselves are kept.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("decision_option", sa.Column("changed_from", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_decision_option_changed"),
        "decision_option",
        "changed_from IS NULL OR calc_run_id IS NOT NULL",
    )
    op.add_column("proposal", sa.Column("rejected_because", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_proposal_because"),
        "proposal",
        "rejected_because IS NULL OR status = 'rejected'",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_proposal_because"), "proposal", type_="check")
    op.drop_column("proposal", "rejected_because")
    op.drop_constraint(op.f("ck_decision_option_changed"), "decision_option", type_="check")
    op.drop_column("decision_option", "changed_from")
