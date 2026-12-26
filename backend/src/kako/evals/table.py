"""One table of everything Kako measured, misses included (docs/results.md, `kako results`).

Each row is read from the result its own command saved, or, for the plans, worked out by the engine
now, and so is every count in its description. A test set that got worse shows worse, one that
hasn't run says so, and every check that failed is listed, whichever way it points. `NOTES` holds a
person's reading of some results. Each is tied to the whole row it was written about (the score,
what stands beside it and what was missed), and the page isn't written when any of that has changed,
so somebody reads it again. Nor is it written while something simpler does as well as Kako and no
note says so.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo

from kako.agents.present import day, money
from kako.breaking.commands import RESULTS as BREAK_RESULTS
from kako.demo.files import DEMO_DIR, read_demo
from kako.demo.memory import in_memory, same_ids
from kako.engine import compute
from kako.engine.inputs import Override
from kako.engine.tried import Offer, Trial, Tried, try_options
from kako.evals import changes, families, habits, lesson_test, months, next_choices
from kako.evals.preference import read_preference_effect
from kako.evals.results import (
    DREAMING_RESULTS,
    TEST_SET_RESULTS,
    ResultsError,
    load_json,
    read_dreaming_run,
    read_test_set_run,
    when_of,
)
from kako.facts.snapshot import take_snapshot

ROOT: Final = Path(__file__).resolve().parents[4]
PAGE: Final = ROOT / "docs" / "results.md"
README: Final = ROOT / "README.md"
START, END = "<!-- results: written by `kako results --write` -->", "<!-- end of results -->"
NOT_RUN: Final = "Not run yet"
MANILA: Final = ZoneInfo("Asia/Manila")


@dataclass(frozen=True)
class Measure:
    """One question, and what answers it."""

    id: str
    question: str
    how: str  # what was asked, how many times, and what scores it
    result: str
    beside: tuple[str, ...] = ()  # the same measure for something else, such as one agent alone
    misses: tuple[str, ...] = ()  # every one, in words
    when: str = ""  # the day it last ran
    source: str = ""  # the file it is read from
    readme: bool = False
    level: tuple[str, ...] = ()  # what stands beside it and does as well or better
    notes: tuple[str, ...] = ()

    @property
    def mark(self) -> str:
        """The row a note is written about, in eight letters: another score, another number beside
        it or another miss gives another mark."""
        row = json.dumps([self.result, self.beside, self.misses], ensure_ascii=False)
        return hashlib.sha256(row.encode("utf-8")).hexdigest()[:8]


# What a person read in a row, by the row's mark when they read it.
NOTES: Final[dict[str, tuple[str, tuple[str, ...]]]] = {
    "figures": (
        "5ccc4eee",
        (
            "Most of the gap to one agent alone is a line in the specialists' prompt that the "
            "single agent's doesn't have, so this doesn't show that four specialists beat one "
            "agent.",
            "Both misses ask for the family's habit to be cited where nothing is coming up. Kako "
            "said that the habit doesn't apply. The check stays as it was written.",
        ),
    ),
    "sessions": (
        "1b266ebb",
        (
            "The miss was a false alarm: the date was right, and the check didn't know a day "
            "written without its year. Fixed after the run. The score stays as first measured.",
        ),
    ),
    "habit-effect": (
        "979b1fab",
        (
            "With the habit Kako's replies speak of it, twice to say that it doesn't apply, and "
            "every other check passes with it and without it. So these questions don't show that a "
            "habit makes an answer better.",
        ),
    ),
    "habit-choice": (
        "6c053695",
        (
            "The habit changes what the answer weighs, not what it recommends: it lays out two "
            "options and leaves the choice to the family both times.",
        ),
    ),
    "next-choices": (
        "fc62c022",
        (
            "Reading the family's whole history does just as well, with twice the text. At a full "
            "score the test can't tell the two apart.",
        ),
    ),
    "families": (
        "1ec300a7",
        (
            "The rules did worse than simply reading the family's own words, so this test missed "
            "the mark set before it ran. Four of the ten are one mistake: two families wanted "
            "savings up to an amount before the debt, code listed that very rule, and the model "
            "couldn't tell. A correction that becomes no rule is then forgotten.",
            "The app's agents read both the rules and the words behind a family's decisions. This "
            "test gave its adviser one or the other. The next one sets the two together.",
        ),
    ),
    "families-2": (
        "22046f4c",
        (
            "A tie: the rules cost no extra corrections here, and nothing shows that they help the "
            "advice. With three changed plans to read, the words alone were already enough. Both "
            "ways missed the same two plans, each a wish the family hadn't said yet. The model "
            "kept the rules by itself, so code never had to send a plan back.",
            "What a rule adds isn't in this score: code checks it every time, a person said yes to "
            "it, and it still holds when there is more history than fits.",
        ),
    ),
    "lessons": (
        "c9225efa",
        (
            "On the 8 bills where the lesson applies, pasting it in does as well as Meko. The "
            "difference is the 6 traps. The pasted lesson was followed once at a hospital with "
            "nearly the same name (the answer did say to check the name), once after it had been "
            "withdrawn and once after its terms had changed.",
            "Nobody can know that a pasted copy is out of date. That is what this measures: what "
            "it costs when what a family knows is copied around instead of kept in one place.",
        ),
    ),
    "months": (
        "acbaa748",
        (
            "Kako's rule is behind always using the average for families that spend more, and "
            "behind the number they told Kako when that was right. It is the careful middle: it "
            "changes a number only when the average did better on months it hadn't seen.",
        ),
    ),
    "plans": (
        "ae4dbdde",
        (
            "As Kako first said them, both its options were beaten by many plain plans, because "
            "money left over had no job. That is why the screen now shows this table and asks "
            "where it should go. No model finds a better plan here: code tries them all.",
        ),
    ),
}


def _when(at: datetime) -> str:
    return day(at.astimezone(MANILA).date())


def _of(passed: int, total: int, what: str) -> str:
    return f"{passed:,} of {total:,} {what}"


# --- The agent test sets --------------------------------------------------------------------------


def _failed(raw: dict[str, Any], where: str) -> tuple[str, ...]:
    """Every check that failed, by question or turn."""
    found = []
    for one in raw["results"]:
        for turn in one.get("turns") or [one]:
            at = f"{one['id']}, turn {turn['turn']}" if "turn" in turn else str(one["id"])
            if turn.get("error"):
                found.append(f"{at}: no answer ({turn['error']})")
            for check in turn["checks"]:
                # A turn with no answer has that one failed check, said above.
                if not check["passed"] and not (turn.get("error") and check["name"] == "answered"):
                    detail = f" ({check['detail']})" if check.get("detail") else ""
                    found.append(f"{at}: {check['name']}{detail}")
    if len(found) < raw["checks_total"] - raw["checks_passed"]:
        raise ResultsError(f"{where}: more checks failed than are listed")
    return tuple(found)


def _saved(name: str) -> dict[str, Any] | None:
    return load_json(TEST_SET_RESULTS / name)


def _figures() -> Measure:
    base = Measure(
        "figures",
        "Do answers use the right figures and sources?",
        "Questions on the demo household. Each lists the figures, sources and options a good "
        "answer must hold.",
        NOT_RUN,
        source="data/test-set/results/specialists.json",
        readme=True,
    )
    run, raw = read_test_set_run("specialists", TEST_SET_RESULTS), _saved("specialists.json")
    if run is None or raw is None:
        return base
    alone = read_test_set_run("single", TEST_SET_RESULTS)
    beside = () if alone is None else (
        f"One agent alone: {_of(alone.checks_passed, alone.checks_total, 'checks')}, "
        f"US${alone.cost_usd / alone.questions:.3f} an answer",
    )  # fmt: skip
    return _with(
        base,
        _of(run.checks_passed, run.checks_total, "checks"),
        (f"Kako's own cost: US${run.cost_usd / run.questions:.3f} an answer", *beside),
        _failed(raw, "specialists.json"),
        _when(run.run_at),
        how=f"{run.questions} questions{base.how.removeprefix('Questions')}",
        level=("one agent alone",)
        if alone is not None and alone.checks_passed >= run.checks_passed
        else (),
    )


def _set(base: Measure, name: str, counted: Callable[[Sequence[Any], str], str]) -> Measure:
    """A saved set with no other side; `counted` puts how many were asked before the row's words."""
    raw = _saved(name)
    if raw is None:
        return base
    return _with(
        base,
        _of(raw["checks_passed"], raw["checks_total"], "checks"),
        (),
        _failed(raw, name),
        _when(when_of(raw, "run_at", name)),
        how=counted(raw["results"], base.how),
    )


