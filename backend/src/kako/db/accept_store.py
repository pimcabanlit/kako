"""Accepting one option of a proposed plan: the household's choice, kept with their reason.

An adult picks an option and says why. In one transaction, through the proposal store like every
other change (V-08), code proposes and approves in their name:

- a `replace_fact` or `new_fact` for each `plan.allocation` the option changes, so the plan the
  household lives by is the one it chose;
- the `decision`: the question asked in the session, every option of the plan with the chosen one,
  their own words as the reason, and the facts it rests on (`decisions.assumptions`). It marks the
  plan accepted and the one before it replaced, and revises each earlier choice whose amounts it
  changes; one whose amounts still stand stays in force.

No model is asked and no number is made up: the amounts are the option's own, as shown on its card
(quoted as evidence, V-09), and which side of a preference each option takes is read from them
(`decisions.sides`). An option is accepted only while the household's facts are still those the plan
was worked out from (a learned preference aside: the engine reads only the order of the debts);
after a change, Kako has to plan again.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, cast

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.agents.present import day, money
from kako.db.fact_store import load_entities, load_facts
from kako.db.models import (
    CalcRun,
    Decision,
    DecisionOption,
    Household,
    Person,
    Plan,
    Proposal,
    Recommendation,
    Scenario,
    ScenarioOverride,
    Session,
    SessionTurn,
)
from kako.db.models import Figure as FigureModel
from kako.db.models import RecommendationSource as SourceModel
from kako.db.proposal_store import Evidence, ProposalError, approve, propose
from kako.decisions.assumptions import assumptions
from kako.decisions.sides import Monthly, side_tags
from kako.facts.model import EntityRow, FactRow
from kako.facts.proposals import (
    MAX_LABEL,
    MAX_TEXT,
    DecisionWrite,
    OptionWrite,
    decision_payload,
    fact_payload,
    fact_target,
    idempotency_key,
)
from kako.facts.snapshot import Snapshot, take_snapshot

PLAN = cast(Table, Plan.__table__)
REC = cast(Table, Recommendation.__table__)
SOURCE = cast(Table, SourceModel.__table__)
FIGURE = cast(Table, FigureModel.__table__)
CALC_RUN = cast(Table, CalcRun.__table__)
SCENARIO = cast(Table, Scenario.__table__)
OVERRIDE = cast(Table, ScenarioOverride.__table__)
SESSION = cast(Table, Session.__table__)
SESSION_TURN = cast(Table, SessionTurn.__table__)
HOUSEHOLD = cast(Table, Household.__table__)
PERSON = cast(Table, Person.__table__)
PROPOSAL = cast(Table, Proposal.__table__)
DECISION = cast(Table, Decision.__table__)
OPTION = cast(Table, DecisionOption.__table__)

ALLOCATION: Final = "plan.allocation"
DEBT_ORDER: Final = "preference.debt_strategy"  # the one preference a figure reads
MAX_WORDS: Final = 500  # the household's reason


class AcceptError(Exception):
    """The option can't be accepted. The message says why, for the household to read."""


class NoSuchPlan(AcceptError):
    """The household has no such plan, or the plan no such option."""


@dataclass(frozen=True)
class AcceptedOption:
    """The choice behind an accepted (or since replaced) plan."""

    decision_id: uuid.UUID
    option: str
    words: str  # why, in the household's own words
    by: str | None  # who accepted it
    on: date  # the household's date it starts


@dataclass(frozen=True)
class Accepted:
    plan_id: uuid.UUID
    accepted: AcceptedOption
    already: bool  # it was accepted before: nothing changed


async def accepted_options(
    conn: AsyncConnection, household_id: uuid.UUID
) -> dict[uuid.UUID, AcceptedOption]:
    """The option the household accepted, for each plan it accepted one of."""
    rows = await conn.execute(
        select(
            PROPOSAL.c.payload["plan_id"].astext.label("plan_id"),
            DECISION.c.id,
            OPTION.c.label,
            DECISION.c.reasoning,
            PERSON.c.display_name,
            DECISION.c.valid_from,
        )
        .select_from(DECISION)
        .join(PROPOSAL, PROPOSAL.c.id == DECISION.c.proposal_id)
        .join(OPTION, OPTION.c.id == DECISION.c.chosen_option_id)
        .outerjoin(PERSON, PERSON.c.id == PROPOSAL.c.decided_by_person_id)
        .where(
            DECISION.c.household_id == household_id,
            PROPOSAL.c.payload["plan_id"].astext.is_not(None),
        )
    )
    return {
        uuid.UUID(plan_id): AcceptedOption(decision_id, label, words, by, on)
        for plan_id, decision_id, label, words, by, on in rows
    }


