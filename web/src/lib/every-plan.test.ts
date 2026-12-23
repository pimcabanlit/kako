import assert from "node:assert/strict";
import { test } from "node:test";

import {
  countTicks,
  holdsFrom,
  nearestDot,
  sameWords,
  spotChart,
  stops,
  triedHref,
  triedIn,
  typedBill,
} from "./every-plan.ts";
import { dateHref, dateViewOf } from "./goal-date.ts";
import type { KeptTurn, PlanSpot } from "./types.ts";

const spot = (interest: number, short: number, more: Partial<PlanSpot> = {}): PlanSpot => ({
  plans: 1,
  plan: "Everything on the debts first",
  on: "2028-01-03",
  interest,
  interest_text: `₱${interest / 100}`,
  short,
  today: false,
  picked: null,
  ...more,
});
const BOX = { left: 40, right: 440, top: 20, bottom: 220 };

test("the view is in the address, and the day is the one with none", () => {
  assert.equal(dateViewOf("plans"), "plans");
  assert.equal(dateViewOf("nonsense"), "day");
  assert.equal(dateViewOf(null), "day");
  assert.equal(dateHref("day"), "/date");
  assert.equal(dateHref("plans"), "/date?view=plans");
});

test("a bill goes back in the box as a person types it", () => {
  assert.equal(typedBill("₱115,500.00"), "115,500");
  assert.equal(typedBill("₱70,000.50"), "70,000.50");
  assert.equal(typedBill("₱0.00"), "");
});

test("what a session tried opens the screen, read from the session and never from the address", () => {
  const turns = [
    { seed: "t2", answer: { tries: [{ ref: "E1", bill: "₱80,000.00", without: 5 }] } },
    { seed: "t1", answer: {} },
    { seed: "t0", answer: null },
  ] as unknown as KeptTurn[];
  assert.deepEqual(triedIn(turns, "t2", "E1"), { bill: "80,000", without: 5 });
  for (const [seed, ref] of [["t2", "E2"], ["t1", "E1"], ["t0", "E1"], [null, null]] as const)
    assert.equal(triedIn(turns, seed, ref), null);
  assert.equal(triedHref("s 1", "t2", "E1"), "/date?view=plans&session=s+1&turn=t2&tried=E1");
  assert.deepEqual(stops(5), [0, 1, 2, 3, 4, 5, 6, 9, 12]);
  assert.deepEqual(stops(3), [0, 1, 2, 3, 4, 6, 9, 12]);
});

test("from when the savings hold", () => {
  const months = ["2026-12-03", "2027-01-03", "2027-02-03"];
  const holds = (short: boolean[]) => holdsFrom({ title: "A bill", short }, months);
  assert.equal(holds([false, false, false]), "Holds in every month tried");
  assert.equal(holds([true, false, false]), "Holds from January 2027 on");
  // One month in the middle still counts: it holds only from the month after the last short one.
  assert.equal(holds([false, true, false]), "Holds from February 2027 on");
  assert.equal(holds([true, false, true]), "Not by the last month tried");
});

test("a plan sits by its interest and its bad months, and today's is drawn on top", () => {
  const chart = spotChart(
    [spot(10_000_00, 14, { today: true }), spot(20_000_00, 0, { plans: 80 }), spot(20_000_00, 5)],
    BOX,
  );
  assert.ok(chart);
  assert.deepEqual(chart.xTicks.map((t) => t.label), ["₱0", "₱5,000", "₱10K", "₱15K", "₱20K"]);
  assert.deepEqual(chart.yTicks.map((t) => t.label), ["0", "5", "10", "15"]);
  const [most, one, today] = chart.dots;
  assert.ok(most && one && today);
  assert.deepEqual([most.plans, most.x, most.y], [80, 440, 220]);
  assert.ok(most.r > one.r);
  assert.deepEqual([today.today, today.x], [true, 240]);
  assert.equal(nearestDot(chart, 238, today.y + 3)?.today, true);
  assert.equal(nearestDot(chart, 60, 60), null);
  assert.equal(spotChart([], BOX), null);
});

test("plans that cost nothing and are never short still have a place", () => {
  const chart = spotChart([spot(0, 0)], BOX);
  assert.deepEqual([chart?.dots[0]?.x, chart?.dots[0]?.y], [40, 220]);
});

test("whole bad months up the side", () => {
  assert.deepEqual(countTicks(4), [0, 1, 2, 3, 4]);
  assert.deepEqual(countTicks(21), [0, 5, 10, 15, 20, 25]);
});

test("how many plans a dot stands for", () => {
  assert.equal(sameWords({ plans: 8, today: false }), "8 plans come out the same");
  assert.equal(sameWords({ plans: 1, today: false }), null);
  assert.equal(sameWords({ plans: 1, today: true }), null);
});
