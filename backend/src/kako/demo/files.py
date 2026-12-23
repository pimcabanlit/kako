"""A made-up household's files (`data/demo-household/`, `data/homecoming/family/`), read and
checked, with no database.

- `household.csv`, `people.csv`, `entities.csv`: who the household is and what it has.
- `facts.csv`: the seed, the household before its first session. Seed facts have no proposal.
- `changes.csv`: what happened after, in order. Each row is one proposal an adult approved (a new
  or replaced fact, a preference pattern, or a life event); loading replays them through the fact
  store.
- `decisions.toml`: what the household decided in its sessions before the demo begins, each with
  its options, written after the change it follows (the plan's allocations), through the same
  proposal store and approval as any decision.
- `months.csv` and `months/*.csv`: the months that are over, if the household keeps them. One file a
  month with every amount that came in or went out, and one row in `months.csv` that says when the
  month was added and by whom. Code adds the amounts up, line by line: that sum is what the month
  came to (`income.actual`, `expense.actual`).
- `statements/*.csv` and `kb/*.md`: documents for the knowledge base, cited by `source_ref`.

Money is written in pesos with two decimals and read as exact centavos; a rate is a decimal
fraction. Every error names the file and line.
"""

from __future__ import annotations

import csv
import tomllib
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any, Final, Literal

from kako.decisions.tags import DECISION_TAGS
from kako.engine.dates import add_months
from kako.facts.model import FactValue, SourceKind
from kako.facts.values import parse_money, parse_value

DATA_DIR: Final = Path(__file__).resolve().parents[4] / "data"
DEMO_DIR: Final = DATA_DIR / "demo-household"
FAMILY_DIR: Final = DATA_DIR / "homecoming" / "family"  # the family with a mother abroad

ChangeKind = Literal["new_fact", "replace_fact", "preference_pattern", "life_event"]
CHANGE_KINDS: Final = frozenset({"new_fact", "replace_fact", "preference_pattern", "life_event"})


class DemoDataError(ValueError):
    """A demo file that doesn't fit the data model."""


@dataclass(frozen=True)
class HouseholdRow:
    name: str
    currency: str
    timezone: str
    as_of_date: date


@dataclass(frozen=True)
class PersonRow:
    key: str
    display_name: str
    role: str
    birth_year: int | None


@dataclass(frozen=True)
class EntityFile:
    key: str
    kind: str
    name: str
    owner: str | None
    opened_on: date | None
    closed_on: date | None


@dataclass(frozen=True)
class SeedFact:
    entity: str | None  # an entity key; None for the household
    attribute: str
    value: FactValue
    valid_from: date
    source_ref: str


@dataclass(frozen=True)
class Change:
    seq: int
    recorded_at: datetime
    kind: ChangeKind
    entity: str | None
    attribute: str  # for a life event, its kind
    value: FactValue  # for a life event, its description
    valid_from: date  # for a life event, when it occurs
    source_kind: SourceKind
    source_ref: str
    life_event: str | None  # the life event (by key) a fact belongs to, or a life event's own key
    decided_by: str  # a person key
    explanation: str


@dataclass(frozen=True)
class MonthFile:
    """One month that is over, added up line by line."""

    first: date  # its first day
    recorded_at: datetime
    decided_by: str  # a person key
    source_ref: str  # its file, such as months/2026-06.csv
    actuals: tuple[tuple[str, int], ...]  # an income's or expense's key, and its centavos

    @property
    def end(self) -> date:
        return add_months(self.first, 1)


@dataclass(frozen=True)
class DecisionOptionFile:
    label: str
    rejected_reason: str | None  # None for the chosen option
    tags: tuple[str, ...]


@dataclass(frozen=True)
class DemoDecision:
    """A decision the household made in a session of the story (`decisions.toml`)."""

    # Written after this change (its seq), in the same moment; None: in its own moment, in time
    # order with the changes.
    after: int | None
    recorded_at: datetime
    session: str  # the session's title
    session_date: date
    decided_by: str  # a person key
    question: str
    reasoning: str  # in the household's words
    quote: str  # what they said, the decision's evidence
    chosen: str  # the chosen option's label
    valid_from: date
    options: tuple[DecisionOptionFile, ...]


