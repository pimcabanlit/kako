"""Lessons: `lesson`, `lesson_event`, and the kinds that name them (docs/data-model.md, "Lessons").

A lesson is written only with its own approved `lesson` proposal, and never changes. What happens to
it afterwards (tested, used, held, failed, withdrawn) is a new `lesson_event` each time, so how a
lesson came to be trusted, or withdrawn, can always be read back. An event belongs to the lesson's
household: the plan, the decision and the person it names must be that household's too. A lesson
withdrawn takes no more events, and only the household that learned it withdraws it for others.

The way back is `alembic downgrade 0012`. It refuses while a stored proposal, piece of evidence or
Meko link is about a lesson; otherwise it drops the two tables.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RATE = sa.Numeric(9, 6)
TABLES = ("lesson", "lesson_event")
PROPOSALS = (
    "('new_fact', 'replace_fact', 'retract_fact', 'life_event', 'decision', "
    "'preference_pattern', 'promote')"
)
EVIDENCE = "('turn', 'memory', 'extracted_memory', 'learning', 'fact', 'decision', 'worked_out')"
LINKED = "('fact', 'decision', 'plan', 'life_event', 'proposal', 'context_gap', 'session')"

_EVENT_ROWS = r"""
CREATE FUNCTION kako_lesson_event_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    home uuid;
    whose text;
BEGIN
    SELECT household_id, origin INTO home, whose FROM lesson WHERE id = NEW.lesson_id;
    IF (NEW.plan_id IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM plan WHERE id = NEW.plan_id AND household_id = home))
       OR (NEW.decision_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM decision WHERE id = NEW.decision_id AND household_id = home))
       OR (NEW.person_id IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM person WHERE id = NEW.person_id AND household_id = home))
    THEN
        RAISE EXCEPTION 'kako_lesson_event: event % names a row of another household', NEW.id
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.kind = 'withdrawn' AND NEW.tell_others AND whose <> 'own' THEN
        RAISE EXCEPTION 'kako_lesson_event: lesson % is somebody else''s to withdraw for others',
            NEW.lesson_id USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM lesson_event WHERE lesson_id = NEW.lesson_id AND kind = 'withdrawn')
    THEN
        RAISE EXCEPTION 'kako_lesson_event: lesson % was withdrawn, which ends it', NEW.lesson_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""


def _allow(table: str, column: str, values: str, name: str) -> None:
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, f"{column} IN {values}")


