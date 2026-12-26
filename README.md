# Kako

**The household planner that knows which of the things you told it are still true.**

![A plan in Kako: what changed since the last one, and the past decisions it reopens](docs/screenshots/readme-plan.jpg)

Mara gets a new job. A memory that only adds things now holds two salaries for her, and can't say which
one your plan was built on. Kako closes the old salary on the day it stops being true, works the plan
out again, and says which of your past decisions rested on the old number.

Kako's agents investigate, try what-ifs and propose. The engine checks every figure. The household
decides.

Built by Pim Cabanlit for ContextCon 2026, Challenge 05: The Planner That Remembers. The family in it is
made up, and so are their amounts. **Synthetic data, not financial advice.**

## Run it

No key, no account, no model calls. It needs [Docker](https://docs.docker.com/get-docker/) (or your own
Postgres 15 or later), [uv](https://docs.astral.sh/uv/) and Node.js 24, on Linux or a Mac with Apple
silicon, which are what local Meko runs on. On Windows, use WSL. Start each block in this repository's
folder.

```sh
# 1. Local Meko, from its GitHub release
curl -fsSL https://github.com/yugabyte/meko/releases/latest/download/install.sh | sh -s -- --no-service --non-interactive
~/.local/bin/meko start
```

```sh
# 2. A Postgres of its own, on port 5433
docker run -d --name kako-postgres -e POSTGRES_PASSWORD=kako -p 127.0.0.1:5433:5432 postgres:16
echo 'KAKO_DATABASE_URL=postgresql://postgres:kako@127.0.0.1:5433/postgres' >> .env
```

```sh
# 3. The story: four sessions from August to November, played in under a minute
cd backend
uv sync
uv run kako demo run --your-turn
```

```sh
# 4. The API (leave it running)
cd backend
uv run kako api
```

```sh
# 5. The web app, in another terminal (leave it running)
cd web
npm ci
npm run dev
```

Open <http://localhost:3000>. CI runs these same blocks on a clean machine, so if they stop working, the
build fails ([run_readme.py](.github/scripts/run_readme.py)). To start over:
`docker rm -f kako-postgres` and `rm .env`.

## Look around in a minute

1. **Session 4.** Mara's new job comes up, and an adult has to say yes before it counts. The answer says
   what changed, and lists the three decisions that rested on her old salary.
2. **Plan.** Open any figure to see its formula, the facts it read, and who said each one and when.
3. **Plan, again: "Accept this option".** The story stops here, and the last choice is yours. Pick an
   option and say why. It becomes the family's decision, with your words on it, and the ones it replaces
   are marked. This works with no model. Or press "Change it", type your own amounts and see what they
   do beside Kako's: both versions are kept, with your reason.
4. **Timeline.** Every value the family ever told Kako, with the day it was true from, the day it
   stopped, and what replaced it.
5. **Noticed.** What Kako picked up after a session, with the family's own words behind it. One thing
   waits for your yes. Below it is a habit nobody had labelled: Mara kept it, and Jun agreed to share it
   with every agent. When the family changes a plan for a reason that will still be there next month, Kako also
   asks here whether it is a rule from now on, and shows what keeping it would cost.

## What is real here, and what is recorded

| | |
| --- | --- |
| **Worked out on your machine** | Every peso, month and date, by the engine, from facts in your Postgres. The checks on every number in a reply. The searches in your local Meko, the memories and the shared documents in it |
| **Recorded** | The model's replies in the four sessions, from real runs on Claude. When your Meko ranks a search differently from ours, a request differs from its recording; the demo says so and plays the recorded reply |
| **Needs a key** | A question of your own. Set `KAKO_ANTHROPIC_API_KEY` in `.env` ([claude-setup.md](docs/claude-setup.md)); a day's spending is capped |
| **Made up** | The family, their amounts and their statements |
| **Not built** | Sign-in (it answers only to your own machine), bank connections, tax. One household, one shared Meko datapack |

## How it works

```mermaid
flowchart LR
  you([The household]) -->|asks, says yes| orch[Orchestrator]
  orch <--> spec[Budget, debt, savings<br/>and goals agents]
  spec -->|try a split| engine[Engine<br/>plain code, centavos]
  facts[(Postgres<br/>facts with dates)] --> engine
  engine -->|every figure| check{Number check}
  orch --> check -->|answer| you
  meko[(Meko)] <-->|searches, sessions,<br/>memories, documents| orch
  meko --> dream[Dreaming<br/>after each session] -->|proposes| you
  you -->|approved| facts
```

- **A number never comes from a model.** The engine works it out, and a check reads every number in a
  reply and matches it to a figure, a fact or the family's own words. One it can't match is sent back
  once, then flagged on screen.
- **Nothing is overwritten.** A change closes the old fact and starts a new one. A mistake is retracted,
  not deleted. Postgres itself refuses two values at once and any edit to an old one.
- **Nothing counts without a yes.** Agents and dreaming only propose.

| Meko | What Kako uses it for |
| --- | --- |
| Conversations | Each session, with the plan and the reasons on every turn |
| Memory | One sentence per fact, rewritten in the past tense once it stops being true |
| Knowledge base | Statements, planning rules and the decisions the family chose to share |
| Shared knowledge | A habit one session taught, used by every agent in the next, after two people said yes |
| Traces | Every Meko call behind an answer |

More: [architecture.md](docs/architecture.md), or Documentation in the app's household menu.

## What we measured

Scored by code, on made-up households. Code writes this table from the saved results, and
[results.md](docs/results.md) adds every check Kako missed and every row where something simpler did
as well or better. What we predicted before each run is in [tuning-log.md](docs/tuning-log.md).

<!-- results: written by `kako results --write` -->

| What we asked | Kako | Beside it |
| --- | --- | --- |
| Do answers use the right figures and sources? | 99 of 101 checks | Kako's own cost: US$0.061 an answer<br>One agent alone: 89 of 101 checks, US$0.056 an answer |
| Can it answer everyday questions that aren't about a plan? | 309 of 309 checks |  |
| Does a number nobody worked out reach the family? | 58 of 59 answers with every number matched |  |
| Does a lesson somebody else learned help with the next bill? | Found through Meko: 8 of 8 where a lesson applies, 6 of 6 traps; 10 say to ask the place | Pasted into the message: 8 of 8 where a lesson applies, 3 of 6 traps; 10 say to ask the place<br>No lesson: 0 of 8 where a lesson applies, 5 of 6 traps; 6 say to ask the place |
| Does it find a habit nobody labelled, and refuse one that isn't there? | 15 of 15 found, 0 of 15 traps accepted |  |
| Does a family correct Kako less once it has learned their rules? | 10 of 48 plans corrected with the rules they said yes to | With every changed plan and its reason as text: 6 of 48<br>Knowing nothing: 38 of 48 |
| Does keeping a family's rules add anything to reading their words? | 2 of 36 plans corrected with their words and their rules | With their words alone: 2 of 36 |
| Does a habit carry what matters about a family's past? | 60 of 60 with only the habit | With their whole history: 60 of 60<br>Knowing nothing: 40 of 60 |
| Do a family's real months give a better date than what it told Kako? | 5.4 months off when a family spends more than it said, 0.9 when it said it right | The number it told Kako: 7.7 and 0.7<br>Always the average: 4.3 and 1.7<br>The last month: 8.8 and 5.0 |
| Are the plans Kako proposes any good beside every plain plan code can try? | All ₱25,050.00 on the card: 50 beat it as said, none with the sentence<br>₱10,000.00 on the card, the rest saved: 84, then 14 | The plan the family had: 84 |
| What if Kako is killed while it writes? | 7 of 7 promises kept | 159 processes killed and 69 connections cut during 342 approvals<br>299 tries to rewrite history refused by the database, none let through |

<!-- end of results -->

What it doesn't show:

- **The habit didn't change what Kako recommends in Session 4.** It changed what the answer weighs; the
  choice stays with the family either way.
- **We can't claim four specialists beat one agent.** Most of the gap is a line in the specialists'
  prompt that the single agent's doesn't have.
- **Kako's own two options in Session 4 weren't the best plans there were.** Many plain plans beat each
  one as it was first said, because money left over had no job. The screen now sets each option beside
  every plan code can try.
- **The same author wrote the made-up households and the hidden choices.** No real family has tested it.

Replay the first one yourself, in `backend/`, on a second database so it doesn't meet your choice:

```sh
docker exec kako-postgres createdb -U postgres test_set
KAKO_DATABASE_URL=postgresql://postgres:kako@127.0.0.1:5433/test_set uv run kako demo run --test-set
```

## The repository

| Where | What |
| --- | --- |
| [backend/](backend) | The engine, the fact store, the agents and the API (Python, FastAPI) |
| [web/](web) | The app (Next.js) |
| [data/](data) | The made-up household, the recordings and the test sets |
| [docs/](docs) | [Concept](docs/concept.md), [architecture](docs/architecture.md), [data model](docs/data-model.md), [build plan](docs/build-plan.md), [every rule and judging point against what is built](docs/requirements-map.md) |
| [REVIEW.md](REVIEW.md) | What every pull request is checked against |

Tests: `uv run pytest` in `backend/` needs nothing running; [CLAUDE.md](CLAUDE.md) lists every command.

## License

All rights reserved. The code is here to be viewed and evaluated, including by the judges of ContextCon
2026. See [LICENSE](LICENSE).