def _worked_out_from(snapshot: Snapshot) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """The facts a plan's figures rest on: every one true on its date but the preferences no figure
    reads, and with a goal that waits, those already known for the months ahead. Apart, because one
    that was ahead and has started since changes the month's figures, though it is no news."""
    waits = any(f.attribute == "goal.waits_for" for f in snapshot.facts)

    def read(facts: Iterable[FactRow]) -> set[uuid.UUID]:
        return {
            f.id
            for f in facts
            if not f.attribute.startswith("preference.") or f.attribute == DEBT_ORDER
        }

    return read(snapshot.facts), read(snapshot.ahead() if waits else ())


def _monthly(
    option: Mapping[uuid.UUID, int], today: Mapping[uuid.UUID, int], kinds: Mapping[uuid.UUID, str]
) -> Monthly:
    """What the option comes to each month, over the amounts it leaves as they are."""
    amounts = {**today, **option}
    debts = sum(v for e, v in amounts.items() if kinds.get(e) == "debt")
    return Monthly(debts, sum(amounts.values()) - debts)


async def _option_run(
    conn: AsyncConnection, plan_id: uuid.UUID, label: str, amounts: Mapping[uuid.UUID, int]
) -> uuid.UUID | None:
    """The stored run that shows the option: the what-if its cited figures come from, when that
    what-if's allocations are the option's. None when no cited figure names one."""
    cited = await conn.execute(
        select(SOURCE.c.source_id)
        .join(REC, REC.c.id == SOURCE.c.recommendation_id)
        .where(REC.c.plan_id == plan_id, REC.c.option == label, SOURCE.c.source_kind == "figure")
    )
    ids = {uuid.UUID(s) for s in cited.scalars()}
    if not ids:
        return None
    rows = await conn.execute(
        select(CALC_RUN.c.id, OVERRIDE.c.entity_id, OVERRIDE.c.attribute, OVERRIDE.c.value_money)
        .select_from(FIGURE)
        .join(CALC_RUN, CALC_RUN.c.id == FIGURE.c.calc_run_id)
        .join(OVERRIDE, OVERRIDE.c.scenario_id == CALC_RUN.c.scenario_id)
        .where(FIGURE.c.id.in_(ids))
        .distinct()
    )
    runs: dict[uuid.UUID, dict[tuple[uuid.UUID | None, str], int | None]] = {}
    for run_id, entity_id, attribute, value in rows:
        runs.setdefault(run_id, {})[(entity_id, attribute)] = value
    wanted = {(e, ALLOCATION): v for e, v in amounts.items()}
    return min((r for r, o in runs.items() if o == wanted), key=str, default=None)


async def _revised(
    conn: AsyncConnection, household_id: uuid.UUID, on: date, after: Mapping[uuid.UUID, int]
) -> tuple[uuid.UUID, ...]:
    """The choices still in force that this one undoes: an amount they put in place is another one
    `after` it. A choice whose amounts still stand (the buffer kept in August, when September only
    adds to it) stays in force."""
    active = set(
        (
            await conn.execute(
                select(DECISION.c.id).where(
                    DECISION.c.household_id == household_id, DECISION.c.status == "active"
                )
            )
        ).scalars()
    )
    undone = []
    for plan_id, choice in (await accepted_options(conn, household_id)).items():
        if choice.decision_id not in active:
            continue
        if choice.on >= on:
            raise AcceptError(
                f"you already accepted a plan that starts on {day(choice.on)}; another can "
                "be accepted from the day after"
            )
        options, _ = await _options(conn, plan_id)
        chosen = options[choice.option]
        put = {e: v for e, v in chosen.items() if v} or chosen
        if any(after.get(e, 0) != v for e, v in put.items()):
            undone.append(choice.decision_id)
    return tuple(undone)


