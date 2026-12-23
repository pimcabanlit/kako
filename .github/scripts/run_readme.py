"""Run the README's "Run it" section as a reader would, then look at what they would see.

    python3 .github/scripts/run_readme.py

Every `sh` block under "## Run it" runs in order, each in a shell of its own that starts in the
repository's folder, as the README says. A block that says "leave it running" is left running. Then
the script looks through the web app, as the browser does: the story is in it (four sessions and four
plans), and an adult can accept an option of the last plan with no model. Exit 1 with the failing
command's output.

It installs Meko and starts a Postgres container, so it is for a machine to throw away (CI).
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
WEB = "http://127.0.0.1:3000"
STEP_SECONDS = 600
ANSWER_SECONDS = 120
SESSIONS = PLANS = 4


def steps(readme: str) -> list[str]:
    """The `sh` blocks between "## Run it" and the next heading of that level."""
    section = re.search(r"^## Run it\n(.*?)(?=^## )", readme, re.DOTALL | re.MULTILINE)
    if section is None:
        raise SystemExit('README.md has no "## Run it" section')
    return re.findall(r"^```sh\n(.*?)^```", section[1], re.DOTALL | re.MULTILINE)


def read(path: str) -> bytes:
    with urllib.request.urlopen(WEB + path, timeout=30) as reply:
        return bytes(reply.read())


def accept_an_option(plan_id: str) -> dict[str, Any]:
    """The tour's third step: an adult of the household takes the plan's first option."""
    household = json.loads(read("/api/v1/household"))
    adult = next(p for p in household["people"] if p["role"] == "adult")
    option = json.loads(read(f"/api/v1/plans/{plan_id}"))["options"][0]["label"]
    body = {"option": option, "person_id": adult["id"], "words": "We want the fund full first."}
    request = urllib.request.Request(
        f"{WEB}/api/v1/plans/{plan_id}/accept",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as reply:
            return dict(json.loads(reply.read()))
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"accepting {option!r} was refused: {exc.read().decode()}") from exc


def wait_for_the_app(servers: list[tuple[str, subprocess.Popen[bytes], Path]]) -> None:
    until = time.monotonic() + ANSWER_SECONDS
    while True:
        for first_line, server, log in servers:
            if server.poll() is not None:
                raise SystemExit(f"{first_line}\nstopped on its own:\n{log.read_text()[-3000:]}")
        try:
            read("/")
            read("/api/v1/plans")
            return
        except OSError as exc:
            if time.monotonic() > until:
                logs = "\n".join(f"{n}\n{log.read_text()[-3000:]}" for n, _, log in servers)
                raise SystemExit(f"the web app didn't answer: {exc}\n{logs}") from exc
            time.sleep(2)


def main() -> None:
    blocks = steps((ROOT / "README.md").read_text(encoding="utf-8"))
    logs = Path(tempfile.mkdtemp(prefix="kako-readme-"))
    servers: list[tuple[str, subprocess.Popen[bytes], Path]] = []
    try:
        for n, block in enumerate(blocks, start=1):
            first_line = block.splitlines()[0]
            print(f"\n== {first_line}", flush=True)
            shell = ["bash", "-euo", "pipefail", "-c", block]
            if "leave it running" in first_line:
                log = logs / f"{n}.log"
                with log.open("wb") as out:
                    server = subprocess.Popen(
                        shell, cwd=ROOT, stdout=out, stderr=out, start_new_session=True
                    )
                servers.append((first_line, server, log))
            else:
                started = time.monotonic()
                subprocess.run(shell, cwd=ROOT, check=True, timeout=STEP_SECONDS)
                print(f"-- {time.monotonic() - started:.0f} s", flush=True)
        if len(servers) != 2:
            raise SystemExit(f"expected the API and the web app left running, found {len(servers)}")
        wait_for_the_app(servers)
        sessions, plans = (json.loads(read(f"/api/v1/{what}")) for what in ("sessions", "plans"))
        print(f"\nThe web app answers, with {len(sessions)} sessions and {len(plans)} plans.")
        if (len(sessions), len(plans)) != (SESSIONS, PLANS):
            raise SystemExit(f"expected {SESSIONS} sessions and {PLANS} plans")
        (waiting,) = [p for p in plans if p["status"] == "proposed"]
        accepted = accept_an_option(waiting["id"])["accepted"]
        print(f"Plan v{waiting['version']}: accepted {accepted['option']!r}, with no model.")
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"a README step failed with exit code {exc.returncode}") from exc
    finally:
        for _, server, _ in servers:
            subprocess.run(["pkill", "-TERM", "-s", str(server.pid)], check=False)


if __name__ == "__main__":
    main()
