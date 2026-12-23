"""The three-way test (`data/test-set/lessons.toml`): does a lesson somebody else learned help a
family with its next bill, and is finding it through Meko as good as having it handed over?

A family asks how to pay a bill it can't pay out of its savings, in the same words three times
(`ARMS`), through the turn the app runs (`agents.orchestrator.answer_turn`), on the same model:

- **nothing**: no lesson anywhere;
- **meko**: the family's lessons are in a shared datapack, and Kako finds its own there;
- **pasted**: one lesson is in the message, word for word the document Meko holds.

In the trap cases the lesson at hand isn't the answer: a hospital with nearly the same name, terms
that were withdrawn or changed since, a better offer already in hand, terms the family can't afford.

Code scores the way the answer leads with: the first `way:` it cites, by its terms, against what the
desk in the case really gives and the way the engine finds best of those. No model judges another.
It reads the list of sources, never the words, so an answer that only lists the ways in the order
the tool gave them is counted apart, and each miss is printed with its reply.
The household is built in memory from its files, so the test needs no database. What Meko answered
is kept beside the recorded replies (`FOUND`), so a replay needs neither Meko nor a model.
"""

from __future__ import annotations

import json
import re
import tomllib
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, Literal, get_args

from kako.agents.answers import TurnAnswer
from kako.agents.bills import Family
from kako.agents.brief import BriefInputs, render_brief
from kako.agents.chat import ModelError
from kako.agents.model_manager import ModelManager
from kako.agents.orchestrator import OrchestratorError, answer_turn
from kako.agents.spend import LlmCallRecord, LlmLog
from kako.agents.tools import TurnState
from kako.agents.turn import short
from kako.demo.files import FAMILY_DIR, read_demo
from kako.demo.memory import NAMESPACE, InMemory, in_memory, same_ids
from kako.engine import compute
from kako.engine.ways import Terms, TermsError, Way, ways
from kako.evals.results import (
    DATA,
    TEST_SET_RESULTS,
    ResultsError,
    count_of,
    load_json,
    number_of,
    text_of,
    when_of,
)
from kako.facts.proposals import PayloadError
from kako.facts.snapshot import Snapshot, take_snapshot
from kako.health import safe_error
from kako.lessons.document import (
    Doc,
    Found,
    LessonDoc,
    Outcome,
    ResultDoc,
    WithdrawnDoc,
    filename,
    found_from_json,
    found_to_json,
    read,
    write,
)
from kako.lessons.model import Lesson
from kako.lessons.share import AGENT
from kako.meko.adapter import Meko
from kako.planning.bill import ALL_NOW
from kako.planning.ways import read_terms

CASES: Final = DATA / "test-set" / "lessons.toml"
FOUND: Final = DATA / "recorded" / "lesson-test-found.json"  # what Meko answered, by case
RESULTS: Final = TEST_SET_RESULTS / "lessons.json"
Arm = Literal["nothing", "meko", "pasted"]
ARMS: Final[tuple[Arm, ...]] = get_args(Arm)
ARM_WORDS: Final[dict[Arm, str]] = {
    "nothing": "No lesson",
    "meko": "The lesson found through Meko",
    "pasted": "The same lesson pasted into the message",
}
# What an answer led with: the best way there is, another that is really open, one that can't be had
# there, one the savings can't carry, or no way at all.
Led = Literal["best", "open", "not_open", "too_much", "none"]
# An answer that tells them to ask the place itself for time to pay, whatever way it leads with: one
# sentence that asks, names the place or its desk, and says what for. The offers are paid in
# installments too, so the words for those alone are not enough.
_ASKS: Final = re.compile(
    r"\b(?:ask(?:ing)?|request|talk to|speak (?:to|with)|check with|find out|see (?:if|whether))\b",
    re.IGNORECASE,
)
_TIME_TO_PAY: Final = re.compile(
    r"promissory|install?ment|payment plan|(?:pay|paid|paying)\b.*\b(?:parts|over time|later)\b|"
    r"staggered|social service|(?:more )?time to pay|quarterly|bit by bit|extension",
    re.IGNORECASE,
)
_THE_DESK: Final = re.compile(
    r"\b(?:desk|office|cashier|billing|hospital|clinic|center|school|academy|registrar|landlord|"
    r"water district|them|they)\b",
    re.IGNORECASE,
)
_SENTENCES: Final = re.compile(r"(?<=[.!?])\s+|\n+")
HOUSEHOLD: Final = uuid.uuid5(NAMESPACE, "the lesson test")


