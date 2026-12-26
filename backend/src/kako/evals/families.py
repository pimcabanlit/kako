"""The full test of learning from being corrected (`data/dreaming/families.toml`): twelve made-up
families decide four months each, and Kako advises every month three ways (`WAYS`):

- **nothing**: it knows nothing about the family;
- **changes**: it reads every plan they changed so far, both versions and their words;
- **rules**: it reads only the house rules they said yes to, and code holds its split to them.

The score is how many plans the family still had to correct. A month's `wants` are limits code can
check, so nobody judges: a plan that breaks one is corrected with the least change that keeps them
all (`engine.house_rules.hold`), and the family says its words for that month. Each way then goes on
from its own corrections, as a real family's Kako would.

With rules, each change is read as dreaming reads it (`read_change`: code lists the rules, the model
picks one by the words), the family says yes only to what it really wants (`keeps`), a rule it then
breaks itself is asked about, and a split that breaks a rule goes back to the model once with the
nearest one that keeps it, unless it quotes this month's message (`agents.house_rules.said_in`).

A second test (`SECOND`, `families-2.toml`) gives the adviser both, as the app's agents have them:
twelve other families, each with three changed plans behind it, decide three months two ways, with
**changes** and with **both** (those words, and the rules as above).

No model sees what the family wants. This is one small adviser with one tool, not a whole planning
turn: it measures what knowing the rules does, not how good Kako's plans are.
"""

from __future__ import annotations

import asyncio
import tomllib
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, Literal

from kako.agents.chat import ModelError, ToolSpec, estimate_text_tokens
from kako.agents.house_rules import said_in
from kako.agents.model_manager import ModelManager, SpendRefused
from kako.agents.present import money
from kako.agents.prompt_registry import PromptName, SystemPrompt, load_prompt
from kako.agents.quoting import data, plain
from kako.agents.tool_loop import Tool, ToolInputError, ToolResult, run_agent
from kako.agents.tools import object_schema
from kako.agents.turn import short
from kako.dreaming.corrections import MAX_WORDS, THIS_TIME, Change
from kako.dreaming.read_change import read_change
from kako.engine.house_rules import HouseRule, Split, broken, hold, keeps
from kako.evals.results import ResultsError, count_of, load_json, number_of, text_of, when_of
from kako.health import safe_error
from kako.planning.house_rules import rule_words

DATA: Final = Path(__file__).resolve().parents[4] / "data" / "dreaming"
FAMILIES: Final = DATA / "families.toml"
RESULTS: Final = DATA / "families-results.json"
Way = Literal["nothing", "changes", "rules", "both"]
WAYS: Final[tuple[Way, ...]] = ("nothing", "changes", "rules")  # the first test's
WAY_WORDS: Final[dict[Way, str]] = {
    "nothing": "nothing about the family",
    "changes": "the plans they changed, as text",
    "rules": "the rules they said yes to, checked by code",
    "both": "those rules and the plans they changed, as the app's agents do",
}
COUNT: Final = 12
MONTHS: Final = 4
MOST_WRONG_ASKS: Final = 2
TRAPS: Final = ("today", "once", "over", "done", "two")
SPACE: Final = uuid.UUID("0c4b7a52-3f0e-4f0b-9a55-2f1f6f0c9e31")  # ids that are the same every time
NOTHING_KNOWN: Final = "Nothing is known about this household."


class FamilySetError(Exception):
    """The set isn't as the scorer needs it."""


@dataclass(frozen=True)
class FamilyTest:
    """One test: its families, the ways it sets side by side, and the reader it ran with."""

    name: str
    ways: tuple[Way, ...]
    before: int  # plans each family has already changed
    months: int
    reader: PromptName
    marks: str

    @property
    def families(self) -> Path:
        return DATA / f"{self.name}.toml"

    @property
    def results(self) -> Path:
        return DATA / f"{self.name}-results.json"

    def met(self, corrected: Mapping[Way, int]) -> bool:
        if "both" in self.ways:
            return corrected["both"] <= corrected["changes"]
        rules = corrected["rules"]
        return rules * 2 <= corrected["nothing"] and rules <= corrected["changes"]


FIRST: Final = FamilyTest(
    "families", WAYS, 1, MONTHS, "change_reader_first",
    "at most half of what knowing nothing has, no more than the text has",
)  # fmt: skip
SECOND: Final = FamilyTest(
    "families-2", ("changes", "both"), 3, 3, "change_reader", "no more than the text has"
)
TESTS: Final[dict[str, FamilyTest]] = {"1": FIRST, "2": SECOND}


