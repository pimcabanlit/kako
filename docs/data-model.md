# Kako data model v0.41

The data contract for Kako: every table the backend keeps in Postgres, what Kako keeps in Meko and how
the two link, the calculations the engine makes, the rules that guard them, and a worked example.
**Code follows this document.** If code and this document disagree, raise it, and update this document
in the same change once agreed.

- **Database:** Postgres. Local Postgres for development and tests; AMP (Postgres in the Meko datapack)
  for the demo if the Phase 1 test passes, otherwise a free managed Postgres. See
  [architecture.md](architecture.md#where-data-lives).
- **Scope:** the hackathon MVP: one synthetic household, four planning areas (budget, debt, savings,
  goals), sessions, dreaming, decisions and plans. Tax is never calculated.
- **Version:** v0.6 (Nov 17, 2026). v0.1 was the first draft. v0.2 closed eight gaps found in the
  Stage 5 review: `account.purpose` and `preference.debt_strategy` facts, `decision_option.tags`, an
  amount on each recommendation, `session_participant` and the speaker on evidence, `agent_step`,
  `context_gap`, and the deployment and cost on `llm_call`. It also handles Meko's own extracted
  memories and sends decision records to shared knowledge. v0.3 is the schema as migrated (Phase 2,
  task 1): every table has a column list, `figure.flag` says why a figure has no value, the system
  tables have their columns, and each table names its keys and checks. v0.4 is the fact store (task 2):
  the status transitions, proposal payloads (a proposal writes exactly the fact it names, once), and
  a seed fact has no proposal and replaces nothing. v0.5 is the engine (task 3): each formula's
  edge cases, the debt rollover, the calendar, and the worked example's car loan, so every figure in
  it can be checked; plan v2's emergency-fund wait is 12 months, not 10. The plan diff (task 4) adds
  the `ended` label and says which facts count as a change. v0.6 is the demo household (task 5): its
  files and how they load, the car loan's Oct and Nov statements, and how a run is stored. The Meko
  adapter (task 6) says how `meko_call` counts and refuses calls, and how documents are uploaded.
  v0.7 (Nov 24) is proposals and approvals (Phase 4, task 1): the payloads of a life event and a
  decision, the idempotency key's shape, what V-09 counts as the same number, the facts a decision
  rests on, and the guard on decided proposals, decisions and life events (migration 0005). v0.8
  (Nov 24) is the life-event replan (task 2): the demo's `decisions.toml`, the session files'
  `writes`, a turn's own `known_at` and `approve`, and what the number check (V-10) also matches in a
  turn that proposed something or replans. v0.9 (Nov 24) is dreaming (task 3): ending a session,
  what `dream_run` keeps, the speaker on a Meko turn (`kako_said_by`), a correction's `fact`
  evidence, and dreaming's labelled set. v0.10 (Nov 24) is task 3's second part: Meko's extracted
  memories as candidates, each one's fate in `dream_run.counts`, `extracted_memory` evidence kept out
  of V-09's quotes, and how V-14 is checked. v0.11 (Nov 24) is Meko upkeep (task 5): one memory
  in Kako's words for every fact, seed facts included, kept in step by `kako meko sync`; who wrote
  each linked memory and the text Kako last gave it (`meko_link.agent_id`, `meko_link.text`,
  migration 0006); and V-13 with `kako meko check`. v0.12 (Nov 24) is patterns and promotion
  (task 4): the `promote` payload and its second confirmation, a preference promoted to collective
  memory and a decision record uploaded to the knowledge base by Meko upkeep, their `meko_link`
  rows, and V-13 over both. v0.13 (Nov 24) is Context Gaps (task 6): how a gap is collected from
  Meko's search log, answered by a proposal that writes a fact, replayed once that fact is in Meko,
  and dismissed; no schema change. v0.14 (Nov 24) is task 4's done-when: the demo story's decisions
  of Sessions 1 and 3 (a decision in `decisions.toml` may have no `after`), the preference pattern
  from Oct 18 (`changes.csv` row 6), `learning.toml` (what dreaming learns in the story between
  sessions), and session 4's replan against the latest decision with all three to revisit; no
  schema change. v0.15 (Nov 25) is the session screen (Phase 5, task 1): `session_turn` keeps each
  turn as the household saw it, so a past session reopens like a chat, and its writer joins
  `session_participant` (migration 0007). v0.16 (Nov 25) is the metrics page (task 4): a kept turn's
  cost also names its brief's size and budget; no schema change. v0.17 (Nov 25) is the money screen
(Phase 5a, item 4): formulas M-1 to M-6 under "The money screen", worked out from a run and its
snapshot without changing any figure; F-DEBT-2's months also keep each debt's scheduled payment, so
a schedule can show the month a freed payment rolls in; no schema change. v0.18 (Nov 25) is before
and after an option (Phase 5a, item 5): formulas C-1 to C-3 under "Before and after an option",
each option worked out again from its turn's own snapshot and set beside today's plan; no schema
change, nothing stored. v0.19 (Nov 25) is prompt versions: each model call logs the prompts its system
message was built from (`llm_call.prompts`, migration 0008), and each Meko turn names them
(`kako_prompts`). v0.20 (Nov 25) is the conversation (Phase 5a, item 8): `turn_context` keeps what each turn's
agents were given (the brief as sent, which earlier turns went word for word, as one line or were
left out, the brief's Meko search) and the orchestrator's two notes for the next turn, `topic` and
`asks`; `meko_link.kako_table` gains `session`, for the recap of an ended session Meko upkeep keeps
as one of Kako's own memories (migration 0009). v0.21 (Nov 25) is answering any question (Phase 5a,
item 10): a turn's what-if may change any fact for its run or add new items, kept as `scenario` and
`scenario_override` rows like its allocations (never facts; a new item has no entity, so it is named in
the scenario's name and its own figures are left out of the stored run); and what the number check
(V-10) also matches: a calculation, another date's figures, history lines and a cited document. No
schema change. v0.22 (Nov 27) is Claude as the models' provider (Phase 5a, item 11): `llm_call` names
the Claude model or the Foundry deployment that answered, its input counts what was read from and
written to the prompt cache, and its cost prices cache writes at their own rate. No schema change. v0.23 (Dec 22) is Sessions 1 to 3
as real conversations (Phase 5b, task 3): a session's `accept` and `ends`, changes 19 and 20, demo mode
in time order, `learning.toml`'s recording, and `revises` naming several decisions, each one whose
amounts the new one changes. No schema change. v0.24 (Dec 22) is habits in dreaming (Phase 5b,
task 4): the `preference.habit` attribute, several at once, one for each situation (V-02), and
`dream_run.counts.habits`. No schema change. v0.25 (Dec 22) is habits in advice (Phase 5b, task 6): the
rule that counted option tags is gone, so row 6 of the demo's changes is the habit dreaming finds, a
session may name a second recording (`recording_without`), the next-choice test, and an approved habit
retracted once later choices went against it. No schema change. v0.26 (Dec 23) is the engineering
step-up's first part (Phase 5c, task 1): the database itself refuses two values at once (V-02), and
`dream_run.attempt` counts a run's starts, so one whose worker died is finished by the next (migration
0010). v0.27 (Dec 23) is a goal that waits (Phase 5c, task 3): "The path" (P-1 to P-4) walks the
household month by month, F-PATH-1 and F-PATH-2 give the month such a goal is reached and what is left
a month from then, four attributes say what it waits for, what comes in and goes out afterwards, and
whether what a month leaves over goes on, V-18 allows one at a time, and `figure.flag` gains `runs_out`
and `short_after` (migration 0011). v0.28 (Dec 23) is real months against the plan (Phase 5c, task 4):
`expense.actual` and `income.actual` hold what one calendar month came to (V-19), "Real months against
the plan" (R-1 to R-5) sets them beside what Kako held and says when the months are the better guide,
and a number worked out from them has `fact.source_kind` `months` and `proposal_evidence.kind`
`worked_out` (migration 0012). v0.29 (Dec 23) is the family with a mother abroad: a second made-up
household whose months are files that code adds up (`months.csv`, `months/`); no schema change. v0.30
(Dec 23) is "Ways to pay a bill" (W-1 to W-3; Phase 5c, task 5): one bill's terms, what each way costs and
the path with it. No schema change. v0.31 (Dec 23) is "Lessons" (L-1 to L-5, V-20, V-21; Phase 5c, task 5):
what one person learned about paying a bill at a place, tried, shared word for word with another person's
Kako, counted and withdrawn: `lesson` and `lesson_event`, and `lesson` as a kind of proposal and of
evidence (migration 0013). v0.32 (Dec 23) is "What moved the date" (D-1 to D-5; Phase 5c, task 5): the day
a goal that waits is reached, looked at on every day the household told Kako something, with what moved
it. No schema change, nothing stored. v0.33 (Dec 23) is the bill on screen (Phase 5c, task 5): W-4, the way
an adult chooses to pay a bill kept as a decision, in a `session` row that no list shows, and a decision
made on a lesson that was withdrawn since marked to revisit (L-5). A bill ahead falls on its own day in the
path that starts on the household's date (W-3), so the bill screen and the date screen agree on the day
with no bill. No schema change. v0.34 (Dec 23) is
turns that survive a crash (Phase 5c, task 6): `turn_run` holds a turn from the moment Kako starts on it
and `turn_call` what it has been told so far, so one whose process died is finished without asking again
for what it had (migration 0014). A turn's answer and everything it writes are now one transaction. v0.35 (Dec 23) is
"Every plan tried" (T-1 to T-5; Phase 5c, task 7): every plan that fits in a sentence, walked month by
month and through every bad month tried, beside today's plan. No schema change, nothing stored. v0.36
(Dec 23) sets a plan's options beside them (T-6): each as Kako proposed it, then with one sentence
added, that what a month leaves over goes on. An adult who accepts an option can say that sentence too,
which writes `plan.leftover`, and the money screen then says when all of it is done (M-7). No schema
change. v0.37 (Dec 23) dates every reading and every write by one clock ("One clock"), after `kako break`
found figures dated later than the facts they were worked out from. No schema change. v0.38 (Dec 26) is
"House rules" (H-1 to H-5; Phase 5d, task 1): four limits a household can put on every plan, as facts the
path keeps each month, the rules a change to a plan could stand for, and what keeping one costs. No schema
change. v0.39 (Dec 26) is "Changing an option" (Phase 5d, task 3; migration 0015): an adult changes an
option's amounts and the household's version is kept beside Kako's (`decision_option.changed_from`), and a
no keeps its reason (`proposal.rejected_because`). v0.40 (Dec 26) is a rule from a change (H-6 to H-8; Phase
5d, task 4): how one is proposed, checked, doubted and shared, and `dream_run.counts.changes`. No schema change.
v0.41 (Dec 26) holds every option an agent offers to the rules (H-9; Phase 5d, task 5). No schema change.

How the tables are used at run time is in [architecture.md](architecture.md); the order of work is in
[build-plan.md](build-plan.md).

## Design principles

| Principle | What it means in the schema |
| --- | --- |
| Nothing is silently overwritten | A fact's value is never updated. A change is a new fact that **replaces** the old one; a mistake is **retracted**, not deleted. Every fact keeps `valid_from`, `valid_to` and `replaced_by` |
| Two kinds of time | *Valid time* is when something was true in the household's life (`valid_from`, `valid_to`). *Record time* is when Kako learned or retracted it (`recorded_at`, `retracted_at`). "Mara's salary changed on Dec 1" and "Kako was told on Nov 20" are different dates, and both are kept |
| Change is not correction | A new job **replaces** the old salary: the old value was true until the change. A typo is **retracted**: it was never true. The plan diff explains the two differently |
| Every figure comes from code | Pesos, months, rates and dates are computed by the deterministic engine and stored as figures of a calculation run. Agents read figures; they never compute them |
| Every figure is traceable | A figure records its calculation run, its formula and the facts it read. A recommendation records the figures, facts, memories, documents and decisions it cites |
| Proposals before knowledge | Anything an agent or dreaming wants to add to what the household knows starts as a **proposal**. A person approves it before it becomes an active fact, a decision or shared knowledge |
| Postgres is the record, Meko is the context | Postgres holds the structured household and the history of every fact. Meko holds conversations, memories, shared knowledge, documents, artifacts and traces, which agents search. A link table ties the two together |
| Relationships are enforced | Postgres foreign keys, unique keys and check constraints guard every table. Rules that span rows (no overlapping validity, a replacement chain without gaps) are checked in code before a write, by the database at commit, and by the validation suite |

## Conventions

| Convention | Standard |
| --- | --- |
| Primary keys | `UUID`, generated by the backend |
| Money | `BIGINT` **centavos** (₱1.00 = 100). Never a float. Displayed as pesos with two decimals |
| Rates | `NUMERIC(9,6)` as a fraction: 0.03 is 3%. A column ending `_monthly_rate` is per month; `_annual_rate` is per year |
| Shares and ratios | Computed, never stored as input. Stored as figures with `NUMERIC(12,6)`; shown to one decimal |
| Calendar dates | `DATE`. Valid time is a date because household events happen on a day |
| Points in time | `TIMESTAMPTZ`, stored in UTC. The household time zone (`Asia/Manila`) is for display |
| Validity windows | Half-open: a fact is valid on day *d* when `valid_from <= d` and (`valid_to` is null or `d < valid_to`). A null `valid_to` means "still true" |
| The demo clock | The household's "today" is `household.as_of_date`, so the demo can move through Aug to Nov 2026 on purpose. Code never reads the system clock for household dates |
| Enumerations | Lowercase text with a check constraint, so a new value is a migration |
| Nulls | A column is `NOT NULL` unless its type says `null` |
| Schema changes | Alembic migrations only; append-only once merged. A test compares every table and column below with the migrated database, so this document and the schema can't drift |

## Layers and tables

| Layer | Tables | Written by |
| --- | --- | --- |
| Household | `household`, `person`, `entity` | Seed import; approved proposals |
| Facts | `fact`, `life_event` | Seed import; approved proposals |
| Sessions | `session`, `session_participant`, `turn_run`, `turn_call`, `session_turn`, `turn_context` | The API when a planning session starts and ends; a turn before anything is asked, and what it is told as it comes (`db/turn_journal.py`); the turn and its context once it is kept (`agents/ask.py`, `db/turn_store.py`) |
| Engine | `calc_run`, `calc_input`, `figure` | The engine only |
| Planning | `plan`, `recommendation`, `recommendation_source`, `reconciliation`, `scenario`, `scenario_override`, `agent_step` | The orchestrator, through the backend; `agent_step` by the agents' tool loop (`agents/tool_loop.py`) |
| Decisions | `decision`, `decision_option`, `decision_assumption` | Approved proposals |
| Dreaming | `dream_run`, `proposal`, `proposal_evidence` | The dreaming job; the household's approvals |
| Self-learning | `context_gap` | The Meko adapter (from Meko's self-learning tools); the household's answers |
| Lessons | `lesson`, `lesson_event` | Approved proposals; then the engine's test and what people say happened (`db/lesson_store.py`) |
| Meko links | `meko_link` | The Meko adapter |
| System | `llm_call`, `meko_call`, `number_check` | The model manager, the Meko adapter and the number check |

## Household

### `household`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `name` | TEXT | "Villanueva household" in the demo |
| `currency` | TEXT | `PHP`. One currency per household |
| `timezone` | TEXT | IANA name, `Asia/Manila` |
| `as_of_date` | DATE | The household's "today" (the demo clock) |
| `meko_datapack_id` | TEXT, null | The household's datapack; null until one is chosen (local Meko uses its default) |
| `created_at` | TIMESTAMPTZ | |

Checks: `currency` is three capital letters.

### `person`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `household_id` | UUID FK | |
| `display_name` | TEXT | Fictional first name |
| `role` | TEXT | `adult` or `child` |
| `birth_year` | INT, null | Only for age-based goals (school) |

### `entity`

The things a household has: an income source, an expense category, a debt, a savings account, a goal.
An entity holds **identity only**. Every value that can change (an amount, a rate, a target) is a fact
about the entity, so every value has the same history rules.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `household_id` | UUID FK | |
| `kind` | TEXT | `income`, `expense`, `debt`, `account`, `goal` |
| `name` | TEXT | "Mara's salary", "Credit card", "Emergency fund", "House down payment" |
| `owner_person_id` | UUID FK, null | Null for household-wide entities |
| `opened_on` | DATE, null | When it started in the household's life |
| `closed_on` | DATE, null | A paid-off debt or a reached goal is closed, never deleted |

Unique on (`household_id`, `kind`, `name`), so the import and the household can name an entity
plainly. Checks: `closed_on` is not before `opened_on`.

The household itself is also a subject of facts (preferences, constraints), with `entity_id` null.

## Facts

### `fact`

One row per value per period. The heart of "nothing is silently overwritten".

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `household_id` | UUID FK | |
| `entity_id` | UUID FK, null | Null for a household-wide fact |
| `attribute` | TEXT | A key from the attribute catalog below, such as `income.monthly_net` |
| `value_money` | BIGINT, null | Centavos |
| `value_rate` | NUMERIC(9,6), null | |
| `value_int` | INT, null | |
| `value_date` | DATE, null | |
| `value_text` | TEXT, null | Preferences, constraints and enums |
| `valid_from` | DATE | When it became true in the household's life |
| `valid_to` | DATE, null | Exclusive. Null while still true |
| `replaces` | UUID FK, null | The fact this one replaced |
| `replaced_by` | UUID FK, null | The fact that replaced this one. Set once, when the replacement is approved |
| `status` | TEXT | `active` (true now or in its window), `replaced`, `retracted` |
| `recorded_at` | TIMESTAMPTZ | When Kako recorded it |
| `retracted_at` | TIMESTAMPTZ, null | When it was found to be wrong |
| `retraction_reason` | TEXT, null | Required when retracted |
| `source_kind` | TEXT | `seed`, `session`, `statement`, `household_entry`, `dreaming`, `months` (worked out from real months, R-4) |
| `source_ref` | TEXT | A Meko conversation id and turn seed, a knowledge-base document id, a form submission id, or the real months it was worked out from (`months:2026-05:2026-10`) |
| `proposal_id` | UUID FK, null | The approved proposal that created it (null for the seed). Unique: a proposal writes one fact at most |
| `life_event_id` | UUID FK, null | The life event that caused it, if any |

Checks in the database: exactly one `value_*` column is set; money is not negative and a rate is
between 0 and 1 (V-07); `valid_to` is after `valid_from`; a fact doesn't replace itself; a `replaced`
fact has `valid_to` and `replaced_by`; a `retracted` fact, and only a retracted one, has
`retracted_at` and a reason; a seed fact, and only a seed fact, has no `proposal_id`, and a seed fact
replaces nothing (`ck_fact_seed`). `replaced_by` is unique (one fact replaces another at most once), and
so is `proposal_id`. An index
on (`household_id`, `entity_id`, `attribute`, `valid_from`) serves the snapshot.

Exactly one `value_*` column is set, the one the attribute's type names. Only `valid_to`, `replaced_by`,
`status`, `retracted_at` and `retraction_reason` ever change after insert, and only in the transitions
below; a database trigger rejects any other update, and deletes.

**Status transitions**

| From | To | When | What changes |
| --- | --- | --- | --- |
| (new) | `active` | A proposal is approved, or the seed is loaded | Insert, always as `active` with no replacement or retraction |
| `active` | `replaced` | An approved new fact for the same entity and attribute takes effect | `valid_to` = the new fact's `valid_from`; `replaced_by` = the new fact. Only an open fact (no `valid_to`) can be replaced, by one that starts later; the new fact is inserted first, in the same transaction |
| `active` | `retracted` | The household says it was wrong, or that a habit no longer holds (`preference.habit`: a habit speaks for how the household chooses, so one its later choices go against is taken back, not replaced) | `retracted_at`, `retraction_reason` |
| `replaced` | `active` | The fact that replaced it is retracted | `replaced_by` cleared and `valid_to` back to null, in the same transaction as the retraction: the old value was true all along. A house rule (`rule.*`) that no longer holds takes the amounts it had before with it: each is opened again and retracted too, the latest first, so a stricter one never comes back by itself |

A fact that has already been replaced can't be retracted: its replacement is retracted first (Pim, Nov
17). This keeps every chain repairable without changing a fact's `replaces`, which never changes. The
proposals that may write: `new_fact` or `preference_pattern` records a fact; `replace_fact` or
`preference_pattern` replaces one; `retract_fact` retracts one (and, for a house rule, the amounts before it). Each writes exactly what its payload
names, once (see "Proposal payloads"). Seed facts have no proposal: only the seed loader records them,
and a seed fact never replaces another.

The store (`kako/db/fact_store.py`) checks each write first and says why it refuses, and locks the
household's row so two writes can't interleave. Behind it, migration 0003's guard refuses the same
things in the database: an insert that isn't `active`, a non-seed insert without an approved proposal
of its household and of a kind that may make it, any other update (a value, a start, a source or
what a fact replaces never changes), and, at commit, a replacement whose old fact doesn't end where it
starts and name it back (V-03, V-04). Migration 0010 adds V-02, also at commit: the exclusion constraint
`ex_fact_no_overlap` refuses two facts that aren't retracted for one household, entity (or the household
itself) and attribute whose windows overlap. It leaves out `preference.habit`, the one attribute a
household may hold several of: the constraint can't read a habit's situation out of its sentence, so
code alone checks those. Facts, decisions, life events and proposals are never deleted or
truncated.

