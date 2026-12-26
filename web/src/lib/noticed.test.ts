import assert from "node:assert/strict";
import { test } from "node:test";

import { decidedDay, kindLabel, monthsBehind, noticed, noticedKind, pageShared, said, statement, whatYesDoes } from "./noticed.ts";
import type { Proposal } from "./types.ts";

const HABIT = "When a family cost is coming, the household keeps cash for it.";

function proposal(over: Partial<Proposal>): Proposal {
  return {
    id: "p", kind: "preference_pattern", status: "pending", shown: "shown", change: null,
    explanation: "", payload: {}, from_dreaming: true, created_at: "2026-10-20T12:30:00Z",
    decided_by: null, decided_at: null, rejected_because: null, evidence: [], written: [], ...over,
  };
}

function change(attribute: string, after: string | null, before: string | null = null) {
  return { subject: "Household", attribute, before, after, from_day: "Oct 18, 2026", rule: null };
}

const habit = proposal({ id: "habit", change: change("preference.habit", HABIT) });
const side = proposal({ id: "side", change: change("preference.debt_vs_flexibility", "flexibility") });
const note = proposal({ id: "note", kind: "new_fact", change: change("preference.note", "keeping cash free") });
const share = proposal({ id: "share", kind: "promote", from_dreaming: false, payload: { fact_id: "f1" } });

test("each kind is named and said in one plain line", () => {
  assert.deepEqual([habit, side, note, share].map(noticedKind), ["habit", "preference", "note", "share"]);
  assert.equal(kindLabel(habit), "A habit");
  assert.equal(statement(habit), HABIT);
  assert.equal(statement(side), "The household would rather keep cash on hand than pay debt off faster.");
  assert.equal(statement(note), "Keeping cash free");
  const pay = proposal({ kind: "replace_fact", change: { ...change("income.monthly_net", "₱68,000.00", "₱52,000.00"), subject: "Mara's salary" } });
  assert.equal(noticedKind(pay), "change");
  assert.equal(statement(pay), "Mara's salary: take-home pay a month, ₱52,000.00 → ₱68,000.00");
});

