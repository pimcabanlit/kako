# Kako: notes for Claude

Kako is a household financial planner built for ContextCon 2026, Challenge 05.
Working dates (Manila time): feature freeze Jan 10, 2027, submit Jan 16, deadline
Jan 18, 3:59 PM. Check the official ContextCon rules before any decision that
touches eligibility or submission.

## Key documents (read before changing behaviour)

The docs in `docs/` are the source of truth, and code follows them. If code and a doc
disagree, raise it, and update the doc in the same change once agreed.

- `docs/concept.md`: the problem, what Kako does, principles, how it uses Meko, scope.
- `docs/contextcon-2026.md`: dates, Challenge 05 brief, judging, prizes, submission
  checklist, Meko Free-tier limits, open questions.
- `docs/build-plan.md`: decisions already made, phases with a "Done when" test for each
  task, stretch goals, risks, video storyboard, open questions.
- `docs/architecture.md`: components, how a planning turn, a life event and dreaming flow,
  how Kako uses each part of Meko, agents, where data lives, controls, cost plan.
- `docs/data-model.md`: the data contract. Every Postgres table, the fact history rules
  (valid from, valid to, replaced by; replace versus retract), what Kako keeps in Meko,
  the calculations, validation rules and a worked example. A schema change updates it
  in the same PR.
- `docs/requirements-map.md`: every ContextCon rule, Challenge 05 objective, judging
  criterion and prize against what is built. Update a row when its status changes.
- `docs/meko-setup.md`: how Kako reaches local Meko and Meko Cloud, and the Phase 1 spike answers
  (traces, API keys, self-learning, extraction, AMP), each with what was run.
- `docs/azure-setup.md`: Kako's Azure side (resource group, budget, Foundry deployments, app
  registration, role, settings), how to check it with `check-models`, and lessons learned. No secrets.
- `docs/claude-setup.md`: Kako's Claude side (the key, its one variable name and why, the
  models, efforts and prices, prompt caching, thinking blocks), how to check it with
  `check-models`, and what has and hasn't been run on it. No secrets.
- `docs/tuning-log.md`: each real model run that tunes a prompt or a tool, with its prediction
  written before the run.
- `docs/results.md`: everything Kako measured in one table, misses included. Written by `kako results --write`,
  never by hand.
- `docs/look-and-feel.md`: the web app's colour tokens (one meaning per colour), type, shapes
  and style rules, dark and light. The theme in `web/src/app/globals.css` follows it.
- `REVIEW.md`: what the AI reviewer reports as Important, and the risk tier of each
  kind of change. Every PR states its tier and the file that set it.

## The one rule

The engine calculates, the agents explain and propose, the household decides.
Every peso figure comes from deterministic code; agents never do the maths.

## Decisions already made

- The product and repo name is **Kako**. "Myrqen", "Sank" and "Plankeeper" in
  older notes mean the same app.
- Nothing is silently overwritten. Every fact keeps its source, the date it took
  effect, and what replaced it, so "why is this different from before?" can be answered.
- Dreaming proposes, a person approves. Nothing becomes shared household knowledge
  without a yes.
- Four areas: budget, debt, savings, goals. Tax is knowledge-base reference only,
  never calculated.
- One orchestrator calls four specialists as tools and reconciles them. Dreaming runs
  as a background job after each session. Models come from **Claude** on Anthropic's API
  (Pim, Nov 27: Claude from now on, to save on cost; Foundry may come back later, behind
  `KAKO_MODEL_PROVIDER=foundry`). Before that they came from **Azure AI Foundry** (OpenAI
  model deployments, signed in with Entra ID; Kako has its own Azure resource group and
  budget). Every model call goes through one model-manager module in the FastAPI backend;
  Next.js frontend.
- The honest line: Kako's agents investigate, try what-ifs and propose; the engine
  checks every figure; the household decides. Never say the agents "negotiate" or
  "learn" on their own.
- Meko Cloud extracts memories from what the user says. Kako treats those as candidates:
  dreaming reconciles them and the household approves, like any other proposal.
- The laptop runs only the backend and web app, natively on Windows, for the video.
  Development and tests run in cloud sessions and CI against local Meko; no Docker or
  WSL on the laptop.
- Meko Cloud holds the demo only; development and tests run against local Meko.
  Household data goes in AMP (Postgres in the datapack) if the Phase 1 test passes,
  otherwise plain Postgres.
- The demo household is a synthetic Philippine family, explained in plain terms:
  pesos, with 13th-month pay, SSS and Pag-IBIG as knowledge-base documents. No real data.
- One shared household datapack first. Per-person privacy is a stretch goal (needs Meko
  Pro; entrant Pro access is not being pursued).
- Out of scope: tax calculations, bank connections, real data, investment product picks.
- The repo is public and all rights reserved (no open source license). Switch to
  Apache-2.0 only if the full ContextCon terms require open source.

## Meko toolkit (use it, don't work from memory)

Kako is built on Meko, the context and memory platform behind ContextCon. This repo
loads Meko's own Claude Code toolkit, so every session starts with it:

- **`.claude/settings.json`** adds Meko's marketplace (`yugabyte/meko-skills`) and turns on
  the `meko-agent-skills` plugin: the `meko-mcp-tools` and `meko-select-datapack` skills,
  plus hooks that capture each session as a Meko conversation (SessionStart, PreCompact,
  SessionEnd).
- **`.mcp.json`** adds the `meko` MCP server at `MEKO_MCP_URL` (default: local Meko,
  `http://127.0.0.1:7777/mcp`) with `MEKO_API_KEY` as its bearer token. The plugin's hooks
  read the same two variables, so build sessions are captured to local Meko, not Meko Cloud.