def upgrade() -> None:
    op.create_table(
        "lesson",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("ref", sa.Uuid(), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("place", sa.Text(), nullable=False),
        sa.Column("bill", sa.Text(), nullable=False),
        sa.Column("ask_for", sa.Text(), nullable=False),
        sa.Column("down", RATE, nullable=False),
        sa.Column("months", sa.Integer(), nullable=False),
        sa.Column("monthly", RATE, nullable=False),
        sa.Column("kept", RATE, nullable=False),
        sa.Column("learned_on", sa.Date(), nullable=False),
        sa.Column("shared_by", sa.Text(), nullable=True),
        sa.Column("proposal_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("origin IN ('own', 'received')", name=op.f("ck_lesson_origin")),
        sa.CheckConstraint(
            "bill IN ('hospital', 'school', 'utility', 'rent', 'other')",
            name=op.f("ck_lesson_bill"),
        ),
        sa.CheckConstraint(
            "down >= 0 AND down < 1 AND months BETWEEN 1 AND 60 "
            "AND monthly BETWEEN 0 AND 1 AND kept >= 0 AND kept < 1",
            name=op.f("ck_lesson_terms"),
        ),
        sa.CheckConstraint(
            "(origin = 'received') = (shared_by IS NOT NULL)", name=op.f("ck_lesson_received")
        ),
        sa.ForeignKeyConstraint(
            ["household_id"], ["household.id"], name=op.f("fk_lesson_household_id_household")
        ),
        sa.ForeignKeyConstraint(
            ["proposal_id"], ["proposal.id"], name=op.f("fk_lesson_proposal_id_proposal")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lesson")),
        sa.UniqueConstraint("household_id", "ref", name=op.f("uq_lesson_household_id_ref")),
        sa.UniqueConstraint("proposal_id", name=op.f("uq_lesson_proposal_id")),
    )
    op.create_table(
        "lesson_event",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("lesson_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("on_date", sa.Date(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.Column("words", sa.Text(), nullable=True),
        sa.Column("tell_others", sa.Boolean(), nullable=False),
        sa.Column("plan_id", sa.Uuid(), nullable=True),
        sa.Column("decision_id", sa.Uuid(), nullable=True),
        sa.Column("cost_less", sa.BigInteger(), nullable=True),
        sa.Column("months_sooner", sa.Integer(), nullable=True),
        sa.Column("passed", sa.Boolean(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('tested', 'used', 'held', 'failed', 'withdrawn')",
            name=op.f("ck_lesson_event_kind"),
        ),
        sa.CheckConstraint(
            "(kind = 'used') = (num_nonnulls(plan_id, decision_id) = 1) "
            "AND num_nonnulls(plan_id, decision_id) <= 1",
            name=op.f("ck_lesson_event_used"),
        ),
        sa.CheckConstraint(
            "(kind = 'tested') = (cost_less IS NOT NULL) "
            "AND (kind = 'tested') = (passed IS NOT NULL) "
            "AND (kind = 'tested' OR months_sooner IS NULL)",
            name=op.f("ck_lesson_event_tested"),
        ),
        sa.CheckConstraint(
            "kind IN ('held', 'failed', 'withdrawn') OR NOT tell_others",
            name=op.f("ck_lesson_event_tell_others"),
        ),
        sa.ForeignKeyConstraint(
            ["lesson_id"], ["lesson.id"], name=op.f("fk_lesson_event_lesson_id_lesson")
        ),
        sa.ForeignKeyConstraint(
            ["person_id"], ["person.id"], name=op.f("fk_lesson_event_person_id_person")
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"], ["plan.id"], name=op.f("fk_lesson_event_plan_id_plan")
        ),
        sa.ForeignKeyConstraint(
            ["decision_id"], ["decision.id"], name=op.f("fk_lesson_event_decision_id_decision")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lesson_event")),
    )
    _allow("proposal", "kind", PROPOSALS[:-1] + ", 'lesson')", "ck_proposal_kind")
    _allow("proposal_evidence", "kind", EVIDENCE[:-1] + ", 'lesson')", "ck_proposal_evidence_kind")
    _allow(
        "meko_link", "kako_table", LINKED[:-1] + ", 'lesson', 'lesson_event')",
        "ck_meko_link_kako_table",
    )  # fmt: skip
    op.execute(
        "CREATE TRIGGER lesson_guard_insert BEFORE INSERT ON lesson "
        "FOR EACH ROW EXECUTE FUNCTION kako_approved_row_insert('lesson')"
    )
    op.execute(_EVENT_ROWS)
    op.execute(
        "CREATE TRIGGER lesson_event_guard_insert BEFORE INSERT ON lesson_event "
        "FOR EACH ROW EXECUTE FUNCTION kako_lesson_event_insert()"
    )
    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_no_update BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION kako_refuse_update()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION kako_refuse_delete()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION kako_refuse_delete()"
        )


def downgrade() -> None:
    _allow("meko_link", "kako_table", LINKED, "ck_meko_link_kako_table")
    _allow("proposal_evidence", "kind", EVIDENCE, "ck_proposal_evidence_kind")
    _allow("proposal", "kind", PROPOSALS, "ck_proposal_kind")
    op.drop_table("lesson_event")
    op.drop_table("lesson")
    op.execute("DROP FUNCTION kako_lesson_event_insert()")