### Attribute catalog

Defined in code (`kako/facts/attributes.py`) and listed here. A new attribute is added to both in the
same change.

| Attribute | Entity kind | Type | Meaning |
| --- | --- | --- | --- |
| `income.monthly_net` | income | money | Take-home pay per month, after the deductions on the payslip (withholding tax, SSS, PhilHealth, Pag-IBIG). Kako reads the net figure; it never computes the deductions |
| `income.thirteenth_month` | income | money | The 13th-month pay amount, received in December |
| `income.after_goal` | income | money | Take-home pay per month once the goal that waits is reached, such as a job at home. A pay with none isn't counted afterwards |
| `income.actual` | income | money | What came in during one calendar month, once it is over. It holds from the month's first day to the next month's (V-19). Only a household's own file writes it so far |
| `income.pay_day` | income | int | Day of the month, 1 to 31 |
| `expense.monthly_amount` | expense | money | Budgeted amount per month |
| `expense.after_goal` | expense | money | Amount per month once the goal that waits is reached. An expense with none goes on as it is |
| `expense.actual` | expense | money | What it came to in one calendar month, once it is over; as `income.actual`. No figure or plan reads the two: only "Real months against the plan" does |
| `expense.essential` | expense | text | `yes` or `no`. Essential expenses count toward the emergency-fund runway |
| `debt.balance` | debt | money | Balance on `valid_from`, from a statement or the household |
| `debt.monthly_rate` | debt | rate | Interest per month (credit cards in the Philippines quote a monthly rate) |
| `debt.annual_rate` | debt | rate | Interest per year (loans). A debt has one of the two |
| `debt.minimum_payment` | debt | money | The required monthly payment (a fixed amount in the MVP) |
| `account.balance` | account | money | Balance on `valid_from` |
| `account.liquid` | account | text | `yes` if it can be used in an emergency |
| `account.purpose` | account | text | `emergency` (the emergency fund) or `general`. At most one active `emergency` account per household. Formulas find the emergency fund by this fact, never by name |
| `goal.target_amount` | goal | money | |
| `goal.target_date` | goal | date | |
| `goal.saved_amount` | goal | money | Already set aside, on `valid_from` |
| `goal.priority` | goal | int | 1 is highest |
| `goal.waits_for` | goal | text | `debts`, `fund` or `debts_and_fund`: the goal is reached when every debt is paid, when the emergency fund covers the household's target in months, or both, and what comes in afterwards covers what goes out ("The path"). At most one such goal on any date (V-18). Like the two `after_goal` amounts, only a household's own file writes it so far: no agent proposes one |
| `plan.allocation` | debt, account, goal | money | How much of the monthly surplus the household agreed to put here (extra debt payment or a contribution) |
| `plan.leftover` | (household) | text | What happens to money a month leaves over: `next` puts it into the next open thing (the debts in payoff order, then the emergency fund, then the goals), `keep` leaves it unplanned. None means `keep`. Only the path reads it ("The path", P-3). An adult says it with the box beside "Accept this option" (T-6), or it comes from a file; no agent proposes it |
| `rule.fund_first` | (household) | money | What the savings it can reach must hold before anything extra goes on the debts ("House rules"). None: no such rule. No agent can state one of the four; one comes from a change the household made to a plan and a person's yes |
| `rule.keep_free` | (household) | money | At least so much a month with no job |
| `rule.at_least` | debt, account, goal | money | At least so much a month here, on top of a debt's minimum payment |
| `rule.at_most` | debt, account, goal | money | Never more than so much a month here, on top of a debt's minimum payment. ₱0: nothing extra |
| `household.emergency_months_target` | (household) | int | The household's own target, such as 3 months (1 to 24) |
| `preference.debt_vs_flexibility` | (household) | text | `speed`, `balanced` or `flexibility`. A household may state it; dreaming no longer proposes it (`preference.habit` does that with its reason) |
| `preference.debt_strategy` | (household) | text | `avalanche` (highest rate first) or `snowball` (smallest balance first). Required once the household has two open debts; the engine reports a missing strategy instead of assuming one |
| `preference.note` | (household) | text | Any other stated preference, in the household's words |
| `constraint.note` | (household) | text | A limit the plan must respect, such as "₱5,000 a month goes to Jun's parents" |
| `preference.habit` | (household) | text | A habit dreaming noticed in the household's choices and a person approved, as one sentence: "When <situation>, the household <behaviour>." It holds no number and no name. A household may hold several at once, one for each situation: the situation is part of what names it (`preference.habit:a-family-cost-is-coming`). Only dreaming proposes one; no agent can state it |

### `life_event`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `household_id` | UUID FK | |
| `kind` | TEXT | `new_job`, `job_loss`, `raise`, `baby`, `move`, `big_expense`, `other` |
| `description` | TEXT | In the household's words |
| `occurs_on` | DATE | When it takes effect (can be in the future) |
| `recorded_at` | TIMESTAMPTZ | |
| `source_ref` | TEXT | The session turn that reported it |
| `proposal_id` | UUID FK | The approved proposal (every life event has one, V-08). Unique: a proposal writes one life event at most |

Facts caused by the event point to it with `life_event_id`, so the replan can say "these four values
changed because of the new job". A life event is written only with an approved `life_event` proposal of
its household, and never changes (migration 0005). Its id is chosen when it is proposed, so the fact
proposals it causes can name it; they are approved with it, the event first.

### Reading facts: the snapshot

The engine never reads `fact` directly. It reads a **snapshot**: the household as it stood on one date.

- `snapshot(household, on=d)`: every fact with `status` in (`active`, `replaced`) whose validity window
  contains *d*. This is "what was true on *d*" and is what calculations use.
- `snapshot(household, on=d, known_at=t)`: the same, but only facts recorded at or before *t* and not
  retracted at or before *t*, each with the window it had at *t*. This is "what Kako believed at *t*",
  which explains an old plan exactly as it was made. A replacement recorded after *t* hadn't closed the
  old fact yet: on Sep 15, Mara's ₱52,000 was still open, so a snapshot on Dec 1 known at Sep 15 holds
  ₱52,000. The window at *t* comes from the chain (a fact ends where its replacement starts, if that
  replacement was recorded and not retracted by *t*), so no extra history columns are needed.

A snapshot has a stable hash (the sorted fact ids), stored on every calculation run.

**One clock.** Looking back at *t* gives what Kako read at *t* only if nothing is ever dated before a
reading that didn't see it. So a reader takes *t* from Postgres's clock while it holds the household's row
lock, and a write is dated from the same clock once it holds that lock, which it keeps until it has
committed (`db/moment.py`). Every answer reads the whole household at one such moment. A change approved
while Kako is still thinking is dated after it, so the plan is out of date and accepting it is refused.
Proposals are dated the same way, whoever makes them: a turn, dreaming, the real months, a lesson kept, or
Kako offering something to share. When the time is given instead, as in the demo's story, it is the
story's; a turn asked to read at a moment that hasn't come yet is refused.

## Sessions

### `session`

A planning session is one Meko conversation.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `household_id` | UUID FK | |
| `meko_conversation_id` | TEXT | Also the session's trace id in Meko. Unique. A session run with Meko off has `local-<hex>` here instead, and the row behind a way to pay chosen on the bill screen (W-4) `local-bill-<hex>`: ended at once, and in no list of sessions |
| `title` | TEXT | |
| `household_date` | DATE | The demo clock when the session ran |
| `started_at` | TIMESTAMPTZ | |
| `ended_at` | TIMESTAMPTZ, null | Null while the session is open. Ending a session (`POST /api/v1/sessions/{id}/end`, `kako dream end`) refuses any more turns and queues its dreaming run, once |

### `session_participant`

