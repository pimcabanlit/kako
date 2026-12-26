"""The household's house rules in a turn (docs/architecture.md, "House rules in a session").

A rule an adult approved holds for every plan (docs/data-model.md, "House rules"), so code checks
each split an agent tries and each option it offers against them:

- a what-if that breaks one says so, with the rule in words, and code adds the nearest split that
  keeps them all as a what-if of its own (`rule-W1`), which the orchestrator can offer;
- an answer whose option breaks a rule goes back to the model once, with the rule named;
- what the household says now comes first: an option may set a rule aside when the answer quotes the
  words of this message that ask for it (`sets_aside`), and the household is shown both;
- an option that still breaks a rule nobody set aside is shown, marked so.

A household with no rule is asked, told and checked exactly as before, so its recordings replay.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Final

from kako.agents.answers import Allocation, BrokenRule, Option
from kako.agents.present import money
from kako.agents.proposing import _words
from kako.agents.tools import ORCHESTRATOR, TurnState, WhatIf, object_schema
from kako.engine import Override, Run
from kako.facts.model import FactRow
from kako.planning.house_rules import BrokenBy, broken_by, rule_of, rule_words, rules_held
from kako.planning.reconcile import fits

KEEPS: Final = "rule"  # the prefix of the splits code moved to keep the rules: rule-W1
SENT_BACK: Final = f"{ORCHESTRATOR}/rules"  # in `TurnState.regenerated`
MIN_WORDS: Final = 3  # a rule is set aside by something they asked for, not by "the card"
EDGES: Final = ".,;:!?()\"'\u2018\u2019\u201c\u201d\u2026"  # what may stand beside a word
SETS_ASIDE: Final = {
    "type": "array",
    "description": "House rules an option breaks because this message asks for it; else []",
    "items": object_schema(
        {
            "rule": {"type": "string", "description": "The rule's fact ref, from the brief"},
            "said": {
                "type": "string",
                "description": "Their exact words in this message that ask for it",
            },
        }
    ),
}


def rules_apply(state: TurnState) -> bool:
    return bool(rules_held(state.snapshot))


def breaks(state: TurnState, what_if: WhatIf) -> BrokenBy | None:
    """The rules a split breaks. A what-if that changes facts is a question, not a plan, and one
    that asks for more than a month has is refused for that."""
    if what_if.hypothetical or what_if.over_allocated:
        return None
    on, seed = state.snapshot.on, state.snapshot.household_id
    overrides = [
        Override(uuid.uuid5(seed, str(a.entity_id)), a.entity_id, "plan.allocation", a.centavos, on)
        for a in what_if.allocations
    ]
    return broken_by(state.snapshot, state.entities, overrides)


def _that_keeps(
    state: TurnState, what_if: WhatIf, found: BrokenBy
) -> tuple[dict[uuid.UUID, int], Run] | None:
    """The split nearest to this one that keeps every rule, and its run; None when it asks for
    more than the month has, as no split may (a debt's last month can leave less than it seems)."""
    now = state.current_allocations()
    named = {a.entity_id for a in what_if.allocations}
    amounts = {
        e: centavos
        for e, centavos in found.nearest.items()
        if e in named or centavos != now.get(e, 0)
    }
    run = state.run_allocations(amounts)
    return (amounts, run) if fits(run) else None


def _allocations(state: TurnState, amounts: Mapping[uuid.UUID, int]) -> tuple[Allocation, ...]:
    return tuple(
        sorted(
            (Allocation(e, state.refs.entity(e) or "", c, KEEPS) for e, c in amounts.items()),
            key=lambda a: a.entity_ref,
        )
    )


def nearest(state: TurnState, what_if: WhatIf, found: BrokenBy) -> WhatIf | None:
    """That split as a what-if of the turn, once: the same amounts are the same what-if."""
    kept = _that_keeps(state, what_if, found)
    if kept is None:
        return None
    amounts, run = kept
    for other in state.what_ifs.values():
        if (
            not other.hypothetical
            and {a.entity_id: a.centavos for a in other.allocations} == amounts
        ):
            return other
    return state.add_what_if(state.next_ref(KEEPS), _allocations(state, amounts), run)


def _split(allocations: Sequence[Allocation]) -> str:
    return "; ".join(f"{a.entity_ref} {money(a.centavos)}" for a in allocations)


def _named(state: TurnState, facts: Iterable[FactRow]) -> str:
    """The rules in a note code writes: things by their refs, never by the household's words."""
    return "; ".join(
        f"fact:{state.refs.fact(f)} ({rule_words(rule, state.refs.by_id)})"
        for f in facts
        if (rule := rule_of(f)) is not None
    )


def rule_note(state: TurnState, what_if: WhatIf, path: str = ORCHESTRATOR) -> str | None:
    """What an agent is told when the split it tried breaks a rule, or None."""
    found = breaks(state, what_if)
    if found is None:
        return None
    named = _named(state, (f for f, _ in found.rules))
    line = f"{what_if.ref} breaks the household's house rule: {named}."
    if path != ORCHESTRATOR:  # what-ifs of code's own are the orchestrator's: this one hears it
        amounts = _that_keeps(state, what_if, found)
        if amounts is None:
            return line
        return (
            f"{line} The nearest split that keeps every rule: "
            f"{_split(_allocations(state, amounts[0]))} a month."
        )
    kept = nearest(state, what_if, found)
    if kept is None:
        return line
    return (
        f"{line} The nearest split that keeps every rule is {kept.ref}: "
        f"{_split(kept.allocations)} a month. You can offer it and cite its figures "
        f"(get_figures with {kept.ref}:<ref>)."
    )


def said_in(said: str, message: str) -> bool:
    """Whether these words are in the message as whole words, and are enough of them to ask for
    something: "the car" isn't in "the card"."""
    words, among = said.casefold().split(), message.casefold().split()
    n = len(words)
    return n >= MIN_WORDS and any(
        [w.strip(EDGES) for w in among[i : i + n]] == [w.strip(EDGES) for w in words]
        for i in range(len(among) - n + 1)
    )


def read_asides(state: TurnState, raw: Any) -> dict[str, str]:
    """The rules the answer sets aside, by fact ref, each with the household's words for it. Words
    that aren't in this message set nothing aside."""
    asides: dict[str, str] = {}
    for item in raw if isinstance(raw, list) else ():
        if not isinstance(item, Mapping):
            continue
        said = _words(str(item.get("said", "")))
        if said_in(said, state.message):
            asides[str(item.get("rule", "")).strip().removeprefix("fact:")] = said
    return asides


def with_rules(state: TurnState, option: Option, asides: Mapping[str, str]) -> Option:
    """The option with each rule it breaks, and the words that set it aside, if any."""
    found = breaks(state, state.what_ifs[option.what_if])
    if found is None:
        return option
    return replace(
        option,
        breaks=tuple(
            BrokenRule(ref := state.refs.fact(fact), words, asides.get(ref))
            for fact, words in found.rules
        ),
    )


def unkept(state: TurnState, options: Sequence[Option]) -> str | None:
    """Why the answer goes back: each option that breaks a rule nobody set aside, or None."""
    lines = []
    for o in options:
        rules = {b.ref for b in o.breaks if b.said is None}
        what_if = state.what_ifs[o.what_if]
        found = breaks(state, what_if) if rules else None
        if found is None:
            continue
        kept = nearest(state, what_if, found)
        broke = [f for f, _ in found.rules if state.refs.fact(f) in rules]
        lines.append(
            f"option {o.label!r} breaks {_named(state, broke)}"
            + (f". {kept.ref} keeps every rule: {_split(kept.allocations)} a month" if kept else "")
        )
    if not lines:
        return None
    return (
        "the household's house rules hold for every plan: "
        + ". ".join(lines)
        + ". Offer a split that keeps them. If this message itself asks for a move that breaks "
        "one, keep the option, put the rule in sets_aside with their exact words, and name in the "
        "reply the rule it sets aside"
    )
