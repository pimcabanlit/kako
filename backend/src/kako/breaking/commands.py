"""`kako break`: kill Kako while it writes, then check what it promised."""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import sys
from pathlib import Path
from typing import Any, Final

RESULTS: Final = (
    Path(__file__).resolve().parents[4] / "data" / "test-set" / "results" / "break.json"
)


def add_parser(commands: Any) -> None:
    breaking = commands.add_parser(
        "break",
        help="try to break Kako: workers change one household at once while they are killed and "
        "their connections cut, then every promise is checked. It uses a database of its own on "
        "the KAKO_DATABASE_URL server and drops it; no model, no Meko. Exit 1 if a promise broke, "
        "or had nothing to check",
    )
    breaking.add_argument("--seconds", type=int, default=30, help="how long to keep at it (30)")
    breaking.add_argument("--workers", type=int, default=6, help="how many at once (6)")
    breaking.add_argument("--seed", type=int, help="what is tried, and when to kill (random)")
    breaking.add_argument("--keep", action="store_true", help="leave its database for a look")
    breaking.add_argument(
        "--save", action="store_true", help="write the report to data/test-set/results/break.json"
    )


def run(args: argparse.Namespace) -> int:
    from sqlalchemy.exc import DBAPIError

    from kako.breaking.run import BreakError, render, try_to_break
    from kako.health import safe_error
    from kako.settings import get_settings

    if not 1 <= args.seconds <= 3600 or not 2 <= args.workers <= 64:
        print("--seconds is 1 to 3600, and --workers 2 to 64.", file=sys.stderr)
        return 1
    seed = args.seed if args.seed is not None else secrets.randbelow(1_000_000)
    try:
        report = asyncio.run(
            try_to_break(
                get_settings(), seconds=args.seconds, workers=args.workers, seed=seed,
                keep=args.keep, say=lambda line: print(line, file=sys.stderr, flush=True),
            )
        )  # fmt: skip
    except BreakError as exc:
        print(f"Not tried: {exc}", file=sys.stderr)
        return 1
    except (DBAPIError, OSError) as exc:
        print(
            f"Not tried: {safe_error(exc)}. The user in KAKO_DATABASE_URL has to be able to create "
            "a database.",
            file=sys.stderr,
        )
        return 1
    print(render(report))
    if args.save and not (report.held or report.broke):
        print("Not saved: it tried too little to say anything.", file=sys.stderr)
    elif args.save:
        RESULTS.write_text(json.dumps(report.as_json(), indent=1) + "\n", encoding="utf-8")
        print(f"Saved {RESULTS}")
    return 0 if report.held else 1
