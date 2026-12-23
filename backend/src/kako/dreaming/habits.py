"""Habits nobody labelled in advance: what the two AI steps hand back, and what code makes of it.

Pure: no database, Meko, model or clock. The **finder** reads the household's past choices and
proposes habits in plain words: when it applies and what the household does then, with the choices
that show it, each quoted. The **checker** then reads the same choices with the habits but none of
the finder's evidence, and says for every choice whether the habit's situation applied and whether
the household did what the habit says. It never says "for" or "against": code works that out
(`side`), so neither model decides whether a habit holds. One reading can slip, so the checker reads
twice, and a third time where the two disagree: the side most readings give is the one that counts
(`settle`).

Code decides (`weigh`), with a counting rule: at least three choices for it, across at least two
sittings, and none against. Before that, the finder's own evidence must hold up
(`problems`): real choices, exact quotes, enough of them, no number and no person's name in the
habit. A habit that passes is still only a proposal; a person decides.

An approved habit is read again against the choices made since (`doubts`): once at least two went
the other way, and more did than kept to it, Kako asks the household whether it still holds.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Hashable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Final, Literal, cast, get_args

from kako.facts.attributes import habit_sentence
from kako.facts.reading import scan

MIN_CHOICES: Final = 3  # a habit's counting rule: choices that show it
MIN_SESSIONS: Final = 2  # and the sittings they were made in
MIN_AGAINST: Final = 2  # later choices the other way before an approved habit is doubted
MAX_HABITS: Final = 3  # habits one run proposes
MAX_WHEN: Final = 160
MAX_DOES: Final = 200
MAX_QUOTE: Final = 600

Applied = Literal["yes", "no", "unclear"]
Did = Literal["yes", "no", "not_about"]
Side = Literal["for", "against", "unrelated"]


class HabitError(ValueError):
    """A step's answer has the wrong shape; the message goes back to the model."""


@dataclass(frozen=True)
class PastChoice:
    """One decision, as both steps read it."""

    ref: str  # c1, c2, … oldest first
    sitting: str  # the session it was made in
    on: date
    decided_by: str  # the person's name
    question: str
    options: tuple[str, ...]
    chosen: str  # one of the options
    words: str  # the household's own
    typed: bool = False  # chosen on the bill screen, where people name the ways to pay


@dataclass(frozen=True)
class Shown:
    """A choice the finder says shows its habit, and the words that show it."""

    choice: str
    quote: str


@dataclass(frozen=True)
class Habit:
    when: str  # the situation it applies in, after "When"
    does: str  # what they do then, after "the household"
    evidence: tuple[Shown, ...]

    @property
    def statement(self) -> str:
        """The habit as one sentence, always the same way."""
        return habit_sentence(self.when, self.does)


@dataclass(frozen=True)
class Reading:
    """What the checker saw in one choice, for one habit."""

    habit: str  # h1, h2, …
    choice: str
    applied: Applied  # the habit's situation was there
    did: Did  # the household did what the habit says


@dataclass(frozen=True)
class Weighed:
    """A habit and what code made of it."""

    habit: Habit
    sides: Mapping[str, Side]  # by choice; empty when it was refused before the check
    refused: str | None  # why it doesn't hold, or None: it can be proposed

    @property
    def holds(self) -> bool:
        return self.refused is None

    def on_side(self, side: Side) -> tuple[str, ...]:
        return tuple(ref for ref, s in self.sides.items() if s == side)


def _text(raw: Mapping[str, Any], name: str, limit: int, where: str) -> str:
    value = raw.get(name)
    if not isinstance(value, str) or not value.strip():
        raise HabitError(f"{where}.{name} must be words")
    value = " ".join(value.split())
    if len(value) > limit:
        raise HabitError(f"{where}.{name} must be at most {limit} characters")
    return value


def parse_habits(arguments: Mapping[str, Any]) -> tuple[Habit, ...]:
    """The finder's `submit_habits` arguments, or HabitError for a wrong shape."""
    raw = arguments.get("habits")
    if not isinstance(raw, list):
        raise HabitError("habits is a list (empty when no habit shows)")
    if len(raw) > MAX_HABITS:
        raise HabitError(f"at most {MAX_HABITS} habits: keep the ones best shown")
    habits = []
    for n, item in enumerate(raw, start=1):
        where = f"habits[{n}]"
        if not isinstance(item, dict) or not isinstance(item.get("evidence"), list):
            raise HabitError(f"{where} has when, does and evidence, a list")
        shown = []
        for i, e in enumerate(item["evidence"], start=1):
            if not isinstance(e, dict):
                raise HabitError(f"{where}.evidence[{i}] has choice and quote")
            spot = f"{where}.evidence[{i}]"
            shown.append(Shown(_text(e, "choice", 12, spot), _text(e, "quote", MAX_QUOTE, spot)))
        habits.append(
            Habit(
                _text(item, "when", MAX_WHEN, where),
                _text(item, "does", MAX_DOES, where),
                tuple(shown),
            )
        )
    return tuple(habits)