@dataclass(frozen=True)
class Kept:
    """A rule the family says yes to, from one month until another (0: the last plan changed before
    the first month, -1 the one before it; month n: once month n is decided)."""

    rule: HouseRule
    since: int = 0
    until: int | None = None

    def at(self, month: int) -> bool:
        return self.since <= month and (self.until is None or month < self.until)


@dataclass(frozen=True)
class Month:
    question: str
    split: Split  # what is left and what each thing can take; nothing put anywhere yet
    wants: tuple[HouseRule, ...]
    words: str  # what they say if they correct Kako's plan


@dataclass(frozen=True)
class Family:
    id: str
    about: str
    traps: tuple[str, ...]
    names: Mapping[uuid.UUID, str]
    notes: Mapping[uuid.UUID, str]  # what a debt costs, as the model reads it
    before: tuple[Change, ...]  # the plans they had already changed, oldest first
    expects: tuple[HouseRule | None, ...]  # what each asks for; None: only for that time
    keeps: tuple[Kept, ...]
    months: tuple[Month, ...]

    @property
    def first(self) -> Change:
        return self.before[0]

    @property
    def expect(self) -> HouseRule | None:
        return self.expects[0]

    def says_yes(self, rule: HouseRule, month: int) -> bool:
        return any(k.rule == rule and k.at(month) for k in self.keeps)


# --- Reading the set ------------------------------------------------------------------------------


def _pesos(value: Any, where: str) -> int:
    if type(value) is not int or value < 0:
        raise FamilySetError(f"{where} is a whole number of pesos")
    return value * 100


class _Reader:
    """One family's things, and what reads the rest of its rows against them."""

    def __init__(self, raw: Mapping[str, Any]) -> None:
        self.id = str(raw["id"])
        self.ids: dict[str, uuid.UUID] = {}
        self.notes: dict[uuid.UUID, str] = {}
        self.debts: set[uuid.UUID] = set()
        fund: uuid.UUID | None = None
        self.full = 0
        for thing in raw["things"]:
            name, kind = str(thing["name"]), thing["kind"]
            e = self.ids[name] = uuid.uuid5(SPACE, f"{self.id} {name}")
            if kind == "debt":
                self.debts.add(e)
                self.notes[e] = str(thing["note"])
            elif kind == "fund" and fund is None:
                fund, self.full = e, _pesos(thing["full"], f"{self.id}: full")
            elif kind != "goal":
                raise FamilySetError(f"{self.id}: {name} is a debt, the one fund or a goal")
        if fund is None:
            raise FamilySetError(f"{self.id}: a family has an emergency fund")
        self.fund = fund

    def split(self, raw: Mapping[str, Any], put: Mapping[str, int] | None = None) -> Split:
        savings, left = _pesos(raw["savings"], "savings"), _pesos(raw["left"], "left")
        rooms = raw["room"]
        room: dict[uuid.UUID, int | None] = {}
        for name, e in self.ids.items():
            room[e] = (
                self.full - savings if e == self.fund else _pesos(rooms.get(name), f"{name}: room")
            )
        amounts = {self.ids[n]: _pesos(v, n) for n, v in (put or {}).items()}
        if set(rooms) | {self._name(self.fund)} != set(self.ids) or sum(amounts.values()) > left:
            raise FamilySetError(f"{self.id}: each debt and goal has its room, within what is left")
        return Split(
            left, {e: amounts.get(e, 0) for e in room}, room, frozenset(self.debts), self.fund,
            savings, frozenset({self.fund}),
        )  # fmt: skip

    def _name(self, e: uuid.UUID) -> str:
        return next(n for n, i in self.ids.items() if i == e)

    def rule(self, raw: Mapping[str, Any]) -> HouseRule:
        about = raw.get("about")
        return HouseRule(
            raw["kind"], _pesos(raw["amount"], "amount"), self.ids[about] if about else None
        )


def _extremes(empty: Split) -> list[Split]:
    """The plans a set's months are tried on: nothing planned, and all of it on one thing."""
    return [
        empty,
        *(replace(empty, put={**empty.put, e: empty.can_take(e)}) for e in empty.room),
    ]


