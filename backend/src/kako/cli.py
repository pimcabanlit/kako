"""The `kako` command: `uv run kako --help`."""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kako.agents import turn_commands
from kako.breaking import commands as break_commands
from kako.evals import commands as eval_commands
from kako.evals.commands import dream_changes, dream_families, settings_for_set
from kako.facts.proposals import LESSON_BILLS
from kako.lessons import commands as lesson_commands
from kako.settings import Settings, get_settings

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from sqlalchemy.ext.asyncio import AsyncConnection

    from kako.demo.mode import Learned, Replayed
    from kako.engine.figures import Figure
    from kako.gaps.store import VerifyReport

MIGRATIONS = Path(__file__).parent / "db" / "migrations"
LOOPBACK = frozenset({"127.0.0.1", "localhost"})  # the API's Host check allows these


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kako", description="Kako's backend commands.")
    commands = parser.add_subparsers(dest="command", required=True)

    api = commands.add_parser("api", help="run the API on http://127.0.0.1:8000/api/v1")
    api.add_argument(
        "--host", default="127.0.0.1", help="a loopback address only, until there is sign-in"
    )
    api.add_argument("--port", type=int, default=8000)
    api.add_argument("--reload", action="store_true", help="restart on code changes")

    commands.add_parser("migrate", help="bring the database to the latest schema (Alembic)")
    commands.add_parser(
        "check-models",
        help="settings, sign-in, and one tiny call per model (Claude, or Foundry deployments)",
    )

    demo = commands.add_parser("demo", help="the synthetic demo household")
    demo_commands = demo.add_subparsers(dest="demo_command", required=True)
    load = demo_commands.add_parser(
        "load", help="load data/demo-household (the seed) into a database that doesn't hold it"
    )
    load.add_argument(
        "--through",
        type=datetime.fromisoformat,
        help="also replay the approved changes up to this time, such as 2026-12-01T12:00+08:00",
    )
    load.add_argument("--data", type=Path, help="the demo folder (default: data/demo-household)")
    upload = demo_commands.add_parser(
        "upload",
        help="upload the demo's statements and reference documents to Meko's knowledge base",
    )
    upload.add_argument("--data", type=Path, help="the demo folder (default: data/demo-household)")
    run = demo_commands.add_parser(
        "run",
        help="demo mode: the demo household with its whole story, its documents in local Meko, "
        "and the scripted sessions replayed from recordings (no Azure settings needed)",
    )
    run.add_argument(
        "--test-set",
        action="store_true",
        help="also replay the agent test set for each architecture that has its recording",
    )
    run.add_argument(
        "--strict",
        action="store_true",
        help="refuse a call whose request differs from its recording (by default its reply is "
        "replayed and the difference reported)",
    )
    run.add_argument(
        "--without-learning",
        action="store_true",
        help="leave out what dreaming learns in the story (the habit and what is shared with "
        "it), on an empty database: the household for `kako test-set --without-preference`",
    )
    run.add_argument(
        "--save-effect",
        action="store_true",
        help="write what Kako recommended in the session after dreaming learned to "
        "data/test-set/results/session-habit.json: this run's side, with or without the habit",
    )
    run.add_argument(
        "--your-turn",
        action="store_true",
        help="stop at the last session's plan and leave the choice on it to you: accept an option "
        "in the web app (needs no model)",
    )

    record = demo_commands.add_parser(
        "record",
        help="record one scripted session on the models, on an empty database and local Meko "
        "(KAKO_MODEL_MODE=record: it spends; log a prediction in docs/tuning-log.md first)",
    )
    record.add_argument("session", help="the session file's name, such as session-4")
    record.add_argument(
        "--without-learning",
        action="store_true",
        help="record it on a household where dreaming learned nothing (its recording_without)",
    )

    validate = commands.add_parser(
        "validate",
        help="rules V-01 to V-08, V-16, V-18 and V-19 over a household's facts; exit 1 on any",
    )
    validate.add_argument("--household", type=uuid.UUID, help="needed when there are several")

    figures = commands.add_parser("figures", help="compute a household's figures")
    figures.add_argument("--household", type=uuid.UUID, help="needed when there are several")
    figures.add_argument(
        "--on", type=date.fromisoformat, help="the date (default: the household's as-of date)"
    )
    figures.add_argument(
        "--known-at",
        type=datetime.fromisoformat,
        help="as Kako knew it then, such as 2026-09-15T18:00+08:00 (default: everything)",
    )
    figures.add_argument("--save", action="store_true", help="store the run and its figures")

    path = commands.add_parser(
        "path",
        help="the household month by month at its plan, to the month a goal that waits is reached",
    )
    path.add_argument("--household", type=uuid.UUID, help="needed when there are several")
    path.add_argument(
        "--on", type=date.fromisoformat, help="the date (default: the household's as-of date)"
    )
    path.add_argument(
        "--known-at",
        type=datetime.fromisoformat,
        help="as Kako knew it then, such as 2026-09-15T18:00+08:00 (default: everything)",
    )
    path.add_argument("--months", type=int, help="stop after this many months")
    path.add_argument("--facts", type=int, metavar="MONTH", help="every fact that month read")

    real = commands.add_parser(
        "months",
        help="each real month beside what Kako held for it, and what the months say",
    )
    real.add_argument("--household", type=uuid.UUID, help="needed when there are several")
    real.add_argument(
        "--on", type=date.fromisoformat, help="the date (default: the household's as-of date)"
    )
    real.add_argument(
        "--known-at",
        type=datetime.fromisoformat,
        help="as Kako knew it then, such as 2026-12-01T18:00+08:00 (default: now)",
    )
    real.add_argument(
        "--propose",
        action="store_true",
        help="a pending proposal for each number the months are the better guide to",
    )
    real.add_argument(
        "--test",
        action="store_true",
        help="hold the rule to made-up families instead: no database, no model",
    )
    real.add_argument("--save", action="store_true", help="with --test: data/test-set/results/")

    bill = commands.add_parser(
        "bill",
        help="one bill paid in different ways: what each costs, and what it does to the goal's day",
    )
    bill.add_argument("amount", help="the bill in pesos, such as 70000")
    bill.add_argument(
        "--offer",
        nargs=5,
        action="append",
        default=[],
        metavar=("NAME", "NOW", "PAYMENTS", "A_MONTH", "KEPT"),
        help="a way to pay besides all of it now: its name, the share paid now, how many monthly "
        "payments after that, the flat rate a month on the loan and the share the lender keeps, "
        'such as --offer "Lending app" 0%% 6 6%% 15%%',
    )
    bill.add_argument(
        "--at",
        help='where the bill is, such as "San Roque Hospital": adds the ways the household\'s '
        "lessons say this place accepts (kako lessons)",
    )
    bill.add_argument(
        "--bill-kind",
        dest="kind",
        choices=LESSON_BILLS,
        default="hospital",
        help="with --at: what kind of bill it is (default: hospital)",
    )
    bill.add_argument("--household", type=uuid.UUID, help="needed when there are several")
    bill.add_argument(
        "--on", type=date.fromisoformat, help="the bill's day (default: the household's as-of date)"
    )
    bill.add_argument(
        "--known-at",
        type=datetime.fromisoformat,
        help="as Kako knew it then, such as 2026-11-28T18:00+08:00 (default: everything)",
    )

    every = commands.add_parser(
        "every-plan",
        help="every plan that fits in a sentence, tried month by month and through every bad "
        "month, beside today's: when each is done, its interest, and how often it comes up short",
    )
    every.add_argument(
        "--bill", help="the bill tried, in pesos (default: three months of essential spending)"
    )
    every.add_argument(
        "--without",
        type=int,
        choices=range(13),
        default=3,
        metavar="MONTHS",
        help="how long the largest pay stops (default: 3; 0: it never does)",
    )
    every.add_argument("--household", type=uuid.UUID, help="needed when there are several")
    every.add_argument(
        "--on", type=date.fromisoformat, help="the date (default: the household's as-of date)"
    )
    every.add_argument(
        "--known-at",
        type=datetime.fromisoformat,
        help="as Kako knew it then, such as 2026-12-03T18:00+08:00 (default: everything)",
    )

    ask = commands.add_parser(
        "ask",
        help="one planning turn: the orchestrator and specialists answer a message "
        "(KAKO_MODEL_MODE: live, record or replay)",
    )
    ask.add_argument("message", help="what the household says")
    ask.add_argument("--household", type=uuid.UUID, help="needed when there are several")
    ask.add_argument(
        "--on", type=date.fromisoformat, help="the date (default: the household's as-of date)"
    )
    ask.add_argument(
        "--known-at",
        type=datetime.fromisoformat,
        help="as Kako knew it then, such as 2026-09-15T09:00+08:00 (default: everything)",
    )
    ask.add_argument("--title", default="Planning session", help="the session's title")
    ask.add_argument(
        "--seed",
        default="ask:t1",
        help="the turn's seed, which keys recorded responses (default: ask:t1)",
    )
    ask.add_argument("--no-meko", action="store_true", help="no Meko search for this turn")
    ask.add_argument("--by", help="who says it, by name: named on any change it proposes")

    test_set = commands.add_parser(
        "test-set",
        help="the agent test set: every question a turn on the demo household, scored in code. "
        "It replays data/recorded/test-set-<architecture>.json; only KAKO_MODEL_MODE=record calls "
        "the models (and records)",
    )
    test_set.add_argument(
        "--architecture",
        choices=("specialists", "single"),
        default="specialists",
        help="the orchestrator with its specialists, or the single-agent baseline",
    )
    test_set.add_argument("--only", help="question ids, such as q01,q07")
    test_set.add_argument(
        "--without-preference",
        action="store_true",
        help="the questions that expect the learned habit, on a household that never "
        "learned it (`kako demo run --without-learning`), from "
        "test-set-specialists-without-preference.json; --save writes "
        "data/test-set/results/preference.json beside the specialists' saved run",
    )
    test_set.add_argument("--household", type=uuid.UUID, help="needed when there are several")
    test_set.add_argument(
        "--save",
        action="store_true",
        help="write the report to data/test-set/results/<architecture>.json (whole set only)",
    )

    conversations = commands.add_parser(
        "conversations",
        help="the conversation test set: each conversation a session on the demo household, each "
        "turn scored in code. It replays data/recorded/conversations-<architecture>.json; only "
        "KAKO_MODEL_MODE=record calls the models (and records)",
    )
    conversations.add_argument(
        "--architecture",
        choices=("specialists", "single"),
        default="specialists",
        help="the orchestrator with its specialists, or the single-agent baseline",
    )
    conversations.add_argument(
        "--set",
        dest="which",
        choices=("conversations", "open"),
        default="conversations",
        help="the conversations (data/test-set/conversations.toml) or the open questions "
        "(open-questions.toml); each replays its own recording, <set>-<architecture>.json",
    )
    conversations.add_argument("--only", help="conversation ids, such as c01,c03")
    conversations.add_argument("--household", type=uuid.UUID, help="needed when there are several")
    conversations.add_argument(
        "--save",
        action="store_true",
        help="write the report to data/test-set/results/<set>-<architecture>.json",
    )

    dream = commands.add_parser(
        "dream",
        help="dreaming: after a session ends, propose what the household stated that Kako "
        "doesn't hold (pending until a person approves)",
    )
    dream_commands = dream.add_subparsers(dest="dream_command", required=True)
    end = dream_commands.add_parser("end", help="end a session and queue its dreaming run")
    end.add_argument("session", type=uuid.UUID, help="the session's id")
    end.add_argument(
        "--at", type=datetime.fromisoformat, help="when it ended, with its zone (default: now)"
    )
    dream_run = dream_commands.add_parser(
        "run",
        help="run the queued dreaming runs (or one session's), one at a time "
        "(KAKO_MODEL_MODE: live, record or replay)",
    )
    dream_run.add_argument("--session", type=uuid.UUID, help="only this session's run")
    dream_run.add_argument(
        "--at",
        type=datetime.fromisoformat,
        help="the time its proposals are made, with its zone (default: now)",
    )
    dream_settle = dream_commands.add_parser(
        "settle",
        help="carry out what each memory Meko extracted from a dreamed session comes to: linked "
        "to what a person approved, or deleted (V-14)",
    )
    dream_settle.add_argument(
        "--at",
        type=datetime.fromisoformat,
        help="the time of the links, with its zone (default: now)",
    )
    dream_check = dream_commands.add_parser(
        "check",
        help="V-14: every memory Meko extracted from a dreamed session is linked, waits on a "
        "pending proposal, or is gone from Meko; exit 1 if not",
    )
    dream_check.add_argument("--household", type=uuid.UUID, help="only this household's sessions")
    dream_eval = dream_commands.add_parser(
        "eval",
        help="dreaming's labelled set on the demo household, scored in code. It replays "
        "data/recorded/dreaming.json; only KAKO_MODEL_MODE=record calls the models (and records)",
    )
    dream_eval.add_argument("--only", help="case ids, such as d01,d03")
    dream_eval.add_argument("--household", type=uuid.UUID, help="needed when there are several")
    dream_eval.add_argument(
        "--save",
        action="store_true",
        help="write the report to data/dreaming/results.json (whole set only)",
    )
    dream_habits = dream_commands.add_parser(
        "habits",
        help="dreaming's habit set: made-up households, half with a habit nobody labelled and "
        "half traps, scored in code. It replays data/recorded/habits.json; only "
        "KAKO_MODEL_MODE=record calls the models (and records)",
    )
    dream_habits.add_argument("--only", help="household ids, such as h01,h03")
    dream_habits.add_argument(
        "--split",
        choices=("tune", "held"),
        default="held",
        help="the held-back half, which the pass mark is for (the default), or the tuning half",
    )
    dream_habits.add_argument("--runs", type=int, default=3, choices=range(1, 6), metavar="1-5")
    dream_habits.add_argument(
        "--max-usd",
        type=Decimal,
        help="stop before this run's model calls pass this many US dollars, never above the daily "
        "cap; needed to record without a database, which holds the day's spend",
    )
    dream_habits.add_argument(
        "--save",
        action="store_true",
        help="write the report to data/dreaming/habits-results.json (the held-back half only)",
    )
    dream_next = dream_commands.add_parser(
        "next",
        help="the next-choice test: whether knowing a household's habit helps Kako advise it, "
        "against knowing nothing and knowing its past choices, counted in code. It replays "
        "data/recorded/next-choices.json; only KAKO_MODEL_MODE=record calls the models",
    )
    dream_next.add_argument("--only", help="household ids, such as h01,h03")
    dream_next.add_argument("--runs", type=int, default=3, choices=range(1, 6), metavar="1-5")
    dream_next.add_argument(
        "--max-usd",
        type=Decimal,
        help="stop before this run's model calls pass this many US dollars, as for `habits`",
    )
    dream_next.add_argument(
        "--save",
        action="store_true",
        help="write the report to data/dreaming/next-choices-results.json (every household only)",
    )
    dream_change_set = dream_commands.add_parser(
        "changes",
        help="the trial of reading why a family changed a plan: a rule from now on, or only this "
        "time, scored in code. It replays data/recorded/changes.json; only "
        "KAKO_MODEL_MODE=record calls the models",
    )
    dream_change_set.add_argument("--only", help="change ids, such as k01,k09")
    dream_change_set.add_argument("--runs", type=int, default=3, choices=range(1, 6), metavar="1-5")
    dream_change_set.add_argument(
        "--max-usd",
        type=Decimal,
        help="stop before this run's model calls pass this many US dollars, as for `habits`",
    )
    dream_change_set.add_argument(
        "--save",
        action="store_true",
        help="write the report to data/dreaming/changes-results.json (every change only)",
    )
    dream_family_set = dream_commands.add_parser(
        "families",
        help="the full test of learning from being corrected: twelve made-up families, four months "
        "each, advised knowing nothing, their past changes or their approved rules, scored by the "
        "plans they still correct. It replays data/recorded/families.json; only "
        "KAKO_MODEL_MODE=record calls the models",
    )
    dream_family_set.add_argument("--only", help="family ids, such as f01,f09")
    dream_family_set.add_argument(
        "--set",
        choices=("1", "2"),
        default="1",
        help="2: the second test, twelve other families with three changed plans behind them, "
        "advised from their words or from their words and their rules",
    )
    dream_family_set.add_argument(
        "--max-usd",
        type=Decimal,
        help="stop before this run's model calls pass this many US dollars, as for `habits`",
    )
    dream_family_set.add_argument(
        "--save",
        action="store_true",
        help="write the report to data/dreaming/families-results.json (every family only)",
    )
    dream_family_set.add_argument(
        "--missing",
        action="store_true",
        help="with KAKO_MODEL_MODE=record: go on with a recording that stopped halfway, asking the "
        "models only what it has no reply to",
    )

    proposals = commands.add_parser(
        "proposals", help="what waits for the household's yes or no, and their decision"
    )
    proposal_commands = proposals.add_subparsers(dest="proposal_command", required=True)
    listed = proposal_commands.add_parser("list", help="the household's proposals")
    listed.add_argument(
        "--status",
        choices=("pending", "approved", "rejected", "expired", "all"),
        default="pending",
    )
    listed.add_argument("--household", type=uuid.UUID, help="needed when there are several")
    for action in ("approve", "reject"):
        decide = proposal_commands.add_parser(
            action,
            help=f"{action} proposals by id"
            + (" and write what each names, together" if action == "approve" else ""),
        )
        decide.add_argument("ids", nargs="+", type=uuid.UUID, help="the proposals' ids")
        decide.add_argument("--by", required=True, help="the adult who decides, by name")
        decide.add_argument("--household", type=uuid.UUID, help="needed when there are several")
        if action == "reject":
            decide.add_argument("--because", help="why not, in their words (kept with the no)")
        if action == "approve":
            decide.add_argument(
                "--no-meko",
                action="store_true",
                help="skip Meko upkeep afterwards (run `kako meko sync` later)",
            )
            decide.add_argument(
                "--confirm-promotion",
                action="store_true",
                help="the second confirmation a promotion needs: it shares with every agent in "
                "Meko and can't be undone",
            )

    meko = commands.add_parser(
        "meko", help="what Kako keeps in Meko: one memory per fact, kept in step with Postgres"
    )
    meko_commands = meko.add_subparsers(dest="meko_command", required=True)
    sync = meko_commands.add_parser(
        "sync",
        help="Meko upkeep: add a memory for each fact, rewrite a replaced one in the past tense, "
        "delete a retracted one's",
    )
    sync.add_argument("--household", type=uuid.UUID, help="needed when there are several")
    sync.add_argument(
        "--at", type=datetime.fromisoformat, help="the time of the links (default: now)"
    )
    meko_check = meko_commands.add_parser(
        "check",
        help="V-13: every link to a memory points to one Meko holds, and no upkeep is owed; "
        "exit 1 if not",
    )
    meko_check.add_argument("--household", type=uuid.UUID, help="needed when there are several")

    gaps = commands.add_parser(
        "gaps",
        help="Context Gaps: Meko's weak searches as questions for the household, and each "
        "answer checked by replaying its search (self-learning: Meko Cloud only)",
    )
    gap_commands = gaps.add_subparsers(dest="gap_command", required=True)
    gaps_sync = gap_commands.add_parser(
        "sync", help="keep each new weak search in Meko's log (low or mid) as an open gap"
    )
    gaps_list = gap_commands.add_parser("list", help="the household's gaps and their questions")
    gaps_list.add_argument(
        "--status",
        choices=("open", "asked", "answered", "verified", "dismissed", "all"),
        default="all",
    )
    gaps_answer = gap_commands.add_parser(
        "answer", help="tie a gap to the proposal that answers it (one that writes a fact)"
    )
    gaps_answer.add_argument("gap", type=uuid.UUID)
    gaps_answer.add_argument("proposal", type=uuid.UUID)
    gaps_dismiss = gap_commands.add_parser("dismiss", help="close a gap that isn't worth answering")
    gaps_dismiss.add_argument("gap", type=uuid.UUID)
    gaps_dismiss.add_argument("--by", required=True, help="the adult who decides, by name")
    gaps_verify = gap_commands.add_parser(
        "verify",
        help="replay each answered search once its answer is approved and in Meko "
        "(selflearning_verify), and keep the outcome and the score after",
    )
    gaps_verify.add_argument("--gap", type=uuid.UUID, help="replay this answered gap again")
    for sub in (gaps_sync, gaps_list, gaps_answer, gaps_dismiss, gaps_verify):
        sub.add_argument("--household", type=uuid.UUID, help="needed when there are several")

    lesson_commands.add_parser(commands)
    turn_commands.add_parser(commands)
    eval_commands.add_parser(commands)
    break_commands.add_parser(commands)

    args = parser.parse_args(argv)
    if args.command == "lessons":
        return lesson_commands.run(args)
    if args.command == "turns":
        return turn_commands.run(args)
    if args.command == "break":
        return break_commands.run(args)
    if args.command in ("lesson-test", "results"):
        return eval_commands.run(args)
    if args.command == "proposals":
        if args.proposal_command == "list":
            return asyncio.run(_proposals(args.status, args.household))
        return asyncio.run(
            _decide(
                args.proposal_command,
                args.ids,
                by=args.by,
                household_id=args.household,
                use_meko=not getattr(args, "no_meko", True),
                confirm_promotion=getattr(args, "confirm_promotion", False),
                because=getattr(args, "because", None),
            )
        )
    if args.command == "meko":
        if args.meko_command == "sync":
            return asyncio.run(_meko_sync(args.household, args.at))
        return asyncio.run(_meko_check(args.household))
    if args.command == "gaps":
        return asyncio.run(_gaps(args))
    if args.command == "api":
        return _api(args.host, args.port, reload=args.reload)
    if args.command == "migrate":
        return _migrate()
    if args.command == "check-models":
        return _check_models()
    if args.command == "demo" and args.demo_command == "run":
        from kako.demo.mode import DemoModeError, check_target

        try:  # before the migration, so a wrong target is never touched
            check_target(get_settings())
        except DemoModeError as exc:
            print(f"Demo mode can't start: {exc}", file=sys.stderr)
            return 1
        if args.without_learning and args.test_set:
            print(
                "--without-learning can't replay the test set: its recordings were made after "
                "dreaming learned. Use `kako test-set --without-preference`.",
                file=sys.stderr,
            )
            return 1
        if args.your_turn and args.test_set:
            print(
                "--your-turn can't replay the test set: its questions are about the household "
                "after the story's last choice. Use `kako demo run --test-set` on an empty "
                "database.",
                file=sys.stderr,
            )
            return 1
        return _migrate() or asyncio.run(
            _demo_run(
                test_set=args.test_set,
                strict=args.strict,
                without_learning=args.without_learning,
                save_effect=args.save_effect,
                your_turn=args.your_turn,
            )
        )
    if args.command == "demo" and args.demo_command == "record":
        from kako.demo.mode import DemoModeError, check_target

        settings = get_settings()
        try:
            check_target(settings)
        except DemoModeError as exc:
            print(f"Can't record: {exc}", file=sys.stderr)
            return 1
        if settings.model_mode != "record":
            print(
                "Recording calls the models and spends: set KAKO_MODEL_MODE=record.",
                file=sys.stderr,
            )
            return 1
        return _migrate() or asyncio.run(
            _demo_record(args.session, without_learning=args.without_learning)
        )
    if args.command == "demo" and args.demo_command == "upload":
        return asyncio.run(_demo_upload(args.data))
    if args.command == "demo":
        return asyncio.run(_demo_load(args.through, args.data))
    if args.command == "validate":
        return asyncio.run(_validate(args.household))
    if args.command == "figures":
        return asyncio.run(_figures(args.household, args.on, args.known_at, save=args.save))
    if args.command == "path":
        return asyncio.run(
            _path(args.household, args.on, args.known_at, months=args.months, facts_of=args.facts)
        )
    if args.command == "bill":
        return asyncio.run(
            _bill(
                args.household,
                args.on,
                args.known_at,
                amount=args.amount,
                offers=args.offer,
                place=args.at,
                kind=args.kind,
            )
        )
    if args.command == "every-plan":
        return asyncio.run(
            _every_plan(
                args.household, args.on, args.known_at, amount=args.bill, without=args.without
            )
        )
    if args.command == "months" and args.test:
        return _months_test(save=args.save)
    if args.command == "months":
        return asyncio.run(_months(args.household, args.on, args.known_at, propose=args.propose))
    if args.command == "ask":
        return asyncio.run(
            _ask(
                args.message,
                household_id=args.household,
                on=args.on,
                known_at=args.known_at,
                title=args.title,
                seed=args.seed,
                use_meko=not args.no_meko,
                by=args.by,
            )
        )
    if args.command == "test-set":
        return asyncio.run(
            _test_set(
                args.architecture,
                args.only,
                household_id=args.household,
                save=args.save,
                without_preference=args.without_preference,
            )
        )
    if args.command == "conversations":
        return asyncio.run(
            _conversations(
                args.architecture,
                args.only,
                household_id=args.household,
                save=args.save,
                which=args.which,
            )
        )
    if args.command == "dream":
        if args.dream_command == "end":
            return asyncio.run(_dream_end(args.session, args.at))
        if args.dream_command == "run":
            return asyncio.run(_dream_run(args.session, args.at))
        if args.dream_command == "settle":
            return asyncio.run(_dream_settle(args.at))
        if args.dream_command == "check":
            return asyncio.run(_dream_check(args.household))
        if args.dream_command == "next":
            return asyncio.run(
                _dream_next(args.only, runs=args.runs, max_usd=args.max_usd, save=args.save)
            )
        if args.dream_command == "families":
            return asyncio.run(
                dream_families(
                    args.only,
                    max_usd=args.max_usd,
                    save=args.save,
                    missing=args.missing,
                    which=args.set,
                )
            )
        if args.dream_command == "changes":
            return asyncio.run(
                dream_changes(args.only, runs=args.runs, max_usd=args.max_usd, save=args.save)
            )
        if args.dream_command == "habits":
            return asyncio.run(
                _dream_habits(
                    args.only,
                    split=args.split,
                    runs=args.runs,
                    max_usd=args.max_usd,
                    save=args.save,
                )
            )
        return asyncio.run(_dream_eval(args.only, household_id=args.household, save=args.save))
    parser.error(f"unknown command {args.command}")
    return 2


