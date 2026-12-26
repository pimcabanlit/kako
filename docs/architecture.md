# Architecture

How Kako is built: the parts, how one planning turn and one life event flow through them, how Kako uses
each part of Meko, the controls that keep numbers and memory honest, where it runs and what it costs.
**Code follows this document.** If code and this document disagree, raise it, and update this document
in the same change once agreed.

Tables and formulas are in [data-model.md](data-model.md). The order of work is in
[build-plan.md](build-plan.md). Meko facts here were checked on Nov 17, 2026 against local Meko
1.20261116.0 (its MCP tools, by calling them) and Meko's agent skills plugin v2.6.1 (its tool
references); limits change, so check again before relying on one.

## In one paragraph

Kako is a **Next.js** web app in front of a **FastAPI** backend. The household talks to Kako in
planning sessions; each session is a **Meko conversation**, so every turn and every Meko call is traced.
The household's structured data lives in **Postgres** as facts with a validity window and a replacement
chain, and a **deterministic engine** computes every peso, month and date from a snapshot of those
facts. An **orchestrator** agent answers each turn by calling four **specialists** (budget, debt,
savings, goals) as tools; they read the engine's figures and a context brief built from Meko's memory,
knowledge base and past conversations, and propose moves. Code checks the proposals against the surplus
and against each other; the orchestrator tries other splits through the engine and resolves conflicts in
the open, every agent step is logged for the screen, and a **number check** blocks any figure the engine
did not produce. Models are **Claude** on Anthropic's API (Azure AI Foundry deployments stay behind a setting), reached only through the model manager. After each session a **dreaming** job reviews the conversation and the
memories Meko extracted from it, reconciles what it heard with what is known, marks what has been replaced, spots patterns, and puts
proposals in front of the household. Approved facts become Meko memories; approved preferences and
decisions can be promoted to the datapack's **shared knowledge**, where every specialist finds them.

## Diagram

```mermaid
flowchart LR
  subgraph Web["Next.js (web/)"]
    UI[Session, plan and why,<br/>timeline, decisions,<br/>approvals, what-if, metrics]
  end

  subgraph API["FastAPI backend (backend/)"]
    R[Routes /api/v1]
    ORC[Orchestrator]
    SP[Specialists<br/>budget, debt, savings, goals]
    BR[Brief builder]
    NC[Number check]
    REC[Reconciliation rules]
    ENG[Engine<br/>pure, centavos]
    FS[Fact store<br/>snapshots, replace, retract]
    DR[Dreaming worker]
    MM[Model manager]
    MA[Meko adapter]
  end

  PG[(Postgres<br/>local, then AMP or Neon)]
  AF[Claude API<br/>or Azure AI Foundry]

  subgraph Meko["Meko datapack (local for dev, Meko Cloud for the demo)"]
    CONV[Conversations<br/>and traces]
    MEM[Memories]
    SK[Collective memory and<br/>shared knowledge]
    KB[Knowledge base<br/>statements, rules, reference]
    ART[Artifacts<br/>plan reports]
    SL[Self-learning<br/>weak searches]
  end

  UI --> R
  R --> ORC
  ORC --> SP
  ORC --> BR
  SP --> BR
  BR --> FS
  BR --> ENG
  BR --> MA
  ORC --> REC
  REC --> ENG
  ORC --> NC
  ENG --> FS
  FS --> PG
  R --> FS
  DR --> FS
  DR --> MA
  ORC --> MM
  SP --> MM
  DR --> MM
  MM --> AF
  MA --> CONV
  MA --> MEM
  MA --> SK
  MA --> KB
  MA --> ART
  MA --> SL
```

## How one planning turn flows

1. **The household writes** in the session screen. The turn is written down before anything is asked
   (`turn_run`), so one whose process dies is finished later ("Turns that survive a crash"). The API
   appends the turn to the session's Meko conversation when the answer is ready (step 8), with a stable
   seed so a retry stores it once.
2. **Snapshot and figures.** The fact store builds the snapshot for the household's date. If its hash
   differs from the last calculation run, the engine computes a new run; otherwise the last run is
   reused. The engine is pure: same snapshot in, same figures out.
3. **The brief.** Code builds a context brief within a size budget (at most 5,000 tokens): the key
   figures, the active decisions with their reasons, approved preferences and constraints, pending
   proposals, the household's last 5 life events, in a replan what changed (see "How a life event
   replans"), and the results of **one** `context_search` on the household's message (memories, shared
   knowledge and documents, past conversations), searched on what the conversation is about as well
   as the new message. From the second turn on, the brief also carries **this session's state** and
   **recaps of the household's earlier sessions**, both kept by code from Postgres so they hold with
   Meko on or off (see "The conversation"). Kako's earlier replies are data like any other words, and
   their figures are not cited: agents cite today's from the tools. A turn as known at a time (demo
   mode, the test set) sees the decisions, proposals and life events as Kako knew them then. Specialists start from this brief instead of searching
   on their own, which keeps the answer grounded and the Meko call count low. Agents see stable refs, never
   database ids (`debt:credit-card`, `figure:debt.payoff_months@debt:credit-card`, `M1` for a
   memory), so a recorded turn replays anywhere. Approved preferences come from the fact store, with
   who approved them and when, and are marked promoted once Meko holds them as collective memory.
   Over budget, code drops what agents can fetch again: Meko results (lowest ranked first), the
   rejected options of decisions, older pending proposals, the earlier sessions' recaps (oldest
   first), then the facts list.
4. **The orchestrator** reads the session's earlier turns, then the brief and the new message, and
   calls the specialists it needs as tools, in parallel, each with a question that stands on its own.
   It can also propose a fact or a life event the household just stated (see "How a life event
   replans").
5. **Each specialist** is a short, bounded loop (at most 4 tool calls) over read-only tools:
   `get_figures`, `get_facts`, `get_decisions`, `search_memory` (one extra Meko search at most) and
   `run_what_if` (the engine with hypothetical allocations). It returns a structured proposal: the
   allocation it wants (an entity and an amount), its recommendation text, and the sources it cites.
   **Amounts are specs, never numbers a model worked out:** `none`, `rest` (the rest of the surplus,
   subtracted in code), `figure:<ref>`, `fact:<ref>`, or `said:<amount>`, an amount the household wrote
   in this session's messages, which code finds there. A proposal rests on one of the specialist's own
   what-ifs, so its allocations are ones the engine has run; a what-if that doesn't name an allocation
   the household has today leaves it, and code says so to the agents and in the option shown ("Kept as
   now: account:emergency-fund still gets ₱5,050.00 a month"), and an option's label may name only
   amounts the option puts somewhere (V-17); code refuses a what-if over the surplus or
   outside the specialist's area, and a proposal that cites no figure of its what-if or no other source
   (V-11). The orchestrator's options are checked the same way: each is one what-if of the turn, cited.
   What-ifs are named after the agent that ran them (`debt1-W1`), and a specialist sees only its own
   what-ifs and searches (the orchestrator sees all of them), so parallel specialists send the same
   requests on every run and a recorded turn replays. A final tool runs only on its own in a reply, so
   an answer rests on results the agent has read. An empty reply (no words, no tool call; seen once on
   Foundry) is sent back once with only the final tool offered. On Claude, whose current models refuse
   forced tool use, "only the final tool" is the tools offered and the loop's refusal of any other,
   not the request's tool choice.
   Every tool call by every agent is logged as an `agent_step` (the agent, the tool, a short input and
   result, the what-if run if any), which the "agents' steps" view shows.
6. **Reconciliation in code.** Once two or more specialists propose a move, the engine runs once more
   with all their allocations together (each entity takes its own specialist's amount: the debt
   specialist's for a debt, savings' for an account, goals' for a goal). Rules
   (`planning/reconcile.py`) find over-allocation (together the asks leave less than ₱0 of the
   surplus), opposite moves (one raises an allocation another lowers), and goals that miss their date.
   The asks together become a what-if of the turn (`rec-W1`), and code tells the orchestrator what it
   found, with the figures, in a note between its rounds of tool calls. **The what-if loop:** while a
   conflict is open, each `run_what_if` the orchestrator makes is a split, at most 3 a turn; only the
   reconciliation rules can say a split fits, and each split is an `agent_step` (`rejected` when the
   rules refuse it). The answer then carries the resolution: a split that fits, offered as an option
   and recommended, with the what-if it rejected and why; or, when nothing (a preference, a decision,
   the household's own words) supports one split or no split fits, the choice left to the household,
   which sees the conflict and the options, not a guess. The resolution, each split tried and the
   option rejected are shown, and stored in `reconciliation` with the plan.
7. **The number check.** Every number in the reply, the options' labels and summaries, the resolution's
   reason and each specialist's summary must match a figure of the turn's run or one of its what-ifs,
   a fact in the snapshot, a what-if's allocation, or a number the household wrote, in this message
   or an earlier one of the session (rule V-10, `agents/numbers.py`). A specialist's summary may also
   name the turn's own refs and the brief's (`D1`, `P1`, `M1`, `K1`), which the orchestrator resolves
   from the proposal's citations; the reply, the options and the reason may not. It runs inside the final tools (`submit_answer`, `submit_proposal`): a
   failure is sent back once with the mismatch named; if it fails again, the text is shown with the
   unmatched numbers flagged, never silently. Every check is a `number_check` row, against the turn's
   run, stored together with the answer.
8. **Recorded.** The agents' tools write nothing: each what-if runs in memory, and is kept with the
   turn as a `scenario`, its `plan.allocation` overrides and its run, which the `agent_step` that ran
   it then names (a turn that fails leaves no scenario). The run, the what-ifs, the plan and the checks
   are written in one transaction, so a crash leaves all of them or none. A turn that offers options or finds a conflict proposes a
   plan (`db/plan_store.py`, one transaction): the reply is its summary, each option's allocations are
   its recommendations with the option's sources (a figure of the run that showed it, and a fact,
   decision, memory, document or the household's words), and each conflict is a `reconciliation` row.
   Each final number check names the row it checked. The reply goes to the household with a "why" link
   on each recommendation. The turn goes to Meko with a `plan` (the steps taken: the brief, the
   specialists asked, the reconciliation, the options) and `reasoning` (the specialists' summaries and
   the resolution's reason), built by code from what the agents handed in, and metadata naming the
   plan, run, recommendation, reconciliation and what-if run ids, the prompt versions the turn ran with (and any numbers the check flagged), so the Meko trace and Kako's own
   sources say the same thing. The session's Meko calls are its trace: spans in Meko Cloud's Observe
   hub, or local Meko's call log (`GET /api/v1/sessions/{id}/trace`). The plan is `proposed` until the
   household accepts one option (below).

**Accepting an option.** An adult presses "Accept this option" on a plan's option and says why
(`POST /api/v1/plans/{id}/accept`, `db/accept_store.py`). No model runs. In one transaction, through
the proposal store and approved in their name, code writes a `plan.allocation` fact for each amount
the option changes, from the household's date, and the `decision`: the question asked in the session,
every option, the one chosen, their own words as the reason, and the facts it rests on. The plan
becomes `accepted` and the one before it `replaced`. An earlier choice still in force is revised only
when this one changes an amount it put in place: keeping the split in October leaves September's
decision standing. When saying where the money left over goes would make the option better on every
count, the form also asks that, in a box that starts unticked (docs/data-model.md, T-6): ticked, the same
transaction writes `plan.leftover` = `next`. The question kept is the message's longest sentence that asks
one. It is refused for a child, for an option the plan doesn't have, for a plan already accepted with
another option, when the household's facts have changed since the plan was worked out (a learned
preference aside: the engine reads only the order of the debts), or when another plan already starts that
day. Accepting the
same option again changes nothing.

**Changing an option.** Beside it, "Change it" opens the option's amounts (`planning/changed.py`;
docs/data-model.md, "Changing an option"). As an adult types, `POST /api/v1/plans/{id}/change` has the
engine work out their version on the plan's own facts and sets it beside Kako's; nothing is written, and
amounts that a month can't hold are refused with how much too much they are. "Use our version" accepts it
with why, in the same transaction and under the same refusals as above. The decision keeps both: the
option as Kako proposed it, turned down in their words, and their version, with the run that worked it
out. No model runs. The words behind a change are what dreaming reads for a rule (Phase 5d).


## Answering any question

A household asks more than "where should the money go". It asks what a figure means, why something
moved, how a rule works, what a sum comes to, what would happen if, whether it should, and it tells
Kako news. Kako answers all of them, on one rule: **reading, explaining, working out and trying change
nothing; only news a person approves writes data; and every answer shows what it rests on.** It never
answers with a flat "can't". It declines only real limits (a tax amount, picking an investment
product, live prices or rates), says why, and gives what it can.

**The kind of answer.** The orchestrator (and the single agent) first picks the kind, and hands it in
with the answer (`kind` in `submit_answer`, `agents/answers.py`):

| Kind | Asked like | How it is answered |
| --- | --- | --- |
| `inform` | "What's an emergency fund?" | In plain words; any number from a document it cites (`general-guidance`, 13th-month pay, SSS, Pag-IBIG, the planning rules) |
| `explain` | "Why is our surplus lower than in October?" | Today's figures against another date's (`get_figures_on`) or each value over time (`get_history`) |
| `look_up` | "How much interest did we pay last month?" | The household's records: history, decisions, earlier turns, statements (`read_document`) |
| `compute` | "How much is ₱6,000 a month over a year?" | `calculate`: a formula over named inputs, worked out in code, with its working shown |
| `simulate` | "What if my salary goes up by ₱20,000?" | `run_what_if` with changes or new items: before and after, nothing saved |
| `advise` | "Should we get a cashback card?" | Pros and cons against the household's own figures and preferences; never a product |
| `plan` | "How hard should we pay down the card?" | The specialists, reconciliation and 2 to 4 options (as in "How one planning turn flows") |
| `record` | "Mara got a new job at ₱72,000 from Feb 1." | `propose_change`, held for an adult's yes (see "How a life event replans") |
| `small_talk` | "Thanks!" | Short, keeping the thread |

The specialists are asked only for a plan. Every other kind is one or two read tools and the answer,
so a simple question costs one model round or two.

**What-ifs that change anything** (`agents/scenarios.py`). Besides allocations, the orchestrator's
`run_what_if` takes `changes` (a fact with another value for this run only: an income, an expense, a
debt's balance, rate or minimum, the fund's balance, a goal, the emergency target, the debt strategy)
and `new` items (an income, expense, debt or goal the household doesn't have, such as a second car
loan with its balance, rate and payment). Each value is a spec, resolved in code: `none`, `said:<v>`
(checked against what the household wrote, read as people write it: 20k, 1.5M, 10%, a date),
`assume:<v>` (Kako's assumption, shown to the household as one), `fact:`, `figure:` or `calc:`, and
`+`/`-` in front for a change to today's value (a percentage on money is a share of it, on a rate it is
points). Code refuses a value the household never wrote, a fact that can't change in a what-if
(allocations, notes, what an entity is), the same fact twice, a change to the value it already has,
and a new item missing what the engine needs. The engine's figures rest on one date, so a change said to
start later is run as if from today, and the reply says so (only a goal that waits is worked out from the
months ahead: docs/data-model.md, "The path"). Such a what-if is **hypothetical**: it is
never an option (an option only moves the surplus) and never a split while a conflict is open; a
specialist's `run_what_if` only takes allocations.

**The calculator** (`agents/calculator.py`). A sum no figure has is a `calculate` call: a label, a
formula, named inputs (each a value spec: a figure, a fact, a what-if's figure, an earlier calculation,
or a value said or assumed) and a unit. The formula is parsed with Python's `ast` against a whitelist
(`+ - * /`, brackets, numbers, the input names, `min`, `max`, `abs`); anything else is refused before
anything runs, and nothing is `eval`'d. It works in exact decimals and rounds half up: pesos to the
centavo, percentages to 0.01 of a point, months and other numbers to 0.1. A result is `C1`, cited as
`calc:C1`, at most 6 a turn.

**Look-ups** (`agents/lookups.py`), read-only, from what Kako knew at the turn's time:

- `get_history`: each value Kako has held for a thing, with when it held and where it came from, and
  the life events; each line is `history:H1`.
- `get_figures_on`: the engine's figures on another date, past or up to 60 months ahead (the facts as
  known now, `take_snapshot` on that date), at most 3 a turn, cited as `figure:orch-R1:<ref>`.
- `read_document`: the household's statements and Kako's reference documents, read from files
  (`KAKO_DOCUMENTS_DIR`, by default `data/demo-household/`), so it works with Meko off. A statement
  shows only once its last line is on or before the turn's date. Cited as `doc:<name>`, at most 4 a turn.

**The number check** (V-10) now also accepts what the turn worked out: a what-if's changed values,
another date's figures, history lines, a calculation's result, inputs and constants, and the numbers of
a document the answer cites (only when it cites it). A sum written in prose still fails: the agent is
told to call `calculate`.

**What the household sees.** Under each reply, code shows labels worked out from what it rests on
(`shown.labels_of`): **General information** (an `inform` or `advise` answer that rests on no figure
or fact of theirs), **Scenario, nothing saved** (it cites a hypothetical what-if), **Calculated** (it
cites a calculation), **From your documents** (it cites a document); then a "Scenario, nothing saved"
card for each hypothetical what-if (what it changed, what Kako assumed, the headline figures before
and after, how it was run), a card for each calculation with its formula and inputs, and the sources
as a list, each kind once with what came from it ("What this answer rests on"). A document Kako read from its own files is shown as a
document, never in Meko's violet. "Show the working" names the kind of answer. A hypothetical what-if
is kept with the turn like any other, as a `scenario` with its changes as `scenario_override` rows
(never facts); a new item has no entity, so it lives in the scenario's name and its run.

## The conversation

A session is a conversation, and a household writes the way people chat: "Jun", "go with B", "just
give me the simulation". Each of those only makes sense with the turns before it. Kako's context for a
turn follows Anthropic's guidance on context engineering for agents (the smallest set of high-signal
tokens, compaction, structured notes kept outside the window, and just-in-time retrieval by tool), with
one difference: **code compacts, not a model.** A model summary could drop a figure, a name or a
"no", and nothing would show it; code keeps the household's words and only shortens them in a way a
test can check.

**What the orchestrator reads**, in this order, so the stable part comes first and the provider's
prompt cache serves it from turn to turn:

1. **The system prompt:** the shared rules and the orchestrator's role, the same every turn.
2. **The session's earlier turns, as chat messages:** each household message as a user message
   ("Jun wrote (turn 2): …", wrapped as data) and Kako's reply as an assistant message (the reply,
   the options offered with the what-if moves behind each, and what it filed for a yes). Code
   (`agents/conversation.py`) keeps them word for word while they fit `KAKO_HISTORY_TOKEN_BUDGET`
   (12,000 tokens). The last 8 turns are always word for word. Older turns move, 10 at a time, into a
   digest at the head: one line a turn (who wrote, the message cut to 240 characters, what Kako
   offered or filed). Blocks only move forward, so the start of the conversation stays the same from
   turn to turn and stays cached. When the digest passes its own 3,000 tokens, its oldest lines are left
   out, and the head says which turns and that `read_turns` reads them in full.