def _turns(results: Sequence[Any], how: str) -> str:
    counts = sorted({len(one["turns"]) for one in results})
    return f"{len(results)} sessions of {' or '.join(map(str, counts))} turns. {how}"


def _sessions() -> Measure:
    return _set(
        Measure(
            "sessions",
            "Does it keep the thread from one turn to the next?",
            "The checks read what the model was sent, and what it answered. A much longer session "
            "is tested too, but only with a scripted model: no real one has answered it.",
            NOT_RUN,
            source="data/test-set/results/conversations-specialists.json",
        ),
        "conversations-specialists.json",
        _turns,
    )


def _open() -> Measure:
    return _set(
        Measure(
            "everyday",
            "Can it answer everyday questions that aren't about a plan?",
            "Everyday questions, from a raise to a second car loan. The checks read the kind of "
            "answer, its sources, its labels and that nothing was written.",
            NOT_RUN,
            source="data/test-set/results/open-questions-specialists.json",
            readme=True,
        ),
        "open-questions-specialists.json",
        lambda results, how: f"{len(results)} e{how.removeprefix('E')}",
    )


def _numbers() -> Measure:
    base = Measure(
        "numbers",
        "Does a number nobody worked out reach the family?",
        "Every number in every answer of the three sets above is matched to a figure, a fact or "
        "the family's own words.",
        NOT_RUN,
        source="the same three files",
        readme=True,
    )
    sets = [
        ("specialists.json", _saved("specialists.json")),
        ("conversations-specialists.json", _saved("conversations-specialists.json")),
        ("open-questions-specialists.json", _saved("open-questions-specialists.json")),
    ]
    if any(raw is None for _, raw in sets):
        return base
    clean = total = 0
    misses, days = [], []
    for name, raw in sets:
        assert raw is not None  # noqa: S101 - narrowed above
        days.append(when_of(raw, "run_at", name))
        for one in raw["results"]:
            for turn in one.get("turns") or [one]:
                for check in (c for c in turn["checks"] if c["name"] == "numbers"):
                    total += 1
                    clean += check["passed"]
                    if not check["passed"]:
                        misses.append(f"{one['id']}: {check.get('detail') or 'unmatched'}")
    return _with(
        base, f"{_of(clean, total, 'answers')} with every number matched", (), tuple(misses),
        _when(max(days)),
    )  # fmt: skip


