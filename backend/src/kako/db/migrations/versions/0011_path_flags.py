"""Two reasons a goal that waits has no month: `runs_out` and `short_after`.

The engine now walks the household month by month to the month a goal that waits is reached
(docs/data-model.md, "The path"). When it never is, the figure says why. Two of the reasons are new:
the savings run out on the way (`runs_out`), and what comes in afterwards doesn't cover what goes
out (`short_after`). `figure.flag` allows them.

The way back is `alembic downgrade 0010`. It refuses while a stored figure has one of the two flags:
delete the runs of the household whose goal waits first (they can be worked out again from its
facts).

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BEFORE = (
    "('never_pays_off', 'no_allocation', 'no_emergency_account', 'strategy_missing', 'past_due', "
    "'negative', 'no_income', 'no_essential_expenses', 'missing_input')"
)
AFTER = BEFORE[:-1] + ", 'runs_out', 'short_after')"


def _allow(flags: str) -> None:
    op.drop_constraint(op.f("ck_figure_flag"), "figure", type_="check")
    op.create_check_constraint(op.f("ck_figure_flag"), "figure", f"flag IN {flags}")


def upgrade() -> None:
    _allow(AFTER)


def downgrade() -> None:
    _allow(BEFORE)
