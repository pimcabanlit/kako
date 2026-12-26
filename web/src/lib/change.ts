// Changing an option: the form as typed, and Kako's version beside the household's. Pure, tested in
// change.test.ts. Every date and amount comes from POST /plans/{id}/change; nothing is worked out here.

import type { ChangeThing, Comparison } from "./types.ts";

/** The form as it opens: each amount as the option has it. */
export function amountsAsProposed(things: readonly ChangeThing[]): Record<string, string> {
  return Object.fromEntries(things.map((t) => [t.entity_id, t.proposed]));
}

const bare = (typed: string): string => typed.replace(/[₱,\s]/g, "").replace(/\.0*$/, "") || "0";

/** Whether anything typed is another amount than the option's ("4000" and "4,000.00" are one). */
export function isChanged(things: readonly ChangeThing[], typed: Readonly<Record<string, string>>): boolean {
  return things.some((t) => typed[t.entity_id] !== undefined && bare(typed[t.entity_id]) !== bare(t.proposed));
}

export type SideRow = { key: string; label: string; kako: string; yours: string; moved: boolean };

/** What the option and their version of it each reach: the rows a card shows, then what is left over. */
export function sideBySide(c: Pick<Comparison, "rows">): SideRow[] {
  return c.rows
    .filter((r) => (r.on_card || r.kind === "unplanned") && r.options.length === 2)
    .map((r) => {
      const [kako, yours] = r.options;
      return { key: r.key, label: r.label, kako: kako.value, yours: yours.value, moved: kako.value !== yours.value };
    });
}
