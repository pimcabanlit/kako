"""Every enumerated text column and its allowed values (docs/data-model.md).

The database holds each list as a check constraint, so a new value is a migration. A test checks
that every value here is named in the data model's notes for that column.
"""

from __future__ import annotations

from typing import Final

from kako.decisions.tags import DECISION_TAGS as TAGS

AGENTS: Final = ("orchestrator", "budget", "debt", "savings", "goals", "dreaming")
SPECIALISTS: Final = ("budget", "debt", "savings", "goals")
AREAS: Final = ("budget", "debt", "savings", "goals")

ENUMS: Final[dict[tuple[str, str], tuple[str, ...]]] = {
    ("person", "role"): ("adult", "child"),
    ("entity", "kind"): ("income", "expense", "debt", "account", "goal"),
    ("fact", "status"): ("active", "replaced", "retracted"),
    ("fact", "source_kind"): (
        "seed",
        "session",
        "statement",
        "household_entry",
        "dreaming",
        "months",
    ),
    ("life_event", "kind"): (
        "new_job",
        "job_loss",
        "raise",
        "baby",
        "move",
        "big_expense",
        "other",
    ),
    ("figure", "unit"): ("centavos", "months", "ratio", "date", "count"),
    ("figure", "flag"): (
        "never_pays_off",
        "no_allocation",
        "no_emergency_account",
        "strategy_missing",
        "past_due",
        "negative",
        "no_income",
        "no_essential_expenses",
        "missing_input",
        "runs_out",
        "short_after",
    ),
    ("plan", "status"): ("proposed", "accepted", "replaced"),
    ("recommendation", "area"): AREAS,
    ("recommendation", "specialist"): SPECIALISTS,
    ("recommendation_source", "source_kind"): (
        "figure",
        "fact",
        "decision",
        "memory",
        "knowledge",
        "conversation",
    ),
    ("reconciliation", "kind"): ("over_allocation", "opposite_moves", "target_missed"),
    ("agent_step", "agent"): AGENTS,
    ("agent_step", "outcome"): ("ok", "rejected", "error"),
    ("decision", "status"): ("active", "revised", "reversed"),
    ("turn_run", "architecture"): ("specialists", "single"),
    ("turn_run", "status"): ("running", "stopped", "failed", "kept"),
    ("turn_call", "kind"): ("model", "search"),
    ("turn_call", "agent"): AGENTS,
    ("dream_run", "status"): ("queued", "running", "done", "failed"),
    ("proposal", "kind"): (
        "new_fact",
        "replace_fact",
        "retract_fact",
        "life_event",
        "decision",
        "preference_pattern",
        "promote",
        "lesson",
    ),
    ("proposal", "status"): ("pending", "approved", "rejected", "expired"),
    ("proposal_evidence", "kind"): (
        "turn",
        "memory",
        "extracted_memory",
        "learning",
        "fact",
        "decision",
        "worked_out",
        "lesson",
    ),
    ("lesson", "origin"): ("own", "received"),
    ("lesson", "bill"): ("hospital", "school", "utility", "rent", "other"),
    ("lesson_event", "kind"): ("tested", "used", "held", "failed", "withdrawn"),
    ("context_gap", "band_before"): ("mid", "low"),
    ("context_gap", "verify_outcome"): ("improved", "no_change", "worse", "no_baseline"),
    ("context_gap", "status"): ("open", "asked", "answered", "verified", "dismissed"),
    ("meko_link", "kako_table"): (
        "fact",
        "decision",
        "plan",
        "life_event",
        "proposal",
        "context_gap",
        "session",
        "lesson",
        "lesson_event",
    ),
    ("meko_link", "meko_kind"): (
        "memory",
        "promoted_memory",
        "document",
        "artifact",
        "conversation",
    ),
    ("llm_call", "agent"): (*AGENTS, "system"),
    ("llm_call", "outcome"): ("ok", "error", "budget_exceeded"),
    ("meko_call", "target"): ("local", "cloud"),
    ("meko_call", "outcome"): ("ok", "error", "refused"),
    ("number_check", "subject"): ("reply", "recommendation", "summary", "reconciliation"),
    ("number_check", "result"): ("pass", "fail", "regenerated"),
}

# The fixed list of decision option tags (V-15) lives with the decisions.
DECISION_TAGS: Final = TAGS
