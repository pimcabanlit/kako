// The Noticed screen: what dreaming proposed after a session, in plain words, waiting for an
// adult's yes or already decided. Pure, tested in noticed.test.ts.

import { bookHref } from "./shelf.ts";
import type { Proposal } from "./types.ts";
import { attributeWords, lifeEvent } from "./words.ts";

export type NoticedKind = "habit" | "doubt" | "preference" | "note" | "change" | "share";

const KIND_LABEL: Record<NoticedKind, string> = {
  habit: "A habit",
  doubt: "A habit that may be over",
  preference: "A preference",
  note: "Something you said",
  change: "A change",
  share: "Share with every agent",
};

const NOTES = new Set(["preference.note", "constraint.note"]);

// The two sides dreaming's counting rule can find (docs/data-model.md, preference.debt_vs_flexibility).
const SIDES: Record<string, string> = {
  flexibility: "The household would rather keep cash on hand than pay debt off faster.",
  speed: "The household would rather pay debt off faster than keep cash on hand.",
};

/** Whether this screen shows a proposal: dreaming made it, or it follows from one (sharing). The
 * changes a turn proposed are approved in their conversation. */
export function isNoticed(p: Proposal): boolean {
  return p.from_dreaming || p.kind === "preference_pattern" || p.kind === "promote";
}

export function noticedKind(p: Proposal): NoticedKind {
  if (p.kind === "promote") return "share";
  const attribute = p.change?.attribute ?? "";
  if (attribute === "preference.habit") return p.change?.after === null ? "doubt" : "habit";
  if (p.kind === "preference_pattern") return "preference";
  return NOTES.has(attribute) ? "note" : "change";
}

export function kindLabel(p: Proposal): string {
  return KIND_LABEL[noticedKind(p)];
}

function upperFirst(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** What a yes would keep, as one line. A share says what it shares: the preference as the household
 * approved it, or the decision in its own words. */
export function statement(p: Proposal, all: readonly Proposal[] = []): string {
  if (p.kind === "promote") {
    const factId = p.payload.fact_id;
    if (typeof factId === "string") {
      const source = all.find(
        (q) => q.change?.after && q.written.some((w) => w.table === "fact" && w.id === factId),
      );
      return source ? statement(source) : p.shown;
    }
    return p.evidence.find((e) => e.kind === "decision")?.quote ?? p.shown;
  }
  const c = p.change;
  if (c) {
    if (c.attribute === "preference.debt_vs_flexibility" && c.after)
      return SIDES[c.after] ?? upperFirst(c.after);
    if (c.after && (c.attribute === "preference.habit" || NOTES.has(c.attribute)))
      return upperFirst(c.after);
    if (c.attribute === "preference.habit" && c.before) return upperFirst(c.before);
    const what = `${c.subject}: ${attributeWords(c.attribute)}`;
    if (!c.after) return `${what} no longer holds`;
    return c.before ? `${what}, ${c.before} → ${c.after}` : `${what}, ${c.after}`;
  }
  return lifeEvent(p)?.description ?? p.shown;
}

export type Said = { words: string; by: string | null; where: string | null; on: string | null; href: string | null };

/** The household's own words behind a proposal, the earliest first, each with where it was said and
 * a link to it. Evidence that isn't someone's words (a fact, a memory) is left out. */
export function said(p: Proposal): Said[] {
  return p.evidence
    .filter((e) => (e.kind === "decision" || e.kind === "turn") && e.quote)
    .map((e) => ({
      words: e.quote,
      by: e.said_by,
      where: e.session?.title ?? null,
      on: e.session?.on ?? null,
      href:
        e.kind === "decision"
          ? bookHref(e.ref)
          : e.session
            ? `/sessions/${encodeURIComponent(e.session.id)}`
            : null,
    }));
}

const RANK: Record<NoticedKind, number> = { habit: 0, doubt: 1, preference: 2, change: 3, note: 4, share: 5 };

/** What waits for a yes, habits first and sharing last; and what was decided, the latest first. */
export function noticed(all: readonly Proposal[]): { waiting: Proposal[]; decided: Proposal[] } {
  const mine = all.filter(isNoticed);
  return {
    waiting: mine
      .filter((p) => p.status === "pending")
      .sort(
        (a, b) =>
          RANK[noticedKind(a)] - RANK[noticedKind(b)] || b.created_at.localeCompare(a.created_at),
      ),
    decided: mine
      .filter((p) => p.status !== "pending")
      .sort((a, b) => (b.decided_at ?? "").localeCompare(a.decided_at ?? "")),
  };
}

/** What a yes does, and what a no does, above the buttons. Only a habit is never proposed, or
 * doubted, again after a no; a counted preference comes back with a new choice, and a note if it is said again. */
export function whatYesDoes(p: Proposal): string {
  const kind = noticedKind(p);
  if (kind === "share")
    return "Every agent that uses this household's memory in Meko starts from it. It can't be undone.";
  if (kind === "doubt")
    return "A yes stops Kako from using this habit in its advice. After a no, Kako keeps it and won't ask again.";
  const yes = "A yes keeps it as something Kako knows about the household and uses in its advice.";
  return kind === "habit"
    ? `${yes} After a no, Kako won't suggest it again.`
    : `${yes} A no keeps nothing.`;
}

/** The day a decision was made, in Manila: the household's days are Philippine days. */
export function decidedDay(at: string): string {
  const date = new Date(at);
  if (Number.isNaN(date.getTime())) return at;
  return date.toLocaleDateString("en-US", {
    timeZone: "Asia/Manila",
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}
