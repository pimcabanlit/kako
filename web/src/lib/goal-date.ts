// The date screen: when a goal that waits is reached, and what moved the day. Pure, tested in
// goal-date.test.ts. Every date and amount comes from GET /api/v1/date; this only lays it out.

import { monthYear } from "./money.ts";
import type { GoalDate, GoalMove, RoadPoint, When } from "./types.ts";
import { plural } from "./working.ts";

export const DATE_VIEWS = [
  { id: "day", label: "The day" },
  { id: "plans", label: "Every plan tried" },
] as const;

export type DateView = (typeof DATE_VIEWS)[number]["id"];

/** The view in the address (?view=), or the day. */
export function dateViewOf(value: string | null): DateView {
  return DATE_VIEWS.some((v) => v.id === value) ? (value as DateView) : "day";
}

export function dateHref(view: DateView): string {
  return view === "day" ? "/date" : `/date?view=${view}`;
}

const FULL_MONTHS = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];

/** "2028-01-03" as "January 2028": the month a goal is reached, which is as fine as the path goes. */
export function fullMonth(iso: string): string {
  const [year, month] = iso.split("-");
  return `${FULL_MONTHS[Number(month) - 1] ?? month} ${year}`;
}

/** A day counted in months, so that two of them can be set apart on a line. */
export function monthsOf(iso: string): number {
  const [year, month, day] = iso.split("-").map(Number);
  return (year ?? 0) * 12 + (month ?? 1) - 1 + ((day ?? 1) - 1) / 31;
}

/** How the day stands against the one the household set: the words, and whether it is on time. */
export function standing(
  goal: Pick<GoalDate, "on_time" | "late" | "target">,
  day: (iso: string) => string,
): { text: string; onTime: boolean } | null {
  if (goal.on_time === null || goal.target === null) return null;
  if (goal.on_time) return { text: `In time for ${day(goal.target)}`, onTime: true };
  return { text: `${goal.late ?? "Some time"} after ${day(goal.target)}`, onTime: false };
}

/** "1 month later", "2 months sooner", "same month". */
export function apart(months: number): string {
  if (months === 0) return "same month";
  return `${plural(Math.abs(months), "month")} ${months > 0 ? "later" : "sooner"}`;
}

/** What a look did to the day: "1 month later", "same month". */
export function movedWords(move: Pick<GoalMove, "moved" | "when">, first: boolean): string {
  if (first) return "first answer";
  if (move.when.on === null) return move.when.why_not ?? "no day";
  return move.moved === null ? "a month again" : apart(move.moved);
}

/** "May 2028", or "May to June 2028", "December 2027 to January 2028". */
export function rangeWords(a: string, b: string): string {
  const [from, to] = a <= b ? [fullMonth(a), fullMonth(b)] : [fullMonth(b), fullMonth(a)];
  if (from === to) return from;
  const [month, year] = from.split(" ");
  return to.endsWith(` ${year}`) ? `${month} to ${to}` : `${from} to ${to}`;
}

// --- The day on a line ---------------------------------------------------------------------------

export type Track = {
  /** Where a day falls on the line, 0 to 1. */
  at: (iso: string) => number;
  ticks: { label: string; at: number }[];
};

const days = (when: When | undefined): string[] => (when?.on ? [when.on] : []);

/** One line of months that every one of these days fits on. Null when there are none. */
export function trackAcross(isos: readonly string[], most = 4): Track | null {
  if (isos.length === 0) return null;
  const all = isos.map(monthsOf);
  const from = Math.floor(Math.min(...all)) - 1;
  const to = Math.ceil(Math.max(...all)) + 1;
  return { at: (iso) => (monthsOf(iso) - from) / (to - from), ticks: ticksBetween(from, to, most) };
}

/** The date screen's line: every answer, with the day the household set, so each look's dot can be
 * compared with the one above it. */
export function trackOf(goal: Pick<GoalDate, "moves" | "learned" | "range" | "target">): Track | null {
  return trackAcross([
    ...goal.moves.flatMap((m) => days(m.when)),
    ...days(goal.learned?.when),
    ...days(goal.range?.better),
    ...days(goal.range?.worse),
    ...(goal.target ? [goal.target] : []),
  ]);
}