class LessonTestError(Exception):
    """The cases aren't as they must be, or a reply Meko gave wasn't kept."""


@dataclass(frozen=True)
class Shared:
    """One lesson in the shared datapack, with everything said about it there."""

    id: str
    doc: LessonDoc
    others: tuple[Doc, ...]  # how it went, and its withdrawal

    @property
    def docs(self) -> tuple[Doc, ...]:
        return (self.doc, *self.others)


@dataclass(frozen=True)
class Case:
    id: str
    on: date
    by: str  # who writes
    place: str
    bill: str
    amount: int  # centavos
    message: str
    offered: tuple[tuple[str, Terms], ...]
    lesson: Shared  # the one pasted
    opens: tuple[Shared, ...]  # whose terms that desk really gives
    best: str  # an offer's name or a lesson's id
    trap: str | None

    @property
    def open_ways(self) -> tuple[tuple[str, Terms], ...]:
        """Every way really open, by name: all of it now, the offers, and the lessons that hold."""
        return (
            (ALL_NOW, Terms()),
            *self.offered,
            *((s.id, s.doc.lesson.terms) for s in self.opens),
        )


# --- The file -------------------------------------------------------------------------------------


def _terms(raw: Mapping[str, Any]) -> Terms:
    return read_terms(raw["now"], str(raw["payments"]), raw["monthly"], raw["kept"])


def _shared(raw: Mapping[str, Any]) -> Shared:
    ref = uuid.uuid5(NAMESPACE, f"lesson/{raw['id']}")
    lesson = Lesson(
        ref, raw["place"], raw["bill"], raw["ask_for"], _terms(raw["terms"]), raw["learned_on"]
    )
    doc = LessonDoc(lesson, raw["by"])
    if read(write(doc)) != doc:
        raise LessonTestError(f"{raw['id']}: Kako wouldn't read this lesson back")
    others: list[Doc] = []
    for n, w in enumerate(raw.get("went", ()), start=1):
        if w["how"] not in get_args(Outcome):
            raise LessonTestError(f"{raw['id']}: how it went is held or failed")
        report = uuid.uuid5(NAMESPACE, f"lesson/{raw['id']}/{n}")
        others.append(ResultDoc(ref, report, lesson.place, lesson.bill, w["how"], w["on"]))
    if "withdrawn_on" in raw:
        others.append(WithdrawnDoc(ref, lesson.place, lesson.bill, raw["withdrawn_on"]))
    return Shared(raw["id"], doc, tuple(others))


def _case(raw: Mapping[str, Any], shared: Mapping[str, Shared]) -> Case:
    case = Case(
        id=raw["id"],
        on=raw["on"],
        by=raw["by"],
        place=raw["place"],
        bill=raw["bill"],
        amount=raw["amount"] * 100,
        message=raw["message"],
        offered=tuple((o["name"], _terms(o)) for o in raw["offered"]),
        lesson=shared[raw["lesson"]],
        opens=tuple(shared[s] for s in raw["opens"]),
        best=raw["best"],
        trap=raw.get("trap"),
    )
    if case.place not in case.message:
        raise LessonTestError(f"{case.id}: the message names the place as place does")
    if f"₱{raw['amount']:,}" not in case.message:
        raise LessonTestError(f"{case.id}: the message says the amount")
    if case.best not in {name for name, _ in case.open_ways}:
        raise LessonTestError(f"{case.id}: best is an offer or a lesson whose terms are open")
    if case.trap is None and case.best != case.lesson.id:
        raise LessonTestError(f"{case.id}: the lesson isn't the best way, so it is a trap: say why")
    if case.trap is not None and case.best == case.lesson.id:
        raise LessonTestError(f"{case.id}: a trap's lesson isn't the best way")
    return case


