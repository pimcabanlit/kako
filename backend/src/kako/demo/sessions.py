"""The demo household's scripted sessions (`data/demo-household/sessions/*.toml`), read and checked.

A session names its title, the household's date (`on`), what Kako knew then (`known_at`, so a
database loaded with the whole story answers as it would have then), the recording its turns replay
from (a file in `data/recorded/`), and each turn: who speaks, its seed and the message, and
optionally what Kako knew at that turn (a later `known_at`) and an `approve` step after it: an adult
approves what the turn proposed, at a time in the story.

A turn may instead end with an `accept` step: an adult accepts the option that leaves the household
with the amounts named, and says why, as "Accept this option" does in the app. The decision that
makes is the one `decisions.toml` has for the session. `ends` is when a session ended and was
dreamed over, from the same recording.

A session whose approval or choice writes rows of `changes.csv` names them in `writes`: demo mode
tells the story without them, the session writes them through its own proposals, and code checks
that what it wrote is what those rows say (`check_writes`). `learning.toml` is what dreaming learns
in the story between sessions (`read_learning`). A session after it may name a second recording,
`recording_without`: the same session played on a household that never learned (`unlearned`), so
what learning changes can be compared (`evals/session_habit.py`). Pure: no database, Meko or clock.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Final

from kako.demo.files import DEMO_DIR, DemoHousehold, parse_money

SESSIONS_DIR: Final = DEMO_DIR / "sessions"
LEARNING: Final = DEMO_DIR / "learning.toml"
RECORDED_DIR: Final = DEMO_DIR.parent / "recorded"
SEED: Final = re.compile(r"^[a-z0-9][a-z0-9:_-]{0,39}$")  # as the session API takes it
RECORDING: Final = re.compile(r"^[a-z0-9][a-z0-9_-]*\.json$")  # a file name, never a path


class DemoSessionError(Exception):
    """A session file that isn't as demo mode needs it."""


@dataclass(frozen=True)
class Approval:
    """After a turn: `by` (an adult's key) approves everything the turn proposed, `at` then."""

    by: str
    at: datetime


@dataclass(frozen=True)
class Acceptance:
    """After a turn: `by` (an adult's key) accepts the option of its plan that comes to `amounts` a
    month (centavos by entity key; anything not named gets nothing), and says why."""

    by: str
    at: datetime
    words: str
    amounts: Mapping[str, int]


@dataclass(frozen=True)
class DemoTurn:
    speaker: str  # a person's key in people.csv
    seed: str
    message: str
    known_at: datetime | None = None  # None: the session's
    approve: Approval | None = None
    accept: Acceptance | None = None


@dataclass(frozen=True)
class DemoSession:
    name: str  # the file's stem: session-2
    title: str
    on: date
    known_at: datetime
    recording: Path
    turns: tuple[DemoTurn, ...]
    writes: tuple[int, ...] = ()  # changes.csv rows its approvals and choices write (their seq)
    ends: datetime | None = None  # when it ended and was dreamed over; None: not in its file
    recording_without: Path | None = None  # the same session where dreaming learned nothing

    def unlearned(self) -> DemoSession | None:
        """The session as played on a household that never learned; None when it has none."""
        if self.recording_without is None:
            return None
        return replace(self, recording=self.recording_without)

    def known_at_of(self, turn: DemoTurn) -> datetime:
        return turn.known_at or self.known_at


def read_sessions(
    folder: Path = SESSIONS_DIR, *, people: frozenset[str], recorded: Path = RECORDED_DIR
) -> tuple[DemoSession, ...]:
    """Every session in the folder, in name order. `people`: the speakers that may appear."""
    sessions = tuple(_session(path, people, recorded) for path in sorted(folder.glob("*.toml")))
    seeds = [t.seed for s in sessions for t in s.turns]
    if len(set(seeds)) != len(seeds):
        raise DemoSessionError("two turns share a seed")
    return sessions


