"""The commands of the test sets that need no household in Postgres: `kako lesson-test` and `kako
dream changes`, which replay their recordings and call the models only when asked to record, and
`kako results`, the one table of everything measured."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import sys
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from kako.settings import Settings, get_settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kako.agents.chat import ChatReply
    from kako.agents.journal import AskedCall
    from kako.agents.spend import LlmCallRecord, LlmLog
    from kako.evals.lesson_test import FamilyFor, KeptFinds, Result, Shared

# Meko calls a recording may make: 23 documents, their status until each is searchable, and the
# searches of 14 turns.
LESSON_TEST_CALLS: Final = 700


def settings_for_set(recording_name: str, max_usd: Decimal | None) -> Settings | None:
    """The settings a set with no household runs on: it replays its recording, and calls the models
    only when asked to record, within `max_usd`. None, said why, when it can't run."""
    from kako.demo.sessions import RECORDED_DIR

    settings = get_settings()
    recording = settings.recorded_responses or RECORDED_DIR / recording_name
    mode = "record" if settings.model_mode == "record" else "replay"
    settings = settings.model_copy(update={"model_mode": mode, "recorded_responses": recording})
    if max_usd is not None:
        if max_usd <= 0:
            print("--max-usd is above 0.", file=sys.stderr)
            return None
        cap = min(max_usd, settings.daily_spend_cap_usd)
        settings = settings.model_copy(update={"daily_spend_cap_usd": cap})
    elif mode == "record" and settings.database_url is None:
        # The daily cap adds up what `llm_call` holds: without it, only a cap for this run is left.
        print("KAKO_DATABASE_URL is not set: give this run a limit, --max-usd.", file=sys.stderr)
        return None
    return settings


class KeptReplies:
    """What a recording that stopped halfway already holds, as a journal: a request it has the reply
    to isn't sent, or paid for, again. Every call that is made is logged as always."""

    def __init__(self, path: Path, log: LlmLog) -> None:
        from kako.agents.recorded import read_recording

        self._log = log
        self._kept = {
            (c.key, c.request_sha256): c.reply for c in read_recording(path).values()
        }  # fmt: skip

    def finished(self, key: str, request_sha256: str) -> ChatReply | None:
        return self._kept.get((key, request_sha256))

    async def asked(self, call: AskedCall) -> None:
        del call

    async def settled(
        self, call: AskedCall, record: LlmCallRecord, reply: ChatReply | None
    ) -> None:
        del call, reply  # the recording keeps the reply
        await self._log.write(record)


def add_parser(commands: Any) -> None:
    lesson_test = commands.add_parser(
        "lesson-test",
        help="the three-way test: the same bills asked with no lesson, with the lesson found "
        "through Meko and with it pasted in, scored in code. It replays "
        "data/recorded/lesson-test.json with no Meko and no model; only KAKO_MODEL_MODE=record "
        "calls the models, and local Meko",
    )
    lesson_test.add_argument("--only", help="bill ids, such as l1,t4")
    lesson_test.add_argument(
        "--max-usd",
        type=Decimal,
        help="stop before this run's model calls pass this many US dollars, never above the daily "
        "cap; needed to record without a database, which holds the day's spend",
    )
    lesson_test.add_argument(
        "--save",
        action="store_true",
        help="write the report to data/test-set/results/lessons.json (every bill only)",
    )

    results = commands.add_parser(
        "results",
        help="everything Kako measured in one table, misses included, read from the saved results "
        "with no database, no Meko and no model; exit 1 if docs/results.md or the README differs",
    )
    results.add_argument(
        "--write", action="store_true", help="write docs/results.md and the README's table again"
    )


def run(args: argparse.Namespace) -> int:
    if args.command == "results":
        return _results(write=args.write)
    return asyncio.run(_lesson_test(args.only, max_usd=args.max_usd, save=args.save))


def _results(*, write: bool) -> int:
    from kako.evals import table
    from kako.evals.results import ResultsError

    try:
        rows = table.measures()
        if write:
            table.write(rows)
        stale = table.out_of_date(rows)
    except ResultsError as exc:
        print(f"The results can't be put in one table: {exc}", file=sys.stderr)
        return 1
    for m in rows:
        print(f"{m.question}\n  {m.result}{f' ({m.when})' if m.when else ''}")
        for line in m.beside:
            print(f"  Beside it: {line}")
        for miss in m.misses:
            print(f"  Missed: {miss}")
    for path in stale:
        print(f"{path.name} says something else: kako results --write", file=sys.stderr)
    return 1 if stale else 0


