"""A plan the household changed, read for the rule it may stand for (docs/build-plan.md, Phase 5d,
task 4), on Postgres with a scripted model.

Mara changes one of Session 4's options and says why. Dreaming reads her words once, proposes the
rule with its price, and the Noticed screen's routes show both. Her yes makes it a fact and offers
it for sharing; the second yes shares it in Meko. A rule code doesn't list for the change is
refused by the store, whoever asks for it. A later change that breaks the rule asks once whether it
still holds.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kako.agents.chat import ModelError
from kako.db.accept_store import accept_option
from kako.db.changes_read import change_ref, read_changed_plan
from kako.db.fact_store import snapshot, validate_household
from kako.db.metrics_read import read_dreams
from kako.db.proposal_store import WORKED_OUT, Evidence, ProposalError, approve, propose, reject
from kako.dreaming.corrections import Heard
from kako.dreaming.job import DreamReport, end_session, run_dream
from kako.dreaming.rule_store import BROKE_IT, doubt_rules, propose_rule
from kako.engine.house_rules import HouseRule
from kako.facts.proposals import fact_payload, retract_payload
from kako.meko.fake import FakeMeko
from kako.upkeep.sync import keep_up
from tests.conftest import MakeSettings
from tests.integration.test_accept_option import KEEP, A, B, Offered, _another_plan, _offered
from tests.support.habits import again
from tests.support.models import ScriptedBackend, calls, says

pytestmark = pytest.mark.integration

RULE = "Put at least ₱10,000.00 into the Emergency fund every month"
DEC_1 = date(2026, 12, 1)


def _reads(answer: str, quote: str = "") -> dict[str, Any]:
    """The reader's answer about Session 4's plan, and a finder that sees no habit."""
    return {
        "habits:2026-11-20/find/1": calls(("submit_habits", {"habits": []})),
        "habits:2026-10-18/find/1": calls(("submit_habits", {"habits": []})),
        "change:s4:t2/change/1": calls(("submit_reading", {"answer": answer, "quote": quote})),
    }


async def _things(offered: Offered) -> dict[str, uuid.UUID]:
    rows = await offered.rows("SELECT name, id FROM entity WHERE household_id = :h",
                              h=offered.household)  # fmt: skip
    return {name: i for name, i in rows}


async def _changed(offered: Offered, card: str, fund: str, words: str) -> uuid.UUID:
    ids = await _things(offered)
    typed = {str(ids["Credit card"]): card, str(ids["Emergency fund"]): fund}
    done = await offered.accept(A, "Mara", words, changed=typed)
    assert done.status_code == 200, done.text
    return uuid.UUID(done.json()["accepted"]["decision_id"])


async def _dream(
    offered: Offered,
    make_settings: MakeSettings,
    script: dict[str, Any],
    session: str = "Session 4",
) -> tuple[DreamReport, ScriptedBackend]:
    [(session_id,)] = await offered.rows("SELECT id FROM session WHERE title = :t", t=session)
    backend = ScriptedBackend(script)
    settings = make_settings(model_strong="kako-strong", model_fast="kako-fast")
    run_id = await end_session(offered.engine, session_id, datetime.now(UTC))
    return await run_dream(offered.engine, FakeMeko(), settings, backend, run_id), backend


async def test_a_change_becomes_a_rule_with_two_yeses(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with _offered(migrated, make_settings) as offered:
        decision = await _changed(offered, "15,050", "10,000", KEEP)
        report, backend = await _dream(offered, make_settings, _reads("r2", "from now on"))
        assert report.changes is not None
        [found] = report.changes.outcomes
        assert (found.status, found.rule, found.decision_id) == ("proposed", RULE, decision)
        assert found.proposal_id in report.proposed
        system = backend.requests[-1][2].messages[0].content
        assert f"- r2: {RULE}" in system  # code's own sentence, and their words beside it
        assert KEEP in system

        # What the Noticed screen reads: the rule, their full words, and what it costs.
        [shown] = [
            p
            for p in (await offered.api.get("/api/v1/proposals")).json()
            if p["id"] == str(found.proposal_id)
        ]
        assert (shown["kind"], shown["from_dreaming"]) == ("new_fact", True)
        assert shown["shown"] == f"House rule: {RULE}, from Dec 1, 2026"
        assert shown["change"]["rule"] == RULE
        said, worked = sorted(shown["evidence"], key=lambda e: str(e["kind"]))
        assert (said["kind"], said["quote"], said["said_by"]) == ("decision", KEEP, "Mara")
        assert (worked["ref"], worked["quote"]) == (
            change_ref(decision), "₱10,000.00 is the amount you said.",
        )  # fmt: skip
        price = (await offered.api.get(f"/api/v1/proposals/{shown['id']}/price")).json()
        assert price["words"] in shown["explanation"]
        assert "you changed plan v1 and said “from now on”" in shown["explanation"].lower()
        assert [(r["title"], r["without"], r["kept"], r["better"]) for r in price["rows"]] == [
            ("Everything paid and saved", "Mar 1, 2028", "Mar 1, 2028", None),
            ("Interest until then", "₱28,609.08", "₱33,566.42", False),
            ("Bad months that empty the savings", "12 of 30", "2 of 30", True),
        ]

        # A no rule at all for anyone else: no other proposal has a price.
        other = next(
            p["id"]
            for p in (await offered.api.get("/api/v1/proposals?status=all")).json()
            if p["kind"] == "decision"
        )
        assert (await offered.api.get(f"/api/v1/proposals/{other}/price")).status_code == 404

        # The first yes: a fact from dreaming, and an offer to share it.
        yes = {"proposal_ids": [shown["id"]], "person_id": str(offered.people["Mara"])}
        done = await offered.api.post("/api/v1/proposals/approve", json=yes)
        assert done.status_code == 200, done.text
        [fact] = await offered.rows(
            "SELECT id, value_money, valid_from, source_kind, source_ref FROM fact "
            "WHERE attribute = 'rule.at_least'"
        )
        assert tuple(fact)[1:] == (1_000_000, DEC_1, "dreaming", change_ref(decision))
        async with migrated.connect() as conn:
            assert await validate_household(conn, offered.household) == []
            assert (await read_dreams(conn, offered.household)).proposals == len(report.proposed)
        [share] = [
            p
            for p in (await offered.api.get("/api/v1/proposals")).json()
            if p["payload"].get("fact_id") == str(fact.id)
        ]
        assert share["kind"] == "promote"
        assert share["shown"].startswith(f"Share the house rule “{RULE}” with every agent")
        once = {"proposal_ids": [share["id"]], "person_id": str(offered.people["Jun"])}
        early = await offered.api.post("/api/v1/proposals/approve", json=once)
        assert early.status_code == 409  # the second yes says it can't be undone
        twice = await offered.api.post(
            "/api/v1/proposals/approve", json={**once, "confirm_promotion": True}
        )
        assert twice.status_code == 200, twice.text
        meko = FakeMeko()
        await keep_up(migrated, meko, offered.household, now=datetime.now(UTC))
        assert [m.text for m in meko.promoted.values() if "house rule" in m.text] == [
            "In the Villanueva household, from Dec 1, 2026, this house rule holds for every plan: "
            f"{RULE}."
        ]

        # It is read once: another session's end asks no model about the same change.
        nothing, silent = await _dream(offered, make_settings, {}, "Session 3")
        assert (nothing.changes, silent.keys()) == (None, [])


@pytest.mark.parametrize("answer", ["this_time", "cant_tell"])
async def test_words_that_ask_for_no_rule_propose_none(
    migrated: AsyncEngine, make_settings: MakeSettings, answer: str
) -> None:
    async with _offered(migrated, make_settings) as offered:
        await _changed(offered, "15,050", "10,000", "The roof leaks this month, so keep some cash.")
        script = _reads(answer, "The roof leaks this month" if answer == "this_time" else "")
        report, _ = await _dream(offered, make_settings, script)
        assert report.changes is not None
        assert [o.status for o in report.changes.outcomes] == [answer]
        rules = "SELECT 1 FROM proposal WHERE payload->>'attribute' LIKE 'rule.%'"
        assert await offered.rows(rules) == []


async def test_a_reader_that_fails_is_asked_again_by_the_next_run(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with _offered(migrated, make_settings) as offered:
        await _changed(offered, "15,050", "10,000", KEEP)
        broken = {**_reads("r2"), "change:s4:t2/change/1": ModelError("no answer")}
        report, _ = await _dream(offered, make_settings, broken)
        assert report.status == "done"  # what the session said is not lost with it
        assert report.changes is not None
        assert (report.changes.read, bool(report.changes.error)) == ((), True)
        later, _ = await _dream(offered, make_settings, _reads("r2", "from now on"), "Session 3")
        assert later.changes is not None
        assert [o.status for o in later.changes.outcomes] == ["proposed"]


async def test_only_a_rule_the_change_could_stand_for_is_ever_written(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with _offered(migrated, make_settings) as offered:
        decision = await _changed(offered, "15,050", "10,000", KEEP)
        ids = await _things(offered)
        words = Evidence("decision", str(decision), KEEP, offered.people["Mara"])

        async def write(
            attribute: str, thing: str | None, pesos: int, *evidence: Evidence
        ) -> uuid.UUID:
            async with migrated.begin() as conn:
                done = await propose(
                    conn,
                    household_id=offered.household,
                    kind="new_fact",
                    payload=fact_payload(
                        entity_id=ids[thing] if thing else None,
                        attribute_key=attribute,
                        value=pesos * 100,
                        valid_from=DEC_1,
                    ),
                    explanation="A rule",
                    idempotency_key=f"test|fact|{uuid.uuid4()}",
                    evidence=evidence,
                    today=DEC_1,
                    created_at=datetime.now(UTC),
                )
            return done.proposal_id

        def worked(pesos: int, ref: str = change_ref(decision)) -> Evidence:
            return Evidence(WORKED_OUT, ref, f"₱{pesos:,}.00 is the amount you said.")

        fund = "Emergency fund"
        with pytest.raises(ProposalError, match="comes from one change"):
            await write("rule.at_least", fund, 10_000, words)
        with pytest.raises(ProposalError, match="comes from one change"):
            await write(
                "rule.at_least", fund, 10_000, words, worked(10_000, change_ref(uuid.uuid4()))
            )
        # An amount nobody said, another thing, and a rule Kako's own plan already kept.
        for attribute, thing, pesos in (
            ("rule.at_least", fund, 12_000),
            ("rule.at_least", "Credit card", 10_000),
            ("rule.fund_first", None, 10_000),
        ):
            with pytest.raises(ProposalError, match="doesn't ask for this rule"):
                await write(attribute, thing, pesos, words, worked(pesos))
        # A decision that changed nothing is no change to a plan.
        [(plain,)] = await offered.rows(
            "SELECT d.id FROM decision d JOIN session s ON s.id = d.session_id "
            "WHERE s.title = 'Session 1'"
        )
        with pytest.raises(ProposalError, match="isn't a plan this household changed"):
            await write(
                "rule.at_least", fund, 10_000,
                Evidence("decision", str(plain), KEEP), worked(10_000, change_ref(plain)),
            )  # fmt: skip

        # The one it does ask for is checked again at the yes.
        mine = await write("rule.at_least", fund, 10_000, words, worked(10_000))
        async with migrated.begin() as conn:
            [done] = await approve(conn, [mine], person_id=offered.people["Mara"])
        assert done.written[0].table == "fact"


async def _changed_again(
    offered: Offered, card: int, fund: int, words: str, option: str = A
) -> uuid.UUID:
    """The day after, a later plan with the same options, changed by Jun: its decision."""
    async with offered.engine.begin() as conn:
        await conn.execute(text("UPDATE household SET as_of_date = '2026-12-02'"))
    known_at = datetime.now(UTC)
    plan = await _another_plan(offered, known_at=known_at)
    ids = await _things(offered)
    async with offered.engine.begin() as conn:  # that plan's run saw what the household holds now
        on = await conn.scalar(
            text(
                "SELECT r.as_of_date FROM calc_run r JOIN plan p ON p.calc_run_id = r.id "
                "WHERE p.id = :p"
            ),
            {"p": plan},
        )
        seen = await snapshot(conn, offered.household, on, known_at)
        await conn.execute(
            text(
                "UPDATE calc_run SET snapshot_hash = :hash "
                "WHERE id = (SELECT calc_run_id FROM plan WHERE id = :p)"
            ),
            {"hash": seen.hash, "p": plan},
        )
    async with offered.engine.begin() as conn:
        done = await accept_option(
            conn,
            household_id=offered.household,
            plan_id=plan,
            option=option,
            person_id=offered.people["Jun"],
            words=words,
            now=datetime.now(UTC),
            changed={ids["Credit card"]: card * 100, ids["Emergency fund"]: fund * 100},
        )
    return done.accepted.decision_id


@pytest.mark.parametrize("option", [A, B])  # B keeps their rule, and the looser one with it
async def test_a_new_amount_takes_the_place_of_the_rule_they_keep(
    migrated: AsyncEngine, make_settings: MakeSettings, option: str
) -> None:
    async with _offered(migrated, make_settings) as offered:
        first = await _changed(offered, "15,050", "10,000", KEEP)
        report, _ = await _dream(offered, make_settings, _reads("r2", "from now on"))
        assert report.changes is not None
        [rule] = [o.proposal_id for o in report.changes.outcomes if o.proposal_id]
        async with migrated.begin() as conn:
            await approve(conn, [rule], person_id=offered.people["Mara"])
        words = "₱4,000 a month is enough for it."
        second = await _changed_again(offered, 21_050, 4_000, words, option)

        fund = (await _things(offered))["Emergency fund"]
        async with migrated.begin() as conn:
            now = datetime.now(UTC)
            plan = await read_changed_plan(conn, offered.household, first)
            same = Heard("rule", HouseRule("at_least", 10_000_00, fund), "from now on")
            again = await propose_rule(conn, offered.household, plan, same, "", on=DEC_1, now=now)
            assert (again.status, again.reason) == ("already", "the household keeps it")

            # Read on the day the first rule started: the new one starts the day after, so that
            # a yes can write it.
            plan = await read_changed_plan(conn, offered.household, second)
            assert plan.change.held == (HouseRule("at_least", 10_000_00, fund),)
            less = Heard("rule", HouseRule("at_least", 4_000_00, fund), "₱4,000 a month")
            done = await propose_rule(conn, offered.household, plan, less, "", on=DEC_1, now=now)
            assert done.status == "proposed", done.reason
            assert done.proposal_id is not None
            await approve(conn, [done.proposal_id], person_id=offered.people["Jun"])
        rows = await offered.rows(
            "SELECT value_money, status, valid_from FROM fact WHERE attribute = 'rule.at_least' "
            "ORDER BY valid_from"
        )
        assert [tuple(r) for r in rows] == [
            (10_000_00, "replaced", DEC_1),
            (4_000_00, "active", date(2026, 12, 2)),
        ]

        # When they say the rule no longer holds, the amount before it doesn't come back.
        [(active,)] = await offered.rows(
            "SELECT id FROM fact WHERE attribute = 'rule.at_least' AND status = 'active'"
        )
        async with migrated.begin() as conn:
            now = datetime.now(UTC)
            done = await propose(
                conn,
                household_id=offered.household,
                kind="retract_fact",
                payload=retract_payload(active, BROKE_IT),
                explanation="Does it still hold?",
                idempotency_key=f"test|retract|{active}",
                evidence=[Evidence("decision", str(second), words, offered.people["Jun"])],
                today=date(2026, 12, 2),
                created_at=now,
            )
            await approve(conn, [done.proposal_id], person_id=offered.people["Jun"])
            assert await validate_household(conn, offered.household) == []
        left = await offered.rows(
            "SELECT status, count(*) FROM fact WHERE attribute = 'rule.at_least' GROUP BY 1"
        )
        assert [tuple(r) for r in left] == [("retracted", 2)]


async def test_one_question_at_a_time_about_a_rule(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    """A new amount closes the question whether the rule still holds, and none is asked while the
    new amount waits: a yes to one would leave the other impossible to answer."""
    async with _offered(migrated, make_settings) as offered:
        await _changed(offered, "15,050", "10,000", KEEP)
        report, _ = await _dream(offered, make_settings, _reads("r2", "from now on"))
        assert report.changes is not None
        [rule] = [o.proposal_id for o in report.changes.outcomes if o.proposal_id]
        async with migrated.begin() as conn:
            await approve(conn, [rule], person_id=offered.people["Mara"])
        change = await _changed_again(offered, 21_050, 4_000, "₱4,000 a month is enough for it.", B)
        fund = (await _things(offered))["Emergency fund"]
        on = date(2026, 12, 2)
        async with migrated.begin() as conn:
            now = datetime.now(UTC)
            plan = await read_changed_plan(conn, offered.household, change)
            unclear = Heard("cant_tell")
            [doubt] = await doubt_rules(conn, offered.household, plan, unclear, on=on, now=now)
            assert doubt.status == "doubted"
            less = Heard("rule", HouseRule("at_least", 4_000_00, fund), "₱4,000 a month")
            new = await propose_rule(conn, offered.household, plan, less, "", on=on, now=now)
            assert (new.status, new.proposal_id is None) == ("proposed", False)
            assert await doubt_rules(conn, offered.household, plan, unclear, on=on, now=now) == []
            assert new.proposal_id is not None
            await reject(conn, [new.proposal_id], person_id=offered.people["Jun"])
        states = await offered.rows(
            "SELECT status FROM proposal WHERE id = :p", p=doubt.proposal_id
        )
        assert [tuple(r) for r in states] == [("expired",)]

        # They said no to the new amount, so the question can come back, until it is answered.
        async with migrated.begin() as conn:
            now = datetime.now(UTC)
            [later] = await doubt_rules(conn, offered.household, plan, unclear, on=on, now=now)
            assert (later.status, later.proposal_id is None) == ("doubted", False)
            assert later.proposal_id is not None
            await reject(conn, [later.proposal_id], person_id=offered.people["Jun"])
            assert await doubt_rules(conn, offered.household, plan, unclear, on=on, now=now) == []


async def test_a_change_nobody_can_read_never_hides_a_newer_one(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with _offered(migrated, make_settings) as offered:
        first = await _changed(offered, "15,050", "10,000", KEEP)
        second = await _changed_again(offered, 21_050, 4_000, "The card worries us this month.")
        neither = again("unrelated", "unrelated", key="habits:2026-11-20")  # their habit
        script = {**_reads("this_time", "this month"), **neither}
        # Both plans come from the same turn here, so the first asked for gets no answer at all.
        key = "change:s4:t2/change/1"
        script[key] = [says("I can't tell."), script[key]]
        script["change:s4:t2/change/2"] = says("I can't tell.")
        report, _ = await _dream(offered, make_settings, script)
        assert report.changes is not None
        assert (report.changes.read, report.changes.error) == ((first, second), None)
        assert [(o.decision_id, o.status) for o in report.changes.outcomes] == [
            (first, "unreadable"),
            (second, "this_time"),
        ]
        # It is never read after the newer one, whose words are the ones that count.
        later, _ = await _dream(offered, make_settings, {}, "Session 3")
        assert later.changes is None


async def test_breaking_their_own_rule_asks_once_whether_it_still_holds(
    migrated: AsyncEngine, make_settings: MakeSettings
) -> None:
    async with _offered(migrated, make_settings) as offered:
        await _changed(offered, "15,050", "10,000", KEEP)
        report, _ = await _dream(offered, make_settings, _reads("r2", "from now on"))
        assert report.changes is not None
        [rule] = [o.proposal_id for o in report.changes.outcomes if o.proposal_id]
        async with migrated.begin() as conn:
            await approve(conn, [rule], person_id=offered.people["Mara"])

        # The next plan offers all of it on the card; they put ₱4,000 in the fund, under their rule.
        await _changed_again(offered, 21_050, 4_000, "The card is what worries us now.")
        neither = again("unrelated", "unrelated", key="habits:2026-10-18")  # their habit
        script = {**_reads("cant_tell"), **neither}
        later, _ = await _dream(offered, make_settings, script, "Session 3")
        assert later.changes is not None
        assert [(o.status, o.rule) for o in later.changes.outcomes] == [
            ("cant_tell", ""),
            ("doubted", RULE),
        ]
        doubt = later.changes.outcomes[1].proposal_id
        [shown] = [
            p for p in (await offered.api.get("/api/v1/proposals")).json() if p["id"] == str(doubt)
        ]
        assert (shown["kind"], shown["change"]["rule"]) == ("retract_fact", RULE)
        assert shown["evidence"][0]["quote"] == "The card is what worries us now."
        async with migrated.begin() as conn:
            assert doubt is not None
            await approve(conn, [doubt], person_id=offered.people["Jun"])
        assert (
            await offered.rows(
                "SELECT 1 FROM fact WHERE attribute LIKE 'rule.%' AND status = 'active'"
            )
            == []
        )
