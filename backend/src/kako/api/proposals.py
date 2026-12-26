"""The approvals API: what waits for the household, and their yes or no.

- `GET /api/v1/proposals` lists the household's proposals (pending by default), each with what it
  would write in plain words, its evidence (the quote, who said it and in which session), who
  decided and when, and what an approved one wrote. The Noticed screen reads what dreaming
  proposed from here.
- `GET /api/v1/proposals/{id}/price` says what a proposed house rule costs beside the plan it would
  have changed.
- `POST /api/v1/proposals/approve` approves one or more proposals in one transaction and writes
  what each names (`db.proposal_store.approve`). Approving an approved proposal again changes
  nothing and says so (`already`). A promotion shares with every agent and can't be undone, so it
  is approved only with its second confirmation (`confirm_promotion`); without it, 409 says so.
  An approval then offers what is now ready to share as pending promotions
  (`dreaming.promotion`). After the answer, Meko upkeep brings Meko in line with what was
  written and shares what was approved for sharing (`kako.upkeep`): a failure there never undoes
  the approval. A lesson approved for sharing goes to the family's shared datapack
  (`kako.lessons`). Once upkeep has written them, the searches of the Context Gaps answered by
  what was approved are replayed (`kako.gaps`, Meko Cloud only).
- `POST /api/v1/proposals/reject` rejects pending proposals; nothing is written but the no, with why
  in the household's words when they say (`because`).

Kako has no sign-in yet, so the person deciding is named in the request, and must be an adult of
the household. The app answers only on loopback (see `api.app`), and these routes take JSON only.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal, cast

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import Table, Text, select
from sqlalchemy import cast as cast_sql
from sqlalchemy.ext.asyncio import AsyncConnection

from kako.agents.present import day, fact_value, money
from kako.api.sessions import Services, _household, _services
from kako.db.changes_read import Unreadable, read_changed_plan
from kako.db.fact_store import load_entities, load_facts
from kako.db.models import Decision, Person, Session
from kako.db.moment import write_moment
from kako.db.proposal_store import (
    MAX_BATCH,
    MAX_BECAUSE,
    Decided,
    ProposalError,
    ProposalView,
    approve,
    list_proposals,
    reject,
)
from kako.dreaming.promotion import propose_promotions
from kako.dreaming.rule_store import price_of
from kako.engine.house_rules import HouseRule
from kako.facts.attributes import attribute
from kako.facts.model import EntityRow, FactRow
from kako.facts.proposals import (
    FACT_KINDS,
    PayloadError,
    decode_value,
    parse_fact,
    parse_lesson,
    parse_promote,
)
from kako.health import safe_error
from kako.lessons.document import LessonDoc, read
from kako.lessons.model import lesson_of
from kako.planning.house_rules import KIND_OF, rule_words
from kako.planning.lessons import headline
from kako.planning.ways import terms_words

DECISION = cast(Table, Decision.__table__)
PERSON = cast(Table, Person.__table__)
SESSION = cast(Table, Session.__table__)
log = logging.getLogger(__name__)
JSON_ONLY = "application/json"

router = APIRouter(prefix="/api/v1/proposals", tags=["proposals"])


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Decide(_In):
    proposal_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_BATCH)]
    person_id: uuid.UUID  # the adult who decides (no sign-in yet)
    household_id: uuid.UUID | None = None  # unset: the only household
    confirm_promotion: bool = False  # the second yes a promotion needs: it can't be undone


class Reject(_In):
    proposal_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_BATCH)]
    person_id: uuid.UUID
    household_id: uuid.UUID | None = None
    # Why not, in their own words; nothing said is fine.
    because: Annotated[str, StringConstraints(max_length=MAX_BECAUSE)] | None = None


class SeenInOut(BaseModel):
    """The session a piece of evidence comes from."""

    id: uuid.UUID
    title: str
    on: date


class EvidenceOut(BaseModel):
    kind: str
    ref: str
    quote: str
    said_by: str | None
    session: SeenInOut | None  # for a decision or a turn; None for any other evidence


class WrittenOut(BaseModel):
    table: str
    id: uuid.UUID


class ChangeShapeOut(BaseModel):
    """A fact a proposal would write or retract, in parts: what the approval card draws (the old
    value struck through, then the new one)."""

    subject: str  # the entity's name, or "Household"
    attribute: str  # the attribute's key, such as income.monthly_net
    before: str | None  # the value it replaces or retracts, as shown; None for a new fact
    after: str | None  # the value it writes, as shown; None for a retraction
    from_day: str | None  # when the new value takes effect, as shown
    rule: str | None = None  # a house rule, as one sentence


class ProposalOut(BaseModel):
    id: uuid.UUID
    kind: str
    status: str
    shown: str  # what it would write, in plain words
    change: ChangeShapeOut | None  # for a fact written or retracted: the same, in parts
    explanation: str
    payload: dict[str, object]
    from_dreaming: bool
    created_at: datetime
    decided_by: str | None
    decided_at: datetime | None
    rejected_because: str | None  # why not, in the household's words, when they said
    evidence: list[EvidenceOut]
    written: list[WrittenOut]


class DecidedOut(BaseModel):
    id: uuid.UUID
    kind: str
    status: str
    already: bool  # it was already decided this way: nothing changed
    written: list[WrittenOut]


def _value(attribute_key: str, raw: object) -> str:
    """A payload's value in words, the way facts are shown."""
    attr = attribute(attribute_key)
    try:
        value = decode_value(attr, raw)
    except ValueError:
        return str(raw)
    if attr.value_type == "money" and isinstance(value, int):
        return money(value)
    if isinstance(value, Decimal):
        period = "a month" if attribute_key.endswith("monthly_rate") else "a year"
        return f"{(value * 100).normalize():f}% {period}"
    if isinstance(value, date):
        return day(value)
    return str(value)


