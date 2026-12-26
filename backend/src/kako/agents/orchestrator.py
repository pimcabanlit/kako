"""The orchestrator: one turn's answer (docs/architecture.md, steps 4 and 5).

The orchestrator runs on the strong deployment. It reads the session's conversation so far (chat
messages, compacted by code: `agents.conversation`), then the turn's own message: the brief, fresh
this turn, and what the household wrote. It asks the specialists it needs (each one a tool,
`ask_debt` and so on; asks in one reply run at the same time), may run its own what-ifs, may read
earlier turns in full (`read_turns`), and finishes with `submit_answer`: the reply, up to 4 options,
and two notes for the next turn (what the conversation is about, and the question the reply asks,
if any). Code checks each option before it reaches the household: it is one what-if of this turn
that fits the surplus, cited with at least one of that what-if's figures and one other source
(V-11), drawing only on specialists that were asked. The options' allocations are the what-if's,
which the engine ran: no number in an option comes from the model.

Once two or more specialists propose a move, code reconciles their proposals together and tells
the orchestrator what the rules found (`agents.reconciling`); while a conflict is open its
`run_what_if` calls are splits the rules check, and its answer carries the resolution.

Bounds kept in code: at most 4 specialist asks a turn, at most 8 counted tool calls for the
orchestrator, at most 3 splits, and the specialists' own bounds (`agents.specialists`).

Every text the household reads (the reply, each option's label and summary, the resolution's
reason) goes through the number check (`agents.numbers`, V-10) before the answer is taken: a miss
is sent back once with the numbers named, and a second miss is kept with them flagged.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

from kako.agents.answers import (
    ANSWER_KINDS,
    SPECIALISTS,
    STORED_KINDS,
    Allocation,
    AnswerKind,
    Citation,
    Option,
    Specialist,
    SpecialistProposal,
    TurnAnswer,
)
from kako.agents.bills import bill_tool, bills_apply
from kako.agents.brief import data
from kako.agents.calculator import calculate_tool
from kako.agents.chat import ToolSpec
from kako.agents.checks import Subject, record
from kako.agents.conversation import ASKS_CHARS, TOPIC_CHARS, new_message
from kako.agents.every_plan import every_plan_tool, plans_apply
from kako.agents.house_rules import (
    SENT_BACK,
    SETS_ASIDE,
    read_asides,
    rules_apply,
    unkept,
    with_rules,
)
from kako.agents.lookups import document_tool, figures_on_tool, history_tool
from kako.agents.model_manager import ModelManager
from kako.agents.numbers import check_texts, mismatch, names_of
from kako.agents.present import day, money
from kako.agents.prompt_registry import PromptName
from kako.agents.proposing import proposal_tool
from kako.agents.reconciling import RESOLUTION_SCHEMA, Reconciler
from kako.agents.specialists import MAX_QUESTION, role_prompt, run_specialist
from kako.agents.tool_loop import Tool, ToolInputError, ToolResult, run_agent
from kako.agents.tools import (
    MESSAGE_CHARS,
    ORCHESTRATOR,
    TurnState,
    WhatIf,
    decisions_tool,
    kept_line,
    object_schema,
    read_tools,
    turns_tool,
    what_if_tool,
)
from kako.agents.turn import TurnContext, short
from kako.facts.reading import scan

PATH: Final = ORCHESTRATOR
MAX_SPECIALIST_CALLS: Final = 4
MAX_TOOL_CALLS: Final = 10
MAX_OPTIONS: Final = 4
MAX_REPLY: Final = 4_000
MAX_OPTION_SUMMARY: Final = 1_000
MAX_LABEL: Final = 80
MAX_WHY: Final = 2_000


class OrchestratorError(Exception):
    """The orchestrator ended the turn with no answer at all."""


@dataclass
class AskedSpecialists:
    """The specialists asked this turn, in the order asked."""

    times: dict[str, int] = field(default_factory=dict)
    proposals: list[SpecialistProposal | None] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.proposals)


def _text(arguments: dict[str, Any], name: str, limit: int) -> str:
    value = arguments.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ToolInputError(f"{name} must be a non-empty string")
    if len(value) > limit:
        raise ToolInputError(f"{name} must be at most {limit} characters")
    return value.strip()


def replan_note(state: TurnState) -> str:
    """In a replan, what code tells the agent before it starts (the brief has the changes)."""
    replan = state.inputs.replan
    if replan is None:
        return ""
    areas = ", ".join(replan.areas) or "none"
    return (
        f"\n\nThis turn is a replan as of {day(state.snapshot.on)}: the household approved a "
        "change in this session, and the brief's replan section says what it changed. "
        f"Specialists whose figures moved: {areas}. Answer in three parts: the new plan (the "
        "reply and its options), what changed (code shows it from the replan section), and why "
        "(`why`)."
    )


def render_proposal(proposal: SpecialistProposal, kept: Sequence[Allocation] = ()) -> str:
    """A specialist's proposal as the orchestrator reads it, with the allocations it leaves."""
    lines = [
        f"The {proposal.specialist} specialist proposes"
        + (f" (what-if {proposal.what_if}):" if proposal.what_if else " no change:"),
        data(proposal.summary, limit=2_000, source=f"{proposal.specialist} specialist"),
    ]
    if proposal.allocations:
        lines.append(
            "Allocations: "
            + "; ".join(
                f"{a.entity_ref} {money(a.centavos)} a month ({a.spec})"
                for a in proposal.allocations
            )
        )
        if kept:
            lines.append(kept_line(kept))
    lines.append("Cited:")
    for c in proposal.citations:
        lines.append(f"- {c.ref} = {c.shown}" if c.kind in ("figure", "fact") else f"- {c.ref}")
    return "\n".join(lines)


