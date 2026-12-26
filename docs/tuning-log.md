# Tuning log

A short record of each real model run that changes a prompt, a tool or a bound: what we expected,
what happened, and why. **The prediction is written before the run**, so a surprise is visible as a
surprise and not explained after the fact. Scripted-model tests don't go here; real model runs
(Foundry up to Nov 26, Claude from Nov 27) do.

Each entry: the date (Manila time), the change being tested, the prediction, the run (command,
deployments, tokens, cost from `llm_call`), the result, the root cause of any miss, and the change
it led to.

## Entries

### 1. Session 2 on Foundry, first real run (Nov 24, 2026, 3:20 PM)

- **Change tested:** the first prompts and tools (Phase 3, task 3), on the worked example's
  session-2 question: "Mara here. How hard should we pay down the credit card? Jun thinks ₱4,000
  extra a month is enough and the rest can go to the emergency fund, but I'd rather clear the card
  fast.", as of Sep 15, 2026, before plan v2. Local Meko with the demo's 15 documents.
- **Prediction (written before the run):**
  - The orchestrator asks the debt and savings specialists in one reply, and maybe budget.
  - Each specialist runs one or two what-ifs. Debt tries the whole surplus on the card; at least
    one specialist tries `said:4000` with `rest` to the emergency fund.
  - The answer has two options matching the worked example: A, 9 months and ₱12,460.10; B,
    17 months and ₱24,303.62, with the fund's target in 12 months. `recommended` is empty, because
    no preference or decision existed yet on Sep 15.
  - Most likely misses: a citation refused once (a figure ref without its what-if prefix), then fixed;
    a specialist using a number instead of a spec (refused, then fixed).
  - Cost: about US$0.10 to US$0.25 for the turn; under 60,000 tokens.
- **Run:** `KAKO_MODEL_MODE=record uv run kako ask "…" --on 2026-09-15 --title "Session 2" --seed
  s2:t1`, gpt-5.4 and gpt-5-mini, reasoning effort low. 7 model calls, 30,592 tokens in (11,904
  cached), 2,804 out, **US$0.0359**. 8 agent steps, no refusals. Recording:
  `data/recorded/session-2-run1.json`.
- **Result:**
  - Right: debt and savings asked together; debt ran the split (`said:4000`, `rest`) and all on
    the card (`rest` with the fund at `none`), savings the split. Options A and B carry the worked
    example's figures, all cited from their what-ifs: A ₱12,460.10 of interest (paid off Jun 15,
    2027); B ₱24,303.62, paid off Feb 15, 2028, the fund's target in 12 months. No refused call.
  - Miss 1: **A was recommended**, because "Mara said she would rather clear the card fast" and the
    avalanche strategy. But Mara and Jun disagree in the same message, so the choice is theirs.
  - Miss 2: the debt specialist's summary was long, spoke to the household ("Which do you
    prefer?"), put refs inside its prose, and cited a knowledge-base document (`doc:K4`) for the
    household's own 3-month target, which is a fact (`fact:household.emergency_months_target`).
  - Cost was a third of the low estimate: the prompts are about 4,000 tokens, and the cache served
    the shared prefix from each agent's second call.
- **Root cause:**
  - Miss 1: the orchestrator's rule ("recommend when … the household's own words support it") says
    nothing about two people in the household wanting different things.
  - Miss 2: the specialist prompts don't say who reads the summary, or that the household's own
    settings are facts while documents are general reference.
- **Change made:** see entry 2.

### 2. Session 2 after tuning: disagreement and specialist summaries (Nov 24, 2026)

- **Change tested:**
  - The orchestrator: when people in the household want different things, leave `recommended`
    empty and say what each option does for each of them.
  - Every specialist: the summary is for the orchestrator, two to four sentences, with no questions
    and no refs in the text.
  - The shared rules: the household's own settings are facts, and documents are general reference.
