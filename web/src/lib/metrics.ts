// The metrics screen's words. Every figure comes from the backend (api/metrics.py); these only
// name and format what it sends.

import type { FamilyWay, MetricsGroup, NextArm, SessionSide } from "./types.ts";

export const GROUP_WORDS: Record<MetricsGroup, { label: string; note: string }> = {
  household: { label: "Household sessions", note: "the household's own turns" },
  specialists: { label: "Test set, specialists", note: "an orchestrator and four specialists" },
  single: { label: "Test set, one agent", note: "the single-agent baseline" },
};

/** What Kako knew about the household when it advised (the next-choice test). */
export const ARM_WORDS: Record<NextArm["arm"], string> = {
  nothing: "Knowing nothing about the family",
  choices: "Reading all their past choices",
  habit: "Knowing only the habit Kako found",
};

/** What Kako knew about a family when it advised (the full test of learning from being corrected). */
export const WAY_WORDS: Record<FamilyWay["way"], string> = {
  nothing: "Knowing nothing about the family",
  changes: "Reading every plan they changed, and why",
  rules: "Keeping the rules they said yes to",
  both: "Reading why, and keeping their rules",
};

/** What the full test says in one line: the rules, knowing nothing, and the text, better or worse. */
export function correctedWords(ways: FamilyWay[]): string | null {
  const rules = ways.find((w) => w.way === "rules");
  const nothing = ways.find((w) => w.way === "nothing");
  const text = ways.find((w) => w.way === "changes");
  if (!rules || !nothing || !text) return null;
  const said = `corrected ${rules.corrected} of ${rules.plans} plans when Kako kept their rules, and ${nothing.corrected} when it knew nothing about them.`;
  return `The families ${said} When it read their own words instead, they corrected ${text.corrected}.`;
}

/** What the second test says in one line: the words and the rules together, beside the words alone. */
export function togetherWords(ways: FamilyWay[]): string | null {
  const both = ways.find((w) => w.way === "both");
  const text = ways.find((w) => w.way === "changes");
  if (!both || !text) return null;
  const first = `The families corrected ${both.corrected} of ${both.plans} plans when Kako had both their words and their rules`;
  if (both.corrected === text.corrected) return `${first}, the same as with their words alone.`;
  return `${first}, and ${text.corrected} with their words alone.`;
}

/** What Session 4 says about the habit's effect: on the recommendation, or only on what it weighs. */
export function effectWords(
  differs: boolean | null,
  withSide: Pick<SessionSide, "recommended" | "cites_habit">,
  withoutSide: Pick<SessionSide, "recommended">,
): string {
  if (differs) return "The habit changed what Kako recommends.";
  const open = withSide.recommended === null && withoutSide.recommended === null;
  const same = open
    ? "Both times, Kako leaves the choice to the family."
    : "Kako recommends the same amounts both times.";
  return withSide.cites_habit ? `${same} The habit changes what the answer weighs.` : same;
}

/** "US$0.0452": costs per turn are small, so four decimals. */
export function usd4(decimal: string): string {
  const value = Number(decimal);
  return Number.isFinite(value) ? `US$${value.toFixed(4)}` : `US$${decimal}`;
}

/** "93.3%" from the backend's percentage; "Not yet" when there is none. */
export function pct(value: string | number | null): string {
  if (value === null) return "Not yet";
  return `${value}%`;
}

/** A meter's fill, 0 to 100, from a percentage. */
export function fill(value: string | number | null): number {
  if (value === null) return 0;
  const n = Number(value);
  if (!Number.isFinite(n)) return 0;
  return Math.min(100, Math.max(0, n));
}

/** 51028 as "51,028", and a decimal string of a whole number the same. */
export function whole(value: string | number): string {
  const n = Number(value);
  return Number.isFinite(n) ? n.toLocaleString("en-US") : String(value);
}

const ALLOWANCES: Record<string, string> = {
  context_search: "Context searches",
  memory_search: "Memory searches",
  knowledgebase_search: "Knowledge-base searches",
  conversation_add_message: "Turns saved",
  conversation_create: "Conversations",
  memory_add: "Memories added",
};

/** A Free-tier allowance in plain words. */
export function allowanceWords(name: string): string {
  return ALLOWANCES[name] ?? name;
}

/** What a run was: replayed from a recording, recorded from real model calls, or live. */
export function modeWords(mode: string | null): string {
  if (mode === "replay") return "replayed from its recording";
  if (mode === "record") return "recorded from real model calls";
  if (mode === "live") return "live";
  return mode ?? "";
}

export type OutcomeTone = "emerald" | "rose" | "plain";

/** A Context Gap's outcome after its search was replayed. */
export function outcomeWords(outcome: string | null): { label: string; tone: OutcomeTone } {
  if (outcome === "improved") return { label: "Improved", tone: "emerald" };
  if (outcome === "worse") return { label: "Worse", tone: "rose" };
  if (outcome === "no_change") return { label: "No change", tone: "plain" };
  if (outcome === "no_baseline") return { label: "No score before", tone: "plain" };
  return { label: "Not replayed yet", tone: "plain" };
}

/** How far one score is above another, in points: "+22.1 points", "-3.0 points", "same". */
export function pointsBetween(first: string, second: string): string {
  const diff = Math.round((Number(first) - Number(second)) * 10) / 10;
  if (!Number.isFinite(diff)) return "";
  if (diff === 0) return "same";
  return `${diff > 0 ? "+" : "−"}${Math.abs(diff).toFixed(1)} points`;
}
