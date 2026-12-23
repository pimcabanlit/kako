"""A bill to pay, asked about in a session (docs/architecture.md, "A bill in a session").

`compare_ways_to_pay` sets every way to pay one bill beside the others through the engine
(`planning/bill.py`): all of it now, what the household says it was offered, and what a lesson says
to ask for at that place. A lesson is one the household keeps or, when the family has a shared
datapack, one somebody else shared about the same place and kind of bill. That is where another
person's experience enters this household's conversation, so code keeps it on a short lead:

- the lesson is a typed rule the engine runs, never advice an agent repeats: what it would do is
  worked out on this household's own facts;
- its words (the place, what to ask for, who shared it) are quoted as data;
- one the household doesn't keep yet is marked so, and held for a person's yes with the turn
  (`Compared.found`, kept by `agents.ask`); one it said no to before isn't brought up again.

The amount, the place and every term come from the household's words: `said:` specs checked in code,
as in a what-if. The tool saves nothing. Choosing a way is the household's, on the bill screen.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final

from kako.agents.answers import Citation
from kako.agents.chat import ToolSpec
from kako.agents.present import day, money, months
from kako.agents.quoting import QUOTE_CHARS, data, plain
from kako.agents.scenarios import read_amount, read_percent, said_values
from kako.agents.tool_loop import Tool, ToolInputError, ToolResult
from kako.agents.turn import keep_in_order, short
from kako.engine import EngineInputError
from kako.engine.dates import add_months
from kako.engine.ways import TermsError, Way
from kako.facts.proposals import MAX_PLACE
from kako.facts.reading import scan
from kako.lessons.document import Found
from kako.lessons.kept import for_place
from kako.lessons.model import BILL_WORDS
from kako.meko.client import MekoError
from kako.planning.bill import (
    MAX_NAME,
    MAX_OFFERS,
    Bill,
    BillScreen,
    Offer,
    WayLine,
    bill_screen,
    offers_for,
)
from kako.planning.ways import read_terms

if TYPE_CHECKING:
    from kako.agents.tools import TurnState

# The family's shared lessons about a bill at a place: (place, kind of bill) in.
Family = Callable[[str, str], Awaitable[tuple[Found, ...]]]
MAX_BILLS: Final = 3  # comparisons a turn
AHEAD: Final = 24  # how many months ahead of the household's date a bill can be


@dataclass(frozen=True)
class TypedOffer:
    """One way the household was offered, in the words the bill screen's form takes."""

    name: str
    down: str
    months: str
    monthly: str
    kept: str


@dataclass(frozen=True)
class Compared:
    """One bill, each way to pay it, as the tool worked it out."""

    ref: str  # B1
    bill: Bill
    typed: tuple[TypedOffer, ...]
    screen: BillScreen
    offers: tuple[Offer, ...]
    ways: tuple[Way, ...]
    found: tuple[Found, ...]  # shared by somebody, and held for this household's yes

    def ref_of(self, n: int) -> str:
        return f"{self.ref}-{n + 1}"


def bills_apply(state: TurnState) -> bool:
    """Whether the turn has something to set the ways beside: a goal that waits, whose day each way
    moves, a lesson the household keeps, or a family that shares them."""
    return (
        state.family is not None
        or bool(state.inputs.lessons)
        or any(f.attribute == "goal.waits_for" for f in state.snapshot.facts)
    )


# --- Reading what the household said --------------------------------------------------------------