def _ask_tool(
    manager: ModelManager,
    turn: TurnContext,
    state: TurnState,
    specialist: Specialist,
    asked: AskedSpecialists,
) -> Tool:
    async def ask(arguments: dict[str, Any]) -> ToolResult:
        question = _text(arguments, "question", MAX_QUESTION)
        # Checked and counted before the first await, so asks in one reply can't pass the limit.
        if asked.total >= MAX_SPECIALIST_CALLS:
            raise ToolInputError(
                f"the limit of {MAX_SPECIALIST_CALLS} specialist asks this turn is reached"
            )
        n = asked.times.get(specialist, 0) + 1
        asked.times[specialist] = n
        slot = asked.total
        asked.proposals.append(None)
        proposal = await run_specialist(
            manager, turn, state, specialist=specialist, n=n, question=question
        )
        if proposal is None:
            return ToolResult(
                f"The {specialist} specialist handed in no proposal.",
                f"{specialist}: no proposal",
                outcome="error",
            )
        asked.proposals[slot] = proposal
        return ToolResult(
            render_proposal(proposal, state.kept(proposal.allocations)),
            short(f"{specialist}: {proposal.summary}"),
        )

    return Tool(
        ToolSpec(
            f"ask_{specialist}",
            f"Ask the {specialist} specialist. It reads the brief (with the session's state) but "
            "not the conversation, tries what-ifs and hands back a cited proposal. question: "
            "self-contained: who is asking, what they asked (with what came before, if it "
            "matters) and what to look at.",
            object_schema({"question": {"type": "string"}}),
        ),
        ask,
    )


def _check_label(state: TurnState, label: str, what_if: WhatIf) -> None:
    """An amount in an option's label is one the option really puts somewhere: what a thing gets
    a month, or how much more or less than now. "All ₱25,050.00 on the card" is refused when the
    card gets ₱20,000.00 and the fund keeps its ₱5,050.00."""
    now = state.current_allocations()
    kept = state.kept(what_if.allocations)
    amounts = {a.centavos for a in (*what_if.allocations, *kept)}
    amounts |= {abs(a.centavos - now.get(a.entity_id, 0)) for a in what_if.allocations}
    wrong = [
        t.text
        for t in scan(label, names_of(state))
        if t.kind == "money" and t.value is not None and int(t.value * 100) not in amounts
    ]
    if wrong:
        puts = "; ".join(f"{a.entity_ref} {money(a.centavos)}" for a in what_if.allocations)
        raise ToolInputError(
            f"option {label!r}: {what_if.ref} doesn't put {wrong[0]} anywhere. It puts {puts} a "
            "month."
            + (f" {kept_line(kept)}" if kept else "")
            + " Name what it does, or use a what-if that does what the label says."
        )


