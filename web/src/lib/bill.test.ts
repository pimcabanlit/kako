import assert from "node:assert/strict";
import { test } from "node:test";

import {
  asked,
  askedHref,
  askedIn,
  billHref,
  billViewOf,
  canTell,
  EMPTY,
  example,
  formOf,
  foundWords,
  isAmount,
  laterWords,
  lessonWords,
  missing,
  NO_TERMS,
  paysWords,
  plainRefusal,
  reliedHref,
  reliedWords,
  sameBill,
  sharingWords,
  trackOfBill,
} from "./bill.ts";
import type { BillWay, FoundLesson, KeptTurn, Lesson } from "./types.ts";

const when = (on: string | null) => ({ on, within: null, why_not: on ? null : "the savings run out on the way" });

function way(over: Partial<BillWay>): BillWay {
  return {
    name: "The note", terms: "30% now", now: "₱21,000.00", payment: "₱8,166.67", months: "6 months",
    cost: "₱0.00", free: true, when: when("2028-04-12"), later: 2, doable: true, cheapest: true,
    soonest: true, lesson: null, ...over,
  };
}

function lesson(over: Partial<Lesson>): Lesson {
  return {
    id: "l1", ref: "r1", title: "A hospital bill at San Roque Hospital: ask for a note", place: "San Roque Hospital",
    kind: "hospital", ask_for: "a note", terms: "30% now", learned_on: "2026-12-05", own: true, shared_by: "Jun",
    state: "yours", went: "not asked for yet", withdrawn_on: null, tested: null, offer: null, shared: false,
    events: [], relied: [], ...over,
  };
}

const EXAMPLE = example("2026-12-03");

test("what is typed goes to the backend as terms it can read", () => {
  assert.deepEqual(asked({ ...EXAMPLE, place: "  San Roque Hospital " }), {
    amount: "70,000", on: "2027-01-12", place: "San Roque Hospital", kind: "hospital",
    offers: [{ name: "Lending app", down: "0%", months: "6", monthly: "6%", kept: "15%" }],
  });
  const typed = { ...EMPTY, amount: "9000", offers: [{ key: 1, name: "Desk", ...NO_TERMS, down: "30%", months: " 6 " }] };
  assert.deepEqual(asked(typed).offers[0], { name: "Desk", down: "30%", months: "6", monthly: "0%", kept: "0%" });
  assert.equal(asked(typed).on, null);
  assert.equal(sameBill(asked(typed), asked({ ...typed })), true);
  assert.equal(sameBill(asked(typed), asked(EXAMPLE)), false);
});

test("the example is a bill ahead, whatever the household's date", () => {
  assert.equal(EXAMPLE.on, "2027-01-12");
  assert.equal(example("2028-02-20").on, "2028-03-31");
});

test("what is paid now can be typed as an amount", () => {
  assert.deepEqual(["30", "30%", "0", "", "100"].map(isAmount), [false, false, false, false, false]);
  assert.deepEqual(["₱50", "21,000", "₱21,000.00"].map(isAmount), [true, true, true]);
  const down = (typed: string) => asked({ ...EXAMPLE, offers: [{ ...EXAMPLE.offers[0]!, down: typed }] }).offers[0]!.down;
  assert.deepEqual(["21,000", "₱21,000", "30"].map(down), ["₱21,000", "₱21,000", "30%"]);
});

test("a bill asked about in a session opens on the bill screen as it was asked", () => {
  const told = {
    amount: "₱70,000.00", on: "2027-01-12", place: "San Roque Hospital", kind: "hospital" as const,
    offers: [
      { name: "Lending app", down: "0%", months: "6", monthly: "6%", kept: "15%" },
      { name: "The desk", down: "₱21,000.00", months: "3", monthly: "0%", kept: "0%" },
    ],
  };
  const form = formOf(told);
  assert.deepEqual([form.amount, form.offers[0]!.down, form.offers[1]!.down], ["70,000", "0", "₱21,000.00"]);
  assert.deepEqual(asked(form), { ...told, amount: "70,000" });
  assert.equal(formOf({ ...told, amount: "₱1,234.56", on: null }).amount, "1,234.56");
  assert.equal(formOf({ ...told, on: null }).on, "");

  const turns = [{ seed: "t2", answer: { bills: [{ ref: "B1", asked: told }] } }, { seed: "t1", answer: {} }] as unknown as KeptTurn[];
  assert.equal(askedIn(turns, "t2", "B1"), told);
  assert.deepEqual([askedIn(turns, "t2", "B2"), askedIn(turns, "t1", "B1"), askedIn(turns, null, null)], [null, null, null]);
  assert.equal(askedHref("s 1", "t2", "B1"), "/bill?session=s+1&turn=t2&bill=B1");
});

test("what is still missing is said before anything is sent", () => {
  assert.equal(missing(EMPTY), "Say how much the bill is.");
  assert.equal(missing(EXAMPLE), null);
  const row = EXAMPLE.offers[0]!;
  assert.match(missing({ ...EXAMPLE, offers: [{ ...row, name: " " }] })!, /a name/);
  assert.match(missing({ ...EXAMPLE, offers: [{ ...row, months: "" }] })!, /how many/);
});

