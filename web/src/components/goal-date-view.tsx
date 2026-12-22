"use client";

import { Check, CircleDashed, Moon } from "lucide-react";
import Link from "next/link";
import { type PointerEvent, type ReactNode, useCallback, useEffect, useState } from "react";

import type { Loaded } from "@/components/app-shell";
import { Disclaimer } from "@/components/composer";
import { PageHeader } from "@/components/page-header";
import { Failed, failure } from "@/components/plan-view";
import { TopBar } from "@/components/top-bar";
import { api } from "@/lib/api";
import {
  apart,
  fullMonth,
  movedWords,
  nearest,
  rangeWords,
  roadChart,
  standing,
  type Track,
  trackOf,
} from "@/lib/goal-date";
import { formatDay } from "@/lib/text";
import type { GoalDate, GoalMove, LearnedDate, When } from "@/lib/types";
import { listOf, plural } from "@/lib/working";

/** When the goal that waits is reached, and why that day: the day beside the one the household set,
 * what its real months say, what it would take to be on time, every time the day moved with what
 * moved it, and the road there. Every date and amount is the engine's; this only lays them out. */
export function GoalDateView() {
  const [found, setFound] = useState<Loaded<{ goal: GoalDate | null }>>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    api.date(controller.signal).then(
      (value) => setFound({ kind: "ready", value }),
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setFound({ kind: "error", message: failure(error, "the date") });
      },
    );
    return () => controller.abort();
  }, [attempt]);

  if (found.kind === "loading") return <GoalDateSkeleton />;
  if (found.kind === "error")
    return <Failed message={found.message} onRetry={() => setAttempt((n) => n + 1)} />;

  const goal = found.value.goal;
  return (
    <>
      <TopBar phoneOnly />
      <main className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-5xl space-y-8 px-4 pt-8 pb-10 md:px-8 md:pt-12">
          {goal === null ? (
            <PageHeader
              title="The date"
              note="None of the household's goals waits for the debts or the emergency fund, so there is no date to follow here."
            />
          ) : (
            <>
              <PageHeader
                title={goal.name}
                note={`Worked out month by month on ${formatDay(goal.as_of)} by Kako's engine, from the facts it holds.`}
              />
              <Hero goal={goal} />
              <Needs goal={goal} />
              <Moves goal={goal} />
              {goal.learned && <Learned learned={goal.learned} />}
              <Road goal={goal} />
            </>
          )}
          <Disclaimer />
        </div>
      </main>
    </>
  );
}

function Section({ title, note, children }: { title: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <div className="space-y-1">
        <h2 className="text-[17px] font-semibold">{title}</h2>
        {note && <p className="max-w-3xl text-[13.5px] text-muted">{note}</p>}
      </div>
      {children}
    </section>
  );
}

// --- The day -------------------------------------------------------------------------------------

function Hero({ goal }: { goal: GoalDate }) {
  const against = standing(goal, formatDay);
  return (
    <div className={`grid gap-4 ${goal.learned ? "lg:grid-cols-2" : ""}`}>
      <section className={`panel edge ${against?.onTime === false ? "edge-rose" : "edge-emerald"} flex flex-col gap-3 p-6`}>
        <p className="eyebrow">{goal.learned ? "On the numbers you told Kako" : "The day"}</p>
        <Day when={goal.when} />
        {against && (
          <p>
            <span className={`chip ${against.onTime ? "chip-emerald" : "chip-rose"}`}>{against.text}</span>
          </p>
        )}
        {!goal.learned && <Range range={goal.range} />}
        <Takes goal={goal} learned={false} />
      </section>
      {goal.learned && (
        <section className="panel edge edge-gold flex flex-col gap-3 p-6">
          <p className="eyebrow">On your real months</p>
          <Day when={goal.learned.when} />
          <Range range={goal.range} />
          <Takes goal={goal} learned />
          <LearnedAsk learned={goal.learned} />
        </section>
      )}
    </div>
  );
}

function Day({ when }: { when: When }) {
  if (when.on === null)
    return (
      <div className="space-y-1">
        <p className="display text-[30px] leading-tight md:text-[36px]">No month yet</p>
        <p className="text-[14px] text-muted">{when.why_not}</p>
      </div>
    );
  return (
    <div className="space-y-1">
      <p className="display text-[34px] leading-tight md:text-[44px]">{fullMonth(when.on)}</p>
      <p className="text-[14px] text-muted">
        {formatDay(when.on)}, {when.within}
      </p>
    </div>
  );
}