def _api(host: str, port: int, *, reload: bool) -> int:
    import uvicorn

    if host not in LOOPBACK:
        # No sign-in yet, and a turn spends money: never open the API to the network.
        print(f"kako api: {host} isn't a loopback address; use 127.0.0.1", file=sys.stderr)
        return 2
    uvicorn.run("kako.api.app:create_app", factory=True, host=host, port=port, reload=reload)
    return 0


def _migrate() -> int:
    from alembic import command
    from alembic.config import Config

    if get_settings().database_url is None:
        print("KAKO_DATABASE_URL is not set.", file=sys.stderr)
        return 1
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    command.upgrade(config, "head")
    print("Database is at the latest schema.")
    return 0


def _check_models() -> int:
    from kako.agents.model_manager import check_models

    lines = check_models(get_settings())
    for line in lines:
        print(line)
    return 0 if all(line.ok for line in lines) else 1


async def _connected(work: Callable[[AsyncConnection], Awaitable[int]]) -> int:
    """Run `work(conn)` on one connection; exit 1 when the database isn't configured."""
    from kako.db.engine import make_engine

    url = get_settings().database_url
    if url is None:
        print("KAKO_DATABASE_URL is not set.", file=sys.stderr)
        return 1
    engine = make_engine(url)
    try:
        async with engine.connect() as conn:
            return await work(conn)
    finally:
        await engine.dispose()