test("every day of a bill fits on one line of months", () => {
  const track = trackOfBill({
    without: when("2028-02-12"), target: "2027-12-25", ways: [way({ when: when(null) }), way({}), way({ when: when("2028-06-12") })],
  })!;
  const at = ["2027-12-25", "2028-02-12", "2028-04-12", "2028-06-12"].map(track.at);
  assert.deepEqual([...at].sort((a, b) => a - b), at);
  assert.ok(at[0]! > 0 && at[3]! < 1);
  assert.equal(trackOfBill({ without: null, target: null, ways: [way({ when: when(null) })] }), null);
});

test("a short line of months has fewer names on it, far enough apart to read", () => {
  const bill = { without: when("2028-01-12"), target: "2027-12-25", ways: [way({ when: when("2028-03-12") }), way({ when: when("2028-05-12") })] };
  assert.deepEqual(trackOfBill(bill)!.ticks.map((t) => t.label), ["Jan 2028", "Mar 2028", "May 2028"]);
  const ticks = trackOfBill(bill, 3)!.ticks;
  assert.deepEqual(ticks.map((t) => t.label), ["Jan 2028", "Apr 2028"]);
  assert.ok(ticks[1]!.at - ticks[0]!.at > 1 / 3);
});

test("a way in words", () => {
  assert.equal(paysWords(way({})), "₱21,000.00 now, then ₱8,166.67 a month for 6 months");
  assert.equal(paysWords(way({ now: "₱70,000.00", payment: null, months: null })), "₱70,000.00 now");
  assert.equal(paysWords(way({ now: "₱0.00" })), "Nothing now, then ₱8,166.67 a month for 6 months");
  assert.equal(laterWords(way({})), "2 months later than with no bill");
  assert.equal(laterWords(way({ later: 0 })), "the same month as with no bill");
  assert.equal(laterWords(way({ later: null })), null);
  assert.equal(lessonWords({ state: "yours, not shared" }), "Your lesson, not shared");
  assert.equal(lessonWords({ state: "from Jun" }), "A lesson from Jun");
});

test("a number nobody said is asked for in plain words", () => {
  assert.equal(
    plainRefusal("every number in a proposal must appear in its quoted evidence (V-09); not found: the payments 9"),
    "Your words don't say this: the payments 9. Put every number in them.",
  );
  assert.equal(plainRefusal("only an adult of the household can do this"), "only an adult of the household can do this");
});

test("where sharing a lesson stands", () => {
  const said = (over: Partial<Lesson>, sharing = true) => sharingWords(lesson(over), sharing);
  assert.match(said({})!, /^Try it on a bill you already paid/);
  assert.equal(said({}, false), null); // nobody to share with
  assert.match(said({ tested: false })!, /wasn't better/);
  assert.equal(said({ tested: true, offer: "pending" }), "Sharing it waits for your yes.");
  assert.match(said({ offer: "approved" })!, /next check/);
  assert.equal(said({ offer: "rejected" }), "You chose not to share it.");
  assert.equal(said({ offer: "approved", shared: true }), "The family can find it.");
  assert.equal(said({ own: false }), null);
  assert.equal(said({ shared: true, withdrawn_on: "2027-03-01" }), null);
  const tell = (over: Partial<Lesson>, sharing = true) => canTell(lesson(over), sharing);
  assert.deepEqual([tell({}), tell({ shared: true }), tell({ own: false }), tell({ own: false }, false)], [false, true, true, false]);
});

test("what rests on a lesson is counted and linked", () => {
  const relied = [{ kind: "decision", id: "d1" }, { kind: "plan", id: "p1" }, { kind: "decision", id: "d2" }];
  assert.equal(reliedWords(relied), "2 decisions and 1 plan rest on it");
  assert.equal(reliedWords(relied.slice(0, 1)), "1 decision rests on it");
  assert.equal(reliedWords([]), null);
  assert.deepEqual(relied.slice(0, 2).map(reliedHref), ["/decisions?book=d1", "/plans/p1"]);
});

test("what the family shared, in a line", () => {
  const found = (kept: boolean): FoundLesson => ({
    ref: "r", title: "", ask_for: "", terms: "", shared_by: "Jun", standing: "", kept, version: "v1",
  });
  assert.match(foundWords([], "San Roque Hospital"), /^Nobody in the family/);
  assert.equal(foundWords([found(false)], "x"), "1 lesson from the family is new to you.");
  assert.equal(foundWords([found(false), found(false), found(true)], "x"), "2 lessons from the family are new to you.");
  assert.match(foundWords([found(true)], "x"), /already keep/);
});

test("the view is in the address", () => {
  assert.deepEqual([billViewOf(null), billViewOf("lessons"), billViewOf("nonsense")], ["pay", "lessons", "pay"]);
  assert.deepEqual([billHref("pay"), billHref("lessons")], ["/bill", "/bill?view=lessons"]);
});