class Said:
    """The household's words this session, as values a tool's `said:` argument may be."""

    def __init__(self, words: Sequence[str]) -> None:
        self.words = [" ".join(w.split()).casefold() for w in words]
        self.amounts, self.percents, self.numbers, _ = said_values(words)
        for text in words:  # "over a year" and "2 years" are payments a month too
            self.numbers |= {
                t.value * 12 for t in scan(text) if t.pools == ("years",) and t.value is not None
            }

    def value(self, raw: Any, name: str) -> str | None:
        """What follows `said:`; None for `none`."""
        text = raw.strip() if isinstance(raw, str) else ""
        if text == "none":
            return None
        kind, _, value = text.partition(":")
        if kind != "said" or not value.strip():
            raise ToolInputError(f"{name} is none, or said:<value> as the household wrote it")
        return value.strip()

    def _refuse(self, value: str, name: str) -> ToolInputError:
        return ToolInputError(
            f"{name}: {short(value, 40)} isn't something the household wrote in this session. Ask "
            "them for it, or leave this way out"
        )

    def amount(self, raw: Any, name: str) -> int:
        value = self.value(raw, name)
        centavos = read_amount(value) if value is not None else None
        if value is None or centavos is None or centavos <= 0:
            raise ToolInputError(f"{name} is an amount, such as said:70000")
        if centavos not in self.amounts:
            raise self._refuse(value, name)
        return centavos

    def percent(self, raw: Any, name: str) -> str:
        value = self.value(raw, name)
        if value is None:
            return "0%"
        found = read_percent(value)
        if found is None:
            raise ToolInputError(f"{name} is a percentage, such as said:6%, or none")
        if found not in self.percents:
            raise self._refuse(value, name)
        return f"{(found * 100).normalize():f}%"

    def now(self, raw: Any) -> str:
        value = self.value(raw, "now")
        if value is None or read_percent(value) is not None:
            return self.percent(raw, "now")
        return money(self.amount(raw, "now"))

    def count(self, raw: Any, name: str, what: str = "months") -> int:
        value = self.value(raw, name)
        if value is None or not value.isdecimal():
            raise ToolInputError(f"{name} is how many {what}, such as said:6")
        if Decimal(value) not in self.numbers:
            raise self._refuse(value, name)
        return int(value)

    def payments(self, raw: Any) -> str:
        return str(self.count(raw, "payments", "monthly payments"))


def _place(state: TurnState, said: Said, raw: Any) -> str | None:
    if not isinstance(raw, str):
        raise ToolInputError('place must be a string: "" when the household named none')
    place = " ".join(raw.split())
    if not place:
        return None
    known = {k.lesson.place.casefold() for k in state.inputs.lessons}
    if len(place) > MAX_PLACE or not (
        place.casefold() in known or any(place.casefold() in w for w in said.words)
    ):
        raise ToolInputError(
            f"{short(place, 60)!r} isn't a place the household named: copy the name as they wrote "
            'it, or use ""'
        )
    return place


def _offers(said: Said, raw: Any) -> tuple[TypedOffer, ...]:
    if not isinstance(raw, list) or len(raw) > MAX_OFFERS:
        raise ToolInputError(f"offers must be a list of at most {MAX_OFFERS}")
    found = []
    for item in raw:
        if not isinstance(item, dict):
            raise ToolInputError("each offer is an object")
        name = item.get("name")
        if not isinstance(name, str) or not 1 <= len(" ".join(name.split())) <= MAX_NAME:
            raise ToolInputError(f"name each offer, in 1 to {MAX_NAME} characters")
        if any(c.isdigit() for c in name):  # the numbers are its terms, checked one by one
            raise ToolInputError(f"{short(name, 60)!r}: an offer's name has no numbers in it")
        found.append(
            TypedOffer(
                " ".join(name.split()),
                said.now(item.get("now")),
                said.payments(item.get("payments")),
                said.percent(item.get("monthly"), "monthly"),
                said.percent(item.get("kept"), "kept"),
            )
        )
    return tuple(found)


def _on(state: TurnState, raw: Any) -> date | None:
    if raw in (None, ""):
        return None
    try:
        on = date.fromisoformat(str(raw).strip())
    except ValueError:
        raise ToolInputError('on is a date written as "2027-01-12", or "" for today') from None
    today = state.snapshot.on
    if not today <= on <= add_months(today, AHEAD):
        raise ToolInputError(f"a bill is on {day(today)} or in the {AHEAD} months after it")
    return on


# --- What it found, in words ----------------------------------------------------------------------


def _name(offer: Offer) -> str:
    """A way's name as agents read it: people's own words quoted, whoever's they are."""
    if offer.lesson is not None or offer.found is not None:
        return data(offer.name, source="shared-lesson" if offer.found else "lesson")
    return data(offer.name, source="household")


def way_words(line: WayLine) -> str:
    """One way as a line of figures: what it asks for, what it costs and the day it brings."""
    if not line.doable:
        return f"can't be done: {line.when.why_not}"
    pays = f"{line.now} now"
    if line.payment is not None:
        pays += f", then {line.payment} a month for {line.months}"
    parts = [pays, "costs nothing over the bill" if line.free else f"costs {line.cost} over it"]
    if line.when.on is not None:
        parts.append(f"the goal on {day(line.when.on)}")
        if line.later:
            how = "later" if line.later > 0 else "sooner"
            parts[-1] += f", {months(abs(line.later))} {how} than with no bill"
    elif line.when.why_not:
        parts.append(f"no day for the goal: {line.when.why_not}")
    return "; ".join(parts)


@dataclass(frozen=True)
class Beside:
    """One way beside another: what it costs more, and how much later it brings the goal."""

    ref: str
    than: str
    more: int  # centavos, above 0
    later: int  # months, 0 or more