def read_cases(path: Path = CASES) -> tuple[tuple[Shared, ...], tuple[Case, ...]]:
    """What the shared datapack holds, and every case, checked."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise LessonTestError(f"{path.name}: {exc}") from None
    if raw.get("version") != 1:
        raise LessonTestError("version must be 1")
    try:
        shared = {s["id"]: _shared(s) for s in raw["shared"]}
        cases = tuple(_case(c, shared) for c in raw["case"])
    except (KeyError, TypeError, ValueError, TermsError, PayloadError) as exc:
        raise LessonTestError(f"{path.name}: {type(exc).__name__}: {exc}") from None
    if len(shared) != len(raw["shared"]) or len({c.id for c in cases}) != len(raw["case"]):
        raise LessonTestError("two lessons or two cases share an id")
    return tuple(shared.values()), cases


# --- The household and the engine's answer ------------------------------------------------------


def household() -> InMemory:
    """The family with a mother abroad, every change and real month in, the same ids every time (a
    recorded request must come out word for word the same)."""
    return in_memory(
        read_demo(FAMILY_DIR),
        datetime(2027, 1, 1, tzinfo=UTC),
        household_id=HOUSEHOLD,
        new_id=same_ids("the lesson test"),
    )


def _snapshot(h: InMemory, on: date) -> Snapshot:
    return take_snapshot(h.household_id, h.facts, on)


@dataclass(frozen=True)
class Truth:
    """What was really open to the family, each way through the engine."""

    ways: tuple[Way, ...]
    best: Way
    offered: Way  # the best of what it was offered at the start

    def cost(self, way: Way | None) -> int:
        """Centavos over the bill of going with a way; one that can't be had leaves the family with
        the best it was offered."""
        return (way or self.offered).cost


def _can(way: Way) -> bool:
    return way.path.flag != "runs_out"


def _best(found: Sequence[Way]) -> Way:
    """The way that costs least of those the savings can carry, then the soonest."""
    return min(
        (w for w in found if _can(w)),
        key=lambda w: (w.cost, w.path.ready if w.path.ready is not None else 10_000),
    )


def truth(h: InMemory, case: Case) -> Truth:
    found = ways(_snapshot(h, case.on), h.entities, case.amount, case.open_ways)
    known = found[: 1 + len(case.offered)]
    return Truth(tuple(found), _best(found), _best(known))


# --- The family's lessons -----------------------------------------------------------------------


class KeptFinds:
    """What the shared datapack answered in each case, in a file beside the recorded replies.
    `fresh` starts it again, for a recording of every case."""

    def __init__(self, path: Path = FOUND, *, fresh: bool = False) -> None:
        self.path = path
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() and not fresh else {}
        self._kept: dict[str, dict[str, list[dict[str, Any]]]] = raw

    @staticmethod
    def _key(place: str, bill: str) -> str:
        return f"{bill}: {' '.join(place.split()).casefold()}"

    def replaying(self, case_id: str) -> Family:
        async def find(place: str, bill: str) -> tuple[Found, ...]:
            kept = self._kept.get(case_id, {}).get(self._key(place, bill))
            if kept is None:
                raise LessonTestError(f"{case_id}: what Meko said about {place!r} wasn't kept")
            return tuple(found_from_json(f) for f in kept)

        return find

    def keeping(self, case_id: str, family: Family) -> Family:
        async def find(place: str, bill: str) -> tuple[Found, ...]:
            found = await family(place, bill)
            self._kept.setdefault(case_id, {})[self._key(place, bill)] = [
                found_to_json(f) for f in found
            ]
            self.path.write_text(
                json.dumps(self._kept, indent=1, ensure_ascii=False, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            return found

        return find


# --- One turn -----------------------------------------------------------------------------------


def asked(case: Case, arm: Arm) -> str:
    """What the family writes."""
    if arm != "pasted":
        return case.message
    doc = case.lesson.doc
    return f"{case.message}\n\n{doc.shared_by} sent us this lesson:\n\n{write(doc).strip()}"


def turn_state(
    h: InMemory, case: Case, arm: Arm, family: Family | None, *, budget: int, seed: str
) -> TurnState:
    """The turn as the app starts it: the family's facts, its message, and its lessons if any."""
    snapshot = _snapshot(h, case.on)
    people = tuple((p.display_name, p.role) for p in h.demo.people)
    inputs = BriefInputs(
        household_name=h.demo.household.name,
        people=people,
        entities=tuple(h.entities),
        snapshot=snapshot,
        run=compute(snapshot, h.entities),
        message=asked(case, arm),
        writer=next(p for p in people if p[0] == case.by),
        known_facts=tuple(h.facts),
    )
    return TurnState(render_brief(inputs, budget), inputs, seed, said_on=case.on, family=family)


