"""`kako lessons`: what a person learned, tried against what really happened, shared word for word,
and withdrawn when it no longer holds (docs/data-model.md, "Lessons").
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Final, Literal

from kako.facts.proposals import LESSON_BILLS

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncConnection

    from kako.lessons.kept import Kept, Relied
    from kako.lessons.share import LessonReport

TERMS: Final = ("NOW", "PAYMENTS", "A_MONTH", "KEPT")
TERMS_HELP: Final = (
    "the share paid now, how many monthly payments after that, the flat rate a month on the loan "
    "and the share the lender keeps, such as 30%% 6 0%% 0%%"
)


def add_parser(commands: Any) -> None:
    lessons = commands.add_parser(
        "lessons",
        help="what someone learned about paying a bill at a place: keep it, try it against a real "
        "bill, share it with the family, withdraw it",
    )
    subs = lessons.add_subparsers(dest="lesson_command", required=True)
    listed = subs.add_parser("list", help="the lessons the household keeps, and how each went")
    learn = subs.add_parser(
        "learn", help="a lesson in a person's own words, held for a yes (kako proposals approve)"
    )
    _about(learn)
    learn.add_argument("--ask-for", required=True, help='what to ask for: "a promissory note"')
    learn.add_argument("--terms", nargs=4, required=True, metavar=TERMS, help=TERMS_HELP)
    learn.add_argument("--by", required=True, help="who learned it, by name")
    learn.add_argument(
        "--words", required=True, help="how they tell it: every number must be in it; never shared"
    )
    learn.add_argument("--on", type=date.fromisoformat, help="the day (default: as-of date)")
    test = subs.add_parser(
        "test",
        help="the engine sets the lesson beside a bill that was really paid; if it would have been "
        "better, it is offered for sharing",
    )
    test.add_argument("lesson", help="the lesson's id, or its start")
    test.add_argument("--bill", required=True, help="what the bill was, such as 60000")
    test.add_argument("--paid", nargs=4, required=True, metavar=TERMS, help=TERMS_HELP)
    test.add_argument("--on", type=date.fromisoformat, help="the day it was paid")
    test.add_argument(
        "--known-at",
        type=datetime.fromisoformat,
        help="as Kako knew it before the bill, such as 2026-11-27T18:00+08:00",
    )
    find = subs.add_parser("find", help="lessons others in the family shared about a bill")
    _about(find)
    find.add_argument("--keep", metavar="ID", help="propose to keep this one (then approve it)")
    went = subs.add_parser("went", help="how a lesson went at the desk")
    went.add_argument("lesson")
    went.add_argument("outcome", choices=("held", "failed"))
    went.add_argument("--by", required=True, help="the adult who tried it, by name")
    went.add_argument("--words", required=True, help="what happened: stays in the household")
    went.add_argument(
        "--tell-others",
        action="store_true",
        help="tell the family that it held or failed, where and when, and nothing else",
    )
    went.add_argument("--on", type=date.fromisoformat, help="the day (default: as-of date)")
    used = subs.add_parser("used", help="a decision or a plan of the household's rests on a lesson")
    used.add_argument("lesson")
    row = used.add_mutually_exclusive_group(required=True)
    row.add_argument("--decision", type=uuid.UUID)
    row.add_argument("--plan", type=uuid.UUID)
    used.add_argument("--on", type=date.fromisoformat, help="the day (default: as-of date)")
    gone = subs.add_parser(
        "withdraw",
        help="a lesson no longer holds: your own is taken back for everyone, another's stops "
        "counting here; names every plan and decision that used it",
    )
    gone.add_argument("lesson")
    gone.add_argument("--by", required=True, help="the adult who says so, by name")
    gone.add_argument("--words", required=True, help="why: stays in the household")
    gone.add_argument("--on", type=date.fromisoformat, help="the day (default: as-of date)")
    sync = subs.add_parser(
        "sync",
        help="bring the shared datapack in line, and learn which lessons others withdrew",
    )
    for sub in (listed, learn, test, find, went, used, gone, sync):
        sub.add_argument("--household", type=uuid.UUID, help="needed when there are several")


def _about(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("place", help='where: "San Roque Hospital"')
    sub.add_argument("--bill-kind", dest="kind", choices=LESSON_BILLS, default="hospital")


def run(args: argparse.Namespace) -> int:
    from kako.cli import _connected
    from kako.db.lesson_store import LessonError
    from kako.db.proposal_store import ProposalError
    from kako.engine import EngineInputError
    from kako.engine.ways import TermsError
    from kako.facts.proposals import PayloadError
    from kako.health import safe_error
    from kako.lessons.share import LessonsOff
    from kako.meko.client import MekoError

    async def work(conn: AsyncConnection) -> int:
        try:
            return await _run(conn, args)
        except (LessonError, ProposalError, PayloadError, TermsError, LessonsOff) as exc:
            await conn.rollback()
            print(str(exc), file=sys.stderr)
        except EngineInputError as exc:
            await conn.rollback()
            print(f"The engine can't read these facts: {exc}", file=sys.stderr)
        except MekoError as exc:
            print(f"Meko didn't answer: {safe_error(exc)}", file=sys.stderr)
        return 1

    known_at = getattr(args, "known_at", None)
    if known_at is not None and known_at.tzinfo is None:
        print("--known-at needs its time zone, such as +08:00.", file=sys.stderr)
        return 1
    return asyncio.run(_connected(work))


async def _run(conn: AsyncConnection, args: argparse.Namespace) -> int:
    from sqlalchemy import select

    from kako.cli import _household
    from kako.db import lesson_store as store
    from kako.db.models import Household
    from kako.db.moment import write_moment
    from kako.planning.lessons import kept_lines, relied_lines

    chosen = await _household(conn, args.household)
    if chosen is None:
        return 1
    if args.lesson_command == "sync":
        return await _sync(conn, chosen)
    if args.lesson_command == "find":
        return await _find(conn, chosen, args)
    table = Household.__table__
    as_of = (
        await conn.execute(select(table.c.as_of_date).where(table.c.id == chosen))
    ).scalar_one()
    if args.lesson_command == "list":
        kept = await store.read_lessons(conn, chosen)
        for k in kept:
            print("\n".join(kept_lines(k)))
        print(f"{len(kept)} lesson(s)." if kept else "No lessons yet.")
        return 0
    on, now = args.on or as_of, await write_moment(conn, chosen)
    if args.lesson_command == "learn":
        return await _learn(conn, chosen, args, on, now)
    lesson = await _named(conn, chosen, args.lesson)
    if args.lesson_command == "test":
        return await _test(conn, chosen, lesson, args, on, now)
    if args.lesson_command == "used":
        kind: Literal["plan", "decision"] = "plan" if args.plan else "decision"
        row_id = args.plan or args.decision
        new = await store.mark_used(
            conn, chosen, lesson.id, kind=kind, row_id=row_id, on=on, now=now
        )
        await conn.commit()
        print(f"The {kind} rests on it." if new else f"The {kind} was already said to rest on it.")
        return 0
    person = await _person(conn, chosen, args.by)
    if args.lesson_command == "went":
        await store.record_result(
            conn, chosen, lesson.id, args.outcome, words=args.words, person_id=person,
            tell_others=args.tell_others, on=on, now=now,
        )  # fmt: skip
        await conn.commit()
        print(f"Kept: it {args.outcome}.")
        relied: tuple[Relied, ...] = ()
    else:
        relied = await store.withdraw(
            conn, chosen, lesson.id, words=args.words, person_id=person, on=on, now=now
        )
        await conn.commit()
        print(f"Withdrawn: it no longer counts {'for anyone' if lesson.own else 'here'}.")
        print("\n".join(relied_lines(relied)))
    return await _sync(conn, chosen, quiet=True)


async def _named(conn: AsyncConnection, household_id: uuid.UUID, typed: str) -> Kept:
    from kako.db.lesson_store import LessonError, read_lessons
    from kako.planning.lessons import pick

    kept = pick([(str(k.id), k) for k in await read_lessons(conn, household_id)], typed)
    if kept is None:
        raise LessonError(f"No single lesson's id starts with {typed} (kako lessons list).")
    return kept


async def _person(conn: AsyncConnection, household_id: uuid.UUID, name: str) -> uuid.UUID:
    from kako.api.proposals import people
    from kako.db.lesson_store import LessonError

    person = (await people(conn, household_id)).get(name.strip().lower())
    if person is None:
        raise LessonError(f"No one called {name} in the household.")
    return person


async def _learn(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    args: argparse.Namespace,
    on: date,
    now: datetime,
) -> int:
    from kako.db.lesson_store import propose_lesson
    from kako.lessons.model import Lesson
    from kako.planning.ways import read_terms

    lesson = Lesson(household_id, args.place, args.kind, args.ask_for, read_terms(*args.terms), on)
    person = await _person(conn, household_id, args.by)
    made = await propose_lesson(
        conn, household_id, lesson, words=args.words, person_id=person, now=now
    )
    await conn.commit()
    print(
        f"Waiting for a yes: kako proposals approve {made.proposal_id} --by {args.by}"
        if made.created
        else f"Already told: proposal {made.proposal_id}."
    )
    return 0


async def _test(
    conn: AsyncConnection,
    household_id: uuid.UUID,
    lesson: Kept,
    args: argparse.Namespace,
    on: date,
    now: datetime,
) -> int:
    from kako.db.fact_store import load_entities
    from kako.db.lesson_store import offer_to_share, try_lesson
    from kako.planning.lessons import tried_words
    from kako.planning.ways import read_bill, read_terms, table, way_row

    bill = read_bill(args.bill)
    result, was, would = await try_lesson(
        conn, household_id, lesson.id, bill=bill, paid=read_terms(*args.paid, bill=bill),
        on=on, known_at=args.known_at, now=now,
    )  # fmt: skip
    names = {e.id: e for e in await load_entities(conn, household_id)}
    print("\n".join(table([way_row(w, names) for w in (was, would)])))
    print(
        f"The lesson's way: {tried_words(result)}. {'Passed' if result.passed else 'Not passed'}."
    )
    if result.passed and lesson.own:
        made = await offer_to_share(conn, household_id, lesson.id, now=now)
        if made.created:
            print(
                "Offered to the family, word for word as `kako proposals list` shows it: kako "
                f"proposals approve {made.proposal_id} --by NAME --confirm-promotion"
            )
    await conn.commit()
    return 0


async def _find(conn: AsyncConnection, household_id: uuid.UUID, args: argparse.Namespace) -> int:
    from kako.db.lesson_store import LessonError, propose_received, read_lessons
    from kako.db.moment import write_moment
    from kako.lessons.model import BILL_WORDS
    from kako.lessons.share import FIND_CALLS, find_lessons, open_shared
    from kako.planning.lessons import found_lines, pick
    from kako.settings import get_settings

    async with open_shared(conn.engine, get_settings(), max_calls=FIND_CALLS) as meko:
        found = await find_lessons(meko, household_id, args.place, args.kind)
    if args.keep:
        one = pick([(str(f.lesson.ref), f) for f in found], args.keep)
        if one is None:
            raise LessonError(f"No single lesson found starts with {args.keep}.")
        now = await write_moment(conn, household_id)
        made = await propose_received(conn, household_id, one, now=now)
        await conn.commit()
        print(f"Waiting for a yes: kako proposals approve {made.proposal_id} --by NAME")
        return 0
    kept = {k.lesson.ref for k in await read_lessons(conn, household_id)}
    for f in found:
        print("\n".join(found_lines(f)))
        if f.lesson.ref in kept:
            print("  Already kept here.")
    if not found:
        about = f"{BILL_WORDS[args.kind]} at {args.place}"
        print(f"Nobody in the family has shared a lesson about {about} that still holds.")
    return 0


async def _sync(conn: AsyncConnection, household_id: uuid.UUID, *, quiet: bool = False) -> int:
    """`quiet`: after something else was kept, so no shared datapack is nothing to report."""
    from kako.lessons.share import LessonsOff, sync_with
    from kako.settings import get_settings

    try:
        report = await sync_with(conn.engine, get_settings(), household_id, now=datetime.now(UTC))
    except LessonsOff:
        if quiet:
            return 0
        raise
    return tell(report)


async def after_approval(conn: AsyncConnection, household_id: uuid.UUID) -> None:
    """An approval may have been one to share a lesson: carry it out. It never undoes the approval;
    `kako lessons sync` does later what couldn't be done now."""
    from kako.health import safe_error
    from kako.lessons.share import lessons_owed
    from kako.meko.client import MekoError

    if not any(o.kind != "check" for o in await lessons_owed(conn, household_id)):
        return
    try:
        await _sync(conn, household_id, quiet=True)
    except MekoError as exc:
        print(
            f"Lessons weren't shared yet: {safe_error(exc)}. Run `kako lessons sync` once Meko is "
            "reachable.",
            file=sys.stderr,
        )


def tell(report: LessonReport) -> int:
    """What a run did, printed; 1 if anything went wrong."""
    from kako.planning.lessons import headline, relied_lines

    if report.busy:
        print("Lessons: another run is at it; nothing done here.")
        return 0
    print(
        f"Lessons: {report.shared} shared, results told: {report.told}, {report.withdrawn} taken "
        f"back, {len(report.ended)} withdrawn by others, {report.waiting} left for the next run."
    )
    for kept, relied in report.ended:
        print(f"{kept.shared_by} withdrew: {headline(kept.lesson)}")
        print("\n".join(relied_lines(relied)))
    for problem in report.problems:
        print(f"- {problem}", file=sys.stderr)
    return 1 if report.problems else 0


__all__ = ["add_parser", "after_approval", "run", "tell"]