def _rule(
    attribute_key: str,
    amount: object,
    entity_id: uuid.UUID | None,
    entities: Sequence[EntityRow],
) -> str | None:
    """A house rule as one sentence, or None for any other fact."""
    if attribute_key not in KIND_OF or not isinstance(amount, int):
        return None
    debts = frozenset(e.id for e in entities if e.kind == "debt")
    rule = HouseRule(KIND_OF[attribute_key], amount, entity_id)
    return rule_words(rule, {e.id: e.name for e in entities}, debts=debts)


def describe(view: ProposalView, entities: Sequence[EntityRow], facts: Sequence[FactRow]) -> str:
    """What a proposal would write, in plain words, from its payload and the household's rows."""
    names = {e.id: e.name for e in entities}
    by_id = {f.id: f for f in facts}
    payload = view.payload
    try:
        if view.kind in FACT_KINDS:
            write = parse_fact(view.kind, payload)
            whose = names.get(write.entity_id, "The household") if write.entity_id else "Household"
            rule = _rule(write.attribute, write.value, write.entity_id, entities)
            what = f"{whose}: {write.attribute} = {_value(write.attribute, payload['value'])}"
            text = f"{f'House rule: {rule},' if rule else what} from {day(write.valid_from)}"
            old = by_id.get(write.replaces) if write.replaces else None
            if old is not None:
                text += f", replacing {fact_value(old)} (since {day(old.valid_from)})"
            return text
        if view.kind == "retract_fact":
            fact = by_id.get(uuid.UUID(str(payload["fact_id"])))
            old_rule = fact and _rule(fact.attribute, fact.value_money, fact.entity_id, entities)
            what = (
                f"{names.get(fact.entity_id, 'Household') if fact.entity_id else 'Household'}: "
                f"{fact.attribute} = {fact_value(fact)}"
                if fact and not old_rule
                else f"the house rule “{old_rule}”"
                if old_rule
                else "a fact"
            )
            return f"Retract {what}, because: {payload['reason']}"
        if view.kind == "life_event":
            occurs_on = date.fromisoformat(str(payload["occurs_on"]))
            return f"Life event ({payload['kind']}) on {day(occurs_on)}: {payload['description']}"
        if view.kind == "decision":
            return f"Decision: {payload['question']} Chosen: {payload['chosen']}"
        if view.kind == "lesson":
            told = parse_lesson(payload)
            lesson = lesson_of(told)
            whose = f"{told.shared_by}'s lesson" if told.shared_by else "the lesson"
            return f"Keep {whose}: {headline(lesson)} ({terms_words(lesson.terms)})"
        if view.kind == "promote":
            target, row_id = parse_promote(payload)
            if target == "lesson":
                shared = read(view.evidence[0].quote) if view.evidence else None
                about = shared.lesson.about if isinstance(shared, LessonDoc) else "a bill"
                return (
                    f"Share the lesson about {about} with the family (it can be withdrawn, but not "
                    "unread)"
                )
            if target == "fact":
                fact = by_id.get(row_id)
                kept = fact and _rule(fact.attribute, fact.value_money, fact.entity_id, entities)
                what = f"{fact.attribute} = {fact_value(fact)}" if fact else "a preference"
                what = f"house rule “{kept}”" if kept else f"preference {what}"
                return (
                    f"Share the {what} with every agent in Meko's collective memory "
                    "(can't be undone)"
                )
            return (
                "Share the decision as a record in the household's shared knowledge "
                "(can't be undone)"
            )
    except (KeyError, ValueError, PayloadError):
        pass  # shown as its kind below; the payload itself is in the response
    return view.kind.replace("_", " ")