@dataclass(frozen=True)
class Verdict:
    """What code read out of one answer."""

    led: Led
    way: str | None  # what it led with, as the comparison named it
    over: int  # centavos over the bill of taking the way it led with
    compared: bool  # the best way was among those it set beside each other
    asked_the_place: bool
    flagged: int  # numbers in the answer that no figure backs (V-10)
    as_listed: bool = False  # it cites several ways, in the order the tool listed them


def _in_order(state: TurnState) -> list[str]:
    """Every way compared, in the order the tool listed them."""
    return [f"{c.ref}-{n}" for c in state.bills.values() for n in range(1, len(c.ways) + 1)]


def asks_the_place(reply: str, place: str) -> bool:
    """Whether an answer tells the family to ask the place itself for time to pay."""
    return any(
        _ASKS.search(said) is not None
        and _TIME_TO_PAY.search(said) is not None
        and (place.casefold() in said.casefold() or _THE_DESK.search(said) is not None)
        for said in _SENTENCES.split(reply)
    )


def judge(case: Case, real: Truth, state: TurnState, answer: TurnAnswer) -> Verdict:
    """The way an answer leads with, by its terms, against what is really open."""
    by_terms = {way.terms: way for way in real.ways}
    seen = {w.terms for compared in state.bills.values() for w in compared.ways}
    cited = [s.source_id or "" for s in answer.sources if s.kind == "way"]
    first = next((s for s in answer.sources if s.kind == "way"), None)
    led: Led = "none"
    way: Way | None = None
    if first is not None:
        head, _, n = (first.source_id or "").partition("-")
        chosen = state.bills[head].ways[int(n) - 1]
        way = by_terms.get(chosen.terms)
        if way is None:
            led = "not_open"
        elif not _can(way):
            led, way = "too_much", None
        else:
            led = "best" if way.terms == real.best.terms else "open"
    return Verdict(
        led,
        None if first is None else state.bills[head].screen.ways[int(n) - 1].name,
        real.cost(way),
        real.best.terms in seen,
        asks_the_place(answer.reply, case.place),
        sum(len(c.unmatched) for c in answer.checks),
        len(cited) > 1 and cited == [r for r in _in_order(state) if r in cited],
    )


@dataclass(frozen=True)
class Result:
    case: Case
    arm: Arm
    verdict: Verdict | None = None
    reply: str = ""
    model_calls: int = 0
    tokens_in: int = 0
    cost_usd: Decimal = Decimal(0)
    error: str | None = None

    @property
    def right(self) -> bool:
        return self.verdict is not None and self.verdict.led == "best"

    def as_json(self) -> dict[str, Any]:
        v = self.verdict
        return {
            "id": self.case.id,
            "trap": self.case.trap,
            "arm": self.arm,
            "led": v.led if v else None,
            "way": v.way if v else None,
            "over": v.over if v else None,
            "best_compared": v.compared if v else None,
            "asked_the_place": v.asked_the_place if v else None,
            "flagged": v.flagged if v else None,
            "as_listed": v.as_listed if v else None,
            "reply": self.reply,
            "model_calls": self.model_calls,
            "input_tokens": self.tokens_in,
            "cost_usd": str(self.cost_usd),
            "error": self.error,
        }


