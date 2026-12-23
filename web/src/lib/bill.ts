// The bill screen: the form for one bill, and its ways to pay on a line of months. Pure, tested in
// bill.test.ts. Every date and amount comes from POST /api/v1/bill; nothing is worked out here.

import { apart, type Track, trackAcross } from "./goal-date.ts";
import type { BillAsked, BillKind, BillScreen, BillWay, FoundLesson, KeptTurn, Lesson, TypedTerms } from "./types.ts";
import { listOf, plural } from "./working.ts";

export type BillView = "pay" | "lessons";

export const BILL_VIEWS: readonly { id: BillView; label: string }[] = [
  { id: "pay", label: "Ways to pay" },
  { id: "lessons", label: "Lessons" },
];

export function billViewOf(value: string | null): BillView {
  return value === "lessons" ? "lessons" : "pay";
}

export const billHref = (view: BillView): string => (view === "pay" ? "/bill" : `/bill?view=${view}`);

/** The bill screen, opened with a bill as an answer in a session compared it. The address holds
 * where to read it, never the amounts. */
export const askedHref = (sessionId: string, seed: string, ref: string): string =>
  `/bill?${new URLSearchParams({ session: sessionId, turn: seed, bill: ref }).toString()}`;

/** The bill an address points at, among a session's kept turns; null when it isn't there. */
export function askedIn(turns: readonly KeptTurn[], seed: string | null, ref: string | null): BillAsked | null {
  const answer = turns.find((t) => t.seed === seed)?.answer;
  return answer?.bills?.find((b) => b.ref === ref)?.asked ?? null;
}

export const KINDS: readonly { id: BillKind; label: string }[] = [
  { id: "hospital", label: "Hospital" },
  { id: "school", label: "School" },
  { id: "utility", label: "Utility" },
  { id: "rent", label: "Rent" },
  { id: "other", label: "Something else" },
];

// The backend's limits (planning/bill.py, facts/proposals.py).
export const OFFERS_MAX = 4;
export const NAME_MAX = 60;
export const PLACE_MAX = 60;
export const ASK_FOR_MAX = 80;

export type OfferRow = TypedTerms & { key: number; name: string };

export type BillForm = { amount: string; on: string; place: string; kind: BillKind; offers: OfferRow[] };

export const EMPTY: BillForm = { amount: "", on: "", place: "", kind: "hospital", offers: [] };

export const NO_TERMS: TypedTerms = { down: "", months: "", monthly: "", kept: "" };

/** A made-up bill for a first look, 40 days after the household's own date, since the backend looks
 * only ahead of it. For the family in `data/homecoming/` on December 3 it is the one the docs work out. */
export function example(today: string): BillForm {
  const on = new Date(`${today}T00:00:00Z`);
  on.setUTCDate(on.getUTCDate() + 40);
  return {
    amount: "70,000",
    on: on.toISOString().slice(0, 10),
    place: "San Roque Hospital",
    kind: "hospital",
    offers: [{ key: 1, name: "Lending app", down: "0", months: "6", monthly: "6", kept: "15" }],
  };
}

/** "30" and "30%" both as "30%"; nothing typed as 0%. */
function percent(typed: string): string {
  const bare = typed.replace("%", "").trim();
  return `${bare || "0"}%`;
}

/** Whether what is paid now was typed as an amount (₱21,000) rather than a share (30). */
export function isAmount(typed: string): boolean {
  const bare = typed.trim();
  return !bare.endsWith("%") && (bare.startsWith("₱") || Number(bare.replaceAll(",", "")) > 100);
}

export function typedTerms(row: TypedTerms): TypedTerms {
  const down = row.down.trim();
  return {
    down: isAmount(down) ? (down.startsWith("₱") ? down : `₱${down}`) : percent(down),
    months: row.months.trim(),
    monthly: percent(row.monthly),
    kept: percent(row.kept),
  };
}

/** The form as the backend reads it. */
export function asked(form: BillForm): BillAsked {
  return {
    amount: form.amount.trim(),
    on: form.on || null,
    place: form.place.trim(),
    kind: form.kind,
    offers: form.offers.map((o) => ({ name: o.name.trim(), ...typedTerms(o) })),
  };
}

/** A bill as it was asked, back in the form. */
export function formOf(bill: BillAsked): BillForm {
  const bare = (share: string) => share.replace("%", "");
  return {
    amount: bill.amount.replace("₱", "").replace(/\.00$/, ""),
    on: bill.on ?? "",
    place: bill.place,
    kind: bill.kind,
    offers: bill.offers.map((o, i) => ({
      key: i + 1, name: o.name, down: bare(o.down), months: o.months, monthly: bare(o.monthly), kept: bare(o.kept),
    })),
  };
}