Who took part in a session. Each household turn sent to Meko carries the speaker's `person_id` in its
metadata (`kako_said_by`, with the turn's seed in `kako_turn` and the session in `kako_session_id`), so
a quote can be attributed ("Mara: I got the job"), and dreaming names them on what it proposes. The demo has both adults taking part
across the four sessions. A person joins when a turn they wrote is kept (`session_turn.said_by`).

| Column | Type | Notes |
| --- | --- | --- |
| `session_id` | UUID PK, FK | |
| `person_id` | UUID PK, FK | |

### `turn_run`

One turn while Kako works on it, from the household's message to the kept answer
(docs/architecture.md, "Turns that survive a crash"). Written before anything is asked, so a turn whose
process died is still there to finish. It moves one way through its attempts:

- `running`: a worker is on it, and holds a Postgres lock named after the session
  (`kako:turns:<session id>`, `db/hold.py`). Running with nobody holding the lock means its process
  died; code reads it as stopped, and marks it so.
- `stopped`: it can be finished. Its process died, or something outside Kako failed: the model's API,
  Meko, or the database. The next attempt starts with everything `turn_call` holds.
- `failed`: it can't be finished as it is, and `why` says so: it went over its token budget, it broke a
  rule in code, or the household sent another message first.
- `kept`: its answer is in `session_turn`.

Only the attempt that started last may write the turn's answer or its end: each of those writes checks
`attempt` and `running` in its own transaction, so a worker taken for dead that wakes up writes nothing.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `session_id` | UUID FK | |
| `meko_turn_seed` | TEXT | The turn's seed in the session |
| `said_by` | UUID FK, null | The person who wrote the message |
| `message` | TEXT | The household's words |
| `known_at` | TIMESTAMPTZ, null | What Kako is to answer from: as known then; null for what it knows when an attempt starts |
| `architecture` | TEXT | `specialists` (the orchestrator and its four), or `single` (the test set's baseline, never picked up) |
| `recorded_replay` | BOOLEAN | The turn was begun on recorded replies. Only a Kako that replays them finishes it, and only one that asks live models finishes the others, until the answer is sealed |
| `status` | TEXT | `running`, `stopped`, `failed`, `kept` |
| `attempt` | INT | 1, then one more each time it is picked up |
| `reused` | INT | Finished model calls the attempt that answered was given back, not asked again |
| `why` | TEXT, null | Why it stopped or failed, with no secret in it |
| `sealed` | JSONB, null | Once the answer is decided and written: the turn as it will be shown, its context, and what Meko will be told. Emptied when the turn is kept |
| `started_at` | TIMESTAMPTZ | |
| `finished_at` | TIMESTAMPTZ, null | When the last attempt ended |

Unique on (`session_id`, `meko_turn_seed`). `ix_turn_run_one_unfinished`: one turn of a session is
`running` or `stopped` at a time. Checks: `attempt` is at least 1. A turn kept before migration 0014 has
no row.

### `turn_call`

What an unfinished turn has asked outside Kako, and what it was told: each model call, each Meko search
and the family's lessons. A model call is written before it is sent, with the most it could cost, and gets
its reply in the same transaction as its `llm_call` row. So a row with no reply means the process died
while the call was out: it may have been billed, and the next attempt logs it in `llm_call` at that worst
case, once. A call that failed is deleted. A reply is given back only to the same call asking the same
thing: the key and the request's SHA-256 must both match. If a fact was approved while the turn was
down, the brief differs, so the models are asked afresh.

These are a turn's working notes, not a record: they are deleted when its answer is sealed.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `turn_run_id` | UUID FK | |
| `kind` | TEXT | `model`, or `search` (Meko's `context_search`, and the family's lessons for a bill) |
| `call_key` | TEXT | A model call's key, as recordings use it (`t1/debt#1/2`); for a search, `meko/context` or `meko/lessons` |
| `request_sha256` | TEXT | Of the request as sent, or of the search's arguments |
| `agent` | TEXT, null | Who asked: `orchestrator`, `budget`, `debt`, `savings`, `goals`, `dreaming`. Null for a search |
| `deployment` | TEXT, null | The model asked. Null for a search |
| `worst_tokens` | INT | The most the call could use: its input, estimated high, and its output limit |
| `worst_cost_usd` | NUMERIC(12,6) | That, priced. 0 for a replay or a search |
| `asked_at` | TIMESTAMPTZ | |
| `reply` | JSONB, null | The reply, whole, thinking blocks included |
| `replied_at` | TIMESTAMPTZ, null | |

Unique on (`turn_run_id`, `call_key`, `request_sha256`). Checks: a reply has its time, and the other way
round; the worst case is not negative.

### `session_turn`

One turn of a session as the household saw it: the session screen reads it to reopen a past session.
`shown` is the session API's turn answer (`agents/shown.py`, `TurnOut`), built by code when the answer
is sealed: the reply and every text as number-checked, the options with their allocations and sources,
how a conflict ended, the numbers the check flagged, the changes waiting for a yes (their proposal
ids; their status is read from `proposal`), a replan's other two parts, the plan's ids and what the
turn cost, with the brief every agent was sent (`brief_tokens`, estimated high) and its budget then
(`brief_budget`), both absent on a turn kept before Nov 25, and how many attempts it took (`attempts`)
with the finished model calls the last one was given back (`reused_calls`), absent before Dec 23. Every
figure in it came from the engine; the ids in it point to the rows behind it. A turn that fails leaves no
row here (its `turn_run`, `agent_step` and `llm_call` rows stay). Written once, never updated, in the
transaction that marks its `turn_run` `kept`.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `session_id` | UUID FK | |
| `meko_turn_seed` | TEXT | The turn's seed in the session, as on `agent_step` and `llm_call` |
| `said_by` | UUID FK, null | The person who wrote the message (`person.id`); null when no one was named |
| `message` | TEXT | The household's words |
| `shown` | JSONB | The answer as shown (see above) |
| `created_at` | TIMESTAMPTZ | When the turn was kept |

Unique on (`session_id`, `meko_turn_seed`).

### `turn_context`

What one turn's agents were given, and what the orchestrator noted for the next turn
(docs/architecture.md, "The conversation"). Written once, in the same transaction as the turn's
`session_turn` row; a turn that fails leaves neither. With `session_turn` it answers "what did the
model see?" for any answer: the brief exactly as sent, and the window of earlier turns, which code
rebuilds from their `session_turn` rows the same way every time. The next turn's session state reads
`topic` and `asks`. A turn kept before Nov 25 has no row: its session state shows no topic and no
question.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `session_id` | UUID FK | |
| `meko_turn_seed` | TEXT | The turn's seed, as on `session_turn` |
| `brief` | TEXT | The brief every agent of the turn was sent, as rendered (`agents/brief.py`) |
| `brief_tokens` | INT | Its size, estimated high |
| `history` | JSONB | The conversation's window: `verbatim`, `digest` and `left_out` (earlier turn numbers word for word, as one line each, or left out), `tokens` (estimated) and `budget` (`KAKO_HISTORY_TOKEN_BUDGET` then) |
| `search_query` | TEXT, null | What the brief's one `context_search` looked for (the topic and, for a short message, the message before it, then the message); null when no search was made |
| `topic` | TEXT, null | The orchestrator's note: what the conversation is about now, number-checked |
| `asks` | TEXT, null | The orchestrator's note: the question its reply asks the household, number-checked |
| `created_at` | TIMESTAMPTZ | When the turn was kept |

Unique on (`session_id`, `meko_turn_seed`).

## Engine

### `calc_run`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `household_id` | UUID FK | |
| `as_of_date` | DATE | The snapshot date |
| `known_at` | TIMESTAMPTZ | The record time of the snapshot; a run is never stored without one ("One clock") |
| `snapshot_hash` | TEXT | |
| `scenario_id` | UUID FK, null | Set for a what-if. A run whose figures read a what-if's hypothetical values is stored only with its scenario |
| `engine_version` | TEXT | Equals the backend package version |
| `created_at` | TIMESTAMPTZ | |

### `calc_input`

The facts a run read.

| Column | Type | Notes |
| --- | --- | --- |
| `calc_run_id` | UUID PK, FK | |
| `fact_id` | UUID PK, FK | |

### `figure`

Every number the engine produces, addressable by a key.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `calc_run_id` | UUID FK | |
| `key` | TEXT | Such as `cashflow.monthly_surplus` or `debt.payoff_months` |
| `entity_id` | UUID FK, null | The debt, account or goal it is about |
| `unit` | TEXT | `centavos`, `months`, `ratio`, `date`, `count` |
| `value_numeric` | NUMERIC(20,6), null | |
| `value_date` | DATE, null | |
| `flag` | TEXT, null | Why the value is missing or needs attention: `never_pays_off`, `no_allocation`, `no_emergency_account`, `strategy_missing`, `past_due`, `negative` (shown, not hidden), `no_income` or `no_essential_expenses` (nothing to divide by), `missing_input` (a fact the formula needs isn't there; the engine never assumes one), and for a goal that waits, `runs_out` (the savings run out on the way) or `short_after` (what comes in afterwards doesn't cover what goes out) |
| `formula` | TEXT | The formula id from [Calculations](#calculations) |
| `input_fact_ids` | UUID[] | The facts this figure read |
| `input_figure_ids` | UUID[] | The figures it was built from |

Unique on (`calc_run_id`, `key`, `entity_id`), with a null `entity_id` counted as one value. Checks: at
most one of `value_numeric` and `value_date` is set, and a figure with neither has a `flag`.

## Planning

### `plan`

A plan is a version: the household's recommended moves as of one date. Each turn that offers options or finds a conflict proposes one (`db/plan_store.py`); it stays `proposed` until the household accepts one of its options.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `household_id` | UUID FK | |
| `version` | INT | 1, 2, 3 … per household |
| `session_id` | UUID FK | |
| `calc_run_id` | UUID FK | |
| `status` | TEXT | `proposed`, `accepted`, `replaced` |
| `replaces` | UUID FK, null | The plan before it |
| `replaced_by` | UUID FK, null | |
| `summary` | TEXT | The orchestrator's checked summary |
| `meko_artifact_hash` | TEXT, null | The plan report kept as a Meko artifact |
| `created_at` | TIMESTAMPTZ | |
| `recommended_option` | TEXT, null | The label of the option the orchestrator recommends; null when the choice is the household's |

Unique on (`household_id`, `version`).

### `recommendation`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `plan_id` | UUID FK | |
| `area` | TEXT | `budget`, `debt`, `savings`, `goals` |
| `specialist` | TEXT | The specialist that proposed it: `budget`, `debt`, `savings` or `goals`. The area's own specialist when the option draws on it, else the first specialist the option draws on |
| `text` | TEXT | The option's summary, which passed the number check |
| `entity_id` | UUID FK, null | The debt, account or goal the move is about |
| `allocation` | BIGINT, null | Centavos per month the recommendation puts on that entity, not negative. Accepting the plan writes these as `plan.allocation` facts |
| `meko_turn_seed` | TEXT | The session turn whose trace holds the reasoning |
| `option` | TEXT | The label of the option it belongs to ("A: all extra on the card"). An option is one what-if; each of its allocations is one recommendation |

Unique on (`plan_id`, `option`, `entity_id`).

### `recommendation_source`

What a recommendation stands on. One row per source.

| Column | Type | Notes |
| --- | --- | --- |
| `recommendation_id` | UUID PK, FK | |
| `source_kind` | TEXT PK | `figure`, `fact`, `decision`, `memory`, `knowledge`, `conversation` |
| `source_id` | TEXT PK | A Kako id, or a Meko memory id, document id or conversation id |
| `quote` | TEXT, null | The excerpt used, for memories and documents (the words Meko gave, never the ref); a document Meko gave no id can't be cited; for `conversation` (the household's own words in the turn, `source_id` the session's conversation id), the message. At most 500 characters |

### `reconciliation`

A conflict between specialists, found in code, and how the orchestrator resolved it.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `plan_id` | UUID FK | |
| `kind` | TEXT | `over_allocation` (together the asks leave `plan.unallocated` below zero), `opposite_moves` (one specialist raises an entity's monthly allocation above what it is now and another lowers it), `target_missed` (a goal on track in the turn's run is off track together, or a goal an ask raises is still off track). Together, each entity takes the amount from the specialist whose area it is (debt, savings for an account, goals), else the last ask that named it, else its current allocation |
| `specialists` | TEXT[] | |
| `figure_ids` | UUID[] | The figures that show the conflict: the turn's surplus and the asks-together run's `plan.unallocated`, each side's what-if figure for an opposite move, a missed goal's `goal.on_track`, `goal.projected_date` and `goal.required_monthly` |
| `resolution` | TEXT | The orchestrator's choice and reason, checked like any other text. A choice is a split the rules pass, offered as an option and recommended |
| `rejected` | TEXT, null | The option it did not take: another what-if of the turn, with its allocations. Null when the orchestrator left the choice to the household (nothing supports one split, or no split fitted) and the household was shown the conflict |
| `attempts` | INT | Splits the orchestrator tried through the engine (0 to 3 a turn) once the conflict was found; each is an `agent_step` with its what-if run, `rejected` when the rules refuse it |

### `scenario`

A what-if: the snapshot plus hypothetical facts (`scenario_override`) that are never written to `fact`.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `household_id` | UUID FK | |
| `name` | TEXT | "If Jun takes the Cebu job"; a turn's what-if is named by its ref, its allocations, the facts it changes and its new items ("debt1-W1: debt:credit-card ₱9,050.00 a month", "orch-W1: Jun's salary: income.monthly_net ₱48,000.00 → ₱68,000.00; new debt Second car loan"), kept with the turn (never by an agent's tool), and then the `agent_step` rows that ran it name its run |
| `base_as_of` | DATE | |
| `amp_branch_id` | TEXT, null | Set when the scenario is kept as an AMP branch (a Should, see the build plan) |

### `scenario_override`

One hypothetical value, in the same shape as a fact, with the same checks on its value columns: a
what-if's `plan.allocation`, or a fact it changes for its run ("what if my salary goes up by
₱20,000?"), starting on the turn's date. A new item's values are not overrides (it has no entity).

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `scenario_id` | UUID FK | |
| `entity_id` | UUID FK, null | |
| `attribute` | TEXT | From the attribute catalog |
| `value_money` | BIGINT, null | |
| `value_rate` | NUMERIC(9,6), null | |
| `value_int` | INT, null | |
| `value_date` | DATE, null | |
| `value_text` | TEXT, null | |
| `valid_from` | DATE | |

### `agent_step`

One tool call by one agent: what the "agents' steps" view shows. Meko's trace holds the same calls as
spans; this table is Kako's own copy, shaped for the screen and for the metrics.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `session_id` | UUID FK | |
| `meko_turn_seed` | TEXT | The turn it belongs to. A second attempt, at a turn or a dreaming run, keeps its steps beside the first one's, its seed ending in `#2`, and so on; the screen shows the attempt that answered |
| `agent` | TEXT | `orchestrator`, `budget`, `debt`, `savings`, `goals`, `dreaming` |
| `seq` | INT | Order within the turn |
| `tool` | TEXT | Such as `get_figures`, `run_what_if`, `search_memory` |
| `input_summary` | TEXT | Short, for display (never a full prompt) |
| `result_summary` | TEXT | Short, for display; a what-if's result names its figures |
| `calc_run_id` | UUID FK, null | The what-if run, when the tool ran the engine. Set when the answer is sealed: the tools write nothing, so a turn that fails leaves the step with no run and no scenario |
| `outcome` | TEXT | `ok`, `rejected` (a split the rules refused), `error` |
| `created_at` | TIMESTAMPTZ | |

Unique on (`session_id`, `meko_turn_seed`, `seq`).

## Decisions

### `decision`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `household_id` | UUID FK | |
| `session_id` | UUID FK | Where it was made |
| `question` | TEXT | "How hard should we pay down the credit card?" |
| `chosen_option_id` | UUID FK | Checked at commit, so a decision and its options are written in one transaction |
| `reasoning` | TEXT | In the household's words where possible |
| `valid_from` | DATE | |
| `valid_to` | DATE, null | |
| `status` | TEXT | `active`, `revised`, `reversed` |
| `replaced_by` | UUID FK, null | The decision that revised or reversed it |
| `outcome` | TEXT, null | Filled in later: what happened |
| `proposal_id` | UUID FK | The approved proposal (V-08). Unique: a proposal writes one decision at most |

A decision is written only with an approved `decision` proposal of its household, with its options and
assumptions in the same transaction. Afterwards it changes only by being revised or reversed once
(`status`, `valid_to` and `replaced_by` together, when a later decision names it among those it `revises`) or by
its `outcome` being written once; options and assumptions never change and are never deleted
(migration 0005). A decision that accepts a plan (`plan_id` in its payload) marks the plan `accepted`
and the household's earlier accepted plan `replaced`. Accepting an option in the app
(`db/accept_store.py`) writes that decision together with the option's `plan.allocation` facts, and
`plan.leftover` = `next` when the adult ticked the box beside it, so the plan in force and the reason
for it are never out of step.

### `decision_option`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `decision_id` | UUID FK | |
| `label` | TEXT | "A: all extra on the card" |
| `calc_run_id` | UUID FK, null | The figures that described the option |
| `rejected_reason` | TEXT, null | Null for the chosen option |
| `tags` | TEXT[] | Empty by default. From a fixed list in `kako/decisions/tags.py`: `favours_flexibility`, `favours_speed` (the two sides of `preference.debt_vs_flexibility`). When an option of a plan is accepted, code tags every option from what it does with the money (`kako/decisions/sides.py`): the most on debts is `favours_speed`; the least on debts, with more kept in savings and goals, is `favours_flexibility`; anything between has none. Code rejects a tag that is not on the list, and a database check holds the same list (V-15). The decisions screen counts chosen options by tag. A new tag is added to all three in the same change |
| `changed_from` | TEXT, null | The label of the option the household changed to make this one, its own version ([Changing an option](#changing-an-option)). Only the chosen option has one. Its amounts are the overrides of its run's scenario, so it has a `calc_run_id` |

### `decision_assumption`

The facts a decision rested on. When one of these facts is replaced, the replan lists the decision as
**to revisit**.

Which facts (`kako/decisions/assumptions.py`): every fact in the snapshot on the decision's date, as
known when it was made, except those that move as the plan works: `debt.balance`, `account.balance`,
`goal.saved_amount`, what one month came to (`income.actual`, `expense.actual`) and `plan.allocation`
(the decision itself). So a new statement doesn't send a decision back to the household, and a new job
does.

| Column | Type | Notes |
| --- | --- | --- |
| `decision_id` | UUID PK, FK | |
| `fact_id` | UUID PK, FK | |

## Dreaming

### `dream_run`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `session_id` | UUID FK | Unique: one run per session, so running it twice does nothing |
| `status` | TEXT | `queued`, `running`, `done`, `failed`. A done run never runs again; a failed one may, and what it proposed the first time is found under its keys. So may a `running` one that no worker holds: its worker died partway |
| `started_at` | TIMESTAMPTZ, null | Null while queued |
| `finished_at` | TIMESTAMPTZ, null | |
| `counts` | JSONB | Empty by default. A done run: `claims` (what extraction handed in), `model_calls`, `proposals` (made, by kind), `outcomes` (by outcome: `new`, `replace`, `retract`, `same`, `conflict`, `refused`, `deferred`, `already`) `findings` (up to 40: the claim, the turn, the outcome, what it is and why) and `memories` (each memory Meko extracted from the session: its ref, id, the agent that wrote it, its words, its fate `waiting` or `delete`, why, the proposals it waits on (each showing its words), and its `state` as settling carries it out: `linked` with its `links`, `deleted`, or `undeletable` when an agent that isn't Kako's wrote it) and `habits`, when it looked for them (each habit handed in, its status `proposed`, `already` or `refused`, why, the decisions behind it and its proposal; the calls it took; and `read`, the decisions read, or `error` when a step failed) and `changes`, when a changed plan waited to be read (`read`, the decisions it finished with, never read again; `found`, each with its status, the rule in words, why and its proposal; the calls it took; `error` when a step failed, and the next run reads the rest). A failed run: `error` |
| `attempt` | INT | 0 while queued; raised by 1 at each start (a run started before migration 0010 counts as 1). Only the latest attempt may propose anything or write how the run ended |

### `proposal`

Everything dreaming or an agent wants to add to household knowledge waits here for a person.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `household_id` | UUID FK | |
| `dream_run_id` | UUID FK, null | |
| `kind` | TEXT | `new_fact`, `replace_fact`, `retract_fact`, `life_event`, `decision`, `preference_pattern`, `promote`, `lesson` |
| `payload` | JSONB | The fact, event, decision or memory ids, in the shape of the target table |
| `explanation` | TEXT | Why, in plain words |
| `status` | TEXT | `pending`, `approved`, `rejected`, `expired` |
| `decided_by_person_id` | UUID FK, null | |
| `decided_at` | TIMESTAMPTZ, null | |
| `idempotency_key` | TEXT | Unique. `<source>\|<kind>\|<target>`: the source turn (`<session id>:<turn seed>`), the kind (`fact` for the three kinds that write a fact, so one value can't be proposed as two kinds) and the target (`<entity id or household>/<attribute>/<valid_from>` for a fact, `fact/<id>` for a retraction, `<kind>/<occurs_on>` for a life event, `plan/<id>` for a decision on a plan), so a rerun of the turn, or dreaming over it, can't propose it twice. A question about a line's real months names its place in that line's count of questions instead of a turn (`months:<household>:<n>`), and a house rule names the change it comes from (`change:<decision id>`). The same key with a different payload is refused |
| `created_at` | TIMESTAMPTZ | |
| `rejected_because` | TEXT, null | Why not, in the household's words, when they said (at most 500 characters). Only a `rejected` proposal has one |

Checks: a `pending` proposal has no decision yet; an `approved` one names the person who approved it and
when; a `rejected` or `expired` one has `decided_at`. Only an adult of the household decides. A proposal
is decided once: its status moves from `pending` to `approved`, `rejected` or `expired` and never again,
and what it proposes (household, kind, payload, explanation, key, run, creation time) never changes; a
database trigger refuses any other update (migration 0005). Approving an approved proposal again
changes nothing. Several proposals can be approved together, in one transaction (a life event before
its facts, a retraction before the facts, the facts before a decision); if any write is refused, none
is made. The store is `kako/db/proposal_store.py`; the API is `/api/v1/proposals`.

**Proposal payloads.** A proposal that writes a fact carries the write itself, and the fact store writes
only that, once (V-08; REVIEW.md rule 4). A write that differs in any field is refused, and so is a
second write with the same proposal.

| Kind | Payload |
| --- | --- |
| `new_fact` | `entity_id` (null for a household-wide fact), `attribute`, `value`, `valid_from`, `valid_to` (null unless the period has already ended), `life_event_id` (null if none) |
| `replace_fact` | The same, plus `replaces`: the open fact it replaces. `valid_to` is null |
| `preference_pattern` | Either of the two above |
| `retract_fact` | `fact_id`, `reason` |
| `life_event` | `id` (chosen when proposed, so its facts can name it), `kind`, `description` (in the household's words), `occurs_on`, `source_ref` (the turn that reported it) |
| `decision` | `id`, `session_id`, `question`, `reasoning`, `valid_from`, `chosen` (the chosen option's label), `options` (each `id`, `label`, `calc_run_id` or null, `rejected_reason`, null only for the chosen one, `tags` from the fixed list, and for the household's own version of one, `changed_from`), `assumptions` (fact ids), `plan_id` (the plan it accepts, or null), `revises` (the active decisions it revises, a list; one id or null in an older payload) |
| `promote` | `fact_id` (an active, open `preference.*` or `rule.*` fact) `decision_id` (an active decision) or `lesson_id` (one's own lesson, L-3): what it shares, by id only, so nothing in it is a number. The words shared are written by code from rows that never change (`upkeep/sentences.py`, `upkeep/records.py`). Approving one needs its second confirmation (`confirm_promotion` in the API, `--confirm-promotion` on the command line), because it can't be undone, and checks again that what it shares still holds. It writes no row: Meko upkeep shares it |
| `lesson` | `ref`, `origin`, `place`, `bill`, `ask_for`, `down`, `months`, `monthly`, `kept`, `learned_on`, `shared_by`: a `lesson` row's own columns, the four shares as decimal strings |

Values are JSON: money and whole numbers as integers (money in centavos), a rate as a decimal string
such as `"0.035"` (never a float), a date as `"YYYY-MM-DD"`, ids as UUID strings. Every row a payload
names must be the household's. A fact written on approval takes its source from the proposal: `dreaming`
when dreaming made it, otherwise `session`, with the turn it was said in as `source_ref`, and it is
recorded at the approval's time.

### `proposal_evidence`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `proposal_id` | UUID FK | |
| `kind` | TEXT | `turn`, `memory`, `extracted_memory` (one Meko extracted on its own, shown with what dreaming proposed; its words never hold a number for V-09), `learning` (one of Meko's Learnings; never a quote for V-09 either), `fact` (such as the fact a correction takes the place of, from its start date, or one real month), `decision`, `worked_out` (what code worked out: from the real months named beside it, R-4, or where a house rule's amount comes from, H-6), `lesson` (a lesson's document, word for word: as it was read from the shared datapack, or as it would be shared) |
| `ref` | TEXT | Turn seed, memory id, or Kako id; `told:<lesson ref>` for a lesson a person told outside a session |
| `person_id` | UUID FK, null | Who said it, for a turn |
| `quote` | TEXT | The words the proposal rests on |

A proposal's evidence never changes, and is never deleted or truncated (migration 0012).

A number in a proposal must appear in its quoted evidence (see [Validation rules](#validation-rules)):
dreaming copies what the household said; it never works a number out. The check
(`kako/facts/evidence.py`) runs before a proposal is stored. The numbers are a fact's value (money,
rate, whole number or date), its `valid_from` and `valid_to`, a life event's `occurs_on`, and every
number in the free text it writes (a text value, a description, a retraction's reason, a decision's
reasoning). They are read the way the number check reads text (`kako/facts/reading.py`), and match
when they are the same amount (₱68,000, 68,000 pesos, 68000, and in the household's words 68k or 68
thousand), the same rate (3.5% or 0.035), the same whole number (or months for years), or the same day
in any form; a day with no year (Dec 1) counts within a year of the household's date, a month with its
year (December 2026) counts for its first day, and a start date may be the household's date itself
(a statement of how things are now). A lesson's numbers are its shares, its payments and the day it was
learned; a share of zero is one nobody has to say. A decision's options come from a stored plan whose texts passed
the number check (V-10); its reasoning is checked here.

One kind of number is nobody's words: an amount a month worked out from real months (R-4). Its
proposal names each month (`fact`) and carries one `worked_out` quote, written by code, with the
average and the day it starts. Code works the average out again from the months named, when it is
proposed and again when it is approved, and refuses a number that isn't it, a month that has been
retracted since, or any other evidence beside them. No agent can hand one in. A house rule's amount may be
the other kind: one in the household's own split that nobody said aloud. Its `worked_out` quote says which it
is, and code finds the rule again from the change itself (H-7).

## Self-learning

### `context_gap`

A weak search, from Meko's self-learning tools, and what happened to it (`kako/gaps/`).
Self-learning is served by Meko Cloud only; on local Meko every step below refuses and nothing changes.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `household_id` | UUID FK | |
| `meko_log_id` | TEXT | The search in Meko's query log; unique, so a search is kept once, for one household |
| `query` | TEXT | What was searched |
| `band_before` | TEXT | `mid` or `low` |
| `score_before` | NUMERIC(4,3) | Best score, 0 to 1, rounded to 3 places; 0 when nothing came back |
| `reason` | TEXT | Meko's reason, such as `weak_match` |
| `question` | TEXT, null | The plain question for the household, written by code, never a model, with the search's words (at most 500 characters) |
| `asked_in_session_id` | UUID FK, null | Not set yet: asking in a session (the brief's "Kako would like to know") is Phase 5 |
| `proposal_id` | UUID FK, null | The answer: one of the household's proposals that writes a fact (`new_fact`, `replace_fact`, `preference_pattern`), pending or approved when tied |
| `verify_outcome` | TEXT, null | From `selflearning_verify`: `improved`, `no_change`, `worse`, `no_baseline` |
| `score_after` | NUMERIC(4,3), null | |
| `status` | TEXT | `open`, `asked`, `answered`, `verified`, `dismissed` |

Checks: both scores are between 0 and 1.

How a gap moves (`kako gaps`, `/api/v1/gaps`):

- **Collected** (`open`): Meko's search log (`selflearning_query_log`, the low and the mid band, the
  newest 10 of each from the last 7 days) on the household's datapack. Only a shortfall of coverage is
  kept: Meko's category `coverage`, or with no category a reason of `weak_match`, `partial_match`,
  `nothing_matched` or `below_floor` (or none). A vague prompt or a failed or out-of-date source
  isn't the household's to answer.
- **Answered**: tied to its answer's proposal. Tying it again replaces the answer and clears any
  outcome. A dismissed or verified gap can't be answered.
- **Replayed** (`selflearning_verify`) once the answer is approved and every fact it wrote has Kako's
  own memory in Meko (a `meko_link` with its text): after each approval's upkeep, and with
  `kako gaps verify`. At most 5 a run; one Meko is still indexing waits for the next run. Meko's
  outcome and best score after are stored; `improved` makes the gap `verified`, any other outcome
  leaves it `answered` with that outcome (`kako gaps verify --gap` replays it again).
- **Dismissed** by an adult of the household, at any point before it is verified.

## Lessons

A **lesson** is something one person found out that another could use: at this place, for this kind of
bill, ask for this, and you can pay on these terms. It is a rule the engine can run, not advice in words,
so the next person's Kako doesn't have to believe it. It works out what the terms would do to that
person's own plan, beside every other way to pay ([Ways to pay a bill](#ways-to-pay-a-bill)).

Each person's Kako is separate: its own database and its own Meko datapack. The only thing two of them
have in common is a second datapack that holds lesson documents and nothing else
(`KAKO_MEKO_SHARED_DATAPACK_ID`). The code is `kako/lessons/`; the command is `kako lessons`.

### `lesson`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `household_id` | UUID FK | |
| `ref` | UUID | The lesson's own id, the same for everyone who keeps it. Unique in a household |
| `origin` | TEXT | `own` (someone here learned it) or `received` (someone else shared it) |
| `place` | TEXT | Where: "San Roque Hospital". One line of words, at most 60 characters, no digits |
| `bill` | TEXT | `hospital`, `school`, `utility`, `rent`, `other` |
| `ask_for` | TEXT | What to ask for: "a promissory note at the billing desk". One line of words, at most 80 characters, no digits |
| `down` | NUMERIC(9,6) | The share of the bill paid now |
| `months` | INT | The payments after that, one a month: 1 to 60 |
| `monthly` | NUMERIC(9,6) | The flat rate a month on the amount lent |
| `kept` | NUMERIC(9,6) | The share of the loan the lender keeps first |
| `learned_on` | DATE | |
| `shared_by` | TEXT, null | Who shared it, for a lesson received; null for one's own |
| `proposal_id` | UUID FK | The approved `lesson` proposal. Unique |

A lesson never changes and is never deleted (migration 0013): what happens to it is a `lesson_event`.

### `lesson_event`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `lesson_id` | UUID FK | |
| `kind` | TEXT | `tested` (the engine set it beside a bill that was really paid), `used` (a plan or decision rests on it), `held`, `failed`, `withdrawn` |
| `on_date` | DATE | The day it happened |
| `person_id` | UUID FK, null | Who said so; null for what code recorded |
| `words` | TEXT, null | The person's own words, or the bill code compared it with. Never shared |
| `tell_others` | BOOLEAN | The person agreed that others learn it held or failed; or their own lesson was withdrawn. Only on `held`, `failed` and `withdrawn` |
| `plan_id` | UUID FK, null | For `used`: the plan, or |
| `decision_id` | UUID FK, null | the decision |
| `cost_less` | BIGINT, null | For `tested`: centavos the lesson's way would have cost less than the way paid (below 0: more) |
| `months_sooner` | INT, null | For `tested`: how many months sooner it would have brought the goal that waits; null when either way has no month |
| `passed` | BOOLEAN, null | For `tested`: L-2 |
| `recorded_at` | TIMESTAMPTZ | |

Append only. The database refuses an event that names another household's plan, decision or person, any
event after `withdrawn`, and withdrawing somebody else's lesson for others (migration 0013).

### The rules

| Rule | What it is |
| --- | --- |
| `L-1` | **Learning one.** A person tells it in their own words, and every number in it must be in those words (V-09). Like everything Kako keeps, it is written once an adult approves it. The same lesson told twice is one lesson |
| `L-2` | **Trying it.** The engine sets the lesson's terms beside the way a real bill was paid, on the facts as they were known before that bill, and walks the path with each (W-3). It **passes** when it is better in one of two things and worse in neither: what it costs, and the month the goal is reached. A way the savings can't carry never passes; one that can, beside one that can't, does |
| `L-3` | **Sharing it.** Only one's own, only while its last test passed (checked again when it leaves), only in words that give no name of the household's away (V-21), and only after an adult has read the document exactly as it would leave and said yes twice. It is uploaded as a knowledge-base document. It is never a promoted memory, because Kako can't take one of those back |
| `L-4` | **Finding one.** A search returns what reads alike and never says that nothing fits, so what counts is decided by code from the document's own fields: this place, this kind of bill, not withdrawn, and one version only (two documents that differ in anything under one id both stop counting). A document is read only if it is, word for word, what Kako would write for those fields. It is kept once an adult approves it, the document they read or none, and carries a count of what people said happened: "held 1 of 2 times". The count is never turned into a chance |
| `L-5` | **Withdrawing it.** The person who learned it takes it back for everyone: a note is uploaded first, then the document is deleted. Each other Kako that kept it finds the note (`kako lessons sync`), stops counting on it, and names every plan and decision that used it. Such a decision is marked to revisit on the decisions screen and the timeline. Someone who only received it can stop counting on it in their own household. A withdrawal ends a lesson; what is true again is a new one |

What is shared about a result is that it held or failed, where, and when. The three free fields (the
place, what to ask for, who shared it) are a person's words, quoted as data wherever an agent sees them.

**What this doesn't do.** Meko decides who can write to the shared datapack, and Kako doesn't sign its
documents. Someone with access could write a lesson of their own, withdraw another's or add a result. The
first still needs a yes and the engine's work; the second makes a lesson stop counting, which is the safe
way to fail; the third is why the count says who to ask, not what will happen. And what someone has read
can't be unread.

On the family with a mother abroad: Jun paid a ₱60,000 hospital bill on November 28, 2026 with a lending
app, and learned on December 5 that the hospital takes an instalment note. Beside what Jun paid, the note
would have cost ₱36,000.01 less and brought Mara home a month sooner (March 28, 2028, not April 28), so it
passes. Carlo's ₱70,000 bill of January 12, 2027 at the same hospital is the table under
[Ways to pay a bill](#ways-to-pay-a-bill), with the note now in it because Jun shared it.

## Meko links

### `meko_link`

Ties a Kako row to what Meko holds about it.

| Column | Type | Notes |
| --- | --- | --- |
| `kako_table` | TEXT PK | `fact`, `decision`, `plan`, `life_event`, `proposal`, `context_gap`, `session`, `lesson`, `lesson_event` (the last two: documents in the shared datapack) |
| `kako_id` | UUID PK | The row in `kako_table` (checked by the validation suite, as it can point at several tables) |
| `meko_kind` | TEXT PK | `memory`, `promoted_memory`, `document`, `artifact`, `conversation` |
| `meko_id` | TEXT PK | Memory id (a promoted memory keeps its id), a document's upload key, artifact content hash, or conversation id |
| `created_at` | TIMESTAMPTZ | |
| `agent_id` | TEXT, null | The agent that wrote the memory (`kako:upkeep` for Kako's own memory of a fact; the turn's agent for one Meko extracted): only it can rewrite or delete the memory |
| `text` | TEXT, null | The sentence Kako last wrote to the memory (or shared, for a promoted one); null for one in Meko's own words and for a document. Meko upkeep compares it with the fact's sentence now to know when to rewrite it |

This table exists because Meko keeps a
memory's own metadata while it is a memory but drops it on promotion (a promoted hit carries only its
`memory_id`, `agent_id` and `source`; tested on local Meko 1.20261116.0, Nov 17, 2026).

The brief marks a memory found by `context_search` approved only when `meko_link` ties it to one
of the household's facts (not retracted) or decisions. Meko's own metadata never decides that: any
client of the datapack can write it, and promotion drops it.

## System

Written by the model manager, the Meko adapter and the number check. Never edited.

### `llm_call`

Every model call attempt, made or refused. For the metrics page (cost and seconds per turn, average
and worst case) and the spend cap. A retried call is one row per attempt; a failed attempt costs 0;
a call refused before sending (the turn's token budget or the daily cap) is `budget_exceeded` with
0 tokens. A replayed call keeps the cost its recorded tokens would have had, for the metrics, and the
daily cap sums real calls only (`recorded_replay` false, `created_at` since midnight UTC). A turn's call
that was out when its process died is an `error` at its worst case, on the day it was asked: it may have
been billed (`turn_call`). A reply given back to a later attempt is not a call, and has no second row.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `session_id` | UUID FK, null | Null outside a session (such as `check-models`) |
| `meko_turn_seed` | TEXT, null | The turn it served |
| `agent` | TEXT | `orchestrator`, `budget`, `debt`, `savings`, `goals`, `dreaming`, `system` |
| `deployment` | TEXT | The model that answered (a Claude model, or a Foundry deployment name), as its reply names it; the tier's setting for a call that got no reply |
| `input_tokens` | INT | All of the call's input: uncached, read from the prompt cache, and (Claude) written to it |
| `output_tokens` | INT | |
| `cached_tokens` | INT | Part of `input_tokens` read from the prompt cache |
| `latency_ms` | INT | |
| `cost_usd` | NUMERIC(12,6) | From the per-token prices in settings at the time of the call: input, cache reads, cache writes (Claude) and output |
| `outcome` | TEXT | `ok`, `error`, `budget_exceeded` |
| `recorded_replay` | BOOLEAN | A recorded response replayed (tests, demo mode), not a real call |
| `created_at` | TIMESTAMPTZ | |
| `prompts` | JSONB | The prompts the call's system message was built from, by name, each with its `source` (`repo`) and the `sha256` of its text as loaded: `{"common": {...}, "debt": {...}}`. Empty for a call with no agent prompt (`check-models`) and rows from before migration 0008. See [architecture.md](architecture.md#prompt-versions) |

Checks: token counts, latency and cost are not negative.

### `meko_call`

Every Meko tool call, made or refused. The Free tier caps some tools for the account's lifetime, so the
adapter counts them here and refuses calls past the ceiling in settings (`KAKO_MEKO_CLOUD_CEILING`, 0 by
default, never above the Free tier's own allowance). A call is written before it is sent, under a lock per
allowance so two callers can't both take the last one, and then gets its outcome; a call that failed still
counts, since it may have used the allowance. The ceiling applies on Meko Cloud only, to the capped tools:
`context_search` (with `selflearning_verify`, a replayed search), `memory_search`, `knowledgebase_search`,
`conversation_add_message`, `conversation_create` and `memory_add`. The count is this database's, not the
account's.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `session_id` | UUID FK, null | |
| `target` | TEXT | `local` or `cloud`, from the Meko URL |
| `tool` | TEXT | Such as `context_search` |
| `agent_id` | TEXT | Such as `kako:orchestrator` |
| `latency_ms` | INT, null | Null when the call was refused before it was sent |
| `result_count` | INT, null | Results returned, for searches |
| `outcome` | TEXT | `ok`, `error`, `refused` (the ceiling was reached) |
| `created_at` | TIMESTAMPTZ | |

An index on (`target`, `tool`) serves the counter.

### `number_check`

Every text checked against the figures and facts (V-10). A text that fails is sent back to its agent
once, with the unmatched numbers named: that check is a `regenerated` row. The text finally shown is a
`pass` row, or a `fail` row when it failed again, and its unmatched numbers are flagged where it is
shown. All of a turn's checks are written with its answer, in one transaction (`db/number_checks.py`).

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `session_id` | UUID FK, null | |
| `calc_run_id` | UUID FK | The turn's run: its figures and snapshot, with the turn's what-ifs (runs of the same snapshot) |
| `subject` | TEXT | `reply`; `recommendation` (an option's label or summary, or a specialist's summary); `summary` (a plan's summary, when it isn't the reply); `reconciliation` (a resolution's reason) |
| `subject_id` | UUID, null | The recommendation, plan or reconciliation, once stored; null for a check made before the row exists and for a specialist's summary |
| `checked_text` | TEXT | |
| `numbers` | JSONB | Each number found, as `{text, kind, match}`: `kind` is `money`, `months`, `percent`, `date`, `month`, `number`, `code` (a number run into letters, such as a ref) or `scaled` (a number with a multiplier); `match` is what it matched (`figure:<ref>`, `figure:<what-if>:<ref>`, `fact:<ref>`, `allocation:<what-if>:<entity>`, `said`, `date:today`), `ref` for a ref of the turn in a specialist's summary (only the orchestrator reads it, and resolves it from the proposal's citations; the household's texts allow none), or null. A word with two numbers in it (`debt1-W1`) is one `code` |
| `result` | TEXT | `pass`, `fail`, `regenerated` |
| `created_at` | TIMESTAMPTZ | |

## What Kako keeps in Meko

Meko is where agents find context. Postgres stays the record. The mapping:

| Kako thing | In Meko | How it is written | Notes |
| --- | --- | --- | --- |
| A planning session | A **conversation** (one per session) | `conversation_create`, then `conversation_add_message` per turn with `plan` and `reasoning` | The conversation id is the trace id; every Meko call made with it becomes a span. Kako stores the turn seed on each recommendation. Each turn's metadata names Kako's ids and the prompt versions its agents ran with (`kako_prompts`: by name, `{source, sha256}`, as on `llm_call.prompts`) |
| A fact (approved, or the seed) | A **memory** in Kako's words, one sentence, written by `kako:upkeep` with metadata `{kako_source: "fact", fact_id, attribute, valid_from}`, linked in `meko_link` with the text written | `memory_add` by Meko upkeep (`kako/upkeep/`): after every approval, at the end of `kako demo run`, and with `kako meko sync` | A plain sentence naming the household and the thing, because Meko's search boosts named entities: "In the Villanueva household, from Dec 1, 2026, Mara's salary (take-home pay a month) is ₱68,000.00." Upkeep compares each fact's sentence now with the link's `text`, so a run does only what is owed, at most 60 steps (the rest waits for the next run), one run per household at a time. Memories are never the source of a number: agents read numbers from figures. A memory Meko extracted stays linked as well while its fact holds |
| What the household said, extracted by Meko | A **memory** Meko added on its own (`source` = `extract`; Meko Cloud runs this automatically) | Not written by Kako | A **candidate** for dreaming, never knowledge by itself (any memory without Kako's `kako_` metadata). Each ends linked to the facts and life events its claim wrote (`meko_link`), once a person has approved every proposal that showed its words, or deleted as the agent that wrote it: when the household turns any of them down, or when no new proposal shows it (V-14) |
| A replaced fact | Kako's memory, **rewritten in the past tense**; a memory Meko extracted for it is deleted | `memory_update` and `memory_delete_by_id`, each as the agent that wrote the memory (`meko_link.agent_id`; Meko allows no other) | Meko keeps a memory's metadata on update but cannot change it, so the text carries the dates: "In the Villanueva household, from Mar 1, 2026 until Nov 30, 2026, Mara's salary (take-home pay a month) was ₱52,000.00." Meko's own words told of the old value as current; its dreaming run's entry becomes `deleted`, so V-14 still holds. A fact back in force (its replacement retracted) is rewritten in the present tense |
| A retracted fact | Every memory linked to it is **deleted**, and its links with it | `memory_delete_by_id` | The fact row keeps the history; a wrong memory must not be found again. What one month came to (`income.actual`, `expense.actual`) has no memory either: it is a statement's row, and what the months taught is a fact of its own. Deleting a memory removes every link to it, so V-13 holds |
| A household preference the household approves for sharing | A **promoted memory** (collective memory): the preference's sentence while in force, written by `kako:upkeep` ("In the Villanueva household, from Oct 18, 2026, the household's preference between paying debt off faster (speed) and keeping cash on hand (flexibility) is flexibility."), linked as `promoted_memory` with the words shared | Meko upkeep, after an approval with its second confirmation: `memory_add`, then `memory_promote`. Before adding, it reads `memory_get_all` with `promoted` (Meko lists the newest 20): a memory `kako:upkeep` already promoted with the same words (a run stopped before its link) is linked, never promoted twice. A memory Meko didn't promote is deleted again | One-way: a promoted memory can't be edited or deleted through MCP, memory search no longer finds it, and promotion drops its metadata (`meko_link` keeps what it is). So Kako promotes only preferences, and a later change is shared as a new promoted memory with its own date. A preference replaced before upkeep gets to it isn't shared. Agents find it through `context_search` and `knowledgebase_search`; the brief marks the preference promoted once its sharing was approved by the brief's `known_at` |
| A decision the household approves for sharing | A **decision record** in the knowledge base (`decision-<date>-<question>.md`), linked as `document` by its upload key | Meko upkeep, after an approval with its second confirmation: `knowledgebase_upload_document` (`upkeep/records.py` writes the Markdown) | The question, who approved it and when, the option chosen with the household's reasoning, the options turned down with their reasons, the facts it rests on (as they were), and the decision it revises. The same decision always gives the same record, name included (no database id: Meko's search shows a document's name to the agents), and Meko takes the same content once. A decision revised before upkeep gets to it isn't shared |
| A lesson approved for sharing, how it went, and its withdrawal | **Knowledge-base** documents in the family's **shared datapack**, never the household's own: `lesson-<place>-<id>.md`, `lesson-result-…`, `lesson-withdrawn-…`, linked as `document` by upload key | `kako/lessons/share.py` as `kako:lessons`: `knowledgebase_upload_document` after the approval, `knowledgebase_search` to find, `knowledgebase_delete_document` to take back | Written by code from typed fields and read back only when word for word the same ([Lessons](#lessons)). Kept under Meko's piece size, so a search returns each whole |
| An ended session | A **memory**: Kako's recap of the session, written by code from its kept turns (`agents.conversation.recap`: what it was about, the household's words, the options offered, the changes filed with where they stood, what it decided, Kako's last question), by `kako:upkeep` with metadata `{kako_source: "session_recap", kako_session_id}`, linked in `meko_link` as `session` with the text written | `memory_add` by Meko upkeep, once the session has ended: once ever, a recap is the session as it ended ("In the Villanueva household, Session 2 (Sep 15, 2026): …") | So a later session's `context_search` finds a session older than the three the brief recaps. Kako's record of what was said, never household knowledge: the brief marks it "Kako's recap of an earlier session", dreaming leaves it alone (it carries Kako's `kako_` metadata), and no number in it is a figure. The agent test set's sessions are never recapped. V-13 reports an ended session whose recap is owed |
| Statements, budgets, planning rules, local reference | **Knowledge-base** documents | `knowledgebase_upload_document`, then a POST of the file to the one-time link it returns (`kako demo upload`); the same on local Meko and Meko Cloud, and a file Meko already holds isn't sent again | Synthetic statements as CSV; rules and reference as Markdown. Reference documents explain 13th-month pay, SSS and Pag-IBIG in plain words and are never used to calculate |
| A plan report | An **artifact** | `artifact_put` | Markdown; its content hash is stored on `plan` |
| Weak searches | **Self-learning** shortfalls (Context Gaps) | Read with `selflearning_query_log` (`kako gaps sync`; the self-learning tools take no `agent_id`); replayed with `selflearning_verify`, counted as a `context_search`. Meko Cloud only: local Meko has no self-learning tools | Each shortfall of coverage becomes a `context_gap` with a question for the household; once its answer is approved and in Meko, the replay's outcome and score after are kept |
| Meko's Learnings | Memories waiting to be kept or promoted (`datapack_describe` counts them; local Meko 1.20261116.0 lists no other view) | Read by dreaming, session by session, as the extracted memories above | Candidates: linked once kept as an approved fact, or deleted. Promotion candidates are Kako's own: a preference approved from a pattern, or a decision two sessions have held (dreaming steps 4 and 5) |

Agent ids: `kako:orchestrator`, `kako:budget`, `kako:debt`, `kako:savings`, `kako:goals`,
`kako:dreaming`, `kako:seed` for the demo's documents, and `kako:lessons` in the shared datapack. They attribute writes and traces; Meko does not filter reads by agent id, so every agent
sees the whole household context.

## Calculations

Computed in `kako/engine`, pure Python with integer centavos and `Decimal` for rates, never by a model.
Rounding is **half up to the centavo** at each monthly step; months are whole; ratios are kept to six
decimals and shown to one.

The rules every formula follows:

- **Open entities.** A formula reads the entities open on the as-of date: `opened_on` is null or on or
  before it, and `closed_on` is null or after it.
- **No guessing.** A formula that needs a fact the snapshot doesn't have gives no value and the flag
  `missing_input`, and so does every figure built from it. Two facts are optional because their absence
  has a meaning: no `plan.allocation` is ₱0 a month, and no `income.thirteenth_month` is no 13th-month
  pay. A goal that waits adds two more, each read the careful way: a pay with no `income.after_goal`
  isn't counted afterwards, and an expense with no `expense.after_goal` goes on. Input that contradicts
  itself (a debt with both rates, two emergency funds, two goals that wait) is refused.
- **The calendar.** Month *k* falls *k* months after the as-of date, on the same day, or on the month's
  last day when it has no such day (Jan 31 + 1 month is Feb 28). A date *N* months away is as-of + *N*
  months.
- **The horizon** is 100 years (1,200 months). A debt still owed then never pays off; an allocation too
  small to reach a goal or the emergency target within it counts as none (`no_allocation`).
- **Traceable.** Each figure records the facts (and a what-if's overrides) it read and the figures it
  was built from. A what-if's override takes the place of the fact for the same entity and attribute
  from its `valid_from`.

| Formula id | Figure key | Definition |
| --- | --- | --- |
| `F-INC-1` | `cashflow.monthly_income` | Sum of `income.monthly_net` over open income entities. 13th-month pay is shown separately as `cashflow.thirteenth_month`, only when the as-of date is in December |
| `F-EXP-1` | `cashflow.monthly_expenses` | Sum of `expense.monthly_amount` |
| `F-EXP-2` | `cashflow.essential_expenses` | The same, for expenses marked essential (each open expense needs `expense.essential`) |
| `F-DEBT-1` | `cashflow.minimum_payments` | Sum of `debt.minimum_payment` over open debts: open debt entities whose `debt.balance` is above zero |
| `F-CF-1` | `cashflow.monthly_surplus` | income − expenses − minimum payments. May be negative; a negative surplus is flagged, not hidden |
| `F-CF-2` | `cashflow.debt_payment_share` | minimum payments ÷ income |
| `F-CF-3` | `cashflow.savings_rate` | (sum of `plan.allocation` to accounts and goals) ÷ income |
| `F-SAV-1` | `savings.emergency_runway_months` | liquid balance ÷ essential expenses. The liquid balance is the sum of `account.balance` over open accounts with `account.liquid` = `yes` (each open account needs `account.liquid`) |
| `F-SAV-2` | `savings.emergency_target` | `household.emergency_months_target` × essential expenses |
| `F-SAV-3` | `savings.months_to_target` | ceil((target − liquid balance) ÷ monthly allocation to the emergency fund, the account with `account.purpose` = `emergency`); 0 once the target is reached; otherwise null with `no_allocation` if the allocation is zero, or `no_emergency_account` if no account has that purpose (each open account needs `account.purpose`) |
| `F-DEBT-2` | `debt.payoff_months`, `debt.total_interest`, `debt.payoff_date` | The open debts are paid off together, month by month, in strategy order. For each: interest = round(balance × monthly rate); balance += interest; payment = min(its payment, balance); repeat until the balance is zero. The balance fact is the balance on the as-of date. A debt with an annual rate uses annual ÷ 12, rounded once with the interest. A debt's payment starts as its minimum plus its extra allocation; when a debt is paid off, its whole payment (with anything rolled into it) rolls to the first debt still open in strategy order, from the next month (Pim, Nov 17). Once a month passes in which no open debt's balance goes down, the debts still open never pay off (for one debt: the payment does not exceed the first month's interest), and the figures say so. The payoff date is as-of + months. Each figure reads every open debt's facts, since any of them can roll a payment over |
| `F-DEBT-3` | `debt.strategy_order` | Each open debt's place (1 is first) in the order freed payments roll, from `preference.debt_strategy`: `avalanche` (highest monthly rate first, an annual rate counted as annual ÷ 12; ties go to the smaller balance) or `snowball` (smallest balance first; ties go to the higher rate), then by name. One open debt is first with no strategy needed. With two or more open debts and no strategy fact, the figure (and every F-DEBT-2 figure) says the strategy is missing |
| `F-GOAL-1` | `goal.months_to_target`, `goal.projected_date` | ceil((target − saved) ÷ monthly allocation), 0 once reached; null with `no_allocation` when nothing is allocated; projected date = as-of + months. No interest in the MVP |
| `F-GOAL-2` | `goal.required_monthly` | ceil((target − saved) ÷ months until `goal.target_date`), to the centavo; 0 once reached. The months are the monthly steps from the as-of date that land on or before the target date; with none left, the figure is `past_due` |
| `F-GOAL-3` | `goal.on_track` | 1 when the projected date ≤ the target date, else 0 (unit `count`). A goal with no allocation is 0, flagged `no_allocation` |
| `F-PATH-1` | `goal.months_to_target`, `goal.projected_date` | For a goal that waits, instead of F-GOAL-1 and F-GOAL-2: the first month in which everything it waits for is true, off the path (P-1 to P-4, below), and its date. Null with P-4's reason when that month never comes. It reads every fact the path's months read, those that start later included, so a pay already agreed to change moves the date. F-GOAL-3 holds it against its target date like any other goal: one that never comes isn't on track |
| `F-PATH-2` | `goal.monthly_after` | What is left a month from the day the goal that waits is reached (or from the path's last day, when it never is): `income.after_goal` over the incomes open then, − each open expense's `expense.after_goal` (or its amount then), − the minimum payment of any debt still owed. Flagged `negative` when it is |
| `F-ALLOC-1` | `plan.unallocated` | surplus − sum of allocations to open debts, accounts and goals. Must be ≥ 0 (a reconciliation rule); a negative result is flagged `negative` |
| `F-DIFF-1` | (diff) | Two runs compared figure by figure: each changed figure (value or flag, or in one run only), its old and new value, and the facts behind the change: the facts it was built from, directly or through other figures, that differ between the runs. Each is labelled `replaced` (life changed: a newer fact in the chain took its place), `retracted` (a mistake was fixed; the fact it had replaced is back), `allocation` (the household chose differently: `plan.allocation`, replaced or new), `new` (it started, or Kako learned it, after the old run) or `ended` (its window closed with nothing in its place). A goal that waits also reads facts that start later, so both runs can read the old value and the one that follows it: once the old one's window has closed, that is `replaced`. A fact already true and known at the old run is not a change, even when only the new run reads it. A decision whose assumption (`decision_assumption`) has been replaced or retracted by the new run's date is listed **to revisit** |

### The path

Most figures answer "how long at this rate" from one day's facts. Some goals have no amount to divide:
coming home for good, leaving a job, retiring. They are reached in the month when several things are
true at once. The path (`engine/path.py`, `walk`) goes there: the household month by month from the
snapshot's date, with the plan it has agreed. `kako path` prints it, and `kako path --facts 14` lists
every fact month 14 read.

| Rule | What it is |
| --- | --- |
| `P-1` | **A month.** Month *k* starts on the as-of date + (*k* − 1) months and ends a month later. In: every open income's `income.monthly_net`, and in the month that starts in December the 13th-month pay. Out first: every open expense, then each open debt's interest (as in F-DEBT-2) and minimum payment. What is left goes where the plan puts it, never more than there is, in this order: each debt's extra (payoff order), the emergency fund (up to its target), the other accounts (by name), the goals (by priority, then name, each up to its amount). The rest, 13th-month pay included, is **unplanned**: it is shown and counted nowhere, unless the household said it goes on (P-3). A month that is short is paid from the savings the household can reach (`account.liquid` = `yes`), the emergency fund first; it never borrows |
| `P-2` | **The facts.** A month reads the facts true on the day it starts, as known at the snapshot's `known_at`: a pay already agreed to start in March counts from the month that starts in March, a hospital bill is an expense open for a month, and a loan that opens later joins with its first balance. After that the path itself keeps each balance: a later balance fact isn't read. A what-if's overrides apply from their `valid_from`. A fact that was never there stops the path with `missing_input`; a pay or an expense whose value has ended is ₱0 from then |
| `P-3` | **What moves on.** From the month after a debt is paid off, its minimum and its extra go to the first debt still open. Once no debt is open they go to the emergency fund, and once the fund is at its target (F-SAV-2) to the first goal not yet reached, with what the fund was getting. A reached goal's amount goes to the next one. With `plan.leftover` = `next`, what a month leaves over goes the same way in that month: the debts, the fund up to its target, the goals. Without it, a debt ends in F-DEBT-2's month while the household can pay it in full, and a fund or goal is never later than F-SAV-3 and F-GOAL-1 say. When a goal waits for the fund, the target is the larger of what the months need now and what they will need afterwards |
| `P-4` | **The goal that waits** is reached at the end of the first month (0: today) when all of these hold: every debt is paid (if it waits for `debts`); the reachable savings cover `household.emergency_months_target` months of the essential spending afterwards (if it waits for the `fund`); its own `goal.target_amount` is saved, if it has one; and what comes in afterwards covers what goes out, the minimum of any debt still owed included. The path says from which month each one held. It is **never** reached when the savings run out in a short month (`runs_out`), or when a whole year has brought no debt down and no savings or goal up, with no fact still to start: then the reason is the first thing missing, `never_pays_off` for debts, `no_allocation` for the fund or its own amount, `short_after` for what comes in afterwards |

With no goal that waits, `kako path` walks until every debt is paid and the fund and goals are full, and
no figure rests on it.

### Real months against the plan

What a household says it spends and what it spends are two numbers. When a month is over, its
statements say what each line really came to (`expense.actual`, `income.actual`). Code sets each real
month beside what Kako held for it at the time, and decides when the months are the better guide
(`kako/engine/months.py`, pure). No model is asked, and nothing changes until a person says yes.
`kako months` prints it all.

| Rule | What it is |
| --- | --- |
| `R-1` | **A real month.** One line's `actual` for one calendar month that is over by the as-of date, held as true at the snapshot's `known_at` |
| `R-2` | **What was expected** is the line's `expense.monthly_amount` or `income.monthly_net` on the month's first day, as Kako knew it at the end of that day in the household's time zone. A number told in July about June changes nothing about what June was expected to be. With no amount held then, the month has an actual and no expectation |
| `R-3` | **Is the average the better guide?** The number held now is meant for the months that start on or after the day it took effect (or, if it was itself worked out from months, for those months too); of these the latest twelve count. Each one since the number took effect that has a month before it is guessed twice: by the number, and by the average of the months before it. The average is the better guide when at least two months could be tried and its misses add up to less than nine tenths of the number's |
| `R-4` | **What is proposed.** The average of the months R-3 counts, half up to the centavo, from the first month that starts on or after the as-of date, as a `replace_fact` proposal that names every month it rests on. Not proposed: with fewer than two months tried (`few_months`), when the average isn't clearly better (`no_better`) or is the number held (`same`), or when a new amount is already agreed (`agreed_ahead`). One question about a line at a time: one that waits expires when its months or the number held are no longer the same, and what the months say now is asked in its place. A look at an earlier day leaves a question alone when it rests on a month that came later. After a no, or a yes that was taken back, not until two more months are in |
| `R-5` | **A range, not one date.** With at least four months that every line with four of its own shares, the months are ranked by what they left (pay − spending over those lines) and split in a better and a worse half; the middle one of an odd number is in neither. The path is walked with each line at its average over the better half, and again over the worse half, up to any change already agreed. So "if every month were like the better half" is a statement about months that happened; it is not a probability |

A rule like this can only be judged on families whose later months are known, so `kako months --test`
makes some up (`kako/evals/months.py`, seeded, no model): 300 that really spend 3 to 15% more than
they said and 300 whose number was right, each asked after six real months when an amount will be
saved. How far off the engine's date was, in months, on average:

| The number used for spending | Spends more than it told | Told it right |
| --- | --- | --- |
| The number told | 7.7 | 0.7 |
| **Kako's rule (R-3, R-4)** | **5.4** | **0.9** |
| Always the average | 4.3 | 1.7 |
| Always the last month | 8.8 | 5.0 |

The rule changed the number for 168 of the 300 that spend more and for 28 of the 300 that were right.
It waits for proof, so always taking the average is nearer for a family that drifts, and further off
for one that doesn't. The real date fell between R-5's two dates for 517 of the 600.

### Ways to pay a bill

A bill that can't wait is where a family can lose the most: the desk names one way to pay, and the others
go unsaid. The engine works out every way it is given the same way (`kako/engine/ways.py`, pure) and
walks the path with each, so they can be set beside each other by what they cost and by what they do to
the day a goal is reached. `kako bill` prints them and the bill screen draws them. No model is asked, and
nothing is saved until an adult chooses one (W-4).

| Rule | What it is |
| --- | --- |
| `W-1` | **The terms.** A way to pay is four numbers: the share of the bill paid now, how many equal payments a month follow, the flat rate a month a lender adds (on the amount lent, however much is left), and the share of the loan the lender keeps before paying it out. Terms that couldn't be offered are refused: shares outside 0% to 100%, more than 60 payments, a rest with no payments or payments with no rest. What is paid now can be typed as an amount when the bill is known (₱21,000 of ₱70,000 is 30%), with its peso sign: a bare 30 is asked about, not guessed |
| `W-2` | **What it costs.** Paid now = the bill × its share, half up to the centavo. Lent = what is left ÷ (1 − the share the lender keeps), so that what reaches the hospital covers it. Owed = lent × (1 + the flat rate × the payments). A payment is owed ÷ the payments, rounded up, so the last one is the smaller. The cost of the way = paid now + owed − the bill |
| `W-3` | **What it does to the path.** Every path starts on the household's own date, as the date screen's does, and the bill falls in the path's month that holds its day, so what comes in and is paid before the bill still counts and the day with no bill is the one on the date screen. (`kako bill --on` a day already past, and trying a lesson on a bill already paid (L-2), start on the bill's day.) What is paid now is spending in that month, from savings when the month is short (P-1); a way the savings can't carry says `runs_out`. What is owed is a debt with no further interest, its first payment a month after the bill and in the month that holds that day, paid by the lender's schedule and nothing else: no extra goes to it, because paying a flat-rate loan early saves nothing, and once it is paid its payment moves on to nothing. (Were it to move on, as P-3 says of the household's own debts, a dearer loan with a larger payment could look like the faster way home.) A goal that waits for the debts waits for this one too. A goal reached before the bill's day isn't moved by any way of paying it: each path is then the household's own, the ways are compared by what they cost, and the screen says that Kako doesn't work out whether the savings can carry the bill by then. A bill due on the very day the goal is reached is still to be paid |
| `W-4` | **Choosing one.** An adult picks a way and says why in their own words, and that is kept as a `decision` through an approved proposal like any other. The ways are worked out again from the household's facts, never taken from what the screen sends. The options are every way compared, the one chosen first, each of the others with what the engine says against it beside the one chosen: how much more it costs, how much later the goal, or that the savings run out. A way the savings can't carry can't be chosen. If a lesson said to ask for that way, the lesson keeps that this decision used it (a `used` event), so the decision is named the day the lesson is withdrawn (L-5). The same bill chosen the same way again changes nothing. The payments aren't added to the plan: the loan is a fact the household tells once it is real |

On the family with a mother abroad on December 3, 2026, Lola's ₱70,000 hospital bill of January 12,
2027, before the family has looked at its real months. With no bill Mara is home on January 3, 2028:

| Way to pay | Now | Then a month | Costs | Mara is home |
| --- | --- | --- | --- | --- |
| All of it from savings | ₱70,000.00 | | ₱0.00 | can't be done: the savings run out |
| Lending app: 6 payments, 6% a month flat, 15% kept first | ₱0.00 | ₱18,666.67 | ₱42,000.00 | May 3, 2028 |
| Instalment note at the hospital: 30% now, 6 payments, no interest | ₱21,000.00 | ₱8,166.67 | ₱0.00 | Mar 3, 2028 |

The terms are made up, like everything about this family. They are typed in each time, or come from a
lesson the household keeps about that place (`kako bill … --at`): Kako holds no list of lenders or
hospitals. In 10,000 made-up households (seeds 0 to 9,999 of `test_engine_ways.py`, which runs
the first 60), a loan dearer by 5 points a month brought the goal sooner once, because a little less in
savings had changed the order the household's own plan paid things in.

### What moved the date

A goal that waits has one answer, a date, and the household hears a new one every time it tells Kako
something. `GET /api/v1/date` says why (`kako/engine/looks.py`, then `kako/planning/goal_date.py` puts
it in words, both pure). Nothing is stored: the facts keep when each thing was told, so every earlier
answer can be worked out again as it was given.

| Rule | What it is |
| --- | --- |
| `D-1` | **A look.** The path (P-1 to P-4) on each day a fact was recorded or taken back, a day being the household's own, as known by the end of that day; and on the as-of date. What was recorded after the as-of date counts on it. The first look is the first day a goal waits |
| `D-2` | **A move.** How many calendar months lie between the day one look gives and the day the look before gave. None when either has no day |
| `D-3` | **What could have moved it.** Two kinds of thing. The balances: every debt, account and goal both looks hold a balance for, set beside what the look before had it at after the whole months between the two (a debt its path had paid by then is planned at ₱0). And every other fact that is new, replaced or taken back, by the thing it is about. A real month (`*.actual`) isn't one: it changes no number by itself (R-4) |
| `D-4` | **Each on its own.** The later look walked again as if that one thing hadn't happened: the debts at the balances planned, or the savings, or one thing's facts as they were known at the look before. The difference is what it moved by itself. These needn't add up to the move, because one change can hide or double another; the screen says so by trying each alone and never sums them. The averages worth proposing (R-3) are tried the same way, each left out in turn |
| `D-5` | **What it would take.** The smallest amount a month, in whole ₱100 up to ₱500,000, that brings the goal by its `goal.target_date` when it is added to what comes in from the as-of date on. ₱1 not spent does at least as much as ₱1 earned, since less essential spending also lowers what the fund must hold. Nothing is said when the day is already kept, and when no amount is enough the screen says so: when the day is too near, or when the household's plan leaves what is over unplanned (`plan.leftover`, P-3), so more of it would go nowhere |

On the family with a mother abroad, as it stands on December 3, 2026 (`tests/test_family.py`):

| Told Kako | Mara is home | Moved | What moved it, on its own |
| --- | --- | --- | --- |
| Jun 1, 2026 | Nov 1, 2027 | | the first answer |
| Jul 3 | Dec 3, 2027 | 1 month | ₱4,420.00 more owed than planned |
| Aug 3, Sep 3, Oct 3 | Dec 3, 2027 | none | ₱6,130.00, ₱5,710.00 and ₱7,930.00 more owed than planned |
| Nov 3 | Jan 3, 2028 | 1 month | ₱4,700.00 more owed than planned |
| Dec 3 | Jan 3, 2028 | none | ₱6,360.00 more owed than planned |
| once the three averages are approved | May 3, 2028 | 4 months | food 3, utilities 1, Lola's medicine 1, each on its own |

Mara said December 25, 2027. ₱900.00 more a month from December 3 would keep it on the numbers the family
told Kako; on its real months, ₱8,300.00.

### Every plan tried

A model asked for a plan guesses a few. Code can try them all: `engine/tried.py` walks the path (P-1 to
P-4) with every plan that can be said in one sentence, once as things stand and once for each bad month
that could come, and sets them beside the household's own plan. `kako every-plan` prints it, the
date screen draws it, the session and plan screens set a plan's options beside it (T-6), a session's
answer cites it (`try_every_plan`), and `planning/tried.py` puts it in words (pure, like the engine). No model is asked and nothing is stored. A thing Kako had not
been told of yet on the day it looks is not part of the household that day.

| Rule | What it is |
| --- | --- |
| `T-1` | **A plain plan** says three things: how much to keep in the emergency fund first, what share of what is left after that goes on the debts, and which debt comes first. Each month, once the bills, the interest and the minimum payments are paid (P-1), what is left first fills the reachable savings to the amount kept, and again whenever some of it was used; then the share goes on the debts, in that order, and the rest into the emergency fund up to its target, then the goals. What one side has no use for goes to the other, so nothing is left unplanned while something is still open. The household's own amounts (`plan.allocation`) count for nothing in a plain plan. Tried: the amount kept from ₱0 to the fund's target in tenths, each rounded up to ₱5,000; 100%, 75%, 50%, 25% and 0% on the debts; the highest interest first and the smallest first. That is at most 110 plans: fewer when the rounding makes two steps the same, and half with a single debt. A fund the household can't reach (`account.liquid` = `no`) isn't filled |
| `T-2` | **A bad month** is one of two things: a bill nobody planned (three months of essential spending, or the amount asked about), or the largest pay stopping for three months, its 13th-month pay with it. Each is tried in every month from the first to the one in which the first plan is done, at most 24, and the same ones for every plan. One bad month at a time, paid from the savings (P-1); a household that would borrow or cut its spending does better than this says |
| `T-3` | **What is measured** for each plan: the month it is done (the goal that waits is reached, or with no such goal nothing is owed and the fund and goals are full), the interest paid until then, the bad months in which the savings run out ("comes up short"; savings that shrink a little every month with nothing getting nearer run out too, only later), and the latest day it is done over the bad months it gets through |
| `T-4` | **Better on every count.** One plan beats another when it is done no later, pays no more interest, comes up short in no more bad months, and is better on one of the three. A plan that is never done is worse than any that is |
| `T-5` | **What is shown.** Today's plan, with how many plain plans beat it; the soonest; the steadiest (short in the fewest bad months); and when there is one, a plan steadier than the soonest and done at most three months after it. Between plans that come out the same, the one with less to remember. It counts the bad months it tried and says nothing about how likely one is |
| `T-6` | **The options beside them** (`GET /plans/{id}/tried`). Each option of a plan is tried like any other plan, on the snapshot of the turn that proposed it (taken again and held to its hash, as for C-1), with the option's amounts as overrides. It is walked twice: as Kako proposed it, then with `plan.leftover` = `next` added, unless the household already says so. The second is shown only when it beats the first (T-4). Beside it goes the money the option gives no job: what is left unplanned on the way, summed over the months until it is done. Every option goes through the same bad months as the plain plans, and says how many of those beat it |

The family with a mother abroad, today's plan beside the steadiest plain plan, which in December is also
the soonest (`tests/test_tried.py`):

| As of | Plan | Mara is home | Interest | Comes up short |
| --- | --- | --- | --- | --- |
| Jun 1, 2026, a ₱70,000 bill | today's | Nov 1, 2027 | ₱32,874.14 | 21 of 34 |
| | keep ₱75,000 first, then everything on the debts | Dec 1, 2027 | ₱44,845.71 | 4 of 34 |
| Dec 3, 2026, a ₱115,500 bill | today's | Jan 3, 2028 | ₱10,250.78 | 14 of 26 |
| | keep ₱100,000 first, then everything on the debts | Jan 3, 2028 | ₱17,389.17 | 6 of 26 |

In June today's plan is itself the soonest, and none of the plain plans beats it on every count on either
day: more cash costs interest. In the demo household (Dec 1, 2026) 44 of the 100 plain plans beat Kako's
own agreed plan on every count. The soonest of them keeps ₱200,000 first, then puts everything on the
debts: done 4 months sooner (Jul 1, 2028 instead of Nov 1, 2028), ₱20,924.91 less interest, and short in
0 of 38 bad months instead of 2. Part of the reason is the 13th-month pay, which the agreed plan leaves
unplanned. Had the household said that what is left over goes on (`plan.leftover` = `next`), its plan
would be done on Aug 1, 2028 for ₱33,378.94 of interest, and 22 plain plans would still beat it.

Session 4's two options, on the snapshot of Dec 1, 2026 that turn read, beside its 100 plain plans and 26
bad months (`tests/integration/test_compare_api.py`):

| Plan | All done | Interest | Comes up short | Plain plans that beat it |
| --- | --- | --- | --- | --- |
| Today's | Jun 1, 2029 | ₱71,426.21 | 4 of 26 | 84 |
| ₱10,000 on the card, the rest in the fund | Oct 1, 2028 | ₱48,273.15 | 1 of 26 | 84 |
| the same, and what is left over goes on | Jan 1, 2028 | ₱26,941.72 | 1 of 26 | 14 |
| All ₱25,050 on the card | Mar 1, 2028 | ₱28,609.08 | 11 of 26 | 50 |
| the same, and what is left over goes on | Jan 1, 2028 | ₱22,418.42 | 11 of 26 | none |

The first option says nothing about ₱399,516.22 that comes in before it is done. One more sentence gives
that money a job, and the option is done 9 months sooner for ₱21,331.43 less interest.

### House rules

A household changes a plan Kako proposed. Some changes are for that month; others say how it wants every
plan to be. A house rule is the second kind, in one of four shapes that code can check, so it is kept every
time and never only remembered. `engine/house_rules.py` holds H-1 to H-3 and the path keeps the rules
(`engine/path.py`); `planning/house_rules.py` writes each one as a sentence. Pure, like the engine. No
model writes a rule or its amount.

| Rule | What it is |
| --- | --- |
| `H-1` | **Four shapes.** `fund_first`: nothing extra on the debts until the savings the household can reach hold so much. `keep_free`: at least so much a month with no job. `at_least` and `at_most`: the least and the most that one debt, account or goal gets a month, on top of a debt's minimum payment. A rule is a fact (`rule.*`), with a date, a source and what replaced it |
| `H-2` | **Kept or broken.** One month's split keeps `fund_first` when nothing extra goes on a debt or the savings, with this month's money in them, hold the amount (never more than the emergency fund is filled to); `keep_free` when what has no job is at least the amount; the other two by what the thing gets. No rule asks for more than the month has, nor anything of a thing that is paid, full or closed. A split **breaks** a rule only when the household's rules together leave a way to keep it |
| `H-3` | **What a change could stand for.** Every rule that Kako's split breaks, and the household's own split keeps, in an ordinary month (13th-month pay comes once a year, so it is left out). What they agreed to before rules nothing out: a family may only now have decided it. When their split breaks a rule they kept until then, a looser amount for that same rule is listed too, though Kako's split keeps it as well: from "at least ₱8,000" to "at least ₱3,000". The amount is one in the household's words, one in its own split, or what the emergency fund is filled to; never one anybody worked out. A model reads the words and picks one of these, or says that it was only for this time, or that the words don't say (`dreaming/read_change.py`) |
| `H-4` | **Kept every month.** The path first places a month's money as the plan says (P-1, P-3, or T-1 for a plain plan), then moves as little as the rules ask. Money for `fund_first` comes off the debts' extra, the last debt first; for `keep_free` and `at_least` off what comes last, goals before accounts before debts, after what had no job; what `at_most` turns away goes to the next open thing. When a month can't keep them all, `at_most` comes first, then `keep_free`, `fund_first`, `at_least` |
| `H-5` | **What it costs.** The plan Kako proposed, walked as it is and again with the rule kept every month, through the same bad months (T-2): when each is done, the interest, and how often the savings run out (T-3) |
| `H-6` | **Proposed.** After a session, dreaming reads each changed plan once, the oldest first and at most 5 a run (`dreaming/rule_store.py`). A rule the words ask for becomes one pending `rule.*` fact from the household's date. Its evidence is all they said about the change (`decision`) and where the amount comes from (`worked_out`, `change:<decision id>`, written by code). It takes the place of a rule of the same shape about the same thing: one still waiting expires, one in force is replaced from the day after it started at the earliest. "Only this time" and "can't tell" propose nothing |
| `H-7` | **Checked by code, twice.** The store works the change out again on the plan's own snapshot, when the rule is proposed and when it is approved, and refuses any `rule.*` fact that doesn't name exactly one change, or that H-3 doesn't list for it. So neither a model nor a caller of the API can write a rule the household's change doesn't show |
| `H-8` | **Doubted.** When the household changes a later plan in a way that breaks a rule it keeps, and doesn't say it was only for that time, Kako asks once whether the rule still holds (a `retract_fact` proposal with their words). A no keeps the rule; a yes ends it, with every amount it had. There is one question at a time about a rule: a new amount closes an open doubt, and nothing is doubted while a new amount waits. If they say no to the new amount, the next change that breaks the rule may ask again |
| `H-9` | **Held against advice.** An option breaks a rule when an ordinary month of its amounts does (H-2). It is shown with the rule named, and with the words of that message that set it aside, if any; those have to be in the message, word for word, and at least three of them. The split code offers instead is the one that moves the least money (H-4) (`agents/house_rules.py`; [architecture.md](architecture.md), "House rules in a session") |

A household with no rule is walked exactly as before: none of its figures moves.

What "fill the savings first" would change in the plan of the family with a mother abroad, on Dec 3, 2026
(`tests/test_house_rules.py`). Mara is home on the same day, Jan 3, 2028, each time:

| Kept first | Interest | Comes up short |
| --- | --- | --- |
| nothing: today's plan | ₱10,250.78 | 14 of 26 |
| ₱50,000 | ₱12,496.70 | 14 of 26 |
| ₱60,000 | ₱13,537.51 | 10 of 26 |
| ₱100,000 | ₱17,389.17 | 6 of 26 |

### The money screen

`GET /api/v1/money` lays out where the household's money stands on its date
(`kako/engine/money.py`, pure, then `kako/planning/money.py` writes it in words). These are not
figures: nothing is stored, no figure's value changes and no agent sees them. Each is worked out
from the same snapshot and run as the figures, with the same rules (no guessing, open entities,
half up to the centavo). A value the snapshot doesn't have stays unknown, and so does every number
built from it.

| Id | What | Definition |
| --- | --- | --- |
| `M-1` | The month's plan, line by line | Take-home pay first (each `income.monthly_net`, by name), then each expense (essential first, largest first), each debt's minimum in strategy order, each extra `plan.allocation` to a debt in the same order, then the allocations to accounts and to goals (only those above ₱0). Each line keeps what is left after it: the pay so far less every line so far. What is left after the last line is F-ALLOC-1, `plan.unallocated` |
| `M-2` | Where each peso goes | The lines of M-1 in four parts: needs (essential expenses), wants (the other expenses), debt (minimums and extras), savings (allocations to accounts and goals), and what isn't planned yet (`plan.unallocated` when above zero). A plan that goes over the pay has no unplanned part and says by how much. Each part's share of the pay is rounded half up to a whole percent |
| `M-3` | Each debt's schedule | F-DEBT-2's months for each open debt, one row each: the month (as-of + *k* months), what was owed, the interest, the payment, the principal (payment − interest) and what is left. The month a paid-off debt's payment rolls in shows the amount rolled in (the payment less its own scheduled payment) and the debt it came from. The totals are the payments, the interest (F-DEBT-2's `debt.total_interest`) and the principal. A debt that never pays off keeps its first 12 months, to show why |
| `M-4` | Where the household stands | What it owns: each open account's `account.balance` and each open goal's `goal.saved_amount` (a goal that waits, with no amount to save and nothing saved, holds no money and isn't listed). What it owes: each open debt's `debt.balance`. Net worth is owned − owed, each with the date its fact took effect |
| `M-5` | The milestones ahead | The emergency fund at its target (F-SAV-3), each debt paid off (F-DEBT-2) and each goal reached (F-GOAL-1, with F-GOAL-3's on track), each with its date and the months until then, soonest first. One already reached, or with no date, is left out |
| `M-6` | The plan before its last change | The latest `valid_from` among the facts M-1 reads (pay, expenses, minimums, allocations) on or before the as-of date. When any such fact took effect before it, M-1 is also worked out the day before, and each line of today's plan says what it was then (`was ₱52,000.00`) or that it is `new` |
| `M-7` | When all of it is done | Only with `plan.leftover` = `next`: M-5's dates count the plan's monthly amounts alone, so the path (P-1 to P-4) also gives the day everything is paid and filled, or the goal that waits is reached. Not said when the path never gets there |

The screen also shows the household's four headline numbers (F-INC-1, F-CF-1, F-SAV-1 and M-4's net
worth), 13th-month pay (`income.thirteenth_month`, in December of the as-of year), the facts that
take effect after the as-of date, and the decisions in force with how many of their assumptions are
to revisit.

### Before and after an option

`GET /api/v1/plans/{id}/compare` sets each of a plan's options beside today's plan, so the
household sees what an option changes instead of reading it (`kako/engine/compare.py`, pure, then
`kako/planning/compare.py` writes it in words; `kako/db/compare_read.py` reads it). Like the money
screen, these are not figures: nothing is stored and no agent sees them.

**Today's plan** is the turn's own run: the snapshot the turn read (its `calc_run.as_of_date` and
`known_at`), taken again. Facts are never overwritten, so it is the same snapshot; its hash must be
the stored run's `snapshot_hash`, or the options are not compared (409) rather than compared on
other facts. **Each option** is that snapshot with the option's allocations (each
`recommendation.allocation` with its entity) as `plan.allocation` overrides from the as-of date,
exactly the what-if the agents ran; any allocation the option doesn't name stays as today's plan
has it. For a replan, today's plan is the plan as it stands after the change the household
approved, so each option is set beside what happens if nothing else changes.

| Id | What | Definition |
| --- | --- | --- |
| `C-1` | What each run reaches | Read from the run's figures, in a fixed order: each open debt in strategy order, paid off (F-DEBT-2's months and `debt.payoff_date`) then its interest (`debt.total_interest`); with more than one debt, the interest on every debt (their sum, unknown when any one is); the emergency fund at its target (F-SAV-3, its date the as-of date + its months); each goal reached (F-GOAL-1), by name; and what is left unplanned (F-ALLOC-1). A payoff or target with no months is **never** reached when its flag is `never_pays_off`, `no_allocation`, or for a goal that waits `runs_out` or `short_after`, and **unknown** for any other reason (a missing fact) |
| `C-2` | What the option changes | Each outcome of C-1 against the same outcome in today's plan. A payoff or target: today's months − the option's, **sooner** when above 0 and **later** when below (better and worse), **reached** where today's plan never gets there (better), **never** where today's plan does (worse), **the same** when equal or both never. Interest: today's − the option's, **less** (better) or **more** (worse). Unknown on either side: nothing to compare. What is left unplanned changes but is neither better nor worse: it is the household's to plan |
| `C-3` | Month by month | Each open debt's schedule with the option (M-3), each month beside its balance in today's plan that month (0 once today's plan has paid it off; none past the first 12 months of a debt today's plan never pays off), and what today's plan still owes in the option's last month. The emergency fund's climb with the option: for each month *k* to F-SAV-3's months (at most 120), the liquid balance (F-SAV-1's) + *k* × the fund's allocation, and what is still short of the target; none when the option puts nothing into the fund, the fund is already there, or there is not exactly one emergency fund |

The session screen shows each option's dates and the interest on every debt (a single debt's own
interest when there is one debt) on its card; a row no run can tell (every value unknown) stays off
the card and in the table.

### Changing an option

An adult can change an option's amounts before accepting it (`kako/planning/changed.py`, pure;
`POST /api/v1/plans/{id}/change` works it out and writes nothing). The engine runs the household's
version on the same snapshot as the option (above), and shows the two side by side.

| Id | What | Definition |
| --- | --- | --- |
| `O-1` | What can be changed | Each debt with something still owed, the emergency fund, each goal with an amount of its own (not one that waits), and anything the option or today's plan pays into |
| `O-2` | The household's version | The option's amounts with the ones typed in their place. An amount is ₱0 or more, typed as 4000, 4,000.00 or ₱4,000. One the option doesn't name and nobody changed stays as today's plan has it |
| `O-3` | What is refused | Amounts that leave less than ₱0 unplanned (F-ALLOC-1), with how much too much they are, or where F-ALLOC-1 has no value; amounts that are the option's own, or another option's of the plan (it is accepted instead). Money left unplanned is the household's to decide |
| `O-4` | What is kept | Accepting it writes the version's amounts as `plan.allocation` facts and one `decision`: every option as Kako proposed it, each turned down for the reason given, and the version, chosen, with `changed_from` naming the option it changed. Its amounts are a `scenario` with its run. It is called by the option it changed and what differs: "A: all extra on the card, but ₱15,050.00 to Credit card and ₱10,000.00 to Emergency fund"; "…, changed by the household" when that is more than 120 characters |

The household's words are read later for a rule they may stand for ([House rules](#house-rules), H-3).

## Validation rules

Checked by code before a write, and as a suite over the whole database in CI.

| Rule | Check |
| --- | --- |
| V-01 | Exactly one `value_*` column is set on a fact, and it matches the attribute's type |
| V-02 | For one entity and attribute, the validity windows of `active` and `replaced` facts never overlap. For `preference.habit`, the same for one situation. The database refuses it too, habits aside (`ex_fact_no_overlap`) |
| V-03 | A replacement chain has no gaps: `replaced_by.valid_from` equals the old fact's `valid_to` |
| V-04 | `replaced_by` and `replaces` agree in both directions |
| V-05 | A retracted fact has `retracted_at` and a reason, and no snapshot after `retracted_at` includes it |
| V-06 | `valid_from` is on or after the entity's `opened_on`, and before its `closed_on` |
| V-07 | Money facts are never negative (a debt is a positive balance). Rates are between 0 and 1 |
| V-08 | Every non-seed fact, decision and life event has an approved proposal; a fact is exactly the write its proposal names, and a proposal writes one fact at most. A seed fact has no proposal and replaces nothing |
| V-09 | Every number in a proposal appears in its quoted evidence (checked before a proposal is stored; what counts as the same number is under `proposal_evidence`). A number worked out from real months is also worked out again from the months it names, then and when it is approved |
| V-10 | Every number in a reply, recommendation, summary or reconciliation text matches a figure of the plan's run or of one of its turn's what-ifs, a fact in its snapshot, a what-if's allocation, or a number the household wrote in the turn (the number check, `agents/numbers.py`). Dates (in any common form, each read as one date), months, years, percentages, counts and spelled-out numbers with a unit ("nine months") are checked too; a value written at a lower precision is the figure rounded half up to it, and a negative figure matches its amount. Other spelled-out numbers aren't checked. Never a match: a number run into letters, one with a multiplier (`150k`, `₱2M`, "12 thousand") or more than 6 decimals. A bare number from the household's message is a count, and an amount only from ₱100. A fact matches by its value and by the date it took effect. In a turn that proposed a change (`propose_change`), its values and dates match too: they are the household's words, checked. In a replan, so do the figures of the run the household last decided on and the old and new facts of each change and decision to revisit. A specialist's summary (read by the orchestrator, and shown in the agents' steps) may name the turn's own refs exactly; the reply, the options and the reason may not. An answer also matches what its turn worked out: a what-if's changed values, another date's figures (`get_figures_on`), history lines (`get_history`), a calculation's result, inputs and constants (`calculate`), and the numbers of a document or a lesson the answer cites in its sources (only then); a sum written in prose matches nothing. A bill compared in the turn (`compare_ways_to_pay`) adds its amount, what each way asks for and costs, the day it brings the goal, and how far the ways stand apart. Every plan tried in the turn (`try_every_plan`) adds how many plans and bad months were tried, the bill and the pause, each plan the agent was given with its day, interest and bad months, how far it stands from today's plan, and what more a month the day set would take |
| V-11 | Every recommendation has at least one `figure` source and one non-figure source (a fact, memory, decision or document) |
| V-12 | `plan.unallocated` is not negative |
| V-13 | Each `meko_link` to a memory points to a memory that exists, and one Kako wrote says what Kako wrote; each to a promoted memory is among the promoted memories Meko lists (its newest 20; one beyond them isn't checked) with the words shared; each to a document is uploaded and hasn't failed to index (`kako meko check`, against Meko, not on every write; it also reports upkeep still owed, an approved promotion not yet shared included) |
| V-14 | Every memory Meko extracted from a session that dreaming has run on is either linked to an approved fact in `meko_link` or deleted; one still waiting on a pending proposal is not yet a failure (`kako dream check`, against Meko, not on every write; it also finds a memory extracted after the run) |
| V-15 | Every `decision_option.tags` value is on the fixed tag list |
| V-16 | At most one active `account.purpose` = `emergency` fact per household on any date |
| V-17 | An amount in an option's label is one its what-if puts somewhere: what a thing gets a month (named, or kept as now), or how much more or less than now. Checked when the answer is handed in: "all ₱25,050.00 on the card" is sent back when the card gets ₱20,000.00 and the fund keeps its ₱5,050.00 |
| V-18 | At most one active `goal.waits_for` fact per household on any date |
| V-19 | An `income.actual` or `expense.actual` fact holds for exactly one calendar month: `valid_from` is its first day and `valid_to` the next month's |
| V-20 | A lesson's terms are ones that could be offered (W-1) with something left to pay later, and its words are one line each with no digits and nothing that can't be seen, so every number in it is one of its terms or its day |
| V-21 | No lesson of the household's own names one of its people, or, in what to ask for, one of its things (a pay, a debt, an account, a goal): checked when it is proposed, offered and shared |

## Worked example: a new job

The Villanueva household, synthetic: Mara (34), Jun (36) and Lia (5). Every figure below is computed
by the engine's formulas; the build checks these numbers in a test.

**Before: plan v2, Sep 15, 2026.** Take-home pay ₱100,000 a month (Mara ₱52,000, Jun ₱48,000).
Expenses ₱76,000, of which ₱70,000 essential. The emergency fund is the account with `account.purpose` =
`emergency`; the household's `preference.debt_strategy` is `avalanche`. Minimum payments ₱14,950 (credit card ₱2,550, car loan
₱12,400). Surplus **₱9,050**. Credit card ₱85,000 at 3% a month; car loan ₱420,000 at 9% a year, so the
card is first in avalanche order. Emergency fund ₱150,000, a runway of **2.1 months** against a 3-month
target, reached in **12 months** at ₱5,050 a month.

The debt question had two options:

| Option | Extra on the card | To the emergency fund | Card paid off in | Interest |
| --- | --- | --- | --- | --- |
| A: all extra on the card | ₱9,050 | ₱0 | 9 months | ₱12,460.10 |
| B: split (chosen) | ₱4,000 | ₱5,050 | 17 months | ₱24,303.62 |
| Minimum only | ₱0 | | 47 months: ₱2,550 only covers the interest, so the balance stands still until the car loan is paid off in month 40 and its ₱12,400 rolls over | ₱111,635.47 |

The household chose B: "Lia starts school and we want cash on hand." Option A is kept with its reason
for rejection. They had already kept a larger cash buffer in August, and in October they chose
to keep cash a third time (for a family trip). After that session dreaming proposed what the three had in
common as a habit (`preference.habit`: keeping part of the extra money when a known expense is coming);
they approved it, and it was promoted to collective memory.

**The event: Nov 20, 2026.** Mara (the speaker on the evidence) reports a new job from Dec 1 at ₱68,000 take-home. Dreaming proposes a
`life_event` (`new_job`, Dec 1) and a `replace_fact`. On approval:

| Fact | `valid_from` | `valid_to` | `status` | `replaced_by` |
| --- | --- | --- | --- | --- |
| Mara's salary, `income.monthly_net` = ₱52,000 | 2026-03-01 | 2026-12-01 | `replaced` | the new fact |
| Mara's salary, `income.monthly_net` = ₱68,000 | 2026-12-01 | null | `active` | null |

The Nov statements set the card at ₱76,880.00, the car loan at ₱401,430.63 and the emergency fund at
₱160,100 (new `debt.balance` and `account.balance` facts, each replacing the last; the Oct statements
did the same).

**After: plan v3, as of Dec 1, 2026.** Income ₱116,000; surplus **₱25,050**. The debt specialist reads
the promoted preference and does not put everything on the card; the orchestrator records the option it
rejected:

| Option | Card extra | Emergency fund | House fund | Card paid off in | Interest |
| --- | --- | --- | --- | --- | --- |
| All extra on the card (rejected: against the household's preference for flexibility) | ₱25,050 | ₱0 | ₱0 | 3 months | ₱4,620.01 |
| Plan v3 | ₱10,000 | ₱10,000 | ₱5,050 | 7 months | ₱9,358.80 |

Runway is **2.3 months** (₱160,100 ÷ ₱70,000), and the 3-month target (₱210,000) is reached in
**5 months**, against 12 in plan v2 at ₱5,050 a month. With the card paid off in month 7, its ₱12,550
rolls to the car loan, which is paid off in 22 months (₱38,914.35 of interest), against 32 months
(₱58,333.22) in plan v2.

**The diff Kako explains (F-DIFF-1):** income +₱16,000 because one fact was *replaced* by the new job;
surplus ₱9,050 → ₱25,050; card extra ₱4,000 → ₱10,000; emergency target in 5 months, not 12; a new
₱5,050 a month for the house. The three decisions of Sessions 1 to 3 (the bigger buffer, "split the
surplus" and keeping it) each rested on Mara's old salary, so all three are listed **to revisit**, and
plan v3 explains why it still leans toward flexibility, citing the promoted preference and the October
session where it was learned. (Session 4's replan, on Nov 20, compares against the latest decision,
Session 3's of Oct 18: the decision the household last made.)

## Demo dataset

`data/demo-household/` holds the synthetic household as files. `kako demo load` loads them through the
same fact store a real household uses (`backend/src/kako/demo/`), in one transaction, into a database
that doesn't hold the household yet:

- `household.csv`, `people.csv`, `entities.csv`: who the household is and what it has. An entity is
  named by a short key (`card`, `mara_salary`) that the other files use.
- `facts.csv`: the seed, the household before session 1, with `valid_from` dates from March 2026. Seed
  facts have `source_kind` `seed` and no proposal, and are recorded at midnight UTC on the household's
  `as_of_date` (Aug 1, 2026).
- `changes.csv`: what happened after, in order of `recorded_at` (with its time zone). Each row is one
  proposal an adult approved (`decided_by`): a new or replaced fact, a habit, or a life
  event, with the explanation the household saw. Loading writes the approved proposal, then exactly
  the fact it names (V-08); a fact may name the life event it belongs to. `--through` stops the replay
  at a point in the story (without it, only the seed is loaded). The 20 changes are the worked example:
  the buffer for the roof (row 19, Aug 15) and its stop in Lia's enrolment month (row 20, Sep 12), plan v2 (Sep 15), the Oct and Nov statements, the habit found in October (row 6, from Oct 18,
  Session 3's day), the new job (Nov 20) and plan v3 (Dec 1). The sessions write
  row 19 (session 1), rows 1 and 2 (session 2) and rows 10 and 11, the new job (session 4): their
  `source_ref` is the session's turn. A `seq` names a row; the file's order is by time.
- `decisions.toml`: the decisions of the story, each written right after the change it follows
  (`after`, a seq, at the same `recorded_at`) or, with no `after`, in its own moment, in time order
  with the changes (it may not share a change's `recorded_at`): its session's title and date, who
  decided (an adult),
  the question, the reasoning and quote in the household's words, the chosen option's label, the date
  it takes effect, and every option with its tags (from `decision_option.tags`' fixed list) and, for
  each rejected one, the reason. Loading writes a session row, then a `decision` proposal approved by
  that person at that moment, with the facts it rests on as known then. Three decisions, each
  choosing cash on hand with a family cost coming: Jun's "B: bigger buffer" in Session 1 (Aug 15, the
  roof), Mara's "B: split" in Session 2 (Sep 15, Lia's school) and Jun's "B: keep the split" in
  Session 3 (Oct 18, the trip in November). Session 4's replan lists all three to revisit. `kako demo
  load` writes them from this file; in demo mode each session makes its own by accepting an option, and
  is checked against this file (who, when, the words, and which way the option leans; its label is the
  recording's).
- `learning.toml`: what dreaming learns in the story between sessions, for demo mode (`kako demo
  run`): the session it dreams over (Session 3) and when, the `changes.csv` row its habit must be
  (row 6, which demo mode leaves out of the load and lets dreaming propose; its `decided_by` approves
  it at its `recorded_at`), its `recording` (the dreaming run's model calls), and who confirms the sharing and when (`promote`, Jun at 9:30 PM on Oct
  20). Demo mode plays it before the first session after that time: the dreaming run (one model call
  reads the session, then the finder and the checker), the approval, each `promote` it offers approved with its second
  confirmation, and each shared in Meko. Checked against the story when read.
- `statements/*.csv` (synthetic monthly bank, card and loan statements, cited by each statement fact's
  `source_ref`, and uploaded to the knowledge base),
- `kb/*.md` (planning rules and plain-language reference: 13th-month pay, SSS, Pag-IBIG, emergency funds).

Money is written in pesos with two decimals and read as exact centavos; a rate is a decimal fraction.
Every file is checked before anything is written, and an error names the file and line.

- `sessions/*.toml`: the scripted sessions demo mode replays (`backend/src/kako/demo/sessions.py`). Each
  names its title, the household's date (`on`), what Kako knew then (`known_at`, with its time zone, so
  a database holding the whole story answers as it would have then), its recording (a file name in
  `data/recorded/`), for a session after what dreaming learned a second one made without it
  (`recording_without`), and its turns, each with the speaker (a key in `people.csv`), a seed unique across
  the sessions, and the message. A turn may also name its own `known_at` (never before what the
  session knew already), and an `approve` step after it: `{ by = <an adult's key>, at = <time with its
  zone> }`, the adult approving everything the turn proposed, at that moment in the story, or an
  `accept` step: `{ by, at, words, amounts }`, the adult accepting the option that leaves the household
  with exactly those amounts a month (by entity key, in pesos), for the reason in `words`, as "Accept
  this option" does. It must be the session's decision in `decisions.toml`. The option is found by its
  amounts, not its label, which a model writes; when no option has them, the replay stops. `ends`, when
  the session names it, is the time it ends and is dreamed over, from the same recording. A session
  whose approvals and choices write rows of `changes.csv` lists them in `writes` (their seq): each is a fact or a
  life event recorded at one of its approvals, a life event's facts go with it, and no two sessions
  write the same row. Demo mode tells the story in time order: it
  loads what comes before each session, without the rows the sessions write, and after a session checks that its
  own approved proposals wrote each one as the row has it (kind, entity, attribute, value, date). On a
  database that holds them already, the session isn't replayed again. Four are written:
  Jun's in August and October, Mara's in September, and both of them in November.

`data/recorded/` (beside the demo folder) holds recorded model responses, keyed by turn seed,
agent and call number, and checked against each request's digest when replayed: `session-1.json` to
`session-4.json` for the four sessions and `learning.json` for dreaming over Session 3 (`kako demo
record <name>` records one, on an empty database, after replaying what comes before it), and `test-set-specialists.json` and `test-set-single.json` for the agent test set. Each
recording is logged in `docs/tuning-log.md`. `data/test-set/questions.toml` is the agent test set:
each question's date, `known_at`, message, why it is in the set and what a good answer must hold
(`backend/src/kako/evals/`); `data/test-set/results/` keeps each architecture's last full run.
`data/dreaming/labelled.toml` is dreaming's labelled set: scripted sessions on the demo household, each
with its date, `known_at`, the turns (who said what) and the proposals dreaming must make (`expect`), may
make (`maybe`) or must not make. `kako dream eval` scores it (`backend/src/kako/evals/dreaming.py`) from
the recording `data/recorded/dreaming.json`, or on Foundry with `KAKO_MODEL_MODE=record`; `--save` keeps
the last run in `data/dreaming/results.json`.
`data/dreaming/next-choices.toml` is the next-choice test: for each habit household of
`data/dreaming/habits.toml`, two later choices with their options, the one the household chose and
whether its habit applies, none of which a model is shown. `kako dream next` scores it
(`backend/src/kako/evals/next_choices.py`) from `data/recorded/next-choices.json`.
`data/test-set/lessons.toml` is the three-way test: the lessons a family shared, with how each went, and 14
bills with the one right way to pay each, 6 of them traps where the lesson at hand isn't it. `kako
lesson-test` scores it (`backend/src/kako/evals/lesson_test.py`) from `data/recorded/lesson-test.json` and
what Meko answered in it, `lesson-test-found.json`; `--save` keeps the last run in
`data/test-set/results/lessons.json`.

### The family with a mother abroad

`data/homecoming/family/` holds a second made-up household in the same files, for a database of its own
(`kako demo load --data ../data/homecoming/family --through 2026-12-03T20:00+08:00`). Mara works abroad
and sends most of the income; Jun is at home with their daughter Lia; Mara's brother Carlo gives a
share. Mara has said she will be home for good by Christmas 2027. The goal waits for the debts and for six
months of expenses ("The path"). To ask Kako about them in a session, set `KAKO_DOCUMENTS_DIR` to the same
folder: without it, answers read the demo household's statements. The load says so.

- `months.csv` and `months/2026-06.csv` to `months/2026-11.csv`: the six months they kept. Each file lists
  every amount that came in or went out (`date`, `entity`, `description`, `amount`), and `months.csv` says when
  each month was added and by whom. Loading adds the rows up, line by line, and writes the sum as that
  month's `income.actual` or `expense.actual`, one approved fact a line. A row outside its month, a line that
  isn't an income or an expense, a negative amount and a month added before it is over are refused. A line
  with no row that month gets no fact; a row of 0.00 says nothing was spent.
- `changes.csv` and `statements/`: the two debts' statements, month by month. The books balance: what came
  in, less what went out, is what the debts were paid, to the centavo (`tests/test_family.py`).

| Asked on | With | Mara can come home |
| --- | --- | --- |
| Jun 1, 2026 | what the family told Kako | Nov 1, 2027 |
| Dec 3, 2026 | the same numbers, and the balances six months later | Jan 3, 2028 |
| Dec 3, 2026 | food, utilities and Lola's medicine at the average of their real months | **May 3, 2028** |
| Dec 3, 2026 | every line at its average over the better half of the months, then the worse half | May 3 to Jun 3, 2028 |

Uniforms and shoes in June and a smaller share from Carlo in August change no number: one odd month
doesn't make the average the better guide (R-3).

No real person, bank, employer or account. Names are fictional; amounts are plausible, not sampled.
