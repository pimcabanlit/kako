# What we measured

Written by `kako results --write`. Every score, count and cost here is read from the saved results or worked out by the engine, and a test fails when this page says something else. The words around them were written by hand. Every check Kako failed is listed, and so is every row where something simpler beside it did as well or better.

All of it is on made-up households. The same author wrote the households, the questions and the code, and no real family has tested Kako. Where a model was asked, its recorded answers are kept as they came and scored in code; no model judges another. What we predicted before each run is in [tuning-log.md](tuning-log.md).

| What we asked | Kako | Beside it | Missed | Last run |
| --- | --- | --- | --- | --- |
| Do answers use the right figures and sources? | 99 of 101 checks | Kako's own cost: US$0.061 an answer<br>One agent alone: 89 of 101 checks, US$0.056 an answer | 2 | Dec 22, 2026 |
| Does it keep the thread from one turn to the next? | 55 of 56 checks |  | 1 | Dec 22, 2026 |
| Can it answer everyday questions that aren't about a plan? | 309 of 309 checks |  | none | Dec 22, 2026 |
| Does a number nobody worked out reach the family? | 58 of 59 answers with every number matched |  | 1 | Dec 22, 2026 |
| Does a lesson somebody else learned help with the next bill? | Found through Meko: 8 of 8 where a lesson applies, 6 of 6 traps; 10 say to ask the place | Pasted into the message: 8 of 8 where a lesson applies, 3 of 6 traps; 10 say to ask the place<br>No lesson: 0 of 8 where a lesson applies, 5 of 6 traps; 6 say to ask the place | none | Dec 23, 2026 |
| Does it find a habit nobody labelled, and refuse one that isn't there? | 15 of 15 found, 0 of 15 traps accepted |  | none | Dec 22, 2026 |
| Can it tell why a family changed its plan: a rule from now on, or only this time? | 24 of 24 rules read right, 0 of 12 one-time changes read as a rule |  | none | Dec 26, 2026 |
| Does a family correct Kako less once it has learned their rules? | 10 of 48 plans corrected with the rules they said yes to | With every changed plan and its reason as text: 6 of 48<br>Knowing nothing: 38 of 48 | 10 | Dec 26, 2026 |
| Does keeping a family's rules add anything to reading their words? | 2 of 36 plans corrected with their words and their rules | With their words alone: 2 of 36 | 3 | Dec 26, 2026 |
| Does a habit carry what matters about a family's past? | 60 of 60 with only the habit | With their whole history: 60 of 60<br>Knowing nothing: 40 of 60 | none | Dec 22, 2026 |
| Does the demo family's habit make its answers better? | No difference in what the answers do | With it 100%, without it 100% |  | Dec 22, 2026 |
| Does the habit change what Kako recommends for that family's biggest choice? | With the habit: leaves the choice to the family | Without it: leaves the choice to the family |  | Dec 22, 2026 |
| After a session, does it propose what the family said, and only that? | 15 of 15 found, 0 that shouldn't be there |  | none | Nov 27, 2026 |
| Do a family's real months give a better date than what it told Kako? | 5.4 months off when a family spends more than it said, 0.9 when it said it right | The number it told Kako: 7.7 and 0.7<br>Always the average: 4.3 and 1.7<br>The last month: 8.8 and 5.0 |  | no model: the same every time |
| Are the plans Kako proposes any good beside every plain plan code can try? | All ₱25,050.00 on the card: 50 beat it as said, none with the sentence<br>₱10,000.00 on the card, the rest saved: 84, then 14 | The plan the family had: 84 |  | no model: the same every time |
| What if Kako is killed while it writes? | 7 of 7 promises kept | 159 processes killed and 69 connections cut during 342 approvals<br>299 tries to rewrite history refused by the database, none let through | none | Dec 23, 2026 |

## Where Kako is no better, or behind

- **Do answers use the right figures and sources?** Most of the gap to one agent alone is a line in the specialists' prompt that the single agent's doesn't have, so this doesn't show that four specialists beat one agent. Both misses ask for the family's habit to be cited where nothing is coming up. Kako said that the habit doesn't apply. The check stays as it was written.
- **Does it keep the thread from one turn to the next?** The miss was a false alarm: the date was right, and the check didn't know a day written without its year. Fixed after the run. The score stays as first measured.
- **Does a lesson somebody else learned help with the next bill?** On the 8 bills where the lesson applies, pasting it in does as well as Meko. The difference is the 6 traps. The pasted lesson was followed once at a hospital with nearly the same name (the answer did say to check the name), once after it had been withdrawn and once after its terms had changed. Nobody can know that a pasted copy is out of date. That is what this measures: what it costs when what a family knows is copied around instead of kept in one place.
- **Does a family correct Kako less once it has learned their rules?** The rules did worse than simply reading the family's own words, so this test missed the mark set before it ran. Four of the ten are one mistake: two families wanted savings up to an amount before the debt, code listed that very rule, and the model couldn't tell. A correction that becomes no rule is then forgotten. The app's agents read both the rules and the words behind a family's decisions. This test gave its adviser one or the other. The next one sets the two together.
- **Does keeping a family's rules add anything to reading their words?** A tie: the rules cost no extra corrections here, and nothing shows that they help the advice. With three changed plans to read, the words alone were already enough. Both ways missed the same two plans, each a wish the family hadn't said yet. The model kept the rules by itself, so code never had to send a plan back. What a rule adds isn't in this score: code checks it every time, a person said yes to it, and it still holds when there is more history than fits.
- **Does a habit carry what matters about a family's past?** Reading the family's whole history does just as well, with twice the text. At a full score the test can't tell the two apart.
- **Does the demo family's habit make its answers better?** With the habit Kako's replies speak of it, twice to say that it doesn't apply, and every other check passes with it and without it. So these questions don't show that a habit makes an answer better.
- **Does the habit change what Kako recommends for that family's biggest choice?** The habit changes what the answer weighs, not what it recommends: it lays out two options and leaves the choice to the family both times.
- **Do a family's real months give a better date than what it told Kako?** Kako's rule is behind always using the average for families that spend more, and behind the number they told Kako when that was right. It is the careful middle: it changes a number only when the average did better on months it hadn't seen.
- **Are the plans Kako proposes any good beside every plain plan code can try?** As Kako first said them, both its options were beaten by many plain plans, because money left over had no job. That is why the screen now shows this table and asks where it should go. No model finds a better plan here: code tries them all.