def beside(compared: Compared) -> list[Beside]:
    """Each way that can be done beside the best of them: the soonest, then the cheapest. Only what
    is worse is said, so every difference is one code worked out."""
    able = [
        (n, way)
        for n, (way, line) in enumerate(zip(compared.ways, compared.screen.ways, strict=True))
        if line.doable
    ]
    if len(able) < 2:
        return []
    last = 10_000
    best, first = min(
        able, key=lambda x: (last if x[1].path.ready is None else x[1].path.ready, x[1].cost)
    )
    found = []
    for n, way in able:
        if n == best:
            continue
        later = 0
        if way.path.ready is not None and first.path.ready is not None:
            later = way.path.ready - first.path.ready
        found.append(
            Beside(compared.ref_of(n), compared.ref_of(best), way.cost - first.cost, later)
        )
    return [b for b in found if b.more > 0 or b.later > 0]


def _render(compared: Compared, unread: str | None, *, looked: bool) -> str:
    """`looked`: the family's shared lessons were asked for one. With no such place to look, nothing
    is said of it: the message itself may hold what somebody told them."""
    screen, bill = compared.screen, compared.bill
    where = f" at {data(bill.place, source='household')}" if bill.place else ""
    lines = [
        f"{compared.ref}: {BILL_WORDS[bill.kind]} of {screen.amount}{where}, on {day(screen.on)}. "
        "Worked out by the engine; nothing is saved. Cite a way as way:<ref>.",
    ]
    if screen.goal is not None and screen.without is not None:
        goal = data(screen.goal, source="household")
        without = (
            f"on {day(screen.without.on)}"
            if screen.without.on is not None
            else f"no day: {plain(screen.without.why_not or '', QUOTE_CHARS)}"
        )
        target = f", set for {day(screen.target)}" if screen.target is not None else ""
        lines.append(f"The goal that waits: {goal}{target}. With no bill: {without}.")
        if screen.first is not None:
            lines.append(
                "The goal comes before this bill, so no way of paying moves its day. The ways are "
                "compared by cost alone: say so, and that whether the savings can carry the bill "
                "by then isn't worked out."
            )
    for n, (offer, line) in enumerate(zip(compared.offers, screen.ways, strict=True)):
        marks = [w for w, on in (("costs least", line.cheapest), ("soonest", line.soonest)) if on]
        # Why a goal has no day can name a thing of theirs, so the line is escaped like any name.
        text = f"- way:{compared.ref_of(n)} {_name(offer)}: {plain(way_words(line), QUOTE_CHARS)}"
        lines.append(text + (f" ({', '.join(marks)})" if marks else "") + ".")
        if line.lesson is not None:
            who = data(line.lesson.state, source="lesson")
            lines.append(f"  A lesson ({who}): {line.lesson.went}. Terms: {line.terms}.")
    for b in beside(compared):
        parts = [f"costs {money(b.more)} more"] if b.more > 0 else []
        if b.later > 0:
            parts.append(f"brings the goal {months(b.later)} later")
        lines.append(f"- way:{b.ref} beside way:{b.than}: {' and '.join(parts)}.")
    if compared.found:
        lines.append(
            "Somebody in the family shared a lesson this household doesn't keep yet. It is held "
            "for a person's yes with your answer: say so, and who shared it."
        )
    elif looked and bill.place and not any(o.lesson for o in compared.offers):
        lines.append("No lesson is known for this place and kind of bill.")
    if unread is not None:
        lines.append(f"The family's shared lessons couldn't be read just now: {unread}.")
    return "\n".join(lines)


# --- The tool -------------------------------------------------------------------------------------


async def _shared(state: TurnState, place: str, kind: str) -> tuple[tuple[Found, ...], str | None]:
    """What the family shared about the place that is news here, and why it couldn't be read."""
    if state.family is None:
        return (), None
    try:
        found = await state.family(place, kind)
    except MekoError:
        return (), "Meko didn't answer"
    here = {k.lesson.ref for k in state.inputs.lessons}
    said = {k.lesson.content for k in state.inputs.lessons if k.in_force}
    fresh = [
        f
        for f in found
        if f.lesson.ref not in here | state.inputs.lessons_refused and f.lesson.content not in said
    ]
    return tuple(fresh), None


