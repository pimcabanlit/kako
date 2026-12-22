// What an option's card offers: accept it, or how the household's choice went. Pure, tested in
// accept.test.ts.

import type { PlanSummary } from "./types.ts";

/** The backend's limit on a reason (db/accept_store.py, MAX_WORDS). */
export const WORDS_MAX = 500;

/** open: it can be accepted. chosen: it is the household's plan. was_chosen: it was, until a later
 * plan took its place. closed: the household chose another option of this plan. */
export type AcceptState = "open" | "chosen" | "was_chosen" | "closed";

export function acceptState(
  plan: Pick<PlanSummary, "status" | "accepted">,
  label: string,
): AcceptState {
  if (plan.accepted?.option === label) return plan.status === "accepted" ? "chosen" : "was_chosen";
  return plan.status === "proposed" ? "open" : "closed";
}