async def _demo_load(through: datetime | None, folder: Path | None) -> int:
    from kako.db.fact_store import FactStoreError
    from kako.demo.files import DEMO_DIR, DemoDataError, read_demo
    from kako.demo.load import DemoLoadError, load_demo

    folder = folder or DEMO_DIR
    try:
        demo = read_demo(folder)
    except DemoDataError as exc:
        print(f"The demo files don't fit the data model: {exc}", file=sys.stderr)
        return 1

    async def work(conn: AsyncConnection) -> int:
        try:
            household_id = await load_demo(conn, demo, through=through)
        except (DemoLoadError, FactStoreError) as exc:
            print(f"Nothing loaded: {exc}", file=sys.stderr)
            return 1
        applied = sum(1 for c in demo.changes if through is not None and c.recorded_at <= through)
        kept = [m for m in demo.months if through is not None and m.recorded_at <= through]
        months = f" and {len(kept)} months that are over" if kept else ""
        print(f"Loaded {demo.household.name} ({household_id}): {len(demo.facts)} seed facts, "
              f"{applied} approved changes{months}.")  # fmt: skip
        if folder.resolve() != DEMO_DIR:
            print(f"Answers read this household's documents with KAKO_DOCUMENTS_DIR={folder}")
        return 0

    return await _connected(work)


