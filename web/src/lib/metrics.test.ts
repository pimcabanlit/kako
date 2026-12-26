import assert from "node:assert/strict";
import { test } from "node:test";

import {
  correctedWords,
  effectWords,
  allowanceWords,
  fill,
  modeWords,
  outcomeWords,
  pct,
  pointsBetween,
  togetherWords,
  usd4,
  whole,
} from "./metrics.ts";

test("costs, shares and counts as the screen writes them", () => {
  assert.equal(usd4("0.045246"), "US$0.0452");
  assert.equal(usd4("0.617581"), "US$0.6176");
  assert.equal(usd4("x"), "US$x");
  assert.equal(pct("93.3"), "93.3%");
  assert.equal(pct(88), "88%");
  assert.equal(pct(null), "Not yet");
  assert.equal(whole("51028"), "51,028");
  assert.equal(whole(648722), "648,722");
});

test("what a habit changed is said as it was measured", () => {
  const open = { recommended: null, cites_habit: true };
  assert.match(effectWords(false, open, { recommended: null }), /leaves the choice to the family\. The habit changes/);
  assert.equal(
    effectWords(false, { recommended: "A", cites_habit: false }, { recommended: "A" }),
    "Kako recommends the same amounts both times.",
  );
  assert.match(effectWords(true, open, { recommended: "A" }), /changed what Kako recommends/);
});

test("the full test is said with its own counts, or not at all", () => {
  const way = (name: "nothing" | "changes" | "rules", corrected: number) => ({
    way: name,
    plans: 48,
    corrected,
    corrected_pct: "0",
    by_month: [corrected],
    read_tokens: 0,
  });
  assert.equal(
    correctedWords([way("nothing", 38), way("changes", 6), way("rules", 10)]),
    "The families corrected 10 of 48 plans when Kako kept their rules, and 38 when it knew nothing about them. " +
      "When it read their own words instead, they corrected 6.",
  );
  assert.equal(correctedWords([]), null);
});

test("the words and the rules together are said beside the words alone, a tie as a tie", () => {
  const way = (name: "changes" | "both", corrected: number) => ({
    way: name,
    plans: 36,
    corrected,
    corrected_pct: "0",
    by_month: [corrected],
    read_tokens: 0,
  });
  const said = "The families corrected 4 of 36 plans when Kako had both their words and their rules";
  assert.equal(togetherWords([way("changes", 7), way("both", 4)]), `${said}, and 7 with their words alone.`);
  assert.equal(togetherWords([way("changes", 4), way("both", 4)]), `${said}, the same as with their words alone.`);
  assert.equal(togetherWords([]), null);
});

test("a meter's fill stays between 0 and 100", () => {
  assert.equal(fill("81.4"), 81.4);
  assert.equal(fill(null), 0);
  assert.equal(fill("140"), 100);
  assert.equal(fill("-2"), 0);
  assert.equal(fill("n/a"), 0);
});

test("the difference between two scores, in points", () => {
  assert.equal(pointsBetween("81.4", "59.3"), "+22.1 points");
  assert.equal(pointsBetween("59.3", "81.4"), "−22.1 points");
  assert.equal(pointsBetween("90.7", "90.7"), "same");
});

test("words for allowances, runs and gap outcomes", () => {
  assert.equal(allowanceWords("context_search"), "Context searches");
  assert.equal(allowanceWords("something_new"), "something_new");
  assert.equal(modeWords("replay"), "replayed from its recording");
  assert.equal(modeWords("record"), "recorded from real model calls");
  assert.equal(modeWords("live"), "live");
  assert.deepEqual(outcomeWords("improved"), { label: "Improved", tone: "emerald" });
  assert.deepEqual(outcomeWords(null), { label: "Not replayed yet", tone: "plain" });
});