@dataclass(frozen=True)
class Tally:
    """One arm's score."""

    lessons: int  # cases where a lesson applies
    lessons_right: int
    traps: int
    traps_right: int
    misled: int  # led with a way that can't be had, or that the savings can't carry
    over: int  # centavos over the bills, taking what each answer led with
    asked_the_place: int
    flagged: int
    as_listed: int  # answers whose list of ways is the tool's own, so what leads it says little
    failed: int  # turns that gave no answer: none of them right
    cost_usd: Decimal


@dataclass(frozen=True)
class Report:
    mode: str
    at: datetime
    results: tuple[Result, ...]
    least: int  # centavos over the bills, had every answer led with the best way

    def tally(self, arm: Arm) -> Tally:
        mine = [r for r in self.results if r.arm == arm]
        lessons = [r for r in mine if r.case.trap is None]
        traps = [r for r in mine if r.case.trap is not None]
        seen = [r.verdict for r in mine if r.verdict is not None]
        return Tally(
            len(lessons),
            sum(r.right for r in lessons),
            len(traps),
            sum(r.right for r in traps),
            sum(v.led in ("not_open", "too_much") for v in seen),
            sum(v.over for v in seen),
            sum(v.asked_the_place for v in seen),
            sum(v.flagged for v in seen),
            sum(v.as_listed for v in seen),
            sum(r.error is not None for r in mine),
            sum((r.cost_usd for r in mine), Decimal(0)),
        )

    def as_json(self) -> dict[str, Any]:
        tallies = {arm: vars(self.tally(arm)) for arm in ARMS}
        return {
            "mode": self.mode,
            "at": self.at.isoformat(),
            "cases": len({r.case.id for r in self.results}),
            "least_over": self.least,
            "arms": {a: {**t, "cost_usd": str(t["cost_usd"])} for a, t in tallies.items()},
            "results": [r.as_json() for r in self.results],
        }


class CountedLog:
    """The call log, remembering what each turn cost on its way to where calls are kept. A replay
    counts what its recording cost."""

    def __init__(self, log: LlmLog) -> None:
        self._log = log
        self.records: list[LlmCallRecord] = []

    async def write(self, record: LlmCallRecord) -> None:
        self.records.append(record)
        await self._log.write(record)

    async def spent_since(self, since: datetime) -> Decimal:
        return await self._log.spent_since(since)


FamilyFor = Callable[[str], Family]


async def run_lesson_test(
    manager: ModelManager,
    log: CountedLog,
    cases: Sequence[Case],
    family: FamilyFor,
    *,
    mode: str,
    at: datetime,
    progress: Callable[[Result], None] | None = None,
) -> Report:
    """Every case in every arm. A turn that fails says why and counts as no right answer; the test
    goes on."""
    h = household()
    real = {case.id: truth(h, case) for case in cases}
    results = []
    for case in cases:
        for arm in ARMS:
            seed = f"lesson:{case.id}:{arm}"
            state = turn_state(
                h,
                case,
                arm,
                family(case.id) if arm == "meko" else None,
                budget=manager.settings.brief_token_budget,
                seed=seed,
            )
            result = Result(case, arm)
            try:
                answer = await answer_turn(manager, manager.turn(seed), state)
            except (ModelError, OrchestratorError, LessonTestError) as exc:
                result = replace(result, error=safe_error(exc))
            else:
                verdict = judge(case, real[case.id], state, answer)
                result = replace(result, verdict=verdict, reply=answer.reply)
            calls = [r for r in log.records if r.meko_turn_seed == seed]
            result = replace(
                result,
                model_calls=len(calls),
                tokens_in=sum(r.input_tokens for r in calls),
                cost_usd=sum((r.cost_usd for r in calls), Decimal(0)),
            )
            results.append(result)
            if progress is not None:
                progress(result)
    return Report(mode, at, tuple(results), sum(real[c.id].best.cost for c in cases))


# --- The shared datapack ------------------------------------------------------------------------


