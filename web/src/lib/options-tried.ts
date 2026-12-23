// A plan's options beside every plan tried (docs/data-model.md, "Every plan tried", T-6): the rows of
// the table, and whether an option is worth asking about when it is accepted. Pure, tested in
// options-tried.test.ts.

import { optionParts } from "./text.ts";
import type { OptionsTried, TriedOption, TriedOutcome } from "./types.ts";

/** What a household says when it ticks the box (backend planning/tried.py, GOES_ON). */
export const GOES_ON = "What a month leaves over goes on too: to the debts, then the emergency fund, then the goals.";

export type OutcomeRow = {
  key: string;
  title: string;
  under: string | null; // a second line: which of an option's two rows this is
  outcome: TriedOutcome;
  added: boolean; // the row with the sentence added
};

/** Today's plan, then each option as it was said and, when that changes it, with the sentence. */
export function outcomeRows(t: OptionsTried): OutcomeRow[] {
  const rows: OutcomeRow[] = [
    { key: "today", title: "Today\u2019s plan", under: null, outcome: t.today, added: false },
  ];
  for (const o of t.options) {
    const { letter, words } = optionParts(o.label);
    const title = letter ? `${letter} · ${words}` : words;
    rows.push({ key: o.label, title, under: o.gain ? "as it is" : null, outcome: o.said, added: false });
    if (o.goes_on && o.gain)
      rows.push({
        key: `${o.label}+`,
        title: letter ? `${letter}, and what is left over goes on` : "And what is left over goes on",
        under: null,
        outcome: o.goes_on,
        added: true,
      });
  }
  return rows;
}

/** "14 of 100", or "none". */
export function beatenBy(outcome: TriedOutcome, plans: number): string {
  return outcome.beaten_by === 0 ? "none" : `${outcome.beaten_by} of ${plans}`;
}

/** Whether a plain plan beats it: said of the option with the sentence, when that makes it better. */
export function beatenWords(option: Pick<TriedOption, "gain" | "beaten">): string {
  const { gain, beaten } = option;
  return gain ? `Said that way, ${beaten.charAt(0).toLowerCase()}${beaten.slice(1)}` : beaten;
}

/** What to ask when this option is accepted: what the sentence would change, or null when it
 * changes nothing, or when it isn't known yet. */
export function worthAsking(t: OptionsTried | null, label: string): string | null {
  return t?.options.find((o) => o.label === label)?.gain ?? null;
}