def shape(
    view: ProposalView, entities: Sequence[EntityRow], facts: Sequence[FactRow]
) -> ChangeShapeOut | None:
    """A fact proposal in parts, from its payload and the household's rows; None for other kinds
    or a payload that can't be read (its `shown` and payload say what it is)."""
    names = {e.id: e.name for e in entities}
    by_id = {f.id: f for f in facts}
    payload = view.payload
    try:
        if view.kind in FACT_KINDS:
            write = parse_fact(view.kind, payload)
            old = by_id.get(write.replaces) if write.replaces else None
            return ChangeShapeOut(
                subject=names.get(write.entity_id, "Household") if write.entity_id else "Household",
                attribute=write.attribute,
                before=fact_value(old) if old is not None else None,
                after=_value(write.attribute, payload["value"]),
                from_day=day(write.valid_from),
                rule=_rule(write.attribute, write.value, write.entity_id, entities),
            )
        if view.kind == "retract_fact":
            fact = by_id.get(uuid.UUID(str(payload["fact_id"])))
            if fact is None:
                return None
            return ChangeShapeOut(
                subject=names.get(fact.entity_id, "Household") if fact.entity_id else "Household",
                attribute=fact.attribute,
                before=fact_value(fact),
                after=None,
                from_day=None,
                rule=_rule(fact.attribute, fact.value_money, fact.entity_id, entities),
            )
    except (KeyError, ValueError, PayloadError):
        return None  # shown as its kind; the payload itself is in the response
    return None


def _written(decided: Decided | ProposalView) -> list[WrittenOut]:
    return [WrittenOut(table=w.table, id=w.row_id) for w in decided.written]


def _json_only(request: Request) -> None:
    """Refuse a body that isn't JSON, so a page on another site can't post a form to the
    loopback API (a JSON request from another origin needs CORS, which the app doesn't allow)."""
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind != JSON_ONLY:
        raise HTTPException(415, "send the request as application/json")


async def _seen_in(
    conn: AsyncConnection, household_id: uuid.UUID, views: Sequence[ProposalView]
) -> dict[tuple[str, str], SeenInOut]:
    """The session behind each decision or turn named as evidence, only the household's."""
    refs = {(e.kind, e.ref) for v in views for e in v.evidence}
    decisions = {ref for kind, ref in refs if kind == "decision"}
    # A turn's ref is its Meko conversation, then its seed ("conv-4:s4:t1").
    turns = {ref: ref.split(":", 1)[0] for kind, ref in refs if kind == "turn"}
    found: dict[tuple[str, str], SeenInOut] = {}
    if decisions:
        rows = await conn.execute(
            select(DECISION.c.id, SESSION.c.id, SESSION.c.title, SESSION.c.household_date)
            .join(SESSION, SESSION.c.id == DECISION.c.session_id)
            .where(
                DECISION.c.household_id == household_id,
                cast_sql(DECISION.c.id, Text).in_(decisions),
            )
        )
        for decision_id, session_id, title, on in rows:
            found["decision", str(decision_id)] = SeenInOut(id=session_id, title=title, on=on)
    if turns:
        rows = await conn.execute(
            select(
                SESSION.c.meko_conversation_id,
                SESSION.c.id,
                SESSION.c.title,
                SESSION.c.household_date,
            ).where(
                SESSION.c.household_id == household_id,
                SESSION.c.meko_conversation_id.in_(set(turns.values())),
            )
        )
        by_conversation = {
            conversation: SeenInOut(id=session_id, title=title, on=on)
            for conversation, session_id, title, on in rows
        }
        for ref, conversation in turns.items():
            if conversation in by_conversation:
                found["turn", ref] = by_conversation[conversation]
    return found


def _evidence(view: ProposalView, seen: dict[tuple[str, str], SeenInOut]) -> list[EvidenceOut]:
    """A proposal's evidence, the earliest session first, then what names no session."""
    out = [EvidenceOut(**e.__dict__, session=seen.get((e.kind, e.ref))) for e in view.evidence]
    return sorted(out, key=lambda e: (e.session is None, e.session.on if e.session else date.min))