/** The day if every month were like the better, or the worse, half of the real months. */
function Range({ range }: { range: GoalDate["range"] }) {
  if (!range?.better.on || !range.worse.on) return null;
  const words = rangeWords(range.better.on, range.worse.on);
  const half = `the better or the worse half of your last ${range.months}`;
  return (
    <p className="text-[14.5px]">
      {words.includes(" to ") ? (
        <>
          <strong className="font-semibold">{words}</strong>, if every month were like {half}.
        </>
      ) : (
        <>
          Still <strong className="font-semibold">{words}</strong> if every month were like {half}.
        </>
      )}
    </p>
  );
}

/** How much more a month would reach it by the day the household set. */
function Takes({ goal, learned }: { goal: GoalDate; learned: boolean }) {
  const takes = goal.takes.find((t) => t.learned === learned);
  if (!takes || !goal.target) return null;
  return (
    <p className="text-[14.5px]">
      {takes.amount ? (
        <>
          <strong className="num font-semibold">{takes.amount}</strong> more a month, earned or not spent,
          would make it by {formatDay(goal.target)}.
        </>
      ) : (
        <>No amount a month would make it by {formatDay(goal.target)} on the plan as it is.</>
      )}
    </p>
  );
}

function LearnedAsk({ learned }: { learned: LearnedDate }) {
  const names = listOf(learned.lines.map((l) => l.name));
  if (learned.waiting > 0)
    return (
      <Link href="/noticed" className="btn mt-auto self-start">
        <Moon className="size-4 text-gold" aria-hidden />
        {plural(learned.waiting, "number")} waiting for your yes
      </Link>
    );
  return (
    <p className="mt-auto text-[13.5px] text-muted">
      {learned.kept > 0
        ? `You kept your own ${plural(learned.kept, "number")}. Kako asks again once two more months are in.`
        : `Nothing has changed yet: Kako asks before it uses the average for ${names}.`}
    </p>
  );
}

// --- What it waits for ---------------------------------------------------------------------------

function Needs({ goal }: { goal: GoalDate }) {
  return (
    <Section title="What it waits for">
      <ul className="grid gap-3 sm:grid-cols-3">
        {goal.needs.map((n) => (
          <li key={n.kind} className="panel flex items-start gap-3 px-4 py-3.5">
            {n.held ? (
              <Check className="mt-0.5 size-4 shrink-0 text-emerald" aria-hidden />
            ) : (
              <CircleDashed className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
            )}
            <div>
              <p className="text-[14px] font-medium">{n.title}</p>
              <p className="text-[13px] text-muted">
                {n.held ? "Already" : n.on ? `From ${fullMonth(n.on)}` : "Not on this plan"}
              </p>
              {n.note && <p className="mt-1 text-[12.5px] leading-5 text-muted">{n.note}.</p>}
            </div>
          </li>
        ))}
      </ul>
    </Section>
  );
}

// --- Every time it moved -------------------------------------------------------------------------

/** The day at each look, one row a look, all on one line of months, so a slip can be seen as it
 * happened. */
function Moves({ goal }: { goal: GoalDate }) {
  const track = trackOf(goal);
  const rows = goal.moves;
  if (!track || rows.length === 0) return null;
  const learned = goal.learned?.when.on ? goal.learned : null;
  return (
    <Section
      title="Every time the date moved"
      note="One row for each day the household told Kako something. Each reason is tried on its own: Kako leaves it out and works the date out again."
    >
      <div className="panel p-0">
        <div className="hidden grid-cols-[7.5rem_minmax(0,1fr)_minmax(0,1.15fr)] gap-5 px-5 pt-4 text-[12.5px] text-muted md:grid" aria-hidden>
          <span>Told Kako</span>
          <Ticks track={track} target={goal.target} />
          <span>What moved it</span>
        </div>
        <ol className="divide-y divide-line">
          {rows.map((m, i) => (
            <MoveRow key={m.on} move={m} first={i === 0} last={i === rows.length - 1} track={track} target={goal.target} />
          ))}
          {learned && (
            <li className="grid gap-x-5 gap-y-1.5 px-5 py-3.5 md:grid-cols-[7.5rem_minmax(0,1fr)_minmax(0,1.15fr)] md:items-center">
              <p className="text-[13.5px] font-medium">If you say yes</p>
              <Dot track={track} when={learned.when} target={goal.target} tone="var(--gold)" range={goal.range} hollow />
              <div className="text-[13.5px]">
                <p className="font-medium">
                  {learned.when.on && fullMonth(learned.when.on)}
                  <span className="font-normal text-muted">
                    {" · "}
                    {apart(learned.later)}
                  </span>
                </p>
                <p className="text-muted">Your real months for {listOf(learned.lines.map((l) => l.name))}</p>
              </div>
            </li>
          )}
        </ol>
      </div>
    </Section>
  );
}