# --- Dreaming, habits and lessons -----------------------------------------------------------------


def _dreaming() -> Measure:
    base = Measure(
        "dreaming",
        "After a session, does it propose what the family said, and only that?",
        "Made-up sessions with the proposals each must lead to, and those it must not.",
        NOT_RUN,
        source="data/dreaming/results.json",
    )
    run, raw = read_dreaming_run(), load_json(DREAMING_RESULTS)
    if run is None or raw is None:
        return base
    misses = [f"{r['id']}: missed {m}" for r in raw["results"] for m in r["missed"]]
    misses += [
        f"{r['id']}: shouldn't have proposed {w}" for r in raw["results"] for w in r["wrong"]
    ]
    return _with(
        base, f"{_of(run.found, run.expected, 'found')}, {run.wrong} that shouldn't be there", (),
        tuple(misses), _when(run.at),
        how=f"{len(raw['results'])} made-up{base.how.removeprefix('Made-up')}",
    )  # fmt: skip


def _habits() -> Measure:
    base = Measure(
        "habits",
        "Does it find a habit nobody labelled, and refuse one that isn't there?",
        "Made-up families with a habit, and others whose choices only look like one, all held back "
        "from tuning.",
        NOT_RUN,
        source="data/dreaming/habits-results.json",
        readme=True,
    )
    run, raw = habits.read_habit_run(), load_json(habits.RESULTS)
    if run is None or raw is None:
        return base
    found, there, false, traps = (sum(r[i] for r in run.runs) for i in range(4))
    misses = [
        f"{r['id']}, run {r['run']}: " + ("not found" if r["kind"] == "habit" else "a false habit")
        for r in raw["results"]
        if (r["kind"] == "habit" and not r["found"]) or r["false"]
    ]
    families = {kind: len({r["id"] for r in raw["results"] if r["kind"] == kind})
                for kind in ("habit", "trap")}  # fmt: skip
    return _with(
        base, f"{_of(found, there, 'found')}, {false} of {traps} traps accepted", (),
        tuple(misses), _when(run.at),
        how=f"{families['habit']} made-up families with a habit and {families['trap']} whose "
        f"choices only look like one, held back from tuning, {len(run.runs)} runs each.",
    )  # fmt: skip


