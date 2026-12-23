import assert from "node:assert/strict";
import { test } from "node:test";

import {
  away,
  goesOnFrom,
  landed,
  mayHaveLanded,
  whatBecameOf,
  whyItStopped,
} from "./turns.ts";
import type { KeptTurn, RunningTurn, SessionTurns, StoppedTurn } from "./types.ts";

const ASK = "Now that Mara has the new job, how fast can we clear the credit card?";

function kept(seed: string, message: string): KeptTurn {
  return { seed, message } as KeptTurn;
}

function session(
  turns: KeptTurn[],
  running: RunningTurn | null = null,
  stopped: StoppedTurn | null = null,
): SessionTurns {
  return { session: {} as SessionTurns["session"], turns, running, stopped };
}

const RUNNING = { seed: "t2", message: ASK } as RunningTurn;
const STOPPED = { seed: "t2", message: ASK, finished_calls: 5, can_finish: true } as StoppedTurn;

/** The session as each read in turn finds it (a number: the status the read fails with), what the
 * turn is said to have become, and what the screen was told on the way. */
async function followed(status: number, reads: (SessionTurns | number)[]) {
  const said: string[] = [];
  let at = 0;
  const became = await whatBecameOf(status, ["t1"], ASK, {
    read: async () => {
      const next = reads[Math.min(at++, reads.length - 1)];
      if (typeof next === "number") throw Object.assign(new Error("away"), { status: next });
      return next;
    },
    wait: async () => void said.push("wait"),
    onAway: (isAway) => said.push(isAway ? "away" : "back"),
    polls: 8,
  });
  return { became, said, reads: at };
}

test("a dropped connection or a proxy's 500 or 504 means nobody answered", () => {
  for (const status of [0, 500, 504]) assert.equal(away(status), true, String(status));
  for (const status of [400, 404, 409, 422, 429, 502, 503]) {
    assert.equal(away(status), false, String(status));
  }
});

test("only the backend's own refusals leave no turn behind", () => {
  for (const status of [0, 500, 502, 504]) assert.equal(mayHaveLanded(status), true, String(status));
  for (const status of [400, 404, 409, 422, 429, 503]) {
    assert.equal(mayHaveLanded(status), false, String(status));
  }
});

test("a turn whose Kako died is waited for until the next one has answered it", async () => {
  const before = [kept("t1", "Hello")];
  const { became, said } = await followed(500, [
    500, // it is down
    0,
    session(before, null, STOPPED), // it has just started, and found the turn
    session(before, RUNNING),
    session([...before, kept("t2", ASK)]),
  ]);
  assert.deepEqual(became, { kind: "kept", seed: "t2" });
  assert.deepEqual(said, ["away", "wait", "wait", "back", "wait", "wait"]);
});

test("a turn that stays stopped is offered, not waited for", async () => {
  const there = session([kept("t1", "Hello")], null, STOPPED);
  assert.deepEqual(await followed(0, [there]), {
    became: { kind: "stopped" },
    said: ["wait"],
    reads: 2,
  });
  // Kako said itself that it stopped (502): believed at once.
  assert.deepEqual(await followed(502, [there]), { became: { kind: "stopped" }, said: [], reads: 1 });
});

test("a turn that failed for good, or a session that can't be read, is lost", async () => {
  assert.equal((await followed(502, [session([kept("t1", "Hello")])])).became.kind, "lost");
  assert.equal((await followed(0, [404])).became.kind, "lost");
  const never = await followed(0, [0]);
  assert.deepEqual([never.became.kind, never.reads], ["lost", 8]); // it doesn't wait for ever
});

test("why it stopped, in the service's words and not the code's", () => {
  const why = (words: string) => whyItStopped({ ...STOPPED, why: words });
  assert.equal(why("ModelError: InternalServerError: 503, overloaded"), "503, overloaded");
  const died = "Kako stopped while it was working on this.";
  assert.equal(why(died), died);
});

test("what a stopped turn goes on from", () => {
  assert.match(goesOnFrom(STOPPED), /the 5 model calls it had finished won't be made, or paid for/);
  assert.match(goesOnFrom({ ...STOPPED, finished_calls: 1 }), /the model call it had finished/);
  assert.equal(goesOnFrom({ ...STOPPED, finished_calls: 0 }), "Kako can take it up again.");
  assert.match(goesOnFrom({ ...STOPPED, can_finish: false }), /has ended/);
});

test("the turn kept since the request is found by its message", () => {
  const now = session([kept("t1", "Hello"), kept("t2", ASK)]);
  assert.deepEqual(landed(["t1"], now, ASK), { kind: "kept", seed: "t2" });
});

test("an earlier turn with the same words is not this one", () => {
  const now = session([kept("t1", ASK)]);
  assert.deepEqual(landed(["t1"], now, ASK), { kind: "lost" });
});

test("a turn still running is waited for, and another message's is not", () => {
  const now = session([kept("t1", "Hello")], RUNNING);
  assert.deepEqual(landed(["t1"], now, ASK), { kind: "running" });
  assert.deepEqual(landed(["t1"], now, "Other"), { kind: "lost" });
});

test("a turn that stopped is told from one that isn't there", () => {
  const now = session([kept("t1", "Hello")], null, STOPPED);
  assert.deepEqual(landed(["t1"], now, ASK), { kind: "stopped" });
  assert.deepEqual(landed(["t1"], now, "Other"), { kind: "lost" });
});

test("nothing new means the turn was not kept", () => {
  assert.deepEqual(landed([], session([]), ASK), { kind: "lost" });
});