## Every check Kako missed

**Do answers use the right figures and sources?**

- q16: cites fact:preference.habit:a-known-expense-is-coming-up-soon
- q21: cites fact:preference.habit:a-known-expense-is-coming-up-soon

**Does it keep the thread from one turn to the next?**

- c02, turn 2: numbers (Feb 1)

**Does a number nobody worked out reach the family?**

- c02: Feb 1

**Does a family correct Kako less once it has learned their rules?**

- f01, month 1: corrected
- f01, month 2: corrected
- f01, month 3: corrected
- f04, month 1: corrected
- f08, month 1: corrected
- f09, month 1: corrected
- f10, month 1: corrected
- f11, month 2: corrected
- f12, month 1: corrected
- f12, month 3: corrected

**Does keeping a family's rules add anything to reading their words?**

- g08, month 3: corrected
- g12, month 2: corrected
- g04, after change 0: a question nobody needed

## How each was measured

- **Do answers use the right figures and sources?** 22 questions on the demo household. Each lists the figures, sources and options a good answer must hold. (data/test-set/results/specialists.json)
- **Does it keep the thread from one turn to the next?** 3 sessions of 2 or 3 turns. The checks read what the model was sent, and what it answered. A much longer session is tested too, but only with a scripted model: no real one has answered it. (data/test-set/results/conversations-specialists.json)
- **Can it answer everyday questions that aren't about a plan?** 30 everyday questions, from a raise to a second car loan. The checks read the kind of answer, its sources, its labels and that nothing was written. (data/test-set/results/open-questions-specialists.json)
- **Does a number nobody worked out reach the family?** Every number in every answer of the three sets above is matched to a figure, a fact or the family's own words. (the same three files)
- **Does a lesson somebody else learned help with the next bill?** 14 made-up bills, each asked in the same words with no lesson, with the family's lessons found through Meko, and with one lesson pasted into the message. In 8 the lesson at hand is the best way to pay, which nobody can say without knowing it. In the other 6 it isn't. (data/test-set/results/lessons.json)
- **Does it find a habit nobody labelled, and refuse one that isn't there?** 5 made-up families with a habit and 5 whose choices only look like one, held back from tuning, 3 runs each. (data/dreaming/habits-results.json)
- **Can it tell why a family changed its plan: a rule from now on, or only this time?** 8 made-up changes that ask for a rule and 4 only for that time, 3 runs each. Code lists the rules; the model picks one by the family's words. A first trial, on few and short examples: a full score says it is worth building on, not how often it will be right. (data/dreaming/changes-results.json)
- **Does a family correct Kako less once it has learned their rules?** 12 made-up families, 4 more months each, one run. Code corrects a plan with the least change that gives the family what it wants. Only a rule is something code can hold a plan to, so only that way has code checking it. (data/dreaming/families-results.json)
- **Does keeping a family's rules add anything to reading their words?** 12 made-up families, 3 more months each, one run. Both ways read every plan the family changed and why. One also gets the rules they said yes to, and code holds its plan to them. (data/dreaming/families-2-results.json)
- **Does a habit carry what matters about a family's past?** 20 later choices of 10 made-up families, hidden from the model, 3 runs each. The score is how often its advice is what the family went on to choose. (data/dreaming/next-choices-results.json)
- **Does the demo family's habit make its answers better?** The 4 test questions the habit bears on, for the family that learned it and for the same family without it, leaving out the check that asks for the habit by name. (data/test-set/results/preference.json)
- **Does the habit change what Kako recommends for that family's biggest choice?** Session 4, where Mara's new pay can go to the card or the savings, answered for the family that learned the habit and for the same family without it. (data/test-set/results/session-habit.json)
- **After a session, does it propose what the family said, and only that?** 13 made-up sessions with the proposals each must lead to, and those it must not. (data/dreaming/results.json)
- **Do a family's real months give a better date than what it told Kako?** 600 made-up families whose later months are known. 300 of them spend 3% to 15% more than they said. The score is how far off the date of a savings goal is. (data/test-set/results/months.json)
- **Are the plans Kako proposes any good beside every plain plan code can try?** 100 plans that fit in a sentence, each walked month by month through 26 bad months, for the demo family's new plan in Session 4. One plan beats another when it is no later, costs no more and comes up short no more often, and is better on one of them. An option is tried as Kako said it, then with one more sentence: money left over goes on to the next thing. (worked out by the engine when this page is written)
- **What if Kako is killed while it writes?** Workers change one household at the same time while they are killed and their database connections cut, then each promise is checked against what the workers were told. No model. (data/test-set/results/break.json)
