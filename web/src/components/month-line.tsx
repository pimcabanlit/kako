// A line of months that several answers share, so that one dot can be compared with the one above it:
// the date screen's looks, the bill screen's ways to pay (docs/look-and-feel.md, "Charts").

import type { Track } from "@/lib/goal-date";
import { formatDay } from "@/lib/text";
import type { When } from "@/lib/types";

/** The months along the line, with the day the household set under them. */
export function Ticks({ track, target }: { track: Track; target: string | null }) {
  return (
    <div className="num relative h-9">
      {track.ticks.map((t) => (
        <span key={t.label} className="absolute top-0 -translate-x-1/2 whitespace-nowrap" style={{ left: `${t.at * 100}%` }}>
          {t.label}
        </span>
      ))}
      {target && (
        <span
          className="absolute top-[18px] -translate-x-1/2 font-semibold whitespace-nowrap text-fg"
          style={{ left: `${track.at(target) * 100}%` }}
        >
          {formatDay(target)}
        </span>
      )}
    </div>
  );
}

/** One answer on the line: its month as a dot, the day the household set as a dashed line, and a
 * range behind it when the answer is one. */
export function Dot({
  track,
  when,
  target,
  tone,
  range = null,
  hollow = false,
  tight = false,
}: {
  track: Track;
  when: When;
  target: string | null;
  tone: string;
  range?: { better: When; worse: When } | null;
  hollow?: boolean;
  tight?: boolean; // words sit right under the line: the dashed one stops short of them
}) {
  const at = when.on ? track.at(when.on) * 100 : null;
  const from = range?.better.on ? track.at(range.better.on) * 100 : null;
  const to = range?.worse.on ? track.at(range.worse.on) * 100 : null;
  return (
    <div className="relative h-5" aria-hidden>
      <span className="absolute inset-x-0 top-1/2 h-px bg-line-strong" />
      {target && (
        <span
          className={`absolute border-l-[1.5px] border-dashed border-muted/60 ${
            tight ? "-top-1 bottom-0" : "-inset-y-1 md:-inset-y-3.5"
          }`}
          style={{ left: `${track.at(target) * 100}%` }}
        />
      )}
      {from !== null && to !== null && (
        <span
          className="absolute top-1/2 h-2 -translate-y-1/2 rounded-full bg-gold/35"
          style={{ left: `${Math.min(from, to)}%`, width: `${Math.abs(to - from)}%` }}
        />
      )}
      {at !== null && (
        <span
          className="absolute top-1/2 size-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 ring-2 ring-surface"
          style={{ left: `${at}%`, borderColor: tone, background: hollow ? "var(--surface)" : tone }}
        />
      )}
    </div>
  );
}