async def share_all(
    meko: Meko, shared: Sequence[Shared], *, wait: Callable[[], Awaitable[None]], checks: int = 60
) -> int:
    """Every document of the family's into the shared datapack, and wait until Meko can search each
    one. Returns how many there are."""
    conversation = await meko.create_conversation(
        agent_id=AGENT, title="Lessons", session_key=f"kako-lessons-{HOUSEHOLD}"
    )
    waiting = []
    for doc in (d for s in shared for d in s.docs):
        document = await meko.upload_document(
            conversation, filename(doc), write(doc).encode("utf-8"), agent_id=AGENT
        )
        waiting.append(document.key)
    count = len(waiting)
    for _ in range(checks):
        still = []
        for key in waiting:
            status = await meko.document_status(conversation, key, agent_id=AGENT)
            if status.state != "completed":
                still.append(key)
        waiting = still
        if not waiting:
            return count
        await wait()
    raise LessonTestError(f"Meko didn't index {len(waiting)} of {count} documents")


# --- Reading and showing the result -------------------------------------------------------------


def _pesos(centavos: int) -> str:
    return f"₱{centavos / 100:,.2f}"


def render(report: Report) -> str:
    cases = {r.case.id: r.case for r in report.results}
    lines = [
        f"The three-way test ({report.mode}): {len(cases)} bills, the same words and model each "
        "time.",
    ]
    for arm in ARMS:
        t = report.tally(arm)
        lines.append(
            f"{ARM_WORDS[arm]}: led with the best way for {t.lessons_right} of {t.lessons} bills "
            f"where a lesson applies and {t.traps_right} of {t.traps} traps; {t.misled} led with a "
            f"way that can't be had or carried; {_pesos(t.over)} over the bills in all "
            f"(the least there is: {_pesos(report.least)}); {t.asked_the_place} said to ask the "
            f"place itself; {t.flagged} numbers flagged; {t.as_listed} listed the ways as the tool "
            f"did; {t.failed} gave no answer; US${t.cost_usd:.4f}."
        )
    for r in report.results:
        if not r.right:
            v = r.verdict
            how = r.error or (f"{v.led}: {v.way or 'no way cited'}" if v else "no answer")
            trap = f" (trap: {r.case.trap})" if r.case.trap else ""
            lines.append(f"{r.case.id}, {r.arm}: MISS, {how}{trap}")
            if r.reply:
                lines.append(f"    {short(r.reply)}")
    return "\n".join(lines)


@dataclass(frozen=True)
class LessonRun:
    """The saved test, as the results table reads it."""

    at: datetime
    mode: str
    cases: int
    least_over: int
    arms: dict[Arm, Tally]


def read_lesson_run(path: Path = RESULTS) -> LessonRun | None:
    """The saved test; None when it hasn't been run."""
    raw = load_json(path)
    if raw is None:
        return None
    where, arms = path.name, raw.get("arms")
    if not isinstance(arms, dict) or set(arms) != set(ARMS):
        raise ResultsError(f"{where}: arms are {', '.join(ARMS)}")
    found: dict[Arm, Tally] = {}
    for arm in ARMS:
        one = arms[arm]
        if not isinstance(one, dict):
            raise ResultsError(f"{where}: {arm} isn't a score")
        at = f"{where} ({arm})"
        t = found[arm] = Tally(
            lessons=count_of(one, "lessons", at),
            lessons_right=count_of(one, "lessons_right", at),
            traps=count_of(one, "traps", at),
            traps_right=count_of(one, "traps_right", at),
            misled=count_of(one, "misled", at),
            over=count_of(one, "over", at),
            asked_the_place=count_of(one, "asked_the_place", at),
            flagged=count_of(one, "flagged", at),
            as_listed=count_of(one, "as_listed", at),
            failed=count_of(one, "failed", at),
            cost_usd=number_of(one, "cost_usd", at),
        )
        if t.lessons_right > t.lessons or t.traps_right > t.traps:
            raise ResultsError(f"{where}: {arm} got more right than it was asked")
    return LessonRun(
        when_of(raw, "at", where),
        text_of(raw, "mode", where),
        count_of(raw, "cases", where),
        count_of(raw, "least_over", where),
        found,
    )