3. **The turn's message:** the brief (fresh each turn), then "The new message (turn N)" with who wrote
   it.

**The session state** is a short section of the brief, kept by code from the session's turns and the
orchestrator's notes, so a long conversation still has its thread: the session's title and the turn's
number; who wrote this message ("I", "me" and "my" mean them, so no agent asks "whose?") and who else
wrote in the session; what the conversation is about; the question Kako's last reply asked, so a
short message reads as its answer; the options on the table, each with its moves (so "go with B" can
run B again); and the changes filed for a yes, with where each stands. The topic and the question are
the orchestrator's own notes: `submit_answer` takes `topic` (what the conversation is about now) and
`asks` (the question the reply ends on, word for word), both number-checked, and code keeps them.

**Earlier sessions.** The brief recaps the household's three newest earlier sessions, each written by
code from its kept turns: what it was about, the household's own words, the options offered, the
changes filed with where they stand, what it decided, and Kako's last question. `read_turns` reads
an earlier session's turns in full (`S1`, `S2`, …). Once a session has ended, Meko upkeep keeps its
recap as one of Kako's own memories (`kako_source: "session_recap"`, linked to the session), so a
later session's `context_search` can find a session older than the three; the brief marks it as
Kako's recap, what was said, never a fact.

**Specialists** never read the transcript. Each gets the brief with the session state and a question
from the orchestrator that stands on its own (the amounts, names and choices it needs, in words), so
the specialists' requests stay small and their answers stay about their area. The orchestrator is the
one agent that reads the whole conversation.

**The search.** The brief's one `context_search` looks for the topic, the message and, when the
message is short (under 6 words), the message before it, so "Jun" searches for what the conversation
is about rather than for a name.

**What was sent is kept.** Each turn's `turn_context` row holds the brief exactly as sent, which
earlier turns went word for word, into the digest or were left out, the search, and the orchestrator's
topic and question, so any answer can be explained from what the model saw.

**What Kako can't test yet.** The engine's what-ifs move allocations; they can't change income or
spending. The prompts say so: "what if I lose my job" shows the runway (how many months the emergency
fund covers) and is never filed as a change for a yes.

**The conversation test set** (`data/test-set/conversations.toml`, `kako conversations`) plays
multi-turn sessions where a turn depends on the ones before: Pim's own "what if i lose my job" → "Jun"
→ "just give me the simulation", "my salary" meaning the writer's, and "go with B". Each turn is
scored in code on what the orchestrator was sent (the writer, every earlier turn reached, the last
question, the options) and on the answer (files nothing or the right change, words it must and must
not use, how many options). A 60-turn scripted case checks that turn 55 reaches turn 3 through
`read_turns`.

## Turns that survive a crash

A turn takes a minute or more and several paid model calls, and the process it runs in can die at any
moment: a laptop sleeps, the backend restarts, the machine runs out of memory. Kako writes down what a
turn has done as it goes, so the turn is finished rather than lost, and what it had already paid for
isn't bought again (Phase 5c, task 6).

**The steps.** Each one can be taken again after a crash:

1. **Written down.** Before anything is asked, the message is a `turn_run` row: who wrote it, the seed,
   the date Kako answers from. The worker holds a Postgres lock named after the session (`db/hold.py`),
   so two processes never answer in one session, and the lock goes when the process dies.
2. **Answered.** The agents run as in "How one planning turn flows". Everything the turn hears from
   outside Postgres goes into its journal (`turn_call`) as it comes: each model reply, the brief's Meko
   search and a specialist's, and the family's lessons.
3. **Sealed.** Once the answer is decided, everything it writes goes in together, in one transaction: the
   calculation run, the what-ifs, the plan, the proposed changes, the number checks, and the answer as it
   will be shown. The journal's rows for the turn are deleted. From here every attempt gives the
   household this answer, and no model is asked again.
4. **Told to Meko.** The turn goes to the session's Meko conversation under its seed, so telling it twice
   keeps it once.
5. **Kept.** `session_turn` is written and the `turn_run` row says `kept`, in one transaction.

**The next attempt runs the same code from the top.** There is no saved position to restore. A request
that is the same, by its call's key and its SHA-256, is answered from the journal; anything else goes
out. So a reply is never given to a question it didn't answer: if somebody approved a new salary while
the turn was down, the brief differs, and the models are asked afresh on today's facts.

**No money goes unseen.** A model call is written to the journal before it is sent, with the most it
could cost, and its reply is saved in the same transaction as its `llm_call` row. A call that was out
when the process died may have been billed with nobody there to read the bill, so it is logged once at
that worst case, and it counts toward the daily cap. It is asked again; the calls that had finished are
not. An answer's cost line says how many calls its last attempt was given back. The token budget
(`KAKO_TURN_TOKEN_BUDGET`) is per attempt: replies given back count toward it, a call lost with an
earlier attempt doesn't. The daily cap counts them all.

**A worker taken for dead can wake up.** Each write of an answer or of a turn's end, and each new model
call, first checks that its attempt is still the turn's latest. A worker that lost its turn writes no
answer and buys nothing more. A reply it was already waiting for is still logged with its cost.

**Who finishes a turn** (`agents/pick_up.py`):

- **Kako, when it starts.** It looks for turns whose process died and finishes those somebody is likely
  still waiting for: asked in the last hour, fewer than 3 attempts, the session not ended.
- **A person.** The session screen shows a turn that stopped, why, and what it has finished, with "Finish
  this answer" (`POST /sessions/{id}/turns/{seed}/finish`). `kako turns list` and `kako turns finish` do
  the same from the command line.
- **Either one, only the way the turn was begun.** A turn begun from a recording is refused by a Kako
  that asks live models, so it never starts spending. A turn begun on live models is refused by a Kako
  that replays a recording, so the replies it paid for aren't thrown away over the one the recording
  lacks. An answer that is already sealed asks no model, so either Kako keeps it.