def _changes() -> Measure:
    base = Measure(
        "changes",
        "Can it tell why a family changed its plan: a rule from now on, or only this time?",
        "Made-up plans a family changed, with the family's words.",
        NOT_RUN,
        source="data/dreaming/changes-results.json",
    )
    raw = load_json(changes.RESULTS)
    if raw is None:
        return base
    right, rules, false, once = (
        sum(r[k] for r in raw["runs"]) for k in ("right", "rules", "false", "once")
    )
    return _with(
        base, f"{_of(right, rules, 'rules read right')}, {false} of {once} one-time changes "
        "read as a rule", (),
        tuple(f"{r['id']}, run {r['run']}" for r in raw["results"] if not r["right"]),
        _when(when_of(raw, "at", "changes-results.json")),
        how=f"{rules // len(raw['runs'])} made-up changes that ask for a rule and "
        f"{once // len(raw['runs'])} only for that time, {len(raw['runs'])} runs each. Code lists "
        "the rules; the model picks one by the family's words. A first trial, on few and short "
        "examples: a full score says it is worth building on, not how often it will be right.",
    )  # fmt: skip


def _families() -> Measure:
    base = Measure(
        "families",
        "Does a family correct Kako less once it has learned their rules?",
        "Made-up families change plans and say why; the score is how many later plans they still "
        "have to correct.",
        NOT_RUN,
        source="data/dreaming/families-results.json",
        readme=True,
    )
    run, raw = families.read_family_run(), load_json(families.RESULTS)
    if run is None or raw is None:
        return base
    rules, text, nothing = run.ways["rules"], run.ways["changes"], run.ways["nothing"]
    return _with(
        base,
        f"{rules.corrected} of {rules.plans} plans corrected with the rules they said yes to",
        (
            f"With every changed plan and its reason as text: {text.corrected} of {text.plans}",
            f"Knowing nothing: {nothing.corrected} of {nothing.plans}",
        ),
        (
            *(
                f"{r['family']}, month {r['month']}: {'no answer' if r['error'] else 'corrected'}"
                for r in raw["results"] if r["way"] == "rules" and r["corrected"]
            ),
            *(
                f"{a['family']}, after month {a['after']}: asked about a rule nobody wanted"
                for a in raw["asks"] if a["wrong"]
            ),
        ),
        _when(run.at),
        how=f"{run.families} made-up families, {families.MONTHS} more months each, one run. Code "
        "corrects a plan with the least change that gives the family what it wants. Only a rule "
        "is something code can hold a plan to, so only that way has code checking it.",
        level=[
            name for name, way in (("their changes as text", text), ("knowing nothing", nothing))
            if way.corrected <= rules.corrected
        ],
    )  # fmt: skip


def _both() -> Measure:
    base = Measure(
        "families-2",
        "Does keeping a family's rules add anything to reading their words?",
        "Twelve other made-up families, each with three changed plans behind them; the score is "
        "how many later plans they still have to correct.",
        NOT_RUN,
        source="data/dreaming/families-2-results.json",
        readme=True,
    )
    test = families.SECOND
    run, raw = families.read_family_run(test=test), load_json(test.results)
    if run is None or raw is None:
        return base
    both, text = run.ways["both"], run.ways["changes"]
    return _with(
        base,
        f"{both.corrected} of {both.plans} plans corrected with their words and their rules",
        (f"With their words alone: {text.corrected} of {text.plans}",),
        (
            *(
                f"{r['family']}, month {r['month']}: {'no answer' if r['error'] else 'corrected'}"
                for r in raw["results"] if r["way"] == "both" and r["corrected"]
            ),
            *(
                f"{a['family']}, after change {a['after']}: a question nobody needed"
                for a in raw["asks"] if a["wrong"]
            ),
        ),
        _when(run.at),
        how=f"{run.families} made-up families, {test.months} more months each, one run. Both ways "
        "read every plan the family changed and why. One also gets the rules they said yes to, and "
        "code holds its plan to them.",
        level=["their words alone"] if text.corrected <= both.corrected else [],
    )  # fmt: skip


