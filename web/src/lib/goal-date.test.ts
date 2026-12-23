import assert from "node:assert/strict";
import { test } from "node:test";

import {
  amountTicks,
  apart,
  fullMonth,
  monthsOf,
  movedWords,
  nearest,
  rangeWords,
  roadChart,
  shortPesos,
  standing,
  ticksBetween,
  trackOf,
} from "./goal-date.ts";
import { formatDay } from "./text.ts";
import type { GoalMove, RoadPoint, When } from "./types.ts";

const when = (on: string | null, why_not: string | null = null): When => ({ on, within: null, why_not });
const move = (on: string, day: string | null, moved: number | null): GoalMove => ({
  on,
  when: when(day, day ? null : "short_after"),
  moved,
  causes: [],
});
const point = (on: string, owed: number, saved: number): RoadPoint => ({
  on,
  owed,
  saved,
  owed_text: `₱${owed / 100}`,
  saved_text: `₱${saved / 100}`,
});

test("a day reads as its month, and a range names its year once when it can", () => {
  assert.equal(fullMonth("2028-01-03"), "January 2028");
  assert.equal(rangeWords("2028-05-03", "2028-06-03"), "May to June 2028");
  assert.equal(rangeWords("2028-06-03", "2028-05-03"), "May to June 2028");
  assert.equal(rangeWords("2027-12-03", "2028-01-03"), "December 2027 to January 2028");
  assert.equal(rangeWords("2028-05-03", "2028-05-30"), "May 2028");
});

test("the day stands against the one the household set, or against nothing", () => {
  const goal = { on_time: false, late: "9 days", target: "2027-12-25" };
  assert.deepEqual(standing(goal, formatDay), { text: "9 days after Dec 25, 2027", onTime: false });
  assert.deepEqual(standing({ ...goal, on_time: true, late: null }, formatDay), {
    text: "In time for Dec 25, 2027",
    onTime: true,
  });
  assert.equal(standing({ on_time: null, late: null, target: "2027-12-25" }, formatDay), null);
  assert.equal(standing({ on_time: null, late: null, target: null }, formatDay), null);
});

test("each look says how far it moved the day", () => {
  assert.equal(movedWords(move("2026-06-01", "2027-11-01", null), true), "first answer");
  assert.equal(movedWords(move("2026-07-03", "2027-12-03", 1), false), "1 month later");
  assert.equal(movedWords(move("2026-08-03", "2027-12-03", 0), false), "same month");
  assert.equal(movedWords(move("2026-08-03", null, null), false), "short_after");
  assert.equal(movedWords(move("2026-09-03", "2028-01-03", null), false), "a month again");
  assert.equal(apart(-2), "2 months sooner");
});

test("every answer fits on one line of months, in order, and the ticks are whole months", () => {
  const track = trackOf({
    moves: [move("2026-06-01", "2027-11-01", null), move("2026-11-03", "2028-01-03", 2)],
    learned: null,
    range: { better: when("2028-05-03"), worse: when("2028-06-03"), months: 6 },
    target: "2027-12-25",
  });
  assert.ok(track);
  const at = ["2027-11-01", "2027-12-25", "2028-01-03", "2028-05-03", "2028-06-03"].map(track.at);
  assert.deepEqual(at, [...at].sort((a, b) => a - b));
  assert.ok(at.every((x) => x > 0 && x < 1));
  assert.ok(track.ticks.length >= 1 && track.ticks.every((t) => t.at > 0 && t.at < 1));
  assert.equal(trackOf({ moves: [move("2026-06-01", null, null)], learned: null, range: null, target: null }), null);
});

test("ticks step by whole months, quarters or years, whichever leaves few enough", () => {
  const from = monthsOf("2026-06-01");
  assert.deepEqual(
    ticksBetween(from, monthsOf("2027-06-01"), 4).map((t) => t.label),
    ["Jul 2026", "Oct 2026", "Jan 2027", "Apr 2027"],
  );
  assert.deepEqual(
    ticksBetween(from, monthsOf("2036-06-01"), 6).map((t) => t.label),
    ["Jan 2028", "Jan 2030", "Jan 2032", "Jan 2034", "Jan 2036"],
  );
});

test("an axis has round amounts that hold the largest one", () => {
  assert.deepEqual(amountTicks(265_000_00), [0, 100_000_00, 200_000_00, 300_000_00]);
  assert.deepEqual(amountTicks(0), [0]);
  assert.equal(shortPesos(265_000_00), "₱265K");
  assert.equal(shortPesos(1_250_000_00), "₱1.3M");
  assert.equal(shortPesos(2_500_00), "₱2,500");
});

test("the road runs from the first look to the day, today joining what was to what is planned", () => {
  const goal = {
    target: "2027-12-25",
    road: {
      behind: [point("2026-06-01", 400_00, 100_00), point("2026-07-01", 300_00, 100_00)],
      ahead: [point("2026-08-01", 200_00, 100_00), point("2028-01-01", 0, 500_00)],
      first: [point("2026-06-01", 400_00, 100_00), point("2026-07-01", 250_00, 100_00)],
    },
  };
  const box = { left: 50, right: 650, top: 20, bottom: 220 };
  const chart = roadChart(goal, box);
  assert.ok(chart);
  assert.equal(chart.x("2026-06-01"), 50);
  assert.equal(chart.x("2028-01-01"), 650);
  assert.equal(chart.y(0), 220);
  assert.ok(chart.y(500_00) >= 20);
  const owed = chart.ahead.find((l) => l.key === "owed");
  assert.ok(owed?.path.startsWith(`M${chart.x("2026-07-01")} ${chart.y(300_00)}`));
  assert.equal(chart.points.length, 4);
  assert.equal(nearest(chart, 0), 0);
  assert.equal(nearest(chart, 640), 3);
  assert.equal(roadChart({ target: null, road: { behind: [], ahead: [], first: [] } }, box), null);
});
