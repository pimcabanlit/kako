"""A lesson as the document that crosses to another person's Kako, and how it is read back
(docs/data-model.md, "Lessons", L-3 to L-5).

Three documents, each written by code from typed fields: a **lesson**, how it **went** for somebody
who tried it, and the note that it was **withdrawn**. Anybody with access to the shared datapack can
put a file there, so reading is strict: a document counts only if it is, word for word, what Kako
would write for the fields read out of it. Add a line or change a number in one place only, and it
isn't one of these documents. What is read is the fields. Three of them are a person's words (the
place, what to ask for, who shared it): short, on one line, with no digits, and quoted as data
wherever an agent sees them.

Pure: text in, values out.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final, Literal

from kako.agents.present import day, slug
from kako.engine.ways import Terms, TermsError
from kako.facts.proposals import PayloadError
from kako.lessons.model import BILL_WORDS, Lesson, lesson_payload
from kako.planning.ways import share, terms_words

Outcome = Literal["held", "failed"]
WENT: Final[Mapping[Outcome, str]] = {
    "held": "It held: the bill was paid on these terms.",
    "failed": "It failed: these terms weren't given.",
}


@dataclass(frozen=True)
class LessonDoc:
    lesson: Lesson
    shared_by: str


@dataclass(frozen=True)
class ResultDoc:
    """How the lesson went once, for somebody who tried it."""

    lesson: uuid.UUID
    report: uuid.UUID  # its own id, so one report is counted once however often it is found
    place: str
    bill: str
    outcome: Outcome
    on: date


@dataclass(frozen=True)
class WithdrawnDoc:
    lesson: uuid.UUID
    place: str
    bill: str
    on: date


Doc = LessonDoc | ResultDoc | WithdrawnDoc


# --- Writing -------------------------------------------------------------------------------------

# Meko cuts a document into pieces of about 1,000 characters, its name and heading included, and a
# lesson in two pieces is read by no one. The longest lesson that can be kept stays under this.
ONE_PIECE: Final = 930


def write(doc: Doc) -> str:
    """The document as Markdown: always the same words for the same fields."""
    if isinstance(doc, LessonDoc):
        lesson, t = doc.lesson, doc.lesson.terms
        lines = [
            f"# A way to pay {lesson.about}",
            "",
            f"Ask for {lesson.ask_for}. The terms: {terms_words(t)}.",
            "",
            f"- Place: {lesson.place}",
            f"- Bill: {lesson.bill}",
            f"- Ask for: {lesson.ask_for}",
            f"- Paid now: {share(t.down)}",
            f"- Payments after that: {t.months}",
            f"- Added every month: {share(t.monthly)} of the loan",
            f"- Kept by the lender first: {share(t.kept)} of the loan",
            f"- Learned on: {day(lesson.learned_on)}",
            f"- Shared by: {doc.shared_by}",
            f"- Lesson: {lesson.ref}",
            "",
            "What it cost to learn this, and who paid it, stays private.",
        ]
    elif isinstance(doc, ResultDoc):
        lines = [
            f"# How a lesson went: {BILL_WORDS[doc.bill]} at {doc.place}",
            "",
            WENT[doc.outcome],
            "",
            f"- Place: {doc.place}",
            f"- Bill: {doc.bill}",
            f"- Result: {doc.outcome}",
            f"- On: {day(doc.on)}",
            f"- Lesson: {doc.lesson}",
            f"- Report: {doc.report}",
        ]
    else:
        lines = [
            f"# Withdrawn: a way to pay {BILL_WORDS[doc.bill]} at {doc.place}",
            "",
            "The lesson shared about this place no longer holds. Don't count on its terms.",
            "",
            f"- Place: {doc.place}",
            f"- Bill: {doc.bill}",
            f"- Withdrawn on: {day(doc.on)}",
            f"- Lesson: {doc.lesson}",
        ]
    return "\n".join(lines) + "\n"


def filename(doc: Doc) -> str:
    """Meko puts a document's name in what a search returns, so it says what the document is."""
    if isinstance(doc, LessonDoc):
        kind, place, ref = "lesson", doc.lesson.place, doc.lesson.ref
    elif isinstance(doc, ResultDoc):
        kind, place, ref = "lesson-result", doc.place, doc.report
    else:
        kind, place, ref = "lesson-withdrawn", doc.place, doc.lesson
    return f"{kind}-{slug(place)[:40].strip('-')}-{str(ref)[:8]}.md"


# --- Reading -------------------------------------------------------------------------------------

_LINE: Final = re.compile(r"^- ([A-Z][A-Za-z ]+): (.+)$", re.MULTILINE)
_OF_THE_LOAN: Final = " of the loan"


def _share(text: str) -> Decimal:
    return Decimal(text.removesuffix(_OF_THE_LOAN).removesuffix("%")) / 100


def _day(text: str) -> date:
    return datetime.strptime(text, "%b %d, %Y").date()


def _lesson(f: Mapping[str, str]) -> Doc:
    terms = Terms(
        _share(f["Paid now"]),
        int(f["Payments after that"]),
        _share(f["Added every month"]),
        _share(f["Kept by the lender first"]),
    )
    lesson = Lesson(
        uuid.UUID(f["Lesson"]), f["Place"], f["Bill"], f["Ask for"], terms, _day(f["Learned on"])
    )
    lesson_payload(lesson, shared_by=f["Shared by"])  # the same checks as one's own (V-20)
    return LessonDoc(lesson, f["Shared by"])


def _result(f: Mapping[str, str]) -> Doc:
    outcome = next((o for o in WENT if o == f["Result"]), None)
    if outcome is None or f["Bill"] not in BILL_WORDS:
        raise ValueError("not a result Kako writes")
    return ResultDoc(
        uuid.UUID(f["Lesson"]), uuid.UUID(f["Report"]), f["Place"], f["Bill"], outcome,
        _day(f["On"]),
    )  # fmt: skip