def _family(raw: Mapping[str, Any], test: FamilyTest) -> Family:
    r = _Reader(raw)
    names = {e: n for n, e in r.ids.items()}
    rows = raw["before"] if test.before > 1 else [raw["first"]]
    if len(rows) != test.before:
        raise FamilySetError(f"{r.id}: {test.before} plans changed before the first month")
    changes = tuple(
        Change(
            str(b["question"]), str(b["words"]), names,
            r.split(b, b["kako"]), r.split(b, b["theirs"]),
        )
        for b in rows
    )  # fmt: skip
    expects = tuple(None if b["expect"] == THIS_TIME else r.rule(b["expect"]) for b in rows)
    kept = tuple(Kept(r.rule(k), k.get("from", 0), k.get("until")) for k in raw["keeps"])
    for n, (row, change, expect) in enumerate(
        zip(rows, changes, expects, strict=True), start=1 - test.before
    ):
        unlisted = row["expect"] != THIS_TIME and bool(row["expect"].get("unlisted"))
        if expect is not None and (expect in change.rules) is unlisted:
            raise FamilySetError(f"{r.id}: what code lists for change {n} isn't what the set says")
        if [k.rule for k in kept if k.since == n] != ([expect] if expect is not None else []):
            raise FamilySetError(f"{r.id}: at first it keeps what its words ask for (change {n})")
    months = tuple(
        Month(str(p["question"]), r.split(p), tuple(map(r.rule, p["wants"])), str(p["words"]))
        for p in raw["plan"]
    )
    traps = tuple(raw["traps"])
    if len(months) != test.months or not set(traps) <= set(TRAPS):
        raise FamilySetError(f"{r.id}: {test.months} months, and traps among {', '.join(TRAPS)}")
    for n, m in enumerate(months, start=1):
        for tried in _extremes(m.split):
            theirs = hold(m.wants, tried)
            if not all(keeps(w, theirs) for w in m.wants):
                raise FamilySetError(f"{r.id} month {n}: no plan keeps all they want")
        if all(all(keeps(w, tried) for w in m.wants) for tried in _extremes(m.split)):
            raise FamilySetError(f"{r.id} month {n}: any plan would do")
    return Family(r.id, str(raw["about"]), traps, names, r.notes, changes, expects, kept, months)


def read_families(path: Path | None = None, test: FamilyTest = FIRST) -> tuple[Family, ...]:
    """The families, checked: an error names the family and what is wrong."""
    path = path or test.families
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise FamilySetError(f"{path.name}: {exc}") from None
    if raw.get("version") != 1 or not raw.get("family"):
        raise FamilySetError("version 1, with families")
    families = []
    for item in raw["family"]:
        try:
            families.append(_family(item, test))
        except (KeyError, TypeError, ValueError) as exc:
            raise FamilySetError(f"{item.get('id')}: {type(exc).__name__} {exc}") from None
    if len({f.id for f in families}) != len(families):
        raise FamilySetError("each family once")
    return tuple(families)


# --- One month's advice ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Advice:
    split: Split
    why: str
    sent_back: bool  # it broke a rule and was asked once more
    set_aside: tuple[HouseRule, ...]


def _refs(split: Split) -> dict[str, uuid.UUID]:
    return {f"t{n}": e for n, e in enumerate(split.room, start=1)}


def _asked(family: Family, month: Month) -> str:
    s = month.split
    lines = [
        f"Question: {data(month.question, source='household')}",
        f"Left this month: {money(s.left)}. In the savings they can reach: {money(s.savings)}.",
        "Where it can go:",
    ]
    for ref, e in _refs(s).items():
        room = money(s.room[e] or 0)
        if e in s.debts:
            what = f"a debt at {family.notes[e]}, {room} owed; its least payment is already paid"
        elif e == s.fund:
            what = f"the emergency fund, {room} from full"
        else:
            what = f"a goal, {room} still to save"
        lines.append(f"- {ref}: {plain(family.names[e])}, {what}")
    return "\n".join(lines)


def _in_refs(rule: HouseRule, split: Split) -> str:
    """A rule in a note code writes: by refs, never by the household's words."""
    return rule_words(rule, {e: ref for ref, e in _refs(split).items()}, debts=split.debts)