async def _demo_upload(folder: Path | None) -> int:
    """Every demo document into Meko's knowledge base, each call counted in `meko_call`."""
    from kako.db.engine import make_engine
    from kako.db.meko_log import DbCallLog
    from kako.demo.files import DEMO_DIR, DemoDataError, read_demo
    from kako.demo.kb import AGENT, upload_demo_documents
    from kako.meko.client import MekoError
    from kako.meko.mcp import open_meko

    settings = get_settings()
    if settings.database_url is None:
        print("KAKO_DATABASE_URL is not set: every Meko call is counted there.", file=sys.stderr)
        return 1
    try:
        demo = read_demo(folder or DEMO_DIR)
    except DemoDataError as exc:
        print(f"The demo files don't fit the data model: {exc}", file=sys.stderr)
        return 1
    checks = 10
    engine = make_engine(settings.database_url)
    try:
        # One conversation (the same one on every run), an upload and its status checks per file.
        bound = 1 + len(demo.documents) * (1 + checks)
        async with open_meko(settings, DbCallLog(engine), max_calls=bound) as meko:
            conversation_id = await meko.create_conversation(
                agent_id=AGENT, title="Demo knowledge base", session_key="kako-demo-kb"
            )
            documents = await upload_demo_documents(
                meko, demo, conversation_id, checks=checks, pause=2.0
            )
    except MekoError as exc:
        print(f"Meko ({settings.meko_target}): {exc}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    new = sum(1 for d in documents if not d.already_uploaded)
    print(f"{len(documents)} documents searchable in Meko ({settings.meko_target}); {new} new.")
    return 0


async def _demo_run(
    *,
    test_set: bool,
    strict: bool,
    without_learning: bool = False,
    save_effect: bool = False,
    your_turn: bool = False,
) -> int:
    """Demo mode: everything from local services and recordings (`demo/mode.py`)."""
    from kako.agents.ask import render_answer
    from kako.agents.brief_store import BriefStoreError
    from kako.agents.chat import ModelError
    from kako.agents.orchestrator import OrchestratorError
    from kako.agents.recorded import ReplayBackend
    from kako.db.engine import make_engine
    from kako.demo.files import DemoDataError, read_demo
    from kako.demo.load import DemoLoadError
    from kako.demo.mode import (
        DemoModeError,
        Story,
        after_the_sessions,
        already_played,
        check_target,
        learn,
        prepare,
        replay_session,
    )
    from kako.demo.sessions import (
        RECORDED_DIR,
        DemoSessionError,
        check_writes,
        read_learning,
        read_sessions,
    )
    from kako.evals.questions import TestSetError, read_test_set
    from kako.evals.runner import run_test_set
    from kako.evals.session_habit import SESSION_RESULTS, save_side
    from kako.meko.client import MekoError
    from kako.upkeep.sync import UpkeepError, keep_up_with

    settings = get_settings().model_copy(update={"model_mode": "replay", "replay_strict": strict})
    try:
        check_target(settings)
        demo = read_demo()
        sessions = read_sessions(people=frozenset(p.key for p in demo.people))
        check_writes(sessions, demo)
        learning = demo_learning = read_learning(demo=demo)
    except (DemoModeError, DemoDataError, DemoSessionError) as exc:
        print(f"Demo mode can't start: {exc}", file=sys.stderr)
        return 1
    database_url = settings.database_url
    if database_url is None:  # check_target refuses it; this keeps the type narrow
        return 1
    engine = make_engine(database_url)
    try:
        later: list[str] = []
        if without_learning and learning is not None:
            # A session after what dreaming learned replays from its recording made without it.
            # One that has none can't replay: the story's rows it writes are loaded instead.
            before = [s for s in sessions if s.known_at < learning.at]
            after = [(s, s.unlearned()) for s in sessions if s.known_at >= learning.at]
            played_too = [u for _, u in after if u is not None and u.recording.exists()]
            later = [s.title for s, u in after if u not in played_too]
            sessions = (*before, *played_too)
        skip = {learning.writes} if learning is not None else set()
        left = after_the_sessions(demo, sessions) if your_turn else frozenset[int]()
        prepared = await prepare(engine, settings, demo, left_out=len(skip | left))
        story = Story(engine, demo, prepared, sessions, skip=skip)
        learned: Learned | None = None
        if without_learning:
            if not prepared.loaded:
                raise DemoModeError(
                    "--without-learning needs an empty database: this one holds the household"
                )
            print(
                "What dreaming learns in the story is left out: no habit, nothing shared "
                "with it (changes.csv row "
                + (f"{learning.writes}" if learning else "none")
                + " isn't written)"
                + (
                    f"; {', '.join(later)} came after it and has no recording without it, so the "
                    "story's rows it writes are loaded instead"
                    if later
                    else ""
                )
                + ".\n"
            )
            learning = None

        async def learning_step() -> Learned | None:
            if learning is None or learned is not None:
                return learned
            await story.until(learning.dreamt_at)
            step = await learn(
                engine, settings, demo, learning, prepared.household_id, strict=strict
            )
            print(_learned(learning.session, step) + "\n")
            return step

        print(
            f"{demo.household.name}: "
            + ("loaded" if prepared.loaded else "already loaded with its story")
            + f"; {prepared.documents} documents searchable in local Meko "
            f"({prepared.new_documents} new).\n"
        )
        played = 0
        learnt_at = demo_learning.at if demo_learning is not None else None
        for session in sessions:
            if learning is not None and learning.at <= session.known_at:
                learned = await learning_step()
            if not session.recording.exists():
                print(f"{session.title}: no recording yet ({session.recording.name}), skipped.\n")
                continue
            if await already_played(engine, demo, session, prepared.household_id):
                print(
                    f"{session.title}: what it writes is in this database already (an earlier "
                    "run), so it isn't replayed again; use an empty database to replay it.\n"
                )
                continue
            await story.until(session.known_at)

            def show(asked: Any, title: str = session.title) -> None:
                print(f"== {title}, turn {asked.seed} ==")
                print(render_answer(asked, settings) + "\n")

            replayed = await replay_session(
                engine, settings, demo, session, prepared.household_id, strict=strict, shown=show
            )
            print(_choices(replayed) + _drift(session.title, replayed.calls, replayed.drifted))
            played += 1
            last = replayed.asked[-1].shown
            if save_effect and learnt_at and learnt_at <= session.known_at and last is not None:
                save_side(
                    "without" if without_learning else "with",
                    last,
                    session=session.title,
                    message=session.turns[-1].message,
                    at=datetime.now(UTC),
                )
                print(f"Saved this side of {SESSION_RESULTS.name}.")
        learned = await learning_step()
        if not your_turn:
            await story.rest()
        # After the sessions, so their turns replay against Meko as recorded, and before the test
        # set, which is recorded on a household demo mode has set up, upkeep included: Kako's own
        # memory of each fact, the replaced ones in the past tense (tuning-log entry 17).
        kept = await keep_up_with(engine, settings, prepared.household_id, now=datetime.now(UTC))
        print(
            f"\nMeko upkeep: {kept.added} memories added, {kept.rewritten} rewritten, "
            f"{kept.deleted} deleted"
            + (f", {kept.shared} shared" if kept.shared else "")
            + (f", {kept.recapped} session recaps added" if kept.recapped else "")
            + (f", {kept.waiting} left for `kako meko sync`." if kept.waiting else ".")
        )
        for problem in kept.problems:
            print(f"- {problem}", file=sys.stderr)
        if test_set:
            questions = read_test_set()
            for architecture in ("specialists", "single"):
                path = RECORDED_DIR / f"test-set-{architecture}.json"
                if not path.exists():
                    print(f"Agent test set ({architecture}): no recording yet, skipped.")
                    continue
                replay = settings.model_copy(update={"recorded_responses": path})
                backend = ReplayBackend(path, strict=strict)
                report = await run_test_set(
                    engine,
                    replay,
                    backend,
                    questions,
                    household_id=prepared.household_id,
                    architecture="single" if architecture == "single" else "specialists",
                )
                data = report.as_json()
                print(
                    f"Agent test set ({architecture}): {report.score:.1%} over "
                    f"{data['questions']} questions ({data['checks_passed']}/"
                    f"{data['checks_total']} checks), {data['answered']} answered, "
                    f"{data['model_calls']} model calls replayed."
                )
                print(
                    _drift(f"Agent test set ({architecture})", data["model_calls"], backend.drifted)
                )
    except (
        DemoModeError,
        DemoLoadError,
        TestSetError,
        ModelError,
        MekoError,
        BriefStoreError,
        OrchestratorError,
        UpkeepError,
    ) as exc:
        print(f"Demo mode stopped: {exc}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    print(
        f"\nDemo mode replayed {played} session(s) from recordings: no Azure settings, no model "
        "calls. Look around with `uv run kako api` and the web app; asking new questions needs "
        "live mode with a model key (KAKO_ANTHROPIC_API_KEY)."
        + ("\nThe last plan waits for your choice: accept an option on it." if your_turn else "")
    )
    return 0


def _choices(replayed: Replayed) -> str:
    """What the household did after a session's last answer, a line each."""
    lines = [f"{c.by} accepted “{c.option}”: “{c.words}”" for c in replayed.accepted]
    if replayed.dreamed is not None:
        n = len(replayed.dreamed.proposed)
        lines.append(
            f"Dreamed over: {n or 'no'} proposal{'' if n == 1 else 's'} waiting for a yes."
        )
    return "".join(f"{line}\n" for line in lines)


def _learned(session: str, step: Learned) -> str:
    if step.already:
        return f"Dreaming over {session}: learned in an earlier run, nothing to do."
    return (
        f"Dreaming over {session}: proposed the habit it found, approved as the story has "
        f"it; {step.promoted} promotion(s) confirmed, {step.shared} shared in Meko."
        + (
            f" {len(step.drifted)} of its model requests differed from the recording."
            if step.drifted
            else ""
        )
        + "".join(f"\nIt also noticed a habit, waiting for a yes: “{h}”" for h in step.others)
    )


def _drift(what: str, calls: int, drifted: Sequence[str]) -> str:
    if not drifted:
        return f"{what}: every request matched its recording."
    return (
        f"{what}: {len(drifted)} of {calls} requests differed from the recording, most likely "
        "because this machine's Meko ranked the brief's search results differently; their "
        "recorded replies were replayed (`--strict` refuses them)."
    )


async def _household(conn: AsyncConnection, household_id: uuid.UUID | None) -> uuid.UUID | None:
    from sqlalchemy import select

    from kako.db.models import Household

    table = Household.__table__
    rows = list(await conn.execute(select(table.c.id, table.c.name).order_by(table.c.name)))
    if household_id is not None:
        if any(r.id == household_id for r in rows):
            return household_id
        print(f"No household {household_id}.", file=sys.stderr)
        return None
    if len(rows) == 1:
        return rows[0].id  # type: ignore[no-any-return]
    if not rows:
        print("No household yet: run `kako demo load`.", file=sys.stderr)
    else:
        names = ", ".join(f"{r.name} ({r.id})" for r in rows)
        print(f"Several households; choose one with --household: {names}", file=sys.stderr)
    return None


async def _proposals(status: str, household_id: uuid.UUID | None) -> int:
    from kako.api.proposals import describe
    from kako.db.fact_store import load_entities, load_facts
    from kako.db.proposal_store import list_proposals

    async def work(conn: AsyncConnection) -> int:
        chosen = await _household(conn, household_id)
        if chosen is None:
            return 1
        views = await list_proposals(
            conn,
            chosen,
            status=None if status == "all" else status,  # type: ignore[arg-type]
        )
        entities, facts = await load_entities(conn, chosen), await load_facts(conn, chosen)
        for v in views:
            decided = (
                f", {v.status} by {v.decided_by} on {v.decided_at:%Y-%m-%d %H:%M %Z}"
                if (v.decided_at is not None and v.decided_by)
                else (f", {v.status}" if v.status != "pending" else "")
            )
            print(f"{v.id} {v.kind}{decided}")
            print(f"  {describe(v, entities, facts)}")
            print(f"  Why: {v.explanation}")
            for e in v.evidence:
                who = f"{e.said_by}: " if e.said_by else ""
                print(f'  Evidence ({e.kind} {e.ref}): {who}"{e.quote}"')
        print(f"{len(views)} proposal(s)." if views else "No proposals.")
        return 0

    return await _connected(work)


async def _decide(
    action: str,
    ids: Sequence[uuid.UUID],
    *,
    by: str,
    household_id: uuid.UUID | None,
    use_meko: bool = False,
    confirm_promotion: bool = False,
    because: str | None = None,
) -> int:
    from kako.api.proposals import people
    from kako.db.moment import write_moment
    from kako.db.proposal_store import ProposalError, approve, list_proposals, reject
    from kako.dreaming.promotion import propose_promotions
    from kako.facts.proposals import PayloadError

    async def work(conn: AsyncConnection) -> int:
        chosen = await _household(conn, household_id)
        if chosen is None:
            return 1
        person = (await people(conn, chosen)).get(by.strip().lower())
        if person is None:
            print(f"No one called {by} in the household.", file=sys.stderr)
            return 1
        mine = await list_proposals(conn, chosen, proposal_ids=ids)
        if len(mine) != len(set(ids)):
            print("Not every id is a proposal of this household.", file=sys.stderr)
            return 1
        try:
            if action == "approve":
                decided = await approve(
                    conn, ids, person_id=person, confirm_promotion=confirm_promotion
                )
            else:
                decided = await reject(conn, ids, person_id=person, because=because)
            await conn.commit()
        except ProposalError as exc:
            await conn.rollback()
            print(f"Nothing was {action}d: {exc}", file=sys.stderr)
            return 1
        for d in decided:
            wrote = ", ".join(f"{w.table} {w.row_id}" for w in d.written)
            state = f"already {d.status}; nothing changed" if d.already else d.status
            print(f"{d.proposal_id} {d.kind}: {state}" + (f" ({wrote})" if wrote else ""))
        if action == "approve" and any(not d.already for d in decided):
            # What now holds may be ready to share: offered at once, not at the next dreaming run.
            # The approval is committed already; a refusal here only skips the offer.
            try:
                now = await write_moment(conn, chosen)
                offered = await propose_promotions(conn, chosen, now=now)
                await conn.commit()
            except (ProposalError, PayloadError) as exc:
                await conn.rollback()
                print(f"Nothing was offered for sharing: {exc}", file=sys.stderr)
                offered = []
            if offered:
                print(
                    f"{len(offered)} promotion(s) offered for sharing, waiting for a yes "
                    "(kako proposals list)."
                )
        if use_meko and any(not d.already for d in decided):
            await _upkeep(chosen, datetime.now(UTC))
            await lesson_commands.after_approval(conn, chosen)
        return 0

    return await _connected(work)


async def _upkeep(household_id: uuid.UUID, at: datetime) -> int:
    """Meko upkeep for one household, reported in one line; 1 if anything went wrong."""
    from kako.db.engine import make_engine
    from kako.health import safe_error
    from kako.meko.client import MekoError
    from kako.upkeep.sync import UpkeepError, keep_up_with

    settings = get_settings()
    if settings.database_url is None:
        print("KAKO_DATABASE_URL is not set.", file=sys.stderr)
        return 1
    engine = make_engine(settings.database_url)
    try:
        report = await keep_up_with(engine, settings, household_id, now=at)
    except (MekoError, UpkeepError) as exc:
        print(
            f"Meko upkeep didn't run: {safe_error(exc)}. Run `kako meko sync` once Meko is "
            "reachable.",
            file=sys.stderr,
        )
        return 1
    finally:
        await engine.dispose()
    if report.busy:
        print("Meko upkeep: another run is keeping this household; nothing done here.")
        return 0
    print(
        f"Meko upkeep: {report.added} added, {report.rewritten} rewritten, "
        f"{report.deleted} deleted, {report.shared} shared, {report.recapped} session recaps "
        f"added, {report.waiting} left for the next run."
    )
    for problem in report.problems:
        print(f"- {problem}", file=sys.stderr)
    return (1 if report.problems else 0) or await _verify_waiting(household_id)


async def _verify_waiting(household_id: uuid.UUID) -> int:
    """After upkeep: replay the answered Context Gaps' searches, if any wait (Meko Cloud only)."""
    from kako.db.engine import make_engine
    from kako.gaps.store import verify_with, waiting_replays
    from kako.health import safe_error
    from kako.meko.adapter import SelfLearningUnavailable
    from kako.meko.client import MekoError

    settings = get_settings()
    if settings.database_url is None:
        return 1
    engine = make_engine(settings.database_url)
    try:
        async with engine.connect() as conn:
            if not await waiting_replays(conn, household_id):
                return 0
        return _verified(await verify_with(engine, settings, household_id))
    except SelfLearningUnavailable:
        print("Context Gaps: this Meko can't replay searches (Meko Cloud can); none replayed.")
        return 0
    except MekoError as exc:
        print(f"Context Gaps weren't replayed: {safe_error(exc)}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()


async def _meko_sync(household_id: uuid.UUID | None, at: datetime | None) -> int:
    if at is not None and at.tzinfo is None:
        print("--at needs its time zone, such as +08:00.", file=sys.stderr)
        return 1
    chosen: list[uuid.UUID] = []

    async def work(conn: AsyncConnection) -> int:
        found = await _household(conn, household_id)
        if found is None:
            return 1
        chosen.append(found)
        return 0

    return await _connected(work) or await _upkeep(chosen[0], at or datetime.now(UTC))


async def _meko_check(household_id: uuid.UUID | None) -> int:
    from kako.db.engine import make_engine
    from kako.db.meko_log import DbCallLog
    from kako.health import safe_error
    from kako.meko.client import MekoError
    from kako.meko.mcp import open_meko
    from kako.upkeep.check import check_calls, check_links, memory_links

    chosen: list[uuid.UUID] = []

    async def work(conn: AsyncConnection) -> int:
        found = await _household(conn, household_id)
        if found is None:
            return 1
        chosen.append(found)
        return 0

    if await _connected(work):
        return 1
    settings = get_settings()
    if settings.database_url is None:
        print("KAKO_DATABASE_URL is not set.", file=sys.stderr)
        return 1
    engine = make_engine(settings.database_url)
    try:
        links = await memory_links(engine, chosen[0])
        calls = check_calls(len(links))
        async with open_meko(settings, DbCallLog(engine), max_calls=calls) as meko:
            problems = await check_links(engine, meko, chosen[0])
    except MekoError as exc:
        print(f"Can't check: {safe_error(exc)}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    if not problems:
        print(f"V-13 passes: {len(links)} link(s) to what Meko holds; no upkeep owed.")
        return 0
    for problem in problems:
        print(f"V-13: {problem}")
    return 1


async def _gaps(args: argparse.Namespace) -> int:
    """`kako gaps`: sync, list, answer, dismiss, verify."""
    from kako.api.proposals import people
    from kako.db.engine import make_engine
    from kako.gaps.store import (
        GapError,
        answer_gap,
        collect_with,
        dismiss_gap,
        list_gaps,
        verify_with,
    )
    from kako.health import safe_error
    from kako.meko.adapter import SelfLearningUnavailable
    from kako.meko.client import MekoError

    chosen: list[uuid.UUID] = []

    async def work(conn: AsyncConnection) -> int:
        found = await _household(conn, args.household)
        if found is None:
            return 1
        chosen.append(found)
        if args.gap_command == "list":
            status = None if args.status == "all" else args.status
            listed = await list_gaps(conn, found, status=status)
            for g in listed:
                after = f", after {g.score_after}" if g.score_after is not None else ""
                outcome = f" ({g.verify_outcome}{after})" if g.verify_outcome else ""
                print(f"{g.id} [{g.status}{outcome}] {g.band_before} {g.score_before} {g.reason}")
                print(f"  {g.question or g.query}")
                if g.proposal_id is not None:
                    print(f"  Answered by proposal {g.proposal_id}")
            print(f"{len(listed)} gap(s)." if listed else "No gaps.")
            return 0
        try:
            if args.gap_command == "answer":
                gap = await answer_gap(conn, found, args.gap, args.proposal)
                await conn.commit()
                print(
                    f"{gap.id} answered by proposal {args.proposal}; its search is replayed once "
                    "the proposal is approved and Meko upkeep has written it."
                )
                return 0
            if args.gap_command == "dismiss":
                person = (await people(conn, found)).get(args.by.strip().lower())
                if person is None:
                    print(f"No one called {args.by} in the household.", file=sys.stderr)
                    return 1
                gap = await dismiss_gap(conn, found, args.gap, person)
                await conn.commit()
                print(f"{gap.id} dismissed.")
                return 0
        except GapError as exc:
            await conn.rollback()
            print(f"Nothing changed: {exc}", file=sys.stderr)
            return 1
        return 0

    if await _connected(work):
        return 1
    if args.gap_command not in ("sync", "verify"):
        return 0
    settings = get_settings()
    if settings.database_url is None:
        print("KAKO_DATABASE_URL is not set.", file=sys.stderr)
        return 1
    engine = make_engine(settings.database_url)
    try:
        if args.gap_command == "sync":
            made = await collect_with(engine, settings, chosen[0])
            print(f"{len(made)} new gap(s) from Meko's search log.")
            return 0
        return _verified(await verify_with(engine, settings, chosen[0], gap_id=args.gap))
    except SelfLearningUnavailable as exc:
        print(f"Can't: {exc}.", file=sys.stderr)
        return 1
    except (MekoError, GapError) as exc:
        print(f"Can't: {safe_error(exc)}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()


def _verified(report: VerifyReport) -> int:
    print(
        f"Context Gaps: {report.replayed} search(es) replayed, {len(report.verified)} verified "
        f"(improved), {report.waiting} waiting."
    )
    return 0


async def _validate(household_id: uuid.UUID | None) -> int:
    from kako.db.fact_store import validate_household

    async def work(conn: AsyncConnection) -> int:
        chosen = await _household(conn, household_id)
        if chosen is None:
            return 1
        violations = await validate_household(conn, chosen)
        for v in violations:
            print(f"{v.rule} {v.table} {v.row_id}: {v.message}")
        print("Every rule passes." if not violations else f"{len(violations)} violations.")
        return 1 if violations else 0

    return await _connected(work)


async def _figures(
    household_id: uuid.UUID | None, on: date | None, known_at: datetime | None, *, save: bool
) -> int:
    from sqlalchemy import select

    from kako.db.calc_store import save_run
    from kako.db.fact_store import load_entities, snapshot
    from kako.db.models import Household
    from kako.db.moment import NotYet, past_moment, read_moment
    from kako.engine import EngineInputError, compute

    if known_at is not None and known_at.tzinfo is None:
        print("--known-at needs its time zone, such as +08:00.", file=sys.stderr)
        return 1

    async def work(conn: AsyncConnection) -> int:
        chosen = await _household(conn, household_id)
        if chosen is None:
            return 1
        table = Household.__table__
        head = (await conn.execute(select(table).where(table.c.id == chosen))).mappings().one()
        day = on or head["as_of_date"]
        entities = await load_entities(conn, chosen)
        read_at = known_at
        try:
            if save:  # a run that is kept says what was known when it was worked out
                read_at = (
                    await past_moment(conn, chosen, known_at)
                    if known_at is not None
                    else await read_moment(conn, chosen)
                )
        except NotYet as exc:
            print(f"--known-at: {exc}.", file=sys.stderr)
            return 1
        try:
            run = compute(await snapshot(conn, chosen, day, read_at), entities)
        except EngineInputError as exc:
            print(f"The engine can't read these facts: {exc}", file=sys.stderr)
            return 1
        names = {e.id: e.name for e in entities}
        print(f"{head['name']} on {day}" + (f", as known at {known_at}" if known_at else ""))
        for figure in run.figures:
            label = figure.key + (f" ({names[figure.entity_id]})" if figure.entity_id else "")
            print(f"  {label:<52} {_shown(figure)}")
        if save:
            run_id = await save_run(conn, run, created_at=datetime.now(UTC))
            await conn.commit()
            print(f"Stored as calculation run {run_id}.")
        return 0

    return await _connected(work)


async def _ask(
    message: str,
    *,
    household_id: uuid.UUID | None,
    on: date | None,
    known_at: datetime | None,
    title: str,
    seed: str,
    use_meko: bool,
    by: str | None = None,
) -> int:
    from contextlib import AsyncExitStack, suppress

    from sqlalchemy import select

    from kako.agents.ask import MEKO_CALLS, ask, render_answer
    from kako.agents.brief_store import BriefStoreError
    from kako.agents.chat import ModelError
    from kako.agents.model_manager import chat_backend
    from kako.agents.orchestrator import OrchestratorError
    from kako.api.proposals import people
    from kako.db.engine import make_engine
    from kako.db.meko_log import DbCallLog
    from kako.db.models import Household
    from kako.db.moment import NotYet, past_moment
    from kako.lessons.share import LessonsOff, family_lessons, shared_settings
    from kako.meko.client import MekoError
    from kako.meko.mcp import open_meko

    settings = get_settings()
    if settings.database_url is None:
        print("KAKO_DATABASE_URL is not set.", file=sys.stderr)
        return 1
    if known_at is not None and known_at.tzinfo is None:
        print("--known-at needs its time zone, such as +08:00.", file=sys.stderr)
        return 1
    engine = make_engine(settings.database_url)
    try:
        async with engine.connect() as conn:
            chosen = await _household(conn, household_id)
            if chosen is None:
                return 1
            table = Household.__table__
            as_of = (
                await conn.execute(select(table.c.as_of_date).where(table.c.id == chosen))
            ).scalar_one()
            speaker = None
            if by is not None:
                speaker = (await people(conn, chosen)).get(by.strip().lower())
                if speaker is None:
                    print(f"No one called {by} in the household.", file=sys.stderr)
                    return 1
            if known_at is not None:
                try:
                    await past_moment(conn, chosen, known_at)
                except NotYet as exc:
                    print(f"--known-at: {exc}.", file=sys.stderr)
                    return 1
        family = None
        if use_meko:
            with suppress(LessonsOff):  # no shared datapack: nobody else's lessons to find
                shared = shared_settings(settings)
                family = family_lessons(
                    engine, lambda log, most: open_meko(shared, log, max_calls=most), chosen
                )
        async with AsyncExitStack() as stack:
            calls = DbCallLog(engine)
            meko = (
                await stack.enter_async_context(open_meko(settings, calls, max_calls=MEKO_CALLS))
                if use_meko
                else None
            )
            asked = await ask(
                engine,
                meko,
                settings,
                chat_backend(settings),
                household_id=chosen,
                message=message,
                on=on or as_of,
                known_at=known_at,
                title=title,
                seed=seed,
                call_log=calls,
                speaker=speaker,
                family=family,
            )
        print(render_answer(asked, settings))
        return 0
    except (ModelError, MekoError, BriefStoreError, OrchestratorError) as exc:
        print(f"The turn stopped: {exc}", file=sys.stderr)
        print("If it can be finished, `kako turns list` has it.", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()


async def _demo_record(name: str, *, without_learning: bool = False) -> int:
    """One scripted session on the models, recorded (`without_learning`: on a household where
    dreaming learned nothing, into its `recording_without`): on an empty database, the story loaded
    without the rows the sessions write, the sessions before it replayed from their recordings, then
    each of its turns and approvals as demo mode plays them."""
    from kako.agents.ask import render_answer
    from kako.agents.brief_store import BriefStoreError
    from kako.agents.chat import ModelError
    from kako.agents.model_manager import chat_backend
    from kako.agents.orchestrator import OrchestratorError
    from kako.db.engine import make_engine
    from kako.demo.files import DemoDataError, read_demo
    from kako.demo.load import DemoLoadError
    from kako.demo.mode import DemoModeError, Story, learn, prepare, replay_session
    from kako.demo.sessions import DemoSessionError, check_writes, read_learning, read_sessions
    from kako.meko.client import MekoError

    settings = get_settings()
    try:
        demo = read_demo()
        sessions = read_sessions(people=frozenset(p.key for p in demo.people))
        check_writes(sessions, demo)
        learning = read_learning(demo=demo)
    except (DemoDataError, DemoSessionError) as exc:
        print(f"Can't record: {exc}", file=sys.stderr)
        return 1
    dreams = learning if name == "learning" else None
    session = next((s for s in sessions if s.name == name), None)
    if session is None and dreams is None:
        print(f"No session {name!r} in data/demo-household/sessions/.", file=sys.stderr)
        return 1
    left_out = {learning.writes} if learning is not None else set()
    if without_learning:
        session = session.unlearned() if session is not None else None
        if session is None:
            print(f"{name} has no recording_without to record.", file=sys.stderr)
            return 1
        learning = None
    recording_file = dreams.recording if dreams is not None else session.recording  # type: ignore[union-attr]
    path = settings.recorded_responses or recording_file
    if path.exists():
        print(f"{path} exists: move it aside first (keep it as a past run).", file=sys.stderr)
        return 1
    database_url = settings.database_url
    if database_url is None:
        return 1
    # The sessions before it are replayed from their recordings first, as demo mode plays them,
    # so its briefs hold what demo mode's will: their recaps and the rows they write.
    until = dreams.dreamt_at if dreams is not None else session.known_at  # type: ignore[union-attr]
    before = [s for s in sessions if s.known_at < until and s.recording.exists()]
    engine = make_engine(database_url)
    try:
        prepared = await prepare(engine, settings, demo)
        if not prepared.loaded:
            print("Record on an empty database: this one holds the household.", file=sys.stderr)
            return 1
        story = Story(engine, demo, prepared, before, skip=left_out)
        for earlier in before:
            if learning is not None and learning.at <= earlier.known_at:
                raise DemoModeError("a session between what dreaming learned and this one")
            await story.until(earlier.known_at)
            replayed = await replay_session(engine, settings, demo, earlier, prepared.household_id)
            print(_drift(f"{earlier.title} (replayed first)", replayed.calls, replayed.drifted))
        recording = settings.model_copy(update={"recorded_responses": path})
        if learning is not None and learning.at <= until:
            await story.until(learning.dreamt_at)
            step = await learn(engine, settings, demo, learning, prepared.household_id)
            print(_learned(learning.session, step) + "\n")
        await story.until(until)
        if dreams is not None:
            step = await learn(
                engine,
                recording,
                demo,
                dreams,
                prepared.household_id,
                backend=chat_backend(recording),
            )
            print(_learned(dreams.session, step))
        if session is not None:
            title = session.title

            def show(asked: Any) -> None:
                print(f"== {title}, turn {asked.seed} ==")
                print(render_answer(asked, settings) + "\n")

            done = await replay_session(
                engine,
                recording,
                demo,
                session,
                prepared.household_id,
                shown=show,
                backend=chat_backend(recording),
            )
            print(_choices(done), end="")
        print(f"Recorded to {path}.")
        return 0
    except (
        DemoModeError,
        DemoLoadError,
        ModelError,
        MekoError,
        BriefStoreError,
        OrchestratorError,
    ) as exc:
        print(f"Recording stopped: {exc}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()


async def _conversations(
    architecture: str,
    only: str | None,
    *,
    household_id: uuid.UUID | None,
    save: bool,
    which: str = "conversations",
) -> int:
    import json

    from kako.agents.chat import ModelError
    from kako.agents.model_manager import chat_backend
    from kako.db.engine import make_engine
    from kako.evals.conversations import (
        CONVERSATIONS,
        OPEN_QUESTIONS,
        ConversationOutcome,
        ConversationSetError,
        read_conversations,
        render_conversations,
        run_conversations,
    )
    from kako.evals.questions import TEST_SET

    path = OPEN_QUESTIONS if which == "open" else CONVERSATIONS
    name = "open-questions" if which == "open" else "conversations"
    settings = get_settings()
    database_url = settings.database_url
    if database_url is None:
        print("KAKO_DATABASE_URL is not set.", file=sys.stderr)
        return 1
    if settings.meko_target != "local":
        print("The conversation set runs on local Meko only (MEKO_MCP_URL).", file=sys.stderr)
        return 1
    # It replays unless asked to record, as the test set does: only record calls the models.
    settings = settings.model_copy(
        update={
            "model_mode": "record" if settings.model_mode == "record" else "replay",
            "recorded_responses": settings.recorded_responses
            or TEST_SET.parent.parent / "recorded" / f"{name}-{architecture}.json",
        }
    )
    recording = settings.recorded_responses
    if settings.model_mode == "replay" and (recording is None or not recording.exists()):
        print(
            f"No recording yet ({recording}): KAKO_MODEL_MODE=record makes one on the models "
            "(it spends: log a prediction in docs/tuning-log.md first).",
            file=sys.stderr,
        )
        return 1
    try:
        conversations = read_conversations(path)
    except ConversationSetError as exc:
        print(f"The conversation set can't be read: {exc}", file=sys.stderr)
        return 1
    if only:
        wanted = {c.strip() for c in only.split(",") if c.strip()}
        unknown = wanted - {c.id for c in conversations}
        if unknown:
            print(f"No such conversations: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 1
        if save:
            print("--save writes a whole run: leave out --only.", file=sys.stderr)
            return 1
        conversations = tuple(c for c in conversations if c.id in wanted)
    try:
        backend = chat_backend(settings)
    except ModelError as exc:
        print(f"No model to answer with: {exc}", file=sys.stderr)
        return 1
    engine = make_engine(database_url)
    try:
        async with engine.connect() as conn:
            chosen = await _household(conn, household_id)
        if chosen is None:
            return 1

        def progress(o: ConversationOutcome) -> None:
            print(f"{o.conversation.id}: {o.score:.0%}", file=sys.stderr, flush=True)

        report = await run_conversations(
            engine,
            settings,
            backend,
            conversations,
            household_id=chosen,
            architecture="single" if architecture == "single" else "specialists",
            progress=progress,
        )
    except ConversationSetError as exc:
        print(f"The conversation set can't run: {exc}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    print(render_conversations(report))
    if save:
        saved = TEST_SET.parent / "results" / f"{name}-{architecture}.json"
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(
            json.dumps(report.as_json(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"Saved {saved}")
    return 0


def settings_for_test_set(settings: Settings, architecture: str) -> Settings:
    """The test set replays unless asked to record: a whole run on the models costs real money, so
    `live` (the default mode) replays too, and only `KAKO_MODEL_MODE=record` calls the model."""
    from kako.evals.questions import TEST_SET

    mode = "record" if settings.model_mode == "record" else "replay"
    recording = settings.recorded_responses
    if recording is None:
        recording = TEST_SET.parent.parent / "recorded" / f"test-set-{architecture}.json"
    return settings.model_copy(update={"model_mode": mode, "recorded_responses": recording})


async def _test_set(
    architecture: str,
    only: str | None,
    *,
    household_id: uuid.UUID | None,
    save: bool,
    without_preference: bool = False,
) -> int:
    import json

    from kako.agents.chat import ModelError
    from kako.agents.model_manager import chat_backend
    from kako.db.engine import make_engine
    from kako.evals.questions import TEST_SET, TestSetError, read_test_set
    from kako.evals.runner import Outcome, render_report, run_test_set

    settings = get_settings()
    database_url = settings.database_url
    if database_url is None:
        print("KAKO_DATABASE_URL is not set.", file=sys.stderr)
        return 1
    if settings.meko_target != "local":
        # Every question is a Meko conversation: never spent from Meko Cloud's lifetime 1,000.
        print("The test set runs on local Meko only (MEKO_MCP_URL).", file=sys.stderr)
        return 1
    if without_preference and architecture != "specialists":
        print("--without-preference runs the specialists only.", file=sys.stderr)
        return 1
    settings = settings_for_test_set(
        settings, architecture + ("-without-preference" if without_preference else "")
    )
    try:
        questions = read_test_set()
    except TestSetError as exc:
        print(f"The test set can't be read: {exc}", file=sys.stderr)
        return 1
    if without_preference:
        from kako.evals.preference import preference_questions

        questions = preference_questions(questions)
    if only:
        wanted = {q.strip() for q in only.split(",") if q.strip()}
        unknown = wanted - {q.id for q in questions}
        if unknown:
            print(f"No such questions: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 1
        if save:
            print("--save writes a whole run: leave out --only.", file=sys.stderr)
            return 1
        questions = tuple(q for q in questions if q.id in wanted)
    try:
        backend = chat_backend(settings)
    except ModelError as exc:
        print(f"No model to answer with: {exc}", file=sys.stderr)
        return 1
    engine = make_engine(database_url)
    try:
        async with engine.connect() as conn:
            chosen = await _household(conn, household_id)
            if chosen is not None and without_preference and await _holds_preference(conn, chosen):
                print(
                    "This household holds the habit: --without-preference needs one that "
                    "never learned it (`kako demo run --without-learning` on an empty database).",
                    file=sys.stderr,
                )
                return 1
        if chosen is None:
            return 1

        def progress(o: Outcome) -> None:
            note = f" ({o.error})" if o.error else ""
            print(f"{o.question.id}: {o.score.value:.0%}{note}", file=sys.stderr, flush=True)

        report = await run_test_set(
            engine,
            settings,
            backend,
            questions,
            household_id=chosen,
            architecture="single" if architecture == "single" else "specialists",
            progress=progress,
        )
    finally:
        await engine.dispose()
    print(render_report(report))
    if save and without_preference:
        from kako.evals.preference import PREFERENCE_RESULTS, effect_json
        from kako.evals.results import ResultsError, load_json

        try:
            with_run = load_json(PREFERENCE_RESULTS.parent / "specialists.json")
            if with_run is None:
                raise ResultsError("specialists.json isn't saved yet: `kako test-set --save`")
            effect = effect_json(with_run, report.as_json(), [q.id for q in questions])
        except ResultsError as exc:
            print(f"Not saved: {exc}", file=sys.stderr)
            return 1
        PREFERENCE_RESULTS.write_text(
            json.dumps(effect, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(
            f"With the habit {effect['with']['score']}, without "
            f"{effect['without']['score']}; leaving out the check that cites it, "
            f"{effect['with']['score_without_citation']} and "
            f"{effect['without']['score_without_citation']}."
        )
        print(f"Saved {PREFERENCE_RESULTS}")
    elif save:
        path = TEST_SET.parent / "results" / f"{architecture}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(report.as_json(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"Saved {path}")
    return 0


async def _holds_preference(conn: Any, household_id: uuid.UUID) -> bool:
    """Whether the household holds a habit dreaming learned, in any status."""
    from typing import cast

    from sqlalchemy import Table, select

    from kako.db.models import Fact
    from kako.facts.attributes import HABIT

    fact = cast(Table, Fact.__table__)
    found = await conn.execute(
        select(fact.c.id)
        .where(fact.c.household_id == household_id, fact.c.attribute == HABIT)
        .limit(1)
    )
    return found.first() is not None


async def _dream_end(session_id: uuid.UUID, at: datetime | None) -> int:
    from kako.db.engine import make_engine
    from kako.dreaming.job import DreamError, end_session

    settings = get_settings()
    if settings.database_url is None:
        print("KAKO_DATABASE_URL is not set.", file=sys.stderr)
        return 1
    if at is not None and at.tzinfo is None:
        print("--at needs its time zone, such as +08:00.", file=sys.stderr)
        return 1
    engine = make_engine(settings.database_url)
    try:
        run_id = await end_session(engine, session_id, at or datetime.now(UTC))
    except DreamError as exc:
        print(f"Can't end it: {exc}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    print(f"Session {session_id} ended; dreaming run {run_id} is queued (kako dream run).")
    return 0


async def _dream_run(session_id: uuid.UUID | None, at: datetime | None) -> int:
    from sqlalchemy import select

    from kako.agents.chat import ModelError
    from kako.agents.model_manager import chat_backend
    from kako.db.engine import make_engine
    from kako.db.meko_log import DbCallLog
    from kako.dreaming.job import DREAM_RUN, MEKO_CALLS, DreamError, queued_runs, run_dream
    from kako.dreaming.memories import settle_memories
    from kako.health import safe_error
    from kako.meko.client import MekoError
    from kako.meko.mcp import open_meko

    settings = get_settings()
    if settings.database_url is None:
        print("KAKO_DATABASE_URL is not set.", file=sys.stderr)
        return 1
    if at is not None and at.tzinfo is None:
        print("--at needs its time zone, such as +08:00.", file=sys.stderr)
        return 1
    try:
        backend = chat_backend(settings)
    except ModelError as exc:
        print(f"No model to dream with: {exc}", file=sys.stderr)
        return 1
    engine = make_engine(settings.database_url)
    failed = 0
    try:
        if session_id is None:
            runs = await queued_runs(engine)
        else:
            async with engine.connect() as conn:
                found = (
                    await conn.execute(
                        select(DREAM_RUN.c.id).where(DREAM_RUN.c.session_id == session_id)
                    )
                ).scalar_one_or_none()
            if found is None:
                print("That session has no dreaming run: end it first.", file=sys.stderr)
                return 1
            runs = [found]
        if not runs:
            print("No dreaming run is waiting.")
        for run_id in runs:
            calls = DbCallLog(engine)
            try:
                async with open_meko(settings, calls, max_calls=MEKO_CALLS) as meko:
                    report = await run_dream(engine, meko, settings, backend, run_id, now=at)
                    settled = await settle_memories(
                        engine, meko, now=at or datetime.now(UTC), run_id=run_id
                    )
            except (DreamError, MekoError, ModelError) as exc:
                print(f"Dreaming run {run_id} failed: {safe_error(exc)}", file=sys.stderr)
                failed += 1
                continue
            if not report.ran:
                print(f"Dreaming run {run_id}: {report.status} already, nothing to do.")
                continue
            again = f", attempt {report.attempt}" if report.attempt > 1 else ""
            print(
                f"Dreaming run {run_id} (session {report.session_id}{again}): "
                f"{len(report.proposed)} proposal(s) waiting for a yes."
            )
            for o in report.outcomes:
                why = f": {o.reason}" if o.reason else ""
                print(f"- {o.outcome}: {o.finding.shown}{why}")
            if report.habits is not None:
                for h in report.habits.outcomes:
                    print(f"- habit {h.status}: {h.habit}" + (f" ({h.reason})" if h.reason else ""))
                if report.habits.error:
                    print(f"- habits: the look stopped, {report.habits.error}", file=sys.stderr)
            if report.changes is not None:
                for c in report.changes.outcomes:
                    why = f" ({c.reason})" if c.reason else ""
                    print(f"- changed plan, {c.status.replace('_', ' ')}: {c.rule or '-'}{why}")
                if report.changes.error:
                    print(f"- changes: the look stopped, {report.changes.error}", file=sys.stderr)
            if report.promotions:
                print(
                    f"- {len(report.promotions)} promotion(s) offered for sharing: each can't be "
                    "undone, so approving one asks again (--confirm-promotion)"
                )
            if report.candidates:
                print(
                    f"Memories Meko extracted: {len(report.candidates)}; {settled.linked} linked, "
                    f"{settled.deleted} deleted, {settled.waiting} waiting."
                )
                for problem in settled.problems:
                    print(f"- {problem}", file=sys.stderr)
    finally:
        await engine.dispose()
    return 1 if failed else 0


async def _dream_settle(at: datetime | None) -> int:
    from kako.db.engine import make_engine
    from kako.db.meko_log import DbCallLog
    from kako.dreaming.job import MEKO_CALLS
    from kako.dreaming.memories import settle_memories
    from kako.health import safe_error
    from kako.meko.client import MekoError
    from kako.meko.mcp import open_meko

    settings = get_settings()
    if settings.database_url is None:
        print("KAKO_DATABASE_URL is not set.", file=sys.stderr)
        return 1
    if at is not None and at.tzinfo is None:
        print("--at needs its time zone, such as +08:00.", file=sys.stderr)
        return 1
    engine = make_engine(settings.database_url)
    try:
        async with open_meko(settings, DbCallLog(engine), max_calls=MEKO_CALLS) as meko:
            report = await settle_memories(engine, meko, now=at or datetime.now(UTC))
    except MekoError as exc:
        print(f"Can't settle: {safe_error(exc)}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    print(f"{report.linked} linked, {report.deleted} deleted, {report.waiting} waiting.")
    for problem in report.problems:
        print(f"- {problem}", file=sys.stderr)
    return 1 if report.problems else 0


async def _dream_check(household_id: uuid.UUID | None) -> int:
    from kako.db.engine import make_engine
    from kako.db.meko_log import DbCallLog
    from kako.dreaming.memories import CHECK_CALLS, check_extracted
    from kako.health import safe_error
    from kako.meko.client import MekoError
    from kako.meko.mcp import open_meko

    settings = get_settings()
    if settings.database_url is None:
        print("KAKO_DATABASE_URL is not set.", file=sys.stderr)
        return 1
    engine = make_engine(settings.database_url)
    try:
        async with open_meko(settings, DbCallLog(engine), max_calls=CHECK_CALLS) as meko:
            problems = await check_extracted(engine, meko, household_id=household_id)
    except MekoError as exc:
        print(f"Can't check: {safe_error(exc)}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    if not problems:
        print("V-14 passes: every memory Meko extracted from a dreamed session is settled.")
        return 0
    for problem in problems:
        print(f"V-14: {problem}")
    return 1


async def _dream_eval(only: str | None, *, household_id: uuid.UUID | None, save: bool) -> int:
    import json

    from sqlalchemy import select

    from kako.agents.chat import ModelError
    from kako.agents.model_manager import chat_backend
    from kako.db.engine import make_engine
    from kako.db.models import Household
    from kako.demo.sessions import RECORDED_DIR
    from kako.evals.dreaming import (
        LABELLED,
        CaseResult,
        LabelledError,
        read_labelled,
        render_labelled,
        run_labelled,
    )

    settings = get_settings()
    database_url = settings.database_url
    if database_url is None:
        print("KAKO_DATABASE_URL is not set.", file=sys.stderr)
        return 1
    # Like the test set: it replays unless asked to record, since a whole run spends.
    mode = "record" if settings.model_mode == "record" else "replay"
    recording = settings.recorded_responses or RECORDED_DIR / "dreaming.json"
    settings = settings.model_copy(update={"model_mode": mode, "recorded_responses": recording})
    try:
        cases = read_labelled()
    except LabelledError as exc:
        print(f"The labelled set can't be read: {exc}", file=sys.stderr)
        return 1
    if only:
        wanted = {c.strip() for c in only.split(",") if c.strip()}
        unknown = wanted - {c.id for c in cases}
        if unknown:
            print(f"No such cases: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 1
        if save:
            print("--save writes a whole run: leave out --only.", file=sys.stderr)
            return 1
        cases = tuple(c for c in cases if c.id in wanted)
    try:
        backend = chat_backend(settings)
    except ModelError as exc:
        print(f"No model to dream with: {exc}", file=sys.stderr)
        return 1
    engine = make_engine(database_url)
    try:
        async with engine.connect() as conn:
            chosen = await _household(conn, household_id)
            if chosen is None:
                return 1
            table = Household.__table__
            name = (
                await conn.execute(select(table.c.name).where(table.c.id == chosen))
            ).scalar_one()

        def progress(r: CaseResult) -> None:
            note = f" ({r.error})" if r.error else ""
            print(
                f"{r.case.id}: {len(r.found)} of {len(r.case.expect)} found{note}",
                file=sys.stderr,
                flush=True,
            )

        try:
            report = await run_labelled(
                engine,
                settings,
                backend,
                cases,
                household_id=chosen,
                household_name=name,
                progress=progress,
            )
        except LabelledError as exc:
            print(f"The labelled set doesn't fit this household: {exc}", file=sys.stderr)
            return 1
    finally:
        await engine.dispose()
    print(render_labelled(report))
    if save:
        path = LABELLED.parent / "results.json"
        path.write_text(
            json.dumps(report.as_json(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"Saved {path}")
    return 0 if report.passed else 1


async def _dream_habits(
    only: str | None, *, split: str, runs: int, max_usd: Decimal | None, save: bool
) -> int:
    import json
    from dataclasses import replace

    from kako.agents.chat import ModelError
    from kako.agents.model_manager import ModelManager, chat_backend
    from kako.agents.spend import MemoryLlmLog
    from kako.db.engine import make_engine
    from kako.db.llm_log import DbLlmLog
    from kako.evals.habits import (
        RESULTS,
        HabitResult,
        HabitSetError,
        read_habit_set,
        render_habits,
        run_habits,
    )

    settings = settings_for_set("habits.json", max_usd)
    if settings is None:
        return 1
    mode = settings.model_mode
    if save and (only or split != "held"):
        print("--save writes the held-back half: leave out --only and --split.", file=sys.stderr)
        return 1
    try:
        cases = read_habit_set()
    except HabitSetError as exc:
        print(f"The habit set can't be read: {exc}", file=sys.stderr)
        return 1
    if only:
        wanted = {c.strip() for c in only.split(",") if c.strip()}
        unknown = wanted - {c.id for c in cases}
        if unknown:
            print(f"No such households: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 1
        cases = tuple(c for c in cases if c.id in wanted)
    else:
        cases = tuple(c for c in cases if c.split == split)
    try:
        backend = chat_backend(settings)
    except ModelError as exc:
        print(f"No model to look for habits with: {exc}", file=sys.stderr)
        return 1

    def progress(r: HabitResult) -> None:
        print(f"{r.case.id} run {r.run}: {len(r.held)} accepted", file=sys.stderr, flush=True)

    started = datetime.now(UTC)
    url = settings.database_url if mode == "record" else None
    engine = make_engine(url) if url is not None else None
    try:
        log = DbLlmLog(engine) if engine is not None else MemoryLlmLog()
        manager = ModelManager(settings, backend, log)
        report = await run_habits(
            manager, cases, runs=runs, mode=mode, at=started, progress=progress
        )
        spent = await log.spent_since(started)
    finally:
        if engine is not None:
            await engine.dispose()
    report = replace(report, cost_usd=spent)
    print(render_habits(report))
    if save:
        RESULTS.write_text(
            json.dumps(report.as_json(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"Saved {RESULTS}")
    return 0 if report.passed else 1


async def _dream_next(only: str | None, *, runs: int, max_usd: Decimal | None, save: bool) -> int:
    import json
    from dataclasses import replace

    from kako.agents.chat import ModelError
    from kako.agents.model_manager import ModelManager, chat_backend
    from kako.agents.spend import MemoryLlmLog
    from kako.db.engine import make_engine
    from kako.db.llm_log import DbLlmLog
    from kako.evals.habits import HabitSetError, read_habit_set
    from kako.evals.next_choices import (
        RESULTS,
        NextChoiceError,
        NextResult,
        read_next_choices,
        render_next,
        run_next_choices,
    )

    settings = settings_for_set("next-choices.json", max_usd)
    if settings is None:
        return 1
    if save and only:
        print("--save writes every household: leave out --only.", file=sys.stderr)
        return 1
    try:
        choices = read_next_choices(read_habit_set())
    except (HabitSetError, NextChoiceError) as exc:
        print(f"The next choices can't be read: {exc}", file=sys.stderr)
        return 1
    if only:
        wanted = {c.strip() for c in only.split(",") if c.strip()}
        unknown = wanted - {n.household.id for n in choices}
        if unknown:
            print(f"No such habit households: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 1
        choices = tuple(n for n in choices if n.household.id in wanted)
    try:
        backend = chat_backend(settings)
    except ModelError as exc:
        print(f"No model to advise with: {exc}", file=sys.stderr)
        return 1

    def progress(r: NextResult) -> None:
        verdict = "failed" if r.error else "match" if r.matched else "miss"
        print(f"{r.choice.ref} run {r.run}, {r.arm}: {verdict}", file=sys.stderr, flush=True)

    started = datetime.now(UTC)
    mode = settings.model_mode
    url = settings.database_url if mode == "record" else None
    engine = make_engine(url) if url is not None else None
    try:
        log = DbLlmLog(engine) if engine is not None else MemoryLlmLog()
        manager = ModelManager(settings, backend, log)
        report = await run_next_choices(
            manager, choices, runs=runs, mode=mode, at=started, progress=progress
        )
        spent = await log.spent_since(started)
    finally:
        if engine is not None:
            await engine.dispose()
    report = replace(report, cost_usd=spent)
    print(render_next(report))
    failed = sum(r.error is not None for r in report.results)
    if save and failed:
        print(f"Not saved: {failed} answers failed.", file=sys.stderr)
    elif save:
        RESULTS.write_text(
            json.dumps(report.as_json(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"Saved {RESULTS}")
    return 1 if failed else 0


async def _path(
    household_id: uuid.UUID | None,
    on: date | None,
    known_at: datetime | None,
    *,
    months: int | None,
    facts_of: int | None,
) -> int:
    from sqlalchemy import select

    from kako.db.fact_store import load_entities, snapshot
    from kako.db.models import Household
    from kako.engine import EngineInputError
    from kako.engine.path import walk
    from kako.planning.path import month_row, newly_read, reached, read_by, table

    if known_at is not None and known_at.tzinfo is None:
        print("--known-at needs its time zone, such as +08:00.", file=sys.stderr)
        return 1

    async def work(conn: AsyncConnection) -> int:
        chosen = await _household(conn, household_id)
        if chosen is None:
            return 1
        household = Household.__table__
        head = (
            (await conn.execute(select(household).where(household.c.id == chosen))).mappings().one()
        )
        entities = await load_entities(conn, chosen)
        snap = await snapshot(conn, chosen, on or head["as_of_date"], known_at)
        try:
            path = walk(snap, entities, months=months)
        except EngineInputError as exc:
            print(f"The engine can't read these facts: {exc}", file=sys.stderr)
            return 1
        by_id, names = {f.id: f for f in snap.rows}, {e.id: e for e in entities}
        if facts_of is not None:
            if not 1 <= facts_of <= len(path.months):
                print(f"The path has {len(path.months)} months.", file=sys.stderr)
                return 1
            print("\n".join(read_by(path.months[facts_of - 1], by_id, names)))
            return 0
        print(f"{head['name']} from {snap.on}" + (f", as known at {known_at}" if known_at else ""))
        lines = table(month_row(m) for m in path.months)
        print(lines[0])
        for i, month in enumerate(path.months):
            if i:
                for change in newly_read(month, path.months[i - 1], by_id, names):
                    print(f"  now: {change}")
            print(lines[i + 1])
        for line in reached(path, names):
            print(line)
        return 0

    return await _connected(work)


async def _bill(
    household_id: uuid.UUID | None,
    on: date | None,
    known_at: datetime | None,
    *,
    amount: str,
    offers: list[list[str]],
    place: str | None,
    kind: str,
) -> int:
    from sqlalchemy import select

    from kako.agents.present import money
    from kako.db.fact_store import load_entities, snapshot
    from kako.db.lesson_store import read_lessons
    from kako.db.models import Household
    from kako.engine import EngineInputError
    from kako.engine.path import walk
    from kako.engine.ways import Terms, ways
    from kako.lessons.kept import for_place
    from kako.planning.lessons import headline, state
    from kako.planning.ways import (
        comes_first,
        read_bill,
        read_terms,
        table,
        terms_words,
        way_row,
        without_it,
    )

    if known_at is not None and known_at.tzinfo is None:
        print("--known-at needs its time zone, such as +08:00.", file=sys.stderr)
        return 1
    try:
        bill = read_bill(amount)
        asked = [("All of it now", Terms())]
        asked += [(name, read_terms(*terms, bill=bill)) for name, *terms in offers]
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    async def work(conn: AsyncConnection) -> int:
        chosen = await _household(conn, household_id)
        if chosen is None:
            return 1
        household = Household.__table__
        head = (
            (await conn.execute(select(household).where(household.c.id == chosen))).mappings().one()
        )
        entities = await load_entities(conn, chosen)
        names = {e.id: e for e in entities}
        # Walked from the household's own date, as the date is; the bill falls on its day.
        today = head["as_of_date"]
        day_ = on or today
        snap = await snapshot(conn, chosen, min(day_, today), known_at)
        lessons = for_place(await read_lessons(conn, chosen), place, kind) if place else ()
        named = {f"Lesson {n}" if n > 1 else "Lesson": k for n, k in enumerate(lessons, start=1)}
        offered = [*asked, *((name, k.lesson.terms) for name, k in named.items())]
        try:
            without, found = walk(snap, entities), ways(snap, entities, bill, offered, day_)
        except EngineInputError as exc:
            print(f"The engine can't read these facts: {exc}", file=sys.stderr)
            return 1
        print(f"{head['name']}, a bill of {money(bill)} on {day_}")
        if (line := without_it(without, names)) is not None:
            print(line)
        if (line := comes_first(found, names)) is not None:
            print(line)
        print("\n".join(table([way_row(w, names) for w in found])))
        for way in found[1:]:
            print(f"  {way.name}: {terms_words(way.terms)}")
            if way.name in named:
                kept = named[way.name]
                print(f"    {headline(kept.lesson)} ({state(kept)})")
        if place and not lessons:
            print(f"No lesson kept here covers a {kind} bill at {place} (kako lessons find).")
        return 0

    return await _connected(work)


async def _every_plan(
    household_id: uuid.UUID | None,
    on: date | None,
    known_at: datetime | None,
    *,
    amount: str | None,
    without: int,
) -> int:
    from sqlalchemy import select

    from kako.db.fact_store import load_entities, snapshot
    from kako.db.models import Household
    from kako.engine import EngineInputError
    from kako.engine.tried import NothingToTry, try_plans
    from kako.planning import tried as words
    from kako.planning.ways import read_bill

    if known_at is not None and known_at.tzinfo is None:
        print("--known-at needs its time zone, such as +08:00.", file=sys.stderr)
        return 1
    try:
        bill = None if amount is None else read_bill(amount)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    async def work(conn: AsyncConnection) -> int:
        chosen = await _household(conn, household_id)
        if chosen is None:
            return 1
        household = Household.__table__
        head = (
            (await conn.execute(select(household).where(household.c.id == chosen))).mappings().one()
        )
        entities = await load_entities(conn, chosen)
        snap = await snapshot(conn, chosen, on or head["as_of_date"], known_at)
        try:
            tried = try_plans(snap, entities, bill=bill, without=without)
        except EngineInputError as exc:
            print(f"The engine can't read these facts: {exc}", file=sys.stderr)
            return 1
        except NothingToTry as exc:
            print(f"Nothing to try: {words.nothing(exc, entities)}.", file=sys.stderr)
            return 1
        asked, today = words.asked_of(tried, entities), tried.own[0]
        print(f"{head['name']} on {snap.on}. {words.was_tried(tried, asked)}")
        shown = words.picks(tried)
        print("\n".join(words.table([words.trial_row(tried, t, title) for title, t in shown])))
        for title, trial in shown:
            if trial.rule is None:
                print(f"  {title}: {words.beaten_words(tried, trial, asked)}")
                continue
            print(f"  {title}: {words.rule_words(trial.rule, asked)}")
            print(f"    Beside today's plan: {words.against(trial, today)}")
        print("  These are counts of the bad months tried, not how likely one is.")
        return 0

    return await _connected(work)


def _months_test(*, save: bool) -> int:
    import json

    from kako.evals.months import RESULTS, render, run

    report = run()
    print(render(report))
    if save:
        RESULTS.write_text(json.dumps(report.as_json(), indent=1) + "\n", encoding="utf-8")
        print(f"Saved {RESULTS}")
    return 0


async def _months(
    household_id: uuid.UUID | None, on: date | None, known_at: datetime | None, *, propose: bool
) -> int:
    from sqlalchemy import select

    from kako.db.fact_store import load_entities
    from kako.db.models import Household
    from kako.db.moment import read_moment, write_moment
    from kako.dreaming.months import look_at_months, propose_from_months
    from kako.engine import EngineInputError
    from kako.planning.months import date_rows, dates, line_rows

    if known_at is not None and known_at.tzinfo is None:
        print("--known-at needs its time zone, such as +08:00.", file=sys.stderr)
        return 1

    async def work(conn: AsyncConnection) -> int:
        chosen = await _household(conn, household_id)
        if chosen is None:
            return 1
        household = Household.__table__
        head = (
            (await conn.execute(select(household).where(household.c.id == chosen))).mappings().one()
        )
        day_ = on or head["as_of_date"]
        now = known_at or await (write_moment if propose else read_moment)(conn, chosen)
        entities = await load_entities(conn, chosen)
        snap, found = await look_at_months(conn, chosen, day_, now)
        if not found:
            print(f"{head['name']}: no real months yet.")
            return 0
        print(f"{head['name']}, real months up to {day_}")
        for line in found:
            print("\n".join(line_rows(line)))
        try:
            print("\n".join(date_rows(dates(snap, entities, found), {e.id: e for e in entities})))
        except EngineInputError as exc:
            print(f"The engine can't read these facts: {exc}", file=sys.stderr)
            return 1
        if propose:
            words = {
                "proposed": "proposed",
                "waiting": "already waits for a yes",
                "refused_lately": "turned down lately: asked again after two more months",
            }
            for looked in await propose_from_months(conn, chosen, on=day_, now=now):
                which = f" ({looked.proposal_id})" if looked.proposal_id else ""
                print(f"{looked.line.name}: {words[looked.outcome]}{which}")
            await conn.commit()
        return 0

    return await _connected(work)


def _shown(figure: Figure) -> str:
    """A figure in plain words: pesos with centavos, whole months, a ratio, a date."""
    value = figure.value
    flag = f"  [{figure.flag}]" if figure.flag else ""
    if value is None:
        return f"no value{flag}"
    if figure.unit == "centavos" and isinstance(value, int):
        sign = "-" if value < 0 else ""
        pesos, centavos = divmod(abs(value), 100)
        return f"{sign}₱{pesos:,}.{centavos:02d}{flag}"
    if figure.unit == "months":
        return f"{value} months{flag}"
    if figure.unit == "ratio" and isinstance(value, Decimal):
        return f"{value}{flag}"
    return f"{value}{flag}"


if __name__ == "__main__":
    raise SystemExit(main())
