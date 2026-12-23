import { ArrowRight, Lightbulb } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

import { Dot, Ticks } from "@/components/month-line";
import { askedHref, billHref, laterWords, lessonWords, paysWords, trackOfBill } from "@/lib/bill";
import { fullMonth, type Track } from "@/lib/goal-date";
import { formatDay } from "@/lib/text";
import type { BillScreen, BillWay, ComparedBill } from "@/lib/types";

// The ways to pay one bill beside each other, on the bill screen and under an answer in a session.

const COLUMNS = {
  // With a button on each row, and without.
  choose: "md:grid-cols-[minmax(0,1.35fr)_8.5rem_minmax(0,1.2fr)_6.5rem]",
  look: "md:grid-cols-[minmax(0,1.35fr)_7rem_minmax(0,1fr)]",
};
const ROW = "grid gap-x-6 gap-y-2 px-5 py-4 md:items-center";

/** "₱70,000.00 at San Roque Hospital, Jan 12, 2027". */
export function BillTitle({ screen, place }: { screen: BillScreen; place: string }) {
  return (
    <>
      <span className="num">{screen.amount}</span>
      {place && ` at ${place}`}
      <span className="num font-normal text-muted">, {formatDay(screen.on)}</span>
    </>
  );
}

/** One row for each way: what it asks for, what it costs over the bill, and the day it brings the
 * goal that waits, on one line of months. */
export function WaysTable({
  screen,
  className = "",
  chosen,
  choose,
  below,
}: {
  screen: BillScreen;
  className?: string;
  chosen?: string;
  choose?: (way: BillWay) => ReactNode;
  below?: (way: BillWay) => ReactNode;
}) {
  const track = trackOfBill(screen, choose ? 4 : 3);
  const row = `${ROW} ${choose ? COLUMNS.choose : COLUMNS.look}`;
  return (
    <div className={`panel p-0 ${className}`}>
      {track && (
        <div className={`${row} hidden border-b border-line pt-4 pb-1 text-[12.5px] text-muted md:grid`} aria-hidden>
          <span>Way to pay</span>
          <span>Costs, over the bill</span>
          <Ticks track={track} target={screen.target} />
        </div>
      )}
      <ul className="divide-y divide-line">
        {screen.without && track && (
          <li className={row}>
            <p className="text-[14px] text-muted">With no bill</p>
            <span className="hidden md:block" />
            <Day track={track} target={screen.target} when={screen.without} tone="var(--muted)" />
          </li>
        )}
        {screen.ways.map((way) => (
          <li key={way.name}>
            <div className={row} data-way={way.name}>
              <WayCells way={way} track={track} target={screen.target} chosen={chosen === way.name} />
              {choose && <div className="md:text-right">{choose(way)}</div>}
            </div>
            {below?.(way)}
          </li>
        ))}
      </ul>
    </div>
  );
}

function WayCells({
  way,
  track,
  target,
  chosen,
}: {
  way: BillWay;
  track: Track | null;
  target: string | null;
  chosen: boolean;
}) {
  return (
    <>
      <div className="min-w-0 space-y-1">
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
          <span className={`text-[15px] font-semibold ${way.doable ? "" : "text-muted"}`}>{way.name}</span>
          {chosen && <span className="chip chip-emerald chip-dot">Your choice</span>}
          {way.cheapest && <span className="chip">Costs least</span>}
          {way.soonest && <span className="chip">Soonest</span>}
        </p>
        {way.doable && <p className="num text-[13.5px] text-muted">{paysWords(way)}</p>}
        {way.lesson && (
          <p className="flex items-start gap-1.5 text-[13px] text-muted">
            <Lightbulb className="mt-0.5 size-3.5 shrink-0 text-gold" aria-hidden />
            <span>
              {way.lesson.id ? (
                <Link href={billHref("lessons")} className="font-semibold text-fg hover:underline">
                  {lessonWords(way.lesson)}
                </Link>
              ) : (
                <span className="font-semibold text-fg">{lessonWords(way.lesson)}</span>
              )}
              , {way.lesson.went}
            </span>
          </p>
        )}
      </div>
      {way.doable ? (
        <p className={`num text-[16px] font-semibold ${way.free ? "text-muted" : ""}`}>
          {way.free ? "Nothing" : way.cost}
          <span className="ml-1.5 text-[13px] font-normal text-muted md:hidden">over the bill</span>
        </p>
      ) : (
        <span className="hidden md:block" />
      )}
      {track && way.when.on ? (
        <Day track={track} target={target} when={way.when} tone="var(--emerald)" note={laterWords(way)} />
      ) : (
        <p className={`text-[13.5px] ${way.doable ? "text-muted" : "text-rose"}`}>
          {way.when.why_not ? `${way.doable ? "No month" : "Can't be done"}: ${way.when.why_not}` : ""}
        </p>
      )}
    </>
  );
}

function Day({
  track,
  target,
  when,
  tone,
  note = null,
}: {
  track: Track;
  target: string | null;
  when: BillWay["when"];
  tone: string;
  note?: string | null;
}) {
  if (!when.on) return null;
  return (
    <div className="space-y-1">
      <Dot track={track} when={when} target={target} tone={tone} tight />
      <p className="text-[13.5px]">
        <span className="font-semibold">{fullMonth(when.on)}</span>
        {note && <span className="text-muted">, {note}</span>}
      </p>
    </div>
  );
}

/** A bill the answer compared. Nothing is saved: choosing a way happens on the bill screen, which
 * opens with the bill as it was asked here. */
export function BillCard({ bill, sessionId, seed }: { bill: ComparedBill; sessionId: string; seed: string }) {
  return (
    <section className="space-y-3" aria-label="The ways to pay">
      <h3 className="text-[15px] font-semibold">
        <BillTitle screen={bill.screen} place={bill.asked.place} />
      </h3>
      {bill.screen.first && <p className="text-[14px] text-muted">{bill.screen.first}</p>}
      <WaysTable screen={bill.screen} />
      <Link
        href={askedHref(sessionId, seed, bill.ref)}
        className="group inline-flex items-center gap-1.5 text-[13.5px] font-semibold text-teal hover:underline"
      >
        Choose one on the bill screen
        <ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" aria-hidden />
      </Link>
    </section>
  );
}