def _next_choices() -> Measure:
    base = Measure(
        "next-choices",
        "Does a habit carry what matters about a family's past?",
        "Later choices of made-up families, hidden from the model. The score is how often its "
        "advice is what the family went on to choose.",
        NOT_RUN,
        source="data/dreaming/next-choices-results.json",
        readme=True,
    )
    run, raw = next_choices.read_next_run(), load_json(next_choices.RESULTS)
    if run is None or raw is None:
        return base
    habit, choices, nothing = run.arms["habit"], run.arms["choices"], run.arms["nothing"]
    missed = [r for r in raw["results"] if r["arm"] == "habit" and not r["matched"]]
    return _with(
        base,
        f"{habit.matched} of {habit.asked} with only the habit",
        (
            f"With their whole history: {choices.matched} of {choices.asked}",
            f"Knowing nothing: {nothing.matched} of {nothing.asked}",
        ),
        tuple(f"{r['id']}, run {r['run']}" for r in missed),
        _when(run.at),
        how=f"{len({r['id'] for r in raw['results']})} later choices of {raw['households']} "
        f"made-up families, hidden from the model, {raw['runs']} runs each. The score is how "
        "often its advice is what the family went on to choose.",
        level=[
            name for name, arm in (("the whole history", choices), ("knowing nothing", nothing))
            if arm.matched >= habit.matched
        ],
    )  # fmt: skip


def _habit_effect() -> Measure:
    base = Measure(
        "habit-effect",
        "Does the demo family's habit make its answers better?",
        "The test questions the habit bears on, for the family that learned it and for the same "
        "family without it, leaving out the check that asks for the habit by name.",
        NOT_RUN,
        source="data/test-set/results/preference.json",
    )
    effect = read_preference_effect()
    if effect is None:
        return base
    a, b = effect.with_side.behaviour, effect.without_side.behaviour
    says = "No difference" if a == b else "Better with it" if a > b else "Worse with it"
    return _with(
        base, f"{says} in what the answers do", (f"With it {a:.0%}, without it {b:.0%}",), (),
        _when(effect.with_side.run_at),
        how=base.how.replace("The test", f"The {len(effect.questions)} test", 1),
        level=("the family without the habit",) if b >= a else (),
    )  # fmt: skip


def _habit_choice() -> Measure:
    base = Measure(
        "habit-choice",
        "Does the habit change what Kako recommends for that family's biggest choice?",
        "Session 4, where Mara's new pay can go to the card or the savings, answered for the "
        "family that learned the habit and for the same family without it.",
        NOT_RUN,
        source="data/test-set/results/session-habit.json",
    )
    raw = _saved("session-habit.json")
    if raw is None:
        return base

    def advice(side: str) -> str:
        return raw[side]["recommended"] or "leaves the choice to the family"

    same = all(raw["with"][k] == raw["without"][k] for k in ("recommended", "moves"))
    return _with(
        base, f"With the habit: {advice('with')}", (f"Without it: {advice('without')}",), (),
        _when(when_of(raw["with"], "run_at", "session-habit.json")),
        level=("the family without the habit",) if same else (),
    )  # fmt: skip