test("only a habit is never suggested again after a no", () => {
  assert.match(whatYesDoes(habit), /won't suggest it again/);
  assert.match(whatYesDoes(side), /A no keeps nothing/);
  assert.match(whatYesDoes(share), /can't be undone/);
});

test("an approved habit the later choices went against is asked about, in its own words", () => {
  const doubt = proposal({ kind: "retract_fact", change: change("preference.habit", null, HABIT) });
  assert.equal(noticedKind(doubt), "doubt");
  assert.equal(kindLabel(doubt), "A habit that may be over");
  assert.equal(statement(doubt), HABIT);
  assert.match(whatYesDoes(doubt), /stops Kako from using this habit/);
  assert.match(whatYesDoes(doubt), /won't ask again/);
});

test("a share says what it shares", () => {
  const kept = { ...habit, status: "approved", written: [{ table: "fact", id: "f1" }] };
  const ended = proposal({ kind: "retract_fact", change: change("preference.habit", null, HABIT), written: kept.written });
  assert.equal(statement(share, [share, ended, kept]), HABIT);
  assert.equal(statement(share, [share]), "shown");
  const decision = proposal({
    kind: "promote", payload: { decision_id: "d1" },
    evidence: [{ kind: "decision", ref: "d1", quote: "Lia starts school.", said_by: "Mara", session: null }],
  });
  assert.equal(statement(decision), "Lia starts school.");
});

test("only what dreaming noticed is shown, habits first and sharing last", () => {
  const turn = proposal({ id: "turn", kind: "replace_fact", from_dreaming: false });
  const no = proposal({ id: "no", status: "rejected", decided_at: "2026-10-21T00:00:00Z" });
  const yes = proposal({ id: "yes", status: "approved", decided_at: "2026-10-22T00:00:00Z" });
  const { waiting, decided } = noticed([share, turn, note, no, habit, yes, side]);
  assert.deepEqual(waiting.map((p) => p.id), ["habit", "side", "note", "share"]);
  assert.deepEqual(decided.map((p) => p.id), ["yes", "no"]);
});

test("the household's words link to where they were said", () => {
  const session = { id: "s1", title: "Session 1", on: "2026-08-15" };
  const p = proposal({
    evidence: [
      { kind: "decision", ref: "d1", quote: "The roof first.", said_by: "Jun", session },
      { kind: "turn", ref: "conv:s1:t1", quote: "Keep it free.", said_by: "Mara", session },
      { kind: "fact", ref: "f1", quote: "₱4,000.00", said_by: null, session: null },
    ],
  });
  assert.deepEqual(said(p).map((s) => [s.by, s.where, s.href]), [
    ["Jun", "Session 1", "/decisions?book=d1"],
    ["Mara", "Session 1", "/sessions/s1"],
  ]);
});

test("a decision's day is the day in Manila", () => {
  assert.equal(decidedDay("2026-10-20T17:00:00Z"), "Oct 21, 2026");
  assert.equal(decidedDay("soon"), "soon");
});

test("a number worked out from real months shows each month, the earliest first", () => {
  const e = (kind: string, ref: string, quote: string) => ({ kind, ref, quote, said_by: null, session: null });
  const food = proposal({
    id: "food", kind: "replace_fact", from_dreaming: false,
    change: { ...change("expense.monthly_amount", "₱23,200.00", "₱20,000.00"), subject: "Food" },
    evidence: [
      e("fact", "b", "Food, January 2027: ₱24,000.00"),
      e("fact", "a", "Food, December 2026: ₱23,000.00"),
      e("worked_out", "months:2026-12:2027-01", "₱23,500.00 a month is the average of these 2 months."),
    ],
  });
  assert.equal(noticedKind(food), "months");
  assert.equal(kindLabel(food), "What your months say");
  assert.equal(statement(food), "Food: spending a month, ₱20,000.00 → ₱23,200.00");
  assert.deepEqual(monthsBehind(food), {
    months: [
      { month: "Dec 2026", amount: "₱23,000.00", share: 23 / 24 },
      { month: "Jan 2027", amount: "₱24,000.00", share: 1 },
    ],
    now: { amount: "₱20,000.00", share: 20 / 24 },
  });
  assert.deepEqual(said(food), []);
  assert.equal(monthsBehind(habit), null);
  assert.match(whatYesDoes(food), /two more months/);
  assert.deepEqual(noticed([share, food, habit]).waiting.map((p) => p.id), ["habit", "food", "share"]);
});

test("a lesson is offered to the family with the page that would leave, and can be taken back", () => {
  const page = "# A way to pay a hospital bill at San Roque Hospital";
  const lesson = proposal({
    kind: "promote", from_dreaming: false, payload: { lesson_id: "l1" },
    shown: "Share the lesson about a hospital bill at San Roque Hospital with the family (it can be withdrawn, but not unread)",
    evidence: [{ kind: "lesson", ref: "r1", quote: page, said_by: null, session: null }],
  });
  assert.deepEqual([kindLabel(lesson), kindLabel(share)], ["Share with the family", "Share with every agent"]);
  assert.equal(statement(lesson), "Share the lesson about a hospital bill at San Roque Hospital with the family");
  assert.deepEqual([pageShared(lesson), pageShared(share)], [page, null]);
  assert.deepEqual(said(lesson), []);
  assert.match(whatYesDoes(lesson), /can take the lesson back later, but .* can't be unread/);
});

test("a rule from a plan they changed is one sentence, and one they broke asks if it still holds", () => {
  const RULE = "Put at least ₱10,000.00 into the Emergency fund every month";
  const worked = { kind: "worked_out", ref: "change:d1", quote: "₱10,000.00 is the amount you said.", said_by: null, session: null };
  const words = { kind: "decision", ref: "d1", quote: "₱10,000 first, from now on.", said_by: "Mara", session: null };
  const rule = proposal({
    id: "rule", kind: "new_fact", change: { ...change("rule.at_least", "₱10,000.00"), rule: RULE }, evidence: [words, worked],
  });
  assert.deepEqual([noticedKind(rule), kindLabel(rule), statement(rule)], ["rule", "A house rule", RULE]);
  assert.equal(monthsBehind(rule), null); // worked out from a change, not from months
  assert.deepEqual(said(rule).map((w) => w.words), [words.quote]);
  assert.match(whatYesDoes(rule), /asks again only if you change another plan/);

  const broken = proposal({
    id: "broken", kind: "retract_fact", change: { ...change("rule.at_least", null, "₱10,000.00"), rule: RULE }, evidence: [words],
  });
  assert.deepEqual([noticedKind(broken), kindLabel(broken), statement(broken)], ["broken", "A house rule that may be over", RULE]);
  assert.match(whatYesDoes(broken), /ends the rule/);
  assert.deepEqual(noticed([share, habit, broken, rule]).waiting.map((p) => p.id), ["rule", "broken", "habit", "share"]);

  const kept = { ...rule, status: "approved", written: [{ table: "fact", id: "f1" }] };
  assert.equal(statement(share, [share, kept]), RULE);
});