def _option(state: TurnState, raw: Any, asked: AskedSpecialists) -> Option:
    if not isinstance(raw, dict):
        raise ToolInputError("each option is an object")
    label = _text(raw, "label", MAX_LABEL)
    summary = _text(raw, "summary", MAX_OPTION_SUMMARY)
    ref = _text(raw, "what_if", 40)
    what_if = state.what_ifs.get(ref)
    if what_if is None:
        raise ToolInputError(f"option {label!r}: {ref!r} isn't a what-if of this turn")
    if what_if.hypothetical:
        raise ToolInputError(
            f"option {label!r}: {ref} changes facts or adds items, so it is a what-if to show in "
            "the reply, not a plan the household can accept: an option only moves the surplus"
        )
    if what_if.over_allocated:
        raise ToolInputError(f"option {label!r}: {ref} allocates more than the surplus")
    _check_label(state, label, what_if)
    citations = state.citations(raw.get("sources"), PATH)
    for c in citations:
        if c.kind not in STORED_KINDS or (
            c.what_if is not None and c.what_if not in state.what_ifs
        ):
            raise ToolInputError(
                f"option {label!r}: {c.ref} can't be an option's source; cite it in the answer's "
                "sources instead"
            )
    if not any(c.kind == "figure" and c.what_if == ref for c in citations):
        raise ToolInputError(f"option {label!r}: cite at least one figure of {ref}")
    names = raw.get("specialists")
    if not isinstance(names, list) or not all(isinstance(s, str) for s in names):
        raise ToolInputError(f"option {label!r}: specialists must be a list of names")
    specialists: list[Specialist] = []
    for name in dict.fromkeys(names):
        match = next((s for s in SPECIALISTS if s == name), None)
        if match is None or match not in asked.times:
            raise ToolInputError(f"option {label!r}: {name!r} isn't a specialist you asked")
        specialists.append(match)
    return Option(label, summary, ref, what_if.allocations, citations, tuple(specialists))


def _note(arguments: dict[str, Any], name: str, limit: int) -> str:
    """One of the orchestrator's notes for the next turn: a string, maybe empty."""
    value = arguments.get(name, "")
    if not isinstance(value, str) or len(value) > limit:
        raise ToolInputError(f"{name} must be a string of at most {limit} characters")
    return " ".join(value.split())


def turn_message(state: TurnState, *notes: str) -> str:
    """The turn's own message to the orchestrator (or the single agent): the brief, fresh this
    turn, then the household's message with who wrote it, then code's notes. The conversation so
    far comes before it, as chat messages (`state.history`)."""
    writer = state.inputs.writer
    number = len(state.inputs.earlier) + 1
    return (
        state.brief.text
        + "\n"
        + new_message(writer[0] if writer else None, state.message, number, MESSAGE_CHARS)
        + "".join(notes)
    )


# The kinds of answer whose reply rests on the household's own figures, facts or records: each
# names at least one source. The others may (general information cites a document if it uses one).
SOURCED: Final[frozenset[AnswerKind]] = frozenset(
    {"explain", "look_up", "compute", "simulate", "advise", "plan"}
)


def _kind(arguments: dict[str, Any]) -> AnswerKind | None:
    raw = arguments.get("kind")
    if raw is None:  # an answer recorded before answers had a kind
        return None
    kind = next((k for k in ANSWER_KINDS if k == raw), None)
    if kind is None:
        raise ToolInputError(f"kind is one of: {', '.join(ANSWER_KINDS)}")
    return kind


