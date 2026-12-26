"""Accepting one option of a proposed plan: the household's choice, kept with their reason.

An adult picks an option and says why. In one transaction, through the proposal store like every
other change (V-08), code proposes and approves in their name:

- a `replace_fact` or `new_fact` for each `plan.allocation` the option changes, so the plan the
  household lives by is the one it chose;
- when they also ticked that what a month leaves over goes on (T-6), a `plan.leftover` fact that
  says so;
- the `decision`: the question asked in the session, every option of the plan with the chosen one,
  their own words as the reason, and the facts it rests on (`decisions.assumptions`). It marks the
  plan accepted and the one before it replaced, and revises each earlier choice whose amounts it
  changes; one whose amounts still stand stays in force.

The household may also change an option first (`changed`: the amounts they typed;
docs/data-model.md, "Changing an option"). Its own version is then the choice, beside every option
as Kako proposed it: its amounts are kept as a scenario with the engine's run, and it names the
option it changed. A version that asks for more than a month has is refused.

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
from datetime import UTC, date, datetime
from typing import Any, Final, cast

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.agents.present import day, money
from kako.db.calc_store import save_run
from kako.db.fact_store import load_entities, load_facts
from kako.db.models import (
    CalcRun,
    Decision,
    DecisionOption,
    Entity,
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
from kako.engine import EngineInputError, Override, compute
from kako.engine.figures import Run
from kako.engine.inputs import Inputs
from kako.engine.path import GOES_ON, LEFTOVER
from kako.facts.model import EntityRow, FactRow, FactValue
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
from kako.planning.changed import ChangeRefused, label_of, settle, things, too_much
from kako.planning.tried import GOES_ON as GOES_ON_WORDS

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
ENTITY = cast(Table, Entity.__table__)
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
class AmountShown:
    """What the household's own version puts into one thing each month."""

    entity_id: uuid.UUID
    name: str
    centavos: int
    shown: str


@dataclass(frozen=True)
class AcceptedOption:
    """The choice behind an accepted (or since replaced) plan."""

    decision_id: uuid.UUID
    option: str
    words: str  # why, in the household's own words
    by: str | None  # who accepted it
    on: date  # the household's date it starts
    goes_on: bool  # they also said that what a month leaves over goes on
    changed_from: str | None = None  # the option they changed; None: accepted as proposed
    amounts: tuple[AmountShown, ...] = ()  # their own version's; empty: the option's


@dataclass(frozen=True)
class Accepted:
    plan_id: uuid.UUID
    accepted: AcceptedOption
    already: bool  # it was accepted before: nothing changed