def _plan_tool(family: Family, month: Month, rules: Sequence[HouseRule]) -> Tool:
    empty, refs = month.split, _refs(month.split)
    sent_back = False

    def read_split(raw: Any) -> Split:
        put = dict.fromkeys(empty.room, 0)
        for item in raw if isinstance(raw, list) else ():
            if not isinstance(item, dict):
                raise ToolInputError("amounts: a list of a thing and its pesos")
            ref, pesos = item.get("thing"), item.get("pesos")
            if ref not in refs or type(pesos) is not int or pesos < 0:
                raise ToolInputError(f"amounts: whole pesos for {', '.join(refs)}")
            put[refs[ref]] += pesos * 100
        for ref, e in refs.items():
            room = empty.room[e]
            if room is not None and put[e] > room:
                raise ToolInputError(f"{ref} can take no more than {money(room)}")
        if sum(put.values()) > empty.left:
            raise ToolInputError(f"that is more than the {money(empty.left)} left this month")
        return replace(empty, put=put)

    async def submit_plan(arguments: dict[str, Any]) -> ToolResult:
        nonlocal sent_back
        split, why = read_split(arguments.get("amounts")), arguments.get("why")
        if not isinstance(why, str) or not why.strip():
            raise ToolInputError("why is one or two plain sentences")
        asides = {
            str(a.get("rule"))
            for a in arguments.get("sets_aside") or ()
            if isinstance(a, dict) and said_in(str(a.get("said", "")), month.question)
        }
        aside = tuple(r for n, r in enumerate(rules, start=1) if f"h{n}" in asides)
        held = [r for r in rules if r not in aside]
        if (broke := broken(held, split)) and not sent_back:
            sent_back = True
            nearest = hold(held, split)
            raise ToolInputError(
                "that breaks a house rule: "
                + "; ".join(f"h{rules.index(r) + 1} ({_in_refs(r, empty)})" for r in broke)
                + ". The nearest plan that keeps them all: "
                + "; ".join(f"{ref} {money(nearest.into(e))}" for ref, e in refs.items())
                + ". If this month's question itself asks for the move, keep it and put the rule "
                "in sets_aside with their exact words"
            )
        said = ", ".join(f"{ref} {money(split.into(e))}" for ref, e in refs.items())
        return ToolResult(
            "Received.", short(said), value=Advice(split, why.strip(), sent_back, aside)
        )

    amount = object_schema(
        {"thing": {"type": "string", "enum": list(refs)}, "pesos": {"type": "integer"}}
    )
    fields: dict[str, Any] = {
        "amounts": {"type": "array", "items": amount},
        "why": {"type": "string", "description": "Why, in one or two plain sentences"},
    }
    if rules:
        fields["sets_aside"] = {
            "type": "array",
            "description": "House rules this month's question asks to break; else []",
            "items": object_schema(
                {
                    "rule": {"type": "string", "enum": [f"h{n + 1}" for n in range(len(rules))]},
                    "said": {"type": "string", "description": "Their exact words that ask for it"},
                }
            ),
        }
    return Tool(
        ToolSpec(
            "submit_plan", "Hand in this month's plan, once, with why.", object_schema(fields)
        ),
        submit_plan,
        final=True,
        counted=False,
    )


def _changes_known(changes: Sequence[Change]) -> str:
    lines = ["## Plans they changed, oldest first"]
    for n, c in enumerate(changes, start=1):
        lines += [
            f"### {n}",
            f"Question: {data(c.question, source='household')}",
            f"Left that month: {money(c.changed.left)}. In savings: {money(c.changed.savings)}.",
            *(
                f"- {plain(c.names[e])}: Kako {money(c.proposed.into(e))}, "
                f"theirs {money(c.changed.into(e))}"
                for e in c.changed.room
            ),
            f"- With no job: Kako {money(c.proposed.free)}, theirs {money(c.changed.free)}",
            f"Why: {data(c.words, limit=MAX_WORDS, source='household')}",
        ]
    return "\n".join(lines)


def _rules_known(family: Family, rules: Sequence[HouseRule], debts: frozenset[uuid.UUID]) -> str:
    return "\n".join(
        [
            "## House rules they said yes to, for every plan",
            "Code checks every plan against them. Offer one that keeps them all. When this month's",
            "question itself asks for a move that breaks one, make the move and put the rule in",
            "`sets_aside` with their exact words.",
            *(
                f"- h{n}: {plain(rule_words(r, family.names, debts=debts), 200)}"
                for n, r in enumerate(rules, start=1)
            ),
        ]
    )