/** A few whole months between two, evenly spaced, by name. */
export function ticksBetween(from: number, to: number, most: number): { label: string; at: number }[] {
  const steps = [1, 2, 3, 6, 12, 24, 60, 120];
  const step = steps.find((s) => (to - from) / s <= most) ?? 120;
  const ticks = [];
  for (let m = Math.ceil(from / step) * step; m < to; m += step) {
    if (m <= from) continue;
    const iso = `${Math.floor(m / 12)}-${String((m % 12) + 1).padStart(2, "0")}-01`;
    ticks.push({ label: monthYear(iso), at: (m - from) / (to - from) });
  }
  return ticks;
}

// --- The road ------------------------------------------------------------------------------------

export type Line = { key: "owed" | "saved"; path: string };

export type RoadChart = {
  x: (iso: string) => number;
  y: (centavos: number) => number;
  behind: Line[];
  ahead: Line[];
  first: string; // what the first plan had owed
  xTicks: { label: string; at: number }[];
  yTicks: { label: string; at: number }[];
  /** Every point that can be read, oldest first, the last statement before the first month ahead. */
  points: (RoadPoint & { ahead: boolean })[];
};

export type Box = { left: number; right: number; top: number; bottom: number };

function round(n: number): number {
  return Math.round(n * 10) / 10;
}

/** "₱250K", "₱1.5M": an axis' amounts, from centavos. */
export function shortPesos(centavos: number): string {
  const pesos = centavos / 100;
  if (pesos >= 1_000_000) return `₱${Math.round(pesos / 100_000) / 10}M`;
  if (pesos >= 10_000) return `₱${Math.round(pesos / 1000)}K`;
  return `₱${Math.round(pesos).toLocaleString("en-US")}`;
}

/** Round amounts from 0 to at least `max`, at most five of them. */
export function amountTicks(max: number): number[] {
  if (max <= 0) return [0];
  const rough = max / 4;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((n) => n * power).find((s) => s >= rough) ?? 10 * power;
  const ticks = [];
  for (let n = 0; n < max + step; n += step) ticks.push(n);
  return ticks;
}

/** What is owed and saved, from the first look to the day the goal is reached, laid out in a box of
 * pixels. */
export function roadChart(goal: Pick<GoalDate, "road" | "target">, box: Box): RoadChart | null {
  const { behind, ahead, first } = goal.road;
  const start = behind[0];
  const today = behind[behind.length - 1];
  if (!start || !today) return null;
  const every = [...behind, ...ahead, ...first];
  const dates = [...every.map((p) => p.on), ...(goal.target ? [goal.target] : [])].map(monthsOf);
  const from = Math.min(...dates);
  const to = Math.max(...dates, from + 1);
  const amounts = amountTicks(Math.max(...every.flatMap((p) => [p.owed, p.saved])));
  const top = amounts[amounts.length - 1] || 1;
  const x = (iso: string) => round(box.left + ((monthsOf(iso) - from) / (to - from)) * (box.right - box.left));
  const y = (n: number) => round(box.bottom - (n / top) * (box.bottom - box.top));
  const line = (points: RoadPoint[], key: "owed" | "saved") =>
    points.map((p, i) => `${i ? "L" : "M"}${x(p.on)} ${y(p[key])}`).join("");
  const both = (points: RoadPoint[]): Line[] => [
    { key: "owed", path: line(points, "owed") },
    { key: "saved", path: line(points, "saved") },
  ];
  return {
    x,
    y,
    behind: both(behind),
    ahead: ahead.length ? both([today, ...ahead]) : [],
    first: line(first, "owed"),
    xTicks: ticksBetween(from, to, Math.max(2, Math.floor((box.right - box.left) / 110))).map((t) => ({
      label: t.label,
      at: round(box.left + t.at * (box.right - box.left)),
    })),
    yTicks: amounts.map((n) => ({ label: shortPesos(n), at: y(n) })),
    points: [
      ...behind.map((p) => ({ ...p, ahead: false })),
      ...ahead.map((p) => ({ ...p, ahead: true })),
    ],
  };
}

/** The point nearest to a place across the chart. */
export function nearest(chart: RoadChart, px: number): number {
  let best = 0;
  chart.points.forEach((p, i) => {
    const here = chart.points[best];
    if (here && Math.abs(chart.x(p.on) - px) < Math.abs(chart.x(here.on) - px)) best = i;
  });
  return best;
}