- **Nobody, when it can't be finished.** A turn that went over its token budget or broke a rule in code is
  `failed` and says why. So is one the household moved on from by sending another message; if its answer
  was already sealed, that answer is kept first.

**What was tested** (`tests/integration/test_crash.py`, with a scripted model). One turn commits to
Postgres 24 times. The test refuses each of those commits in turn, as if the process died there, and
picks the turn up: every time the answer is the one an undisturbed turn gives, everything it writes is
there once, and no finished call is asked again. Then the real thing: a worker process on Postgres and
local Meko is killed with `kill -9` while a model thinks, and Kako, started again, finishes the turn by
itself with one call to make and five it was given back.

**What it doesn't cover.** A call that was out at the moment of the crash is made again, which is why
its first try is counted. Dreaming has its own way of being finished (`dream_run.attempts`, "How
dreaming works"), with no journal: a run that dies asks its models again. The agent test set's turns are
written down too, but a stopped one is run again rather than finished.

## Trying to break it

`kako break` tries to make Kako lose something, then checks whether it did. It needs a Postgres server
and nothing else: no model, no Meko, no key. It makes a database of its own there, makes sure that its
address leads to that one, loads the demo household, and drops the database at the end. A run that breaks a
promise leaves its database for a look and exits with 1. So does a run too short to say anything: a
promise with nothing to check isn't called kept (Phase 5c, task 8).

```
uv run kako break                  # 30 seconds, 6 workers
uv run kako break --seconds 300 --workers 12
```

**First, one answer that keeps dying.** Session 4 is answered from its recording by a process that is
killed at a random moment, up to 8 times a question. Each time another process takes the answer up.

**Then everybody at once.** Worker processes change the same household as fast as they can: they propose a
new number, or a life event with the two numbers it moves, approve, refuse, take back a mistake, and work
the figures out. They call the functions the app calls to propose, decide, read and store; the few lines
that put those together are the command's own. Every fraction of a second one of them is killed
outright or has its database connection cut, and another takes its place. They also try to rewrite history
in SQL, as somebody who had the app's own database password could: a value changed, a fact deleted or
dated earlier, an approval reworded, ten ways in all. A try that met a lock, or that had nothing to
change, is counted apart: it shows nothing.

Each worker writes down what it was told in a file of its own: "about to approve these", then, once
Postgres has said yes, "approved". A killed process can't lose a line it has written, so at the end the
command knows what was promised, and to whom. It reads the database again and checks:

| Promise | How it is checked |
| --- | --- |
| Each answer was given once, and no finished model call was paid for twice | Session 4's answers and the model calls logged for them, against the calls its recording needs |
| Nothing approved was lost | Every "approved" a worker heard is still approved, by the same person, and points to what it wrote. What it heard turned down still is |
| Nothing is there that nobody approved, and nothing was written twice | Every fact after the seed is exactly what one approved proposal says |
| No change was half made | A life event's proposal and those of the numbers it moved were all decided the same way, and the event is there only if they were approved |
| History was never rewritten | Every fact seen along the way still says what it said, and no try in SQL got through |
| Every rule of the fact history holds | `kako validate` |
| Every old figure can be worked out again | Each set of figures in the database, worked out again from what Kako knew at that moment, to the centavo. For a what-if, that it read the facts it says it read |

**What it found.** On its first run, 38 of the 99 sets of figures kept along the way couldn't be worked
out again. Kako dated an answer's figures when the answer was finished, not when it had read the facts, so
they claimed to know of a change approved in between. The harm was real: a plan could be accepted though a
number it rests on had changed while Kako was thinking, with nothing said. Now a household is read at one
moment, taken from Postgres's clock under the household's lock, and what is approved or proposed is dated
the same way ([data-model.md](data-model.md), "One clock"). That first run's report wasn't kept, so the
count is only written here. `tests/integration/test_moment.py` makes that change happen on purpose: the
plan is refused as out of date.

**What it doesn't show.** The kills are random, so a run that breaks nothing isn't proof that nothing
can. Postgres itself isn't killed, and neither is the machine: that a committed write survives those is
Postgres's own promise. Meko isn't part of it. Session 4 is answered at its time in the story, so the
clock is tried by the workers and not by its turns. And the database's guards hold against somebody who
writes to the tables, not against everything: whoever owns them can switch the guards off, and nothing in
SQL stops a waiting proposal from being marked approved in a person's name. The app's own password can do
both, so a yes is only as safe as that password.

## How a life event replans

This is the centre of the live demo.

1. Mara says she has a new job from Dec 1 at ₱68,000 take-home. The orchestrator calls
   `propose_change` once: the `new_job` life event and the facts it changes (here Mara's salary), each
   value copied from her words, with the words as `quote`. Code checks it before holding it
   (`agents/proposing.py`): the quote is in her message, the sentence it comes from tells news and
   doesn't ask a what-if ("what if I lose my job?", "suppose…", "paano kung…": a what-if is never
   filed as a change), every number is in the quote (V-09), the
   entity and attribute exist, and a change replaces the fact Kako holds now and starts after it; a
   value Kako already holds, a life event it already has, or `plan.allocation` (chosen by accepting a
   plan) is refused. The turn keeps what it holds as **pending proposals** with her words as evidence
   and her as the speaker, a life event with its facts in one transaction, and the answer says what
   waits for a yes. Nothing changes until then. (Dreaming finds the same thing after the session, under
   the same idempotency key, and reports it as already proposed: never twice.)
2. The household approves (`/api/v1/proposals/approve`, `kako proposals approve`). The fact store
   inserts the new fact, closes the old one (`valid_to` = Dec 1, `status` = `replaced`, `replaced_by` =
   the new one) and records the life event. (Rewriting the old memory in Meko in the past tense comes
   with Meko upkeep, Phase 4, task 5.)
3. The session's next turn is a **replan** (`agents/replan_store.py`): code finds the changes approved
   from this session's turns, as known at the turn, and takes the turn as of the latest day one of them
   takes effect (Dec 1). It recomputes the run the household last decided on, from the facts as Kako
   knew them when it decided (the latest decision: in the demo, Session 3's of Oct 18; with no
   decision, the session before its changes), and F-DIFF-1 gives what changed between the two runs,
   the facts behind it, and the **decisions whose assumptions** included a replaced or retracted fact
   ("to revisit": in the demo, all three of Sessions 1 to 3, in the order they were made, never by
   id, so a recording replays on any database). Both runs are stored, so each figure in the diff
   traces.
4. The brief has a replan section with the figures before and now, the facts behind them and the
   decisions to revisit, all by ref; code tells the orchestrator which specialists' figures moved, and
   it asks them to reassess, with the decisions to revisit and the preferences in the brief. The
   number check also knows the figures and facts the household last decided on, so "₱9,050 before" is
   a number it can match.
5. Kako answers in three parts: **the new plan** (the reply and its options); **what changed**, written
   by code from the diff (each figure that moved, old and new, by its meaning); and **why**: the
   orchestrator's `why`, number-checked like any text and required in a replan, then the facts behind
   the change (each labelled replaced, retracted, new or allocation) and the decisions to revisit with
   the session they came from, written by code. The turn kept in Meko carries all three parts, the run
   it was compared with, the decision it was compared against and the decisions to revisit
   (`kako_replan_*` metadata). The session API returns them as `replan` and the pending changes as
   `changes`.

Session 4 (`data/demo-household/sessions/session-4.toml`) shows it on the demo household: Mara's news,
her approval at 8 PM on Nov 20 (which writes changes.csv rows 10 and 11, checked against the story),
and Jun's question answered as the replan.

## How dreaming works

A background job queued when a session ends (`dream_run`, one per session, so a rerun does nothing).
Ending a session (`POST /api/v1/sessions/{id}/end`, or `kako dream end`) refuses any more turns and
queues the run; `kako dream run` runs what is queued, one at a time. The code is `kako/dreaming/`.

**A worker that dies partway.** A worker holds a Postgres lock on its run for as long as it works
(`db/hold.py`), and Postgres lets go of it when the worker's connection closes, however it ended. So a
run that says `running` and that nobody holds has lost its worker: `kako dream run` offers it at once,
with no timeout to wait for, and the next worker starts it again. It asks the model again, which may
answer otherwise: what the run proposed already stands (matched by what each proposal is about,
whichever turn it is quoted from this time), and only what is new is added, so each proposal is made
once. Each start raises `dream_run.attempt`, and only the latest attempt may propose anything or write
how the run ended: a worker cut off from Postgres while it waits for the model can finish its thought,
but not write beside or over the one that took its place.

1. **Read** the session's turns from Meko (`conversation_get`, as the orchestrator, the agent that
   created the conversation: Meko answers no other). Only the turns Kako kept for this session count:
   each carries its seed, the session's id, the household's date and who said it (`kako_said_by`) in
   its metadata. Then the household's facts and life events as known at the run, with the life events
   still waiting for a yes. Then the memories Meko extracted from those turns on its own: one
   `memory_search` limited to the conversation (`run_id`), with the household's words as the query.
   Those without Kako's `kako_` metadata are **candidates**, shown to extraction as noted memories
   (`m1`, in Meko's words, wrapped in `<data>`). They are what Meko counts as Learnings, memories
   waiting to be kept or promoted, so dreaming reads Learnings session by session (`dreaming/candidates.py`).
2. **Extract** candidate claims with the model, as structured output: one call to one tool,
   `submit_claims`, with the turn, the quote, a life event if any, and each fact's entity, attribute,
   value **as quoted** and the day it takes effect, whether the household said a value Kako holds
   was wrong, and the noted memories that say the same as the claim. A noted memory is never a quote. The model copies; it does not calculate. It reads only the household's words (Kako's
   replies hold engine figures, which are not theirs), wrapped in `<data>` blocks, with the entities
   by their refs, the attributes, and what Kako holds on the session's date. A wrong shape goes back to
   it once; nothing else does (`dreaming/extract.py`, prompt `agents/prompts/dreaming.md`).
3. **Check in code** (`dreaming/classify.py`, pure). The turn is the session's and the quote is in it,
   word for word; the entity and attribute fit; every number in a candidate appears in its quote
   (V-09). A claim that fails is **refused**, with why. Then each fact is compared with what Kako holds
   on the day it takes effect: **same** (dropped), **new**, **replace** (a later value for the same
   thing), **retract** (the household said a value was wrong: the retraction, and the right value from
   the same day as a new fact, its date quoted from the fact it replaces) or **conflict** (two values
   for the same day, or one older than a value Kako has; nothing is proposed, and the run lists it to
   ask). Within one session the same value said twice is proposed once, two values for one day are a
   conflict, and a second change to the same thing waits for the first (**deferred**).