async def accepted_options(
    conn: AsyncConnection, household_id: uuid.UUID
) -> dict[uuid.UUID, AcceptedOption]:
    """The option the household accepted, for each plan it accepted one of."""
    found = await conn.execute(
        select(
            PROPOSAL.c.payload["plan_id"].astext.label("plan_id"),
            DECISION.c.id,
            OPTION.c.label,
            DECISION.c.reasoning,
            PERSON.c.display_name,
            DECISION.c.valid_from,
            OPTION.c.changed_from,
            OPTION.c.calc_run_id,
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
    rows = found.all()
    keys = {r.plan_id: _key(uuid.UUID(r.plan_id), None, LEFTOVER, r.valid_from) for r in rows}
    own = await _own_amounts(conn, [r.calc_run_id for r in rows if r.changed_from is not None])
    ticked = set(
        (
            await conn.execute(
                select(PROPOSAL.c.idempotency_key).where(
                    PROPOSAL.c.household_id == household_id,
                    PROPOSAL.c.status == "approved",
                    PROPOSAL.c.idempotency_key.in_(keys.values()),
                )
            )
        ).scalars()
    )
    return {
        uuid.UUID(plan_id): AcceptedOption(
            decision_id,
            label,
            words,
            by,
            on,
            goes_on=keys[plan_id] in ticked,
            changed_from=changed_from,
            amounts=own.get(run_id, ()) if changed_from is not None else (),
        )
        for plan_id, decision_id, label, words, by, on, changed_from, run_id in rows
    }


async def _own_amounts(
    conn: AsyncConnection, runs: list[uuid.UUID]
) -> dict[uuid.UUID, tuple[AmountShown, ...]]:
    """The amounts of each option the household changed, from the scenario its run worked out."""
    if not runs:
        return {}
    found: dict[uuid.UUID, tuple[AmountShown, ...]] = {}
    for run_id, entity_id, name, value in await conn.execute(
        select(CALC_RUN.c.id, ENTITY.c.id, ENTITY.c.name, OVERRIDE.c.value_money)
        .select_from(CALC_RUN)
        .join(OVERRIDE, OVERRIDE.c.scenario_id == CALC_RUN.c.scenario_id)
        .join(ENTITY, ENTITY.c.id == OVERRIDE.c.entity_id)
        .where(CALC_RUN.c.id.in_(runs), OVERRIDE.c.attribute == ALLOCATION)
        .order_by(ENTITY.c.name)
    ):
        shown = AmountShown(entity_id, name, int(value), money(int(value)))
        found[run_id] = (*found.get(run_id, ()), shown)
    return found


def _key(plan_id: uuid.UUID, entity_id: uuid.UUID | None, attribute: str, on: date) -> str:
    """What accepting this plan proposes about one attribute, once."""
    return idempotency_key(f"accept:{plan_id}", "new_fact", fact_target(entity_id, attribute, on))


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
        chosen = (
            {a.entity_id: a.centavos for a in choice.amounts}
            if choice.changed_from is not None
            else options[choice.option]
        )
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


async def _goes_on(conn: AsyncConnection, household_id: uuid.UUID, on: date, now: datetime) -> bool:
    """Whether the household says on this day that what a month leaves over goes on."""
    facts = await load_facts(conn, household_id)
    says = take_snapshot(household_id, facts, on, now).get(None, LEFTOVER)
    return says is not None and says.value_text == GOES_ON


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


@dataclass(frozen=True)
class Version:
    """An option as the household changed it, worked out by the engine and not kept yet."""

    label: str
    amounts: dict[uuid.UUID, int]
    run: Run


def own_version(
    snapshot: Snapshot,
    entities: Iterable[EntityRow],
    options: Mapping[str, Mapping[uuid.UUID, int]],
    option: str,
    typed: Mapping[uuid.UUID, int],
) -> Version:
    """The household's version of an option, on the facts its plan was worked out from. Raises
    ChangeRefused when it changes nothing, names something no plan pays into, or asks for more than
    a month has."""
    entities = list(entities)
    among = things(Inputs(snapshot, entities), options[option])
    amounts = settle(option, options, typed, among)
    overrides = [Override(uuid.uuid4(), e, ALLOCATION, v, snapshot.on) for e, v in amounts.items()]
    try:
        run = compute(snapshot, entities, overrides)
    except EngineInputError as exc:
        raise ChangeRefused(f"the engine can't work these amounts out: {exc}") from None
    why_not = too_much(run)
    if why_not is not None:
        raise ChangeRefused(why_not)
    return Version(label_of(option, options[option], amounts, among), amounts, run)


async def _keep_version(
    conn: AsyncConnection, household_id: uuid.UUID, version: Version, on: date
) -> uuid.UUID:
    """The version as a scenario with its amounts and its run, like any other what-if."""
    scenario_id = uuid.uuid4()
    await conn.execute(
        SCENARIO.insert().values(
            id=scenario_id, household_id=household_id, name=version.label, base_as_of=on
        )
    )
    await conn.execute(
        OVERRIDE.insert(),
        [
            {
                "id": uuid.uuid4(),
                "scenario_id": scenario_id,
                "entity_id": e,
                "attribute": ALLOCATION,
                "valid_from": on,
                "value_money": v,
            }
            for e, v in version.amounts.items()
        ],
    )
    return await save_run(conn, version.run, created_at=datetime.now(UTC), scenario_id=scenario_id)


async def accept_option(
    conn: AsyncConnection,
    *,
    household_id: uuid.UUID,
    plan_id: uuid.UUID,
    option: str,
    person_id: uuid.UUID,
    words: str,
    now: datetime,
    leftover: bool = False,
    changed: Mapping[uuid.UUID, int] | None = None,
) -> Accepted:
    """Keep the option of the plan as the household's decision, in the caller's transaction, and
    with `leftover` that what a month leaves over goes on (T-6). With `changed`, the household's own
    version of it: the amounts they typed in place of the option's. The same choice made again
    changes nothing and says so."""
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
    facts = await load_facts(conn, household_id)
    entities = {e.id: e for e in await load_entities(conn, household_id)}
    then = take_snapshot(household_id, facts, plan.as_of_date, plan.known_at)
    version: Version | None = None
    if changed is not None:
        try:
            version = own_version(then, entities.values(), options, option, changed)
        except ChangeRefused as exc:
            raise AcceptError(str(exc)) from None
    proposed, option = option, option if version is None else version.label
    if plan.status != "proposed":
        before = (await accepted_options(conn, household_id)).get(plan_id)
        same = before is not None and before.option == option
        if version is not None and before is not None:
            same = same and version.amounts == {a.entity_id: a.centavos for a in before.amounts}
        if before is not None and same:
            if leftover and not (
                before.goes_on or await _goes_on(conn, household_id, max(today, before.on), now)
            ):
                raise AcceptError(
                    f"plan v{plan.version} was already accepted, with nothing said of what a month "
                    "leaves over"
                )
            return Accepted(plan_id, before, already=True)
        chosen = f" with {before.option!r}" if before is not None else ""
        raise AcceptError(f"plan v{plan.version} was already accepted{chosen}")

    on = max(today, plan.as_of_date)  # a replan is dated by the change it plans for
    snapshot = take_snapshot(household_id, facts, on, now)
    if _worked_out_from(snapshot) != _worked_out_from(then):
        raise AcceptError(
            f"the household's facts have changed since plan v{plan.version} was worked out, so its "
            "figures are out of date: ask Kako to plan again"
        )
    if version is not None:
        options = {**options, option: version.amounts}
    kinds = {e.id: e.kind for e in entities.values()}
    current = {f.entity_id: f for f in snapshot.facts if f.attribute == ALLOCATION and f.entity_id}
    amounts = options[option]
    already = {e: _centavos(f) for e, f in current.items()}
    revises = await _revised(conn, household_id, on, {**already, **amounts})
    turn = f"{plan.meko_conversation_id}:{seed}"
    said = Evidence("turn", turn, words, person_id)
    rest = snapshot.get(None, LEFTOVER)
    ticked = leftover and (rest is None or rest.value_text != GOES_ON)
    changes = [
        _Change(e, ALLOCATION, v, current.get(e), f"{entities[e].name} {money(v)} a month")
        for e, v in amounts.items()
        if v != _centavos(current.get(e))
    ]
    if ticked:
        changes.append(_Change(None, LEFTOVER, GOES_ON, rest, GOES_ON_WORDS))
    card = f"{option}: {_shown(amounts, entities)}{f'; {GOES_ON_WORDS}' if ticked else ''}"
    # Their own version is what they typed; an option's amounts are what its card showed.
    shown = Evidence("turn", turn, card, person_id if version is not None else None)
    made = [
        await _propose_change(conn, household_id, plan_id, option, c, on, (shown, said), now)
        for c in changes
    ]
    question = (
        await conn.execute(
            select(SESSION_TURN.c.message).where(
                SESSION_TURN.c.session_id == plan.session_id, SESSION_TURN.c.meko_turn_seed == seed
            )
        )
    ).scalar_one_or_none()
    runs = {label: await _option_run(conn, plan_id, label, a) for label, a in options.items()}
    if version is not None:
        runs[option] = await _keep_version(conn, household_id, version, plan.as_of_date)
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
                    runs[label],
                    None if label == option else words,
                    tags[label],
                    proposed if version is not None and label == option else None,
                )
                for label in options
            ]
        ),
        # What it says of a month's end is the choice itself, like its amounts.
        assumptions=tuple(
            i for i in assumptions(snapshot) if not (ticked and rest is not None and i == rest.id)
        ),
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


@dataclass(frozen=True)
class _Change:
    """One fact the choice writes, over the one the household lives by now."""

    entity_id: uuid.UUID | None  # None: the household
    attribute: str
    value: FactValue
    old: FactRow | None
    words: str


async def _propose_change(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    plan_id: uuid.UUID,
    option: str,
    change: _Change,
    on: date,
    evidence: tuple[Evidence, ...],
    now: datetime,
) -> uuid.UUID:
    old = change.old
    if old is not None and old.valid_from >= on:
        raise AcceptError(
            f"the plan already changed on {day(old.valid_from)} ({change.words}); another can "
            "start the day after"
        )
    payload: dict[str, Any] = fact_payload(
        entity_id=change.entity_id,
        attribute_key=change.attribute,
        value=change.value,
        valid_from=on,
        replaces=old.id if old is not None else None,
    )
    with _refused():
        proposed = await propose(
            conn,
            household_id=household_id,
            kind="new_fact" if old is None else "replace_fact",
            payload=payload,
            explanation=f"Accepted {option}: {change.words}",
            idempotency_key=_key(plan_id, change.entity_id, change.attribute, on),
            evidence=evidence,
            today=on,
            created_at=now,
        )
    return proposed.proposal_id