def bill_tool(state: TurnState) -> Tool:
    async def compare_ways_to_pay(arguments: dict[str, Any]) -> ToolResult:
        if state.bills_asked >= MAX_BILLS:
            raise ToolInputError(f"at most {MAX_BILLS} comparisons a turn")
        said = Said(state.said_words)
        amount = said.amount(arguments.get("amount"), "amount")
        kind = arguments.get("kind")
        if not isinstance(kind, str) or kind not in BILL_WORDS:
            raise ToolInputError(f"kind is one of: {', '.join(BILL_WORDS)}")
        place = _place(state, said, arguments.get("place"))
        on = _on(state, arguments.get("on"))
        typed = _offers(said, arguments.get("offers"))
        # Counted and named before the first await: calls in one reply run together, so each must
        # have its own ref, the same one whichever ends first, and none can pass the limit.
        state.bills_asked += 1
        ref = f"B{state.bills_asked}"
        kept = for_place(state.inputs.lessons, place, kind) if place else ()
        found, unread = await _shared(state, place, kind) if place else ((), None)
        try:
            asked = tuple(
                (o.name, read_terms(o.down, o.months, o.monthly, o.kept, bill=amount))
                for o in typed
            )
            bill = Bill(amount, on, place, kind, asked)
            offers = offers_for(bill.offers, kept, found)
            screen, ways = bill_screen(state.snapshot, state.entities, amount, offers, on)
        except (TermsError, EngineInputError) as exc:
            raise ToolInputError(str(exc)) from None
        # Only what is among the ways is held for a yes: a lesson that says what one they keep says
        # already, or one past the limit, isn't news here.
        news = tuple(o.found for o in offers if o.found is not None)
        compared = Compared(ref, bill, typed, screen, offers, ways, news)
        keep_in_order(state.bills, ref, compared)
        return ToolResult(
            _render(compared, unread, looked=state.family is not None and unread is None),
            short(f"{ref}: {_summary(compared)}"),
        )

    offer = {
        "name": {"type": "string", "description": "What to call it: Lending app"},
        "now": {"type": "string", "description": "Paid now: none, said:30% or said:21000"},
        "payments": {"type": "string", "description": "Monthly payments after that: said:6"},
        "monthly": {
            "type": "string",
            "description": "Added every month, of the amount lent: said:6%, or none",
        },
        "kept": {
            "type": "string",
            "description": "Taken off the loan before it is paid out: said:15%, or none",
        },
    }
    schema = {
        "amount": {"type": "string", "description": "The bill: said:70000"},
        "kind": {"type": "string", "enum": list(BILL_WORDS)},
        "place": {"type": "string", "description": 'Who it is owed to, as they wrote it, or ""'},
        "on": {"type": "string", "description": 'The day it is due: "2027-01-12", or "" for today'},
        "offers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": offer,
                "required": list(offer),
                "additionalProperties": False,
            },
        },
    }
    return Tool(
        ToolSpec(
            "compare_ways_to_pay",
            "One bill, every way it can be paid, each through the engine: all of it now, what the "
            "household says it was offered, and what a lesson for that place says to ask for (one "
            "they keep, or one somebody in the family shared). Returns what each costs over the "
            "bill and the day it brings the goal that waits, each as a ref you can cite: "
            "way:B1-2. Every value is said:<value>, as the household wrote it, or none. Saves "
            "nothing.",
            {
                "type": "object",
                "properties": schema,
                "required": list(schema),
                "additionalProperties": False,
            },
            # Loose: the orchestrator's strict schemas are near the most Claude compiles into one
            # grammar (docs/tuning-log.md, entry 17), and code checks every argument anyway.
            strict=False,
        ),
        compare_ways_to_pay,
    )


def _summary(compared: Compared) -> str:
    lessons = sum(o.lesson is not None or o.found is not None for o in compared.offers)
    from_lessons = f", {lessons} from a lesson" if lessons else ""
    return f"{compared.bill.words}: {len(compared.ways)} ways{from_lessons}"


def cite_way(state: TurnState, ref: str) -> Citation | None:
    """`way:B1-2`, resolved: the way's name and figures, and the lesson behind it if there is one.
    None when the turn compared no such way."""
    head, _, number = ref.partition("-")
    compared = state.bills.get(head)
    if compared is None or not number.isdigit() or not 1 <= int(number) <= len(compared.ways):
        return None
    line = compared.screen.ways[int(number) - 1]
    shown = f"{line.name}: {way_words(line)}"
    if line.lesson is not None:
        shown += f". A lesson {line.lesson.state}, {line.lesson.went}"
    return Citation("way", f"way:{ref}", ref, shown)


__all__ = [
    "MAX_BILLS",
    "Beside",
    "Compared",
    "Family",
    "Said",
    "TypedOffer",
    "beside",
    "bill_tool",
    "bills_apply",
    "cite_way",
    "way_words",
]
