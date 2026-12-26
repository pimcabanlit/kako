import assert from "node:assert/strict";
import { test } from "node:test";

import { acceptState } from "./accept.ts";

const choice = { decision_id: "d1", option: "B: split", words: "Cash first.", by: "Jun", on: "2026-12-01", goes_on: false, changed_from: null, amounts: [] };

test("every option of a proposed plan can be accepted", () => {
  assert.equal(acceptState({ status: "proposed", accepted: null }, "A: card"), "open");
});

test("an accepted plan shows its choice, and offers nothing on the others", () => {
  const plan = { status: "accepted", accepted: choice };
  assert.equal(acceptState(plan, "B: split"), "chosen");
  assert.equal(acceptState(plan, "A: card"), "closed");
});

test("a plan replaced since still says what was chosen", () => {
  const plan = { status: "replaced", accepted: choice };
  assert.equal(acceptState(plan, "B: split"), "was_chosen");
  assert.equal(acceptState(plan, "A: card"), "closed");
  assert.equal(acceptState({ status: "replaced", accepted: null }, "A: card"), "closed");
});

test("their own version of an option is shown on the option they changed", () => {
  const own = { ...choice, option: "A: card, but ₱1,000.00 to Fund", changed_from: "A: card" };
  assert.equal(acceptState({ status: "accepted", accepted: own }, "A: card"), "chosen");
  assert.equal(acceptState({ status: "accepted", accepted: own }, "B: split"), "closed");
});
