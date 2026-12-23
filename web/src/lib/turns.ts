// What became of a turn whose request ended with no answer. A long turn can outlast the connection (a
// proxy that gives up, a dropped network), and it can outlast Kako itself: one whose process died is
// picked up when Kako starts again. So before the screen says a turn failed it reads the session,
// waiting while Kako is away or still answering (docs/architecture.md, "The session screen" and
// "Turns that survive a crash"). Pure: the app shell does the reading and the waiting.

import type { SessionTurns, StoppedTurn } from "./types.ts";

/** What the session holds now of a turn sent when it held the turns `before`. */
export type Landed =
  | { kind: "kept"; seed: string }
  | { kind: "running" }
  | { kind: "stopped" }
  | { kind: "lost" };

/** Nothing answered: the backend couldn't be reached (0), or something between said so for it. */
export function away(status: number): boolean {
  return status === 0 || status === 500 || status === 504;
}

/**
 * Whether a failed request may have left a turn behind: one that is still running, was kept, or
 * stopped partway (502, with its reason). The backend's own refusals (4xx) leave none.
 */
export function mayHaveLanded(status: number): boolean {
  return away(status) || status === 502;
}

/** The turn with this message that is new since `before`: kept, running, stopped, or not there. */
export function landed(before: readonly string[], now: SessionTurns, message: string): Landed {
  const known = new Set(before);
  const kept = now.turns.find((t) => !known.has(t.seed) && t.message === message);
  if (kept) return { kind: "kept", seed: kept.seed };
  if (now.running?.message === message) return { kind: "running" };
  if (now.stopped?.message === message) return { kind: "stopped" };
  return { kind: "lost" };
}

export type Reading = {
  read: () => Promise<SessionTurns>;
  wait: () => Promise<void>;
  /** Whether Kako is answering at all, each time that changes. */
  onAway: (isAway: boolean) => void;
  polls: number;
};

/**
 * Read the session until the turn has ended one way or another. A Kako that has just started finds
 * its unfinished turns a moment before it goes on with them, so after a lost connection a stopped
 * turn is read twice before it is believed.
 */
export async function whatBecameOf(
  status: number,
  before: readonly string[],
  message: string,
  { read, wait, onAway, polls }: Reading,
): Promise<Landed> {
  let gone = false;
  let believed = !away(status);
  for (let i = 0; i < polls; i++) {
    let found: Landed;
    try {
      found = landed(before, await read(), message);
    } catch (error) {
      const code = (error as { status?: unknown }).status;
      if (typeof code !== "number" || !away(code)) return { kind: "lost" };
      if (!gone) onAway((gone = true));
      await wait();
      continue;
    }
    if (gone) onAway((gone = false));
    if (found.kind === "kept" || found.kind === "lost") return found;
    if (found.kind === "stopped") {
      if (believed) return found;
      believed = true;
    }
    await wait();
  }
  return { kind: "lost" };
}

/** Why it stopped, without the names code gives its errors ("ModelError: InternalServerError: "). */
export function whyItStopped(stopped: StoppedTurn): string {
  return stopped.why.replace(/^(?:\w+Error: )+/, "");
}

/** What a stopped turn has to go on from, in words. */
export function goesOnFrom(stopped: StoppedTurn): string {
  if (!stopped.can_finish) return "This session has ended, so it can't be finished.";
  const n = stopped.finished_calls;
  if (n === 0) return "Kako can take it up again.";
  return n === 1
    ? "Kako can go on from there: the model call it had finished won't be made, or paid for, again."
    : `Kako can go on from there: the ${n} model calls it had finished won't be made, or paid for, again.`;
}