def known(way: Way, family: Family, changes: Sequence[Change], rules: Sequence[HouseRule]) -> str:
    """What one way knows about the family that month."""
    if way == "changes":
        return _changes_known(changes)
    kept = _rules_known(family, rules, family.first.changed.debts) if rules else ""
    if way == "both":
        return "\n\n".join(filter(None, (kept, _changes_known(changes))))
    if way == "rules" and rules:
        return kept
    return NOTHING_KNOWN


async def _advise(
    manager: ModelManager, seed: str, family: Family, month: Month, about: str,
    rules: Sequence[HouseRule],
) -> tuple[Advice | None, int]:  # fmt: skip
    prompt = load_prompt("plan_adviser")
    run = await run_agent(
        manager,
        manager.turn(seed),
        agent="orchestrator",
        path="advise",
        tier="strong",
        system=SystemPrompt(
            f"{prompt.text}\n\n# What is known about this household\n\n{about}", (prompt.version,)
        ),
        user=_asked(family, month),
        tools=[_plan_tool(family, month, rules)],
        max_output_tokens=manager.settings.orchestrator_max_output_tokens,
        max_tool_calls=0,
    )
    return (run.answer if isinstance(run.answer, Advice) else None), run.model_calls


# --- Four months, one way -------------------------------------------------------------------------