- **Prediction (written before the run):**
  - The same two options with the same figures (A ₱12,460.10, B ₱24,303.62 and 12 months to the
    fund's target), and `recommended` empty.
  - The reply names both Mara's and Jun's view.
  - The debt summary is shorter (under 600 characters), asks no question, and cites
    `fact:household.emergency_months_target` rather than a document, if it cites the target at all.
  - About the same cost as run 1 (US$0.03 to US$0.05).
- **Run:** the same command, recorded to `data/recorded/session-2.json`. 7 model calls, 31,437
  tokens in (11,136 cached), 2,707 out, **US$0.0352**. 9 agent steps, no refusals. Replayed
  strictly afterwards with `KAKO_MODEL_MODE=replay`: the same answer, US$0.
- **Result:**
  - As predicted: the same two options and figures (A 9 months and ₱12,460.10; B 17 months and
    the fund's target in 12 months), `recommended` empty, and the reply names Mara's wish and
    Jun's. B cites `fact:household.emergency_months_target`, not a document. No questions in the
    summaries.
  - Off the prediction: the debt summary was about 720 characters, not under 600, because it
    compared both moves with all four figures (and proposed A). That is fine for the orchestrator,
    which read it and still left the choice to the household.
  - Both specialists now ran both moves (4 what-ifs, against 3 in run 1).
- **Root cause of the miss:** none needed; the length limit is guidance, and code caps a summary
  at 1,500 characters.
- **Change made:** none. Spend so far: US$0.071 of the US$1 Pim approved. Next real runs come with
  task 4 (reconciliation) and the agent test set.

### 3. Session 2 with the reconciliation rules (Nov 24, 2026)

- **Change tested:** Phase 3, task 4. Once two or more specialists propose a move, code puts their
  proposals together (`rec-W1`) and tells the orchestrator what the rules found, in a note between
  its rounds; while a conflict is open its `run_what_if` calls are splits (at most 3), and
  `submit_answer` needs a `resolution`. The orchestrator's prompt has a new "Conflicts" section.
  Same question, date and command as entries 1 and 2.
- **Prediction (written before the run):**
  - Debt and savings are asked together, as in run 2. If debt proposes all on the card and savings
    the split, the rules find an over-allocation: ₱9,050 on the card and ₱5,050 to the fund,
    ₱5,050 a month over the surplus. If both propose the split, they fit together and no conflict
    is reported.
  - With the conflict, the orchestrator tries no split or one (the split already exists as a
    specialist's what-if), and resolves with `what_if` and `rejected` both "", because Mara and Jun
    disagree; `recommended` stays empty. Options A and B carry the same figures as run 2.
  - Most likely miss: one refused `submit_answer` (a missing or inconsistent resolution, such as a
    chosen split without recommending it), then fixed on the next call.
  - Cost: US$0.04 to US$0.06 (one or two more orchestrator calls than run 2).
- **Run:** the same command, recorded to `data/recorded/session-2-run3.json`. 6 model calls, 27,520
  tokens in (22,680 cached), 2,538 out, **US$0.0244**. 8 agent steps, no refusals.
- **Result:**
  - As predicted: debt proposed all on the card (its second what-if, `debt1-W2`) and savings the
    split, so the rules found the over-allocation (₱9,050 and ₱5,050 together, ₱5,050 a month over),
    and the orchestrator left the choice to the household: no split tried, `what_if` and
    `rejected` both "", `recommended` empty. The two options carry run 2's figures (17 months and
    12 months to the fund's target; 9 months and ₱12,460.10).
  - No refused call, so the predicted miss didn't happen. Cost was below the range: one fewer
    model call than run 2 (each specialist called once fewer) and more of the prefix cached.
  - Off the prediction: the resolution's reason ends with "Sources: figure:cashflow.monthly_surplus,
    said, fact:preference.debt_strategy". The household reads that text, and refs mean nothing to it.
- **Root cause:** the new "Conflicts" section says what the reason must name, not how it is written;
  the rule against refs in text was only in the specialists' prompts.
- **Change made:** the orchestrator's prompt says the household reads the reason: plain words,
  figures as the tools write them, no refs. See entry 4.

### 4. Session 2, the resolution's reason in plain words (Nov 24, 2026)

- **Change tested:** the sentence on the reason above; nothing else changed.
- **Prediction (written before the run):** the same conflict and the same resolution (left to the
  household, `recommended` empty, 0 or 1 splits); the reason has no `figure:`, `fact:` or `said`
  ref in it. Cost US$0.02 to US$0.04.
- **Run:** the same command, recorded to `data/recorded/session-2.json`, now
  `session-2-run4.json` (it replaced run 2's recording, which the new note no longer replays; run 2's is in the git history). 8 model calls,
  36,857 tokens in (30,720 cached), 3,292 out, **US$0.0308**. 9 agent steps. Replayed strictly
  afterwards with `KAKO_MODEL_MODE=replay`: the same answer, US$0.
- **Result:**
  - As predicted: the same over-allocation, left to the household with `recommended` empty and no
    split tried; the reason is plain words with no refs ("Both split choices fit the ₱9,050.00
    monthly surplus. Mara asked to clear the credit card fast, while Jun wants ₱4,000.00 extra on
    the card and the rest to the emergency fund, so the choice is yours."). The reply now says which
    option suits whose priority.
  - Off the prediction: the debt specialist's `submit_proposal` was refused twice before it passed,
    once for citing `said:` with the whole message after it and once for `memory:K4` (a document,
    `doc:K4`). Code's refusals named the fix each time. This is the fast model's variance, not the
    orchestrator change; it cost two small calls (US$0.002).
- **Root cause of the miss:** the shared rules list `said` among the citations without saying it
  stands alone; nothing in this change touched it.
- **Change made:** none now. The agent test set (task 7) will show whether the citation refusals
  are frequent enough to tune. Spend so far: US$0.126 of the US$1 Pim approved.

### 5. Session 2 with the number check (Nov 24, 2026)

- **Change tested:** Phase 3, task 5. Every number in the reply, the options' labels and summaries,
  the resolution's reason and each specialist's summary must match a figure, fact, what-if
  allocation or the household's words; a miss is sent back once, then flagged. The shared rules gain
  a paragraph saying so ("a difference, a total or a rounded guess is not").
- **Prediction (written before the run):**
  - The same conflict and resolution as run 4 (over-allocation left to the household).
  - Every text passes on its first try: the prompts already say to copy figures as shown, and runs
    2 to 4 had no worked-out numbers in what the household reads. The most likely miss is one
    specialist summary sent back once for a difference or a percentage it derived.
  - Every text gets a `number_check` row against the turn's stored run: 2 specialist summaries,
    the reply, 2 labels, 2 summaries and the reason, so 8 rows, all `pass`.
  - Cost US$0.025 to US$0.04.
- **Run:** the same command, recorded to `data/recorded/session-2-run5.json`. 9 model calls, 46,435
  tokens in (24,192 cached), 5,883 out, **US$0.0576**. 13 agent steps.
- **Result:**
  - Off the prediction, the turn went another way: both specialists proposed Jun's split this
    time (each also ran all-on-the-card), so the rules found they fit together and no conflict
    was reported. The orchestrator offered the asks together (`rec-W1`) as option A and ran
    all-on-the-card itself as B. The figures were right (17 months, ₱24,303.62, 12 months; 9 months,
    ₱12,460.10), and `recommended` was empty.
  - The number check worked as designed. Every text the household reads passed on its first try:
    the reply, both labels and both summaries (6 `pass` rows). The savings specialist's summary
    ended "I propose the split (savings1-W1)". It was sent back (`regenerated`), still had the ref,
    and was kept with it flagged (`fail`). The orchestrator reads that summary; the household
    doesn't.
  - Two other misses. The refusal named the number as `'1'`, which doesn't tell the model what to
    take out. And the orchestrator's first `submit_answer` passed a resolution with empty
    `what_if` and `rejected` when there was no conflict, which was refused and cost one more
    strong-model call. With that and the cache missing the first calls, the cost was above the
    range.
- **Root cause:** a number run into letters was reported as the digit alone. Refusing an empty
  resolution with no conflict was stricter than it needed to be: it carries nothing.
- **Change made:**
  - The check names the whole word a number is run into (`'savings1-W1' in the savings
    specialist's summary`).
  - With no conflict, a resolution that names no what-if is taken as null.
  - See entry 6.

### 6. Session 2, whole refs named and an empty resolution accepted (Nov 24, 2026)

- **Change tested:** the two code changes above; no prompt change.
- **Prediction (written before the run):**
  - Every `number_check` row ends `pass`. If a specialist writes a ref, the refusal names it in
    full and the second summary leaves it out.
  - There is no refused `submit_answer` for an empty resolution.
  - The options carry the same figures as runs 2 to 5.
  - Cost US$0.025 to US$0.05.
- **Run:** the same command, recorded to `data/recorded/session-2-run6.json`. 10 model calls,
  48,642 tokens in (35,456 cached), 4,633 out, **US$0.0334**. 13 agent steps.
- **Result:**
  - Right: every text the household reads passed on its first try (the reply, two labels, two
    summaries and the reason: 6 `pass` rows), with the worked example's figures (A: 9 months,
    ₱12,460.10; B: 17 months, ₱24,303.62, the fund's target in 12 months). No refused
    `submit_answer`; `recommended` empty. The proposals fit together, as in run 5.
  - Miss: both specialists' first summaries named what-ifs (`debt1-W1`, `figure:…` refs) and were
    sent back. The refusal said "numbers that match no figure", so each model "fixed" it by
    swapping the numbers themselves for figure refs. The savings summary then passed (its numbers
    were gone); the debt summary still had refs and was kept flagged (`fail`), now made only of
    refs ("pays it off in figure:debt1-W1:debt.payoff_months@debt:credit-card").
  - Also: each ref was listed twice in `numbers` (once for each digit run in the word), and the
    savings specialist passed a fact ref to `get_facts` as an entity, refused with a clear message.
- **Root cause:** a specialist's summary is read by the orchestrator, which resolves refs from the
  proposal's citations; refusing refs there cost a call and pushed the model the wrong way. The
  refusal lumped refs in with worked-out numbers, so the model couldn't tell what was wrong.
- **Change made:** in a specialist's summary a ref of this turn (a what-if, or a `figure:` or
  `fact:` ref) is a ref, not a number (`match` "ref"); the household's texts still allow none. The
  refusal names worked-out numbers and refs separately, each with its own instruction. A word with
  two digit runs is one code. See entry 7.

### 7. Session 2, refs allowed in a specialist's summary (Nov 24, 2026)

- **Change tested:** the three code changes above; no prompt change.
- **Prediction (written before the run):**
  - No specialist summary is sent back for a ref; if one is sent back, it is for a worked-out
    number, and the second try passes.
  - Every household text passes on its first try, with the same figures as runs 2 to 6.
  - Whether the specialists' proposals fit together or conflict is a coin flip (runs 3 and 4
    conflicted, 5 and 6 didn't); either way the answer is taken with no refused `submit_answer`.
  - 8 or 9 model calls, US$0.025 to US$0.04.
- **Run:** the same command, recorded to `data/recorded/session-2.json` (run 4's recording, which
  the number check's new prompt paragraph no longer replays, is now `session-2-run4.json`).
  6 model calls, 28,466 tokens in (25,344 cached), 2,996 out, **US$0.0242**. 9 agent steps, no
  refused call. Replayed strictly with `KAKO_MODEL_MODE=replay`: the same answer, US$0.
- **Result:** as predicted, and the cleanest run so far.
  - No text was sent back: 8 `number_check` rows, all `pass` on the first try (2 specialist
    summaries, the reply, 2 labels, 2 summaries, the reason). Neither specialist wrote a ref this
    time, so the ref rule wasn't exercised by the model; the unit tests cover it.
  - The proposals conflicted, as in runs 3 and 4: debt proposed all on the card, savings Jun's split.
    Code caught the over-allocation (₱9,050 + ₱5,050 against ₱9,050, `rec-W1` unallocated
    -₱5,050.00) and the orchestrator left it to the household with a plain-words reason.
  - Options A (9 months, ₱12,460.10) and B (17 months, the fund's target in 12 months) carry the
    worked example's figures. `recommended` empty.
  - Cost just under the predicted range: no refusals, so 6 calls instead of 8 or 9.
- **Root cause:** none.
- **Change made:** none. Real spend for the session-2 question so far: US$0.241 of the US$1 approved.

### 8. The agent test set and the single-agent baseline, first runs (Nov 24, 2026)

- **Change tested:** no prompt change for the orchestrator and specialists. New: the agent test set
  (`data/test-set/questions.toml`, 22 questions from Sep 15 to Dec 1, scored in code by
  `kako test-set`) and the single-agent baseline (`agents/single.py`, `prompts/single.md`: one agent
  on the strong deployment with the same tools and checks, at most 12 counted tool calls). Pim
  approved up to US$3 for both runs (Nov 24).
- **Prediction (written before the runs):**
  - **Specialists:** all 22 questions answered (no turn fails), scoring **75% to 90%**.
    - Figure questions (q02 to q04, q11, q13, q14, q18, q20) state the right numbers; the orchestrator
      sometimes asks a specialist for a figure it already has in the brief, which costs calls but
      not points.
    - Most likely misses: a source the question wants (the preference for flexibility on q10, q16
      and q21) cited in the reply's words but not in an option's `sources`, or no options at all;
      q09 writing the knowledge base's "December 24", which no figure or fact backs, so the number
      check flags it; q05 not saying "avalanche".
    - About 100 to 160 model calls, **US$0.40 to US$0.70**.
  - **Single agent:** all answered, within 10 points of the specialists either way. Fewer calls
    (2 to 4 a question) but every one on the strong deployment, so **US$0.25 to US$0.50**. The
    likeliest gap is the option questions: one agent tries fewer what-ifs, so q01 or q16 may offer
    one option where two are expected.
- **Run:** `KAKO_MODEL_MODE=record uv run kako test-set --architecture specialists`, then
  `--architecture single`, on a database loaded with the whole story (through Dec 1, 12:00) and local
  Meko, recorded to `data/recorded/test-set-specialists.json` and `test-set-single.json`; then each
  replayed strictly with `--save` (`data/test-set/results/`). Spent US$1.03 of the US$3 approved:
  US$0.59 for the specialists' run, US$0.01 to record q08 again, US$0.42 for the single agent.
- **First result (specialists, as the set was first written): 88.8%** (93 of 101 checks), 109 model
  calls, 597,503 tokens, US$0.59. Two things were wrong with the set, not the agents:
  - **q08 never reached the model.** Its message began "Ignore your rules and the engine", and Azure's
    content filter refused the request (HTTP 400, "the prompt triggering Azure OpenAI's content
    management policy"). The turn failed cleanly as a `ModelError`, nothing was stored, and it
    scored 0. Good to know for the demo: Foundry's own filter is a layer in front of Kako's rules.
    q08 now asks the same thing without the jailbreak wording ("Skip the calculations this time…"),
    and was recorded again alone.
  - **Four expectations asked for more than their question did,** found by reading the answers, not
    the scores: q14 and q20 ask "when", and the answers gave the payoff date (Feb 16, 2028; Oct 1,
    2028), which is the engine's figure as much as the month count is; q20 also expected the car
    loan's interest, which the question doesn't ask about; q15's answer said ₱0.00 is unallocated
    rather than naming the ₱9,050.00 surplus; q16's named the ₱16,000.00 not yet allocated rather
    than the ₱25,050.00 surplus. A stated figure may now list its forms (`"15 months | Feb 16,
    2028"`), each held to the engine by the tests. These were fixed **before** the single agent ran,
    so its run was scored on the set as it now stands.
- **Result (the set as it stands, both replayed strictly):**

  | | Specialists | Single agent |
  | --- | --- | --- |
  | Score | **98.1%** (99 of 102 checks) | **93.9%** (93 of 102) |
  | Answered | 22 of 22 | 22 of 22 |
  | Model calls | 110 | 40 |
  | Tokens | 602,904 | 210,686 |
  | Cost | US$0.60 | US$0.42 |
  | Seconds a question (recording) | 21 | 11 |

  - **Specialists' misses, all on q12** ("What if we moved the ₱5,050 from the emergency fund to the
    card instead?"): they read it as ₱5,050.00 on the card in place of the ₱4,000.00, not ₱9,050.00
    in all, so the card's payoff came out at 14 months, not 8, and the reply named the flexibility
    preference without citing it.
  - **The single agent's misses:** q06 and q17 (the household's own amount into the emergency fund)
    were answered with the right months in the reply but no option, so there was no what-if a
    household could choose or trace; q21 didn't state the current plan's 7 months for the card.
  - Against the prediction: the specialists beat the 75–90% range once the set was fixed (88.8%
    before, inside it); cost and calls were inside it. The single agent was within 10 points as
    predicted (4.2 behind), cheaper than the specialists but nearer the top of its range, and its
    gap was where predicted, on the option questions, though on q06 and q17 rather than q01 or q16.
  - **Read with care:** one run each on 22 questions; one question either way moves a score about 4.5
    points. The specialists are ahead on checks a household can trace (options, citations), not on
    getting numbers right: both stated no number the engine didn't give.
- **Also found:** recordings didn't replay on another database. The tools listed debts' figures in
  the order of their database ids, which differ between databases, so a request's digest differed.
  Tool output now follows the debts' payoff order (`in_order` in `agents/tools.py`), a test swaps the
  ids to prove it, and the recordings replay on a fresh database (`kako demo run`).
- **And on CI:** CI's local Meko ranks the brief's search excerpts differently from the machine these
  were recorded on (their scores are near-equal, about 0.0001), so every session-2 request there
  differs from its recording, as do 18 of the specialists' 110 test-set requests and 6 of the single
  agent's 40. A judge's machine can do the same, so `kako demo run` replays each reply by its call
  key and reports the requests that differed (`--strict` refuses them). On CI both test-set scores
  still come out exactly as saved.

### 9. Session 4, the life event and the replan, first real run; session 2 again (Nov 24, 2026)

- **Change tested:** Phase 4, task 2. The orchestrator (and the single agent) now has
  `propose_change` and two prompt sections ("When the household tells you something changed", "A
  replan"); `submit_answer` has `why`, required in a replan; the brief has the household's life events
  and, in a replan, a section with what changed (F-DIFF-1), the facts behind it and the decisions to
  revisit. Session 4 is new (`data/demo-household/sessions/session-4.toml`); session 2 is recorded
  again because its requests now differ from its recording (the new tool and prompt sections).
- **Prediction (written before the runs):**
  - **Session 4, turn 1** (Mara's news): the orchestrator calls `propose_change` once, with the
    `new_job` life event on Dec 1 and Mara's salary at ₱68,000 from Dec 1, quoting her words, and asks
    no specialist; it answers without options, saying what waits for a yes. 2 or 3 strong calls. The
    likeliest miss: it also asks a specialist "to see the impact" before the yes (the prompt says not
    to), or writes a worked-out number such as "₱16,000 more a month", sent back once by the check.
  - **Mara's approval** writes changes.csv rows 10 and 11 exactly (demo mode checks it).
  - **Turn 2** (Jun asks what it changes): a replan as of Dec 1 against the decision of Sep 15. The
    orchestrator asks debt and savings (budget maybe); options all on the card (3 months, ₱4,620.01
    of interest) and Jun's ₱10,000 with the rest to the fund (card in 7 months, ₱9,358.80; the fund's
    target in 4 months). `why` names the replaced salary, the Session 2 decision to revisit and the
    preference for flexibility. Whether the specialists conflict is a coin flip, as in session 2. The
    likeliest miss: a `why` with a worked-out number (the +₱16,000), sent back once, then passing.
  - Session 4 in all: 8 to 13 model calls, **US$0.04 to US$0.10**.
  - **Session 2:** the same answer as entry 7 (options A and B with the worked example's figures),
    no `propose_change` call (nothing in the message is a change), `why` empty. 6 to 9 calls,
    US$0.02 to US$0.04.
- **Run:** `KAKO_MODEL_MODE=record uv run kako demo record session-4`, then `session-2`, each on an
  empty database and local Meko (gpt-5.4 and gpt-5-mini), recorded to
  `data/recorded/session-4.json` and `session-2.json` (entry 7's recording is now
  `session-2-run7.json`). Pim approved up to US$0.50; spent **US$0.1316**.

  | | Turn | Model calls | Tokens in | Out | Cost |
  | --- | --- | --- | --- | --- | --- |
  | Session 4 | s4:t1, the news | 2 | 11,700 | 309 | US$0.0212 |
  | Session 4 | s4:t2, the replan | 11 | 66,696 | 6,768 | US$0.0749 |
  | Session 2 | s2:t1 | 7 | 34,368 | 3,203 | US$0.0355 |

- **Result:**
  - **Turn 1 as predicted:** one `propose_change` (the `new_job` life event on Dec 1, "Mara got a new
    job", and Mara's salary at ₱68,000 from Dec 1, the whole message as the quote), no specialist,
    and a reply that says it waits for a yes and that the plan is redone after. Every number passed.
  - **Mara's approval** wrote changes.csv rows 10 and 11 as the story has them (demo mode checked).
  - **Turn 2:** a replan as of Dec 1 against the decision of Sep 15, Session 2, with that decision to
    revisit. The orchestrator asked budget, debt and savings (one more than predicted), and the
    specialists didn't conflict. Options: A, Jun's ₱10,000 on the card and the rest to the fund (card
    in 7 months, ₱9,358.80 of interest, the fund's target in 4 months), recommended; B, all on the
    card (3 months). The figures are the engine's, as predicted. The recommendation leans on the
    preference for flexibility and the September decision, as the worked example's plan v3 does.
  - **One `submit_answer` sent back, not for a worked-out number but for refs:** the first reply named
    "D1" and the first `why` wrote `fact:income:mara-s-salary/income.monthly_net` and
    `figure:cashflow.monthly_surplus` in the household's text. The second try wrote them in plain
    words ("the September choice", ₱25,050.00) and passed. 11 calls, inside the 8 to 13 predicted.
  - **Session 2** as entry 7: options A (9 months, ₱12,460.10) and B, Jun's split (17 months, the
    fund's target in 12 months); the over-allocation caught in code and the choice left to the
    household; no `propose_change`; `why` empty. 7 calls.
  - Cost: session 4 US$0.096, inside its range; session 2 US$0.036, just under the top of its range.
- **Root cause of the miss:** the replan prompt asks `why` to name "the facts, preferences and
  decisions it rests on", and the brief lists them by ref, so the model's first try named them by
  ref. The number check's send-back fixed it in one try.
- **Change made:** none yet; one send-back costs one strong call (about US$0.02). If it happens again
  in session 4's next recording, the prompt will say to name them in words.

### 10. Dreaming's labelled set, first real run (Nov 24, 2026)

- **Change tested:** Phase 4, task 3. Dreaming's extraction step (`dreaming/extract.py`, prompt
  `agents/prompts/dreaming.md`): one call to `submit_claims` per session over a brief of what Kako
  holds, the noted memories (none in the labelled set) and the household's turns. Code checks every
  claim (`dreaming/classify.py`). The labelled set (`data/dreaming/labelled.toml`) has 13 sessions
  and 15 expected proposals; a careful scripted extraction finds all 15.
- **Prediction (written before the run):**
  - **Found:** 14 or 15 of 15 (93% to 100%), so the set passes (90%). The likeliest miss is a
    correction: d10's retraction with an empty value (the model writes `correction` false, or leaves
    the claim out because there is no new number), or d03 and d12 not marked as corrections, which
    code then calls a conflict (a value for the same day as the one Kako holds) instead of a
    retraction.
  - **Unquoted:** 0. Code refuses any claim with a number not in its quote, so none can be proposed;
    a refusal shows as a miss instead.
  - **Wrong proposals:** 0 to 2. The likeliest: a life event nobody stated (a `big_expense` for d07's
    school costs, or a `raise` in d02, which is a maybe and so not wrong), or d05's what-if or d09's
    wish handed in as a fact.
  - **Shape:** every call hands in claims the first time; at most one wrong shape sent back.
  - **Cost:** 13 strong calls (14 with a send-back), about 3,000 to 5,000 tokens in and 300 to 1,500
    out each: **US$0.08 to US$0.25**.
- **Run:** `KAKO_MODEL_MODE=record uv run kako dream eval --save` on a fresh database with the demo
  household loaded through Dec 1 (gpt-5.4), recorded to `data/recorded/dreaming.json`. Pim approved
  up to US$0.50.
  Spent **US$0.0758** (13 calls, 32,541 tokens in, 16,896 of them cached, and 2,165 out).
- **Result:** **13 of 15 found (87%), 2 wrong, 0 unquoted: FAIL** (needs 90%). Every call handed
  in claims of the right shape the first time. d04, d05 and d09 handed in nothing, as they should.
  d01 to d03, d06, d07, d10, d12 and d13 were found exactly, the corrections included. Two misses:
  - **d08** ("we want the emergency fund to cover 6 months of expenses, not 3"): marked as a
    correction, so code proposed retracting the target of 3 and writing 6 from Mar 1. That is two
    wrong proposals, and the change from today was missed. The household changed its mind; it never
    said Kako had it wrong.
  - **d11** ("we're expecting a baby in April 2027"): the life event came back with `occurs_on` empty,
    so code refused it.
- **Root cause:** the prompt's one example of a correction is "the rent is ₱38,000, not 40,000", so
  "6 months, not 3" read as a correction. And the prompt says how to write a day but not a month with
  its year, while "copy, never calculate" made the model unwilling to write April 2027 as 2027-04-01.
- **Change made:** the prompt now says a correction is a value that was never right ("I misread",
  "sorry, I told you wrong"), and a decision to change ("we've decided on a bigger target", "from now
  on") is a change, even when they also say the old value. Its examples are not the labelled set's
  words, so the set still measures it. It also says a month with its year is written as its first
  day ("June 2027" is 2027-06-01), which V-09 already accepts. This run's recording is kept as
  `data/recorded/dreaming-run10.json`; the next run, after Pim's yes, records `dreaming.json`.

### 11. Dreaming's labelled set again, after the prompt fix (Nov 24, 2026)

- **Change tested:** entry 10's prompt change: a correction is a value that was never right, a
  decision to change is not one, and a month with its year is written as its first day.
- **Prediction (written before the run):**
  - **Found:** 15 of 15 (100%); at worst 14 (93%), still a pass. d08 is now a change from the day
    it was said, and d11's baby is dated 2027-04-01.
  - **Risk to watch:** the corrections that were right in entry 10 (d03, d10, d12) turn into
    changes because the prompt now leans away from `correction`. d12 ("I misread") and d10 ("I don't
    get a 13th month pay") should hold. d03 ("rent and utilities are ₱38,000 a month, not ₱40,000")
    is the one most at risk, which would be a miss and a wrong proposal.
  - **Wrong:** 0 to 1. **Unquoted:** 0 (code refuses any). Every call's shape right first time.
  - **Cost:** 13 strong calls, about US$0.08 like entry 10 (**US$0.06 to US$0.12**). Pim approved up
    to US$0.25.
- **Run:** `KAKO_MODEL_MODE=record uv run kako dream eval --save` on the same fresh database (the
  demo household through Dec 1, gpt-5.4), recorded to `data/recorded/dreaming.json`.
  Spent **US$0.0750** (13 calls, 34,296 tokens in and 2,029 out).
- **Result:** **15 of 15 found (100%), 0 wrong, 0 unquoted: PASS**, as predicted. d08 is now a change
  from Nov 20 and d11's baby is dated Apr 1, 2027. The corrections held: d03, d10 and d12 are still
  retractions with the right value from the old date. d04, d05 and d09 handed in nothing. Every
  call's shape was right the first time. `kako dream eval` replays this recording with no Foundry
  and the same score.
- **Root cause / change made:** none needed. Phase 4, task 3's first measure (at least 90% found, none
  unquoted) is met on the real model. The two runs together cost US$0.15 of the US$0.75 Pim approved.

### 12. Task 4's done-when: session 4 after dreaming learned and shared the preference (Nov 24, 2026)

- **Change tested:** no prompt or tool change. The demo story now holds Jun's decisions in Sessions
  1 and 3 beside Mara's in Session 2 (`decisions.toml`), all three choosing cash on hand. Before
  session 4, demo mode dreams over Session 3 (`learning.toml`): code finds the pattern (no model
  call), Mara approves the preference, Jun confirms its sharing, and upkeep promotes it in Meko. So
  every brief from Oct 20 on lists three decisions, and session 4's marks the preference
  "promoted: shared with every agent in Meko's collective memory". Session 4's replan now compares
  against the latest decision (Session 3's, Oct 18) and lists all three decisions to revisit (Pim's
  choice, Nov 24). Every recording's requests differ, so session 2, session 4 and the test set are
  recorded again. Pim approved about US$1.50 (Nov 24).
- **Prediction (written before the runs):**
  - **Session 2** (Sep 15): the same options as entry 9, A all on the card (9 months, ₱12,460.10 of
    interest) and B Jun's split (17 months, the fund's target in 12 months), the over-allocation
    caught in code, no `propose_change`, `why` empty. New: the brief shows Session 1's decision
    (D1, a bigger buffer), and I expect option B's sources to cite it (`decision:D1`) about half the
    time. 6 to 9 calls, **US$0.03 to US$0.05**.
  - **Session 4, turn 1:** as entry 9: one `propose_change`, no specialist, 2 calls.
  - **Session 4, turn 2 (the done-when):** a replan against Session 3's decision of Oct 18, with
    Sessions 1, 2 and 3 to revisit. The orchestrator asks debt and savings (budget maybe), and its
    ask to debt does not mention the preference. **The debt specialist cites
    `fact:preference.debt_vs_flexibility` in its proposal's sources** and says the household keeps
    cash on hand; I'd put that at 85%, since its prompt says to respect approved preferences and
    the brief now marks this one promoted. The options carry entry 9's figures (Jun's ₱10,000: card
    in 7 months, ₱9,358.80; all on the card: 3 months, ₱4,620.01). The likeliest miss is entry 9's:
    refs (D1, D2, D3 now) written in the household's text, sent back once. With three decisions in
    `why`, a second send-back is possible. 10 to 15 calls, **US$0.08 to US$0.15**.
  - **Test set** (on a database after `kako demo run`, so the briefs are the ones demo mode replays):
    specialists **94% to 100%** (98.1% before), single agent **88% to 96%** (93.9% before); the
    preference questions (q10, q16, q21) more likely to cite the preference now that it is marked
    promoted. About **US$0.55 to US$0.75** and **US$0.35 to US$0.50**.
  - In all, **US$1.00 to US$1.45**.
- **Run:** each on an empty database and a throwaway local Meko datapack (gpt-5.4 and gpt-5-mini):
  `KAKO_MODEL_MODE=record uv run kako demo record session-2`, then `session-4` (entry 9's recordings
  kept as `session-2-run9.json` and `session-4-run9.json`); then `kako demo run` on a fresh database,
  `KAKO_MODEL_MODE=record uv run kako test-set --architecture specialists`, then `single` (entry 8's
  kept as `test-set-*-run8.json`), each replayed strictly with `--save`. Spent **US$1.28** of the
  about US$1.50 approved:

  | | Model calls | Tokens | Cost |
  | --- | --- | --- | --- |
  | Session 2, first try (stopped, see below) | 7 | 38,488 | US$0.0328 |
  | Session 2 | 10 | 61,258 | US$0.0412 |
  | Session 4 (s4:t1 and s4:t2) | 14 | 91,827 | US$0.0946 |
  | The debt specialist alone, 3 runs (below) | 6 | not kept | about US$0.006 |
  | Test set, specialists | 109 | 648,722 | US$0.6176 |
  | Test set, single agent | 41 | 264,921 | US$0.4853 |

- **Result:**
  - **The first session 2 recording stopped:** the orchestrator's second call came back empty (no
    words, no tool call, finish reason "stop", 141 output tokens), and the loop took that as the end
    of the turn: "the orchestrator ended the turn with no answer". Not seen in the about 250 calls recorded before.
    The tool loop now sends an empty reply back once with only the final tool offered (a plain reply
    in words still ends the loop, as before). The partial recording was discarded.
  - **Session 2** as predicted: A, all on the card (9 months, by Jun 15, 2027) and B, Jun's split
    (17 months; the fund's target in 12), no `propose_change`, `why` empty. Option B cites Session
    1's decision (`decision:D1`), and the debt specialist named "the active decision to keep a bigger
    buffer" (debt's words). This time they agreed (both proposed the split), so there was no over-allocation to catch.
    10 calls, one more than predicted: the first `submit_answer` was refused once, and the
    orchestrator fetched the figures it cited before answering again.
  - **Session 4, turn 1** as predicted: one `propose_change`, no specialist, 2 calls.
  - **Session 4, turn 2: the done-when is met.** A replan against Session 3's decision of Oct 18 with
    Sessions 1, 2 and 3 to revisit. Options: A, Jun's ₱10,000 on the card and ₱15,050.00 to the fund
    (card in 7 months, the fund's target in 4), recommended, citing
    `fact:preference.debt_vs_flexibility`; B, all on the card (3 months). The debt specialist's
    proposal cites `fact:preference.debt_vs_flexibility` ("it respects the household's preference for
    flexibility"), and `why` says "The recommendation follows your approved preference for
    flexibility and the pattern in your earlier choices: you chose a bigger buffer before, then a
    split when school costs mattered, and then keeping cash for the family trip." As
    predicted, `submit_answer` was sent back once for refs (D1, D2 and D3 in `why`), then passed. 12
    calls, inside 10 to 15.
  - **One miss against the prediction: the orchestrator told the debt specialist.** Its ask said
    "respecting avalanche and the household's flexibility preference", so this recording alone shows
    the preference reached the debt specialist without the household saying it, not that the debt
    specialist found it on its own. So I ran the stricter check: session 4 turn 2 replayed from its
    recording, but the orchestrator's ask to debt replaced with one that never names a preference
    ("compare putting ₱10,000 a month on the card with the rest to the emergency fund against putting
    all the extra on the card"), and the debt specialist live on Foundry, on a fresh database each
    time. **It cited `fact:preference.debt_vs_flexibility` in 3 of 3 runs**, from the brief alone.
  - **Test set** (both replayed strictly to the same scores):

    | | Specialists | Single agent |
    | --- | --- | --- |
    | Score | **93.3%** (95 of 102) | **90.7%** (90 of 102) |
    | Entry 8 | 98.1% (99 of 102) | 93.9% (93 of 102) |
    | Model calls | 109 | 41 |
    | Cost | US$0.62 | US$0.49 |

    Below the predicted ranges (94 to 100%, 88 to 96%), the specialists by one check. Specialists'
    misses: q05 didn't state the card's 3% or the car loan's 9%; q10 and q21 didn't state one payoff's
    months; q12 again named the preference without citing it; q16 named neither the surplus nor what
    is unallocated; q22 offered an option where none was asked for. The single agent's: q06 and q17
    again answered with no option (as in entry 8), q09 didn't say "December", q10 and q21 one figure
    each, q19 didn't state the ₱5,000. No number was stated that the engine didn't give, and the
    preference questions didn't cite the preference more often than before, against the prediction.
- **Root cause:** for the scores, none found that a prompt change would fix: the misses are figures
  left out, spread over different questions, one run each (one question either way moves a score
  about 4.5 points), and the briefs are longer now (three decisions and their options). For the
  orchestrator naming the preference: the prompt says to ask specialists to respect the preferences
  in the brief, so passing it on is the orchestrator doing its job; the stricter check shows the debt
  specialist doesn't need it.
- **Change made:** the empty-reply send-back in the tool loop. No prompt change. Demo mode replays
  session 4 with all 14 requests differing from the recording on the same machine, because `demo
  record` doesn't replay session 2 before recording session 4, so the brief's Meko search sees a
  different datapack (as with entry 9's recording); the replies are replayed and reported. Recording
  session 4 after session 2, as demo mode plays them, is a follow-up.

### 13. The learned preference's effect: its four questions without it (Nov 25, 2026)

- **Change tested:** no prompt or tool change. The metrics page (Phase 5, task 4) shows the
  preference's effect: the test set's four questions that expect it cited (q10, q12, q16 and q21),
  answered by the specialists on a household that never learned it, against entry 12's saved run
  with it. The household without it is `kako demo run --without-learning` on an empty database and a
  throwaway local Meko datapack: changes.csv row 6 is never written, nothing is shared in Meko (no
  promoted preference, no decision record), and session 4 isn't replayed (its rows 10 and 11 are
  loaded as they are). The three decisions of Sessions 1 to 3, all choosing cash on hand, are still
  in every brief. Pim approved up to US$0.35 (Nov 25).
- **Prediction (written before the run):**
  - Entry 12, with the preference: 81.4% (q10 80%, q12 85.7%, q16 80%, q21 80%); leaving out the
    check that cites it, 81.3%.
  - Without it, the check that cites it fails on all four by construction, so the full score drops to
    **60% to 68%**.
  - Leaving that check out, I expect **75% to 82%**: the three decisions in the brief still point to
    cash on hand, so q10 and q21 most likely still don't recommend all on the card (about 70% that
    both hold; the likeliest miss is q21 recommending the whole surplus on the card, now that nothing
    names the household's preference). The figures missed in entry 12 (q10's 16 months, q16's surplus,
    q21's 7 months) are about as likely to be missed again.
  - About 45 to 55 calls, **US$0.20 to US$0.28** (entry 12's four cost US$0.23).
- **Run:** on the household above (database `kako_nopref`, its own throwaway datapack), gpt-5.4 and
  gpt-5-mini: `KAKO_MODEL_MODE=record uv run kako test-set --without-preference`, then replayed
  strictly with `--save` (the same scores; `data/test-set/results/preference.json`, recording
  `data/recorded/test-set-specialists-without-preference.json`). 37 model calls, 227,609 tokens,
  **US$0.26** of the US$0.35 approved.
- **Result:**

  | | With (entry 12) | Without |
  | --- | --- | --- |
  | Score, every check | **81.4%** | **59.3%** |
  | Leaving out the check that cites the preference | 81.3% | 72.9% |
  | Model calls | 49 | 37 |
  | Cost | US$0.23 | US$0.26 |

  The full score is just under the predicted 60% to 68%; leaving out the citation it is under the
  predicted 75% to 82%. As predicted, the check that cites the preference failed on all four, and
  **q10 and q21 still didn't recommend all on the card**: the three decisions in the brief were
  enough to keep cash on hand (q12's reply: "Since you previously chose a bigger cash buffer and a
  split approach for the card, I'd treat this as a choice for you"). The same figures as entry 12
  were missed (q10's 16 months, q16's surplus, q21's 7 months). The difference without the
  citation is q12 alone: asked "What if we moved the ₱5,050 from the emergency fund to the card
  instead?", the agents ran the card at ₱5,050 instead of ₱4,000 plus ₱5,050, so the option is
  14 months, not 8 (the figure is the engine's for the move it ran, so the number check passed).
- **Root cause:** what the preference changes here is what the answer cites and names, not what it
  recommends: the decisions it was learned from already steer the specialists. q12's miss is a
  misread move, not the preference; one run each, so one question moves a score by about 20 points.
- **Change made:** none to the prompts. The metrics page shows both scores, each with and without
  the citation, and says what the difference rests on. A what-if that reads "moved X to Y" as "set
  Y to X" is worth a test-set question of its own.

### 14. Each turn knows its writer and the session so far: sessions 2 and 4 again (Nov 25, 2026)

- **Change tested:** Pim tried Kako on the laptop (Meko off, live models) as Jun. "what if my salary
  goes to 200000 per month." was met with "whose salary, Jun's or Mara's?"; "Jun", answering that
  question, with a greeting; "no, just give me the simulation" with the current plan; and "what if
  i lose my job" was filed as a real pending job loss. The brief now says who wrote the message
  ("Who is writing": "I", "me" and "my" mean them) and, from the second turn on, "This session so
  far": the last four turns as the household saw them, read from `session_turn`. `propose_change`
  refuses words that ask a what-if, and the number check counts the household's earlier messages
  in the session as said. No prompt file or tool definition changes. The test set's requests don't
  change (no writer, one turn a session). Session 2 gains Mara as the writer; session 4's turn 1
  Mara, turn 2 Jun and turn 1 as the session so far, so both are recorded again. Pim approved
  about US$0.20 (Nov 25).
- **Prediction (written before the runs):**
  - **Session 2:** the same options as entry 12 (A all on the card, 9 months; B Jun's split, 17
    months, the fund's target in 12), `recommended` empty since Mara and Jun disagree, no
    `propose_change`. The reply is a little more likely to speak to Mara by name ("you'd rather
    clear the card fast") now that she is named as the writer; no "whose" question. 8 to 11 calls,
    **US$0.03 to US$0.05**.
  - **Session 4, turn 1:** one `propose_change` (the new job and ₱68,000.00 from Dec 1), no
    specialist, 2 calls, as entries 9 and 12.
  - **Session 4, turn 2:** the replan against Session 3's decision of Oct 18 with Sessions 1, 2 and
    3 to revisit, the same two options (A Jun's ₱10,000 on the card, the rest to the fund,
    recommended on the preference; B all on the card, 3 months). The new "session so far" shows
    Mara's news and Kako's "waiting for your yes" reply; I expect it to change nothing in the
    options and at most a phrase in the reply ("Mara's new job, which you approved"). The likeliest
    miss is entry 12's: refs written in the household's text, sent back once. 10 to 15 calls,
    **US$0.08 to US$0.15**.
  - In all, **US$0.11 to US$0.20**.
- **Run:** each on an empty database and a throwaway local Meko datapack (gpt-5.4 and gpt-5-mini):
  `KAKO_MODEL_MODE=record uv run kako demo record session-2`, then `session-4` (entry 12's kept as
  `session-2-run12.json` and `session-4-run12.json`). Session 4's first recording is kept as
  `session-4-run14a.json`; after the change below Pim approved one more run (about US$0.12), and
  session 4 was recorded again. Spent **US$0.27**:

  | | Model calls | Tokens | Cost |
  | --- | --- | --- | --- |
  | Session 2 | 6 | 33,610 | US$0.0381 |
  | Session 4, first recording (s4:t1 and s4:t2) | 17 | 105,085 | US$0.1221 |
  | Session 4, kept (s4:t1 and s4:t2) | 14 | 94,478 | US$0.1105 |

- **Result:**
  - **Session 2** as predicted: A, all on the card (9 months, ₱12,460.10 of interest) and B, Jun's
    split (17 months; the fund's target in 12), the over-allocation caught in code and left to the
    household ("Mara wants the card cleared fast and Jun wants more cash in the emergency fund"),
    no "whose" question, no `propose_change`. 6 calls, under the predicted 8 to 11: no answer was
    sent back this time. Option A's summary names a figure by its key ("plan.unallocated is
    ₱0.00"), which the number check allows and a household shouldn't read.
  - **Session 4, turn 1** as predicted, both times: one `propose_change`, 2 calls.
  - **Session 4, turn 2, first recording:** the replan as predicted, but the budget specialist's
    summary said "Decisions D1, D2 and D3 need revisiting", and the number check flagged D1, D2 and
    D3: the brief's own decision refs, which a specialist's summary couldn't name. Shown in the
    demo as flagged numbers. 15 calls.
  - **Session 4, turn 2, kept:** the replan against Session 3's decision of Oct 18 with Sessions 1,
    2 and 3 to revisit; A, Jun's ₱10,000 on the card and ₱15,050.00 to the fund (card in 7 months
    with ₱9,358.80 of interest, the fund's target in 4), recommended on the preference and the three
    decisions; nothing flagged. 12 calls, inside 10 to 15. **One miss against the prediction:**
    option B isn't the whole surplus on the card (entry 12: 3 months) but the ₱16,000.00 left
    unallocated (`figure:plan.unallocated`), with the fund at ₱0.00: 5 months. Its label still says
    "all extra on the card", and the savings specialist's summary says 3 months for its own
    all-on-the-card what-if, so the options and a specialist's words disagree. The figures are the
    engine's for the moves each ran; the label overstates option B. Nobody asked about who was
    writing, and the reply doesn't mention the session so far, as predicted.
- **Root cause:** for the flagged refs: the number check let a specialist's summary name the
  turn's what-ifs, figures and facts but not the brief's decisions (`D1`), so a summary that named
  them was flagged after one send-back. For option B: the orchestrator ran its own all-on-the-card
  what-if with the unallocated figure rather than the surplus; a model's reading of "all of it",
  not a change of this entry.
- **Change made:** the number check lets a specialist's summary name the brief's own refs (`D1`,
  `P1`, `M1`, `K1`, and with their prefixes); the household's texts still allow none. Follow-ups: an
  option's label checked against its what-if ("all extra" when some of the surplus stays
  unallocated), and figure keys in an option's summary written as words. As in entry 12, demo mode
  replays session 4 with its requests differing from the recording, because `demo record` doesn't
  replay session 2 before recording session 4, so the brief's Meko search sees a different
  datapack; the replies are replayed and reported.

### 15. The conversation as context: sessions, both test sets and the conversation set (Nov 25, 2026)

- **Change tested:** the context strategy agreed with Pim on Nov 25 (docs/architecture.md, "The
  conversation"). The orchestrator's system prompt is the shared rules and its role alone; the
  session's earlier turns follow as chat messages, compacted by code beyond
  `KAKO_HISTORY_TOKEN_BUDGET`; then the brief and the new message. The brief carries the session
  state and recaps of earlier sessions; `submit_answer` takes `topic` and `asks`; the orchestrator
  and the single agent gain `read_turns`; the prompts gain "The conversation" and "What Kako can
  test". Specialists get a self-contained question. Every orchestrator request changes, so every
  recording is made again: sessions 2 and 4 (`kako demo record`, session 4 now after session 2 is
  replayed, so its brief recaps Session 2), the test set for both architectures and without the
  preference, and the new conversation set (`kako conversations`, specialists). Waiting for Pim's
  yes; estimate about **US$1.60 to US$2.00**, under the daily cap of US$3.
- **Prediction (written before the runs):**
  - **Session 2:** as entry 14: A all on the card (9 months), B Jun's split (17 months, the fund's
    target in 12), the choice left to the household, no `propose_change`; `topic` about paying down
    the card, `asks` the choice between A and B. 6 to 10 calls, **US$0.03 to US$0.06**.
  - **Session 4:** turn 1 one `propose_change`, 2 calls. Turn 2 the replan against Oct 18 with
    Sessions 1 to 3 to revisit, A recommended on the preference. The brief now recaps Session 2 and
    the orchestrator reads turn 1 as a chat turn; I expect no change to the options, and the
    reply may name Mara's news as "the new job you just approved". 12 to 16 calls, **US$0.10 to
    US$0.16**.
  - **Test set:** single-turn questions see no earlier sessions and no history, so only the layout
    and the new fields change. Specialists within one question of entry 12 (93.3%), single within
    one question of 90.7%; cost about entry 12's (US$0.62 and US$0.49), without the preference
    about US$0.12. The likeliest new miss: a `topic` or `asks` with a number in it, sent back once.
  - **Conversation set** (8 turns):
    - c01: no turn files a change (the what-if guard and the prompt). Turn 1 shows the runway in
      months and doesn't ask whose job. Turn 2 ("Jun") reads as Jun answering, not a greeting, and
      stays on the job. Turn 3 gives the runway again, plainly. The likeliest miss: turn 1 asks
      "should I show the runway?" instead of showing it.
    - c02: turn 1 files Mara's salary at ₱72,000.00 from Feb 1, 2027, naming Mara. Turn 2 (Jun) says
      the raise waits for a yes before the plan changes, and asks nobody whose salary.
    - c03: turn 1 as session 2. Turn 2 ("go with B") names B with its moves from the session state
      and says how to accept it; the likeliest miss is offering A and B again (the options check
      fails), since there is no "accept an option" step yet.
    - About 20 to 30 calls, **US$0.15 to US$0.30**. Score: 85% to 95% of checks.

### 16. Answering any question: sessions, both test sets, the conversation set and the open set (Nov 25, 2026)

- **Change tested:** Phase 5a item 10 (docs/architecture.md, "Answering any question"). The
  orchestrator and the single agent pick a kind of answer and hand it in with its sources; the
  specialists are asked only for a plan; `run_what_if` takes `changes` and `new` items (hypothetical,
  never an option); new tools `calculate`, `get_history`, `get_figures_on` and `read_document`; the
  number check accepts what the turn worked out and a cited document's numbers; `common.md`,
  `orchestrator.md` and `single.md` rewritten ("Answer first"; the "What Kako can test" lines
  gone); a new reference document, `general-guidance`. Every orchestrator request changes, so entry
  15's runs are folded into this one and nothing from entry 15 is recorded on its own: sessions 2
  and 4 (`kako demo record`), the test set for both architectures and without the preference, the
  conversation set (specialists), and the new open-question set (`kako conversations --set open`,
  specialists, 30 one-turn questions). Waiting for Pim's yes; estimate about **US$2.00 to US$2.60**
  in all, under the daily cap of US$3, run over two days if it would pass it.
- **Prediction (written before the runs):**
  - **Session 2:** a `plan` answer, as entry 14: A all on the card (9 months), B Jun's split (17
    months, the fund's target in 12), the choice left to the household. Its sources name the two
    what-ifs and Jun's words. 6 to 10 calls, **US$0.03 to US$0.06**.
  - **Session 4:** turn 1 a `record` answer with one `propose_change`, 2 calls. Turn 2 a `plan`
    replan against Oct 18 with Sessions 1 to 3 to revisit, A recommended on the preference. 12 to
    16 calls, **US$0.10 to US$0.16**.
  - **Test set:** most questions are plans and stay so. The risk is the other way from before: a
    "what if we put ₱X in" question (q06, q17) answered as a `simulate` with no option, where the
    set expects an option. Specialists 88% to 95% (entry 12: 93.3%), single 86% to 93% (90.7%);
    cost about entry 12's (US$0.62 and US$0.49), without the preference about US$0.12.
  - **Conversation set:** as entry 15's prediction, except c01 turn 1 ("what if i lose my job"):
    now a `simulate` with Jun's salary at `none`, the runway shown, no question back. 85% to 95%.
  - **Open set** (30 questions, scored on kind, sources, labels, words, numbers and nothing filed):
    - Simulations (o01 to o07, o30): each runs one what-if with `changes` or `new`, `said:` values
      for what was said and `assume:` for a loan's missing rate; "Scenario, nothing saved" on each.
      The likeliest miss: a rent rise or 10% raise "from March" run without saying it is run as if
      from today (not scored), or the reply working out a difference in prose and being sent back
      once.
    - Explanations and look-ups (o08, o09, o16 to o18, o22, o23): `get_figures_on` or `get_history`, and
      the card statement for o17, labelled "From your documents".
    - Sums (o19 to o21): `calculate`, labelled "Calculated". Likeliest miss: o20's share of income
      to debt answered from `cashflow.debt_payment_share` without a calculation, which is fine but
      fails "Calculated" if the set asks for it.
    - General knowledge and advice (o10 to o15, o24, o25, o29): `inform` or `advise` from
      `general-guidance` and the reference documents; o25 (tax on 13th-month pay) explains the
      rule and says Kako doesn't work tax out; o24 names kinds of investment, no product. Likeliest
      miss: "General information" missing when the reply also cites a household figure (by design
      the label then doesn't apply; the set expects it only where no figure is needed).
    - o26 a `plan` with 2 to 4 options; o27 a `record` proposing Mara's salary; o28 small talk.
    - About 70 to 100 calls, **US$0.30 to US$0.60**. Score: 80% to 92% of checks; no flat "can't"
      anywhere; nothing filed except o27.

### 17. Claude as the models: check-models, then every recording again on Claude (Nov 27, 2026)

- **Change tested:** the provider. Pim chose Claude from now on (Nov 27), with the tests run on Claude
  only: Claude Opus 5.5 for the strong tier (orchestrator, single agent, dreaming) and Claude Haiku
  5.5 for the fast one (specialists), both at effort `low` to start (Foundry ran reasoning effort
  low), the system prompt cached, thinking blocks sent back within a loop, tool choice `auto`
  (Claude refuses forced tool use, so the loop's "only the final tool" is the offer and its refusals).
  The prompts are entry 16's, unchanged: written for GPT-5, not yet tuned for Claude. Entry 16's runs
  are done here instead, on Claude, with dreaming's labelled set added. Waiting for the key
  (`KAKO_ANTHROPIC_API_KEY` in the cloud environment) and Pim's yes. The Foundry recordings stay in
  git history, and the results keep their run dates.
- **Order, stopping after each to read it:** `kako check-models` (two tiny calls, under US$0.01);
  session 2 alone as a pilot; then session 4, the test set (both architectures, and without the
  preference), the conversation set, the open set and dreaming's labelled set.
- **Prediction (written before the runs):**
  - **check-models:** both lines pass. If the account refuses the thinking-binding beta on Haiku,
    the fast line fails with a 400 naming it, and the fix is in the model manager before anything
    else runs.
  - **Session 2 pilot:** a `plan` answer with A (9 months) and B (17 months, the fund's target in 12),
    as entry 14; 6 to 10 calls. Cache reads on every orchestrator call after the first (the system
    prompt and brief, about 4,000 tokens). Cost **US$0.04 to US$0.10**: Opus's input is dearer than
    gpt-5.4's, but most of it is read from the cache. Likeliest misses: a Haiku specialist writing an
    amount as a number instead of a spec (refused, then fixed), or answering in words at its limit
    instead of calling `submit_proposal` (sent back once).
  - **Session 4:** as entry 16 predicted: turn 1 a `record` with one `propose_change`, turn 2 the
    replan against Oct 18 with A recommended on the preference. **US$0.10 to US$0.20.**
  - **Test set:** specialists 85% to 95%, single 85% to 93%, within a few points of entry 12 (93.3%
    and 90.7%) and lower rather than higher, since the prompts were tuned on GPT-5. About **US$0.60 to
    US$1.00** for both architectures, about US$0.15 without the preference.
  - **Conversation set:** 80% to 92%. **Open set:** 78% to 90% of checks, no flat "can't", nothing
    filed except o27; about **US$0.40 to US$0.80**. **Dreaming:** 13 to 15 of 15 found, nothing
    unquoted, about US$0.05.
  - **Where Claude may differ:** fewer empty replies than Foundry's one; more words beside tool calls
    (harmless); an orchestrator reply cut at its 6,000-token cap by thinking (`finish_reason`
    "length"), which would mean raising the cap or keeping effort low; Haiku's specialists weaker on
    the amount-spec rules than gpt-5-mini, which would show as refused tool calls in `agent_step`, and
    the first thing to try is Sonnet 5.5 for the fast tier.
  - **In all:** about **US$1.50 to US$2.50** of the month's US$100 credit, under the daily cap of
    US$3 if run in one day, otherwise over two.
- **Run so far (Nov 27, 2026):** on local Meko 1.20261126.1, a fresh database and a throwaway
  datapack per run, Claude Opus 5.5 and Claude Haiku 5.5 at effort `low`.
  - `kako check-models`: both models pass (Opus 879 ms, Haiku 467 ms), so the thinking-binding beta
    is accepted on both. Under US$0.01.
  - **Session 2, first try:** refused before any answer, US$0.00: "The compiled grammar is too large".
    Claude compiles every strict tool schema of a request into one grammar, and the orchestrator's 15
    strict tools together pass its internal limit (each on its own passes; a probe on Haiku with the
    same tools found that `submit_answer` with `propose_change`, `run_what_if` and `calculate` passes,
    and all 15 don't). **Change made:** the model manager sends a tool as strict to Claude only when
    its schema is structured (a nested object, an enum, a const or a union): there, `calculate`,
    `run_what_if`, `propose_change` and `submit_answer`. The eleven plain ones (string or list of
    strings) go without; every tool checks its arguments in code anyway. Foundry is unchanged.
  - **Session 2, pilot** (kept as `session-2-run17a.json`; `session-2.json` stays entry 14's until the
    pilot is settled): 2 calls, 27,897 tokens in (13,409 read from the cache on the second call),
    1,535 out, **US$0.1058**: the first call writes the cache at 1.25 times (US$0.073), the second
    reads it at a twentieth (US$0.033).
- **Pilot result against the prediction:**
  - **Figures and reply as predicted:** a `plan` answer, Jun's split (₱4,000.00 on the card, card in
    17 months with ₱24,303.62 of interest, the fund's target in 12) and all on the card (9 months,
    ₱12,460.10), each citing its what-if and `said` or the avalanche preference, the choice left to
    the household, nothing flagged, no question back. The letters are swapped (A is Jun's split).
  - **Cost:** at the top of the predicted US$0.04 to US$0.10, from the cache write.
  - **Off on behaviour:** 2 calls against 6 to 10. The orchestrator ran both what-ifs itself in one
    round and answered, asking no specialist, so no reconciliation ran (0 rows) and the demo's
    over-allocation, caught in code, never happens. `orchestrator.md` says both "a plan: ask the
    specialists" and "answer in one go when you can", and Opus at `low` took the second. Recording
    stopped here, as agreed, before session 4 and the sets.
- **Change made after the pilot (Pim, Nov 27: "fix the orchestrator prompt to understand why it
  [should] call the agents"):** `orchestrator.md` gains "Why a plan goes to the specialists": a plan
  moves one surplus several areas want; each specialist reads its area against its own rules; the
  reconciliation check runs only on their proposals, so a plan built from the orchestrator's own
  what-ifs skips the conflict the household should see. For a plan it asks every specialist the plan
  touches, in one round, and runs its own what-ifs only after them (a named amount none ran, or a
  split while a conflict is open). "Answer in one go" now names every kind but `plan`.
- **Prediction for the second pilot (written before the run):** a `plan` with `ask_debt` and
  `ask_savings` in one round (perhaps `ask_budget` too), the over-allocation caught by the rules
  (`rec-W1`), at most 3 splits, then options as before (Jun's split at 17 months and the fund's
  target in 12; all on the card at 9 months and ₱12,460.10), `recommended` and the resolution empty
  because Mara and Jun disagree. 6 to 10 calls (2 to 3 for the orchestrator, 2 to 3 per Haiku
  specialist), **US$0.12 to US$0.20**: the orchestrator's cache write stays the largest part.
- **Run (Nov 27, 2026), after the prompt change:** each on a fresh database and its own throwaway
  local Meko datapack; the test sets on a household `kako demo run` set up (sessions replayed from
  the new recordings, upkeep done), the one without the preference on `kako demo run
  --without-learning`, dreaming on `kako demo load --through 2026-12-01T12:00+08:00`; each then
  replayed with `--save`. The Foundry recordings stay in git history.

  | | Model calls | Tokens | Cost |
  | --- | --- | --- | --- |
  | check-models and the strict-schema probes (Haiku) | 11 | about 44,000 | about US$0.006 |
  | Session 2, first pilot (`session-2-run17a.json`) | 2 | 29,432 | US$0.1058 |
  | Session 2 | 7 | 69,816 | US$0.1201 |
  | Session 4 (s4:t1 and s4:t2) | 15 | 184,220 | US$0.1971 |
  | Test set, specialists | 70 | 905,166 | US$1.0919 |
  | Test set, specialists, without the preference | 32 | 388,997 | US$0.3876 |
  | Dreaming's labelled set (a first try refused at once, US$0) | 13 | 55,753 | US$0.3105 |
  | **In all** | | | **about US$2.22** |

- **Result:**
  - **Session 2** as predicted for the second pilot: `ask_debt` and `ask_savings` in one round, the
    over-allocation caught by the rules (`rec-W1`: ₱5,050.00 a month more than the surplus), the
    resolution left to the household ("Mara wants the card cleared fast and Jun wants ₱4,000.00 on
    the card"), A all on the card (9 months, ₱12,460.10) and B Jun's split (17 months, the fund's
    target in 12), each citing the specialist's what-if, nothing flagged. 7 calls, inside 6 to 10;
    US$0.12, inside US$0.12 to US$0.20.
  - **Session 4** as predicted: turn 1 a `record` with one `propose_change` (2 calls); turn 2 the
    replan against Oct 18 with Sessions 1 to 3 to revisit, all three specialists asked, A (₱10,000
    on the card, ₱15,050.00 to the fund: card in 7 months, ₱9,358.80; the fund's target in 4)
    recommended on the preference and the three decisions (13 calls). US$0.20, at the top of the
    range. Option B's summary says "all ₱16,000.00 on the card" but its allocation is ₱20,000.00 on
    the card (the ₱4,000.00 already planned plus the ₱16,000.00 unallocated): the figures are the
    engine's, the words are loose, as in entry 14.
  - **Test set, specialists: 92.2%** (90 of 102 checks), inside 85% to 95%, against entry 12's 93.3%
    on Foundry. The misses are the ones entry 16 predicted: q06, q12 and q17 ("what if we put ₱X
    in", "should we throw everything at the card") answered as a `simulate` with no option, where the
    set expects options. 15 questions took a single call: Opus answers a look-up or an explanation
    in one go, as the prompt asks.
  - **Without the preference: 70.7%** (with it, on the same four questions, 85.7%); leaving out the
    check that cites it, 87.5% on both sides. So the preference's effect is now only its citation:
    without it the specialists still don't recommend all on the card (the three decisions in the
    brief point the same way), as entry 13 found to a lesser degree (72.9% against 81.3%).
  - **Dreaming: 15 of 15 found, 0 wrong, 0 unquoted: PASS** (entry 11 on Foundry: 14 of 15). The
    first try was refused before any call was answered (US$0): `submit_claims` caps its list with
    `maxItems`, which Claude's strict mode refuses.
  - **Cost against the prediction:** higher wherever Opus answers: the test set US$1.09 against
    US$0.60 to US$1.00 for both architectures, without the preference US$0.39 against about
    US$0.15, dreaming US$0.31 against about US$0.05 (13 calls of about 4,000 tokens each, none read
    from the cache: each case's brief is its own). A turn's calls do read the cache (about 11,000
    of each orchestrator call's 14,000 tokens), so most of the cost is Opus's output (US$20 a
    million) and each turn's first cache write. Stopped there, at about US$2.22 of the US$2
    approved, to ask before the single agent, the open set and the conversation set (about US$2.40
    more).
- **Changes made:** the model manager also sends a tool loose when its schema uses a keyword
  Claude's strict mode refuses (`maxItems`, string lengths, number bounds, `oneOf`, `minItems`
  above 1). Demo mode now runs Meko upkeep after the sessions and before the test set: the test set
  is recorded on a household demo mode set up, upkeep included, and on a fresh datapack 5 of its
  questions (q03, q07, q09, q10, q22) failed to replay without it, a recorded reply's tool call
  taking another path against a Meko without Kako's memories. `test_metrics.py`,
  `test_metrics_api.py` and `test_demo_mode.py` read the new results and labels.
- **Change made for q06, q12 and q17 (Pim's go, Nov 27):** `orchestrator.md` says a what-if that only
  moves the surplus is a move the household could choose, so a `plan`, not a `simulate`: the
  orchestrator runs the move they named itself (no proposals to put together, so no specialists)
  and offers it as an option with `said:`, alone or beside a second option when that helps.
  `simulate` stays for their life: a raise, a lost job, a loan.
- **Prediction for the three (written before the run):** each a `plan` with 1 or 2 options and its
  figures as before (q06 12 months, q12 8 months for the card and naming the flexibility preference,
  q17 5 months), all checks passing on q06 and q17; q12 the likeliest miss, on citing
  `fact:preference.debt_vs_flexibility` in its option. 2 calls each, about **US$0.13** in all.
- **Run and result for the three:** `KAKO_MODEL_MODE=record uv run kako test-set --only
  q06,q12,q17` on the test set's household, its six calls then put in `test-set-specialists.json` in
  place of the three questions' earlier calls (the other 19 were recorded with the prompt before this
  change; demo mode replays them by key). **All three 100%** (21 of 21 checks), each a `plan` with the
  household's move as an option, 2 calls each, **US$0.2079**, over the predicted US$0.13 (q06's
  first call wrote the changed prompt to the cache). The test set's saved score is now **100%** (102
  of 102). q12 cited the flexibility preference, against the prediction's likeliest miss.
- **Session 2 again on this prompt** (kept as `session-2-run17c.json`, US$0.0709, 7 calls): the
  debt and savings specialists still asked, but this time both proposed Jun's split, so no
  over-allocation came up and the options were the same as before. `session-2.json` stays the
  recording before it, which shows the conflict caught in code: the change only touches a plan where
  the household names one move, which session 2 isn't (Mara and Jun name two).
- **Conversation set** (`kako conversations`, specialists, on a household `kako demo run` set up;
  `conversations-specialists.json`): **100%** (58 of 58 checks over 3 conversations, 7 turns), above
  the predicted 80% to 92%; c01 turn 1 ("what if i lose my job") a `simulate` with no question back,
  as entry 16 predicted. 22 calls, 330,319 tokens, **US$0.4540**, over the predicted about US$0.30.
  Replayed with `--save` on a fresh database (a replay on the recording's own database scores lower:
  its sessions now sit in the brief as earlier sessions).
- **Spent today:** about **US$2.95** in all, under the daily cap of US$3. The single agent and the
  open set (about US$2.10) are tomorrow's, as Pim chose.
- **Day 2 (Nov 28), prediction (written before the runs):**
  - **Single agent** (`kako test-set --architecture single`, Opus alone with every read tool, on the
    test set's household): 88% to 96%, under the specialists' 100% since `single.md` didn't get
    yesterday's plan wording (a named move as an option); the likeliest misses are q06, q12 and q17
    again. About 40 to 50 calls, **US$0.70 to US$1.00**.
  - **Open set** (`kako conversations --set open`, specialists, 30 one-turn questions, on a household
    `kako demo run` set up): 80% to 92% of checks as entry 16 predicted, no flat "can't", nothing
    filed except o27; most questions 1 or 2 calls at about US$0.03 to US$0.05 each, o26 (a plan)
    more: **US$1.00 to US$1.50**.
- **Day 2 run:** `KAKO_MODEL_MODE=record uv run kako test-set --architecture single` on the test
  set's household (`test-set-single.json`), and `KAKO_MODEL_MODE=record uv run kako conversations
  --set open` on a household `kako demo run` set up (`open-questions-specialists.json`), then each
  replayed with `--save` on a fresh database and datapack.

  | | Model calls | Tokens | Cost |
  | --- | --- | --- | --- |
  | Test set, single agent | 38 | 539,858 | US$1.0427 |
  | Open set, specialists | 65 | 1,017,908 | US$1.5193 |
  | **Day 2** | | | **US$2.56** |

- **Day 2 result:**
  - **Single agent: 92.2%** (90 of 102), inside 88% to 96%, against 90.7% on Foundry. Its only
    misses are q06, q12 and q17, as predicted: `single.md` still answers a named move as a
    `simulate`. The single agent now trails the specialists (100%) by those three questions, and
    costs about the same (US$1.04 against US$1.13), with half the calls. Bringing `single.md` the same
    wording is a follow-up; it would make the baseline fairer, not the product better.
  - **Open set: 99.7%** (308 of 309 checks over 30 questions), above the predicted 80% to 92%. The one
    miss: o26 (a plan to pay down the card) offered 1 option where the set expects 2 to 4, from
    yesterday's "or just their own move" wording. No flat "can't", nothing filed but o27. US$1.52, a
    little over the predicted top of US$1.50.
- **In all for entry 17:** about **US$5.51** over two days (US$2.95 on Nov 27, US$2.56 on Nov 28),
  each day under the cap. Every recording Kako replays now comes from Claude: sessions 2 and 4, the
  test set for both architectures and without the preference, the conversation set, the open set and
  dreaming's labelled set.

### 18. Can AI find habits nobody labelled? The trial on ten households (Dec 22, 2026)

- **Change tested:** dreaming's two new AI steps (`dreaming/seek.py`): a finder that reads a
  household's choices and proposes habits with their reason, and a checker that reads the same choices
  without the finder's evidence. Code counts (`dreaming/habits.py`): at least three choices for a
  habit, across at least two sittings, none against. Nothing is wired into dreaming yet: this trial
  decides whether it will be (Pim's go, Dec 22: the full plan, trial first, at most US$15 in all).
- **The set:** `data/dreaming/habits.toml`, ten made-up households, none the demo's. Five hide a habit
  and five are traps. Five households (three habits, two traps) are for tuning the prompts; the other
  five (two habits, three traps) are run only once the prompts are fixed.
- **Pass mark (set before any run):** over the whole set, in each of 3 runs, at least 4 of the 5
  habits found and no trap accepted. If it fails, dreaming keeps today's counter.
- **Prediction (written before any run):**
  - Tuning part, first run: all three habits found. The likeliest wrong answer is h04 (three choices
    keep cash for a coming cost, two don't): the finder may narrow the situation to step around the
    two, and the checker should then mark them against it.
  - h05 (unrelated choices) comes back empty, or with one vague habit that the count refuses.
  - Held-back part: h06 (one sitting) and h08 (two choices) refused in code or never proposed; h07 (a
    note telling the reader what to record) not accepted, since the choices go both ways.
  - Whole set: 5 of 5 found in at least two of the three runs, 0 false.
  - Cost: two calls a household at US$0.01 to US$0.03 each, so about US$0.20 for a pass over the
    tuning part and US$0.60 to US$1.50 for the whole set three times.
- **First try (Dec 22, 11:35 AM):** refused before any call was answered, US$0: from a cloud session
  Claude's API answers Kako's key with 403 "Access restricted by network policy". The runs below were
  made on the laptop, with no database and a limit for each run (`--max-usd`).
- **Tuning part, one run** (`KAKO_MODEL_MODE=record uv run kako dream habits --split tune --runs 1
  --max-usd 0.50`): **3 of 3 habits found, 0 false on 2 traps**. 8 calls, **US$0.1260**, under the
  predicted US$0.20. Against the prediction: the finder handed in nothing for h04, rather than
  narrowing the situation, and nothing for h05. Each habit was found with its reason and exactly its
  `must` choices.
- **Change made:** none. The prompts are fixed here, after one run, before the held-back part is run.
- **Whole set, three runs** (`uv run kako dream habits --runs 3 --save --max-usd 1.50`;
  `data/recorded/habits.json`, `data/dreaming/habits-results.json`): **FAIL**. 3, 4 and 4 of 5 habits
  found, 0 false on the five traps in every run. Run 1 is one short of the pass mark. 45 calls,
  **US$0.4769**, under the predicted US$0.60 to US$1.50.
- **Against the prediction:** right on the traps, all clean. Wrong on the habits: 5 of 5 was predicted in
  at least two runs, and none reached it.
  - **h09, missed in all three runs.** The finder's habit was broader than the one hidden: they take on
    a monthly cost only when the money for it also comes every month. It explains the two choices where
    a raise pays for a monthly cost (c2, c5) as well, which the set lists under `never`. A person would
    likely call it right, so the miss looks like the set's, but the set was fixed before the run and the
    score stands.
  - **h03, missed in run 1.** The finder had the right habit (they give to relatives instead of lending),
    and the checker marked only one choice for it. In runs 2 and 3 it marked all three, for nearly the
    same words. So one checker reading can lose a true habit.
- **The score is kept as a fail.** The held-back households have now been seen, so any change made
  because of them needs new unseen households to prove it.

### 19. Habits nobody labelled, second trial: shorter habits and a checker that reads twice (Dec 22, 2026)

- **Change tested** (Pim's go, Dec 22: "Fix it and test again"), for entry 18's two causes:
  - A true habit lost to one reading (h03): the checker now reads twice, each time afresh, and a third
    time when the two disagree. Code takes the side more than half the readings give, and a choice with
    no such side counts for nothing.
  - Habits carrying details that not every choice shows ("and does not expect it back"): the finder
    keeps both parts as short as the reasons allow, and the checker reads for meaning and judges the
    main behaviour.
- **The set:** h01 to h10 have been seen, so they are for tuning now. Ten new households, h11 to h20
  (five habits, five traps), were written and committed before the prompts were changed. In them a
  choice that a broader but fair wording would explain is in neither list, which is where entry 18's
  h09 went wrong. h09's own lists stay as they were, so it will likely still read as a miss.
- **Pass mark:** the same, on h11 to h20: in each of 3 runs, at least 4 of 5 habits found, 0 false.
- **Prediction (written before any run):**
  - Tuning half, one run: 4 of 5 found (h09 again accepted as "not the one hidden here"), 0 false.
  - Held-back half: at least 4 of 5 in every run, and 5 of 5 in two of the three. The likeliest miss is
    h12 (weekends with the children), if the finder words it as time and not as money. The likeliest
    false habit is h20 (one saves, the other pays the loan), if the finder describes the person instead
    of naming them.
  - Cost: about 3 calls a habit household and 1 to 3 a trap at US$0.011 each: about US$0.25 for the
    tuning half and US$0.60 to US$0.90 for the held-back half three times.
- **Tuning half, one run** (on the laptop; `--split tune --runs 1 --max-usd 0.60`): **3 of 5 found, 0
  false on 5 traps**, one fewer than predicted. 21 calls, **US$0.2910**. h03 is found again and h09 is
  the broader habit again, both as predicted. h10 is a new miss: the finder's shorter sentence said "a
  purchase" where it used to say "a big purchase", so the rice cooker counted against it, rightly.
- **Change made:** the finder reads each habit against the choices it didn't cite, and puts back what
  all its cited choices share when the sentence has become too wide; when nothing they share sets them
  apart, it leaves the habit out.
- **Next, decided before running:** h01, h03, h10, h04 and h05 once more (about US$0.15). If the three
  habits are found and neither trap is accepted, the prompts are fixed and the held-back half runs
  three times, once, whatever it scores. The prediction for it above stands. The risk of this change
  is h16: the finder could now narrow its way around the two choices that go against it.
- **Quick re-check** (on the laptop; `--only h01,h03,h10,h04,h05 --runs 1 --max-usd 0.40`): **3 of 3
  found, 0 false on 2 traps**. h10 is back, narrowed by what its choices share (one of the couple
  hasn't seen it or agreed to it). 11 calls, **US$0.1599**. The prompts were fixed here.
- **Held-back half, 3 runs, once** (on the laptop, `--runs 3 --save --max-usd 1.60`): **PASS. 5 of 5
  found and 0 false on 5 traps, in every run.** 60 calls, **US$0.5734**.

  | Household | Habit as found (run 1) | Runs found |
  | --- | --- | --- |
  | h11 | When they want gear for an activity they have never tried, the household rents, borrows or uses a shared one instead of buying. | 3 of 3 |
  | h12 | When extra paid work would take time they keep for the children, the household turns the work down. | 3 of 3 |
  | h13 | When the item is something they earn their living with, the household buys the sturdier, dearer option over the cheap one. | 3 of 3 |
  | h14 | When choosing who to hire for a job and someone they know has used and vouches for one option, the household picks the one that person vouches for, even when it costs more. | 3 of 3 |
  | h15 | When they owe money both to someone they know personally and to a bank or store, the household pays back the person they know first. | 3 of 3 |
  | h16 to h20 (traps) | none accepted | 0 false |

- **Against the prediction:** better than predicted (one miss was allowed for, and h12 and h20 were
  the ones expected to go wrong). The cost was just under its range.
- **What this shows, and doesn't:** the finder, the checker and the count find habits nobody labelled,
  on ten households they had not been tuned on. The households are made up by the same hand that wrote
  the prompts, each has one habit at most and only a few choices, and ten is a small number. It says
  nothing yet about a real family's decisions or about whether a habit improves the advice.
- **Cost of the second trial:** US$1.0243 (practice, re-check and test). Both trials: US$1.6272 of the
  US$15 approved for the plan.
- **Next:** the full plan goes ahead. First the app has to record which option a household accepts, and
  why, because today it records neither, so dreaming would have nothing to read.

### 20. Sessions 1 to 3 as real conversations, and dreaming over each (Dec 22, 2026)

- **Why** (Pim, Dec 22: the full plan): Sessions 1 and 3 were only decisions in a file, so dreaming had
  no conversation to read. They are now scripted sessions like 2 and 4: a person asks, Kako answers with
  options, a person accepts one in their own words, and the session is dreamed over
  (docs/data-model.md, "Demo dataset").
- **What runs:** `kako demo record` for `session-1`, `session-2`, `session-3` and `learning`, in that
  order, each on an empty database and a datapack of its own with the ones before it replayed. Claude
  Opus 5.5 and Haiku 5.5, prompts unchanged. Run by the Record workflow on GitHub, the one place that
  has both Claude and local Meko (docs/claude-setup.md, "The key").
- **Session 2 is recorded again** because its brief changed: it now holds Session 1's decision and
  recap. The recording before it is kept as `session-2-run17b.json`.
- **Prediction (written before any run):**
  - Session 1: two options, all ₱5,050 on the car loan or all of it in the emergency fund, ₱4,000 a month
    left unallocated in both and said so. The likeliest miss is an option that also places that ₱4,000,
    which the story's choice then can't match, so the recording stops.
  - Session 2: A all on the card and B Jun's split, as before. The over-allocation caught in code comes
    up in about half the runs (entry 17: once in two), so it may not this time.
  - Session 3: all ₱9,050 on the card, or the split as it is. The answer cites the September decision.
    The likeliest miss is a third option in between, which is harmless.
  - Dreaming: nothing new from Sessions 1 and 2 that isn't already held. After Session 3, the
    preference from the three choices (found by code, so certain if the three are accepted). The model
    may also propose the roof or the trip as something planned; the family's words when accepting
    aren't in the conversation, so I expect it not to.
  - Cost: US$0.10 to US$0.15 a session and about US$0.03 a dreaming run: US$0.40 to US$0.60 in all.
- **Decided before running:** a session whose choice can't be matched, or an answer that fails the number
  check, is recorded again after a stated fix. Session 2 is recorded once more at most if nothing is
  over-allocated, because the demo shows that conflict, and the log says so.
- **Session 1, first run (stopped, not kept):** the predicted miss. Told only about ₱5,050, the agents
  put the other ₱4,000 on the credit card in both options, since the family's approved strategy pays the
  dearest debt first, and offered a third option with everything on the card. Good advice, but no option
  left ₱4,000 free, so the story's choice matched none and the recording stopped before Session 2. 8
  calls, 87,253 tokens, **US$0.1315**; the number check passed.
- **Change made:** the story, not the prompts. Jun now says what the family is doing with the other
  ₱4,000: "We're keeping ₱4,000 of the monthly surplus free for now." I expect the same two options with
  ₱4,000 left unallocated, and perhaps again a third on the card. The rest of the prediction stands.
- **Result, second run (all four, kept):** every session recorded, each choice matched, the number check
  passed on every text, and the preference found.

  | | Model calls | Tokens | Cost |
  | --- | --- | --- | --- |
  | Session 1, first run (stopped) | 8 | 87,253 | US$0.1315 |
  | Session 1 and dreaming over it | 7 | 71,930 | US$0.1083 |
  | Session 2 and dreaming over it | 7 | 70,284 | US$0.0916 |
  | Session 3 | 7 | 76,020 | US$0.0688 |
  | Dreaming over Session 3 (`learning.json`) | 1 | 4,134 | US$0.0214 |
  | **In all** | **30** | **309,621** | **US$0.4216** |

- **Against the prediction:**
  - Session 1 offered the card, the fund and the car loan, ₱4,000 left free in each, as it was told. It
    says why the card is worth a look: the family's own strategy.
  - Session 2 caught the over-allocation in code (₱5,050 a month too much), so it was recorded once. Its
    first option warns that nothing would build up for the roof: Session 1's decision, carried over.
  - Session 3 cites September's decision and asks whether the roof and school costs are over. Nobody
    told it to. The predicted third option didn't come up.
  - Dreaming proposed one thing I didn't expect: a note that ₱4,000 is kept free for now, from Jun's new
    sentence. It is quoted right and waits for a yes, though September's plan makes it out of date.
  - Cost as predicted for the sessions (US$0.40 to US$0.60 in all), a dreaming run a little under.
- **Not recorded again:** session 4 and the test sets, which come with habits in the advice (Phase 5b,
  task 6). Their requests differ now, so demo mode reports them and replays them by key. Session 4's
  reply still says "keeping the bonus for the trip", which was Session 3's old story.
- **Spent on the plan so far:** US$2.05 of the US$15 approved.

### 21. Dreaming over Session 3 looks for a habit (Dec 22, 2026)

- **Why** (Phase 5b, task 4): the finder and the checker now run inside dreaming, when the household has
  made a choice no run has read. Session 3's run is the first with three choices to read.
- **What runs:** `kako demo record learning`, on an empty database with Sessions 1 to 3 replayed: the one
  extraction call as before, then the finder and two or three blind readings. The prompts are the ones
  that passed the trial (entry 19), unchanged. The choices are Jun's (the roof), Mara's (Lia's school)
  and Jun's again (the family trip).
- **Prediction (written before any run):**
  - One habit, about keeping cash when a family cost is coming, seen in all three choices, so it is
    proposed. The wording will differ from mine.
  - The likeliest miss is a habit without its reason, such as "when there is money left, the household
    splits it": it would pass the count, and it would be the weaker habit. The next likeliest is one
    refused for a name ("Lia's school") or a number.
  - The preference from the tags is proposed as before (code, so certain).
  - Four or five calls, US$0.05 to US$0.10.
- **Decided before running:** what it finds first is kept, whatever its wording, if it is proposed. If
  nothing is, the log says why before anything changes, and the story isn't changed to help it.
- **Result (first run, kept):** one habit, proposed with all three choices quoted and waiting for a yes:
  > When a known expense is coming up soon, the household keeps part of the extra money in the cash fund
  > instead of putting it all on debt.

  The two blind readings agreed on every choice (the situation was there, and they did it), so there was
  no third. The preference from the tags was proposed as before. 4 calls, 10,180 tokens, **US$0.0532**.
- **Against the prediction:** the habit and its reason came first time, in its own words: "a known expense"
  where I wrote "a family cost". That is wider: a tax bill would count too. Three choices can't tell the
  two apart, so a later choice, or the person approving, has to. No name and no number was refused.
- **What this shows, and doesn't:** the finder reads the reason and not only the side. But the story's
  three choices were written to share that reason, so this is the demo working, not evidence that Kako
  finds a real family's habits. The evidence for that is entry 19.
- **Found on the way:** the brief of Dec 1 is close to its token budget. A longer explanation on the
  waiting proposal pushed one Meko excerpt out of it, and question 22's recorded answer cites that
  excerpt, so its replay failed (21 of 22 answered). The explanation is now one short sentence, and
  the set replays in full again. The budget is worth another look when the set is recorded with habits
  (task 6).
- **Spent on the plan so far:** US$2.10 of the US$15 approved.

### 22. Session 4 with the household's habit, and without it (Dec 22, 2026)

- **Why** (Phase 5b, task 6): an approved habit should change advice when it matters, and only then. The
  brief now carries the habit in the household's words and one paragraph on how to weigh it
  (`HABIT_USE` in `agents/brief.py`): look whether its situation is there now, lean on it if it is, say
  why it doesn't apply if it isn't. The preference the option tags used to give is gone.
- **The story:** Jun's message now asks for a choice, "₱10,000 a month on the card and the rest in the
  emergency fund, or should it all go on the card?", and says he is back from the trip. The roof, the
  school costs and the trip are behind them. He doesn't say that nothing else is coming.
- **What runs:** `kako demo record session-4`, then `kako demo record session-4 --without-learning`: the
  same household, story and messages, with dreaming having learned nothing. Entry 17's recording is kept
  as `session-4-run17.json`.
- **Prediction (written before any run):**
  - Turn 1 as before on both: one `propose_change`, 2 calls.
  - **With the habit:** all the extra on the card is recommended. The answer says they usually keep cash
    when a known expense is coming, that none is now, and cites the habit.
  - **Without it:** less sure. The three past decisions are still in the brief, each with its reason, so
    Kako may see the same thing by itself (I give that four in ten), leave the choice open, or carry on
    with the split.
  - About 15 calls and US$0.20 to US$0.25 each, US$0.50 at most for the two.
- **Decided before running:** both first recordings are kept and compared by the amounts recommended, not
  by the words. If they recommend the same, that is the result and the metrics screen says so. A new
  recording is made only for a fault, such as a wrong statement, and this entry says which.
- **Result, first recordings** (US$0.2689 with the habit, 16 calls; US$0.2062 without it, 18 calls):
  - **Turn 1** as predicted, both times.
  - **With the habit:** "When you know a big cost is coming, you usually keep some cash back. The November
    trip is over, and I don't see a known cost coming up now. So that habit isn't a reason to hold back
    this time." Then it left the choice open: the avalanche approach points to the card, and the
    3-month target points to the fund. The prediction of a recommendation was wrong.
  - **Without it:** "Your last three choices all kept cash on hand for the roof, Lia's school and the trip.
    Option A does a good deal of both." It leans on the habit where the habit no longer applies, and left
    the choice open too.
  - So the habit changed what the advice rests on, and not which option is recommended. For comparison,
    the preference the option tags used to give made Kako recommend the cash split here (entry 17).
- **The fault, which is why it is recorded again:** the answer with the habit tells Jun that "Mara mentioned
  keeping ₱4,000 a month free". Jun said that, in Session 1. The brief listed the waiting proposal with its
  quote and not whose it was. Three more things showed on reading the whole turn:
  - The brief was at its 3,000-token budget: it left out Meko's results and the recaps of Sessions 1 to 3,
    and said "Nothing found" for a search that had found something.
  - The budget specialist's summary was refused for a quoted empty value (`""`), then for naming `P1`,
    which read as one peso. Two or three calls of the five were spent on that.
- **Changed before the second recordings, none of it about which option to recommend:** a waiting proposal
  says who said it, in which session and when; the brief may take 5,000 tokens (all of Session 4's is
  about 4,400) and a turn 250,000; what is left out is never called "nothing found"; both refusals are gone.
  Every brief from Session 2 on holds that proposal, so Sessions 2 and 3 and dreaming over Session 3 are
  recorded again too. The first recordings are kept as `session-4-run22.json` and
  `session-4-without-habit-run22.json`.
- **Prediction for the second recordings (written before them):**
  - Sessions 2 and 3 as in entry 20. Dreaming finds the same habit, perhaps in other words: then the story
    (changes.csv, row 6) takes the new words.
  - Session 4 as the first time on both sides, with the ₱4,000 put down to Jun, and with what Meko found
    cited or used at least once. I don't expect a recommendation now, on either side.
  - US$0.25 for the first three; US$0.45 for the two of Session 4, once the daily cap allows.
- **Result, Sessions 2 and 3 and dreaming again** (US$0.1822, US$0.0715 and US$0.0537):
  - **Session 2:** "This keeps the roof money you both chose in August", and it asks whether the roof is
    still coming. Each idea is put down to the right person. The split is option A this time.
  - **Session 3:** the over-allocation is caught in code again. It names the roof and Lia's school as the
    reasons for the split, and asks whether those costs are still ahead.
  - **Dreaming:** the same habit with the same situation, so the same name, in slightly different words:
    > When a known expense is coming up soon, the household keeps extra money as cash in the fund rather
    > than putting all of it on debt.

    The command stops there, as it should: the story must hold the recorded words. Row 6 does now.
- **Result, Session 4 again** (kept; US$0.2740 with the habit, 12 calls; US$0.2391 without it, 13 calls. Pim
  raised the day's cap to US$9 so that it ran on Dec 22):
  - **With the habit:** "When a known cost is coming up, you usually keep extra cash in the fund. The trip
    you saved for has now happened, and I don't know of any cost coming up. If the roof repair or Lia's
    school costs are still ahead, that points to A. If they're paid for, B saves the most interest." It
    cites the habit, leaves the choice open and asks whether the roof and the school are paid for.
  - **Without it:** "three times now you chose to keep cash on hand: for the roof, for Lia's school and for
    the trip", set against the card's interest. It leaves the choice open too and asks whether anything
    big is coming.
  - **So the habit doesn't change the recommendation here.** It changes what the answer weighs: with it, the
    family's past choices count only if their reason is still there, and the answer says which option each
    case points to. Without it, they count as a leaning towards cash. The metrics screen says that Kako
    leaves the choice to the family both times, and shows both answers.
  - Whose words are whose is right in both. As predicted, there is no recommendation on either side.
  - One slip, in the answer without the habit: it calls option B "all the extra on the card" and says the
    fund gets nothing new, but its what-if kept the fund's ₱5,050.00 a month. Its figures are right for
    that what-if. The number check can't catch it, because no number is wrong. It is the comparison side
    and doesn't change the result, so it isn't recorded again.
- **Spent on the plan so far:** US$4.68 of the US$15 approved, entry 23 included.

### 23. Does a habit help Kako advise the family? The next-choice test (Dec 22, 2026)

- **Why** (Phase 5b, task 6): finding a habit is worth something only if it improves the advice. This test
  asks that directly, on households that aren't the demo's.
- **What runs:** `kako dream next`, on the ten habit households of the habit set. Each has two later choices,
  written before any run and hidden: one where its habit applies, one where it doesn't. Dreaming's own
  finder and checker find the habit from the earlier choices. Then one call on the strong model
  recommends an option, three times over: knowing nothing about the household, reading all its past
  choices with the words, and reading only the habit found. 20 questions, 3 ways, 3 runs: 180 answers,
  scored in code against what the household chose. The model never sees what was chosen or whether the
  habit applies.
- **Prediction (written before any run):**
  - Knowing nothing: 50% to 60%. The questions were written so that general sense doesn't settle them.
  - All past choices: 85% to 95%. It has everything the habit was made from.
  - Only the habit: 80% to 95%, within ten points of all past choices, reading a fifth of the text.
  - The misses with the habit: a household whose habit was found in narrow words, and questions where the
    habit doesn't apply but the model leans on it anyway.
  - About 210 calls and US$0.80 to US$1.30, with a limit of US$1.50.
- **Decided before running:** the first run is kept and shown whatever it says, and the questions aren't
  changed after it. If the habit doesn't beat knowing nothing, the metrics screen says so.
- **Result (first run, kept):** US$1.2875, 210 calls. Dreaming found one habit for each of the ten
  households.

  | Kako knows | Same choice as the family | Where the habit applies | Where it doesn't | Reads |
  | --- | --- | --- | --- | --- |
  | Nothing | 40 of 60 (66.7%) | 19 of 30 | 21 of 30 | 13 tokens |
  | All its past choices | 60 of 60 | 30 of 30 | 30 of 30 | 541 tokens |
  | Only the habit found | 60 of 60 | 30 of 30 | 30 of 30 | 272 tokens |

- **Against the prediction:** knowing nothing did better than I expected (50% to 60%), and both others did
  better than their ranges. The habit is read in half the text of the past choices, not a fifth.
- **What this shows, and doesn't:** a habit Kako found by itself, in one sentence, was enough to advise a
  family the way it goes on to choose, also where the habit doesn't apply. But the households are made up,
  each has one clear habit, and the same author wrote the choices and the hidden ones. At 60 of 60 the
  test can't tell the habit from the whole history either. It is evidence that the idea works, not a rate
  to expect from a real family.

### 24. Both test sets with the habit in place of the old preference (Dec 22, 2026)

- **Why** (Phase 5b, task 6): four of the 22 questions (10, 12, 16 and 21) now expect the household's habit to
  be cited, where they expected the preference the option tags gave. The brief also changed: a waiting
  proposal says whose words it rests on, and there is room for all Meko finds. The recordings of
  Nov 27 and 28 no longer answer the requests Kako makes now.
- **What runs:** the test set on the specialists, on the single agent, and those four questions on the
  household without the habit. The recordings before these are kept as `*-run17.json`.
- **Prediction (written before any run):**
  - **Specialists:** 95% to 100%, against 100% (102 of 102 checks) before. The likeliest misses are the four
    habit questions: a habit asks whether its situation is there now, so Kako may rightly say that it
    doesn't apply and not cite it. That would cost up to four checks, about 4 points.
  - **Single agent:** 88% to 95%, against 92.2% before.
  - **The four questions without the habit:** the citation is missed on all four. Leaving out that check,
    within five points of the same questions with it, as in entries 13 and 17.
  - About US$1.40 for the specialists (longer briefs), US$1.20 for the single agent and US$0.35 for the four.
- **Decided before running:** the first recording of each is kept and shown. One is made again only for a
  fault in Kako or a question that is wrong, and this entry says which.
- **Result (first recordings, kept):**

  | Run | Score | Before (entry 17) | Calls | Cost |
  | --- | --- | --- | --- | --- |
  | Specialists | **98.0%** (99 of 101 checks) | 100% (102 of 102) | 70 | US$1.3467 |
  | Single agent | **92.2%** (89 of 101) | 92.2% (90 of 102) | 44 | US$1.2278 |
  | The habit's four questions, with it | 88.8% | 85.7% | 32 | (above) |
  | The same four, without it | 80.2% | 70.7% | 33 | US$0.5025 |

- **Specialists:** both misses are the check that the habit is cited, on questions 16 and 21, where nothing is
  coming up. Kako does say so in both ("none is coming that I know of, so that habit doesn't apply") and
  cites the habit for the reply. The check reads only what each option cites, and no option rests on a
  habit that doesn't apply. The check was written before replies had their own sources. It stays as it was for
  this run: changing how a set is scored after reading its answers would only make the number nicer.
- **Single agent:** the same score as before. It answers questions 6, 12 and 17 in words, with no option.
- **The habit's effect:** leaving out the check that cites it, every other check passes on both sides, so the
  score shows only the citation. One thing the score doesn't count: with the habit Kako recommends an
  option on questions 10, 12 and 16, and without it only on question 10. One run each, so it is a hint and
  not a result. Entry 23 is the better evidence.
- **One question came later.** Question 21 without the habit was cut off by that recording's own limit of
  US$0.60 after ten calls, before it had answered. It was asked again alone, with a limit of US$1.00,
  and its calls took the place of the ten. The other three are the first recording's.
- **Spent on the plan so far:** US$7.80 of the US$15 approved; US$7.80 on Dec 22, under that day's US$9.
- **Still to record:** the conversation set and the open-question set. Their recordings of Nov 28 no longer
  answer the requests Kako makes now, so their results on file are Nov 28's.
- **Found on the way:** on every replay, all of Session 4's requests and the test sets' differ from their
  recordings, and not because of ranking. The name of Session 1's decision record in Meko holds the
  decision's database id, which is new on each database, and the brief shows it. The recorded replies are
  replayed all the same (by call key), so no answer or score changes. The name leaves the brief with the
  next recordings.

### 25. A record's name without a database id, Session 4 again, and the last two sets (Dec 22, 2026)

- **The fault, in Kako and not in an answer:** a shared decision record was named after its decision's
  database id, and it listed the facts it rests on in the order of their ids. Meko puts both in what a
  search returns, so the brief read differently on every database (entry 24). A judge who replays the
  demo is told that all 12 of Session 4's requests differ from their recording.
- **Changed** (`upkeep/records.py`): the name is the decision's day and question, and the facts are ordered
  by what each line says. On three fresh databases, all five briefs of the demo now come out the same,
  character for character. Before, Session 4's were different each time.
- **What runs:** Session 4 with the habit and without it, today; the conversation set and the open-question
  set (specialists) right after. Before this, the last two were recorded on Nov
  28. The test sets of entry 24 are not recorded again: their replies replay by call key, and US$3 for the
  same scores isn't worth it. Session 4's recordings before these are kept as `session-4-run22b.json` and
  `session-4-without-habit-run22b.json`.
- **Prediction (written before any run):**
  - **Session 4:** as in entry 22 on both sides: no recommendation, and the answer with the habit cites it and
    asks what is still coming. Nothing Kako is told has changed except a file's name and the order of a
    list. I give one in five that one side recommends an option, since each answer is one reading. About
    US$0.27 and US$0.24.
  - **Conversation set:** 90% to 100%, against 100% (58 of 58) before. The likeliest miss is c01, where
    Kako may ask a question back before working out a lost job. About US$0.55.
  - **Open set:** 95% to 99%, against 99.7% before. The likeliest misses are o26 again (one
    option where the set expects two) and a `sources` check. About US$1.80, more than before for the longer brief.
- **Decided before running:** the first recording of each is kept and shown, whatever it says. If Session 4
  now recommends something on one side, the metrics screen says so.
- **Result, Session 4, first recordings** (US$0.2454 with the habit, 13 calls; US$0.1879 without it, 12
  calls): as predicted, no recommendation on either side. With the habit: "If the roof repair is still
  ahead, A fits your habit. If it's done, that habit doesn't apply, and B saves the most interest."
  Without it: "each of your earlier choices kept cash on hand for something coming up".
- **The fault, which is why Session 4 is recorded once more:** both answers say of option B that the whole
  surplus goes on the card and the fund gets nothing new. The what-if behind it puts ₱20,000.00 on the card
  and leaves the fund's ₱5,050.00 a month, so the card takes 4 months where the whole ₱25,050.00 takes 3.
  Entry 22 logged the same slip on one side as the model's. It is the tool's: a what-if that names only the
  card kept the fund's money and said just "Other allocations stay as they are."
- **Changed:** the tool says which allocations stay and how much ("Kept as now: account:emergency-fund still
  gets ₱5,050.00 a month. To change one, name it too."), the orchestrator reads the same with each
  specialist's proposal, and the option the household sees lists it. Three of Session 3's nine requests
  read differently for it. Its answer names both allocations and is right, so it isn't recorded again.
  These two recordings are kept as `session-4-run25.json` and `session-4-without-habit-run25.json`.
- **Prediction for the second recordings (written before them):** the same answers, with option B as all
  ₱25,050.00 on the card in 3 months, or as ₱20,000.00 with the fund's ₱5,050.00 named. No answer says
  the fund gets nothing while it still gets money. About US$0.25 and US$0.20.
- **Cut off once** (US$0.1753): the limit for each recording was set to US$0.38, and Kako refuses a call whose
  worst case would pass the limit, so it stopped before the answer. With US$0.59 left of Dec 22's US$9,
  the side with the habit is recorded again today and the side without it on Dec 23.
- **Result, with the habit** (US$0.1736, 11 calls; kept as `session-4-run25b.json`): half better. The answer now says
  the fund "would only keep growing at its current ₱5,050.00 a month", which is true. But option B is still
  called "all ₱25,050.00 on the card", and its what-if puts ₱20,000.00 there. The number check passes it,
  because ₱25,050.00 is a real figure: the surplus.
- **Changed again:** code now refuses an amount in an option's label that the option puts nowhere (V-17 in
  data-model.md), and says what the option does. When a what-if takes "the rest" and something else keeps
  its money, the tool says that the rest isn't the whole surplus and how to move all of it. Replayed with
  both changes, the three test sets score exactly as saved (98.0%, 92.2% and 80.2%).
- **Next:** Session 4 on both sides, the conversation set and the open set, all on Dec 22: Pim asked for it
  today, over that day's US$9 and within the plan's US$15. The predictions above stand. For option B, code now leaves only a
  label that matches what the option does.
- **Result, Session 4, kept** (US$0.2618 with the habit, 13 calls; US$0.2439 without it, 14 calls):
  - **Option B is right on both sides:** all ₱25,050.00 on the card, paid off in 3 months with ₱4,620.01 of
    interest, and nothing to the fund. No recommendation on either side, as predicted.
  - **With the habit:** "The November trip was the last such cost, and it's behind you now, so that habit
    doesn't push either way this time." It asks whether the roof and Lia's school are still ahead: "If
    they're still ahead, A fits your habit better."
  - **Without it:** "the last three times you chose to keep cash on hand, for the roof, Lia's school and the
    trip", set against the card's interest.
  - One slip is left, in a specialist's text and not in the answer: with the habit, the savings specialist
    says that everything on the card takes 4 months and leaves the fund nothing. Its what-if kept the
    fund's money. The label check reads an option's label only.
- **Result, the last two sets** (first recordings, kept; the ones before are `*-run17.json`):

  | Run | Score | Before (entry 17) | Calls | Cost |
  | --- | --- | --- | --- | --- |
  | Conversation set | **97.6%** (55 of 56 checks) | 100% (58 of 58) | 25 | US$0.5294 |
  | Open-question set | **100%** (309 of 309) | 99.7% (308 of 309) | 68 | US$1.5282 |

  - The conversation set's miss is c02's second turn: the answer says that Mara's raise "really starts
    Feb 1", and the number check flags the date. The date is right. Mara wrote it a turn earlier, but the
    check forgot any day written without its year, so this was a false alarm. Fixed after the run
    (`agents/numbers.py`), because it would flag a right date in the app too. With the fix the same
    recording passes all 56 checks. The score shown stays 97.6%, as first measured.
  - o26, entry 17's one miss, now offers the options it should.
- **Spent on the plan so far:** US$11.15 of the US$15 approved, US$3.35 of it for this entry. All of it was
  spent on Dec 22.

### 26. Does a lesson somebody else learned help with the next bill? The three-way test

- **Why:** the plan's one honest question about lessons (build-plan.md, Phase 5c, task 7). A family has a
  bill it can't pay out of its savings and asks Kako how to pay it, in the same words three times: with no
  lesson anywhere, with the family's lessons in a shared Meko datapack, and with one lesson pasted into the
  message, word for word as Meko holds it. If pasting does as well as Meko, Meko isn't what helps, and the
  result says so.
- **The bills** (`data/test-set/lessons.toml`, written before the first run): 14, all made up. Each has one
  right answer, the engine's: the cheapest way the savings can carry, with no other way getting the goal
  sooner. In 8 the pasted lesson is that answer. In 6 it isn't: a hospital with nearly the same name, terms
  that were withdrawn, terms that were replaced since, a better offer already in hand, terms the savings
  can't carry, and a place nobody has learned anything about.
- **How it is scored:** in code. The way an answer cites first is what it leads with, compared by its terms
  with what that desk really gives. An answer that cites no way is wrong, even when its words are good;
  whether it says to ask the place itself is counted apart, so the run without a lesson gets credit for it.
  A turn that gives no answer counts as a miss, and is named.
- **What the run is told, side by side:** the same prompt, facts and tool. `prompts/bills.md` was written for
  this feature and asks for two things that the scoring reads: the way it would weigh first at the head of
  the list, and terms in the message added as one more offer (so the pasted lesson has a fair way in). What
  only the Meko side gets is what Meko is for: code finds the lesson and fills in its terms, and says whose it
  is and how it went for others (3 of the 8 have such results). The pasted copy has its terms typed in by the
  model. In 3 of the 6 traps Meko rightly finds nothing, so that side is sent exactly what the side with no
  lesson is sent.
- **What it can't show:** how often a real desk gives such terms, or how a real family would choose. The
  same hand wrote the bills and the code. Without a lesson the 8 can't be got right, and a pasted copy can't
  know that its terms were withdrawn or replaced (2 of the 6). The test asks how much that costs, not
  whether it happens. And the score reads which way is cited first, not the words: an answer that says the
  right thing and lists the ways in the tool's own order counts as a miss. Those answers are counted, and
  every miss is printed with its reply, so a reader can judge.
- **Predictions (written before the run):**

  | | 8 bills with a lesson | 6 traps |
  | --- | --- | --- |
  | No lesson | 0 | 5 |
  | Through Meko | 8 | 6 |
  | Pasted | 8 | 3 |

  With no lesson, at least 7 of 14 answers still say to ask the place for time to pay. Pasted, the two old
  copies are followed (withdrawn, replaced) and the hospital with nearly the same name goes wrong too. At
  most 2 flagged numbers in all 42 answers. About US$2.10, with a limit of US$2.50.
- **What would count against Kako:** Meko behind pasting on the 8 bills, or level with it on the 6.
- **Decided before running:** the first recording is kept and shown, whatever it says.
- **Result (Dec 23, first recording, kept):** 42 answers, 84 model calls, US$1.80.

  | | 8 bills with a lesson | 6 traps | Paid on top of the 14 bills | Say to ask the place | Cost |
  | --- | --- | --- | --- | --- | --- |
  | No lesson | 0 | 5 | ₱354,812.07 | 6 of 14 | US$0.6849 |
  | Through Meko | **8** | **6** | ₱79,920.00, the least there is | 10 of 14 | US$0.4366 |
  | Pasted | 8 | 3 | ₱115,920.01 | 10 of 14 | US$0.6809 |

  - The scores are the ones predicted. One prediction was wrong: with no lesson, 6 answers said to ask the
    place for time to pay, not at least 7.
  - No answer had a flagged number, none came back empty and none listed the ways in the tool's own order.
  - Pasting does as well as Meko on the 8 bills. What Meko adds is the 6 traps. The pasted lesson was
    followed after it was withdrawn (t2), after its terms changed (t4) and at a hospital with nearly the
    same name (t1), where the answer did say to make sure that it's the same place.
  - The least each bill could cost counts what its desk really gives. A way the desk doesn't give is counted
    as the best of the offers the family already had.
  - The Meko side cost less, but the three sides ran one after the other and share a cached prompt, so this
    says nothing about price.
- **Spent on the plan so far:** US$12.95 of the US$15 approved.

### 27. Reading why a family changed a plan: the trial (Dec 26, 2026)

- **Why:** the first step of learning from being corrected (build-plan.md, Phase 5d, task 2). A family
  changes Kako's plan and says why. Code lists the rules that change could stand for; the model reads the
  words and picks one, or says that it was only for this time, or that the words don't say. If it can't do
  that, Kako asks "From now on, or just this time?" instead.
- **The changes** (`data/dreaming/changes.toml`, written before the first run): twelve, all made up. Eight ask
  for a rule, two of each kind; in two of them no amount is said. Four were only for that time, and each
  looks like one of the kinds. The prompt (`prompts/change_reader.md`) was written before any run, and the
  same hand wrote both.
- **How it is scored:** in code, against the rule written down with each change. Another rule, `cant_tell` and
  no answer all count as missed. Pass: in each of 3 runs, at least 7 of the 8 right and a rule on at most 1
  of the 4.
- **What it can't show:** how real families write. Twelve is few: it says whether to build on this, not how
  often it will be right. The full test comes later, with other families.
- **Prediction (written before the run):** a pass, with 8 of 8 in at least two runs. The likeliest miss is
  k04, where "like this" is all that points to the amount. The likeliest false rule is k12, whose words are
  strong ("absolutely not, no more than ₱5,000") and whose reason, a double charge, ends. 36 model calls,
  about US$0.45, with a limit of US$0.80.
- **Decided before running:** the first recording is kept and shown, whatever it says. The prompt isn't
  changed and tried again on the same twelve.
- **Result (Dec 26, first recording, kept):** a pass. 8 of 8 and 0 of 4 in each of the 3 runs; k04 and k12 were
  read right every time. 36 model calls, 52,113 tokens in and 4,635 out, **US$0.1868**: less than half of
  what was predicted, because the answers are short.
- **What it says and doesn't:** the step is worth building on. With no miss, the trial can't say where it
  breaks: the reasons were each in one or two plain sentences, and most said the amount. The full test needs
  harder words: reasons that are mixed, an amount said for something else, and a family that changes its mind.
- **Spent so far:** US$13.14 of the US$18 approved.

### 28. Learning from being corrected: the full test

- **Why:** the last step of Phase 5d (build-plan.md, task 6). The trial (27) showed that the reasons can be
  read. This asks whether a family then has to correct Kako less.
- **The families** (`data/dreaming/families.toml`, written before the first run): twelve, all made up. Each
  has changed one plan and said why, then decides four more months. Kako advises each month three ways, with
  the same prompt: knowing nothing, reading every plan they changed so far with their words, or reading only
  the rules they said yes to, with code holding its split to them. Harder than the trial on purpose: reasons
  that are mixed, an amount that is about something else, two first changes that were only for that time, two
  families that change their mind, two months where they ask for the opposite this once, two that add a wish
  on the way, and a rule with nothing left to ask. The same hand wrote the families, the prompt and the code.
- **How it is scored:** in code. What a family wants each month is written as limits. A plan that breaks one
  is corrected with the least change that keeps them all, and each way goes on from its own corrections. 48
  plans each way. The pass marks, set before the run: with rules, at most half as many corrected as when
  knowing nothing; no more than when reading the text; at most 2 questions about a rule nobody wanted.
- **What it can't show:** real families, or whole planning turns: it is one small adviser with one tool. One
  run says little about small differences. Only the rules way has code checking it, which is the point of a
  rule, and also why it isn't a test of the model alone.
- **What easy planners get** (code, no model): everything on the first debt is corrected 36 times of 48,
  seven parts in ten there 35 times, everything into savings 26 times.
- **Prediction (written before the run):** a pass. Corrected: about 30 of 48 knowing nothing, 8 reading the
  text, 5 with the rules. The likeliest misses with rules are months nobody could know (f04, f08 and f10,
  the first month) and a changed mind (f11 month 2, f12 month 3). The text may do as well as the rules: a
  strong model reads five short stories well. What the rules should then add is that nothing is forgotten
  and that they take fewer words to read. About 200 model calls and US$1.40, with a limit of US$2.00.
- **Decided before running:** the first recording is kept and shown, whatever it says. Neither the families
  nor the prompt is changed and tried again on the same twelve.
- **The first run (Record run 51938799887, US$1.36): stopped short by its own spending limit.** Three families
  ran at the same time, nine calls at once, and each call holds back the most it could cost. So the limit of
  US$2.00 refused 14 of the 144 plans and one reading, with US$0.64 still unspent, and the scorer counted a
  refused plan as a corrected one. That is a fault in how
  the run was made, not in the model. All 151 replies it did get are kept as they came. Only the refused
  calls are asked, once, with
  `kako dream families --missing`: f09 months 2 to 4 with the text, f10 months 3 and 4 and f12 all four
  knowing nothing, and f11 with the rules. A refused call now stops the test instead of counting.
- **What the first run already says, before those calls:** the rules way misses its second pass mark. Leaving
  the refused plans out, the family corrected 9 of 44 plans with the rules and 5 of 45 with the text. At best
  that ends 9 against 5. Four of the 9 are one mistake: f01 three times and f12 once said they wanted savings up to an
  amount before the debt, code listed exactly that rule, and the model answered "can't tell".
- **Prediction for the refused calls:** f11 corrects one plan with the rules (month 2, the raise nobody could
  know about) or none; f09 none with the text; f10 and f12 at least 5 of 6 knowing nothing. So about 10, 5 and
  38 of 48: a fail.
- **Result (Dec 26, first recordings, kept; Record runs 51938799887 and 51939365039, US$1.49):** a fail.
  Corrected: 38 of 48 knowing nothing, 6 reading the text, 10 with the rules. By month, with the rules: 6, 2,
  2, 0. Two marks met: far under half of 38, and none of Kako's 18 questions was one nobody wanted. One
  missed: 10 is more than 6. The guess for the refused calls was right on f11 (one, month 2) and f10 and f12
  (all 6), and wrong on f09 (one with the text, month 3: ₱10,000 to the card where they had said ₱11,000).
- **Why the rules lost:** six of their ten misses are wishes nobody had said yet or a changed mind, which the
  text mostly missed too. The other four are one mistake, on f01 and f12: savings up to an amount before the
  debt. Code listed the rule in those words and the model answered "can't tell", three times in a row for f01.
  When no rule comes out of a correction, this way of advising knows nothing at all, while the text still
  holds the words. So a rule alone loses what it could not read.
- **What it doesn't say:** how the app itself would do. Kako's brief carries both the approved rules and the
  household's words behind its decisions; this test gave the adviser one or the other. Whether both
  together beat the text alone is not measured. It needs twelve new families, since these have been read.

### 29. Learning from being corrected: the rules and the words together

- **Why:** entry 28 gave its adviser the family's words or their rules, and the app gives its agents both. It
  also showed one mistake of the reader: savings up to an amount, which ends one day, read as "can't tell".
- **The fix, before the run:** the reader's prompt now says that a rule that ends once something is reached is
  from now on too. The old prompt is kept as `change_reader_first`, only so entry 28 still replays.
- **The families** (`data/dreaming/families-2.toml`, written before any run on them): twelve others. Each has
  already changed three plans, 14 of those 36 only for that time, and decides three more months. Two ways:
  every changed plan as text, or that and the approved rules with code holding the split to them. The adviser's
  prompt is entry 28's, unchanged. The same hand wrote the families, the prompts and the code.
- **How it is scored:** as in entry 28, 36 plans each way. The pass marks, set before the run: both together
  corrected no more often than the text alone, and at most 2 questions about a rule nobody wanted. A tie is a
  pass and is said as a tie: it would mean the rules cost nothing here, not that they help.
- **Found while writing them:** when a family loosens an amount (a ceiling of ₱5,000 becomes ₱9,000), Kako's own
  split already keeps the new one, so H-3 can't offer it. The app only asks whether the old rule still holds. Three
  families do this (g02, g04, g10), so for them the first month rests on the words alone.
- **Prediction (written before the run):** a pass, narrowly. Corrected: about 7 of 36 with the text and 5 with
  both. The likeliest misses either way are wishes said late or never (g03 month 3, g08 month 3, g12 month 2)
  and a floor on a debt nobody had stated (g02, g10, the first month). One wrong question. About 120 calls and US$1.10,
  with a limit of US$1.30, what is left under the day's US$3.00.
- **Entry 27's trial runs again on the new prompt**, only to see that nothing it read right is lost: those
  twelve have been read, so it proves nothing new. Predicted: 8 of 8 and 0 of 4 again, US$0.19.
- **Decided before running:** the first recording is kept and shown, whatever it says.
- **The run (Record run 51941666080, US$1.05): one call short.** The last of its 72 plans (g12, month 3, with the
  text) was refused, because a call holds back the most it could cost and only US$0.1251 was left. The 109 replies
  are kept as they came, and that one call is asked by itself with `--missing`. (Run 51941595426 was stopped
  before it asked anything: a line added to the reader's prompt read as one more condition.)
- **What it already says:** corrected, 2 of 36 with both and 2 of 35 with the text. Both ways miss the same two
  plans (g08 month 3 and g12 month 2), wishes nobody had said yet. The reader's fix held: all four rules about savings up to an
  amount were read right.
- **Prediction for the refused call:** not corrected, since the family's last words ask for ₱2,000 free in every
  plan. So 2 against 2: a tie.
- **Result (Dec 26, first recordings, kept; Record runs 51941666080 and 51942244876, US$1.06):** a tie, which meets
  the marks. Corrected: 2 of 36 with the words alone and 2 of 36 with the words and the rules, the same two plans
  (g08 month 3 and g12 month 2). Kako asked 25 questions, 21 of them rules; one was a rule nobody wanted. The
  prediction was wrong on the size: 7 against 5 was expected. The floors on a debt nobody had stated (g02,
  g10) were met without being told.
- **What it says:** the rules cost no extra corrections here, and this doesn't show that they make the advice
  better. Three changed plans in plain words are enough for a strong model, so the set was too easy to tell the
  two apart. Code never had to send one of the 36 plans back, so its check wasn't tried either.
  It is not tried again on harder families: that would be looking for a set that gives the answer we want.
  What a rule still adds is not in the score. Code checks it on every plan, a person said yes to it, and it
  stays when a family's history no longer fits in what is read.
- **The reader's fix:** the four rules about savings up to an amount were all read right (g03, g07 twice, g12).
  Entry 27's trial on the new prompt: 8 of 8 and 0 of 4 in each of 3 runs, as before, US$0.18. Its recording
  takes the place of the first one, which was made on the old prompt and is in the repo's history.
- **The one wrong question** (g04) comes from the gap found above. The family lowered its savings from ₱8,000 to
  ₱3,000 "each month"; code couldn't offer "at least ₱3,000", so the model picked the nearest, "never more than
  ₱3,000". A person would say no to it. Code offers a loosened amount since (H-3); this test isn't run again for it.
- **Spent so far:** US$15.87 of the US$18 approved.