def _lessons() -> Measure:
    _, cases = lesson_test.read_cases()
    traps = sum(c.trap is not None for c in cases)
    base = Measure(
        "lessons",
        "Does a lesson somebody else learned help with the next bill?",
        f"{len(cases)} made-up bills, each asked in the same words with no lesson, with the "
        "family's lessons found through Meko, and with one lesson pasted into the message. In "
        f"{len(cases) - traps} the lesson at hand is the best way to pay, which nobody can say "
        f"without knowing it. In the other {traps} it isn't.",
        NOT_RUN,
        source="data/test-set/results/lessons.json",
        readme=True,
    )
    run, raw = lesson_test.read_lesson_run(), load_json(lesson_test.RESULTS)
    if run is None or raw is None:
        return base

    def score(arm: lesson_test.Arm) -> str:
        t = run.arms[arm]
        failed = f", {t.failed} with no answer" if t.failed else ""
        return (
            f"{t.lessons_right} of {t.lessons} where a lesson applies, "
            f"{t.traps_right} of {t.traps} traps{failed}; {t.asked_the_place} say to ask the place"
        )

    def right(arm: lesson_test.Arm) -> int:
        return run.arms[arm].lessons_right + run.arms[arm].traps_right

    missed = [r for r in raw["results"] if r["arm"] == "meko" and r["led"] != "best"]
    others: tuple[tuple[str, lesson_test.Arm], ...] = (
        ("the pasted lesson", "pasted"), ("no lesson", "nothing"),
    )  # fmt: skip
    return _with(
        base,
        f"Found through Meko: {score('meko')}",
        (f"Pasted into the message: {score('pasted')}", f"No lesson: {score('nothing')}"),
        tuple(f"{r['id']}: {r['error'] or r['way'] or 'no way cited'}" for r in missed),
        _when(run.at),
        level=[name for name, arm in others if right(arm) >= right("meko")],
    )  # fmt: skip


# --- The engine's own tests -----------------------------------------------------------------------


def _months() -> Measure:
    base = Measure(
        "months",
        "Do a family's real months give a better date than what it told Kako?",
        "Made-up families whose later months are known, some of whom spend more than they said. "
        "The score is how far off the date of a savings goal is.",
        NOT_RUN,
        source="data/test-set/results/months.json",
        readme=True,
    )
    raw = load_json(months.RESULTS)
    if raw is None:
        return base
    more, right = raw["spends_more_than_told"]["months_off"], raw["told_right"]["months_off"]
    drift, told = raw["spends_more_than_told"]["families"], raw["told_right"]["families"]
    low, high = (f"{share:.0%}" for share in months.SPENDS_MORE)
    others = (("told", "the number it told Kako"), ("average", "always the average"),
              ("last month", "the last month"))  # fmt: skip
    return _with(
        base,
        f"{more['learned']} months off when a family spends more than it said, "
        f"{right['learned']} when it said it right",
        (
            f"The number it told Kako: {more['told']} and {right['told']}",
            f"Always the average: {more['average']} and {right['average']}",
            f"The last month: {more['last month']} and {right['last month']}",
        ),
        (),
        "no model: the same every time",
        how=f"{drift + told} made-up families whose later months are known. {drift} of them spend "
        f"{low} to {high} more than they said. The score is how far off the date of a savings goal "
        "is.",
        level=[
            name
            for key, name in others
            if more[key] <= more["learned"] or right[key] <= right["learned"]
        ],
    )


# Session 4 asked for this much on the card and the rest saved, or all of it on the card, and Kako
# answered with those two options (data/recorded/session-4.json; a test holds this to it).
ON_THE_CARD: Final = 10_000_00
KNOWN_AT: Final = datetime(2026, 11, 20, 20, 5, tzinfo=MANILA)
DEC_1: Final = date(2026, 12, 1)


def tried_on_the_demo() -> tuple[int, Tried, tuple[Offer, ...]]:
    """The demo family on Dec 1, 2026, as Session 4 knew it: what a month leaves, and every plain
    plan code can try beside the plan the family had and the two options Kako proposed
    (docs/data-model.md, "Every plan tried")."""
    household = uuid.uuid5(uuid.NAMESPACE_URL, "kako:results")
    h = in_memory(
        read_demo(DEMO_DIR), KNOWN_AT, household_id=household, new_id=same_ids("the results table")
    )
    snapshot = take_snapshot(household, h.facts, DEC_1)
    surplus = compute(snapshot, h.entities).value("cashflow.monthly_surplus")
    if not isinstance(surplus, int):
        raise ResultsError("the demo family's plan has no monthly surplus on Dec 1")
    ids = same_ids("the options")
    options = [
        (name, [Override(ids(), h.ids[k], "plan.allocation", v, DEC_1) for k, v in put.items()])
        for name, put in (
            ("half", {"card": ON_THE_CARD, "fund": surplus - ON_THE_CARD}),
            ("card", {"card": surplus, "fund": 0}),
        )
    ]
    return surplus, *try_options(snapshot, h.entities, options)


