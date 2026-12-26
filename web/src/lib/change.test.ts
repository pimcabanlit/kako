import assert from "node:assert/strict";
import { test } from "node:test";

import { amountsAsProposed, isChanged, sideBySide } from "./change.ts";
import type { ChangeThing, CompareCell, CompareRow } from "./types.ts";

const things: ChangeThing[] = [
  { entity_id: "card", name: "Credit card", kind: "debt", proposed: "9,050", today: "0" },
  { entity_id: "fund", name: "Emergency fund", kind: "account", proposed: "0", today: "0" },
];

test("the form opens with the option's own amounts, which are no change", () => {
  const typed = amountsAsProposed(things);
  assert.deepEqual(typed, { card: "9,050", fund: "0" });
  assert.equal(isChanged(things, typed), false);
  assert.equal(isChanged(things, {}), false);
});

test("the same amount written another way is no change", () => {
  assert.equal(isChanged(things, { card: "₱9050.00", fund: "" }), false);
  assert.equal(isChanged(things, { card: "9,050.50", fund: "0" }), true);
  assert.equal(isChanged(things, { card: "90,50x", fund: "0" }), true); // the backend says it isn't one
});

test("Kako's version and theirs, side by side", () => {
  const cell = (value: string): CompareCell => ({ value, note: null, change: null, direction: "none" });
  const row = (kind: string, on_card: boolean, ...options: string[]): CompareRow => ({
    key: kind,
    kind: kind as CompareRow["kind"],
    label: kind,
    on_card,
    before: cell("never"),
    options: options.map(cell),
  });
  const rows = [
    row("debt_paid", true, "Jun 15, 2027", "Feb 15, 2028"),
    row("debt_interest", false, "₱1.00", "₱2.00"),
    row("unplanned", false, "₱0.00", "₱0.00"),
  ];
  assert.deepEqual(sideBySide({ rows }), [
    { key: "debt_paid", label: "debt_paid", kako: "Jun 15, 2027", yours: "Feb 15, 2028", moved: true },
    { key: "unplanned", label: "unplanned", kako: "₱0.00", yours: "₱0.00", moved: false },
  ]);
});