function MoveRow({
  move,
  first,
  last,
  track,
  target,
}: {
  move: GoalMove;
  first: boolean;
  last: boolean;
  track: Track;
  target: string | null;
}) {
  // What moved it on its own; when nothing did, the biggest difference is still worth reading.
  const moving = move.causes.filter((c) => c.moved !== 0);
  const shown = moving.length > 0 ? moving : move.causes.slice(0, 1);
  const changed = move.moved !== null && move.moved !== 0;
  return (
    <li className="grid gap-x-5 gap-y-1.5 px-5 py-3.5 md:grid-cols-[7.5rem_minmax(0,1fr)_minmax(0,1.15fr)] md:items-center">
      <p className="num text-[13.5px] font-medium">
        {formatDay(move.on)}
        {last && <span className="block text-[12.5px] font-normal text-muted">today</span>}
      </p>
      <Dot track={track} when={move.when} target={target} tone={last ? "var(--emerald)" : "var(--muted)"} />
      <div className="text-[13.5px]">
        <p className="font-medium">
          {move.when.on ? fullMonth(move.when.on) : "No month"}
          <span className={`font-normal ${changed ? ((move.moved ?? 0) > 0 ? "text-rose" : "text-emerald") : "text-muted"}`}>
            {" · "}
            {movedWords(move, first)}
          </span>
        </p>
        {first && <p className="text-muted">What the household told Kako that day</p>}
        {shown.map((c) => (
          <p key={c.title} className="text-muted" title={c.detail}>
            {moving.length > 0 ? (
              <>
                <span className="text-fg">{c.title}</span>. {c.detail}
                {moving.length > 1 && `, ${apart(c.moved)} on its own`}.
              </>
            ) : (
              c.title
            )}
          </p>
        ))}
      </div>
    </li>
  );
}