def _break() -> Measure:
    base = Measure(
        "break",
        "What if Kako is killed while it writes?",
        "Workers change one household at the same time while they are killed and their database "
        "connections cut, then each promise is checked against what the workers were told. No "
        "model.",
        NOT_RUN,
        source="data/test-set/results/break.json",
        readme=True,
    )
    raw = load_json(BREAK_RESULTS)
    if raw is None:
        return base
    checks = raw["checks"]
    kept = sum(c["tried"] > 0 and not c["broken"] for c in checks)
    return _with(
        base,
        f"{kept} of {len(checks)} promises kept",
        (
            f"{raw['kills'] + raw['turn_kills']} processes killed and {raw['cuts']} connections "
            f"cut during {raw['yeses']:,} approvals",
            f"{raw['forgeries']:,} tries to rewrite history refused by the database, "
            f"{raw['forged'] or 'none'} let through",
        ),
        tuple(
            f"{c['promise']}: {b}"
            for c in checks
            for b in (c["broken"] or (() if c["tried"] else ("nothing to check",)))
        ),
        _when(when_of(raw, "run_at", "break.json")),
    )


def _plans() -> Measure:
    surplus, tried, (half, card) = tried_on_the_demo()

    def by(trial: Trial | None) -> str:
        return "" if trial is None else str(len(tried.beaten_by(trial)) or "none")

    base = Measure(
        "plans",
        "Are the plans Kako proposes any good beside every plain plan code can try?",
        f"{len(tried.plain)} plans that fit in a sentence, each walked month by month through "
        f"{len(tried.bad)} bad months, for the demo family's new plan in Session 4. One plan beats "
        "another when it is no later, costs no more and comes up short no more often, and is "
        "better on one of them. An option is tried as Kako said it, then with one more sentence: "
        "money left over goes on to the next thing.",
        NOT_RUN,
        source="worked out by the engine when this page is written",
        readme=True,
    )
    return _with(
        base,
        f"All {money(surplus)} on the card: {by(card.said)} beat it as said, {by(card.goes_on)} "
        f"with the sentence<br>{money(ON_THE_CARD)} on the card, the rest saved: {by(half.said)}, "
        f"then {by(half.goes_on)}",
        (f"The plan the family had: {by(tried.own[0])}",),
        (),
        "no model: the same every time",
        level=["plain plans"] if tried.beaten_by(half.said) or tried.beaten_by(card.said) else (),
    )


# --- The page -------------------------------------------------------------------------------------


def _with(
    base: Measure,
    result: str,
    beside: Sequence[str],
    misses: Sequence[str],
    when: str,
    *,
    how: str | None = None,
    level: Sequence[str] = (),
) -> Measure:
    """The row with its result, and with its note if that was written about this very row."""
    row = replace(
        base, result=result, beside=tuple(beside), misses=tuple(misses), when=when,
        how=how or base.how, level=tuple(level),
    )  # fmt: skip
    written, notes = NOTES.get(row.id, ("", ()))
    if notes and written != row.mark:
        raise ResultsError(
            f"{row.id}: its note was written about another result. Read the new one ({result}; "
            f"{'; '.join(row.beside) or 'nothing beside it'}; {len(row.misses)} missed), then "
            f"write the note again with the mark {row.mark} (evals/table.py)."
        )
    if row.level and not notes:
        raise ResultsError(
            f"{row.id}: as good as Kako or better: {', '.join(row.level)}. The page says so where "
            "it lists those: write the note (evals/table.py)."
        )
    return replace(row, notes=notes)


ROWS: Final[tuple[Callable[[], Measure], ...]] = (
    _figures, _sessions, _open, _numbers, _lessons, _habits, _changes, _families, _both,
    _next_choices,
    _habit_effect,
    _habit_choice, _dreaming, _months, _plans, _break,
)  # fmt: skip


