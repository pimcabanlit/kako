import assert from "node:assert/strict";
import { test } from "node:test";

import { beatenBy, beatenWords, outcomeRows, worthAsking } from "./options-tried.ts";
import type { OptionsTried, TriedOutcome } from "./types.ts";

const outcome = (on: string | null, beaten_by: number): TriedOutcome => ({
  on,
  why_not: on ? null : "not within 30 years",
  interest: "₱0.00",
  short: 1,
  beaten_by,
});

const T: OptionsTried = {
  as_of: "2026-12-01",
  plans: 100,
  bad: 26,
  words: "100 plans that fit in a sentence.",
  today: outcome("2029-06-01", 84),
  options: [
    {
      label: "A: all of it on the card",
      said: outcome("2028-03-01", 50),
      goes_on: outcome("2028-01-01", 0),
      idle: "This option says nothing about ₱1.00.",
      gain: "2 months sooner, the same interest, short in as many bad months.",
      beaten: "None of them beats it.",
    },
    {
      label: "Leave it as it is",
      said: outcome(null, 100),
      goes_on: outcome(null, 100),
      idle: null,
      gain: null,
      beaten: "100 of them beat it.",
    },
  ],
};

test("an option takes a second row only when the sentence changes it", () => {
  assert.deepEqual(
    outcomeRows(T).map((r) => [r.title, r.under, r.outcome.on, r.added]),
    [
      ["Today\u2019s plan", null, "2029-06-01", false],
      ["A · all of it on the card", "as it is", "2028-03-01", false],
      ["A, and what is left over goes on", null, "2028-01-01", true],
      ["Leave it as it is", null, null, false],
    ],
  );
  const said = { ...T, options: [{ ...T.options[0]!, goes_on: null, gain: null }] };
  assert.equal(outcomeRows(said).length, 2); // the household already says it
});

test("it is asked about only where it changes something, once that is known", () => {
  assert.equal(worthAsking(T, "A: all of it on the card"), T.options[0]!.gain);
  assert.equal(worthAsking(T, "Leave it as it is"), null);
  assert.equal(worthAsking(T, "Another option"), null);
  assert.equal(worthAsking(null, "A: all of it on the card"), null);
});

test("how many plans beat it", () => {
  assert.equal(beatenBy(T.today, 100), "84 of 100");
  assert.equal(beatenBy(outcome("2028-01-01", 0), 100), "none");
  assert.deepEqual(T.options.map(beatenWords), ["Said that way, none of them beats it.", "100 of them beat it."]);
});