def asked(message: str) -> str:
    """The question a message asks, in its own words: its longest sentence that ends in a question
    mark, or the whole message when it has none."""
    questions = [s for s in re.split(r"(?<=[.!?])\s+", message.strip()) if s.endswith("?")]
    return max(questions, key=len, default=message.strip())


async def option_with(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    plan_id: uuid.UUID,
    amounts: Mapping[uuid.UUID, int],
    now: datetime,
) -> str | None:
    """The plan's option that leaves the household with exactly these amounts a month (₱0 for
    anything not named), as the demo's story says what was chosen; None when no option does."""
    today = (
        await conn.execute(select(HOUSEHOLD.c.as_of_date).where(HOUSEHOLD.c.id == household_id))
    ).scalar_one()
    snapshot = take_snapshot(household_id, await load_facts(conn, household_id), today, now)
    current = {
        f.entity_id: _centavos(f)
        for f in snapshot.facts
        if f.attribute == ALLOCATION and f.entity_id
    }
    wanted = {e: v for e, v in amounts.items() if v}
    options, _ = await _options(conn, plan_id)
    for label, option in options.items():
        if {e: v for e, v in {**current, **option}.items() if v} == wanted:
            return label
    return None


def _shown(amounts: Mapping[uuid.UUID, int], names: Mapping[uuid.UUID, EntityRow]) -> str:
    return "; ".join(f"{names[e].name} {money(v)} a month" for e, v in amounts.items())


@contextmanager
def _refused() -> Iterator[None]:
    """What the proposal store refuses (an outsider, a child, an amount without its quote), said as
    a refusal to accept."""
    try:
        yield
    except ProposalError as exc:
        raise AcceptError(str(exc)) from exc


async def accept_option(
    conn: AsyncConnection,
    *,
    household_id: uuid.UUID,
    plan_id: uuid.UUID,
    option: str,
    person_id: uuid.UUID,
    words: str,
    now: datetime,
) -> Accepted:
    """Keep the option of the plan as the household's decision, in the caller's transaction. The
    same option accepted again changes nothing and says so."""
    words = " ".join(words.split())
    if not words or len(words) > MAX_WORDS:
        raise AcceptError(f"say why in 1 to {MAX_WORDS} characters")
    today = (
        await conn.execute(
            select(HOUSEHOLD.c.as_of_date).where(HOUSEHOLD.c.id == household_id).with_for_update()
        )
    ).scalar_one_or_none()
    plan = (
        await conn.execute(
            select(
                PLAN.c.status,
                PLAN.c.version,
                PLAN.c.session_id,
                CALC_RUN.c.as_of_date,
                CALC_RUN.c.known_at,
                SESSION.c.title,
                SESSION.c.meko_conversation_id,
            )
            .join(CALC_RUN, CALC_RUN.c.id == PLAN.c.calc_run_id)
            .join(SESSION, SESSION.c.id == PLAN.c.session_id)
            .where(PLAN.c.id == plan_id, PLAN.c.household_id == household_id)
        )
    ).one_or_none()
    if plan is None or today is None:
        raise NoSuchPlan("no such plan")
    options, seed = await _options(conn, plan_id)
    if option not in options:
        raise NoSuchPlan(f"plan v{plan.version} has no option {option!r}")
    if plan.status != "proposed":
        before = (await accepted_options(conn, household_id)).get(plan_id)
        if before is not None and before.option == option:
            return Accepted(plan_id, before, already=True)
        chosen = f" with {before.option!r}" if before is not None else ""
        raise AcceptError(f"plan v{plan.version} was already accepted{chosen}")

    on = max(today, plan.as_of_date)  # a replan is dated by the change it plans for
    facts = await load_facts(conn, household_id)
    snapshot = take_snapshot(household_id, facts, on, now)
    then = take_snapshot(household_id, facts, plan.as_of_date, plan.known_at)
    if _worked_out_from(snapshot) != _worked_out_from(then):
        raise AcceptError(
            f"the household's facts have changed since plan v{plan.version} was worked out, so its "
            "figures are out of date: ask Kako to plan again"
        )
    entities = {e.id: e for e in await load_entities(conn, household_id)}
    kinds = {e.id: e.kind for e in entities.values()}
    current = {f.entity_id: f for f in snapshot.facts if f.attribute == ALLOCATION and f.entity_id}
    amounts = options[option]
    already = {e: _centavos(f) for e, f in current.items()}
    revises = await _revised(conn, household_id, on, {**already, **amounts})
    turn = f"{plan.meko_conversation_id}:{seed}"
    said = Evidence("turn", turn, words, person_id)
    shown = Evidence("turn", turn, f"{option}: {_shown(amounts, entities)}")

    made = [
        await _propose_amount(
            conn, household_id, plan_id, option, entities[entity_id], current.get(entity_id),
            centavos, on, (shown, said), now,
        )
        for entity_id, centavos in amounts.items()
        if centavos != _centavos(current.get(entity_id))
    ]  # fmt: skip
    question = (
        await conn.execute(
            select(SESSION_TURN.c.message).where(
                SESSION_TURN.c.session_id == plan.session_id, SESSION_TURN.c.meko_turn_seed == seed
            )
        )
    ).scalar_one_or_none()
    tags = side_tags({label: _monthly(a, already, kinds) for label, a in options.items()})
    write = DecisionWrite(
        id=uuid.uuid4(),
        session_id=plan.session_id,
        question=asked(question or plan.title)[:MAX_TEXT],
        reasoning=words,
        valid_from=on,
        chosen=option,
        options=tuple(
            [
                OptionWrite(
                    uuid.uuid4(),
                    label,
                    await _option_run(conn, plan_id, label, a),
                    None if label == option else words,
                    tags[label],
                )
                for label, a in options.items()
            ]
        ),
        assumptions=assumptions(snapshot),
        plan_id=plan_id,
        revises=revises,
    )
    with _refused():
        decision = await propose(
            conn,
            household_id=household_id,
            kind="decision",
            payload=decision_payload(write),
            explanation=f"{plan.title[:MAX_LABEL]}: accepted {option}",
            idempotency_key=idempotency_key(f"accept:{plan_id}", "decision", option),
            evidence=[said],
            today=on,
            created_at=now,
        )
    with _refused():
        await approve(conn, [*made, decision.proposal_id], person_id=person_id, decided_at=now)
    choice = (await accepted_options(conn, household_id))[plan_id]
    return Accepted(plan_id, choice, already=False)


