"""The demo household's scripted sessions: the files in the repo, and each mistake one can hold."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from kako.agents.recorded import read_recording
from kako.demo.files import read_demo
from kako.demo.sessions import (
    RECORDED_DIR,
    Approval,
    DemoSession,
    DemoSessionError,
    check_writes,
    read_learning,
    read_sessions,
)
from kako.evals.preference import PREFERENCE

PEOPLE = frozenset(p.key for p in read_demo().people)
MANILA = timezone(timedelta(hours=8))


def test_the_repos_sessions_each_have_their_recording() -> None:
    sessions = read_sessions(people=PEOPLE)
    check_writes(sessions, read_demo())
    assert [s.name for s in sessions] == ["session-1", "session-2", "session-3", "session-4"]
    one, two, three, four = sessions
    assert (one.title, one.on, one.writes) == ("Session 1", date(2026, 8, 15), (19,))
    assert (two.title, two.on, two.writes) == ("Session 2", date(2026, 9, 15), (1, 2))
    assert (three.title, three.on, three.writes) == ("Session 3", date(2026, 10, 18), ())
    # Session 4 also has a recording made on a household that never learned the habit.
    assert [s.unlearned() for s in (one, two, three)] == [None, None, None]
    without = four.unlearned()
    assert without is not None
    assert without.recording == RECORDED_DIR / "session-4-without-habit.json"
    assert replace(without, recording=four.recording) == four
    assert two.known_at.isoformat() == "2026-09-15T09:00:00+08:00"
    assert [(t.speaker, t.seed) for s in sessions for t in s.turns] == [
        ("jun", "s1:t1"),
        ("mara", "s2:t1"),
        ("jun", "s3:t1"),
        ("mara", "s4:t1"),
        ("jun", "s4:t2"),
    ]
    # Each of the first three ends with a choice, in the words of its decision (`check_writes`).
    # Sessions 1 and 2 are dreamed over that morning; Session 3 on Oct 20, by learning.toml.
    chosen = [s.turns[0].accept for s in (one, two, three)]
    assert [(c.by, c.amounts) for c in chosen if c is not None] == [
        ("jun", {"fund": 505_000}),
        ("mara", {"card": 400_000, "fund": 505_000}),
        ("jun", {"card": 400_000, "fund": 505_000}),
    ]
    assert [s.ends is not None for s in sessions] == [True, True, False, False]
    assert (four.title, four.on, four.writes) == ("Session 4", date(2026, 11, 20), (10, 11))
    told, asked = four.turns
    assert told.approve == Approval("mara", datetime(2026, 11, 20, 20, tzinfo=MANILA))
    assert four.known_at_of(told) == datetime(2026, 11, 20, 19, tzinfo=MANILA)
    assert four.known_at_of(asked) == datetime(2026, 11, 20, 20, 5, tzinfo=MANILA)
    for session in sessions:
        assert session.recording.parent == RECORDED_DIR
        recorded = read_recording(session.recording)
        for turn in session.turns:
            assert any(key.startswith(f"{turn.seed}/") for key in recorded), turn.seed
            if session.ends is not None:
                assert any(key.startswith(f"dream:{turn.seed}/") for key in recorded), turn.seed


GOOD = (
    'title = "S"\non = 2026-09-15\nknown_at = 2026-09-15T09:00:00+08:00\n'
    'recording = "s.json"\n'
    '[[turn]]\nspeaker = "mara"\nseed = "s9:t1"\nmessage = "Hi"\n'
)


ACCEPT = (
    'accept = { by = "mara", at = 2026-09-15T10:00:00+08:00, words = "Cash first.", '
    'amounts = { card = "4000.00" } }\n'
)


def test_session_4s_answer_cites_the_habit_dreaming_found() -> None:
    """Phase 4, task 4's done-when, as recorded (docs/tuning-log.md entry 22): dreaming found the
    habit in Sessions 1 to 3 and it was shared, and session 4's replan cites it, though the
    household's message never mentions it. Without it there is nothing to cite."""
    four = next(s for s in read_sessions(people=PEOPLE) if s.name == "session-4")
    assert "usually" not in four.turns[1].message.lower()
    without = four.unlearned()
    assert without is not None
    assert PREFERENCE in _answer_sources(four.recording)
    assert PREFERENCE not in _answer_sources(without.recording)


