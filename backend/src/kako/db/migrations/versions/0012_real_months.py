"""A number worked out from real months: `fact.source_kind` `months`, `proposal_evidence.kind`
`worked_out`.

Kako sets each month's real amounts beside what it held for them (docs/data-model.md, "Real months
against the plan"). When the average of the months is the better guide, it proposes it. The proposal
names each month and what code worked out from them (`worked_out`), and the fact a person approves
says it came from the months (`months`).

What a proposal rests on now decides how it is checked when it is approved, so its evidence is never
changed, deleted or truncated, as a proposal itself isn't (migration 0005).

The way back is `alembic downgrade 0011`. It refuses while a stored fact or piece of evidence has
one of the two values.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SOURCES = "('seed', 'session', 'statement', 'household_entry', 'dreaming')"
EVIDENCE = "('turn', 'memory', 'extracted_memory', 'learning', 'fact', 'decision')"


def _allow(sources: str, evidence: str) -> None:
    op.drop_constraint(op.f("ck_fact_source_kind"), "fact", type_="check")
    op.create_check_constraint(op.f("ck_fact_source_kind"), "fact", f"source_kind IN {sources}")
    op.drop_constraint(op.f("ck_proposal_evidence_kind"), "proposal_evidence", type_="check")
    op.create_check_constraint(
        op.f("ck_proposal_evidence_kind"), "proposal_evidence", f"kind IN {evidence}"
    )


def upgrade() -> None:
    _allow(SOURCES[:-1] + ", 'months')", EVIDENCE[:-1] + ", 'worked_out')")
    op.execute(
        "CREATE TRIGGER proposal_evidence_no_update BEFORE UPDATE ON proposal_evidence "
        "FOR EACH ROW EXECUTE FUNCTION kako_refuse_update()"
    )
    op.execute(
        "CREATE TRIGGER proposal_evidence_no_delete BEFORE DELETE ON proposal_evidence "
        "FOR EACH ROW EXECUTE FUNCTION kako_refuse_delete()"
    )
    op.execute(
        "CREATE TRIGGER proposal_evidence_no_truncate BEFORE TRUNCATE ON proposal_evidence "
        "FOR EACH STATEMENT EXECUTE FUNCTION kako_refuse_delete()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER proposal_evidence_no_truncate ON proposal_evidence")
    op.execute("DROP TRIGGER proposal_evidence_no_delete ON proposal_evidence")
    op.execute("DROP TRIGGER proposal_evidence_no_update ON proposal_evidence")
    _allow(SOURCES, EVIDENCE)