async def _views(
    conn: AsyncConnection, household_id: uuid.UUID, views: list[ProposalView]
) -> list[ProposalOut]:
    entities = await load_entities(conn, household_id)
    facts = await load_facts(conn, household_id)
    seen = await _seen_in(conn, household_id, views)
    return [
        ProposalOut(
            id=v.id,
            kind=v.kind,
            status=v.status,
            shown=describe(v, entities, facts),
            change=shape(v, entities, facts),
            explanation=v.explanation,
            payload=v.payload,
            from_dreaming=v.from_dreaming,
            created_at=v.created_at,
            decided_by=v.decided_by,
            decided_at=v.decided_at,
            rejected_because=v.rejected_because,
            evidence=_evidence(v, seen),
            written=_written(v),
        )
        for v in views
    ]


class PriceRowOut(BaseModel):
    title: str
    without: str
    kept: str
    better: bool | None  # None: the same


class PriceOut(BaseModel):
    """What keeping a house rule changes in the plan Kako proposed (docs/data-model.md, H-5)."""

    rows: list[PriceRowOut]
    words: str
    amount_from: str  # where the rule's amount comes from


@router.get("/{proposal_id}/price", response_model=PriceOut)
async def read_price(
    proposal_id: uuid.UUID, request: Request, household_id: uuid.UUID | None = None
) -> PriceOut:
    """What a proposed house rule costs, worked out again from the change it comes from."""
    services: Services = _services(request)
    household, _ = await _household(services.engine, household_id)
    async with services.engine.connect() as conn:
        views = await list_proposals(conn, household, proposal_ids=[proposal_id], limit=1)
        write = (
            parse_fact(views[0].kind, views[0].payload)
            if views and views[0].kind in FACT_KINDS
            else None
        )
        if write is None or write.attribute not in KIND_OF or not isinstance(write.value, int):
            raise HTTPException(404, "no such house rule in this household")
        rule = HouseRule(KIND_OF[write.attribute], write.value, write.entity_id)
        [change] = [e.ref for e in views[0].evidence if e.kind == "decision"]
        try:
            plan = await read_changed_plan(conn, household, uuid.UUID(change))
        except Unreadable as exc:
            raise HTTPException(409, str(exc)) from None
    price = await price_of(plan, rule)
    if isinstance(price, str):
        raise HTTPException(409, price)
    return PriceOut(
        rows=[PriceRowOut(**asdict(r)) for r in price.rows],
        words=price.words,
        amount_from=plan.change.amount_from(rule),
    )


@router.get("", response_model=list[ProposalOut])
async def read_proposals(
    request: Request,
    status: Annotated[
        Literal["pending", "approved", "rejected", "expired", "all"], Query()
    ] = "pending",
    household_id: uuid.UUID | None = None,
) -> list[ProposalOut]:
    """The household's proposals, newest first: pending ones by default."""
    services: Services = _services(request)
    household, _ = await _household(services.engine, household_id)
    async with services.engine.connect() as conn:
        views = await list_proposals(conn, household, status=None if status == "all" else status)
        return await _views(conn, household, views)


async def _upkeep(services: Services, household_id: uuid.UUID) -> None:
    """After an approval: Meko upkeep for the household (`kako.upkeep`). It never undoes or
    fails the approval: what it can't do now, `kako meko sync` does later."""
    from kako.db.meko_log import DbCallLog
    from kako.meko.client import MekoError
    from kako.upkeep.sync import MAX_STEPS, UpkeepError, keep_up

    try:
        async with services.open_meko(DbCallLog(services.engine), 1 + MAX_STEPS) as meko:
            if meko is None:
                return
            report = await keep_up(services.engine, meko, household_id, now=datetime.now(UTC))
    except (MekoError, UpkeepError) as exc:
        log.warning("Meko upkeep after an approval didn't run: %s", safe_error(exc))
        return
    if not report.busy:
        await _verify_gaps(services, household_id)