function Ticks({ track, target }: { track: Track; target: string | null }) {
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

function Dot({
  track,
  when,
  target,
  tone,
  range = null,
  hollow = false,
}: {
  track: Track;
  when: When;
  target: string | null;
  tone: string;
  range?: GoalDate["range"];
  hollow?: boolean;
}) {
  const at = when.on ? track.at(when.on) * 100 : null;
  const from = range?.better.on ? track.at(range.better.on) * 100 : null;
  const to = range?.worse.on ? track.at(range.worse.on) * 100 : null;
  return (
    <div className="relative h-5" aria-hidden>
      <span className="absolute inset-x-0 top-1/2 h-px bg-line-strong" />
      {target && (
        <span
          className="absolute -inset-y-1 border-l-[1.5px] border-dashed border-muted/60 md:-inset-y-3.5"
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

// --- What the real months would change -----------------------------------------------------------

const alone = (later: number) =>
  later === 0 ? "Doesn't move the date by itself" : `Moves the date ${apart(later)}`;

function Learned({ learned }: { learned: LearnedDate }) {
  return (
    <Section
      title="What your real months would change"
      note="Kako tried your number and the average of your real months on months neither had seen. These are the ones the average called better."
    >
      <div className="panel overflow-x-auto p-0">
        <table className="num w-full text-[14px] sm:min-w-[520px]">
          <thead>
            <tr className="text-left text-[12.5px] text-muted">
              <th scope="col" className="px-5 py-2.5 font-medium">A month</th>
              <th scope="col" className="px-3 py-2.5 text-right font-medium">You said</th>
              <th scope="col" className="px-3 py-2.5 text-right font-medium">It really came to</th>
              <th scope="col" className="px-5 py-2.5 font-medium max-sm:hidden">On its own</th>
            </tr>
          </thead>
          <tbody>
            {learned.lines.map((l) => (
              <tr key={l.name} className="border-t border-line">
                <th scope="row" className="px-5 py-2.5 text-left font-medium">
                  {l.name}
                  <span className="mt-0.5 block text-[12.5px] font-normal text-muted sm:hidden">{alone(l.later)}</span>
                </th>
                <td className="px-3 py-2.5 text-right text-muted">{l.told}</td>
                <td className="px-3 py-2.5 text-right font-semibold">{l.average}</td>
                <td className="px-5 py-2.5 max-sm:hidden">{alone(l.later)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Section>
  );
}

// --- The road ------------------------------------------------------------------------------------

const COLOURS = { owed: "var(--chart-debt)", saved: "var(--chart-savings)" };
const HEIGHT = 280;
const PAD = { left: 52, right: 18, top: 34, bottom: 28 };

/** The width of the chart's box, in pixels, as it changes. */
function useWidth(): [(node: HTMLElement | null) => void, number] {
  const [width, setWidth] = useState(0);
  const [watching, setWatching] = useState<HTMLElement | null>(null);
  useEffect(() => {
    if (!watching) return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setWidth(Math.floor(entry.contentRect.width));
    });
    observer.observe(watching);
    return () => observer.disconnect();
  }, [watching]);
  return [useCallback((node: HTMLElement | null) => setWatching(node), []), width];
}

function Road({ goal }: { goal: GoalDate }) {
  const [box, width] = useWidth();
  const [over, setOver] = useState<number | null>(null);
  const chart =
    width > 0
      ? roadChart(goal, { left: PAD.left, right: width - PAD.right, top: PAD.top, bottom: HEIGHT - PAD.bottom })
      : null;
  const point = chart && over !== null ? chart.points[over] : undefined;
  const today = goal.road.behind[goal.road.behind.length - 1];
  const move = (event: PointerEvent<SVGSVGElement>) => {
    if (chart) setOver(nearest(chart, event.clientX - event.currentTarget.getBoundingClientRect().left));
  };
  return (
    <Section
      title="The road there"
      note="What the household owes and has saved: each statement so far, then every month of the plan to the day it is reached."
    >
      <div className="panel space-y-3">
        <ul className="flex flex-wrap gap-x-5 gap-y-1 text-[13px] text-muted">
          <Key colour={COLOURS.owed} label="Owed" />
          <Key colour={COLOURS.saved} label="Saved" />
          <Key colour="var(--chart-unplanned)" label="Owed, on the first plan" />
        </ul>
        <div ref={box} className="relative w-full" style={{ height: HEIGHT }}>
          {chart && (
            <svg
              width={width}
              height={HEIGHT}
              role="img"
              aria-label="What is owed falls to nothing, then what is saved grows to the target. Each month is in the table below."
              className="block touch-pan-y overflow-visible"
              onPointerMove={move}
              onPointerLeave={() => setOver(null)}
            >
              {chart.yTicks.map((t) => (
                <g key={t.at}>
                  <line x1={PAD.left} x2={width - PAD.right} y1={t.at} y2={t.at} stroke="var(--line)" />
                  <text x={PAD.left - 8} y={t.at + 4} textAnchor="end" className="num fill-muted text-[11.5px]">
                    {t.label}
                  </text>
                </g>
              ))}
              {chart.xTicks.map((t) => (
                <text key={t.label} x={t.at} y={HEIGHT - 8} textAnchor="middle" className="num fill-muted text-[11.5px]">
                  {t.label}
                </text>
              ))}
              {today && <Mark at={chart.x(today.on)} label="Today" width={width} />}
              {goal.target && <Mark at={chart.x(goal.target)} label={formatDay(goal.target)} width={width} dashed />}
              <path d={chart.first} fill="none" stroke="var(--chart-unplanned)" strokeWidth={1.5} strokeLinejoin="round" />
              {chart.ahead.map((l) => (
                <path key={l.key} d={l.path} fill="none" stroke={COLOURS[l.key]} strokeWidth={2} strokeOpacity={0.6} strokeLinejoin="round" strokeLinecap="round" />
              ))}
              {chart.behind.map((l) => (
                <path key={l.key} d={l.path} fill="none" stroke={COLOURS[l.key]} strokeWidth={2.5} strokeLinejoin="round" strokeLinecap="round" />
              ))}
              {chart.points
                .filter((p) => !p.ahead)
                .map((p) => (
                  <circle key={p.on} cx={chart.x(p.on)} cy={chart.y(p.owed)} r={4} fill={COLOURS.owed} stroke="var(--surface)" strokeWidth={2} />
                ))}
              {point && (
                <g pointerEvents="none">
                  <line x1={chart.x(point.on)} x2={chart.x(point.on)} y1={PAD.top} y2={HEIGHT - PAD.bottom} stroke="var(--line-strong)" />
                  <circle cx={chart.x(point.on)} cy={chart.y(point.owed)} r={5} fill={COLOURS.owed} stroke="var(--surface)" strokeWidth={2} />
                  <circle cx={chart.x(point.on)} cy={chart.y(point.saved)} r={5} fill={COLOURS.saved} stroke="var(--surface)" strokeWidth={2} />
                </g>
              )}
            </svg>
          )}
          {chart && point && (
            <div
              className="pointer-events-none absolute top-8 z-[1] rounded-xl border border-line-strong bg-surface px-3 py-2 text-[13px] shadow-lg"
              style={
                chart.x(point.on) > width / 2
                  ? { right: width - chart.x(point.on) + 12 }
                  : { left: chart.x(point.on) + 12 }
              }
            >
              <p className="text-[12px] text-muted">
                {formatDay(point.on)}
                {point.ahead ? ", on the plan" : ""}
              </p>
              <p className="num flex items-center gap-2 whitespace-nowrap">
                <LineKey colour={COLOURS.owed} /> <strong className="font-semibold">{point.owed_text}</strong> owed
              </p>
              <p className="num flex items-center gap-2 whitespace-nowrap">
                <LineKey colour={COLOURS.saved} /> <strong className="font-semibold">{point.saved_text}</strong> saved
              </p>
            </div>
          )}
        </div>
        <details className="text-[13.5px]">
          <summary className="cursor-pointer font-medium text-teal">Month by month</summary>
          <div className="mt-3 max-h-80 overflow-auto rounded-xl border border-line">
            <table className="num w-full text-[13.5px]">
              <thead className="sticky top-0 bg-surface">
                <tr className="text-left text-[12.5px] text-muted">
                  <th scope="col" className="px-4 py-2 font-medium">Day</th>
                  <th scope="col" className="px-3 py-2 text-right font-medium">Owed</th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">Saved</th>
                </tr>
              </thead>
              <tbody>
                {[...goal.road.behind.map((p) => ({ ...p, plan: false })), ...goal.road.ahead.map((p) => ({ ...p, plan: true }))].map((p) => (
                  <tr key={`${p.on}-${p.plan}`} className="border-t border-line">
                    <th scope="row" className="px-4 py-1.5 text-left font-medium">
                      {formatDay(p.on)}
                      {p.plan && <span className="font-normal text-muted"> on the plan</span>}
                    </th>
                    <td className="px-3 py-1.5 text-right">{p.owed_text}</td>
                    <td className="px-4 py-1.5 text-right">{p.saved_text}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      </div>
    </Section>
  );
}

function LineKey({ colour }: { colour: string }) {
  return <span className="inline-block h-0.5 w-4 shrink-0 rounded-full" style={{ background: colour }} aria-hidden />;
}

function Key({ colour, label }: { colour: string; label: string }) {
  return (
    <li className="flex items-center gap-2">
      <LineKey colour={colour} />
      {label}
    </li>
  );
}

/** A day worth naming, as a line down the chart with its name on top. */
function Mark({ at, label, width, dashed = false }: { at: number; label: string; width: number; dashed?: boolean }) {
  const anchor = at > width - 60 ? "end" : at < PAD.left + 30 ? "start" : "middle";
  return (
    <g>
      <line
        x1={at}
        x2={at}
        y1={PAD.top - 8}
        y2={HEIGHT - PAD.bottom}
        stroke="var(--muted)"
        strokeWidth={dashed ? 1.5 : 1}
        strokeDasharray={dashed ? "6 4" : undefined}
        strokeOpacity={0.7}
      />
      <text x={at} y={PAD.top - 14} textAnchor={anchor} className="fill-fg text-[12px] font-semibold">
        {label}
      </text>
    </g>
  );
}

// --- Loading -------------------------------------------------------------------------------------

function GoalDateSkeleton() {
  return (
    <>
      <TopBar phoneOnly />
      <main className="flex-1 overflow-hidden" aria-busy="true" aria-label="Loading the date">
        <div className="mx-auto w-full max-w-5xl space-y-8 px-4 pt-8 md:px-8 md:pt-12">
          <div className="space-y-3">
            <div className="skeleton h-9 w-72" />
            <div className="skeleton h-4 w-2/3" />
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            <div className="skeleton h-52" />
            <div className="skeleton h-52" />
          </div>
          <div className="skeleton h-72" />
        </div>
      </main>
    </>
  );
}