4. **Habits.** What the household usually does in one situation, found in its own choices: the options it
   accepted and the words it gave for each. Two AI steps and a count in code (`dreaming/seek.py`,
   `dreaming/habits.py`, `dreaming/habit_store.py`):
   - The **finder** reads every choice (its question, options, the one chosen and the household's
     words) and hands in at most three habits, each a situation and a behaviour, with a quote from
     each choice that shows it. Code refuses one that holds a number or a name, or whose quotes
     aren't the household's words.
   - The **checker** reads the habit and every choice, without being told which ones the finder used, and
     says for each whether the situation was there and whether they did what the habit says. It reads
     twice, and a third time where the two disagree; the side most readings give counts.
   - **Code** counts: at least three choices for it, across at least two sessions, none against.
     What holds becomes a `preference_pattern` proposal for one `preference.habit` fact, citing every
     choice it was seen in, in the household's words.

   It looks only when there are enough choices and at least one that no run has read, so most runs
   ask no extra model. A habit resting on mostly the same choices as one proposed before is the same
   habit in other words, and is never proposed again, even after a no. When a model can't be asked,
   the run is still done, says so, and the next run looks again. A session with no Meko conversation (a
   decision of the demo's story) is dreamed over for this step and the next alone.

   **An approved habit, read again.** Families change. When a run looks because there is a new choice,
   it also takes each approved habit with at least two choices made since it was proposed, and the
   checker reads it against those later choices alone, the same way: twice, and a third time where
   the two disagree. When at least two went the other way, and more did than kept to it, Kako asks:
   a `retract_fact` proposal quoting those choices, "A habit that may be over" on the Noticed screen. A
   yes takes the habit out of the brief and deletes its memory in Meko; its row and the plans that
   used it stay as they were. A no keeps it. A habit is asked about once. The demo's story has no
   choice after its habit, so no recording shows this; tests with a scripted model do.

   **An approved habit in advice.** The brief carries it in the household's words, with one paragraph on
   how to weigh it (`HABIT_USE` in `agents/brief.py`, there only when the household holds a habit): see
   whether its situation is there now, lean on it if it is, and if it isn't, say what they usually do
   and why it doesn't apply. What the household says now comes first. Until Dec 22 a rule counted the
   options' tags instead and could find one preference, cash on hand or faster payoff, with no idea of
   the reason. Decisions keep their tags for the decisions screen.

   **A changed plan, read for a rule.** When the household changed one of Kako's options before accepting it
   ([the plan screen](#the-plan-screen)), the next run reads that change once (`dreaming/rule_store.py`,
   `dreaming/read_change.py`). Code lists the rules the change could stand for, each with its amount
   (docs/data-model.md, "House rules", H-3). One AI step reads the household's words and picks one, or says it
   was only for this time, or that the words don't say. Code prices the rule on the plan Kako proposed and holds
   it for a yes; the store works the change out again before it writes anything (H-7). A later change that
   breaks a rule in force asks once whether it still holds. A model that can't be asked ends this step, not the
   run, and the next run reads what is left.
5. **Promotion candidates.** A habit the household approved (its choices already span two
   sessions), a house rule it approved, and an active decision once two sessions have ended after it without revising it, are
   proposed for promotion, once ever (a no is final), with the plain warning that promotion can't be
   undone. The same runs right after each approval, so a preference approved between sessions is offered
   at once. Approving one needs a second confirmation. A preference goes to **collective memory** (its
   sentence, which every agent retrieves). A decision goes to the **knowledge base** as a decision
   record: the question, the option chosen, the options rejected with their reasons, and what it rests
   on. Meko upkeep carries both out (step 8).

   **Real months.** At the end of a run, code also sets the household's real months beside what Kako
   held for them (`dreaming/months.py`; docs/data-model.md, "Real months against the plan"). Where the
   average of a line's months would have predicted unseen months clearly better than the number
   somebody told Kako, it is proposed in that number's place, with every month it rests on. No model
   is asked. The same look runs with `kako months --propose`.
6. **Propose.** Everything lands in the approvals inbox with an explanation and its evidence: the quote,
   the turn it was said in (`<conversation id>:<seed>`) and who said it, with the run's id. A claim's
   proposals are stored together (a life event with its facts, a retraction with the value that takes
   its place). The idempotency key is the turn's, as in the session, so a change the session already
   proposed from the same words is **already** and never proposed twice. A noted memory a claim names
   is shown with its proposals (`extracted_memory` evidence, never counted as a quote for V-09). Nothing becomes household
   knowledge until a person says yes; a fact approved from dreaming's proposal says so (`source_kind`
   `dreaming`). The run keeps what it found in `dream_run.counts`.
7. **Settle the candidates** (`dreaming/memories.py`, after each run and with `kako dream settle`).
   Each noted memory has one fate, kept in `dream_run.counts`: **waiting** on the proposals its claim
   made now, each showing its words, or **delete** (no claim names it; its claim was refused, a
   conflict or deferred; it holds a number its claim's quote doesn't; or its claim made nothing new,
   so no person would see its words). A waiting memory is linked in `meko_link` to what was written
   only once a person has approved every one of those proposals, and deleted once any is turned
   down: the brief marks a linked memory approved, so its words must be what the household saw. A memory is deleted as the agent that wrote it, the only one Meko allows. So every
   extracted memory ends linked to an approved fact or deleted (V-14, checked by `kako dream check`,
   which also finds a memory Meko extracted after the run).
8. **On approval**, the fact store writes the rows; Meko upkeep (`kako/upkeep/`) then adds Kako's
   own memory of each new fact, rewrites a replaced one in the past tense (and deletes Meko's own
   words about it), and deletes a retracted one's memories, each as the agent that wrote it. It
   compares each fact's sentence with what it last wrote (`meko_link.text`), so it does only what
   is owed, and what it can't do now (Meko unreachable, its step bound) waits for the next run or
   `kako meko sync`; an approval never fails because of it. It also shares what was approved for
   sharing (`upkeep/promote.py`): it adds the preference's sentence and promotes it, after checking
   Meko's promoted memories so a stopped run never promotes twice, or uploads the decision record
   (`upkeep/records.py`), and links each in `meko_link`. Then, if a Context Gap answered by what
   was approved now has its memory, its search is replayed (`kako/gaps/`, Meko Cloud only).

Habits are tested on twenty made-up households, ten of them held back (`kako dream habits`,
`data/dreaming/habits.toml`; docs/tuning-log.md, entries 18 and 19). On those ten the two AI steps and
the count found all five habits and accepted none on the five traps, in each of three runs.

Dreaming is a fixed workflow with four kinds of model step (extraction, the habit finder and
checker when there is a new choice to read, and the reader of a changed plan); the orchestrator and specialists are the agentic part. The docs and the video say so.

Dreaming is tested against a labelled set (`data/dreaming/labelled.toml`, `kako dream eval`): scripted
sessions on the demo household with the proposals a person would expect, scored in code for what it
found, missed and wrongly proposed, and for any number not in its quote. It passes at 90% found with
none unquoted. A careful extraction scores every case exactly (`tests/test_evals_dreaming.py`), so a
real run's misses are the model's.

## A bill in a session

"Nanay is at San Roque Hospital and the bill is ₱70,000. A lending app says 6 payments, 6% a month. How do
we pay it?" is a question no plan answers: the money isn't there, and the choice is between ways to borrow.
The orchestrator has a tool for it, `compare_ways_to_pay` (`agents/bills.py`), and it is where one person's
experience enters another's conversation. So code keeps it on a short lead:

- **Every value is the household's.** The amount, the place and each term are `said:` specs checked against
  what they wrote this session. A term they didn't say is refused, and the agent asks for it.
- **The ways are the engine's.** All of it now, each offer they were made, and what a lesson for that place
  says to ask for go through `planning/bill.py`, the same code as the bill screen (W-1 to W-3): what each
  asks for and costs, the day it brings the goal that waits, and how far each stands from the best one.
  Each is a ref to cite (`way:B1-2`), and its numbers join the number check.
- **A lesson is a row, never advice to follow.** The household's own lessons are in the brief
  (`lesson:L1`), with whose they are and how each went. With a shared datapack set, the tool also searches
  it for the place. What it finds is read strictly ("A lesson that crosses"), quoted as data, worked out on
  this household's facts and marked "not kept here yet".
- **Nothing is kept without a yes.** A lesson found this way is held with the answer as a pending proposal,
  on a card of its own, with the document as its evidence. Asked again, it is the same proposal. A lesson
  the household said no to isn't raised in a session again, and a withdrawn one isn't a way to pay.
- **Nothing is chosen here.** The ways show beside each other under the reply, labelled "Scenario, nothing
  saved", with a link that opens the bill screen on the same bill, where an adult chooses and says why. The
  link holds the session, the turn and the ref, never the amounts.

If Meko doesn't answer, the ways are compared without the family's lessons and the agent is told so. At
most 3 comparisons a turn, each at most 4 Meko calls.

The tool, its prompt (`prompts/bills.md`) and the brief's lessons are there only when they apply: a shared
datapack, a lesson kept, or a goal that waits for the debts. A household with none of these sends the same
requests as before, so its recordings replay unchanged.

## Every plan in a session

"Is our plan the best we can do?" and "what if there's no work for 6 months?" are the questions where a
model sounds surest and knows least: it would think of a plan or two, and a figure for each. So the
question goes to code. `try_every_plan` (`agents/every_plan.py`) tries every plan that fits in a sentence
(docs/data-model.md, T-1 to T-5) and hands the model what it may speak of. The model explains the choice,
and never makes one up:

- **What it is given:** today's plan, the soonest, the steadiest and the one between them when there is
  one. For each, the day, the interest, the bad months it comes up short in, how that differs from today's
  plan and how to follow it. Then how many of the plans beat today's on every count, and how much more a
  month today's plan would need to make the day the household set.
- **What it may ask for:** the bill and the pause a bad month brings, `usual` or a `said:` spec checked
  against the household's words. Nothing else about the plans is its to choose.
- **What it may say:** each plan is a ref to cite (`tried:E1-2`), and its numbers join the number check.
  A day or an amount for a plan nobody tried matches nothing, so the answer is sent back.
- **Its own splits, too.** A what-if of the turn that only moves the monthly amounts can be set beside the
  plans, as it is and with what a month leaves over going on (T-6). The model sees how many plain plans
  beat its idea before it offers it.

The plans the answer cites show as a table under it, labelled "Scenario, nothing saved", with a link that
opens the date screen's "Every plan tried" on the same bill and pause. The link holds the session, the turn
and the ref, never the amounts. At most 2 calls a turn. Nothing is written, and following a plain plan
isn't a button yet.

The tool and its prompt (`prompts/every_plan.md`) are there only for a household with a goal that waits.
Any other sends the same requests as before, so its recordings replay unchanged.

## House rules in a session

A rule an adult approved (docs/data-model.md, "House rules") holds for every plan, so an agent can't
forget it: code checks every split (`agents/house_rules.py`, H-9).

- **In the brief:** a section of their own, each rule with its date, who approved it and the words it came
  from, as data. An agent cites one as a fact.
- **While it tries splits:** a what-if that breaks a rule says so, and names the nearest split that keeps
  them all. For the orchestrator, code runs that split too, as a what-if to offer (`rule-W1`). A what-if
  that changes facts is a question, not a plan, so no rule is held against it.
- **When it answers:** an option that breaks a rule sends the answer back once, with the rule named and the
  split that keeps it. If it comes back the same, the option is shown marked "Breaks your house rule".
- **What the household says today comes first.** An option may set a rule aside when the answer quotes the
  words of this message that ask for it (`sets_aside`). Code checks that the words are in the message. The
  card then says "Sets aside your house rule", with the rule and the words. Whether the words really ask
  for that is the model's reading, so both are always shown and the choice stays the household's.

"Change it" says which rules the household's own amounts break, and never stops it from using them. The
prompt (`prompts/house_rules.md`), the notes and `sets_aside` are there only for a household with a rule.
Any other sends the same requests as before, so its recordings replay unchanged.

## A lesson that crosses

Two people's Kakos share one thing: a second Meko datapack that holds lesson documents and nothing else
(`KAKO_MEKO_SHARED_DATAPACK_ID`; the rules are in [data-model.md](data-model.md#lessons)). Neither can
read the other's database, plans, conversations or memories.

```mermaid
sequenceDiagram
  participant J as Jun's Kako
  participant S as Shared datapack
  participant C as Carlo's Kako
  J->>J: Jun tells it, approves it (V-09)
  J->>J: The engine tries it on the bill Jun really paid
  J->>S: Jun reads the document, says yes twice, code uploads it
  C->>S: Search the place's name before a bill
  S-->>C: The document, read back only if it is what Kako would write
  C->>C: Carlo approves it, the engine works it out on Carlo's own plan
  C->>S: It held (only if Carlo agrees to tell)
  J->>S: Jun withdraws it: a note first, then the document goes
  S-->>C: The note, at the next sync: the lesson stops counting
  C->>C: Every plan and decision that used it is named
```

- **A lesson is terms, not advice.** The share paid now, the payments, the rate and what the lender keeps
  are fields the engine runs. A document that arrives never tells an agent what to do: code reads its
  fields, and it is a way to pay beside the others, with its cost worked out on the reader's own facts.
- **What leaves is written by code** (`lessons/document.py`) from those fields and three short ones a person
  typed: the place, what to ask for, who shared it. A lesson that names a person or a thing of the household
  can't be offered (V-21). What the person said when they learned it, the bill it was tried on, and what it
  saved stay at home.
- **What arrives is read strictly.** Kako writes the document again from the fields it read and refuses it if
  the words differ. Search finds what reads alike and never says nothing fits, so code decides by place,
  kind of bill, withdrawn or not, and one version only.
- **Taking it back is safe to interrupt.** `sync_lessons` uploads the withdrawal before it deletes the
  document, one worker per household at a time, and each step is owed until its link says it is done.
- **What it doesn't protect against** is anyone who may write to the shared datapack: Meko decides who that
  is, and Kako doesn't sign documents. They could add a lesson, a result or a withdrawal. A lesson still
  needs a yes and is worked out by the engine, a result is a count of what people said, and a withdrawal
  only makes a lesson stop counting.

## How Kako uses each part of Meko

| Meko part | Kako's use | Where it shows |
| --- | --- | --- |
| Conversations | One per planning session, turns stored with `plan` and `reasoning` | Session history; dreaming's input |
| Decision traces | The conversation id is the trace id; every Meko call in the session is a span under it | "Open the trace on Meko Cloud" for each turn, on the plan screen and in "Show the working" (Meko Cloud's Observe for the demo) |
| Memory | One sentence per approved fact, decision and preference, with Kako's ids in its metadata; replaced facts rewritten in the past tense. Sentences name people and things in full ("Mara Villanueva's take-home pay…"), because Meko's search boosts named entities. Meko's own extracted memories are candidates for dreaming | Specialists' context; the timeline |
| Learning (promotion) | Dreaming reads Meko's Learnings and extracted memories, proposes, the household approves; a preference is promoted to collective memory, a decision record to shared knowledge | "Learned by dreaming from Session 3, approved by Mara on Oct 20, 2026" and "Shared with every agent in Meko" on the fact in the plan screen's why |
| Knowledge base | Synthetic statements (CSV), planning rules and Philippine reference documents (Markdown); in a datapack of its own, the lessons two people's Kakos share ("A lesson that crosses") | Cited excerpts in the why panel |
| Artifacts | Each plan report | Download on the plan screen |
| Postgres in the datapack (AMP) | The household's structured data, if the Phase 1 test passes; a scenario kept as an AMP branch (Should) | Architecture slide; what-if screen |
| Self-learning (Context Gaps) | Built (Phase 4, task 6), on Meko Cloud only (local Meko has no self-learning tools). `selflearning_query_log` lists `context_search` queries that came back Mid or Low (best score under 0.75); Kako keeps each shortfall of coverage as a `context_gap` with a question written by code; an adult ties the proposal that answers it (one that writes a fact); once that is approved and upkeep has written its memory, `selflearning_verify` replays the search, and the outcome and the score after are kept. Kako's brief uses `context_search`, which is the only search the log counts. Each replay counts as one search, so it goes through the call counter, at most 5 a run | "Kako would like to know" card (Phase 5); before and after scores on the metrics page |
| Metrics | Built (Phase 5, task 4). `datapack_metrics` (context size, how much `context_search` saves sending, relevance high, mid and low) read live by `GET /api/v1/metrics/meko`, in a conversation of its own made once per process; the tool takes no agent id. Shown next to Kako's own figures: each turn's tokens and cost, its brief against the whole context, and the number check | The metrics page |

What Meko does not do, and Kako adds (see [concept.md](concept.md#what-meko-already-does-and-what-kako-adds)):
Meko keeps both "₱100,000" and "₱120,000" as memories and returns both (tested); Kako decides which is
current, what it replaced and which plans and decisions depended on it.

## The session screen

The household plans in one screen shaped like the chat apps they already use, so there is nothing
new to learn about where things are:

- **Down the left**, the sessions, newest first, with their date and turn count, and "New session".
  Above them the screens by name only (Money, Plan, Timeline, Decisions, Metrics). The footer names the household and links the system check. The header holds Kako's mark and
  wordmark, the theme switch and, as in ChatGPT, a button that collapses the sidebar to a rail of
  icons (the mark, which opens it again, "New session", the screens, then System check,
  Documentation and the theme switch at the foot). The
  choice is kept on this device (`kako-sidebar`) and set before the first paint, like the theme. On
  a phone it is a drawer, and the same button closes it.
- **A new session** opens empty, as chat apps do: a greeting over the swirl art, the composer and a
  few starter questions any household could ask, on one line (a row that scrolls sideways on a
  phone). The first message starts the session (its title is
  that message) and is sent as its first turn.
- **The conversation**: each person's message on the right with who wrote it, then Kako's answer
  with no avatar or name over it, as in ChatGPT (Pim, Nov 25):
  the reply, any flagged figures, the options with the monthly amounts and their sources, the
  replan (what changed, old struck through, why, the decisions to revisit), how a conflict between
  specialists was resolved, the approval card, and "Show the working", closed by default like a chat
  app's "thinking". A bill it compared shows as the bill screen's table ("A bill in a session"),
  and the plans it speaks of as a table of their own ("Every plan in a session").
- **Before and after each option** (Phase 5a, item 5): each option's card says what it changes
  against today's plan ("Before and after": each debt paid off, the interest on every debt and the
  emergency fund at its target, today's value struck through, then the option's, with the change in
  words: emerald when it is better for the household, rose when worse, muted when
  the same). Under the options, "Compare the options" sets today's plan and every option side by
  side, and each card's "See month by month" opens that option's months: each debt's amortization
  table with today's plan's balance beside every month and the month a paid-off debt's payment
  rolls in marked, and the emergency fund climbing to its target. Every value and change is the
  engine's (docs/data-model.md, "Before and after an option", C-1 to C-3), read from
  `GET /plans/{id}/compare`; an older turn whose snapshot can't be taken again says so plainly.
- **The options beside every plan code can try** (Phase 5c, task 7): under the comparison, today's plan
  and each option with the day all of it is done, the interest, the bad months it comes up short in, and
  how many of about a hundred plain plans beat it on every count, read from `GET /plans/{id}/tried`
  (docs/data-model.md, T-6). An option that leaves money with no job says how much, and shows a second
  row with the one sentence that gives it one. Kako's own options can come out worse than a plain plan,
  and the screen says so.
- **Accept this option.** Each option of a proposed plan has the button. It asks one thing, "Why this
  one?", and accepts as the adult chosen in the composer; a child can't. The card then says
  "Accepted", who by, from when, and their words, and the other options lose the button. When the
  sentence of T-6 would make the option better on every count, the form offers it as a box to tick, with
  what it changes ("9 months sooner, ₱21,331.43 less interest"). The box starts unticked, because it is
  the household's to say. A refusal
  says why in plain words (the figures have changed: ask Kako to plan again).
- **Change it.** Beside that button. The option's amounts become boxes; under them, what Kako's version
  and theirs each reach, worked out as they type; then "Why did you change it?". Once saved, the card says
  "Accepted with changes", with their amounts and their words, under Kako's own.
- **Approval cards inline.** A change the household stated waits on a gold card with the value it
  replaces struck through, who said it and their words. Approve or reject acts as the adult chosen
  in the composer; a child can't. Once decided it turns emerald ("Current") or rose ("Rejected"). A no
  asks "Why not?", which may stay empty; what they say is kept with it (`proposal.rejected_because`)
  and shown under it, here and on the Noticed screen.
- **The agents' steps** ("Show the working"): every tool call in order, a specialist's steps nested
  under the orchestrator's ask, each what-if split, what was sent back or refused and why, what each
  specialist proposed, and the turn's model calls, tokens, cost and Meko trace. While a turn runs,
  the steps appear as they are logged.
- **A long turn outlasts its connection.** A turn on live models can run a minute or more. The web
  app's pass-through to the backend waits up to 5 minutes (`experimental.proxyTimeout` in
  `next.config.ts`; Next.js gives up after 30 seconds by default and answers 500). If the request
  still ends with no answer (the connection dropped, or something between answered 500 or 504),
  the screen reads the session again before it says the turn failed: a turn kept since it was
  sent, with the same words, is shown as answered, one still running is waited for, and only then
  is the error shown (`web/src/lib/turns.ts`). "Try again" never sends a turn that was kept.
- **A turn Kako stopped on** ("Turns that survive a crash"). While the backend is away the working says
  "Kako isn't answering right now, when it is back it goes on from where it was", keeps the steps it had,
  and waits. A turn that can be finished shows on a gold card: why it stopped, how many finished model
  calls won't be made again, and "Finish this answer". It is there after a reload and on another device,
  and sending a new message leaves it. An answer that was finished this way says so in its cost line.
- **The composer**: Enter sends, Shift+Enter starts a new line, "Writing as" picks Mara, Jun or Lia,
  and nothing under it (Pim, Nov 25): "Synthetic data. Not financial advice." sits at the foot of
  the money, plan, timeline, decisions and metrics screens and on the system check, and the
  documentation's guardrails page says it in full; the chat screens leave it out.

Each turn is kept as the household saw it (`session_turn`, the answer exactly as the API returned
it), written by the same code path for the API, `kako ask` and demo mode, so every turn shows on
the screen whatever ran it. The screen reads `GET /sessions/{id}/turns` (the kept turns with their
steps, and the running turn's steps so far) and polls it only while a turn runs. Every screen has
loading, empty and error states, with a way to try again. The look follows the tokens in
[look-and-feel.md](look-and-feel.md): dark by default with a light theme, one meaning per colour.

## The plan screen

`/plans` opens the household's newest plan and `/plans/{id}` any version, with a picker for the
others. "Plan" in the sidebar leads there, and every answer that made a plan links to it ("Plan v2:
why, down to the facts, and the number check"). It answers "why this advice?" and "why is this
different from before?" from the rows, never from a model:

- **The top bar**: the version, its status (gold "Proposed", emerald "Current" once a decision
  accepts it, muted "Replaced"), the household date it plans from, and the version picker.
- **The plan**: the session that proposed it (linked) and who asked, then Kako's reply as the
  household read it.
- **What changed** (orange border), against the household's previous plan version or, for the first
  plan, the decision the household last made, with that run recomputed as Kako knew it then
  (F-DIFF-1): the figures that moved, the headline ones first and the rest under "more", the old
  value struck through; the facts behind them, each labelled (replaced, corrected, new, ended, the
  plan's amount) with the day it took effect; and the decisions to revisit with the facts they
  rested on. With nothing earlier to compare, it says so.
- **Each option**: its monthly amounts, the same "Before and after" as the session screen and its
  specialists, then "Why", open on the recommended option.
  The figures it cites, each with its value, the option's what-if amounts and "How it's worked
  out": the formula in words with its id from [data-model.md](data-model.md#calculations), the
  figures it was built from (each openable the same way) and the facts it read. The facts it cites,
  each with where it came from and who approved it ("From a statement, approved by Jun on Nov 16,
  2026", "Learned by dreaming from Session 3, approved by Mara on Oct 20, 2026"), the value it
  replaced struck through, and a violet chip once it is shared with every agent in Meko. The
  decisions it rests on with the options not chosen; what Meko gave (memories and knowledge-base
  excerpts, violet) and the fact each is kept for; the household's own words. And the number check:
  each number in the option's texts and what it matched, or that it matched nothing and was
  flagged. The check proves each number is one the engine, a fact, the option's amount or the
  household's words produced, not that the sentence uses it rightly, and the screen says so.
- **Compare the options, month by month, and beside every plan code can try**: under the options, as on
  the session screen.
- **How Kako weighed the specialists**: a reconciliation's conflict, the splits tried and the
  option rejected.
- **The turn that proposed it**: who asked and their words, the turn's Meko calls (tool, agent,
  results, milliseconds) and the link to its trace in Meko Cloud's Observe hub when it ran there.
  On local Meko it says the turn was kept in Meko; with Meko off, that it was kept only in Kako.
  "Show the working in the session" opens the agents' steps.

The words are written by code (`planning/why.py`: formulas, names, the number check's matches,
what changed) from the rows `db/plan_read.py` reads, only the household's. The screen has loading,
empty ("No plan yet"), error (try again) and missing ("No such plan") states. A
proposed plan's options have "Accept this option" and "Change it", as on the session screen. Plan reports
(Meko artifacts) are not built yet.

## The timeline and decisions screens

The storyboard's "The household" scene: the Villanuevas, their three past sessions, the old salary
closed and replaced, and the September decision with the option they turned down. Both screens are
in the sidebar under "Plan", read the household's rows only, and show them as Kako holds them;
nothing on them is changed from here.

`/timeline` opens with its title at the top left and its two views as chips under it, "What
happened" and "Each thing" (Pim, Nov 25, after Claude's Artifacts and Scheduled tasks pages). Each
view shows one line per item first; an item's details open in a sheet (from the right,
or from the bottom on a phone; Escape, the close button or a click outside closes it).

- **What happened**, newest first, by month, one line each: an icon for its kind, a headline ("Mara
  got a new job") and under it the day, the kind, and who approved it or decided ("Dec 1, 2026 ·
  New job · Approved by Mara"), with "To revisit" or "Coming" beside it when it applies. Opened, an
  event shows everything about it, each on the day it took effect: Kako's start with the household's
  figures; each life event (orange) with the facts it changed, the old value struck through; each
  batch of new or replaced facts (a statement's three balances are one event, so are the plan's
  amounts a month, what was told in a session and what dreaming learned, violet once shared in
  Meko); each correction (rose) with what was wrong, what is back and why; each decision with what
  it chose and, gold, "To revisit" when a fact it rests on has changed since; each plan version and
  each session with turns, linked. Within a day the life event comes first and its facts are not
  listed again. An event after the household's date sits apart, "Ahead of the household's date":
  told on Nov 20, Mara's new job is approved and true from Dec 1.
- **Each thing**: one line each, grouped by kind (the household itself, then every income, expense, debt,
  account and goal), each with its name, what it holds now (its first value: a salary's pay, a
  debt's balance), when it last changed, and "Changes Dec 1, 2026" or "Corrected" when they apply.
  Opened, a thing shows each attribute's values newest first, each with its window ("Mar 1, 2026 until Dec 1, 2026", the
  second day the first it no longer holds), where it came from and who approved it, when it was
  shared in Meko, and its state on the household's date: current (emerald), coming (orange), past,
  or corrected (rose, struck through, with the reason).

`/decisions` is a bookshelf (Pim, Nov 25): every decision a book, newest first, under the title
and four chips (All, To revisit, In force, Revised, each with its count; Revised takes in reversed
ones). A cover carries the question, who decided as its author ("by Jun"), the session and day, its
standing when it is no longer in force, and a gold ribbon when it is to be revisited; its colour and
pattern stand for the session it was made in and mean nothing else. Under the shelf, a pattern
across it is counted in code from each chosen option's tags ("All 3 of 3 decisions chose the option
that keeps cash on hand, never the one that pays debt off faster"), shown only when two or more
share one. Opening a book (`/decisions?book=<id>`, a link the timeline uses too) shows its cover
beside its page, with three bookmarks on one row as tabs:

- **The decision**: what was chosen (no option letter), what it leans to, the reasoning when the
  household's own words don't already say it, and their words; under "What was turned down", each
  option not chosen, greyed, with what it leans to and why not. Its standing, the decision that
  replaced it and the plan it accepted are linked when they apply.
- **To revisit** (`&mark=revisit`): each fact it rests on that has changed since, before struck
  through and after, from when; or that nothing has. A decision still in force uses everything Kako
  knows now, so a new salary approved on Nov 20 for Dec 1 already marks the three decisions of
  Sessions 1 to 3.
- **Rests on N facts** (`&mark=facts`): the facts Kako held when it was decided, grouped by kind
  (income, debts, spending, savings, goals, the house rules), each thing with its values, the moved
  one struck through with what holds now. Balances, savings and the plan's own amounts are never
  among what a decision rests on, so the plan working doesn't mark anything.

The words are written by code: `planning/timeline.py` (the events, the things, each value's state)
and `decisions/revisit.py` (what moved under a decision), both pure, from the rows
`db/history_read.py` reads; where a fact came from is `db/provenance.py`, shared with the plan
screen. The API is `GET /timeline` and `GET /decisions`. Both screens have loading, empty and error
states.

## The noticed screen

`/noticed` ("What Kako noticed", in the sidebar with a gold count of what waits) is where an adult
answers dreaming without the command line. It shows what dreaming proposed, and the sharing that
follows from it; the changes a turn proposed stay in their conversation, on the approval card.

- **Waiting for your yes**: a card each, house rules first and sharing last. A card says it in one
  sentence, with the household's own words behind it, the earliest first: who said each, in which
  session, and a link to the decision or the session. "Deciding as" picks the adult, the same person
  as "Writing as" in a session. A yes writes exactly what the proposal names; a no writes nothing.
- **Sharing** with every agent asks twice, because it can't be undone: "Share it", then "Yes, share it
  for good" (`confirm_promotion`). It is offered as soon as a habit or a preference is approved.
- **A lesson for the family** ([A lesson that crosses](#a-lesson-that-crosses)) shows the page that would
  leave, word for word, before the second yes. It goes to the family's shared datapack and can be taken
  back, so the card says that and not "every agent".
- **A habit that may be over** shows the habit with the later choices that went against it: "Yes, it's
  over" or "No, keep it".
- **A house rule** shows the rule in one sentence, all the household said when it changed the plan, and what
  keeping it would change in the plan Kako proposed: when everything is done, the interest, and the bad months
  that empty the savings (`GET /proposals/{id}/price`, worked out by code when the card is shown), with where
  the amount comes from. One that takes the place of a rule in force says both amounts. **A house rule that may be
  over** shows the change that broke it, with the same two answers as a habit.
- **Already decided**: what was kept, ended, turned down or shared, by whom and when.

It reads `GET /proposals`, where each decision or turn quoted as evidence names its session, and
decides through the same approve and reject routes as the approval card. The words are in
`web/src/lib/noticed.ts`.

## The metrics screen

What the judges asked to see measured, on one screen in the sidebar after Plan, Timeline and Decisions (`/metrics`). Every
figure is worked out in code from stored rows and saved results; the screen only names and formats
them. Six parts, top to bottom:

- **Each turn:** model calls, tokens, cost and seconds per turn, average and worst case (the worst
  turn named and linked), for the household's own sessions, the test set with specialists and the
  single-agent baseline. Seconds are model time as the turn ran it: the orchestrator's calls one
  after another, and between them each round of specialists counted at its slowest agent. A
  replayed turn keeps its recording's cost and seconds, and the screen says how many were replayed.
- **The brief against the whole context:** the brief each agent of a turn is sent (estimated high,
  against `KAKO_BRIEF_TOKEN_BUDGET`) set against Meko's `datapack_metrics`: the datapack's context
  size, how much `context_search` saves sending, and how relevant its results are. Meko's part is
  read live and fails on its own, with the rest of the screen shown.
- **Every number checked:** V-10's pass rate over the texts the household read, and how many first
  tries were sent back with the numbers named.
- **Specialists against one agent:** the agent test set's two architectures from
  `data/test-set/results/`, each with its run date and how it ran (recorded on Foundry or replayed).
- **Do the habits Kako finds help?** Three tests, each scored in code and each read on its own, so one
  that can't be read hides nothing else:
  1. *Does it find real habits?* The habit set's held-back half (`data/dreaming/habits.toml`): hidden
     habits found, and habits proposed on households whose choices only look like one.
  2. *Does a habit help advise the family?* The next-choice test (`data/dreaming/next-choices.toml`): two
     later choices of each of ten households are hidden, one where its habit applies and one where it
     doesn't. The same question goes to the model knowing nothing about the household, knowing all its past
     choices, and knowing only the habit Kako found. The score is how often it recommends what the
     household went on to choose, beside how much each had to read.
  3. *Does it change the advice in the demo?* Session 4 replayed for the household that approved the habit
     and for one that never learned it, with what each recommends.
- **Do families correct Kako less?** The full test of learning from being corrected
  (`data/dreaming/families.toml`, `kako dream families`): twelve made-up families decide four more months each,
  advised knowing nothing, reading every plan they changed and why, or keeping the rules they said yes to.
  Columns show how many had to correct the plan in each month, a full one being all twelve, with the pass marks
  met or missed. A second panel is the second test (`families-2.toml`, `--set 2`): twelve others, each with
  three changed plans behind them, advised from those alone or with the approved rules as well, as the
  app's agents are.
- **What Kako learned, measured:** the demo habit's effect in the test set (the four questions
  whose answer should cite it, scored with the preference and without it, and again leaving out the
  check that names it, question by question), dreaming's labelled set and its runs, and Context
  Gaps' scores before and after each replayed search (Meko Cloud only, so locally none yet).
- **Meko calls left:** each Free-tier allowance, what `meko_call` has counted and what is left.

The API is `GET /metrics` and `GET /metrics/meko`. Each part has its own empty state and a saved
result that can't be read is reported in its place; the screen has loading and error states.

## The money screen

Where the household's money stands on its date, the first screen in the sidebar (`/money`), so a
household that doesn't read plans and sessions can still see everything at once, like the tabs of
a household's own budget spreadsheet (Phase 5a, item 4, approved Nov 25). Every number is worked
out in code (docs/data-model.md, "The money screen", M-1 to M-7, beside the figures); the screen
only lays it out. Five views as chips, the chosen one in the address (`?view=plan`):

- **Overview:** four headline numbers (total salary, free after expenses, months of emergency
  cover, net worth), where each peso of the pay goes as a donut with its legend (each part's amount
  and share in words, so the colour never stands alone), the next milestones, and what is coming
  up: 13th-month pay and the decisions in force with how many to revisit. Once the household has said
  that what a month leaves over goes on, a line under the milestones gives the day all of it is done.
- **Monthly plan:** the month line by line (line, a month, what is left after it, what changed),
  ending with what is left unplanned; the plan before its last change beside it, one at a time.
- **Debts:** each debt with its balance and statement date, its rate, what is paid a month (minimum
  and extra), when it is paid off and the interest still to pay, then an amortization table:
  month, payment, interest, principal and balance left, the month a paid-off debt's payment rolls
  in marked with where it came from, a year shown until "Show all", and the totals.
- **Big moments:** 13th-month pay, changes that take effect later, every milestone, and the
  decisions in force, each linked to its book on the decisions shelf.
- **Net worth:** today's net worth, what the household owns and owes line by line with each one's
  date, and the milestones ahead. No projection yet.

The API is `GET /money`, read-only, the household's rows only. On a phone the tables scroll
sideways with their first column kept in place. Year-end projections, a one-off what-if (such as
a bonus) and paydays are later items.

## The date screen

When a household has a goal that waits (a mother coming home for good), its whole plan has one answer:
a day. The date screen (`/date`, first in the sidebar, there only for such a household) shows that day
and why it isn't another (docs/data-model.md, "What moved the date", D-1 to D-5). It has two views, in the
address (`?view=plans`). **The day**, from the top:

- **Two dates side by side:** the one on the numbers the family told Kako, and the one on its real
  months, with the range the better and the worse half of those months give, how far each is from the
  day the family set, and how much more a month would keep it. Until someone says yes the second changes
  nothing, and the screen says so with a link to the Noticed screen.
- **What it waits for:** every debt paid, the emergency fund full, enough coming in afterwards, each with
  the month it holds from.
- **Every time the date moved:** a row for each day the family told Kako something, the day it gave
  then as a dot on one line of months, and what moved it. Each reason is tried on its own.
- **What the real months would change:** each number told beside its average, and how far it alone moves
  the date.
- **The road there:** what is owed and saved, as each statement said, as the plan has it from here,
  and what the first plan had for the debts. The same months are a table under it.

**Every plan tried** (docs/data-model.md, T-1 to T-5) sets today's plan beside every plan that fits in a
sentence:

- **What to try:** the bill nobody planned and how long the largest pay stops. Another amount tries every
  plan again, in about a second.
- **Today's plan, and the best of the rest:** how many of the bad months each comes up short in, the day,
  the interest, what it would change against today's plan, and how to follow it. When any plain plan beats
  today's on every count, the screen says how many do.
- **If it went wrong that month:** a square for each month the bill could come or the pay could stop,
  crossed where the savings run out, and the month from which each plan holds.
- **All of them:** each plan as a dot by its interest and its bad months, today's marked, with the same as a
  table under it.

It counts the bad months tried and says nothing about how likely one is. Following a plain plan isn't a
button yet: the household's plan is a set of monthly amounts, and a rule such as "keep ₱100,000 first" is
not one of them. An answer in a session that tried every plan opens this view on the same bill and pause.

The APIs are `GET /date` and `GET /every-plan` (`bill`, `without`), read-only, the household's rows only, no
model asked. `db/goal_date_read.py` adds whether the household has been asked about its real months, and what
it said; `db/tried_read.py` tries the plans on a thread of its own, so that nothing else waits for it.

## The bill screen

A bill that can't wait is where a household can lose the most in one afternoon, so it has a screen of its
own (`/bill`, "A bill" in the sidebar; docs/data-model.md, "Ways to pay a bill" and "Lessons"). Two views:

- **Ways to pay.** The bill (how much, when, what for, where) and the terms the household was offered, up
  to four, typed as a person says them: paid now (a share or an amount), monthly payments, added a month,
  kept by the lender. An answer in a session that compared a bill opens it here as it was asked.
  Kako adds paying all of it now, and what the household's lessons for that place say to ask for. Each
  way is a row: what it asks for now and a month, what it costs over the bill, and the day the goal that
  waits is reached as a dot on one line of months, with the day the family set and the day with no bill
  beside it. "Costs least" and "Soonest" are marked and nothing else: Kako doesn't choose. When the goal is
  reached before the bill's day the screen says so, and compares only what each way costs. **Choose** asks
  an adult why, and keeps the decision (W-4). "Try an example" fills in a made-up hospital bill due
  40 days from the household's date, for someone who has none.
- **Lessons.** What the household learned and what others shared: the terms, how it went at the desk, what
  rests on it, and what can happen to it: it worked, it didn't, try it on a bill already paid, take it
  back. Keeping something new asks for the terms and for the person's own words with the numbers in them.
  A lesson that would have beaten a bill really paid is offered to the family on the Noticed screen, with
  the page that would leave shown word for word, and two yeses.

"See what they learned", under the ways, searches the family's shared datapack for the place; it is a
button and not automatic, because each look costs a few Meko calls. Nothing found is kept until an adult
says so. The API is `POST /bill` (a look: it saves nothing, and is a POST only so that a hospital's name isn't
in an address a browser keeps), `POST /bill/choose`, and `/lessons` with `find`, `keep`, `check` and, for one
lesson, `test`, `went` and `withdraw`. No model is asked. With no shared datapack set, everything but
finding and sharing works.

## The documentation screen

How Kako works and how it uses every part of Meko's context, written for a judge or a new member of
the household, inside the app (`/docs`, Phase 5a, item 7, approved Nov 25). It opens from the
household menu: the sidebar's footer (the household's name and date) is a button whose menu holds
System check, Documentation and the household's people. Three groups of pages, in the style of
Meko's own docs:

- **Start here:** how Kako uses Meko (the first page), the Villanuevas' story from Aug 15 to Dec 1,
  and the one rule (the engine calculates, the agents explain and propose, the household decides).
- **Meko in Kako:** the sections of the first page, one per part of Meko's context: the datapack
  and its isolation, conversations, decision traces, memory, learning and promotion, the knowledge
  base, self-learning, artifacts, Postgres in the datapack, sharing and collaboration, metrics, and
  where Kako keeps what, ending with the story told through Meko. A section not fully built says so
  beside its title ("in part", "planned"), and every section says what Kako does with that
  part, the moment in the household's story where it shows, and links to the screens that show it. A
  part not yet built is a dashed placeholder that says what it will be.
- **Under the hood:** the engine, the agents, dreaming and the guardrails.

The pages are data (`web/src/lib/docs/`): sections of blocks (text, lists, tables, steps, a
timeline, the datapack's parts, a flow, "in the story" and note callouts, placeholders). The same
data draws the screen and "Copy page as Markdown", and a test holds every internal link to a page,
section or screen that exists. Every figure on a page is one the demo's files or the engine give.
The first page says live whether Meko is reachable on this machine, off (`KAKO_MEKO_OFF`) or
unreachable, from `/api/v1/health`. On a wide screen the page has its menu on the left and "On this
page" on the right, following the section being read; on a phone both fold into a "Pages" button.
No API of its own.

## Components

| Component | Where | What it does |
| --- | --- | --- |
| Web app | `web/` | Next.js App Router, TypeScript strict, Tailwind and Lucide icons (shadcn/ui once its registry is reachable). Rewrites `/api/v1/*` to the backend. Never sees database rows, only response schemas. Until there is sign-in it listens on loopback only and refuses any Host but `localhost`, `127.0.0.1` or `[::1]` (`src/proxy.ts`): the rewrite reaches the backend with the backend's own Host, so without this a rebound name could reach the backend through the web app. Only the pictures in `public/` (the swirl art, the mark) are served on any Host, each by its exact path (a list in `src/lib/hosts.ts`, held to the folder by its test): Next.js's image optimizer reads it with a request of its own that carries no Host, and the files are the public repo's own. Laid out like the chat apps people already know (ChatGPT, Claude, Gemini): the sessions down the left (a drawer on a phone), the conversation in the middle, the composer at the bottom with who is writing in it. Built: the session screen (Phase 5, task 1), the plan screen (task 2), the timeline and decisions screens (task 3), the metrics screen (task 4), the money screen (Phase 5a, item 4), the documentation screen (item 7) and the date screen (Phase 5c, task 5), see their sections above |
| API | `backend/src/kako/api/` | FastAPI routes under `/api/v1`: sessions and turns (built: `GET /sessions`, `POST /sessions`, `GET /sessions/{id}`, `GET /sessions/{id}/turns`, `POST /sessions/{id}/turns`, `POST /sessions/{id}/turns/{seed}/finish`, `GET /sessions/{id}/trace`; one turn at a time; until there is sign-in, `kako api` listens on loopback only and the app refuses any other Host header, which stops DNS rebinding), proposals and approvals (built: `GET /proposals`, `POST /proposals/approve`, `POST /proposals/reject`, JSON only, the deciding adult named in the request until there is sign-in), the household and its people (built: `GET /household`, adults first), Context Gaps (built: `GET /gaps`, `POST /gaps/sync`, `POST /gaps/{id}/answer`, `POST /gaps/{id}/dismiss`, JSON only), plans and their why (built: `GET /plans`, newest version first, and `GET /plans/{id}`: the options, each one's why down to the facts with where each came from, the number check's matches, the turn's Meko calls and trace link, and what changed against the last plan or decision, with the decisions to revisit; `GET /plans/{id}/compare`: each option beside today's plan, the turn's own snapshot taken again, with what each reaches, what it changes and its months one by one, 409 when that snapshot can't be taken again exactly; `GET /plans/{id}/tried`: the same options beside every plan code can try, T-6, 409 the same way or when there is nothing to try; read-only, the household's rows only), the timeline and decisions (built: `GET /timeline`, what happened newest first with who approved or decided each and each thing's values over time with their windows and states, and `GET /decisions`, every decision with its options, the facts it rests on (each with what it is about: its thing, kind and words) and what to revisit; read-only, the household's rows only), metrics (built: `GET /metrics`, every figure worked out in code from stored rows and saved results, a saved result that can't be read reported on its own; `GET /metrics/meko`, Meko's `datapack_metrics` with the brief against it; read-only, the household's rows only), the money screen (built: `GET /money`, where the money stands on the household's date: M-1 to M-7 with the headline figures, 13th-month pay, changes ahead and the decisions in force; read-only, the household's rows only), the date screen (built: `GET /date`, the day a goal that waits is reached, D-1 to D-5; `GET /every-plan`, every plan code can try beside today's, T-1 to T-5; read-only, the household's rows only), the bill screen (built: `POST /bill`, one bill each way it can be paid, W-1 to W-3, saving nothing; `POST /bill/choose`, the way an adult chose as a decision, W-4; `GET /lessons` with what happened to each and what rests on it, `POST /lessons`, `/lessons/find`, `/lessons/keep`, `/lessons/check`, and for one lesson `/test`, `/went` and `/withdraw`; JSON only, the deciding adult named in the request), what-ifs |
| Engine | `backend/src/kako/engine/` | Pure functions from a snapshot (and optional hypothetical allocations or overrides) to figures, each citing the facts and figures it read, the household month by month to the month a goal that waits is reached (`path.py`), what moved that month (`looks.py`), every plan that fits in a sentence tried through every bad month (`tried.py`), and the diff between two runs (F-DIFF-1, with the decisions to revisit). No database, network, clock or randomness; `tests/test_purity.py` enforces it |
| Fact store | `backend/src/kako/facts/` (pure rules) and `backend/src/kako/db/fact_store.py` (the writes) | The attribute catalog, snapshots (`on`, `known_at`), the validation rules, replace and retract, what an event touches |
| Planning | `backend/src/kako/planning/` | Plans, recommendations and sources, reconciliation rules (`reconcile.py`, pure like the engine), diff, what-ifs |
| Decisions | `backend/src/kako/decisions/` (pure) and `backend/src/kako/db/proposal_store.py` (the writes) | The fixed list of option tags, the facts a decision rests on (`assumptions.py`), which side of a preference each option takes (`sides.py`), accepting an option of a plan (`db/accept_store.py`), and decision records written on approval with their options and assumptions; "to revisit" is F-DIFF-1 |
| Agents | `backend/src/kako/agents/` | `model_manager.py` (the only module that imports a model SDK: the Anthropic SDK for Claude, with Kako's own key, or the OpenAI SDK against Azure AI Foundry, signed in with Entra ID), the tool loop with its bounds and the step log, recorded responses, orchestrator, the four specialists, brief builder, tools, number check, prompts; what an unfinished turn has been told (`journal.py`, `remembered.py`, kept by `db/turn_journal.py`) and finishing it (`pick_up.py`, `kako turns`) |
| Dreaming | `backend/src/kako/dreaming/` | The job (`job.py`), extraction (`extract.py`), the claims and the checks and classification in code (`claims.py`, `classify.py`, pure), proposals; habits (`habits.py`, `seek.py`, `habit_store.py`) and promotion (`promotion.py`) |
| Meko upkeep | `backend/src/kako/upkeep/` | Kako's own memory of each fact: the sentence (`sentences.py`) and the steps owed (`plan.py`), both pure; carrying them out as `kako:upkeep` (`sync.py`: after every approval, at the end of demo mode, `kako meko sync`); sharing what was approved for it, a promoted preference or a decision record (`promote.py`, `records.py`); V-13 (`check.py`, `kako meko check`) |
| Lessons | `backend/src/kako/lessons/` and `backend/src/kako/db/lesson_store.py` (the writes) | A rule one person found and another can use: the lesson and V-21 (`model.py`), the documents that cross (`document.py`) and what happened to a lesson since (`kept.py`), all pure; finding, sharing, telling a result and withdrawing through the shared datapack (`share.py`, as `kako:lessons`); `kako lessons` (`commands.py`) |
| Context Gaps | `backend/src/kako/gaps/` | Which weak searches to ask about and the question (`questions.py`, pure); collecting them from Meko's search log, tying an answer, dismissing, and replaying the search once the answer is in Meko (`store.py`); `kako gaps`, `/api/v1/gaps` |
| Meko adapter | `backend/src/kako/meko/` | One interface for every Meko call, an MCP client implementation, an in-memory fake for unit tests, the call counter and quota guard |
| Database | `backend/src/kako/db/` | SQLAlchemy 2 async models, repositories, Alembic migrations |
| Settings | `backend/src/kako/settings.py` | `pydantic-settings`: database URL, Meko URL and key, the model provider, Claude's key and efforts, the Foundry endpoint, model and deployment names and their prices, budgets, demo mode |
| Demo data | `data/demo-household/`, `backend/src/kako/demo/` | The synthetic household as files (the seed, the approved changes, statements, documents; session scripts later), read and checked by `demo/files.py` and loaded through the fact store by `demo/load.py` (`kako demo load`). `data/homecoming/family/` is a second household, with six real months, for a database of its own (`--data`) |

The backend is organised by domain, with `core → domain → infrastructure`: the engine and fact rules
never import the database, Meko or the model SDK.

## Agents

| Agent | Job | Tools | Writes |
| --- | --- | --- | --- |
| Orchestrator | Reads the conversation and the brief, picks the kind of answer, answers it (asking the specialists only for a plan), resolves conflicts, proposes facts and events the household stated | The four specialists, `get_figures`, `get_facts`, `get_decisions`, `read_turns` (earlier turns in full), `get_history`, `get_figures_on`, `read_document`, `calculate`, `run_what_if` (with changes and new items), `propose_change` (a life event and the facts it changes), `compare_ways_to_pay` and `try_every_plan` (where they apply: "A bill in a session", "Every plan in a session") | Pending proposals only |
| Budget | Spending against income; where the surplus comes from | Read tools, `run_what_if` | Nothing |
| Debt | Payoff order and extra payments, respecting preferences | Read tools, `run_what_if` | Nothing |
| Savings | Emergency runway and target | Read tools, `run_what_if` | Nothing |
| Goals | Goal dates, required contributions, trade-offs | Read tools, `run_what_if` | Nothing |
| Dreaming | Extracts claims from a finished session's turns | `submit_claims` only (structured output) | Pending proposals, through code |

Bounds: at most 4 specialist calls per turn, at most 4 tool calls per specialist, one extra Meko search
per specialist, at most 3 what-if splits per conflict, a token budget per turn, and a daily spend cap in
settings. Deployment names live in settings only; the orchestrator and dreaming use the stronger
deployment and the specialists a faster one, confirmed in Phase 3 by the agent test set.

**Why four specialists and not one agent.** Each specialist gets its own role and scope on the shared
brief, its own rules from the knowledge base and its own what-ifs. The agent test set (22 questions,
`data/test-set/questions.toml`, scored in code) ran against each architecture on Nov 24, 2026, with
the same tools, checks and deployments (the single agent on the stronger one), and again the same day
once the demo story held three decisions and the learned preference (tuning log entry 12):

| | Four specialists and the orchestrator | One agent alone (`agents/single.py`) |
| --- | --- | --- |
| Score, first run (entry 8) | 98.1% (99 of 102 checks) | 93.9% (93 of 102 checks) |
| Score, now (entry 12) | 93.3% (95 of 102 checks) | 90.7% (90 of 102 checks) |
| Model calls, now | 109 | 41 |
| Tokens, now | 648,722 | 264,921 |
| Cost of the run, now | US$0.62 | US$0.49 |

The specialists score higher in both runs, by a small margin: one run each, and a question either way
moves a score about 4.5 points. Neither stated a number the engine didn't give. The gap is in what a
household can check: both times the single agent answered two "what if we put ₱X in" questions (q06,
q17) in prose with no option to choose or trace, while the specialists turned each into a what-if with
its figures cited; their misses are figures left out of a reply. The single agent is cheaper (about a
third of the calls). Kako keeps the specialists, for the traceable options and because each area's
rules stay in its own prompt as the knowledge base grows; the margin is small, so the README reports
both scores as they are, and the baseline is run again when a prompt changes (`kako test-set
--architecture single`). Details in `docs/tuning-log.md` entries 8 and 12; results in
`data/test-set/results/`.

**Prompts and context.** Every specialist's system prompt starts with the same two parts, the shared
rules and the turn's brief, so the provider's prompt cache serves them to every specialist of the
turn; each specialist's slice is its role and scope, which come last
(`backend/src/kako/agents/prompts/`). The orchestrator's system prompt is the shared rules and its role
alone, then the conversation, then the brief and the new message (see "The conversation"). Each
prompt is short and sectioned: the role, the one rule (the engine
calculates, agents explain and propose, the household decides), a glossary of figure keys, the tool
contract and one worked example. Stable parts come first so prompt caching applies. Conversation text,
memories and documents are wrapped as data, never as instructions.

### Prompt versions

The prompts (`common`, `orchestrator`, `budget`, `debt`, `savings`, `goals`, `single`, `bills`,
`every_plan`, `dreaming`, `habit_finder`, `habit_checker`, `next_choice`, `change_reader`, `plan_adviser`,
and `change_reader_first`, the reader as it was when the full test first ran) load through one module, `agents/prompt_registry.py`, which gives each its version: where it came from (`repo`) and the SHA-256 of its text as loaded. A system message is a `SystemPrompt`, its
text and the versions it was built from (the shared rules, the role and, where they apply, the rules for a
bill). The versions travel with the
request but are never sent and stay out of its digest (the text already is), so every model call logs
them in `llm_call.prompts` and every turn kept in Meko names the turn's prompts in its metadata
(`kako_prompts`, by name). A recommendation can then be traced to its figures and facts, its Meko turn
and the exact prompt texts behind it, and a tuning-log entry can name the versions it compared.

The repo stays the record: a prompt change is a PR, and a recording replays only against the text it
was made with, so `kako demo run` replays the same with no other service. Langfuse Prompt Management
(versions and labels such as `production`, read live with a cache and the repo file as the fallback)
is planned as a second step, opt-in by setting, with `source` then saying which one served the call.

## Where data lives

| | Development and tests | Demo |
| --- | --- | --- |
| Meko | Local Meko (`MEKO_MCP_URL=http://127.0.0.1:7777/mcp`); in CI, the same release installed from GitHub | Meko Cloud, one datapack for the demo household |
| Postgres | Local Postgres in cloud sessions and a CI service, a fresh database per test run | AMP in the demo datapack if the Phase 1 test passes; otherwise a free managed Postgres (Neon) |
| Model | Claude on Anthropic's API (Opus 5.5 and Haiku 5.5), with a Console spend limit; unit tests use a scripted model and a fake API | Claude (the demo replays recordings) |
| Backend and web | Cloud sessions and CI | The laptop, natively on Windows (`uvicorn` and `next dev`, no Docker or WSL): the video is recorded locally against Meko Cloud, cloud Postgres and Claude. No hosted app (Pim, Nov 17) |

**Demo mode** (for judges, Pim, Nov 17). One command starts Kako against local Meko and a local
database with the demo household, and the model manager replays **recorded model responses** instead of
calling a model, so no key or Azure account is needed. It tells the story in time order (`Story`): what
happened between the sessions is loaded up to each one, so a session finds the household as it was that
day; then the session is replayed, its option accepted in the household's words by the same code as
the app's button, and it is dreamed over. It replays the scripted sessions only; asking
new questions needs live mode with a Claude key (`KAKO_ANTHROPIC_API_KEY`). The README says both plainly and gives setup steps
for each. Between sessions it also plays what dreaming learns in the story (`learning.toml`): before
session 4 it ends Session 3 and dreams over it (one model call reads the session; the finder and the
checker notice a habit in the three decisions of Sessions 1 to 3, and code counts), Mara approves the
habit, Jun confirms the sharing of it and of Session 1's decision record, and both are shared in Meko.
So session 4's brief carries the habit, marked promoted: Kako brings it up though nobody in the session
mentions it, and says why it doesn't apply now. `--without-learning` plays the same story for a
household that never learned it, and `--save-effect` keeps what each side recommended. `--your-turn`
stops at Session 4's plan, so the last choice is left to whoever runs it: accepting an option needs no
model. The README runs this one, and CI runs the README's commands as written, then accepts an option
through the web app (`.github/scripts/run_readme.py`).

**Meko off** (`KAKO_MEKO_OFF=true`, Phase 5a, item 6). For a machine with no Meko to reach, such as
the Windows laptop when Pim tries Kako with their own questions: the API opens no Meko at all. A new
session is kept in Kako only (no Meko conversation, no trace), a turn's brief has no Meko search and
its agents no `search_memory` results, an approval writes its facts with no Meko upkeep (`kako meko
sync` catches up later where Meko runs), the health check reports Meko as off, and Meko's own screens
(its metrics, Context Gaps) say so as a note. A session already kept in Meko is refused a turn with a
plain reason rather than split between the two. Everything the household decides is in Postgres, so
the plan, the decisions, the learned habit, the comparison and the money screen are unchanged.
The CLI keeps its own `--no-meko`.

**Models** (Pim, Nov 27: Claude from now on, to save on cost; Foundry maybe later).
`KAKO_MODEL_PROVIDER` picks where the agents' models run, and only `agents/model_manager.py` knows:

- `anthropic` (the default): Claude on Anthropic's own API, Claude Opus 5.5 for the strong tier
  (orchestrator, single agent, dreaming) and Claude Haiku 5.5 for the fast one (specialists), each a
  setting. The key is `KAKO_ANTHROPIC_API_KEY` and nothing else: never `ANTHROPIC_API_KEY`, which
  Claude Code signs itself in with, and the SDK is handed the key and `https://api.anthropic.com`
  explicitly, so an `ANTHROPIC_BASE_URL` meant for another tool never redirects Kako's calls. Each
  request: the system prompt with a cache breakpoint and automatic caching of the turns after it (a
  turn's calls read the brief from the cache at a twentieth of the price); thinking always on, at the
  tier's effort (`KAKO_CLAUDE_EFFORT_*`, low to start, tuned by the test sets); strict tools where the schema is structured; tool
  choice `auto`. A reply's thinking blocks come back with it as opaque values (`ChatReply.blocks`), and
  the tool loop sends them back unchanged with the next call of the same loop, as Claude requires; the
  thinking-binding beta drops, rather than refuses, a block written before the loop narrowed its tools
  to the final one. Cache reads and writes are logged and priced (writes at 1.25 times input). There is
  no server-side refusal fallback: each call is answered by the model it names, or comes back refused.
- `foundry`: OpenAI models as Azure AI Foundry deployments, signed in with Entra ID, as recorded up to
  Nov 26 ([azure-setup.md](azure-setup.md)).

`kako check-models` checks the provider in use: on Claude, the key against the strong model (a free
read), then one tiny call per model with the agents' thinking settings. Recordings made on either
replay the same way; they name the model that answered each call. [claude-setup.md](claude-setup.md)
has the steps.

**Recorded responses** (`agents/recorded.py`). A recording is a JSON file of model replies, each under
the key of the call it answered: `<turn seed>/<agent path>/<n>`, such as `session-2:turn-1/debt#1/2`.
Keys, not request hashes, so a turn replays in the same order on any machine, whatever ids its local
database and local Meko gave things; each call also keeps its request's SHA-256, and a strict replay
(the default) refuses a reply whose prompt has changed since it was recorded. `KAKO_MODEL_MODE` picks
`live`, `record` (live, saving each reply; it costs money, so it needs Pim's yes first) or `replay`
(no network, no key, no Azure settings). Tests use a scripted model instead and never call a model.

**AMP constraints** (from Meko's AMP reference): a database is reached from outside Meko only through
an `ingress_external` endpoint with an allow-list of `/32` source addresses chosen at create time, so the
laptop's public IP goes on the allow-list (and is checked again before recording); creating a branch or compute can block for up to 5 minutes; only the
datapack owner can create them; compute counts against a per-account vCPU cap. So what-ifs run in the
engine in memory, always, and keeping one as an AMP branch is an optional step done ahead of time, never
on the click path. The Phase 1 test (docs/meko-setup.md) measured the Free cap at 0.5 vCPU for the whole
account: the main database's writer uses all of it, so a branch can be created (in under 3 seconds) but
not queried. A kept scenario branch is a record, not a second database.

## Controls

| Control | How |
| --- | --- |
| No numbers from a model | The engine computes; a sum no figure has is worked out by the calculator in code; agents read figures; the number check (V-10) blocks the rest; dreaming copies quoted numbers only (V-09) |
| No silent overwrite | Facts are insert-only apart from the status transitions in the data model; a database trigger rejects other updates and deletes |
| A person decides | Every fact, event, decision, preference and promotion starts as a proposal, with its evidence; every number in it must be in its quotes (V-09). Only an adult of the household approves; an approval writes exactly what was proposed, once, and approving again changes nothing (`db/proposal_store.py`). A database trigger keeps a decided proposal from changing and refuses a decision or life event without its approved proposal (migration 0005). Promotion asks twice because it can't be undone |
| Traceable advice | Every recommendation has a figure source and a non-figure source (V-11), and its Meko turn, which names the prompt versions the turn ran with (`kako_prompts`; each call's are in `llm_call.prompts`) |
| Prompt injection | Session text, memories and documents are passed as data; agents have read tools and `propose_*` tools only; nothing an agent says can write without approval |
| Spend and quota | Token budget per turn (`KAKO_TURN_TOKEN_BUDGET`) and a daily cap (`KAKO_DAILY_SPEND_CAP_USD`), both checked in the model manager before each call, with at most `KAKO_MODEL_MAX_RETRIES` retries and every attempt in `llm_call`; a call that was out when its process died is counted at the most it could have cost, and a finished one isn't bought twice for the same turn; an Azure budget with email alerts on Kako's own resource group; a Meko call counter with a ceiling per environment, so rehearsals can't use up the Free tier's lifetime allowances |
| Meko's own extraction | Meko Cloud extracts memories from the household's words before anyone approves them. Dreaming treats them as candidates; each ends linked to an approved fact or deleted. A Phase 1 test checks whether extraction can be turned off on a Cloud datapack (local Meko allows it) |
| Not financial advice | Synthetic household only; the app and README say so; no product picks, no tax calculations, no live prices; general information is labelled as such |
| Secrets | Environment variables only; `.env` is gitignored and `.env.example` lists the names |

## Cost plan

| Item | Plan | Recurring cost |
| --- | --- | --- |
| Meko | Free tier; local Meko for development | None. The lifetime allowances below are the real limit |
| Postgres | Local; AMP (Free) or Neon (free) for the demo | None expected |
| Claude (Anthropic API) | Pim's monthly API credit (US$100, Nov 2026); a spend limit in the Claude Console; per-turn budget and daily cap in code; prompt caching; tests and demo mode use recorded responses | Usage only, within the credit; cost per turn is on the metrics page |
| Azure AI Foundry | Kept behind `KAKO_MODEL_PROVIDER=foundry`: pay-per-token deployments (Standard or Global Standard, never Provisioned), in Kako's own resource group with a monthly budget and alerts; signed in with Entra ID, no keys | None while unused |
| Hosting | None: the demo runs on the laptop for the video | None |
| CI | GitHub Actions on a public repository | None |

**Meko Free-tier lifetime allowances** (account-wide, from Meko's tool reference, Nov 2026): 1,000
each of `memory_search`, `knowledgebase_search`, `context_search` and `conversation_add_message`; 10,000
`memory_add`; 1,000 conversations. A demo session of about 8 turns uses about 8 conversation turns, 8
to 16 searches and a few memory writes, so seeding sessions 1 to 3 once and rehearsing session 4 about
ten times stays well under every limit. The call counter enforces it.

## Production path (documented, not built)

Per-person privacy (each adult's private memories, shared household knowledge) needs Meko's shared
datapacks and roles, which are Pro only. Real households would also need bank-statement import with
consent, encryption of personal data at rest, and deletion on request. None of this is in the MVP.