| Need | Use |
| --- | --- |
| Memory, conversations, knowledge base, datapacks, artifacts, traces, AMP Postgres | The `meko` MCP server (`context_search` first, then `memory_search` or `knowledgebase_search`) |
| How to call the tools, ids, datapack routing | The `meko-mcp-tools` and `meko-select-datapack` skills (and their `references/`) |
| The `meko` and `meko-cli` commands, local server, REST API | [yugabyte/meko](https://github.com/yugabyte/meko) README and `src/meko/docs/` |
| Product docs, MCP reference, limits | [docs.mekodata.ai](https://docs.mekodata.ai/) (MCP server: `/reference/mcp-server/`), [pricing](https://mekodata.ai/pricing/) |
| Meko in Claude outside this repo | Meko's [Claude page](https://mekodata.ai/claude/): the claude.ai connector from [the directory](https://claude.ai/directory/connectors/meko), or `npx @yugabytedb/meko-mcp --client claude-code` for Claude Code elsewhere. One path per client, never both; sign in with the same identity as the Meko account |
| Questions to the Meko team | [Meko Discord](https://mekodata.ai/discord/) |

Setup on a new machine (Linux or Apple Silicon macOS):

```
curl -fsSL https://mekodata.ai/install.sh | sh   # local Meko, no sudo
meko start
export MEKO_MCP_URL=http://127.0.0.1:7777/mcp
export MEKO_API_KEY="$(meko token)"
claude                                          # trust the folder; accept the meko-skills marketplace and plugin
```

Check with `/mcp` (the `meko` server is connected) and `/plugin` (meko-agent-skills is on).

Local Meko runs on Linux (x64, arm64) and Apple Silicon macOS only. On Windows use WSL or a
cloud session. If `mekodata.ai` is blocked (as in cloud sessions), install the same release
from GitHub: Meko's `install.sh` with `--version <X.Y.Z>`, from
`github.com/yugabyte/meko/releases/download/meko-v<X.Y.Z>/install.sh`.

Cloud sessions that hold several repos start in the folder above them, so they don't read
`kako/.claude/settings.json` or `kako/.mcp.json`. The cloud environment ("First TEst") does the
same setup at user scope instead. Its setup script runs the block below, and two environment
variables go with it: `MEKO_MCP_URL=http://127.0.0.1:7777/mcp` (points the capture hooks at
local Meko; cloud installs need no token from this machine) and `MCP_TIMEOUT=60000` (gives the
first connect time to wait for Meko).

The setup script can still be running when Claude Code reads its config, so the block registers
`meko` first, as a command that waits for the `meko` binary, starts Meko, then bridges to its
HTTP endpoint with `mcp-remote`. That also restarts Meko in a resumed container, which doesn't
run the setup script again. The command is built in three lines because the environment's setup
script allows at most 200 characters a line; it registers exactly the same command. It installs
Meko's newest release, because Meko takes old ones down and a pinned one then installs nothing.

```
# Kako: local Meko + Meko's Claude Code plugin, at user scope (sessions start above the repos).
# Registers the meko server FIRST, so it is in Claude Code's config before Claude Code reads it.
# The server command waits for the meko binary, starts Meko, then bridges stdio to HTTP,
# so every session start and resume starts Meko.
if [ -d kako ]; then
  claude mcp remove --scope user meko || true
  MEKO_CMD='for i in $(seq 40); do [ -x "$HOME/.local/bin/meko" ] && break; sleep 1; done; '
  MEKO_CMD="$MEKO_CMD"'"$HOME/.local/bin/meko" start >/dev/null 2>&1; '
  MEKO_CMD="$MEKO_CMD"'exec npx -y mcp-remote@0.16.6 http://127.0.0.1:7777/mcp --allow-http'
  claude mcp add --scope user meko -- sh -c "$MEKO_CMD" || true
  curl -fsSL https://github.com/yugabyte/meko/releases/latest/download/install.sh \
    | sh -s -- --no-service --non-interactive || true
  ~/.local/bin/meko start || true
  claude plugin marketplace add yugabyte/meko-skills || true
  claude plugin install meko-agent-skills@meko-agent-skills --scope user || true
fi
```

Tested Nov 17, 2026 with Meko 1.20261116.0. In this repo: the `meko` server listed 40 tools,
the plugin's skills loaded as `meko-agent-skills:meko-mcp-tools` and
`meko-agent-skills:meko-select-datapack`, and the SessionStart hook captured the session into
local Meko (agent id `claude_code:kako`), not Meko Cloud. In a fresh "First TEst" session with
the block above: `meko` connected from the first turn with all 40 tools, both skills loaded,
and the session was captured to local Meko 2 seconds after Meko started. The plugin's own
Meko Cloud server fails to connect there (the network blocks `mcp.mekodata.ai`); that is
expected and keeps build sessions off Meko Cloud. The environment's script was updated to this
block on Nov 17, 2026; with Meko stopped by hand, opening the `meko` server started it again in
about 3 seconds.

Nov 27, 2026: Meko took the 1.20261116.0 release down (its install.sh answers 404), so CI
and the block above moved to 1.20261126.1, the release `releases/latest` pointed to that day. The
full test suite passed on it, unit and integration on local Meko.

Dec 22, 2026: 1.20261126.1 was taken down too. CI moved to 1.20261215.0, the newest that day (the
full test suite passed on it), and now falls back to Meko's newest release, with a warning, when the
pinned one is gone. The block above stopped naming a version for the same reason.

Rules:

- If the `meko` MCP server or the Meko skills are not loaded in a session, say so before
  writing Meko code instead of guessing.
- Free tier: 1,000 conversations account-wide, and every captured session, test run and
  evaluation uses one. Dev, tests and build sessions use local Meko; point `MEKO_MCP_URL`
  at Meko Cloud only for the demo datapack.
- The plugin also declares a Meko Cloud MCP server (`https://mcp.mekodata.ai/mcp`, OAuth).
  Leave it unauthenticated unless you are working on the demo datapack.
- Never ask for, print or commit tokens. `MEKO_API_KEY` lives in the shell or a gitignored
  `.env`; `.env.example` lists the names.

## Conventions

- Two-space indentation (four for Python), LF line endings. See `.editorconfig`.
- Never commit secrets, API tokens, or `.env` files.
- Ship in small PRs: base files, docs, toolkit, the doc set, `REVIEW.md`, then CI.
- Every PR states its risk tier from `REVIEW.md` and the file that set it.

## Commands

Run from `backend/`. Keep this list current as commands are added.

```
uv sync                                   # install exact versions from uv.lock (Python 3.12)
uv run ruff check . && uv run ruff format --check .
uv run mypy                               # strict, src/kako
uv run pytest                             # unit tests; integration tests skip unless the two variables below are set
KAKO_TEST_DATABASE_URL=postgresql://<user>:<password>@127.0.0.1:5432/kako_test \
KAKO_TEST_MEKO_URL=http://127.0.0.1:7777/mcp uv run pytest   # also against local Postgres and local Meko (never Meko Cloud)
uv run kako migrate                       # Alembic upgrade to the latest schema (KAKO_DATABASE_URL)
uv run kako api                           # /api/v1 on 127.0.0.1:8000 (loopback only: no sign-in yet); /api/v1/health, /api/v1/sessions (turns, trace), /api/v1/plans (each with its why, /accept: an adult takes an option, or their own version of it, and says why, /change: an option with their amounts worked out, nothing kept, /compare: its options beside today's plan, and /tried: beside every plan code can try), /api/v1/timeline, /api/v1/decisions, /api/v1/metrics (and /metrics/meko), /api/v1/money, /api/v1/date, /api/v1/every-plan, /api/v1/bill (and /choose), /api/v1/lessons, docs at /api/v1/docs
uv run kako check-models                  # the provider's settings, sign-in (Claude: KAKO_ANTHROPIC_API_KEY; Foundry: Entra ID), one tiny call per model; exit 1 on a FAIL
uv run kako demo load --through 2026-12-01T12:00+08:00   # the demo household: its seed, then each approved change up to then
uv run kako demo load --data ../data/homecoming/family --through 2026-12-03T20:00+08:00   # the family with a mother abroad and its six real months, in a database of its own (the app reads one household); set KAKO_DOCUMENTS_DIR to the same folder before asking about them
uv run kako validate                      # V-01 to V-08, V-16, V-18 and V-19 over the household's facts; exit 1 on any (--household)
uv run kako proposals list                # what waits for the household (--status pending|approved|rejected|expired|all, --household)
uv run kako proposals approve <id>… --by Mara   # approve together and write what each names, offer what is now ready to share, then Meko upkeep (--no-meko; --confirm-promotion: a promotion's second yes); again changes nothing (reject: the same, --because "…": why not, kept with the no)
uv run kako figures --on 2026-09-15 --known-at 2026-09-15T18:00Z   # the engine's figures then (--household, --save)
uv run kako path                          # the household month by month at its plan, to the month a goal that waits is reached (--on, --known-at, --household, --months N; --facts 14: every fact month 14 read)
uv run kako bill 70000 --offer "Lending app" 0% 6 6% 15% --offer "Hospital note" 30% 6 0% 0%   # one bill paid in different ways: what each costs and the day a goal that waits is reached (an offer: share now, payments, flat rate a month, share the lender keeps; --at "San Roque Hospital" --bill-kind hospital: also the terms a kept lesson says the place takes; --on, --known-at, --household)
uv run kako every-plan                    # every plan that fits in a sentence, each through every bad month, beside today's (--bill 70,000, --without 3: the months the largest pay stops, --on, --known-at, --household)
uv run kako lessons                       # lessons people share (docs/data-model.md, "Lessons"): list, learn, test (beside a bill really paid), find --at --keep, went held|failed --tell-others, used, withdraw, sync; needs KAKO_MEKO_SHARED_DATAPACK_ID to cross to anyone else
uv run kako months                        # what the household's real months say: each spend and pay beside what it told Kako, whether an average would have missed by less, and the date each way (--on, --known-at, --household; --propose: ask the household to use an average that earned it)
uv run kako months --test                 # the same rule on 600 made-up families whose spends are known (--save: data/test-set/results/months.json)
uv run kako demo upload                   # the demo's statements and reference documents into Meko's knowledge base (counted in meko_call)
uv run kako ask "How hard should we pay down the card?" --on 2026-09-15 --seed s2:t1   # one planning turn (--title, --known-at, --household, --no-meko, --by Mara: who says it)
KAKO_MODEL_MODE=replay KAKO_RECORDED_RESPONSES=../data/recorded/session-2.json uv run kako ask …   # the same turn from a recording, no model call
uv run kako turns list                    # turns that stopped before they were answered; `finish` finishes them without asking, or paying for, a finished model call again (--session, --household; the API does it by itself when it starts)
uv run kako demo run                      # demo mode: migrate, upload the documents, tell the story in time order: replay the scripted sessions, each choice accepted, with dreaming over Session 3 before session 4 (local Meko, no Azure)
uv run kako demo run --test-set           # … and replay the agent test set for each recorded architecture (--strict: refuse a request that differs from its recording)
uv run kako demo run --your-turn          # … and stop at Session 4's plan, its choice left to whoever runs it (the README's command; accepting needs no model)
uv run kako demo run --without-learning   # … the household as if dreaming had learned nothing (no habit; Session 4 from its recording made without it), on an empty database
uv run kako demo run --save-effect        # … and keep what Session 4 recommends in data/test-set/results/session-habit.json (this side; with --without-learning, the other)
KAKO_MODEL_MODE=record uv run kako demo record session-4   # record one scripted session (or `learning`, dreaming over Session 3) on the models, on an empty database (--without-learning: Session 4 on a household that learned nothing; spends; log a prediction in docs/tuning-log.md first)
uv run kako test-set                      # the agent test set's score, replayed from data/recorded/test-set-specialists.json (needs the household loaded through Dec 1)
uv run kako test-set --architecture single --only q01,q07   # the single-agent baseline, some questions (--household, --save: data/test-set/results/)
KAKO_MODEL_MODE=record uv run kako test-set   # the only way it calls the models: records a new run (spends; log a prediction in docs/tuning-log.md first)
uv run kako test-set --without-preference    # the habit's four questions on the household without it, from test-set-specialists-without-preference.json (--save: data/test-set/results/preference.json)
uv run kako conversations                 # the conversation test set: multi-turn sessions scored in code, replayed from data/recorded/conversations-<architecture>.json (--architecture, --only c01, --save; KAKO_MODEL_MODE=record spends)
uv run kako conversations --set open      # the open-question set (data/test-set/open-questions.toml): 30 everyday questions, each answer's kind, sources and labels scored in code, from data/recorded/open-questions-<architecture>.json
uv run kako lesson-test                   # the three-way test: 14 bills asked with no lesson, with the family's lessons found through Meko and with one pasted in, scored in code; replayed from data/recorded/lesson-test.json with no Meko, no model and no database (--only l1,t4, --max-usd, --save; KAKO_MODEL_MODE=record spends, and needs KAKO_MEKO_SHARED_DATAPACK_ID)
uv run kako break                         # try to break Kako: workers killed and cut off while they change one household, then every promise checked, in a database of its own that it drops; no model or Meko; exit 1 if a promise broke or had nothing to check (--seconds 30, --workers 6, --seed, --keep, --save: data/test-set/results/break.json)
uv run kako results                       # everything Kako measured in one table, misses included, from the saved results: no database, Meko or model; exit 1 when docs/results.md or the README's table says something else (--write: write both again)
uv run kako dream end <session>           # end a session (once) and queue its dreaming run (--at; the API: POST /api/v1/sessions/{id}/end)
uv run kako dream run                     # run the queued or failed dreaming runs: read the session, one extraction, checks in code, pending proposals (--session, --at)
uv run kako dream settle                  # carry out each memory Meko extracted from a dreamed session: linked to what a person approved, or deleted (--at)
uv run kako dream check                   # V-14 against Meko: each extracted memory linked, waiting on a pending proposal, or gone; exit 1 if not (--household)
uv run kako meko sync                     # Meko upkeep: a memory per fact, a replaced one rewritten in the past tense, a retracted one's deleted, what was approved for sharing promoted or uploaded, an ended session's recap added (--household, --at; also after each approval)
uv run kako meko check                    # V-13: every link to a memory, promoted memory or document points to one Meko holds, and no upkeep is owed; exit 1 if not (--household)
uv run kako gaps sync                     # Context Gaps: each new weak search in Meko's log as an open gap (Meko Cloud only; local Meko says it has no self-learning tools) (--household)
uv run kako gaps list                     # the gaps, their questions and outcomes (--status open|answered|verified|dismissed|all, --household)
uv run kako gaps answer <gap> <proposal>  # tie a gap to the proposal that answers it (one that writes a fact); `dismiss <gap> --by Jun` closes one
uv run kako gaps verify                   # replay each answered search once its answer is approved and in Meko (selflearning_verify; also after each approval's upkeep) (--gap)
uv run kako dream habits                  # the habit set: made-up households, half with a habit nobody labelled and half traps; the held-back half has the pass mark, replayed from data/recorded/habits.json (--split tune, --only, --runs, --save; KAKO_MODEL_MODE=record spends, with --max-usd when there is no database)
uv run kako dream changes                 # the trial of reading why a family changed a plan: twelve made-up changes, a rule from now on or only this time, replayed from data/recorded/changes.json (--only, --runs, --max-usd, --save; KAKO_MODEL_MODE=record spends)
uv run kako dream families                # the full test of learning from being corrected: twelve made-up families, four months each, advised knowing nothing, their changed plans as text, or their approved rules checked by code; the score is the plans they still correct, replayed from data/recorded/families.json (--set 2: the second test, twelve others advised from their words alone or from their words and their rules, from families-2.json; --only f01, --max-usd, --save; KAKO_MODEL_MODE=record spends)
uv run kako dream next                    # the next-choice test: two hidden later choices for each habit household, advised knowing nothing, its past choices, or only the habit found; replayed from data/recorded/next-choices.json (--only, --runs, --max-usd, --save)
uv run kako dream eval                    # dreaming's labelled set, replayed from data/recorded/dreaming.json; exit 1 under 90% found or on any unquoted number (--only, --household, --save)
```

The web app, from `web/` (Node.js 24, see `web/.nvmrc`; the backend must be running):

```
npm ci              # install exact versions from package-lock.json
npm run dev         # http://localhost:3000 (loopback only); /api/v1/* is passed to the backend (KAKO_API_URL, default http://127.0.0.1:8000)
npm run lint        # ESLint (Next.js rules)
npm run typecheck   # route types, then tsc (strict)
npm test            # node --test on src/**/*.test.ts (the pure lib modules; Node strips the types)
npm run build       # production build
npm run check       # lint, type check, tests and build, as CI runs them
```

In a cloud session, start the local services first: `meko start` and `service postgresql start`.

CI (`.github/workflows/ci.yml`) runs the same lint, type check and tests on every pull request,
against a Postgres service and local Meko installed from its GitHub release at the version pinned
there, or its newest when that one is gone. It sets `KAKO_REQUIRE_INTEGRATION=1`, so a
missing test variable fails instead of skipping. It never touches Meko Cloud and uses no secrets.
Its README job runs `.github/scripts/run_readme.py`: every `sh` block under the README's "Run it", as
written, then accepts an option through the web app. So a change to those blocks is tested; keep them
free of steps a clean machine can't do.

`.github/workflows/record.yml` (Record) is the one workflow that calls Claude: it runs `kako demo record`,
the next-choice test, the three-way test or a test set, for the names in `.github/record.txt` when that file changes on the development branch, with local Meko,
and keeps each recording as an artifact to read and commit (docs/claude-setup.md, "The key"). It spends.

## Code layout

- `backend/`: the FastAPI backend (uv project `kako`, Python 3.12). `src/kako/settings.py` holds every
  setting (`KAKO_*`, plus `MEKO_MCP_URL` and `MEKO_API_KEY`; `KAKO_MEKO_OFF=true` runs the API with no
  Meko, as on a Windows laptop: docs/architecture.md, "Meko off"); `cli.py` is the `kako` command;
  `health.py` the health report and `safe_error` (no secret reaches a response or a log);
  `api/app.py` the app and `/api/v1/health` (it answers only to a loopback Host); `api/sessions.py` the session API (the sessions list, start a session, a
  turn in it, one at a time, its kept turns with their steps and the running turn's steps so far, and its trace);
  `api/household.py` the household and its people (adults first); `api/proposals.py` the approvals API (list, approve,
  reject; JSON only; `describe` writes a proposal in plain words); `db/` the engine, the declarative base, the table
  models (`db/models/`, one module per layer of `docs/data-model.md`), every enumerated column's
  values (`db/enums.py`, held as check constraints) and Alembic (`db/migrations/`, append-only once
  merged; `0002_tables.py` creates every table, `0003_fact_guard.py` the trigger that allows only
  the fact status transitions, a non-seed fact only with its approved proposal, and refuses deletes;
  `0004_recommendation_option.py` each recommendation's option and a plan's recommended one;
  `0005_approval_guard.py` the triggers that keep a decided proposal from changing, refuse a decision
  or life event without its approved proposal, and keep decisions, options and assumptions as recorded;
  `0010_no_overlap_and_attempts.py` the constraint that refuses two values at once, V-02, and a dreaming
  run's attempts; `0011_path_flags.py` the two flags of a goal that waits; `0013_lessons.py` the lessons, append-only, with the triggers that
  keep a lesson's events in its own household; `0014_turn_run.py` a turn while Kako works on it and its journal; `0015_changed_options.py` the option a household changed, and why a proposal was turned down); `db/hold.py` one worker at a time on a named piece of work, on a Postgres lock that
  goes when the worker dies (`hold`, `held`);
  `db/proposal_store.py` proposals and approvals: `propose` (pending, with evidence, V-09, once per
  idempotency key), `approve` (one or several in one transaction, each exactly its payload, once; again
  changes nothing), `reject`, `expire` (code closes one that no longer holds) and `list_proposals`;
  `db/lesson_store.py` lessons and what happened to each: learn or keep one as a proposal, try it on a bill, mark it used, record
  a result, withdraw it with the plans that used it named, offer it to be shared;
  `db/fact_store.py` records, replaces and retracts facts and reads snapshots, one transaction per
  write, each exactly what its proposal's payload names (only the seed loader calls
  `record_seed_fact`); `facts/` the pure fact rules (`attributes.py` the attribute catalog, `values.py`
  a value against its attribute, `proposals.py` proposal payloads of every kind, their
  idempotency keys and the check that a write is the one approved, `evidence.py` V-09 (every number a
  proposal writes is in its quotes), `reading.py` numbers read out of text, shared with the number check
  and the test set's scoring, `snapshot.py` snapshots `on` a date and `known_at` a time, `rules.py` V-01 to V-08,
  V-16, V-18 and V-19); `engine/` the deterministic engine, pure like `facts/` (`engine.py` `compute`: a snapshot,
  the entities and a what-if's overrides in, every figure of docs/data-model.md "Calculations" out,
  each citing what it read; `debts.py` the payoff with the rollover; `arith.py` centavos, half-up
  rounding and ratios; `dates.py` calendar months and the 100-year horizon; `inputs.py` what it
  reads; `trace.py` the facts and figures a figure read; `path.py` `walk`: the household month by month
  (docs/data-model.md, "The path"), to the month a goal that waits is reached, each month with the
  facts it read; `looks.py` that date on every day the household told Kako something, what moved it, each
  thing tried on its own, and what more a month it would take, D-1 to D-5 (docs/data-model.md, "What
  moved the date"); `ways.py` one bill paid in different ways, what each costs and the path with it, W-1 to
  W-3; `house_rules.py` the limits a household puts on every plan, kept or broken, held to, and the ones a
  change could stand for, H-1 to H-3, which `path.py` keeps every month (docs/data-model.md, "House rules");
  `tried.py` what keeping one costs (H-5), and every plan that fits in a sentence, walked as things stand and through every bad month
  tried, beside today's, T-1 to T-5, and an option Kako proposed beside them (`try_options`, T-6; docs/data-model.md, "Every plan tried"); `months.py` a spend's or a pay's real months beside what the household told Kako, tested
  month by month on what it knew then, R-1 to R-5 (docs/data-model.md, "Real months against the plan");
  `figures.py` the figure and the run; `diff.py` F-DIFF-1, what changed between two runs and
  why, and the decisions to revisit; `money.py` the money screen's M-1 to M-7 from a snapshot and
  its run: the plan line by line, the split, each debt's schedule, owns and owes, the milestones, the
  plan before its last change, the day all of it is done; `compare.py` before and after an option, C-1 to C-3: what each run
  reaches, what the option changes and whether that is better, and each debt and the emergency fund
  month by month beside today's plan); `decisions/`, pure too (`tags.py` the fixed option tags, V-15;
  `assumptions.py` the facts a decision rests on: not balances, savings or allocations; `revisit.py`
  what has moved under a decision since, by everything Kako knows now; `sides.py` each option's tags, from
  what it puts on debts and keeps each month). `db/moment.py` when Kako knew something, by one clock: `read_moment`
  (read a household at it, as `known_at`) and `write_moment` (date a write with it), both under the household's
  lock. `db/calc_store.py` stores a run with the facts it read and its
  figures, and reads it back; `db/accept_store.py` accepts one option of a plan (`accept_option`: its `plan.allocation` facts and the
  decision in the household's words, one transaction, refused once the facts have changed; `own_version`: the option
  with their own amounts, both kept);
  `db/plan_store.py` keeps a turn's what-ifs (a scenario, its overrides,
  its run, and the `agent_step` rows that ran it then name it; the tools write nothing) and the plan
  it proposes (recommendations per option with their sources, reconciliation), in one transaction; `demo/` the demo household (`files.py` reads and checks
  `data/demo-household/` and the second family's `data/homecoming/family/`, its months added up from their rows, `load.py` loads it through the fact store, each change as an approved
  proposal and then its write; `memory.py` the same rows in memory, for work that needs no database). `planning/reconcile.py` holds the reconciliation rules: the
  specialists' asks together through the engine, over-allocation, opposite moves and missed goal
  dates, and the same rules on one split; `planning/why.py` how the plan screen explains a plan in
  words: each formula of docs/data-model.md "Calculations" in plain words (held to the doc by
  `tests/test_plan_why.py`), figure and fact names, what the number check's match strings matched,
  and what changed (F-DIFF-1 as rows, the headline figures first); `planning/timeline.py` the
  timeline in words: what happened (life events with their facts, batches of new or replaced facts,
  corrections, decisions, plans, sessions, those after the household's date ahead) and each thing's
  values over time with their state (current, coming, past, corrected); `planning/money.py` the money
  screen in words (the tiles, the split's shares, each version of the plan with what changed, each
  debt's facts and schedule rows with the rollover's source, the moments ahead); `planning/path.py` the path
  in words (`kako path`); `planning/goal_date.py` the date screen in words (the two dates, what it waits for,
  each time it moved and why, the road there); `planning/months.py` the real months in words (`kako months`); `planning/tried.py`
  every plan tried in words (`kako every-plan`), and a plan's options beside them (`offers`); `planning/ways.py` the ways to pay a bill in words, and terms read as typed (`kako bill`); `planning/bill.py` the bill screen (each
  way beside the others, what the engine says against one not chosen); `planning/lessons.py` lessons in
  words (`kako lessons`); `planning/changed.py` an option the household changed (what it can put money into, amounts as typed,
  what is refused, what their version is called; docs/data-model.md, "Changing an option"); `planning/compare.py`
  a plan's options beside today's plan in words (`comparison`: the rows with each change, what each
  option puts in each month, the closings of each debt's months and the fund's climb). `metrics/turns.py` works out each turn's figures (model time as the turn ran it, average and
  worst case) and how they are written. `facts/`, `engine/`, `planning/` and `metrics/` use no database,
  clock or randomness, which `tests/test_purity.py` checks; `meko/` the only package that talks to Meko
  (`client.py`, a small MCP client over Streamable HTTP whose sessions count tool calls and refuse
  any past their `max_tool_calls` ceiling, 0 by default; `adapter.py`, the one interface for every
  Meko call Kako makes; `mcp.py`, that interface over MCP (`open_meko`); `fake.py`, the same in memory
  for unit tests; `quota.py`, the call counter and quota guard every call goes through;
  `health.py`, the handshake probe; `trace.py`, a session's spans from local Meko's call log).
  `db/meko_log.py` counts the calls in `meko_call` (bound to the session once it exists), and
  `demo/kb.py` uploads the demo's documents to the knowledge base. `agents/` the agents' plumbing:
  `chat.py` (a model call's request and reply as plain values, the request digest, the token
  estimate), `model_manager.py` (the only module that imports a model SDK: `check_models`, the
  live backends, `ClaudeChat` (the default, `KAKO_MODEL_PROVIDER=anthropic`: Claude with Kako's own
  key, the system prompt cached, thinking blocks carried back unchanged) and `FoundryChat`, the Claude
  check-models backend `ClaudeBackend`, and `ModelManager.chat`, which picks the tier's model,
  refuses a call past the turn's token budget or the daily spend cap, retries at most
  `KAKO_MODEL_MAX_RETRIES` times and logs every attempt with its cost), `recorded.py` (recorded
  responses: `RecordingBackend` saves replies by call key, `ReplayBackend` answers from the file
  with no network; `KAKO_MODEL_MODE`), `spend.py` (cost from the per-token prices, the `llm_call`
  log protocol), `turn.py` (a turn's token budget and step numbers, the `agent_step` log protocol)
  and `tool_loop.py` (`run_agent`: one agent's bounded loop, at most 4 counted tool calls and
  then only its final tool, an empty reply sent back once for it, every tool call an `agent_step`,
  and a note from code between rounds),
  `present.py` (what agents see: stable
  refs such as `debt:credit-card`, figures and facts written out as ₱9,050.00, 12 months, Feb 15,
  2028), `quoting.py` (people's and Meko's words wrapped as `<data>`, escaped; `for_people` takes the wrapping off for the screen), `kept.py` (a
  session's turns as kept, the types only), `conversation.py` (pure: the session's earlier turns as
  chat messages within `KAKO_HISTORY_TOKEN_BUDGET`, compacted by code beyond it, the turn's new
  message, the search query, and an earlier session's recap; docs/architecture.md, "The
  conversation"), `brief.py` (`render_brief`, pure: the brief within `KAKO_BRIEF_TOKEN_BUDGET`,
  people's and Meko's words wrapped in `<data>` blocks, this session's state (writer, topic, last
  question, options with their moves, changes filed) and the earlier sessions' recaps, and what it
  drops first when over budget) and `brief_store.py` (`gather_brief`: Postgres, the session's
  earlier turns from `session_turn` and `turn_context`, the household's earlier sessions, then one
  `context_search`); `answers.py` (what agents
  hand back: allocations with their amount specs, citations, proposals, options, an answer's kind
  and sources), `tools.py`
  (`TurnState` and the agents' tools: `get_figures`, `get_facts`, `get_decisions`, one extra
  `search_memory`, `run_what_if`, the orchestrator's `read_turns`; amount specs and citations
  resolved and checked in code), `scenarios.py` (pure: what the orchestrator's `run_what_if` may
  change besides allocations, a fact for the run or a new item, each value a spec resolved in code:
  `said:`, `assume:`, `+`/`-`; docs/architecture.md, "Answering any question"), `calculator.py`
  (`calculate`: a formula over named inputs, parsed against a whitelist with `ast`, worked out in
  exact decimals, never `eval`'d), `bills.py` (`compare_ways_to_pay`: a bill in the household's words, every way
  through `planning/bill.py`, a shared lesson held for a yes; docs/architecture.md, "A bill in a session"; offered,
  with `prompts/bills.md`, only where `bills_apply`), `every_plan.py` (`try_every_plan`: every plan tried,
  what the agent may cite of it, its own splits beside them; docs/architecture.md, "Every plan in a session";
  offered, with `prompts/every_plan.md`, only where `plans_apply`), `house_rules.py` (every split and option held to the household's house rules, the
  nearest split that keeps them, and the words that set one aside; docs/architecture.md, "House rules in a session";
  its prompt only where `rules_apply`) and `lookups.py` (`get_history`, `get_figures_on` and
  `read_document`, read-only, from what Kako knew at the turn; documents from `KAKO_DOCUMENTS_DIR` or
  the demo household's files),
  `specialists.py` (the four specialists and `submit_proposal`), `orchestrator.py` (`answer_turn`:
  the `ask_*` tools, at most 4 a turn, and `submit_answer`), `reconciling.py` (the orchestrator's
  side of reconciliation: the rules' note on the proposals together, at most 3 splits each checked
  by the rules, and the resolution with the option rejected), `numbers.py` (the number check, V-10:
  every number in a text read out and matched to a figure, fact, what-if allocation or the
  household's words; used by `submit_answer` and `submit_proposal`, one regeneration, then
  flagged) with `checks.py` (what it finds and logs), `ask.py` (a session and its turns, for `kako ask`
  and the API, in steps a crash can't undo (docs/architecture.md, "Turns that survive a crash"): the
  turn written down, the session's conversation, the brief and the answer, then in one transaction its
  run, plan, checks and the changes the household stated as pending proposals, then the turn told to
  Meko with its steps, reasons and ids, and what it cost, then kept as shown in `session_turn`),
  `journal.py` (what an unfinished turn has been told, each reply found by its call key and its
  request's SHA-256, and `MemoryJournal` for tests) and `remembered.py` (the turn's Meko searches and
  the family's lessons through it), `pick_up.py` (`pick_up_turn`, the next attempt at a turn, and
  `after_a_crash`, the ones Kako finishes when it starts) and `turn_commands.py` (`kako turns`),
  `shown.py` (the answer as the household sees it, `TurnOut`, with each allocation's name), `proposing.py` (`propose_change`: a life
  event and the facts it changes, from the household's words, checked in code and held for a yes),
  `replan.py` (pure: a replan's figures before and now, the facts behind them and the decisions to
  revisit, as the agents and the household read them) with `replan_store.py` (the changes a person
  approved from this session's turns, and the run the household last decided on) and
  `prompts/` (the shared rules, then one file per role; every system prompt is the shared rules,
  the brief, then the role) with `prompt_registry.py` (the only loader of `prompts/`: each prompt with
  its version, source and SHA-256, logged on `llm_call.prompts` and named in the Meko turn's
  `kako_prompts`), and `single.py` (`answer_alone`, the single-agent baseline: one agent on
  the strong deployment with every read tool, its own what-ifs and search, and the same
  `submit_answer`, prompt `prompts/single.md`). Tool output lists figures in the engine's key order,
  then the debts' payoff order, never by database id (`in_order`), so a recording replays on any
  database. Recorded real runs live in `data/recorded/`, and each is logged in `docs/tuning-log.md`.
  `evals/` the agent test set: `questions.py` reads and checks `data/test-set/questions.toml`,
  `scoring.py` scores one answer against what its question expects (each check named, a failed turn
  0), and `runner.py` runs the set through `ask` for either architecture and reports the score, model
  calls, tokens, cost and Meko calls; `evals/conversations.py` the conversation test set
  (`data/test-set/conversations.toml`): multi-turn sessions played through `run_turn`, each turn
  scored in code on what the orchestrator was sent and on the answer, and the open-question set
  (`data/test-set/open-questions.toml`) the same way, with each answer's kind, sources and labels; `evals/dreaming.py` dreaming's labelled set
  (`data/dreaming/labelled.toml`): each case's expected, maybe and forbidden proposals, the score
  and the cases run through extraction and classification; `evals/next_choices.py` the next-choice test
  (`data/dreaming/next-choices.toml`), `evals/session_habit.py` what Session 4 recommends with the habit
  and without it, `evals/habits.py` the habit set
  (`data/dreaming/habits.toml`), each accepted habit scored by the choices marked for it; `evals/months.py`
  the real months' rule on 600 made-up families whose spends are known; `evals/table.py` the one table of
  results (`kako results`: docs/results.md and the README's table, each note tied to the result it was written
  about); `evals/lesson_test.py` the three-way
  test (`data/test-set/lessons.toml`): what the engine finds best among the ways really open, each answer read by
  the way it cites first, and what Meko answered kept for the replay (`KeptFinds`), with its command in
  `evals/commands.py`; `evals/results.py` reads the saved
  test-set and dreaming results for the metrics page, and `evals/preference.py` the learned
  habit's effect (the questions that should cite it, each side scored with every check and
  without the one that names it). `db/metrics_read.py` reads the metrics page's rows (each turn's
  calls by group, the last number check of each text, dreaming runs, gaps, the call counter), only
  the household's; `api/metrics.py` is `/api/v1/metrics` and `/api/v1/metrics/meko` (Meko's
  `datapack_metrics`, in a conversation made once per process). `db/money_read.py` reads the money
  screen (the household's facts and entities on its date, then the decisions in force), only the
  household's; `api/money.py` is `/api/v1/money`. `db/goal_date_read.py` reads the date screen (every
  fact, then whether the household was asked about its real months, `db/months_asked.py`), only the household's;
  `api/goal_date.py` is `/api/v1/date`. `db/tried_read.py` tries every plan on the household's date, on a thread
  of its own, and a plan's options beside them (`read_options_tried`); `api/tried.py` is `/api/v1/every-plan`. `db/bill_store.py` compares the ways to pay one bill and keeps the one an
  adult chose as a decision (in a `session` row no list shows, `BILL_SESSION`); `api/bill.py` is `/api/v1/bill`
  and `api/lessons.py` `/api/v1/lessons` (learn, try, find, keep, how it went, take back). `dreaming/` the background job after a
  session: `claims.py` (pure: the claims `submit_claims` hands in, checked for shape), `classify.py`
  (pure: each claim against what Kako holds, the quote in its turn, V-09, new, replace, retract,
  correction, same, conflict, refused or deferred, and the proposals it makes), `candidates.py`
  (pure: which memories Meko extracted are candidates, and each one's fate: waiting or
  delete), `extract.py` (the brief and the one structured model call, prompt `prompts/dreaming.md`),
  `habits.py` (pure: habits nobody labelled, what the finder and the checker hand in, the finder's
  evidence checked and the checker's readings counted) and `seek.py` (those two model steps, prompts
  `prompts/habit_finder.md` and `prompts/habit_checker.md`),
  `corrections.py` (pure: a plan the household changed, the rules it could stand for, the model's answer
  checked) and `read_change.py` (that one model step, prompt `prompts/change_reader.md`; its trial is
  `evals/changes.py` on `data/dreaming/changes.toml`, and the full test of what a rule is worth `evals/families.py` on `data/dreaming/families.toml`, and the second, their rules and their words together, on `families-2.toml`),
  `job.py` (`end_session` queues a `dream_run`; `run_dream` reads the session's turns from its Meko
  conversation as the agent that wrote them and its extracted memories (`search_memories`),
  extracts, classifies and proposes in one transaction, and marks the run done or failed with why;
  one worker holds a run at a time, and one whose worker died is started again, its `attempt` raised)
  and `memories.py` (`settle_memories` links or deletes each candidate, `check_extracted` is V-14,
  `forgotten` marks one upkeep deleted); `habit_store.py` (habits against Postgres: the choices to read, only when
  one is new, each habit that held as a proposal, once, and an approved habit the later choices went against as a retraction, asked once); `rule_store.py` (each plan the household changed, read once for the
  house rule it asks for: the proposal with its price, H-6, and a rule they then broke asked about once, H-8); `months.py` (at the end of each run, a proposal
  to use the average of the real months where it would have missed by less, worked out in code with no
  model, each month its evidence; the approval works it out again; a question the months no longer ask
  expires, `db/months_asked.py` reads them all); and `promotion.py` (step 5 at the end of
  each run and after each approval: `promote` proposals for an approved habit or a decision two
  sessions have held, once ever). `upkeep/` is Meko upkeep: `sentences.py` (a fact as one
  sentence, the past tense once replaced) and `plan.py` (the steps owed: add, rewrite, delete), both
  pure; `sync.py` (`keep_up`: the steps as `kako:upkeep`, each memory changed as the agent that wrote
  it, links in `meko_link` with the text written, at most 60 steps a run, one run per household at a
  time; after each approval, at the end of `kako demo run`, `kako meko sync`), `promote.py` (what was
  approved for sharing: a preference's sentence added and promoted, never twice, or a decision
  record uploaded, each linked), `records.py` (pure: the decision record's Markdown), `recaps.py`
  (an ended session's recap, written by code, owed once as one of Kako's own memories, linked to the
  session) and `check.py` (V-13, promoted memories, documents and recaps included). `lessons/` is what two
  people's Kakos share (docs/architecture.md, "A lesson that crosses"): `model.py` (a lesson, V-21, and L-2, how it did beside the way
  a bill was paid), `document.py` (the three documents that cross, written by code, and the strict reader: anything Kako
  wouldn't write word for word is refused; under one Meko piece, `ONE_PIECE`) and `kept.py` (what happened to a lesson since), all pure;
  `share.py` (the shared datapack as `kako:lessons`: `find_lessons`, and `sync_lessons`, which uploads what was approved for sharing,
  tells agreed results, takes a withdrawn lesson back, note first, and notices others' withdrawals) and
  `commands.py` (`kako lessons`, and the sync after an approval). `gaps/` is Context Gaps: `questions.py` (pure:
  which weak searches are a shortfall of coverage, and the question, written by code) and `store.py`
  (`collect_gaps` from Meko's search log, `answer_gap`, `dismiss_gap`, and `verify_gaps`, which
  replays an answered search once its proposal is approved and upkeep has written its facts'
  memories, at most 5 a run, after each approval's upkeep too); the adapter's `logged_searches` and
  `replay_search` raise `SelfLearningUnavailable` on a Meko without the tools (local Meko);
  `api/gaps.py` is `/api/v1/gaps`. `demo/sessions.py` reads the scripted sessions
  (`data/demo-household/sessions/`) and `demo/mode.py` is `kako demo run`: local Meko only, the
  documents uploaded once, the story told in time order (`Story`: what happened up to each session is
  loaded before it), each session replayed by call key
  (a request that differs from its recording, as when another machine's Meko ranks the brief's
  search results differently, is replayed and reported; `--strict` refuses it), a turn's `approve`
  step approved at its time in the story, its `accept` step's option (found by its amounts) accepted in
  the household's words, a session that `ends` dreamed over, the `changes.csv` rows a session `writes` left out of
  the load and checked after it, and `learn`, what dreaming learns in the story between sessions
  (`data/demo-household/learning.toml`, read by `read_learning` in `demo/sessions.py`): before
  session 4, Session 3 dreamed over (`learning.json`; the finder and the checker, then a count in code), the habit
  (changes.csv row 6, left out of the load) approved, its sharing confirmed and shared in Meko, once
  (`kako demo record` records a session the same way, after replaying the sessions before it).
  `db/llm_log.py` and `db/agent_steps.py` write those tables, each row committed on its own (a turn's
  model calls through its journal), and `db/number_checks.py` a turn's checks with its answer.
  `db/turn_journal.py` is a turn while Kako works on it: `begin`, `claim` (the next attempt, its lost
  calls charged at the most they could cost), `seal`, `close` and `stop`, each refused to a worker whose
  attempt isn't the latest, `take_stock` (the turns whose process died) and `DbTurnJournal`.
  `db/turn_store.py` keeps each turn as shown (`session_turn`, once per seed, its
  writer joined to the session, and in the same transaction its `turn_context`: the brief as sent,
  which earlier turns went where, the search, the orchestrator's topic and question) and reads the
  sessions list and a session's turns with their steps.
  `db/plan_read.py` reads a plan for the plan screen (`list_plans`, `read_plan`), only the household's:
  its options and allocations, each option's why (the cited figures and every figure and fact they
  were built from, each fact's source in words, the decisions with their rejected options, Meko's
  memories and the fact each is kept for, the household's words), the final number checks, the
  reconciliations, the turn that proposed it with its Meko calls, and what changed against the
  previous version or, for a first plan, the household's last decision as known then (its run
  recomputed), with the decisions to revisit; `db/changes_read.py` reads a plan the household changed, Kako's split and theirs
  worked out again, and says why a house rule may not be written (`rule_refused`, H-7); `db/compare_read.py` reads a plan's options beside
  today's plan (the turn's snapshot taken again, its hash checked, each option's allocations as
  overrides: `read_options`, which `tried_read.py` uses too, and `read_changed`, an option beside their version; `NotComparable` when the snapshot differs);
  `api/plans.py` is `/api/v1/plans`, `/api/v1/plans/{id}/compare` and `/api/v1/plans/{id}/tried`, and
  `POST /api/v1/plans/{id}/change` and `/accept`. `db/provenance.py`
  says where each fact came from and who approved it, for both screens. `db/history_read.py` reads
  the timeline (`read_timeline`: every fact in every status, life events, decisions, plans, sessions)
  and the decisions (`read_decisions`: every option, the household's words, the facts each rests
  on, what to revisit), only the household's; `api/history.py` is `/api/v1/timeline` and
  `/api/v1/decisions`.
  `breaking/` is `kako break` (docs/architecture.md, "Trying to break it"): `work.py` one worker (what it
  tries, the SQL forgeries, and what it was told, a line at a time), `run.py` the kills, the cut
  connections and the database of its own, `audit.py` the promises checked, `commands.py` the command.
- `backend/tests/`: unit tests need nothing running; `tests/integration/` runs only when
  `KAKO_TEST_DATABASE_URL` or `KAKO_TEST_MEKO_URL` is set, and refuses a Meko URL that isn't local.
  `tests/support/data_model.py` reads the tables out of `docs/data-model.md`: `test_schema_doc.py`
  holds the models to it and `tests/integration/test_schema.py` the migrated database (a fresh
  database per test, migrated twice), with the checks the database must refuse.
  `test_reconcile.py` tests the reconciliation rules on the worked example (the asks together,
  over-allocation, opposite moves, missed goal dates, one split), and `test_agents_reconcile.py`
  the what-if loop with a scripted model: session 2's over-allocation caught, splits tried and
  logged, the resolution checked in code and shown with the rejected option. `test_numbers.py`
  tests the number check on session 2's figures (what matches, what fails, rounding,
  multipliers, dates in any common form, spelled-out numbers with a unit, refs, names),
  and `test_agents_numbers.py` in a scripted turn (sent back once, then flagged; every text; the
  specialists'; an answer kept when the model stops). `test_agents_session.py` checks the turn Meko
  keeps (steps, reasons, ids) and which row each final check names; `test_meko_trace.py` reads a
  mocked call log; `test_api_sessions.py` the routes' refusals with no database;
  `tests/integration/test_session_screen.py` the session screen's reads (the household, the sessions,
  a turn kept and read back as the API answered it, its steps, the running turn, 404s); and
  `tests/integration/test_session_api.py` is task 6's done-when: a turn through the API on Postgres
  and local Meko leaves the conversation's turn, a plan, recommendations with sources and the
  session's Meko calls as spans. `test_plan_why.py` holds the formula words to the doc and the
  engine, the names, the number check's matches in words and what changed on the worked example;
  `tests/integration/test_plans_api.py` reads session 4's plan through the API (every cited figure,
  input and fact present, each figure's formula as stored, the facts' sources, the checks, the
  turn, what changed since the Oct 18 decision with three to revisit, a later version compared
  with it, and the 404s). `test_timeline.py` tests the timeline's words and what to revisit on the
  worked example (each value's state, each thing over time, the events newest first with the life
  event and its facts, what is ahead, a correction), and `tests/integration/test_history_api.py`
  reads both screens through the API on the demo household loaded through Nov 20 (the new job
  ahead, her salary current and coming, the three decisions to revisit) and through Oct 20
  (nothing to revisit).
  `test_facts_*.py` test the fact rules on rows in memory (`tests/support/facts.py` builds them);
  `test_engine_worked_example.py` checks every worked-example figure to the centavo
  (`tests/support/villanueva.py` builds that household's history in memory with `demo/memory.py`), `test_engine_rules.py` the flags,
  rollover, goals, what-ifs and what each figure cites, and `test_engine_properties.py` seeded
  property tests (payments equal balance plus interest, order independence, identities), and
  `test_engine_diff.py` the worked example's diff from plan v2 to v3 and each label;
  `test_engine_path.py` the path worked by hand (what moves on, a pay already agreed, a bill, a loan that
  starts later, each reason a goal never comes, its figures, the diff with a change ahead),
  `test_engine_path_properties.py` the same on seeded households (each month adds up, reads only what is
  true then, and meets F-DEBT-2 and F-GOAL-1) and `tests/integration/test_path.py` `kako path`, V-18 and
  a stored run;
  `test_lessons.py` the lesson rules and documents (each field a reader refuses, the longest one in one piece, forged ones), and
  `tests/integration/test_lessons.py` the story between two databases, Jun's and Carlo's, on the fake and on
  local Meko: learned, tried, shared on a second yes, found, kept, held, withdrawn, with a stopped run at each step;
  `test_engine_ways.py` a bill's terms, each way's path worked by hand, the family's hospital bill, and seeded
  households where every payment is made;
  `test_engine_months.py` the real months worked by hand (what was told by each month's first day, a number
  tried only on months after it, a change already agreed, the dates each way), `test_evals_months.py` the saved result is what the rule
  gives, and `tests/integration/test_months.py` a run proposing the average, its approval, a refusal kept, a
  question that keeps up with its months, a forged average refused and `kako months`;
  `test_money.py` the money screen on the demo household (the plan's lines on Dec 1, the split, each
  debt's schedule to the centavo with the rollover, standing, milestones, the plan before Dec 1,
  missing facts, a debt that never pays off, another household's facts never read, and seeded
  properties: each schedule adds up to F-DEBT-2) and `tests/integration/test_money_api.py` reads it
  through the API on the demo household loaded through Dec 1;
  `test_tried.py` every plan tried: a plain plan and a bad month worked by hand, the search held to each plan
  walked alone, the picks, and what the docs say of the two households; `test_tried_options.py` the options beside
  them, as said and with one sentence added, by hand, on made-up households and on the demo's, and M-7;
  `test_changed.py` an option the household changed (what it can put money into, amounts as typed, each refusal, its name);
  `test_house_rules.py` the house rules by hand, on splits drawn at random, on made-up households' paths and
  what one costs the family abroad, and `tests/integration/test_rule_dreaming.py` a changed plan becoming a rule through both yeses, forged rules refused
  and a rule they broke asked about, and `test_changes.py` reading why a plan was changed (what the model sees,
  its answer checked, the trial's set and scoring);
  `test_agents_house_rules.py` the rules in a turn (the brief, a split that breaks one, an answer sent back once,
  set aside only by words of the message, nothing new without a rule) and `tests/integration/test_rules_in_session.py`
  the same through the API, on the answer, the plan screen and an option being changed;
  `test_looks.py` what moved the date, worked by hand (a look for each day told, a balance beside the plan's,
  each change left out on its own, a mistake taken back, what more a month it would take), `test_family.py`
  the same on the family abroad, and `tests/integration/test_goal_date_api.py` the date screen through the
  API before a yes, after a no and after a yes, and every plan tried;
  `test_agents_every_plan.py` every plan tried in a session (what the agent is told, each refusal, every number
  known to the check, its splits, nothing new where no goal waits) and
  `tests/integration/test_every_plan_chat.py` the same through the API, with the date screen's own figures;
  `test_bill.py` the bill screen on the family abroad (each way, the marks, what is said against a way, what can't
  be compared), `test_agents_bills.py` a bill asked about in a session (each value the household's, each refusal,
  the ways cited, nothing new for a household it doesn't apply to), `tests/integration/test_bill_chat.py` the same
  through the API between two databases (Jun's lesson kept, refused, withdrawn), and
  `tests/integration/test_bill_api.py` the bill and lessons APIs between two databases and one
  family datapack: a way chosen twice kept once, Jun's lesson deciding Carlo's bill, withdrawn, and every refusal;
  `test_compare.py` before and after an option on the worked example (session 2's options A and B
  beside the minimums only, to the centavo: each change and direction, the cards' rows, the months
  with the rollover, the emergency fund's climb; a worse option and an unchanged one against plan
  v2; each kind of change; a goal no run can tell off the cards) and
  `tests/integration/test_compare_api.py` reads it through the API for session 4's plan (the
  options in order, each month in words, read twice the same, 404s, and 409 once the stored run's
  snapshot hash no longer matches), and the same options beside every plan tried;
  `tests/integration/test_meko_off.py` runs session 4 through the API with `KAKO_MEKO_OFF` (a session
  kept in Kako only, the turn, the approval with no upkeep, the comparison, Meko's screens' 503s, a
  session kept in Meko refused, and no `meko_call` row); `test_api_health.py` the probe saying off;
  `test_sides.py` which options are tagged, `test_accept.py` the question a message asks,
  `tests/integration/test_story.py` Sessions 1 to 3 and the learning step with a scripted model (three
  choices accepted, all in force, the habit found; a choice no option offers refused), and
  `tests/integration/test_accept_option.py` an option
  accepted through the API (the facts, the decision, the plan before it replaced, twice the same), with the box
  for what a month leaves over ticked (`plan.leftover`), changed first (both versions kept), and every refusal;
  `test_demo_files.py` the demo files and each mistake they can hold (the three decisions of
  Sessions 1 to 3 among them); `test_family.py` the family with a mother abroad (`data/homecoming/family/`): its
  months added up, its books balanced to the centavo, each mistake in a month's file, and the three dates its
  numbers give, and `tests/integration/test_family.py` the same in Postgres, once its months are approved;
  `tests/integration/test_demo_load.py` the demo loaded into Postgres: every rule passes, its figures
  there are the worked example's (also as known at an earlier time), a run's round trip and the commands;
  `tests/integration/test_fact_store.py` each status transition, the rules on each write and the
  database guard behind them.
  `test_facts_evidence.py` V-09 on the household's many ways of writing a number, and
  `test_decisions.py` what plan v2 rests on; `tests/integration/test_proposal_store.py` is Phase 4
  task 1's done-when (approving twice changes nothing), with the refusals, a life event and its fact
  approved together, a batch undone by one refused write, decisions that revise and accept plans, and
  migration 0005's guard; `tests/integration/test_proposals_api.py` the API and `kako proposals`.
  `tests/integration/test_meko_smoke.py` creates a conversation, adds a memory, finds it and
  cleans up (at most 6 tool calls).
  `test_model_calls.py` (budgets, the cap, retries, cost and the log), `test_tool_loop.py` (the
  loop's bounds and steps), `test_recorded.py` (a two-agent turn recorded, then replayed with every
  socket refused) and `test_model_sdk_imports.py` (Ruff refuses a model SDK anywhere but the model
  manager) use the scripted model in `tests/support/models.py`, never a real model;
  `test_claude_chat.py` runs Claude's backend against a fake API (the request: cached system prompt,
  strict tools only where structured, tool choice auto, thinking blocks sent back, tool results in one user turn, Kako's own
  key and URL whatever the environment says; the reply; which errors may pass; cache writes priced;
  check-models on Claude);
  `tests/integration/test_agent_logs.py` writes and reads `llm_call` and `agent_step`.
  `test_agent_tools.py` tests the tools on the worked example (amount specs, the rest, refusals,
  citations, one search, proposals), `test_agents_answering.py` the tools for any question (value
  specs, changes and new items with every refusal, the calculator's whitelist and rounding, history
  as known then, figures on another date, documents issued by the turn, the number check on what the
  turn worked out, an answer's kind, sources and labels), and `test_agents_turn.py` runs session 2 with a scripted model:
  options A and B with the worked example's figures, cited, what each agent was sent, and the
  parallel turn recorded and replayed strictly; `tests/integration/test_agents_turn.py` runs the same
  turn on the demo household in Postgres and local Meko (the brief's search and a specialist's), and
  `test_breaking.py` breaks each promise on purpose in memory and sees `kako break`'s check find it, and
  `tests/integration/test_breaking.py` does it in Postgres behind the guards, tries every forgery and runs
  the command for a few seconds; `tests/integration/test_moment.py` a change approved while Kako thinks (its
  plan is refused as out of date) and readers and writers waiting for each other;
  `test_journal.py` tests the journal in memory (the same request answered from it, a changed one asked,
  what a lost call costs, the turn's token budget across attempts), and `tests/integration/test_crash.py`
  a turn killed at each commit it makes and picked up, a worker process killed with SIGKILL and its turn
  finished when Kako starts, a worker that wakes up after losing its turn, what may be finished and by
  whom, and `kako turns` (`tests/support/crash.py` refuses the nth commit, `turn_worker.py` is the
  worker). `tests/integration/test_ask.py` records a turn through `ask` and replays it with `kako ask`, with
  every text's `number_check` row against the stored run, and a planted wrong number regenerated and
  logged.
  `test_evals.py` holds every expected number in the test set to the engine and scores session 2's
  scripted turn and the single agent's; `test_dreaming_classify.py` tests the classification on the
  worked example (each outcome, V-09, corrections, repeats within a session) and
  `test_evals_dreaming.py` the labelled set: a careful extraction (`tests/support/dreaming.py`) finds
  every case exactly, the scoring, broken files, the brief, and the one structured call with a wrong
  shape sent back once; `tests/integration/test_dreaming.py` ends a session and dreams over it on
  Postgres and local Meko (proposed once with its quote and speaker, approved with source `dreaming`,
  what the session proposed already reported, a failed run run again, the labelled set, the CLI from
  a recording, the API); `test_dreaming_candidates.py` which memories are candidates and each
  fate, and `tests/integration/test_dreaming_memories.py` the candidates on local Meko: shown to
  extraction, one linked after approval, one deleted after rejection, the rest deleted, Kako's own
  untouched, Meko's words never a quote for V-09, and `kako dream settle` and `check`;
  `test_upkeep.py` the sentences and the plan, and `tests/integration/test_upkeep.py` upkeep on the
  demo household in a throwaway datapack (every fact kept, Mara's old salary in the past tense after
  her new job, a retraction, Meko's words deleted once replaced, `kako meko sync` and `check`);
  `test_gaps.py` which searches are asked about and the question, the fake's search log and replay,
  and `McpMeko` reading Meko's self-learning answers (nested or flat, refused when unreadable, a
  missing tool said plainly); `tests/integration/test_gaps.py` a search that found nothing going
  from low to `improved` with both scores stored once its answer is approved through the API, a
  replay waiting for upkeep and for indexing, at most 5 a run, the refusals, a Meko with no
  self-learning, and `kako gaps` on local Meko;
  `test_habit_facts.py` a habit as a fact (its one sentence, several at once, one for each
  situation) and what code refuses, and `tests/integration/test_habit_dreaming.py` the run after
  Session 3 proposing one with its quotes, once, and looking only when there is a new choice;
  `test_promotion.py` promote payloads, decision records and the fake's promotion, and
  `tests/integration/test_promotion.py` the demo household's three decisions: the habit approved,
  the offers, a no that is final, the second confirmation through the API and the command
  line, upkeep sharing on the fake and on local Meko in a datapack of its own (never twice after a
  stopped run), V-13, and the brief's promoted marker as known at a time; `test_demo_sessions.py` the session files and each mistake, the learning step, and task 4's
  done-when on session 4's recording (the debt specialist cites the learned preference);
  `tests/integration/test_demo_mode.py` runs `kako demo run --test-set` on a fresh database and local
  Meko with no Azure settings (dreaming over Session 3 before session 4, the preference and Session
  1's decision record shared), then again (no session is replayed twice, nothing learned twice),
  and its refusals, session 4 recorded from the scripted model with its approval and the rows it
  writes, and `kako demo record`'s refusals; `test_agents_proposing.py` tests `propose_change` on the worked example (held, and each
  refusal a model could cause), and `tests/integration/test_replan.py` runs session 4 with a scripted
  model on Postgres, through `run_turn` and through the API: the new job proposed, approved, then the
  replan in three parts with the September decision to revisit; `test_agent_tools.py` also checks that
  tool output doesn't change when the entities' ids sort the other way.
  `test_brief.py` builds the worked example's brief in memory (under budget, with the approved
  preference; Meko results wrapped; trimming in order), and `tests/integration/test_brief_store.py`
  gathers it from the demo household in Postgres and local Meko, with its one search counted, the
  session state and the earlier sessions, only the household's (the test set's never recapped).
  `test_conversation.py` tests the conversation in memory (word for word, escaping, 60 turns
  compacted in blocks that only move forward, the last 8 kept, the digest, the search, `read_turns`,
  the orchestrator reading it and the specialists not, `said:` from an earlier turn);
  `test_evals_table.py` the table of results (both pages say what the saved results do, every failed check is
  listed, a worse run shows worse, a note is read again when its result, what is
  beside it or a miss changes, something as good as Kako needs one, a turn with no answer is one miss);
  `test_evals_lesson_test.py` the three-way test (one right answer a bill, the engine's; the words say what the
  offers are; a whole run recorded and replayed) and `tests/integration/test_lesson_test.py` its lessons on local
  Meko: every family finds the ones that still count at its place and no other;
  `test_evals_conversations.py` the conversation set's file and its checks on an answer, and
  `tests/integration/test_conversations.py` plays the set with a scripted model on Postgres (every
  check on what was sent passes; turn 55 of 60 reaches turn 3 through `read_turns`) and the
  command's refusals; `tests/integration/test_open_questions.py` answers five open questions with a
  scripted model on Postgres (a raise and a second car loan as scenarios, a statement, a value's
  history, a sum: each labelled and sourced, nothing written to facts or proposals, the raise kept as
  a `scenario_override`); `tests/integration/test_upkeep.py` also keeps an ended session's recap once.
  `test_meko_quota.py` and `test_meko_adapter.py` test the counter, the guard, `McpMeko` against a
  scripted server, `FakeMeko` and the demo upload; `tests/integration/test_meko_adapter.py` runs the
  adapter on local Meko with every call counted in Postgres (documents go to a throwaway datapack),
  the ceiling, two callers racing for the last call, `kako demo upload` and `datapack_metrics` in a
  throwaway datapack. `test_metrics.py` tests the per-turn figures, the saved results, the
  preference's effect and `datapack_metrics` against a scripted server, and
  `tests/integration/test_metrics_api.py` the metrics API on seeded rows (the groups, the checks,
  dreaming, gaps, the counter, a broken result reported on its own, Meko's part and its failure);
  `test_demo_mode.py` also loads the household without what dreaming learned and refuses
  `--without-preference` on one that learned it.
- `web/`: Next.js 16 App Router, TypeScript strict, Tailwind 4, Lucide icons, laid out like ChatGPT,
  Claude and Gemini (docs/architecture.md, "The session screen" and "The plan screen"). `next.config.ts` passes `/api/v1/*` (waiting up to 5 minutes for a turn)
  to the backend; `src/proxy.ts` refuses any Host but loopback (`src/lib/hosts.ts`), as the backend
  does (only a picture in `public/` is let through), and `dev` and `start` listen on 127.0.0.1 only. `src/app/`: `globals.css` (the tokens of `docs/look-and-feel.md`, dark and light,
  and the shared classes: panel, edge-<state>, chip, small-title, btn), `layout.tsx` (the fonts, the theme set before the
  first paint, the app shell), `page.tsx` (a new session), `sessions/[id]/page.tsx` (a session),
  `plans/page.tsx` (the newest plan), `plans/[id]/page.tsx` (one version), `timeline/page.tsx`,
  `decisions/page.tsx`, `noticed/page.tsx`, `metrics/page.tsx`, `money/page.tsx`, `date/page.tsx`, `system/page.tsx` (the system check), `docs/page.tsx` (to the first page) and `docs/[slug]/page.tsx` (one documentation page). `src/components/`: `app-shell.tsx` (the frame, and what every
  screen shares: the household, who is writing, the sessions, the one turn that can run),
  `sidebar.tsx` (with the household menu in its footer: System check, Documentation, the people; and
  `SidebarRail`, the sidebar collapsed to icons), `sidebar-toggle.tsx` (collapse and open again: `data-sidebar`
  on <html>, kept as `kako-sidebar`, set before the first paint by `layout.tsx`), `brand.tsx` (the mark,
  `public/kako-mark.png`, and the wordmark), `top-bar.tsx`, `theme-toggle.tsx`, `composer.tsx` (Enter sends, "Writing as"; and `Disclaimer`, the
  "synthetic data, not financial advice" line at the foot of the screens with the household's figures), `new-session.tsx`,
  `session-view.tsx` (the conversation, polled only while a turn runs, here or anywhere else), `turn.tsx`
  (a message and Kako's answer: options, replan, resolution; and a turn that stopped, with "Finish this
  answer"), `approval-card.tsx` (a turn's changes, approved or
  rejected inline by an adult), `accept-option.tsx` ("Accept this option", its "Why this one?" and the box for what a month leaves over, on the session and plan screens), `change-option.tsx` ("Change it": the option's amounts as boxes, their version beside
  Kako's as they type, why), `why-not.tsx` (a no, with why when they say),
  `working.tsx` ("Show the working": the agents' steps, live while a
  turn runs), `plan-view.tsx` (the plan screen: what changed, each option's why down to the facts,
  the number check, the turn's Meko calls; docs/architecture.md, "The plan screen"),
  `timeline-view.tsx` (what happened and each thing, both as lists, details in a sheet),
  `page-header.tsx` (a screen's title and its view chips), `detail-sheet.tsx` (an item's details in
  a modal sheet), `decisions-view.tsx` (the decisions
  as books on a shelf, each opened at three bookmarks: the decision, what to revisit, the facts it
  rests on; the open book in the address, `?book=<id>&mark=`; docs/architecture.md, "The timeline
  and decisions screens"),
  `noticed-view.tsx` (what dreaming proposed, each with the household's words behind it, for an
  adult's yes or no; sharing asks twice, and a house rule shows what it costs; docs/architecture.md, "The noticed screen"),
  `metrics-view.tsx` (what Kako measured; docs/architecture.md, "The metrics screen"),
  `money-view.tsx` (where the money stands: overview with the donut, the monthly plan, each debt's
  amortization table, big moments, net worth; the view in the address, `?view=`;
  docs/architecture.md, "The money screen"), `goal-date-view.tsx` (the day a goal that waits is reached and
  every time it moved, in the sidebar only when there is one; docs/architecture.md, "The date screen"),
  `every-plan-view.tsx` (its second view, `?view=plans`: today's plan beside the best of the rest, each month that
  could go wrong, all of them on one chart), `chart-width.ts` and `section.tsx` (what both views share),
  `bill-ways.tsx` (the table of ways, on the bill screen and under an answer), `plans-tried.tsx` (the plans an
  answer had to choose from, under it), `broken-rules.tsx` (the house rules an option doesn't keep, on its card),
  `bill-view.tsx` (each way to pay a bill, the one chosen, what the family learned there) and `lessons-view.tsx`
  (each lesson and what can happen to it; docs/architecture.md, "The bill screen"), `month-line.tsx` (one line of
  months several answers share), `form-field.tsx` and `terms-fields.tsx` (labelled boxes, the four numbers of terms),
  `answer-parts.tsx` (an answer's labels, its sources as
  a list, the "Scenario, nothing saved" card and a calculation's working), `compare-view.tsx` (each option beside today's plan:
  the card's "Before and after", "Compare the options" and the month by month, on the session and
  plan screens; docs/architecture.md, "The session screen"), `options-tried.tsx` (the options beside every plan
  code can try, on the session and plan screens), `use-plan-read.ts` (one read of a plan, as both do it), `docs-view.tsx` (the documentation:
  its menu, a page's blocks, "Copy page as Markdown", "On this page", whether Meko is reachable here;
  docs/architecture.md, "The documentation screen") and
  `health-panel.tsx`. `src/lib/`: `api.ts` (every call, and `ApiError`), `types.ts`
  (the API's shapes, kept in step with `api/sessions.py`, `api/proposals.py`, `api/household.py`,
  `api/plans.py`, `api/history.py`, `api/metrics.py`, `api/money.py`, `api/goal_date.py`, `api/tried.py`, `api/bill.py` and `api/lessons.py`), `health.ts`, and the pure helpers `working.ts` (steps grouped under the ask
  that ran them), `plan.ts` (a plan's status, the facts behind its figures, the number check's
  tally), `history.ts` (events by month and the line under each, a thing's card, a value's state and window,
  a decision's standing, an older `#decision-<id>` link), `shelf.ts` (the decisions shelf: its chips,
  each book's cover and picture, the pattern across the shelf, the bookmarks, the facts by kind),
  `metrics.ts` (the metrics screen's words and formats), `money.ts` (the money screen's views, signed
  amounts, months and the donut's arcs), `goal-date.ts` (the date screen's words, its line of months and its
  chart), `every-plan.ts` (from when a plan holds, the chart of every plan), `bill.ts` (the bill form as typed, a way in words, where a lesson stands), `compare.ts` (a change's chip, an option's card rows), `options-tried.ts` (the options' rows beside every plan tried, and whether accepting one is worth the question), `accept.ts` (whether an option can be accepted, or was), `change.ts` (an option's amounts as typed, and the two versions side by side), `turns.ts` (whether a turn whose request ended with no answer was kept after all, or stopped, and what it goes on from),
  `noticed.ts` (what the Noticed screen shows, each in one plain line, and the words behind it),
  `text.ts` (a reply in paragraphs, lists and bold), `look.test.ts` (no code of its own: it reads the styles and the components for what
  docs/look-and-feel.md, "What Kako leaves out", marks), `words.ts`, `sidebar.ts` (open or collapsed) and `hosts.ts` (the loopback Host check,
  and the pictures in `public/` it lets through, since Next.js's image optimizer asks for them with no Host),
  each with a `*.test.ts`; `docs/` the documentation's pages as data (`types.ts` the
  blocks, `pages/` one module per page, `index.ts` the menu, `inline.ts` code, bold and links in a line, `markdown.ts`
  a page as Markdown and its contents, `here.ts` Meko here in words), held by `docs.test.ts` (every link resolves). `web/AGENTS.md` is written by `next dev`: this Next.js differs from older versions,
  so read `web/node_modules/next/dist/docs/` before writing Next.js code. shadcn/ui is added when
  its registry (`ui.shadcn.com`) is reachable from the session; it is blocked today.
- Ruff bans model SDK imports (`openai`, `azure.identity`, `azure.ai`) everywhere except
  `src/kako/agents/model_manager.py` (REVIEW.md rule 10).