def answer_tool(state: TurnState, asked: AskedSpecialists, reconciler: Reconciler) -> Tool:
    rules = rules_apply(state)

    async def submit_answer(arguments: dict[str, Any]) -> ToolResult:
        reply = _text(arguments, "reply", MAX_REPLY)
        kind = _kind(arguments)
        sources: tuple[Citation, ...] = state.sources(arguments.get("sources"))
        if kind in SOURCED and not sources and "sources" in arguments:
            raise ToolInputError(
                f"a {kind} answer names what it rests on in sources: the figures, facts, "
                "what-ifs, calculations, documents or history lines it uses"
            )
        raw = arguments.get("options")
        if not isinstance(raw, list) or len(raw) > MAX_OPTIONS:
            raise ToolInputError(f"options must be a list of at most {MAX_OPTIONS}")
        options = tuple(_option(state, item, asked) for item in raw)
        if kind == "plan" and not options:
            raise ToolInputError("a plan answer has options; with none, pick another kind")
        labels = [o.label for o in options]
        if len(set(labels)) != len(labels):
            raise ToolInputError("two options share a label")
        if len({o.what_if for o in options}) != len(options):
            raise ToolInputError("two options share a what-if: each option is a different move")
        recommended = arguments.get("recommended")
        if not isinstance(recommended, str):
            raise ToolInputError('recommended must be an option\'s label, or ""')
        if recommended.strip() and recommended.strip() not in labels:
            raise ToolInputError(f"recommended {recommended!r} isn't one of the options' labels")
        resolution = reconciler.resolution(
            arguments.get("resolution"), options, recommended.strip() or None
        )
        if rules:
            asides = read_asides(state, arguments.get("sets_aside"))
            options = tuple(with_rules(state, o, asides) for o in options)
        why = arguments.get("why", "")
        if not isinstance(why, str) or len(why) > MAX_WHY:
            raise ToolInputError(f"why must be a string of at most {MAX_WHY} characters")
        why = why.strip()
        if state.inputs.replan is not None and not why:
            raise ToolInputError(
                "this turn is a replan: say why the new plan is what it is in why, naming the "
                "changes, preferences and decisions it rests on"
            )
        topic = _note(arguments, "topic", TOPIC_CHARS)
        asks = _note(arguments, "asks", ASKS_CHARS)
        texts: list[tuple[Subject, str, str]] = [("reply", "the reply", reply)]
        if why:
            texts.append(("reply", "the why", why))
        if topic:
            texts.append(("reply", "the topic", topic))
        if asks:
            texts.append(("reply", "the question asked", asks))
        for o in options:
            texts.append(("recommendation", f"option {o.label!r}'s label", o.label))
            texts.append(("recommendation", f"option {o.label!r}'s summary", o.summary))
        if resolution is not None:
            texts.append(("reconciliation", "the resolution's reason", resolution.reason))
        checks = check_texts(state, texts, cited=sources)
        answer = TurnAnswer(
            reply,
            options,
            recommended.strip() or None,
            tuple(p for p in asked.proposals if p is not None),
            resolution,
            checks,
            why or None,
            topic or None,
            asks or None,
            kind,
            sources,
        )
        failed = [c for c in checks if not c.ok]
        back: list[str] = []
        if failed and PATH not in state.regenerated:
            # V-10: sent back once with the numbers named; a second miss is shown flagged.
            state.regenerated.add(PATH)
            for check in failed:
                await state.checks.write(record(check, "regenerated"))
            back.append(mismatch(failed))
        if rules and SENT_BACK not in state.regenerated and (why_not := unkept(state, options)):
            state.regenerated.add(SENT_BACK)  # a second one is shown marked
            back.append(why_not)
        if back:
            state.held[PATH] = answer
            raise ToolInputError(". Also, ".join(back))
        state.held.pop(PATH, None)
        summary = (
            (f"{kind}: " if kind else "")
            + f"{len(options)} options"
            + (f", recommends {answer.recommended}" if answer.recommended else "")
        )
        return ToolResult("Answer received.", short(summary), value=answer)

    option = object_schema(
        {
            "label": {"type": "string", "description": 'Starts with a letter: "A: …"'},
            "what_if": {"type": "string", "description": "The what-if ref this option is"},
            "summary": {"type": "string"},
            "sources": {"type": "array", "items": {"type": "string"}},
            "specialists": {
                "type": "array",
                "items": {"type": "string", "enum": list(SPECIALISTS)},
            },
        }
    )
    return Tool(
        ToolSpec(
            "submit_answer",
            "Hand in the turn's answer. Call it once, last. kind: the kind of answer. reply: what "
            "the household reads. sources: what the reply rests on (figure:, fact:, calc:, "
            "history:, doc:, decision:, memory: refs or said); code shows them under the answer. "
            'options: 0 to 4, each one what-if, cited. recommended: an option\'s label, or "" '
            "when the choice is the household's. resolution: null unless code reported a "
            'conflict; then the split that resolves it and the what-if you rejected, or both "" '
            "to leave the choice to the household, with your reason.",
            object_schema(
                {
                    "kind": {"type": "string", "enum": list(ANSWER_KINDS)},
                    "reply": {"type": "string"},
                    "sources": {"type": "array", "items": {"type": "string"}},
                    "options": {"type": "array", "items": option},
                    "recommended": {"type": "string"},
                    "resolution": RESOLUTION_SCHEMA,
                    "why": {
                        "type": "string",
                        "description": 'In a replan, why the new plan is what it is; else ""',
                    },
                    "topic": {
                        "type": "string",
                        "description": "What the conversation is about now, in a few words "
                        '(for the next turn); "" for a greeting',
                    },
                    "asks": {
                        "type": "string",
                        "description": "The question your reply asks the household and waits "
                        'on, word for word; "" if none',
                    },
                    **({"sets_aside": SETS_ASIDE} if rules else {}),
                }
            ),
        ),
        submit_answer,
        final=True,
        counted=False,
    )