def _centavos(fact: FactRow | None) -> int:
    """An amount the plan has now; none is ₱0 a month, as the engine reads it."""
    return 0 if fact is None else int(cast(int, fact.value_money))


async def _options(
    conn: AsyncConnection, plan_id: uuid.UUID
) -> tuple[dict[str, dict[uuid.UUID, int]], str]:
    """Each option's amounts by entity, and the turn that offered them."""
    rows = await conn.execute(
        select(REC.c.option, REC.c.entity_id, REC.c.allocation, REC.c.meko_turn_seed)
        .where(REC.c.plan_id == plan_id)
        .order_by(REC.c.option, REC.c.entity_id)
    )
    options: dict[str, dict[uuid.UUID, int]] = {}
    seed = ""
    for label, entity_id, allocation, turn_seed in rows:
        seed = turn_seed
        found = options.setdefault(label, {})
        if entity_id is not None and allocation is not None:
            found[entity_id] = int(allocation)
    return options, seed


async def _propose_amount(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    plan_id: uuid.UUID,
    option: str,
    entity: EntityRow,
    old: FactRow | None,
    centavos: int,
    on: date,
    evidence: tuple[Evidence, ...],
    now: datetime,
) -> uuid.UUID:
    if old is not None and old.valid_from >= on:
        raise AcceptError(
            f"the plan's amount for {entity.name} already changed on {day(old.valid_from)}; "
            "another can start the day after"
        )
    payload: dict[str, Any] = fact_payload(
        entity_id=entity.id,
        attribute_key=ALLOCATION,
        value=centavos,
        valid_from=on,
        replaces=old.id if old is not None else None,
    )
    kind = "new_fact" if old is None else "replace_fact"
    with _refused():
        proposed = await propose(
            conn,
            household_id=household_id,
            kind=kind,
            payload=payload,
            explanation=f"Accepted {option}: {entity.name} {money(centavos)} a month",
            idempotency_key=idempotency_key(
                f"accept:{plan_id}", kind, fact_target(entity.id, ALLOCATION, on)
            ),
            evidence=evidence,
            today=on,
            created_at=now,
        )
    return proposed.proposal_id