@dataclass(frozen=True)
class DemoHousehold:
    household: HouseholdRow
    people: tuple[PersonRow, ...]
    entities: tuple[EntityFile, ...]
    facts: tuple[SeedFact, ...]
    changes: tuple[Change, ...]
    documents: tuple[Path, ...]  # statements and knowledge-base documents, sorted
    decisions: tuple[DemoDecision, ...] = ()
    months: tuple[MonthFile, ...] = ()


def seed_time(demo: DemoHousehold) -> datetime:
    """When the seed is recorded: the start of the household's first day, in UTC."""
    return datetime.combine(demo.household.as_of_date, time(), tzinfo=UTC)


def _rows(path: Path, columns: list[str]) -> list[tuple[int, dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != columns:
            raise DemoDataError(f"{path.name}: the columns must be {', '.join(columns)}")
        return [(number, row) for number, row in enumerate(reader, start=2)]


def _optional(text: str) -> str | None:
    return text.strip() or None


def _date(text: str) -> date | None:
    return date.fromisoformat(text) if text.strip() else None


def read_demo(folder: Path = DEMO_DIR) -> DemoHousehold:
    """Read and check every demo file. Raises DemoDataError naming the file and line."""
    where = ""
    try:
        where = "household.csv"
        ((_, h),) = _rows(folder / where, ["name", "currency", "timezone", "as_of_date"])
        household = HouseholdRow(
            h["name"], h["currency"], h["timezone"], date.fromisoformat(h["as_of_date"])
        )
        people: list[PersonRow] = []
        for number, row in _rows(
            folder / "people.csv", ["key", "display_name", "role", "birth_year"]
        ):
            where = f"people.csv:{number}"
            year = row["birth_year"].strip()
            people.append(
                PersonRow(row["key"], row["display_name"], row["role"], int(year) if year else None)
            )
        entities: list[EntityFile] = []
        columns = ["key", "kind", "name", "owner", "opened_on", "closed_on"]
        for number, row in _rows(folder / "entities.csv", columns):
            where = f"entities.csv:{number}"
            entities.append(
                EntityFile(
                    row["key"],
                    row["kind"],
                    row["name"],
                    _optional(row["owner"]),
                    _date(row["opened_on"]),
                    _date(row["closed_on"]),
                )
            )
        facts: list[SeedFact] = []
        columns = ["entity", "attribute", "value", "valid_from", "source_ref"]
        for number, row in _rows(folder / "facts.csv", columns):
            where = f"facts.csv:{number}"
            facts.append(
                SeedFact(
                    _optional(row["entity"]),
                    row["attribute"],
                    parse_value(row["attribute"], row["value"]),
                    date.fromisoformat(row["valid_from"]),
                    row["source_ref"],
                )
            )
        changes: list[Change] = []
        columns = [
            "seq", "recorded_at", "kind", "entity", "attribute", "value", "valid_from",
            "source_kind", "source_ref", "life_event", "decided_by", "explanation",
        ]  # fmt: skip
        for number, row in _rows(folder / "changes.csv", columns):
            where = f"changes.csv:{number}"
            changes.append(_change(row))
        where = "decisions.toml"
        decisions = _decisions(folder / where) if (folder / where).exists() else ()
        months: list[MonthFile] = []
        listed = folder / "months.csv"
        for number, row in (
            _rows(listed, ["month", "recorded_at", "decided_by"]) if listed.exists() else []
        ):
            where = f"months.csv:{number}"
            months.append(_month(folder, row, entities))
    except (ValueError, KeyError, TypeError) as exc:
        raise DemoDataError(f"{where}: {exc}") from exc
    demo = DemoHousehold(
        household,
        tuple(people),
        tuple(entities),
        tuple(facts),
        tuple(changes),
        tuple(sorted([*folder.glob("statements/*.csv"), *folder.glob("kb/*.md")])),
        decisions,
        tuple(months),
    )
    _check_references(demo)
    return demo


def _moment(text: str) -> datetime:
    at = datetime.fromisoformat(text)
    if at.tzinfo is None:
        raise ValueError("recorded_at needs its time zone, such as +08:00")
    return at


def _month(folder: Path, row: dict[str, str], entities: list[EntityFile]) -> MonthFile:
    """One row of `months.csv`, and its file added up."""
    first = date.fromisoformat(f"{row['month']}-01")
    source_ref = f"months/{row['month']}.csv"
    lines = {e.key for e in entities if e.kind in ("income", "expense")}
    if not (folder / source_ref).exists():
        raise ValueError(f"there is no {source_ref}")
    totals: dict[str, int] = {}
    for number, line in _rows(folder / source_ref, ["date", "entity", "description", "amount"]):
        where = f"{source_ref}:{number}"
        if date.fromisoformat(line["date"]).replace(day=1) != first:
            raise ValueError(f"{where}: {line['date']} isn't in {row['month']}")
        if line["entity"] not in lines:
            raise ValueError(f"{where}: {line['entity']!r} isn't an income or an expense")
        amount = parse_money(line["amount"])
        if amount < 0:
            raise ValueError(
                f"{where}: an amount is never negative; its line says which way it went"
            )
        totals[line["entity"]] = totals.get(line["entity"], 0) + amount
    month = MonthFile(
        first,
        _moment(row["recorded_at"]),
        row["decided_by"],
        source_ref,
        tuple((e.key, totals[e.key]) for e in entities if e.key in totals),
    )
    if month.recorded_at.date() < month.end:
        raise ValueError(f"{row['month']} isn't over on {month.recorded_at.date()}")
    return month


def _change(row: dict[str, str]) -> Change:
    kind = row["kind"]
    if kind not in CHANGE_KINDS:
        raise ValueError(f"{kind!r} isn't a change kind: {', '.join(sorted(CHANGE_KINDS))}")
    recorded_at = _moment(row["recorded_at"])
    value: FactValue = (
        row["value"] if kind == "life_event" else parse_value(row["attribute"], row["value"])
    )
    source_kind = row["source_kind"]
    if source_kind not in ("session", "statement", "household_entry", "dreaming"):
        raise ValueError(f"{source_kind!r} isn't a source for a change (the seed has no changes)")
    return Change(
        seq=int(row["seq"]),
        recorded_at=recorded_at,
        kind=kind,  # type: ignore[arg-type]
        entity=_optional(row["entity"]),
        attribute=row["attribute"],
        value=value,
        valid_from=date.fromisoformat(row["valid_from"]),
        source_kind=source_kind,  # type: ignore[arg-type]
        source_ref=row["source_ref"],
        life_event=_optional(row["life_event"]),
        decided_by=row["decided_by"],
        explanation=row["explanation"],
    )


DECISION_FIELDS: Final = {
    "recorded_at", "session", "session_date", "decided_by", "question", "reasoning",
    "quote", "chosen", "valid_from", "option",
}  # fmt: skip


def _text(raw: dict[str, Any], name: str) -> str:
    value = raw.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be non-empty text")
    return value.strip()


def _decisions(path: Path) -> tuple[DemoDecision, ...]:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(str(exc)) from None
    if set(raw) - {"decision"}:
        raise ValueError(f"unknown fields {sorted(set(raw) - {'decision'})}")
    found = []
    for n, item in enumerate(raw.get("decision", []), start=1):
        try:
            found.append(_decision(item))
        except ValueError as exc:
            raise ValueError(f"decision {n}: {exc}") from None
    return tuple(found)


def _decision(raw: Any) -> DemoDecision:
    if not isinstance(raw, dict) or not DECISION_FIELDS <= set(raw) <= DECISION_FIELDS | {"after"}:
        raise ValueError(
            f"a [[decision]] has exactly {', '.join(sorted(DECISION_FIELDS))}, and may have after"
        )
    recorded_at, session_date, valid_from = (
        raw["recorded_at"],
        raw["session_date"],
        raw["valid_from"],
    )
    if not isinstance(recorded_at, datetime) or recorded_at.tzinfo is None:
        raise ValueError("recorded_at must be a time with its zone")
    for name, value in (("session_date", session_date), ("valid_from", valid_from)):
        if not isinstance(value, date) or isinstance(value, datetime):
            raise ValueError(f"{name} must be a date")
    after = raw.get("after")
    if after is not None and (not isinstance(after, int) or isinstance(after, bool)):
        raise ValueError("after must be a change's seq")
    options = []
    for option in raw["option"] if isinstance(raw["option"], list) else [None]:
        if not isinstance(option, dict) or not {"label"} <= set(option) <= {
            "label", "rejected_reason", "tags",
        }:  # fmt: skip
            raise ValueError(
                "each [[decision.option]] has a label, tags and, unless chosen, a reason"
            )
        tags = option.get("tags", [])
        if not isinstance(tags, list) or not set(tags) <= set(DECISION_TAGS):
            raise ValueError(f"tags come from the fixed list: {', '.join(DECISION_TAGS)}")
        reason = option.get("rejected_reason")
        options.append(
            DecisionOptionFile(
                _text(option, "label"),
                _text(option, "rejected_reason") if reason is not None else None,
                tuple(tags),
            )
        )
    chosen = _text(raw, "chosen")
    for option in options:
        if (option.label == chosen) != (option.rejected_reason is None):
            raise ValueError("the chosen option has no reason for rejection; every other one has")
    if chosen not in {o.label for o in options}:
        raise ValueError(f"the chosen option {chosen!r} isn't one of the options")
    return DemoDecision(
        after=after,
        recorded_at=recorded_at,
        session=_text(raw, "session"),
        session_date=session_date,
        decided_by=_text(raw, "decided_by"),
        question=_text(raw, "question"),
        reasoning=_text(raw, "reasoning"),
        quote=_text(raw, "quote"),
        chosen=chosen,
        valid_from=valid_from,
        options=tuple(options),
    )


def _check_references(demo: DemoHousehold) -> None:
    people = {p.key for p in demo.people}
    adults = {p.key for p in demo.people if p.role == "adult"}  # who may approve
    entities = {e.key for e in demo.entities}
    for entity in demo.entities:
        if entity.owner is not None and entity.owner not in people:
            raise DemoDataError(f"entities.csv: {entity.key} is owned by unknown {entity.owner}")
    for fact in demo.facts:
        if fact.entity is not None and fact.entity not in entities:
            raise DemoDataError(f"facts.csv: unknown entity {fact.entity}")
    events: set[str] = set()
    last: tuple[datetime, int] | None = None
    for change in demo.changes:
        if last is not None and (change.recorded_at, change.seq) <= last:
            raise DemoDataError(f"changes.csv: change {change.seq} is out of order")
        last = (change.recorded_at, change.seq)
        if change.entity is not None and change.entity not in entities:
            raise DemoDataError(f"changes.csv: change {change.seq} has unknown entity")
        if change.decided_by not in adults:
            raise DemoDataError(f"changes.csv: change {change.seq} isn't decided by an adult")
        if change.kind == "life_event":
            if change.life_event is None:
                raise DemoDataError(f"changes.csv: life event {change.seq} needs a key")
            events.add(change.life_event)
        elif change.life_event is not None and change.life_event not in events:
            raise DemoDataError(f"changes.csv: change {change.seq} names a later life event")
    before: MonthFile | None = None
    for month in demo.months:
        if month.decided_by not in adults:
            raise DemoDataError(f"months.csv: {month.first:%Y-%m} isn't added by an adult")
        if before is not None and (
            month.first <= before.first or month.recorded_at < before.recorded_at
        ):
            raise DemoDataError(f"months.csv: {month.first:%Y-%m} is out of order")
        before = month
    seqs = {c.seq: c for c in demo.changes}
    for n, decision in enumerate(demo.decisions, start=1):
        if decision.after is None:
            if any(c.recorded_at == decision.recorded_at for c in demo.changes):
                raise DemoDataError(
                    f"decisions.toml: decision {n} is recorded with a change: name it in after"
                )
        else:
            after = seqs.get(decision.after)
            if after is None:
                raise DemoDataError(
                    f"decisions.toml: decision {n} follows unknown change {decision.after}"
                )
            if after.recorded_at != decision.recorded_at:
                raise DemoDataError(
                    f"decisions.toml: decision {n} is recorded with the change it follows"
                )
        if decision.decided_by not in adults:
            raise DemoDataError(f"decisions.toml: decision {n} isn't decided by an adult")


__all__ = [
    "DEMO_DIR",
    "FAMILY_DIR",
    "Change",
    "DecisionOptionFile",
    "DemoDataError",
    "DemoDecision",
    "DemoHousehold",
    "EntityFile",
    "HouseholdRow",
    "MonthFile",
    "PersonRow",
    "SeedFact",
    "parse_money",
    "parse_value",
    "read_demo",
    "seed_time",
]