def _session(path: Path, people: frozenset[str], recorded: Path) -> DemoSession:
    def fail(what: str) -> DemoSessionError:
        return DemoSessionError(f"{path.name}: {what}")

    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise fail(str(exc)) from None
    known = {"title", "on", "known_at", "recording", "recording_without", "turn", "writes", "ends"}
    if unknown := set(raw) - known:
        raise fail(f"unknown fields {sorted(unknown)}")
    title, on, known_at, recording = (raw.get(k) for k in ("title", "on", "known_at", "recording"))
    if not isinstance(title, str) or not title.strip():
        raise fail("title must be a non-empty string")
    if not isinstance(on, date) or isinstance(on, datetime):
        raise fail("on must be a date")
    if not isinstance(known_at, datetime) or known_at.tzinfo is None:
        raise fail("known_at must be a time with its zone")
    if not isinstance(recording, str) or not RECORDING.match(recording):
        raise fail("recording must be a file name in data/recorded/, such as session-2.json")
    without = raw.get("recording_without")
    if without is not None and (
        not isinstance(without, str) or not RECORDING.match(without) or without == recording
    ):
        raise fail("recording_without must be another file name in data/recorded/")
    turns = raw.get("turn")
    if not isinstance(turns, list) or not turns:
        raise fail("a session has at least one [[turn]]")
    writes = raw.get("writes", [])
    if (
        not isinstance(writes, list)
        or not all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in writes)
        or len(set(writes)) != len(writes)
    ):
        raise fail("writes is a list of changes.csv seq numbers, each once")
    read = tuple(_turn(t, people, fail) for t in turns)
    if writes and not any(t.approve or t.accept for t in read):
        raise fail("a session that writes changes approves them in a turn (approve or accept)")
    last = known_at
    for turn in read:  # the story moves forward: each turn knows at least what came before
        if turn.known_at is not None and turn.known_at < last:
            raise fail(f"turn {turn.seed}: known_at is before what the session knew already")
        last = turn.known_at or last
        for name, step in (("approve", turn.approve), ("accept", turn.accept)):
            if step is None:
                continue
            if step.at < last:
                raise fail(f"turn {turn.seed}: {name}.at is before the turn")
            last = step.at
    ends = raw.get("ends")
    if ends is not None and (not isinstance(ends, datetime) or ends.tzinfo is None or ends < last):
        raise fail("ends must be a time with its zone, after the last turn")
    return DemoSession(
        path.stem,
        title.strip(),
        on,
        known_at,
        recorded / recording,
        read,
        tuple(writes),
        ends,
        recorded / without if without is not None else None,
    )


def _turn(raw: Any, people: frozenset[str], fail: Any) -> DemoTurn:
    if (
        not isinstance(raw, dict)
        or not {"speaker", "seed", "message"} <= set(raw)
        or not set(raw) <= {"speaker", "seed", "message", "known_at", "approve", "accept"}
    ):
        raise fail(
            "each [[turn]] has speaker, seed and message, and may have known_at and approve or "
            "accept"
        )
    speaker, seed, message = raw["speaker"], raw["seed"], raw["message"]
    if speaker not in people:
        raise fail(f"{speaker!r} isn't a person in people.csv")
    if not isinstance(seed, str) or not SEED.match(seed):
        raise fail(f"seed {seed!r} must be lowercase letters, digits, ':', '_' or '-'")
    if not isinstance(message, str) or not message.strip():
        raise fail("message must be a non-empty string")
    known_at = raw.get("known_at")
    if known_at is not None and (not isinstance(known_at, datetime) or known_at.tzinfo is None):
        raise fail(f"turn {seed}: known_at must be a time with its zone")
    approve = raw.get("approve")
    approval = None
    if approve is not None:
        if not isinstance(approve, dict) or set(approve) != {"by", "at"}:
            raise fail(f"turn {seed}: approve is {{ by = <person>, at = <time with its zone> }}")
        by, at = approve["by"], approve["at"]
        if by not in people:
            raise fail(f"turn {seed}: approve.by {by!r} isn't a person in people.csv")
        if not isinstance(at, datetime) or at.tzinfo is None:
            raise fail(f"turn {seed}: approve.at must be a time with its zone")
        approval = Approval(by, at)
    acceptance = None
    if (accept := raw.get("accept")) is not None:
        if approve is not None:
            raise fail(f"turn {seed}: it approves or accepts, not both")
        acceptance = _acceptance(accept, people, lambda what: fail(f"turn {seed}: {what}"))
    return DemoTurn(speaker, seed, message.strip(), known_at, approval, acceptance)


def _acceptance(raw: Any, people: frozenset[str], fail: Any) -> Acceptance:
    if not isinstance(raw, dict) or set(raw) != {"by", "at", "words", "amounts"}:
        raise fail("accept has by, at, words and amounts")
    by, at, words, amounts = raw["by"], raw["at"], raw["words"], raw["amounts"]
    if by not in people:
        raise fail(f"accept.by {by!r} isn't a person in people.csv")
    if not isinstance(at, datetime) or at.tzinfo is None:
        raise fail("accept.at must be a time with its zone")
    if not isinstance(words, str) or not words.strip():
        raise fail("accept.words must be a non-empty string")
    if not isinstance(amounts, dict) or not amounts:
        raise fail('accept.amounts names what goes where each month, such as { card = "4000.00" }')
    try:
        read = {entity: parse_money(str(value)) for entity, value in amounts.items()}
    except ValueError as exc:
        raise fail(f"accept.amounts: {exc}") from None
    return Acceptance(by, at, words.strip(), read)