/** What still has to be filled in before the ways can be compared; null when nothing. */
export function missing(form: BillForm): string | null {
  if (!form.amount.trim()) return "Say how much the bill is.";
  if (form.offers.some((o) => !o.name.trim())) return "Give each way to pay a name.";
  if (form.offers.some((o) => !o.months.trim())) return "Say how many monthly payments each way takes.";
  return null;
}

export const sameBill = (a: BillAsked, b: BillAsked): boolean => JSON.stringify(a) === JSON.stringify(b);

/** One line of months for every way's day, the day with no bill and the day the household set. */
export function trackOfBill(
  screen: Pick<BillScreen, "ways" | "without" | "target">,
  most = 4, // month names along it: fewer where the line is short, so that no two touch
): Track | null {
  const days = [screen.without?.on, screen.target, ...screen.ways.map((w) => w.when.on)];
  return trackAcross(days.filter((d): d is string => d !== null && d !== undefined), most);
}

/** How a way's day stands beside the day with no bill: "2 months later than with no bill". */
export function laterWords(way: Pick<BillWay, "later">): string | null {
  if (way.later === null) return null;
  return way.later === 0 ? "the same month as with no bill" : `${apart(way.later)} than with no bill`;
}

/** Whose lesson a way comes from: "Your lesson, not shared", "A lesson from Jun". */
export function lessonWords(mark: { state: string }): string {
  return mark.state.startsWith("yours, ") ? `Your lesson, ${mark.state.slice(7)}` : `A lesson ${mark.state}`;
}

/** What a way asks for: "₱21,000.00 now, then ₱8,166.67 a month for 6 months". */
export function paysWords(way: Pick<BillWay, "now" | "payment" | "months">): string {
  if (!way.payment) return `${way.now} now`;
  return `${way.now === "₱0.00" ? "Nothing" : way.now} now, then ${way.payment} a month for ${way.months}`;
}

// --- Lessons -------------------------------------------------------------------------------------

/** A refusal as a person would say it: the numbers of a lesson that aren't in its words (V-09). */
export function plainRefusal(message: string): string {
  const [, rest] = /\(V-09\); not found: (.+)$/.exec(message) ?? [];
  return rest ? `Your words don't say this: ${rest}. Put every number in them.` : message;
}

/** Where sharing a lesson stands, in a line; null when there is nothing to say. */
export function sharingWords(lesson: Lesson, sharing: boolean): string | null {
  if (lesson.withdrawn_on || !lesson.own) return null;
  if (lesson.shared) return "The family can find it.";
  if (lesson.offer === "pending") return "Sharing it waits for your yes.";
  if (lesson.offer === "approved") return sharing ? "Approved to share. It goes out with the next check." : null;
  if (lesson.offer === "rejected") return "You chose not to share it.";
  if (!sharing) return null;
  return lesson.tested === false
    ? "It wasn't better on the bill you tried, so it isn't offered to the family."
    : "Try it on a bill you already paid. If it would have been better, you can share it.";
}

/** Whether how it went can be told to the family: somebody else's lesson, or one's own once shared. */
export const canTell = (lesson: Pick<Lesson, "own" | "shared">, sharing: boolean): boolean =>
  sharing && (!lesson.own || lesson.shared);

/** "2 decisions and 1 plan rest on it". */
export function reliedWords(relied: readonly { kind: string }[]): string | null {
  if (relied.length === 0) return null;
  const count = (kind: string) => relied.filter((r) => r.kind === kind).length;
  const parts = [
    count("decision") > 0 && plural(count("decision"), "decision"),
    count("plan") > 0 && plural(count("plan"), "plan"),
  ].filter((p): p is string => typeof p === "string");
  return `${listOf(parts)} ${relied.length === 1 ? "rests" : "rest"} on it`;
}

export const reliedHref = (r: { kind: string; id: string }): string =>
  r.kind === "plan" ? `/plans/${encodeURIComponent(r.id)}` : `/decisions?book=${encodeURIComponent(r.id)}`;

/** What the family's lessons came to: how many are new here. */
export function foundWords(found: readonly FoundLesson[], place: string): string {
  if (found.length === 0) return `Nobody in the family has shared a lesson for this kind of bill at ${place}.`;
  const fresh = found.filter((f) => !f.kept).length;
  if (fresh === 0) return "You already keep everything the family shared about it.";
  return `${plural(fresh, "lesson")} from the family ${fresh === 1 ? "is" : "are"} new to you.`;
}