def parse_readings(
    arguments: Mapping[str, Any], habits: Sequence[str], choices: Sequence[str]
) -> tuple[Reading, ...]:
    """The checker's `submit_readings` arguments: every habit against every choice, once each."""
    raw = arguments.get("readings")
    if not isinstance(raw, list):
        raise HabitError("readings is a list")
    readings: dict[tuple[str, str], Reading] = {}
    for n, item in enumerate(raw, start=1):
        where = f"readings[{n}]"
        if not isinstance(item, dict):
            raise HabitError(f"{where} has habit, choice, applied and did")
        habit, choice = _text(item, "habit", 12, where), _text(item, "choice", 12, where)
        if habit not in habits or choice not in choices:
            raise HabitError(f"{where}: there is no {habit} and {choice} to read")
        if (habit, choice) in readings:
            raise HabitError(f"{where}: {habit} and {choice} are read twice")
        applied, did = item.get("applied"), item.get("did")
        if applied not in get_args(Applied) or did not in get_args(Did):
            raise HabitError(f"{where}: applied is yes, no or unclear; did is yes, no or not_about")
        readings[(habit, choice)] = Reading(habit, choice, cast(Applied, applied), cast(Did, did))
    missing = [f"{h} and {c}" for h in habits for c in choices if (h, c) not in readings]
    if missing:
        raise HabitError(f"every habit is read against every choice; missing: {missing[0]}")
    return tuple(readings[(h, c)] for h in habits for c in choices)


def side(reading: Reading) -> Side:
    """A choice counts only where the habit's situation was clearly there: for it when they did
    what it says, against it when they did otherwise."""
    if reading.applied != "yes" or reading.did == "not_about":
        return "unrelated"
    return "for" if reading.did == "yes" else "against"


def agree(one: Sequence[Reading], two: Sequence[Reading]) -> bool:
    """Whether two rounds of readings come to the same side for every habit and choice."""
    return [side(r) for r in one] == [side(r) for r in two]


def settle(rounds: Sequence[Sequence[Reading]], habit: str) -> dict[str, Side]:
    """One habit's side for each choice: the one more than half the rounds give, or `unrelated`
    when no side has that many, so a choice the checker can't settle never counts for a habit."""
    sides: dict[str, list[Side]] = {}
    for readings in rounds:
        for r in readings:
            if r.habit == habit:
                sides.setdefault(r.choice, []).append(side(r))
    every: tuple[Side, ...] = get_args(Side)
    return {
        choice: next((s for s in every if 2 * seen.count(s) > len(rounds)), "unrelated")
        for choice, seen in sides.items()
    }


def _flat(text: str) -> str:
    return " ".join(text.split()).casefold()


def worth_a_look(choices: Sequence[PastChoice]) -> bool:
    """Whether there are enough choices for a habit to hold: with fewer, no model is asked."""
    return len(choices) >= MIN_CHOICES and len({c.sitting for c in choices}) >= MIN_SESSIONS


def mostly_the_same(one: Collection[Hashable], two: Collection[Hashable]) -> bool:
    """Whether two habits rest on mostly the same choices: more than half of the shorter list. The
    finder words a habit a little differently each time, so its choices say which one it is."""
    return 2 * len(set(one) & set(two)) > min(len(set(one)), len(set(two)))


def problems(
    habit: Habit, choices: Sequence[PastChoice], people: Collection[str] = ()
) -> str | None:
    """Why the finder's habit can't go to the checker, or None. `people` are the household's
    names, besides those of who decided."""
    by_ref = {c.ref: c for c in choices}
    said = f"{habit.when} {habit.does}"
    if re.search(r"\d|[₱$%]", said) or scan(said):  # "three months" is a number too
        return "it holds a number"
    named = {c.decided_by for c in choices} | set(people)
    if any(re.search(rf"\b{re.escape(n)}\b", said, re.IGNORECASE) for n in sorted(named) if n):
        return "it names a person: a habit is the household's"
    for shown in habit.evidence:
        choice = by_ref.get(shown.choice)
        if choice is None:
            return f"it cites {shown.choice}, which isn't a choice"
        if _flat(shown.quote) not in _flat(choice.words):
            return f"its quote for {shown.choice} isn't what they said"
    return _too_few([s.choice for s in habit.evidence], by_ref)


def _too_few(refs: Sequence[str], by_ref: Mapping[str, PastChoice]) -> str | None:
    distinct = dict.fromkeys(refs)
    if len(distinct) < MIN_CHOICES:
        return f"{len(distinct)} choices show it, fewer than {MIN_CHOICES}"
    if len({by_ref[r].sitting for r in distinct}) < MIN_SESSIONS:
        return f"it shows in fewer than {MIN_SESSIONS} sittings"
    return None


def weigh(habit: Habit, sides: Mapping[str, Side], choices: Sequence[PastChoice]) -> Weighed:
    """The counting rule over one habit's side for each choice."""
    by_ref = {c.ref: c for c in choices}
    against = [ref for ref, s in sides.items() if s == "against"]
    if against:
        return Weighed(habit, sides, f"they did otherwise in {', '.join(against)}")
    return Weighed(habit, sides, _too_few([ref for ref, s in sides.items() if s == "for"], by_ref))


def doubts(sides: Mapping[str, Side]) -> tuple[str, ...]:
    """The choices made since an approved habit that went the other way, when there are enough to
    ask whether it still holds; otherwise none. One choice the other way is an exception."""
    against = tuple(ref for ref, s in sides.items() if s == "against")
    kept = sum(s == "for" for s in sides.values())
    return against if len(against) >= MIN_AGAINST and len(against) > kept else ()