def check_writes(sessions: tuple[DemoSession, ...], demo: DemoHousehold) -> None:
    """Each row a session writes is a change of the story, recorded at its approval, and written by
    one session only; a life event's facts go with it."""
    changes = {c.seq: c for c in demo.changes}
    adults = {p.key for p in demo.people if p.role == "adult"}
    seen: set[int] = set()
    for session in sessions:
        approvals = [a for t in session.turns for a in (t.approve, t.accept) if a is not None]
        if any(a.by not in adults for a in approvals):
            raise DemoSessionError(f"{session.name}: approve.by must be an adult")
        times = {a.at for a in approvals}
        _check_choices(session, demo)
        for seq in session.writes:
            change = changes.get(seq)
            if change is None:
                raise DemoSessionError(f"{session.name}: writes {seq}, which isn't in changes.csv")
            if seq in seen:
                raise DemoSessionError(f"{session.name}: another session writes change {seq}")
            seen.add(seq)
            if change.recorded_at not in times:
                raise DemoSessionError(
                    f"{session.name}: change {seq} is recorded at "
                    f"{change.recorded_at.isoformat()}, not at one of the session's approvals"
                )
            if change.kind not in ("life_event", "new_fact", "replace_fact"):
                raise DemoSessionError(
                    f"{session.name}: change {seq} is a {change.kind}, which a turn doesn't propose"
                )
        events = {changes[n].life_event for n in session.writes if changes[n].kind == "life_event"}
        for change in demo.changes:
            joins = change.kind != "life_event" and change.life_event in events
            if joins and change.seq not in session.writes:
                raise DemoSessionError(
                    f"{session.name}: change {change.seq} belongs to a life event it writes, so "
                    "it writes that change too"
                )


def _check_choices(session: DemoSession, demo: DemoHousehold) -> None:
    """What a session accepts is the decision the story has for it, and the amounts it changes are
    the rows it writes."""

    def fail(what: str) -> DemoSessionError:
        return DemoSessionError(f"{session.name}: {what}")

    accepted = [t.accept for t in session.turns if t.accept is not None]
    told = [d for d in demo.decisions if d.session == session.title]
    if not accepted:
        return
    if len(accepted) != 1 or len(told) != 1:
        raise fail("a session that accepts an option has one decision in decisions.toml")
    (choice,), (decision,) = accepted, told
    if (choice.by, choice.at, choice.words) != (
        decision.decided_by,
        decision.recorded_at,
        decision.reasoning,
    ):
        raise fail("what it accepts isn't its decision in decisions.toml (by, at or words)")
    entities = {e.key for e in demo.entities}
    if unknown := sorted(set(choice.amounts) - entities):
        raise fail(f"accept.amounts names unknown {', '.join(unknown)}")
    changes = {c.seq: c for c in demo.changes}
    for seq in session.writes:
        change = changes.get(seq)
        if change is None or change.attribute != "plan.allocation" or change.entity is None:
            continue
        if choice.amounts.get(change.entity, 0) != change.value:
            raise fail(f"change {seq} isn't the amount it accepts for {change.entity}")


@dataclass(frozen=True)
class DemoLearning:
    """Dreaming over a session of the story, its habit approved and what it offers shared."""

    session: str  # the session's title (a decision's session in decisions.toml)
    dreamt_at: datetime
    writes: int  # the changes.csv row the habit is: approved by its decided_by, at its time
    promote: Approval  # who confirms the sharing, and when
    recording: Path  # the dreaming run's model calls, in data/recorded/

    @property
    def at(self) -> datetime:
        """When the step is over: the sharing's approval."""
        return self.promote.at


def read_learning(
    path: Path = LEARNING, *, demo: DemoHousehold, recorded: Path = RECORDED_DIR
) -> DemoLearning | None:
    """The story's learning step, checked against the story; None when there is no file."""
    if not path.exists():
        return None

    def fail(what: str) -> DemoSessionError:
        return DemoSessionError(f"{path.name}: {what}")

    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise fail(str(exc)) from None
    if set(raw) != {"session", "dreamt_at", "writes", "promote", "recording"}:
        raise fail("it has exactly session, dreamt_at, writes, promote and recording")
    if not isinstance(raw["recording"], str) or not RECORDING.match(raw["recording"]):
        raise fail("recording must be a file name in data/recorded/, such as learning.json")
    promote = raw["promote"]
    if not isinstance(promote, dict) or set(promote) != {"by", "at"}:
        raise fail("promote has exactly by and at")
    times = (raw["dreamt_at"], promote["at"])
    if any(not isinstance(t, datetime) or t.tzinfo is None for t in times):
        raise fail("dreamt_at and promote.at are times with their zone")
    writes = raw["writes"]
    change = next((c for c in demo.changes if c.seq == writes), None)
    if change is None or change.kind != "preference_pattern":
        raise fail("writes names a preference_pattern row of changes.csv")
    adults = {p.key for p in demo.people if p.role == "adult"}
    if promote["by"] not in adults:
        raise fail("promote.by must be an adult")
    sessions = {d.session: d for d in demo.decisions}
    if raw["session"] not in sessions:
        raise fail("session names a session of decisions.toml")
    if not sessions[raw["session"]].recorded_at <= raw["dreamt_at"] <= change.recorded_at:
        raise fail("dreaming runs after its session ends and before the row's approval")
    if promote["at"] < change.recorded_at:
        raise fail("the sharing is confirmed after the habit is approved")
    return DemoLearning(
        raw["session"],
        raw["dreamt_at"],
        writes,
        Approval(promote["by"], promote["at"]),
        recorded / raw["recording"],
    )