async def answer_turn(manager: ModelManager, turn: TurnContext, state: TurnState) -> TurnAnswer:
    """The orchestrator's checked answer to the household's message."""
    asked = AskedSpecialists()
    reconciler = Reconciler(state, lambda: [p for p in asked.proposals if p is not None])
    bills, plans = bills_apply(state), plans_apply(state)
    also: tuple[tuple[PromptName, bool], ...] = (
        ("bills", bills),
        ("every_plan", plans),
        ("house_rules", rules_apply(state)),
    )
    tools = [
        *read_tools(state),
        decisions_tool(state),
        turns_tool(state),
        history_tool(state),
        figures_on_tool(state),
        document_tool(state),
        calculate_tool(state, PATH),
        reconciler.split_tool(what_if_tool(state, PATH, changes=True)),
        *([bill_tool(state)] if bills else []),
        *([every_plan_tool(state)] if plans else []),
        *(_ask_tool(manager, turn, state, s, asked) for s in SPECIALISTS),
        proposal_tool(state),
        answer_tool(state, asked, reconciler),
    ]
    user = turn_message(
        state, "\n\nYour own what-ifs are named orch-W1, orch-W2 and so on.", replan_note(state)
    )
    run = await run_agent(
        manager,
        turn,
        agent="orchestrator",
        path=PATH,
        tier="strong",
        system=role_prompt("orchestrator", *(name for name, applies in also if applies)),
        user=user,
        tools=tools,
        history=state.history.messages if state.history is not None else (),
        max_output_tokens=manager.settings.orchestrator_max_output_tokens,
        max_tool_calls=MAX_TOOL_CALLS,
        between_rounds=reconciler.after_round,
    )
    if isinstance(run.answer, TurnAnswer):
        return run.answer
    held = state.held.pop(PATH, None)  # sent back for its numbers, and out of calls since
    if isinstance(held, TurnAnswer):
        # With every proposal handed in, including any asked for after it was sent back.
        return replace(held, proposals=tuple(p for p in asked.proposals if p is not None))
    if not run.text.strip():
        raise OrchestratorError("the orchestrator ended the turn with no answer")
    # A plain reply with no options: shown as it is, its numbers checked (and flagged if need be).
    reply = run.text.strip()[:MAX_REPLY]
    proposals = tuple(p for p in asked.proposals if p is not None)
    checks = check_texts(state, [("reply", "the reply", reply)])
    return TurnAnswer(reply, (), None, proposals, reconciler.unresolved(), checks)
