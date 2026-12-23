// Every plan tried: how the screen lays out what the engine tried. Pure, tested in
// every-plan.test.ts. Every date and amount comes from GET /api/v1/every-plan.

import { amountTicks, type Box, fullMonth, shortPesos } from "./goal-date.ts";
import type { KeptTurn, PlanSpot, PlanStrip } from "./types.ts";

/** "₱115,500.00" as a person would type it in the box: "115,500". No bill (a household with no
 * essential spending) leaves the box empty, which asks for the usual one again. */
export function typedBill(amount: string): string {
  if (amount === "₱0.00") return "";
  return amount.replace("₱", "").replace(/\.00$/, "");
}

/** What to try: a bill as a person types it (blank: three months of essentials), and how many months
 * the largest pay stops. */
export type Asked = { bill: string; without: number };

export const USUAL: Asked = { bill: "", without: 3 };

/** The date screen, opened with the bill and the pause an answer in a session tried. The address
 * holds where to read them, never the amounts. */
export const triedHref = (sessionId: string, seed: string, ref: string): string =>
  `/date?${new URLSearchParams({ view: "plans", session: sessionId, turn: seed, tried: ref }).toString()}`;

/** What an address points at, among a session's kept turns; null when it isn't there. */
export function triedIn(turns: readonly KeptTurn[], seed: string | null, ref: string | null): Asked | null {
  const tried = turns.find((t) => t.seed === seed)?.answer?.tries?.find((t) => t.ref === ref);
  return tried ? { bill: typedBill(tried.bill), without: tried.without } : null;
}

/** The pauses to choose from, with one a session asked about that isn't among them. */
export function stops(asked: number): number[] {
  return [...new Set([0, 1, 2, 3, 4, 6, 9, 12, asked])].sort((a, b) => a - b);
}

/** From when the savings hold, whatever month it comes in: "Holds from April 2027". */
export function holdsFrom(strip: PlanStrip, months: readonly string[]): string {
  const last = strip.short.lastIndexOf(true);
  if (last < 0) return "Holds in every month tried";
  const from = months[last + 1];
  return from ? `Holds from ${fullMonth(from)} on` : "Not by the last month tried";
}

export type SpotDot = PlanSpot & { x: number; y: number; r: number };

export type SpotChart = {
  dots: SpotDot[]; // the largest first, so that a small one is never hidden; today's last
  xTicks: { label: string; at: number }[];
  yTicks: { label: string; at: number }[];
};

const round = (n: number) => Math.round(n * 10) / 10;

/** Whole bad months from 0 to at least `most`, at most five steps. */
export function countTicks(most: number): number[] {
  const step = [1, 2, 5, 10, 20].find((s) => most / s <= 5) ?? 50;
  const ticks = [];
  for (let n = 0; n < most + step; n += step) ticks.push(n);
  return ticks;
}

/** Every plan by what it costs, across, and how many bad months it comes up short in, upwards. A
 * dot's area grows with how many plans come out there. */
export function spotChart(spots: readonly PlanSpot[], box: Box): SpotChart | null {
  if (spots.length === 0) return null;
  const amounts = amountTicks(Math.max(...spots.map((s) => s.interest), 100));
  const counts = countTicks(Math.max(...spots.map((s) => s.short), 1));
  const wide = amounts[amounts.length - 1] ?? 1;
  const high = counts[counts.length - 1] ?? 1;
  const x = (centavos: number) => round(box.left + (centavos / wide) * (box.right - box.left));
  const y = (n: number) => round(box.bottom - (n / high) * (box.bottom - box.top));
  const dots = spots.map((s) => ({
    ...s,
    x: x(s.interest),
    y: y(s.short),
    r: s.today ? 6 : round(3.5 + 1.1 * Math.sqrt(s.plans)),
  }));
  dots.sort((a, b) => Number(a.today) - Number(b.today) || b.r - a.r);
  return {
    dots,
    xTicks: amounts.map((n) => ({ label: shortPesos(n), at: x(n) })),
    yTicks: counts.map((n) => ({ label: String(n), at: y(n) })),
  };
}

/** The dot nearest to a place on the chart, within reach of a finger. */
export function nearestDot(chart: SpotChart, px: number, py: number, reach = 28): SpotDot | null {
  let best: SpotDot | null = null;
  let least = reach;
  for (const dot of chart.dots) {
    const away = Math.hypot(dot.x - px, dot.y - py);
    if (away <= least) {
      best = dot;
      least = away;
    }
  }
  return best;
}

/** What a dot stands for, under its name: "8 plans come out the same". */
export function sameWords(spot: Pick<PlanSpot, "plans" | "today">): string | null {
  if (spot.today || spot.plans === 1) return null;
  return `${spot.plans} plans come out the same`;
}
