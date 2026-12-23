"""`kako turns`: the turns that stopped before they were answered, and finishing them
(docs/architecture.md, "Turns that survive a crash").

Kako finishes by itself, when it starts, what its last process left. These are for the rest.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kako.agents.shown import TurnOut
    from kako.db.turn_journal import Unfinished
    from kako.settings import Settings


def add_parser(commands: Any) -> None:
    turns = commands.add_parser(
        "turns", help="turns that stopped before they were answered: what waits, and finishing it"
    )
    subs = turns.add_subparsers(dest="turn_command", required=True)
    listed = subs.add_parser("list", help="each unfinished turn, why it stopped, and what it has")
    finish = subs.add_parser(
        "finish",
        help="finish them, oldest first; the model calls a turn finished aren't asked, or paid "
        "for, again (KAKO_MODEL_MODE: live, record or replay)",
    )
    finish.add_argument("--session", type=uuid.UUID, help="only this session's")
    for sub in (listed, finish):
        sub.add_argument("--household", type=uuid.UUID, help="needed when there are several")


def run(args: argparse.Namespace) -> int:
    return asyncio.run(_run(args))


async def _run(args: argparse.Namespace) -> int:
    from kako.cli import _household
    from kako.db.engine import make_engine
    from kako.db.turn_journal import all_unfinished
    from kako.settings import get_settings

    settings = get_settings()
    if settings.database_url is None:
        print("KAKO_DATABASE_URL is not set.", file=sys.stderr)
        return 1
    engine = make_engine(settings.database_url)
    try:
        async with engine.connect() as conn:
            chosen = await _household(conn, args.household)
            if chosen is None:
                return 1
            waiting = await all_unfinished(conn, chosen)
        if args.turn_command == "list":
            print("\n".join(turn_lines(waiting)))
            return 0
        if args.session is not None:
            waiting = [u for u in waiting if u.run.session_id == args.session]
        free = [u for u in waiting if not u.working]
        if not free:
            print("\n".join(turn_lines(waiting)))
            return 0
        return max([await _finish(engine, settings, u) for u in free])
    finally:
        await engine.dispose()


def turn_lines(waiting: list[Unfinished]) -> list[str]:
    from kako.db.turn_journal import DIED

    if not waiting:
        return ["No turn is waiting."]
    lines = []
    for u in waiting:
        lines.append(f'"{" ".join(u.run.message.split())}"')
        if u.working:
            lines.append("  Kako is answering it now.")
        elif u.run.sealed is not None:
            lines.append(f"  Stopped: {u.run.why or DIED}")
            lines.append("  Its answer is ready: no model will be asked.")
        else:
            calls = "model call" if u.finished_calls == 1 else "model calls"
            lines.append(f"  Stopped: {u.run.why or DIED}")
            lines.append(f"  {u.finished_calls} finished {calls} won't be asked again.")
        lines.append(f"  kako turns finish --session {u.run.session_id}")
    return lines


async def _finish(engine: AsyncEngine, settings: Settings, left: Unfinished) -> int:
    from contextlib import AsyncExitStack, suppress

    from kako.agents.ask import MEKO_CALLS, SessionError, load_session
    from kako.agents.brief_store import BriefStoreError
    from kako.agents.chat import ModelError
    from kako.agents.model_manager import chat_backend
    from kako.agents.orchestrator import OrchestratorError
    from kako.agents.pick_up import pick_up_turn
    from kako.db.meko_log import DbCallLog
    from kako.health import safe_error
    from kako.lessons.share import LessonsOff, family_lessons, shared_settings
    from kako.meko.client import MekoError
    from kako.meko.mcp import open_meko

    try:
        session = await load_session(engine, left.run.session_id)
        async with AsyncExitStack() as stack:
            meko, family = None, None
            if session.in_meko:
                calls = DbCallLog(engine, session.session_id)
                meko = await stack.enter_async_context(
                    open_meko(settings, calls, max_calls=MEKO_CALLS)
                )
                with suppress(LessonsOff):
                    shared = shared_settings(settings)
                    family = family_lessons(
                        engine,
                        lambda log, most: open_meko(shared, log, max_calls=most),
                        session.household_id,
                        session.session_id,
                    )
            shown = await pick_up_turn(
                engine, meko, settings, chat_backend(settings), session, left.run.seed,
                family=family,
            )  # fmt: skip
    except SessionError as exc:
        print(f"Not finished: {exc}", file=sys.stderr)
        return 1
    except (ModelError, MekoError, BriefStoreError, OrchestratorError) as exc:
        print(f"It stopped again: {safe_error(exc)}", file=sys.stderr)
        return 1
    print("\n".join(answer_lines(shown)))
    return 0


def answer_lines(shown: TurnOut) -> list[str]:
    cost = shown.cost
    lines = [shown.reply, *(f"{o.label}: {o.summary}" for o in shown.options)]
    lines.append(
        f"Answered at attempt {cost.attempts}: {cost.reused_calls} finished model calls weren't "
        f"asked again. US${cost.usd} in all."
    )
    return lines