def _answer_sources(recording: Path) -> list[str]:
    """What the replan's kept answer cites, in one recording of session 4."""
    recorded = read_recording(recording)
    cited = [
        json.loads(call.arguments)["sources"]
        for key, c in recorded.items()
        if key.startswith("s4:t2/orchestrator/")
        for call in c.reply.tool_calls
        if call.name == "submit_answer"
    ]
    return list(cited[-1])


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("tone = 1\n" + GOOD, "unknown fields"),
        (GOOD + "tone = 1\n", "may have known_at and approve or accept"),  # a field of the turn
        (GOOD.replace('title = "S"', 'title = " "'), "title must be a non-empty string"),
        (GOOD.replace("on = 2026-09-15\n", "on = 2026-09-15T00:00:00\n"), "on must be a date"),
        (GOOD.replace("+08:00", ""), "known_at must be a time with its zone"),
        (GOOD.replace('"s.json"', '"../secrets.json"'), "recording must be a file name"),
        (GOOD.replace('"s.json"', '"s.txt"'), "recording must be a file name"),
        ('recording_without = "s.json"\n' + GOOD, "recording_without must be another file name"),
        (GOOD.partition("[[turn]]")[0], "at least one"),
        (GOOD.replace('"mara"', '"lola"'), "'lola' isn't a person"),
        (GOOD.replace('"s9:t1"', '"S9 T1"'), "seed 'S9 T1'"),
        (GOOD.replace('"Hi"', '"  "'), "message must be a non-empty string"),
        (GOOD + '[[turn]]\nspeaker = "jun"\nseed = "s9:t2"\n', "has speaker, seed and message"),
        ("writes = [10, 10]\n" + GOOD, "writes is a list of changes.csv seq numbers, each once"),
        ("writes = [0]\n" + GOOD, "writes is a list"),
        ("writes = [10]\n" + GOOD, "approves them in a turn"),
        (GOOD + "known_at = 2026-09-15T08:00:00+08:00\n", "before what the session knew"),
        (GOOD + "known_at = 2026-09-15T10:00:00\n", "known_at must be a time with its zone"),
        (GOOD + 'approve = { by = "mara" }\n', "approve is { by"),
        (GOOD + 'approve = { by = "lola", at = 2026-09-15T10:00:00+08:00 }\n', "approve.by 'lola'"),
        (GOOD + 'approve = { by = "mara", at = 2026-09-15T10:00:00 }\n', "approve.at must be"),
        (GOOD + 'approve = { by = "mara", at = 2026-09-15T08:00:00+08:00 }\n', "before the turn"),
        (
            GOOD
            + 'approve = { by = "mara", at = 2026-09-15T10:00:00+08:00 }\n'
            + '[[turn]]\nspeaker = "jun"\nseed = "s9:t2"\nmessage = "So?"\n'
            + "known_at = 2026-09-15T09:30:00+08:00\n",
            "s9:t2: known_at is before",
        ),
        (GOOD + ACCEPT.replace(', words = "Cash first."', ""), "accept has by, at, words and"),
        (GOOD + ACCEPT.replace('"mara"', '"lola"'), "accept.by 'lola'"),
        (GOOD + ACCEPT.replace("+08:00", ""), "accept.at must be a time with its zone"),
        (GOOD + ACCEPT.replace("Cash first.", " "), "accept.words must be a non-empty string"),
        (GOOD + ACCEPT.replace('{ card = "4000.00" }', "{ }"), "accept.amounts names what goes"),
        (GOOD + ACCEPT.replace("4000.00", "4,000"), "accept.amounts: "),
        (GOOD + ACCEPT.replace("T10", "T08"), "accept.at is before the turn"),
        (
            GOOD + ACCEPT + 'approve = { by = "mara", at = 2026-09-15T10:00:00+08:00 }\n',
            "it approves or accepts, not both",
        ),
        ("ends = 2026-09-15T10:30:00\n" + GOOD, "ends must be a time with its zone"),
        ("ends = 2026-09-15T09:30:00+08:00\n" + GOOD + ACCEPT, "after the last turn"),
        ("title = [", "s.toml"),
    ],
)
def test_a_broken_session_names_the_file_and_the_field(
    tmp_path: Path, text: str, error: str
) -> None:
    (tmp_path / "s.toml").write_text(text, encoding="utf-8")
    with pytest.raises(DemoSessionError, match=error):
        read_sessions(tmp_path, people=PEOPLE)


def test_two_turns_cant_share_a_seed(tmp_path: Path) -> None:
    (tmp_path / "a.toml").write_text(GOOD, encoding="utf-8")
    (tmp_path / "b.toml").write_text(GOOD, encoding="utf-8")
    with pytest.raises(DemoSessionError, match="two turns share a seed"):
        read_sessions(tmp_path, people=PEOPLE)
    (tmp_path / "b.toml").write_text(GOOD.replace("s9:t1", "s9:t2"), encoding="utf-8")
    sessions = read_sessions(tmp_path, people=PEOPLE, recorded=tmp_path / "rec")
    assert [s.name for s in sessions] == ["a", "b"]
    assert sessions[0].recording == tmp_path / "rec" / "s.json"