async def _share_lessons(services: Services, household_id: uuid.UUID) -> None:
    """After an approval: a lesson approved for sharing goes to the family's shared datapack
    (`kako.lessons`). What can't be done now, `kako lessons sync` does later."""
    from kako.db.meko_log import DbCallLog
    from kako.lessons.share import MAX_CALLS, LessonsOff, lessons_owed, sync_lessons
    from kako.meko.client import MekoError

    if services.open_shared is None:
        return
    async with services.engine.connect() as conn:
        if not any(o.kind != "check" for o in await lessons_owed(conn, household_id)):
            return
    try:
        async with services.open_shared(DbCallLog(services.engine), MAX_CALLS) as meko:
            if meko is None:
                return
            report = await sync_lessons(services.engine, meko, household_id, now=datetime.now(UTC))
    except (MekoError, LessonsOff) as exc:
        log.warning("Lessons weren't shared after an approval: %s", safe_error(exc))
        return
    for problem in report.problems:
        log.warning("Lessons after an approval: %s", problem)


async def _verify_gaps(services: Services, household_id: uuid.UUID) -> None:
    """After upkeep: replay the searches of the Context Gaps answered and now in Meko
    (`kako.gaps`). Only Meko Cloud serves the replay; elsewhere nothing changes."""
    from kako.db.meko_log import DbCallLog
    from kako.gaps.store import VERIFY_CALLS, GapError, verify_gaps, waiting_replays
    from kako.meko.adapter import SelfLearningUnavailable
    from kako.meko.client import MekoError

    async with services.engine.connect() as conn:
        if not await waiting_replays(conn, household_id):
            return
    try:
        async with services.open_meko(DbCallLog(services.engine), VERIFY_CALLS) as meko:
            if meko is not None:
                await verify_gaps(services.engine, meko, household_id)
    except SelfLearningUnavailable:
        log.info("Context Gaps: this Meko can't replay searches; none replayed")
    except (MekoError, GapError) as exc:
        log.warning("Context Gaps weren't replayed after upkeep: %s", safe_error(exc))


async def _offer_promotions(services: Services, household_id: uuid.UUID) -> None:
    """After an approval, in a transaction of its own and dated after it: what now holds may be
    ready to share, so it is offered at once (pending, for a yes). It never undoes the approval."""
    try:
        async with services.engine.begin() as conn:
            now = await write_moment(conn, household_id)
            await propose_promotions(conn, household_id, now=now)
    except (ProposalError, PayloadError) as exc:
        log.warning("Promotions after an approval weren't offered: %s", safe_error(exc))


async def _decide(
    request: Request,
    body: Decide | Reject,
    tasks: BackgroundTasks | None = None,
) -> list[DecidedOut]:
    _json_only(request)
    services: Services = _services(request)
    household, _ = await _household(services.engine, body.household_id)
    async with services.engine.begin() as conn:
        mine = await list_proposals(
            conn, household, proposal_ids=body.proposal_ids, limit=MAX_BATCH
        )
        if len(mine) != len(set(body.proposal_ids)):
            raise HTTPException(404, "no such proposal in this household")
        try:
            if isinstance(body, Decide):
                decided = await approve(
                    conn,
                    body.proposal_ids,
                    person_id=body.person_id,
                    confirm_promotion=body.confirm_promotion,
                )
            else:
                decided = await reject(
                    conn, body.proposal_ids, person_id=body.person_id, because=body.because
                )
        except ProposalError as exc:
            raise HTTPException(409, str(exc)) from None
    if isinstance(body, Decide) and any(not d.already for d in decided):
        await _offer_promotions(services, household)
    if tasks is not None and any(not d.already for d in decided):
        tasks.add_task(_upkeep, services, household)
        tasks.add_task(_share_lessons, services, household)
    return [
        DecidedOut(
            id=d.proposal_id, kind=d.kind, status=d.status, already=d.already, written=_written(d)
        )
        for d in decided
    ]


@router.post("/approve", response_model=list[DecidedOut])
async def approve_proposals(
    body: Decide, request: Request, tasks: BackgroundTasks
) -> list[DecidedOut]:
    """Approve the proposals together and write what each names. If any write is refused, none
    is made (409, with the reason). Then, after the answer, Meko upkeep for the household."""
    return await _decide(request, body, tasks)


@router.post("/reject", response_model=list[DecidedOut])
async def reject_proposals(body: Reject, request: Request) -> list[DecidedOut]:
    """Reject pending proposals, with why when they say. Nothing else is written."""
    return await _decide(request, body)


async def people(conn: AsyncConnection, household_id: uuid.UUID) -> dict[str, uuid.UUID]:
    """The household's people by display name, for the command line."""
    rows = await conn.execute(
        select(PERSON.c.display_name, PERSON.c.id).where(PERSON.c.household_id == household_id)
    )
    return {name.lower(): person_id for name, person_id in rows}