def _withdrawn(f: Mapping[str, str]) -> Doc:
    if f["Bill"] not in BILL_WORDS:
        raise ValueError("not a bill Kako writes about")
    return WithdrawnDoc(uuid.UUID(f["Lesson"]), f["Place"], f["Bill"], _day(f["Withdrawn on"]))


_KINDS: Final[tuple[tuple[str, Callable[[Mapping[str, str]], Doc]], ...]] = (
    ("A way to pay ", _lesson),
    ("How a lesson went: ", _result),
    ("Withdrawn: ", _withdrawn),
)
# Meko answers a search with the document's name on a line, its heading on a second, then the rest.
_FROM_MEKO: Final = re.compile(r"\ADocument: [^\n]*\n(?:Section: )?")


def read(text: str) -> Doc | None:
    """The document in a search result (or as uploaded), or None when it isn't exactly one Kako
    writes."""
    body = _FROM_MEKO.sub("# ", text, count=1).replace("# # ", "# ", 1)
    kind = next((k for start, k in _KINDS if body.startswith(f"# {start}")), None)
    if kind is None:
        return None
    try:
        doc = kind(dict(_LINE.findall(body)))
    except (KeyError, ValueError, ArithmeticError, PayloadError, TermsError):
        return None
    return doc if body.split() == write(doc).split() else None


# --- What is known of a lesson, from every document about it -------------------------------------


@dataclass(frozen=True)
class Found:
    """One shared lesson, with everything the shared documents say of it."""

    lesson: Lesson
    shared_by: str
    held: int
    failed: int
    last: tuple[date, Outcome] | None  # the newest result
    withdrawn_on: date | None
    disputed: bool  # two documents under its id say different things: neither counts

    @property
    def in_force(self) -> bool:
        return self.withdrawn_on is None and not self.disputed


def found_to_json(found: Found) -> dict[str, Any]:
    """A found lesson as plain JSON, its lesson as the document it was read from."""
    return {
        "document": write(LessonDoc(found.lesson, found.shared_by)),
        "held": found.held,
        "failed": found.failed,
        "last": None if found.last is None else [found.last[0].isoformat(), found.last[1]],
        "withdrawn_on": None if found.withdrawn_on is None else found.withdrawn_on.isoformat(),
        "disputed": found.disputed,
    }


def found_from_json(raw: Mapping[str, Any]) -> Found:
    doc = read(raw["document"])
    if not isinstance(doc, LessonDoc):
        raise ValueError("the kept document isn't a lesson")
    last, gone = raw["last"], raw["withdrawn_on"]
    return Found(
        lesson=doc.lesson,
        shared_by=doc.shared_by,
        held=raw["held"],
        failed=raw["failed"],
        last=None if last is None else (date.fromisoformat(last[0]), last[1]),
        withdrawn_on=None if gone is None else date.fromisoformat(gone),
        disputed=raw["disputed"],
    )


def gather(docs: Iterable[Doc]) -> tuple[Found, ...]:
    """Each shared lesson once: the last learned first, then by place and id. A result or a
    withdrawal about a lesson that isn't among the documents says nothing here."""
    every = list(dict.fromkeys(docs))
    lessons: dict[uuid.UUID, list[LessonDoc]] = {}
    for doc in every:
        if isinstance(doc, LessonDoc):
            lessons.setdefault(doc.lesson.ref, []).append(doc)
    found = []
    for ref, said in lessons.items():
        reports = {d.report: d for d in every if isinstance(d, ResultDoc) and d.lesson == ref}
        went = sorted(reports.values(), key=lambda d: (d.on, str(d.report)))
        gone = [d.on for d in every if isinstance(d, WithdrawnDoc) and d.lesson == ref]
        found.append(
            Found(
                lesson=said[0].lesson,
                shared_by=said[0].shared_by,
                held=sum(d.outcome == "held" for d in went),
                failed=sum(d.outcome == "failed" for d in went),
                last=(went[-1].on, went[-1].outcome) if went else None,
                withdrawn_on=min(gone) if gone else None,
                disputed=len(said) > 1,  # each differs somewhere, if only in who shared it
            )
        )
    return tuple(
        sorted(
            found,
            key=lambda f: (-f.lesson.learned_on.toordinal(), f.lesson.place, str(f.lesson.ref)),
        )
    )


def same_place(a: str, b: str) -> bool:
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def for_bill(found: Iterable[Found], place: str, bill: str) -> tuple[Found, ...]:
    """L-4: the lessons that count for a bill: this place, this kind of bill, still in force. A
    search finds what reads alike; only these three say whether it applies."""
    return tuple(
        f
        for f in found
        if f.in_force and f.lesson.bill == bill and same_place(f.lesson.place, place)
    )


def standing(found: Found) -> str:
    """How far to trust it, in a few words: a count of what happened, never a chance."""
    if found.disputed:
        return "two versions of it were shared, so it doesn't count"
    if found.withdrawn_on is not None:
        return f"withdrawn on {day(found.withdrawn_on)}"
    if found.last is None:
        return "heard, not tried by anyone yet"
    tries = found.held + found.failed
    times = "1 time" if tries == 1 else f"{tries} times"
    when, outcome = found.last
    note = "" if outcome == "held" else ", and it failed the last time"
    return f"held {found.held} of {times}, last tried on {day(when)}{note}"


__all__ = [
    "Doc",
    "Found",
    "LessonDoc",
    "Outcome",
    "ResultDoc",
    "WithdrawnDoc",
    "filename",
    "for_bill",
    "gather",
    "read",
    "same_place",
    "standing",
    "write",
]