def test_what_a_session_writes_is_checked_against_the_story() -> None:
    demo = read_demo()
    four = next(s for s in read_sessions(people=PEOPLE) if s.name == "session-4")
    lia = replace(four.turns[0], approve=Approval("lia", four.turns[0].approve.at))  # type: ignore[union-attr]
    later = replace(
        four.turns[0], approve=Approval("mara", datetime(2026, 11, 20, 21, tzinfo=MANILA))
    )
    cases = [
        (replace(four, writes=(10, 11, 99)), "writes 99, which isn't in changes.csv"),
        (replace(four, writes=(10,)), "change 11 belongs to a life event it writes"),
        (replace(four, writes=(3,)), "change 3 is recorded at"),
        (replace(four, turns=(lia, four.turns[1])), "approve.by must be an adult"),
        (replace(four, turns=(later, four.turns[1])), "not at one of the session's approvals"),
    ]
    for session, error in cases:
        with pytest.raises(DemoSessionError, match=error):
            check_writes((session,), demo)
    with pytest.raises(DemoSessionError, match="another session writes change 10"):
        check_writes((four, replace(four, name="again")), demo)


def test_what_a_session_accepts_is_its_decision_in_the_story() -> None:
    demo = read_demo()
    two = next(s for s in read_sessions(people=PEOPLE) if s.name == "session-2")
    (turn,) = two.turns
    assert turn.accept is not None

    def accepting(**changed: object) -> DemoSession:
        accept = replace(turn.accept, **changed)  # type: ignore[type-var]
        return replace(two, turns=(replace(turn, accept=accept),))

    cases = [
        (accepting(words="Because."), "isn't its decision in decisions.toml"),
        (accepting(by="jun"), "isn't its decision in decisions.toml"),
        (accepting(amounts={"card": 400_000, "roof": 1}), "accept.amounts names unknown roof"),
        (accepting(amounts={"card": 905_000}), "isn't the amount it accepts for card"),
        (replace(two, title="Session 9"), "has one decision in decisions.toml"),
    ]
    for session, error in cases:
        with pytest.raises(DemoSessionError, match=error):
            check_writes((session,), demo)


LEARNING = """session = "Session 3"
dreamt_at = 2026-10-20T20:30:00+08:00
writes = 6
promote = { by = "jun", at = 2026-10-20T21:30:00+08:00 }
recording = "learning.json"
"""


def test_the_storys_learning_step() -> None:
    """Dreaming over Session 3 finds the habit (changes.csv row 6), Mara approves it at the
    row's time, and Jun confirms its sharing an hour and a half later."""
    learning = read_learning(demo=read_demo())
    assert learning is not None
    assert (learning.session, learning.writes) == ("Session 3", 6)
    assert learning.dreamt_at == datetime(2026, 10, 20, 20, 30, tzinfo=MANILA)
    assert learning.promote == Approval("jun", datetime(2026, 10, 20, 21, 30, tzinfo=MANILA))
    assert learning.at == learning.promote.at
    assert learning.recording == RECORDED_DIR / "learning.json"


def test_no_learning_file_means_no_step(tmp_path: Path) -> None:
    assert read_learning(tmp_path / "learning.toml", demo=read_demo()) is None


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [
        ("writes = 6", "writes = 3", "writes names a preference_pattern row"),
        ("writes = 6", "writes = 6\nextra = 1", "it has exactly session"),
        ('by = "jun"', 'by = "lia"', "promote.by must be an adult"),
        ('"Session 3"', '"Session 9"', "session names a session of decisions.toml"),
        ("2026-10-20T20:30:00+08:00", "2026-10-20T20:30:00", "times with their zone"),
        ("2026-10-20T20:30:00+08:00", "2026-10-21T20:30:00+08:00", "dreaming runs after"),
        ("2026-10-20T21:30:00+08:00", "2026-10-20T20:45:00+08:00", "sharing is confirmed after"),
        ("writes = 6", "writes = [", "learning.toml"),
        ('"learning.json"', '"../learning.json"', "recording must be a file name"),
    ],
)
def test_a_broken_learning_step_says_what(tmp_path: Path, old: str, new: str, error: str) -> None:
    path = tmp_path / "learning.toml"
    path.write_text(LEARNING.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(DemoSessionError, match=error):
        read_learning(path, demo=read_demo())