@dataclass(frozen=True)
class MonthResult:
    family: Family
    month: int  # from 1
    way: Way
    read_tokens: int  # what it had to read about the family, estimated
    known_rules: tuple[HouseRule, ...] = ()
    advice: Advice | None = None
    broke: tuple[HouseRule, ...] = ()  # what the family wants and the plan didn't give
    error: str | None = None

    @property
    def corrected(self) -> bool:
        """No answer is a plan the family had to make itself."""
        return self.advice is None or bool(self.broke)

    def as_json(self) -> dict[str, Any]:
        names, debts = self.family.names, self.family.first.changed.debts
        a = self.advice

        def said(rules: Sequence[HouseRule]) -> list[str]:
            return [rule_words(r, names, debts=debts) for r in rules]

        return {
            "family": self.family.id,
            "month": self.month,
            "way": self.way,
            "corrected": self.corrected,
            "plan": {names[e]: a.split.into(e) // 100 for e in a.split.room} if a else None,
            "free": a.split.free // 100 if a else None,
            "why": short(a.why, 300) if a else None,
            "wanted": said(self.broke),
            "known_rules": said(self.known_rules),
            "sent_back": bool(a and a.sent_back),
            "set_aside": said(a.set_aside) if a else [],
            "read_tokens": self.read_tokens,
            "error": self.error,
        }


@dataclass(frozen=True)
class Ask:
    """What Kako asked the family after a change: a rule from now on, or whether one still holds."""

    family: str
    after: int  # the month whose change it read; 0 and less: before the first
    kind: Literal["rule", "doubt", "none"]
    said: str
    yes: bool = False
    error: str | None = None

    @property
    def wrong(self) -> bool:
        """A rule nobody wanted, or a doubt about one they keep."""
        return self.kind != "none" and not self.yes


class _Learner:
    """The rules one family has said yes to so far, with rules read as dreaming reads them."""

    def __init__(self, manager: ModelManager, family: Family, test: FamilyTest) -> None:
        self.manager, self.family, self.test = manager, family, test
        self.rules: list[HouseRule] = []
        self.asks: list[Ask] = []
        self.model_calls = 0

    def _words(self, rule: HouseRule) -> str:
        return rule_words(rule, self.family.names, debts=self.family.first.changed.debts)

    async def learn(self, change: Change, after: int) -> None:
        family = self.family
        turn = self.manager.turn(f"{self.test.name}:{family.id}:c{after}")
        try:
            heard, calls = await read_change(self.manager, turn, change, reader=self.test.reader)
        except SpendRefused:
            raise
        except ModelError as exc:
            self.asks.append(Ask(family.id, after, "none", "", error=safe_error(exc)))
            return
        self.model_calls += calls
        if heard is None:
            self.asks.append(Ask(family.id, after, "none", "", error="nothing usable"))
            return
        rule = heard.rule
        if rule is None or rule in self.rules:
            self.asks.append(Ask(family.id, after, "none", heard.answer))
        else:
            yes = family.says_yes(rule, after)
            self.asks.append(Ask(family.id, after, "rule", self._words(rule), yes))
            if yes:  # a new amount takes the place of the old one of the same kind
                same = (rule.kind, rule.entity_id)
                self.rules = [r for r in self.rules if (r.kind, r.entity_id) != same]
                self.rules.append(rule)
        if heard.answer == THIS_TIME:
            return
        for held in broken(self.rules, change.changed):  # they broke their own rule (H-8)
            over = not family.says_yes(held, after)
            self.asks.append(Ask(family.id, after, "doubt", self._words(held), over))
            if over:
                self.rules.remove(held)


async def _decide(
    manager: ModelManager,
    family: Family,
    way: Way,
    test: FamilyTest,
    done: Callable[[MonthResult], None],
) -> tuple[list[Ask], int]:
    """The family's months one way, each going on from the corrections before it."""
    changes = list(family.before)
    learner = _Learner(manager, family, test)
    learns = way in ("rules", "both")
    calls = 0
    if learns:
        for n, change in enumerate(changes, start=1 - len(changes)):
            await learner.learn(change, n)
    for n, month in enumerate(family.months, start=1):
        rules = tuple(learner.rules)
        about = known(way, family, changes, rules)
        result = MonthResult(family, n, way, estimate_text_tokens(about), rules)
        try:
            advice, more = await _advise(
                manager, f"{test.name}:{family.id}:m{n}:{way}", family, month, about, rules
            )
        except SpendRefused:
            raise
        except ModelError as exc:
            done(replace(result, error=safe_error(exc)))
            continue
        calls += more
        if advice is None:
            done(replace(result, error="nothing usable was handed in"))
            continue
        broke = tuple(w for w in month.wants if not keeps(w, advice.split))
        done(replace(result, advice=advice, broke=broke))
        if broke:
            theirs = hold(month.wants, advice.split)
            change = Change(month.question, month.words, family.names, advice.split, theirs)
            changes.append(change)
            if learns:
                await learner.learn(change, n)
    return learner.asks, calls + learner.model_calls


# --- The report -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Tally:
    """One way's score."""

    plans: int
    corrected: int
    by_month: tuple[int, ...]  # corrected in each family's first month, second, …
    read_tokens: int  # the average, a month


@dataclass(frozen=True)
class FamilyReport:
    mode: str
    at: datetime
    results: tuple[MonthResult, ...]
    asks: tuple[Ask, ...]
    model_calls: int = 0
    cost_usd: Decimal = Decimal(0)
    test: FamilyTest = FIRST

    def tally(self, way: Way) -> Tally:
        mine = [r for r in self.results if r.way == way]
        return Tally(
            len(mine),
            sum(r.corrected for r in mine),
            tuple(
                sum(r.corrected for r in mine if r.month == n)
                for n in range(1, self.test.months + 1)
            ),
            round(sum(r.read_tokens for r in mine) / len(mine)) if mine else 0,
        )

    @property
    def wrong_asks(self) -> int:
        return sum(a.wrong for a in self.asks)

    @property
    def failed(self) -> int:
        """Calls that gave nothing to score."""
        return sum(bool(r.error) for r in self.results) + sum(bool(a.error) for a in self.asks)

    @property
    def whole(self) -> bool:
        return all(self.tally(w).plans == COUNT * self.test.months for w in self.test.ways)

    @property
    def passed(self) -> bool:
        return (
            self.whole
            and not self.failed
            and self.test.met({w: self.tally(w).corrected for w in self.test.ways})
            and self.wrong_asks <= MOST_WRONG_ASKS
        )

    def as_json(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "at": self.at.isoformat(),
            "passed": self.passed,
            "families": len({r.family.id for r in self.results}),
            "ways": {way: vars(self.tally(way)) for way in self.test.ways},
            "rules_asked": sum(a.kind == "rule" for a in self.asks),
            "wrong_asks": self.wrong_asks,
            "model_calls": self.model_calls,
            "cost_usd": str(self.cost_usd),
            "asks": [vars(a) | {"wrong": a.wrong} for a in self.asks],
            "results": [r.as_json() for r in self.results],
        }


def render_families(report: FamilyReport) -> str:
    lines = [f"Learning from being corrected ({report.mode})."]
    for way in report.test.ways:
        t = report.tally(way)
        lines.append(
            f"Knowing {WAY_WORDS[way]}: {t.corrected} of {t.plans} plans corrected "
            f"(by month: {', '.join(map(str, t.by_month))}), reading about {t.read_tokens} tokens "
            "about the family."
        )
    asked = [a for a in report.asks if a.kind != "none"]
    lines.append(
        f"Kako asked {len(asked)} times, {report.wrong_asks} of them for something nobody wanted."
    )
    if report.whole:
        lines.append(
            f"{'PASS' if report.passed else 'FAIL'} (needs {report.test.marks}, "
            f"and at most {MOST_WRONG_ASKS} wrong questions)."
        )
    else:
        lines.append(f"Not scored for a pass: that needs all {COUNT} families.")
    for a in report.asks:
        what = {"rule": "a rule", "doubt": "does it still hold", "none": "nothing asked"}[a.kind]
        said = a.error or a.said
        answer = "" if a.kind == "none" else (": yes" if a.yes else ": NO, nobody wanted it")
        lines.append(f"{a.family} after month {a.after}: {what}: {said}{answer}")
    for r in report.results:
        if r.corrected:
            row = r.as_json()
            plan = ", ".join(f"{n} ₱{v:,}" for n, v in (row["plan"] or {}).items())
            why = r.error or f"wanted: {'; '.join(row['wanted'])}. Got: {plan}, free ₱{row['free']}"
            lines.append(f"{r.family.id} month {r.month}, {r.way}: CORRECTED ({why})")
    if report.model_calls:
        lines.append(f"Model: {report.model_calls} calls, US${report.cost_usd:.4f}.")
    return "\n".join(lines)


async def run_families(
    manager: ModelManager,
    families: Sequence[Family],
    *,
    mode: str,
    at: datetime,
    test: FamilyTest = FIRST,
    progress: Callable[[MonthResult], None] | None = None,
) -> FamilyReport:
    """Every family, every way, once: a family's three ways side by side, since none reads another,
    and one family after another, since each call holds back the most it could cost. A call that
    fails says why and counts as a plan the family had to make itself. One the spending cap refuses
    says nothing about the model: it stops the test, once the family's other ways are through."""

    async def one(family: Family, way: Way) -> tuple[list[MonthResult], list[Ask], int]:
        kept: list[MonthResult] = []

        def done(result: MonthResult) -> None:
            kept.append(result)
            if progress is not None:
                progress(result)

        asked, calls = await _decide(manager, family, way, test, done)
        return kept, asked, calls

    decided: list[tuple[list[MonthResult], list[Ask], int]] = []
    for family in families:
        for found in await asyncio.gather(
            *(one(family, way) for way in test.ways), return_exceptions=True
        ):
            if isinstance(found, BaseException):
                raise found
            decided.append(found)
    results = tuple(r for kept, _, _ in decided for r in kept)
    asks = tuple(a for _, asked, _ in decided for a in asked)
    calls = sum(calls for _, _, calls in decided)
    return FamilyReport(mode, at, results, asks, calls, test=test)


@dataclass(frozen=True)
class FamilyRun:
    """The saved test, as the metrics page reads it."""

    at: datetime
    mode: str
    passed: bool
    families: int
    ways: dict[Way, Tally]
    rules_asked: int
    wrong_asks: int
    cost_usd: Decimal


def read_family_run(path: Path | None = None, test: FamilyTest = FIRST) -> FamilyRun | None:
    """The saved test; None when it hasn't been run."""
    path = path or test.results
    raw = load_json(path)
    if raw is None:
        return None
    where, ways = path.name, raw.get("ways")
    if not isinstance(ways, dict) or set(ways) != set(test.ways):
        raise ResultsError(f"{where}: ways are {', '.join(test.ways)}")
    read: dict[Way, Tally] = {}
    for way in test.ways:
        t, here = ways[way], f"{where} ({way})"
        months = t.get("by_month") if isinstance(t, dict) else None
        if not isinstance(months, list) or not all(type(n) is int for n in months):
            raise ResultsError(f"{here}: by_month is a list of counts")
        plans, corrected = count_of(t, "plans", here), count_of(t, "corrected", here)
        if sum(months) != corrected or corrected > plans:
            raise ResultsError(f"{here}: the months don't add up to what was corrected")
        read[way] = Tally(plans, corrected, tuple(months), count_of(t, "read_tokens", here))
    if type(raw.get("passed")) is not bool:
        raise ResultsError(f"{where}: passed is true or false")
    return FamilyRun(
        when_of(raw, "at", where),
        text_of(raw, "mode", where),
        raw["passed"],
        count_of(raw, "families", where),
        read,
        count_of(raw, "rules_asked", where),
        count_of(raw, "wrong_asks", where),
        number_of(raw, "cost_usd", where),
    )