def measures() -> tuple[Measure, ...]:
    """Every row, in the page's order. Raises `ResultsError` for a file that can't be read."""
    try:
        return tuple(row() for row in ROWS)
    except (KeyError, TypeError) as exc:
        raise ResultsError(f"a saved result isn't as its command writes it: {exc!r}") from None


# Rows that set several things side by side, with no list of checks to miss.
SIDE_BY_SIDE: Final = frozenset({"months", "plans", "habit-effect", "habit-choice"})


def _missed(m: Measure) -> str:
    if m.result == NOT_RUN or m.id in SIDE_BY_SIDE:
        return ""
    return str(len(m.misses)) if m.misses else "none"


def _table(rows: Iterable[Measure]) -> list[str]:
    return [
        "| What we asked | Kako | Beside it | Missed | Last run |",
        "| --- | --- | --- | --- | --- |",
        *(
            f"| {m.question} | {m.result} | {'<br>'.join(m.beside)} | {_missed(m)} | {m.when} |"
            for m in rows
        ),
    ]


def page(rows: Sequence[Measure]) -> str:
    """docs/results.md."""
    out = [
        "# What we measured",
        "",
        "Written by `kako results --write`. Every score, count and cost here is read from the "
        "saved results or worked out by the engine, and a test fails when this page says something "
        "else. "
        "The words around them were written by hand. Every check Kako failed is listed, and so is "
        "every row where something simpler beside it did as well or better.",
        "",
        "All of it is on made-up households. The same author wrote the households, the questions "
        "and the code, and no real family has tested Kako. Where a model was asked, its "
        "recorded answers are kept as they came and scored in code; no model judges another. What "
        "we predicted before each run is in [tuning-log.md](tuning-log.md).",
        "",
        *_table(rows),
        "",
        "## Where Kako is no better, or behind",
        "",
        *(f"- **{m.question}** {' '.join(m.notes)}" for m in rows if m.notes),
        "",
        "## Every check Kako missed",
        "",
    ]
    for m in rows:
        if m.misses:
            out += [f"**{m.question}**", "", *(f"- {miss}" for miss in m.misses), ""]
    if not any(m.misses for m in rows):
        out += ["None in the last runs.", ""]
    out += ["## How each was measured", ""]
    out += [f"- **{m.question}** {m.how} ({m.source})" for m in rows]
    return "\n".join(out) + "\n"


def readme_block(rows: Sequence[Measure]) -> str:
    """The README's shorter table: the rows a first reader needs, once each has run."""
    shown = [m for m in rows if m.readme and m.result != NOT_RUN]
    table = [
        "| What we asked | Kako | Beside it |",
        "| --- | --- | --- |",
        *(f"| {m.question} | {m.result} | {'<br>'.join(m.beside)} |" for m in shown),
    ]
    return "\n".join([START, "", *table, "", END])


def out_of_date(rows: Sequence[Measure]) -> tuple[Path, ...]:
    """The pages that say something else than the results do."""
    readme = README.read_text(encoding="utf-8")
    written = PAGE.read_text(encoding="utf-8") if PAGE.exists() else ""
    differ = ((PAGE, written != page(rows)), (README, readme != into_readme(readme, rows)))
    return tuple(path for path, stale in differ if stale)


def write(rows: Sequence[Measure]) -> None:
    PAGE.write_text(page(rows), encoding="utf-8")
    readme = README.read_text(encoding="utf-8")
    README.write_text(into_readme(readme, rows), encoding="utf-8")


def into_readme(text: str, rows: Sequence[Measure]) -> str:
    """The README with its table written again, the rest as it is."""
    marked = re.compile(re.escape(START) + r".*?" + re.escape(END), re.DOTALL)
    if len(marked.findall(text)) != 1:
        raise ResultsError("README.md needs the results table's two marks, once each")
    return marked.sub(lambda _: readme_block(rows), text)


__all__ = [
    "NOT_RUN", "PAGE", "README", "Measure", "into_readme", "measures",
    "out_of_date", "page", "readme_block", "tried_on_the_demo", "write",
]  # fmt: skip