@contextlib.asynccontextmanager
async def _family(
    settings: Settings, engine: AsyncEngine | None, shared: Sequence[Shared], finds: KeptFinds
) -> AsyncIterator[FamilyFor]:
    """Where the Meko run finds the family's lessons: what was kept, or, to record, the shared
    datapack with every lesson put there first."""
    if settings.model_mode != "record":
        yield finds.replaying
        return
    from kako.db.meko_log import DbCallLog
    from kako.evals.lesson_test import HOUSEHOLD, LessonTestError, share_all
    from kako.lessons.share import find_lessons, shared_settings
    from kako.meko.mcp import open_meko
    from kako.meko.quota import MemoryCallLog

    if settings.meko_target != "local":
        raise LessonTestError("recording shares made-up lessons: it runs on local Meko only")
    log = DbCallLog(engine) if engine is not None else MemoryCallLog()
    async with open_meko(shared_settings(settings), log, max_calls=LESSON_TEST_CALLS) as meko:
        count = await share_all(meko, shared, wait=partial(asyncio.sleep, 3))
        print(f"{count} documents searchable in the shared datapack.", file=sys.stderr, flush=True)
        yield lambda case_id: finds.keeping(case_id, partial(find_lessons, meko, HOUSEHOLD))


async def _lesson_test(only: str | None, *, max_usd: Decimal | None, save: bool) -> int:
    from kako.agents.chat import ModelError
    from kako.agents.model_manager import ModelManager, chat_backend
    from kako.agents.spend import MemoryLlmLog
    from kako.db.engine import make_engine
    from kako.db.llm_log import DbLlmLog
    from kako.evals.lesson_test import (
        RESULTS,
        CountedLog,
        KeptFinds,
        LessonTestError,
        read_cases,
        render,
        run_lesson_test,
    )
    from kako.lessons.share import LessonsOff
    from kako.meko.client import MekoError

    settings = settings_for_set("lesson-test.json", max_usd)
    if settings is None:
        return 1
    if save and only:
        print("--save writes every bill: leave out --only.", file=sys.stderr)
        return 1
    try:
        shared, cases = read_cases()
    except LessonTestError as exc:
        print(f"The bills can't be read: {exc}", file=sys.stderr)
        return 1
    if only:
        wanted = {c.strip() for c in only.split(",") if c.strip()}
        unknown = wanted - {c.id for c in cases}
        if unknown:
            print(f"No such bills: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 1
        cases = tuple(c for c in cases if c.id in wanted)
    try:
        backend = chat_backend(settings)
    except ModelError as exc:
        print(f"No model to ask: {exc}", file=sys.stderr)
        return 1

    def progress(r: Result) -> None:
        verdict = r.error or (r.verdict.led if r.verdict else "no answer")
        print(f"{r.case.id}, {r.arm}: {verdict}", file=sys.stderr, flush=True)

    mode = settings.model_mode
    url = settings.database_url if mode == "record" else None
    engine = make_engine(url) if url is not None else None
    log = CountedLog(DbLlmLog(engine) if engine is not None else MemoryLlmLog())
    try:
        async with _family(
            settings, engine, shared, KeptFinds(fresh=mode == "record" and not only)
        ) as family:
            report = await run_lesson_test(
                ModelManager(settings, backend, log),
                log,
                cases,
                family,
                mode=mode,
                at=datetime.now(UTC),
                progress=progress,
            )
    except (LessonTestError, LessonsOff, MekoError) as exc:
        print(f"The lessons can't be shared: {exc}", file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            await engine.dispose()
    print(render(report))
    failed = sum(r.error is not None for r in report.results)
    if failed:
        print(f"{failed} answers failed: each counts as a miss.", file=sys.stderr)
    # Saved all the same: what was recorded is shown, whatever it says (docs/tuning-log.md, 26).
    if save:
        RESULTS.write_text(
            json.dumps(report.as_json(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"Saved {RESULTS}")
    return 1 if failed else 0


async def dream_changes(only: str | None, *, runs: int, max_usd: Decimal | None, save: bool) -> int:
    from dataclasses import replace

    from kako.agents.chat import ModelError
    from kako.agents.model_manager import ModelManager, chat_backend
    from kako.agents.spend import MemoryLlmLog
    from kako.db.engine import make_engine
    from kako.db.llm_log import DbLlmLog
    from kako.evals.changes import (
        RESULTS,
        ChangeResult,
        ChangeSetError,
        read_change_set,
        render_changes,
        run_changes,
    )

    settings = settings_for_set("changes.json", max_usd)
    if settings is None:
        return 1
    if save and only:
        print("--save writes every change: leave out --only.", file=sys.stderr)
        return 1
    try:
        cases = read_change_set()
    except ChangeSetError as exc:
        print(f"The changes can't be read: {exc}", file=sys.stderr)
        return 1
    if only:
        wanted = {c.strip() for c in only.split(",") if c.strip()}
        unknown = wanted - {c.id for c in cases}
        if unknown:
            print(f"No such changes: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 1
        cases = tuple(c for c in cases if c.id in wanted)
    try:
        backend = chat_backend(settings)
    except ModelError as exc:
        print(f"No model to ask: {exc}", file=sys.stderr)
        return 1

    def progress(r: ChangeResult) -> None:
        print(
            f"{r.case.id} run {r.run}: {'ok' if r.right else 'MISS'}", file=sys.stderr, flush=True
        )

    started = datetime.now(UTC)
    mode = settings.model_mode
    url = settings.database_url if mode == "record" else None
    engine = make_engine(url) if url is not None else None
    try:
        log = DbLlmLog(engine) if engine is not None else MemoryLlmLog()
        report = await run_changes(
            ModelManager(settings, backend, log),
            cases,
            runs=runs,
            mode=mode,
            at=started,
            progress=progress,
        )
        report = replace(report, cost_usd=await log.spent_since(started))
    finally:
        if engine is not None:
            await engine.dispose()
    print(render_changes(report))
    if save:
        RESULTS.write_text(
            json.dumps(report.as_json(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"Saved {RESULTS}")
    return 0 if report.passed else 1


async def dream_families(
    only: str | None,
    *,
    max_usd: Decimal | None,
    save: bool,
    missing: bool = False,
    which: str = "1",
) -> int:
    from dataclasses import replace

    from kako.agents.chat import ModelError
    from kako.agents.model_manager import ModelManager, SpendRefused, chat_backend
    from kako.agents.spend import MemoryLlmLog
    from kako.db.engine import make_engine
    from kako.db.llm_log import DbLlmLog
    from kako.evals.families import (
        TESTS,
        FamilySetError,
        MonthResult,
        read_families,
        render_families,
        run_families,
    )

    test = TESTS[which]
    settings = settings_for_set(f"{test.name}.json", max_usd)
    if settings is None:
        return 1
    if save and only:
        print("--save writes every family: leave out --only.", file=sys.stderr)
        return 1
    recording = settings.recorded_responses
    if missing and (settings.model_mode != "record" or recording is None):
        print("--missing goes on with a recording: KAKO_MODEL_MODE=record.", file=sys.stderr)
        return 1
    try:
        cases = read_families(test=test)
    except FamilySetError as exc:
        print(f"The families can't be read: {exc}", file=sys.stderr)
        return 1
    if only:
        wanted = {c.strip() for c in only.split(",") if c.strip()}
        unknown = wanted - {c.id for c in cases}
        if unknown:
            print(f"No such families: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 1
        cases = tuple(c for c in cases if c.id in wanted)
    try:
        backend = chat_backend(settings)
    except ModelError as exc:
        print(f"No model to ask: {exc}", file=sys.stderr)
        return 1

    def progress(r: MonthResult) -> None:
        said = "corrected" if r.corrected else "ok"
        print(f"{r.family.id} month {r.month}, {r.way}: {said}", file=sys.stderr, flush=True)

    started = datetime.now(UTC)
    mode = settings.model_mode
    url = settings.database_url if mode == "record" else None
    engine = make_engine(url) if url is not None else None
    try:
        log = DbLlmLog(engine) if engine is not None else MemoryLlmLog()
        kept = KeptReplies(recording, log) if missing and recording is not None else None
        report = await run_families(
            ModelManager(settings, backend, log, journal=kept),
            cases,
            mode=mode,
            at=started,
            test=test,
            progress=progress,
        )
        report = replace(report, cost_usd=await log.spent_since(started))
    except SpendRefused as exc:
        print(f"Stopped at the spending cap, with no score: {exc}", file=sys.stderr)
        print("What was answered is kept: --missing asks only for the rest.", file=sys.stderr)
        return 1
    except ModelError as exc:
        print(f"The recording can't be read: {exc}", file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            await engine.dispose()
    print(render_families(report))
    if save:
        test.results.write_text(
            json.dumps(report.as_json(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"Saved {test.results}")
    if mode == "record":  # it was recorded: whether it met its marks is for whoever reads it
        return 1 if report.failed else 0
    return 0 if report.passed else 1
