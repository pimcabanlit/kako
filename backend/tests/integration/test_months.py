"""Real months against the plan, on Postgres (docs/build-plan.md, Phase 5c, task 4). Done when: a
month's statements are set beside what the plan said, and a number the family told Kako is replaced
only by one that predicts unseen months better."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kako.agents.ask import LOCAL_PREFIX
from kako.db.fact_store import (
    FactStoreError,
    load_entities,
    load_facts,
    record_fact,
    record_seed_fact,
    replace_fact,
    retract_fact,
    validate_household,
)
from kako.db.proposal_store import (
    MAX_BATCH,
    WORKED_OUT,
    Evidence,
    ProposalError,
    approve,
    propose,
    reject,
)
from kako.db.provenance import provenance
from kako.dreaming.months import propose_from_months
from kako.engine.dates import add_months
from kako.engine.months import worked_from
from kako.facts.proposals import fact_payload
from kako.upkeep.plan import plan_upkeep
from tests.conftest import MakeSettings
from tests.integration.test_fact_store import House, _insert, at
from tests.integration.test_habit_dreaming import _dream

pytestmark = pytest.mark.integration

MAY = date(2026, 5, 1)
AUG_1 = date(2026, 8, 1)


class Months:
    """The test household with food at ₱20,000 a month since May 1, and its real months."""

    def __init__(self, house: House, food: uuid.UUID) -> None:
        self.house, self.food, self.conn = house, food, house.conn
        self.real: list[uuid.UUID] = []

    @classmethod
    async def build(cls, conn: AsyncConnection, *amounts: int) -> Months:
        house = await House(conn).build()
        food = await house._entity("expense", "Food")
        await record_seed_fact(
            conn,
            house.new("expense.monthly_amount", 20_000_00, "2026-05-01", entity_id=food),
            recorded_at=at("2026-05-01"),
        )
        found = cls(house, food)
        for amount in amounts:
            await found.add(amount)
        return found

    async def add(self, amount: int) -> None:
        first = add_months(MAY, len(self.real))
        end = add_months(first, 1)
        new = self.house.new(
            "expense.actual", amount, first.isoformat(), entity_id=self.food, valid_to=end,
            source_kind="statement", source_ref=f"statement:{first:%Y-%m}",
        )  # fmt: skip
        row = await record_fact(
            self.conn,
            new,
            proposal_id=await self.house.approve(new),
            recorded_at=at(end.isoformat()),
        )
        self.real.append(row.id)

    async def look(self, on: date, **options: object) -> list[tuple[str, uuid.UUID | None]]:
        found = await propose_from_months(
            self.conn,
            self.house.id,
            on=on,
            now=at(on.isoformat(), 12),
            **options,  # type: ignore[arg-type]
        )
        return [(m.outcome, m.proposal_id) for m in found]


async def _one(conn: AsyncConnection, sql: str, **values: object) -> object:
    return (await conn.execute(text(sql), values)).one()


async def test_a_told_number_gives_way_to_its_real_months_once_a_person_says_yes(
    migrated: AsyncEngine,
) -> None:
    async with migrated.connect() as conn:
        m = await Months.build(conn, 23_000_00, 24_000_00)
        assert await m.look(date(2026, 7, 1)) == []  # two months are never enough
        await m.add(22_600_00)
        [(outcome, proposal_id)] = await m.look(AUG_1)
        assert outcome == "proposed"
        assert proposal_id is not None
        row = await _one(conn, "SELECT * FROM proposal WHERE id = :p", p=proposal_id)
        assert (row.kind, row.status) == ("replace_fact", "pending")  # type: ignore[attr-defined]
        assert row.payload["value"] == 23_200_00  # type: ignore[attr-defined]
        assert row.payload["valid_from"] == "2026-08-01"  # type: ignore[attr-defined]
        assert row.explanation == (  # type: ignore[attr-defined]
            "Food came to ₱23,200.00 a month on average from May 2026 to July 2026; Kako has "
            "₱20,000.00. Kako tried both on the last 2 months: ₱20,000.00 missed by ₱6,600.00 in "
            "all, and the average of the months before each one by ₱1,900.00."
        )
        evidence = await conn.execute(
            text("SELECT kind, ref, quote FROM proposal_evidence WHERE proposal_id = :p"),
            {"p": proposal_id},
        )
        shown = {(e.kind, e.ref): e.quote for e in evidence}
        assert shown == {
            ("fact", str(m.real[0])): "Food, May 2026: ₱23,000.00",
            ("fact", str(m.real[1])): "Food, June 2026: ₱24,000.00",
            ("fact", str(m.real[2])): "Food, July 2026: ₱22,600.00",
            (WORKED_OUT, "months:2026-05:2026-07"): (
                "₱23,200.00 a month is the average of these 3 months. It starts on Aug 1, 2026."
            ),
        }
        # Asked once: looking again finds the question already waiting.
        assert await m.look(AUG_1) == [("waiting", None)]

        await approve(conn, [proposal_id], person_id=m.house.ana, decided_at=at("2026-08-02"))
        facts = await load_facts(conn, m.house.id)
        amounts = {f.value_money: f for f in facts if f.attribute == "expense.monthly_amount"}
        told, learned = amounts[20_000_00], amounts[23_200_00]
        assert (told.status, told.valid_to, told.replaced_by) == ("replaced", AUG_1, learned.id)
        assert (learned.source_kind, learned.source_ref) == ("months", "months:2026-05:2026-07")
        where = (await provenance(conn, [learned]))[learned.id].source
        assert where == (
            "Worked out from the real months May 2026 to Jul 2026, approved by Ana on Aug 2, 2026"
        )
        assert await validate_household(conn, m.house.id) == []
        # Meko keeps the lesson, told and learned, and never a statement's rows.
        entities = {e.id: e for e in await load_entities(conn, m.house.id)}
        steps = plan_upkeep(facts, [], "Testhouse household", entities)
        assert sorted(s.fact.attribute for s in steps) == ["expense.monthly_amount"] * 2

        # The next two months are the learned number's first test.
        await m.add(23_100_00)
        await m.add(23_500_00)
        assert await m.look(date(2026, 10, 1)) == []


async def test_after_a_no_the_same_line_is_asked_about_only_two_months_later(
    migrated: AsyncEngine,
) -> None:
    async with migrated.connect() as conn:
        m = await Months.build(conn, 23_000_00, 24_000_00, 22_600_00)
        [(_, first)] = await m.look(AUG_1)
        assert first is not None
        await reject(conn, [first], person_id=m.house.ana, decided_at=at("2026-08-02"))
        assert await m.look(AUG_1) == [("refused_lately", None)]
        await m.add(24_000_00)
        assert await m.look(date(2026, 9, 1)) == [("refused_lately", None)]
        await m.add(23_000_00)
        [(outcome, second)] = await m.look(date(2026, 10, 1))
        assert outcome == "proposed"
        assert second not in (None, first)
        facts = await load_facts(conn, m.house.id)
        assert all(f.source_kind != "months" for f in facts)


async def _status(conn: AsyncConnection, proposal_id: uuid.UUID | None) -> str:
    row = await _one(conn, "SELECT status FROM proposal WHERE id = :p", p=proposal_id)
    return row.status  # type: ignore[attr-defined, no-any-return]


async def _take_back(m: Months, fact_id: uuid.UUID, on: str) -> None:
    why = "That statement was another card's"
    approved = await m.house.approve_retract(fact_id, why)
    await retract_fact(m.conn, fact_id, reason=why, proposal_id=approved, retracted_at=at(on))


async def test_a_month_taken_back_takes_its_average_with_it(migrated: AsyncEngine) -> None:
    async with migrated.connect() as conn:
        m = await Months.build(conn, 23_000_00, 24_000_00, 22_600_00, 23_400_00)
        [(_, first)] = await m.look(date(2026, 9, 1))
        assert first is not None
        await _take_back(m, m.real[1], "2026-09-02")
        with pytest.raises(ProposalError, match="no longer held as true; Kako works it out again"):
            await approve(conn, [first], person_id=m.house.ana, decided_at=at("2026-09-03"))
        assert await _status(conn, first) == "pending"
        # Nobody said no: the next look closes it and asks what the three months left say.
        [(outcome, second)] = await m.look(date(2026, 9, 4))
        assert (outcome, await _status(conn, first)) == ("proposed", "expired")
        assert second is not None
        await approve(conn, [second], person_id=m.house.ana, decided_at=at("2026-09-05"))
        [learned] = [f for f in await load_facts(conn, m.house.id) if f.source_kind == "months"]
        assert learned.value_money == 23_000_00


async def test_a_question_keeps_up_with_the_months_and_the_number(migrated: AsyncEngine) -> None:
    async with migrated.connect() as conn:
        m = await Months.build(conn, 23_000_00, 24_000_00, 22_600_00)
        [(_, first)] = await m.look(AUG_1)
        await m.add(23_600_00)  # another month is in, so the average is another one
        [(outcome, second)] = await m.look(date(2026, 9, 1))
        assert outcome == "proposed"
        assert (await _status(conn, first), await _status(conn, second)) == ("expired", "pending")
        assert await m.look(date(2026, 9, 1)) == [("waiting", None)]

        # The household says its own new number: there is nothing left to ask.
        held = next(
            f for f in await load_facts(conn, m.house.id) if f.attribute == "expense.monthly_amount"
        )
        new = m.house.new(
            "expense.monthly_amount", 23_500_00, "2026-09-01", entity_id=m.food,
            source_kind="session", source_ref="s:t1",
        )  # fmt: skip
        await replace_fact(
            conn, held.id, new, proposal_id=await m.house.approve(new, held.id),
            recorded_at=at("2026-09-02"),
        )  # fmt: skip
        assert await m.look(date(2026, 9, 3)) == []
        assert await _status(conn, second) == "expired"


async def test_a_look_at_an_earlier_day_leaves_a_newer_question_alone(
    migrated: AsyncEngine,
) -> None:
    async with migrated.connect() as conn:
        m = await Months.build(conn, 23_000_00, 24_000_00, 22_600_00, 23_600_00)
        [(outcome, asked)] = await m.look(date(2026, 9, 1))
        assert outcome == "proposed"
        # A session from August, dreamed over late: it sees three months, and August isn't one.
        assert await m.look(AUG_1) == [("waiting", None)]
        assert await _status(conn, asked) == "pending"
        assert await m.look(date(2026, 9, 1)) == [("waiting", None)]


async def test_every_stale_question_closes_however_many(migrated: AsyncEngine) -> None:
    async with migrated.connect() as conn:
        m = await Months.build(conn, 23_000_00, 24_000_00, 22_600_00)
        [(_, first)] = await m.look(AUG_1)
        held = next(
            f for f in await load_facts(conn, m.house.id) if f.attribute == "expense.monthly_amount"
        )
        waiting = [first]
        for n in range(MAX_BATCH):
            made = await propose(
                conn,
                household_id=m.house.id,
                kind="replace_fact",
                payload=fact_payload(
                    entity_id=m.food, attribute_key="expense.monthly_amount",
                    value=23_200_00, valid_from=AUG_1, replaces=held.id,
                ),
                explanation="test",
                idempotency_key=f"test:{n}",
                evidence=[
                    *[Evidence("fact", str(r), "a month") for r in m.real],
                    Evidence(
                        WORKED_OUT, worked_from(MAY, date(2026, 7, 1)),
                        "₱23,200.00 a month from Aug 1, 2026",
                    ),
                ],
                today=AUG_1,
                created_at=at("2026-08-01"),
            )  # fmt: skip
            waiting.append(made.proposal_id)
        await m.add(23_600_00)
        [(outcome, _)] = await m.look(date(2026, 9, 1))
        assert outcome == "proposed"
        assert {await _status(conn, p) for p in waiting} == {"expired"}
        with pytest.raises(ProposalError, match="decide on 1 to 20"):
            await reject(
                conn,
                [p for p in waiting if p],
                person_id=m.house.ana,
                decided_at=at("2026-09-02"),
            )


async def test_an_average_taken_back_is_a_no(migrated: AsyncEngine) -> None:
    async with migrated.connect() as conn:
        m = await Months.build(conn, 23_000_00, 24_000_00, 22_600_00)
        [(_, first)] = await m.look(AUG_1)
        assert first is not None
        await approve(conn, [first], person_id=m.house.ana, decided_at=at("2026-08-02"))
        [learned] = [f for f in await load_facts(conn, m.house.id) if f.source_kind == "months"]
        await _take_back(m, learned.id, "2026-08-03")
        assert await m.look(date(2026, 8, 4)) == [("refused_lately", None)]
        # Not even when one of its months is corrected and the average is another one.
        await _take_back(m, m.real[0], "2026-08-05")
        await m.add(23_600_00)
        assert await m.look(date(2026, 9, 1)) == [("refused_lately", None)]
        await m.add(23_300_00)
        [(outcome, second)] = await m.look(date(2026, 10, 1))
        assert (outcome, second != first) == ("proposed", True)


async def test_what_a_proposal_rests_on_never_changes(migrated: AsyncEngine) -> None:
    async with migrated.connect() as conn:
        m = await Months.build(conn, 23_000_00, 24_000_00, 22_600_00)
        await m.look(AUG_1)
        await conn.commit()
        for change in (
            "UPDATE proposal_evidence SET kind = 'turn'",
            "DELETE FROM proposal_evidence",
            "TRUNCATE proposal_evidence",
        ):
            with pytest.raises(DBAPIError, match="kako_never_"):
                await conn.execute(text(change))
            await conn.rollback()


async def test_a_worked_out_number_is_worked_out_again_before_it_is_kept(
    migrated: AsyncEngine,
) -> None:
    async with migrated.connect() as conn:
        m = await Months.build(conn, 23_000_00, 24_000_00, 22_600_00)
        held = next(
            f for f in await load_facts(conn, m.house.id) if f.attribute == "expense.monthly_amount"
        )

        async def offer(
            value: int, evidence: list[Evidence], *, kind: str = "replace_fact",
            entity: uuid.UUID | None = None, attribute: str = "expense.monthly_amount",
        ) -> None:  # fmt: skip
            await propose(
                conn,
                household_id=m.house.id,
                kind=kind,
                payload=fact_payload(
                    entity_id=entity or m.food,
                    attribute_key=attribute,
                    value=value,
                    valid_from=AUG_1,
                    replaces=held.id if kind == "replace_fact" else None,
                ),
                explanation="test",
                idempotency_key=uuid.uuid4().hex,
                evidence=evidence,
                today=AUG_1,
                created_at=at("2026-08-01"),
            )

        def months(*which: int) -> list[Evidence]:
            return [Evidence("fact", str(m.real[i]), f"month {i}") for i in which]

        def result(pesos: str, ref: str = worked_from(MAY, date(2026, 7, 1))) -> Evidence:
            return Evidence(WORKED_OUT, ref, f"₱{pesos} a month from Aug 1, 2026")

        with pytest.raises(ProposalError, match="isn't the average of the months it names"):
            await offer(24_000_00, [*months(0, 1, 2), result("24,000.00")])
        with pytest.raises(ProposalError, match="first and last month"):
            await offer(23_500_00, [*months(0, 1), result("23,500.00")])
        with pytest.raises(ProposalError, match="rests on real months and nothing else"):
            await offer(
                23_200_00, [*months(0, 1, 2), result("23,200.00"), Evidence("turn", "c:1", "Yes")]
            )
        with pytest.raises(ProposalError, match="rests on real months and nothing else"):
            await offer(23_200_00, [*months(0, 0, 1, 2), result("23,200.00")])
        not_a_month = Evidence("fact", str(held.id), "₱20,000.00")
        with pytest.raises(ProposalError, match="no longer held as true"):
            await offer(23_200_00, [not_a_month, result("23,200.00")])
        with pytest.raises(ProposalError, match="only an amount a month"):
            await offer(
                23_200_00, [*months(0, 1, 2), result("23,200.00")],
                kind="new_fact", entity=m.house.card, attribute="debt.minimum_payment",
            )  # fmt: skip
        # And the words must still hold the number, as for any proposal (V-09).
        with pytest.raises(ProposalError, match="V-09"):
            await offer(23_200_00, [*months(0, 1, 2), result("23,000.00")])


async def test_a_real_month_is_one_calendar_month(migrated: AsyncEngine) -> None:
    async with migrated.connect() as conn:
        m = await Months.build(conn)
        new = m.house.new(
            "expense.actual", 1_00, "2026-06-01", entity_id=m.food, valid_to=date(2026, 8, 1),
            source_kind="statement", source_ref="statement:2026-06",
        )  # fmt: skip
        with pytest.raises(FactStoreError, match="V-19"):
            await record_fact(
                conn, new, proposal_id=await m.house.approve(new), recorded_at=at("2026-08-01")
            )


async def test_the_run_after_a_session_looks_at_the_months_with_no_model(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    ended = at("2026-08-01", 14)
    async with migrated.begin() as conn:
        m = await Months.build(conn, 23_000_00, 24_000_00, 22_600_00)
        session = await _insert(
            conn, "session", household_id=m.house.id, title="August",
            meko_conversation_id=f"{LOCAL_PREFIX}{uuid.uuid4().hex}", household_date=AUG_1,
            started_at=ended - timedelta(hours=1),
        )  # fmt: skip
    report, backend = await _dream(migrated, make_settings, session, {}, ended)
    assert backend.keys() == []
    [proposal_id] = report.from_months
    assert proposal_id in report.proposed
    async with migrated.connect() as conn:
        row = await _one(
            conn,
            "SELECT p.dream_run_id, d.counts FROM proposal p JOIN dream_run d "
            "ON d.id = p.dream_run_id WHERE p.id = :p",
            p=proposal_id,
        )
        assert row.counts["months"] == [str(proposal_id)]  # type: ignore[attr-defined]
        await approve(conn, [proposal_id], person_id=m.house.ana, decided_at=at("2026-08-02"))
        [learned] = [f for f in await load_facts(conn, m.house.id) if f.source_kind == "months"]
        assert learned.value_money == 23_200_00  # and not `dreaming`: nobody said it


async def test_the_command_prints_the_months_and_proposes(
    migrated: AsyncEngine,
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from kako.cli import main

    monkeypatch.setenv("KAKO_DATABASE_URL", test_database_url)
    async with migrated.begin() as conn:
        m = await Months.build(conn, 23_000_00, 24_000_00, 22_600_00)
    options = ["--on", "2026-08-01", "--known-at", "2026-08-01T20:00+08:00"]
    assert await asyncio.to_thread(main, ["months", *options]) == 0
    out = capsys.readouterr().out
    assert "Testhouse household, real months up to 2026-08-01" in out
    assert "  May 2026     ₱23,000.00  expected    ₱20,000.00  ₱3,000.00 over" in out
    assert "  average of the last 3: ₱23,200.00" in out
    async with migrated.connect() as conn:
        assert (
            await _one(conn, "SELECT count(*) AS n FROM proposal WHERE status = 'pending'")
        ).n == 0  # type: ignore[attr-defined]
    assert await asyncio.to_thread(main, ["months", *options, "--propose"]) == 0
    assert "Food: proposed (" in capsys.readouterr().out
    assert await asyncio.to_thread(main, ["months", *options, "--propose"]) == 0
    assert "Food: already waits for a yes" in capsys.readouterr().out
    assert await asyncio.to_thread(main, ["months", "--on", "2026-05-20"]) == 0
    assert "no real months yet" in capsys.readouterr().out
    assert await asyncio.to_thread(main, ["months", "--known-at", "2026-08-01T20:00"]) == 1
    assert m.house.id
